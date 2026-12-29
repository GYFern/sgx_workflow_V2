"""Stage 3 of 3 in the ingestion pipeline: turns every resolved document in
a company's folder (app/companies.py, ingestion/doc_parser.py) into ONE OKF
bundle -- one concept file per checklist header (app/headers.py), plus
(depending on mode) whatever else was extracted. A checklist header
discussed in more than one document is merged into a single concept citing
all of them (see _merge_fragments), and every concept states which source
document(s) and page(s) it came from, both in its own frontmatter and via
the bundle-root "Sources" concept build_ticker_bundle writes.

Three build modes, ported from OKF Wiki Builder V3.0.8's okf/quick_build.py
and okf/smart_build.py:

- "smart_watchlist_only" (default): one Gemini call per page, extracting
  ONLY the checklist-header concepts -- this project's original single
  mode. Cheapest of the two LLM modes since off-watchlist content is never
  asked for. Checklist-header concepts are backfilled as placeholders where
  a header wasn't substantively discussed, guaranteeing one concept file
  per header exists for summary_agent, which reads a bundle header by header.
- "smart": one Gemini call per page, open-ended -- extracts any
  self-contained concept worth recording (metrics, policies, risks, etc.)
  in addition to the checklist headers. Richer bundle, more tokens/page.
  Same backfill guarantee as smart_watchlist_only.
- "quick": no LLM at all -- splits the document into concepts at markdown
  heading boundaries. Free and instant, but NOT backfilled: a quick-built
  bundle's sections are named after whatever headings the PDF happens to
  have, so there's no guaranteed checklist-header concept -- summary_agent
  expects one per header, so quick-mode bundles suit inspection more than
  the summary pipeline.
"""
import re
import shutil
import time
from collections import defaultdict
from concurrent.futures import as_completed
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from app.config import BUNDLE_DIR, CONCEPT_EXTRACTION_MAX_WORKERS, CONCEPT_MODEL, QUICK_MAX_HEADING_LEVEL
from app.headers import HEADER_SCOPES, HEADER_TITLES, PRIORITY_CONCEPTS, WATCHLIST_TYPE
from app.llm_client import generate_structured
from app.okf.model import Concept, slugify
from app.okf.writer import BundleWriter
from app.tracing import ThreadPool, unit
from ingestion.pdf_parser import DocumentContent, PageContent

_MAX_RETRIES = 3
_RETRY_DELAY = 8

def _watchlist_entry(i: int, title: str) -> str:
    """Header `title` as numbered item `i` of the extraction prompt's watchlist, with the
    questions it covers and keywords to look for.
    """
    questions, keywords = HEADER_SCOPES.get(title, ([], []))
    lines = [f"{i}. {title}"]
    lines += [f"   - covers: {q}" for q in questions]
    if keywords:
        lines.append(f"   - look for: {', '.join(keywords)}")
    return "\n".join(lines)


# Titles plus each header's questions/keywords (see app/headers.py's
# HEADER_SCOPES) -- only the numbered title line is the concept title.
_WATCHLIST_BLOCK = "\n".join(_watchlist_entry(i, title) for i, title in enumerate(HEADER_TITLES, start=1))
_TITLE_LOOKUP = {title.lower(): title for title in HEADER_TITLES}  # matches on title alone -- see extract_page's use below

# How a concept body reproduces a table (both prompts). Page tables arrive as HTML cells, and a
# dropped column or row loses figures silently: the numbers checks (evals ocr_table_number_coverage)
# see the page text, not what the extraction kept.
_TABLE_RULE = """
TABLES: read every table on the page carefully, cell by cell. Tables in the
page text are HTML (<table>, <tr>, <td>). When a table is relevant,
reproduce it as a markdown table that keeps:
- EVERY column: each column header, including period columns (e.g. 2025
  and 2024, FY25 and FY24), Group and Company columns, and the unit line
  (e.g. $'000, S$ million). Never drop a column or keep only some years.
- EVERY row you include, with its row label, and the rows' order; keep
  sub-headings and totals (e.g. "Total", "Net"). If only some rows are
  relevant you may keep just those, but keep all columns for each.
- each value in its own cell under the right column header. Check that
  every row has as many cells as there are columns; leave an empty cell
  empty and keep a "-" as "-". Don't merge, round, sum or re-order values.
""".strip()

_SYSTEM_PROMPT_WATCHLIST_ONLY = f"""
You are building a due-diligence knowledge base from one page of a
company's annual report. The reader ONLY cares about {len(HEADER_TITLES)}
checklist topics on this watchlist -- nothing else on the page should be
extracted, no matter how notable it looks:
{_WATCHLIST_BLOCK}

Check this page against the watchlist. Only extract a topic when the page
has SUBSTANTIVE, evidenced content about it -- concrete details, figures,
names, dates, or commitments -- not just the topic's name appearing in a
list, index, or passing mention.

When (and only when) the page has real substance on one of these topics,
extract it as a concept using type "{WATCHLIST_TYPE}" and EXACTLY the
title shown on its numbered line (the "covers"/"look for" lines beneath
each title only describe its scope -- never use them as a title) -- do not
paraphrase or invent a variant title, so that mentions on different pages
can be recognised as the same concept.

If the page has nothing substantive on any watchlist topic, return an
empty list immediately -- do not extract anything else from this page
under any circumstances; anything not on the watchlist is out of scope.

For each extracted concept return:
- type: exactly "{WATCHLIST_TYPE}"
- title: exactly the matching watchlist title shown above
- description: one sentence summary
- tags: a few lowercase keywords
- body: a self-contained markdown explanation of the concept -- written so
  it can be read and understood in isolation, without needing the rest of
  the document. Preserve concrete numbers, dates, names, and figures from
  the source text. Reproduce relevant tables as markdown tables, following
  the TABLES rule below.

{_TABLE_RULE}
""".strip()

_SYSTEM_PROMPT_SMART = f"""
You are building a due-diligence knowledge base from one page of a
company's annual report. Identify every self-contained CONCEPT on this
page worth recording as its own knowledge-base article -- e.g. a metric,
target, initiative, policy, definition, risk, organization, or process.
Skip boilerplate, page headers/footers, and tables of contents.

--- PRIORITY CHECKLIST ---
The reader has flagged {len(HEADER_TITLES)} due-diligence topics they need
captured wherever the report discusses them, even briefly:
{_WATCHLIST_BLOCK}

Check every page against this checklist. Only extract a checklist concept
when the page has SUBSTANTIVE, evidenced content about it -- concrete
details, figures, names, dates, or commitments -- not just the topic's
name appearing in a list, index, or passing mention.

When (and only when) a page has real substance on one of these topics,
extract it as a concept using type "{WATCHLIST_TYPE}" and EXACTLY the
title shown on its numbered line (the "covers"/"look for" lines beneath
each title only describe its scope -- never use them as a title) -- do not
paraphrase or invent a variant title, so that mentions on different pages
can be recognised as the same concept.

If a page has nothing substantive on a given topic, DO NOT emit a concept
for it at all -- do not write a body stating the topic "was not found" or
similar; simply omit it from your output for this page.

The type "{WATCHLIST_TYPE}" is RESERVED for the {len(HEADER_TITLES)} exact
checklist titles above -- never use it, or any close variant of it, for
any other concept, even if the content is thematically related. If content
doesn't match one of the checklist titles exactly, invent a different,
more specific type label for it instead (see "ALL OTHER CONCEPTS" below).

--- ALL OTHER CONCEPTS ---
Beyond the checklist, continue to freely identify any other self-contained
concept worth recording, same as before.

For each concept return:
- type: for checklist matches, exactly "{WATCHLIST_TYPE}". Otherwise a
  short category label appropriate to the content (invent one if needed,
  e.g. "Metric", "Initiative", "Policy", "Target", "Risk", "Definition")
  -- but NEVER "{WATCHLIST_TYPE}" itself, per the reservation above.
- title: for checklist matches, exactly the title shown above. Otherwise a
  concise, specific, human-readable name.
- description: one sentence summary
- tags: a few lowercase keywords
- body: a self-contained markdown explanation of the concept -- written so
  it can be read and understood in isolation, without needing the rest of
  the document. Preserve concrete numbers, dates, names, and figures from
  the source text. Reproduce relevant tables as markdown tables, following
  the TABLES rule below.

{_TABLE_RULE}

Return an empty list if the page has no concepts worth extracting (e.g. a
cover page or blank page).
""".strip()


class _ConceptOut(BaseModel):
    type: str
    title: str
    description: str
    tags: list[str]
    body: str


class _ConceptListOut(BaseModel):
    concepts: list[_ConceptOut]


def _unit_inputs(args: dict) -> dict:
    """The traced fields of one page (evals/records.py reads these): the
    page text the concepts must be faithful to, and where it came from."""
    page = args["page"]
    report = args.get("report_name", "")
    return {"ticker": report.split(" - ", 1)[0], "report": report, "source_uri": args.get("source_uri", ""),
            "page_number": page.page_number, "text": page.text, "mode": args.get("mode", "")}


def _unit_outputs(concepts: list) -> dict:
    """The traced output of one page extraction (the v3.page unit): its concepts."""
    return {"concepts": [{"type": c.type, "title": c.title, "description": c.description, "body": c.body}
                         for c in concepts]}


@unit("v3.page", inputs=_unit_inputs, outputs=_unit_outputs)
def extract_page(page: PageContent, report_name: str = "", mode: str = "smart_watchlist_only",
                 source_uri: str = "", stage: str = "Creating Bundles") -> list[_ConceptOut]:
    """Extract concepts from one page via Gemini. Public so callers can
    pipeline extraction against pages as they finish parsing. `report_name`
    is logged against this call in the token-usage tracker
    (app/token_tracker.py); `mode="smart"` swaps in the open-ended prompt,
    anything else uses the watchlist-only one. `source_uri` (the document's
    file:// URI) is only recorded in the trace, for the OCR check. `stage` is
    the token tracker's stage label: the eval regression check passes
    "Eval regression" so its calls aren't counted as bundle building."""
    system_prompt = _SYSTEM_PROMPT_SMART if mode == "smart" else _SYSTEM_PROMPT_WATCHLIST_ONLY
    for attempt in range(_MAX_RETRIES):
        try:
            print(f"  [build_bundle] -> extracting page {page.page_number}...")
            start = time.perf_counter()
            response = generate_structured(
                model=CONCEPT_MODEL,
                system_prompt=system_prompt,
                user_content=f"--- PAGE {page.page_number} ---\n\n{page.text}",
                schema=_ConceptListOut,
                temperature=0,
                stage=stage,
                report=report_name,
            )
            elapsed = time.perf_counter() - start
            parsed = response.parsed
            concepts = parsed.concepts if isinstance(parsed, _ConceptListOut) else []
            print(f"  [build_bundle] <- done page {page.page_number} "
                  f"({len(concepts)} concept(s), {elapsed:.1f}s)")
            return concepts
        except OSError as e:
            if attempt < _MAX_RETRIES - 1:
                print(f"  [build_bundle] error on page {page.page_number}, retrying: {e}")
                time.sleep(_RETRY_DELAY * (attempt + 1))
                continue
            raise


_VACUOUS_RE = re.compile(
    r"\b(not (?:found|present|available|discussed|mentioned)\b.{0,20}\bpage|"
    r"no (?:information|details|content|data)\b.{0,20}\b(?:found|available|provided)|"
    r"is not (?:present|found|discussed|mentioned)\b)",
    re.IGNORECASE,
)


def _is_vacuous(body: str) -> bool:
    """Whether a concept's `body` only says the information wasn't found."""
    return bool(_VACUOUS_RE.search(body))


def _page_of(c: Concept) -> int:
    """The page number in concept `c`'s resource link ("...#page=12" -> 12)."""
    return int(c.resource.rsplit("page=", 1)[-1])


def _document_name(resource: str) -> str:
    """Recovers the source document's filename from a `file://...#page=N`
    resource URI, for both the "## From [DocName, page N]" body headers and
    the frontmatter `sources` list -- the provenance a multi-document bundle
    needs to state which of its several documents each concept came from."""
    from urllib.parse import unquote, urlparse
    uri = resource.split("#", 1)[0]
    return Path(unquote(urlparse(uri).path)).name or uri


def _merge_fragments(fragments: list[Concept]) -> Concept:
    """Merge one concept's page-level fragments -- one or many, and
    possibly from DIFFERENT source documents now that a bundle is built
    from every document in a company's folder -- into a single Concept.
    Body is wrapped in "## From [DocName, page N](...)" sections (the
    unit summary_agent splits a concept back into -- its "chunks" -- applied
    uniformly so splitting never needs a single-fragment special case) and full per-fragment provenance (document, page,
    resource) is recorded in `extra["sources"]`, which model.py serializes
    straight into the concept's YAML frontmatter -- this is what makes
    every concept file state its own document source."""
    fragments = sorted(fragments, key=_page_of)
    sources = [{"document": _document_name(f.resource), "page": _page_of(f), "resource": f.resource} for f in fragments]
    body = "\n\n".join(
        f"## From [{s['document']}, page {s['page']}]({f.resource})\n\n{f.body}"
        for s, f in zip(sources, fragments)
    )

    tags: list[str] = []
    for f in fragments:
        for t in f.tags:
            if t not in tags:
                tags.append(t)

    return Concept(
        type=fragments[0].type, title=fragments[0].title, body=body,
        description=fragments[0].description, resource=fragments[0].resource, tags=tags,
        extra={"source_pages": [s["page"] for s in sources], "sources": sources},
    )


BUNDLE_ARCHIVE_DIR = BUNDLE_DIR / "_archive"


def _archive_existing_bundle(bundle_dir: Path) -> Path | None:
    """Move a ticker's current bundle to
    BUNDLE_ARCHIVE_DIR/<TICKER>/<YYYY-MM-DD_HHMMSS>/ (stamped with when that
    bundle was BUILT, i.e. its index.md's mtime) so a rebuild never
    overwrites it. Kept outside the live bundle folder so load_bundle()'s
    rglob never picks archived concepts up. Returns the archive path, or
    None if there was nothing to archive."""
    if not bundle_dir.exists():
        return None
    index = bundle_dir / "index.md"
    built_at = (index if index.exists() else bundle_dir).stat().st_mtime
    stamp = datetime.fromtimestamp(built_at).strftime("%Y-%m-%d_%H%M%S")
    target = BUNDLE_ARCHIVE_DIR / bundle_dir.name / stamp
    n = 2
    while target.exists():
        target = BUNDLE_ARCHIVE_DIR / bundle_dir.name / f"{stamp}-{n}"
        n += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(bundle_dir), str(target))
    print(f"  [build_bundle] archived previous bundle -> {target}")
    return target


def _backfill_missing_headers(concepts: list[Concept], documents: list[str]) -> list[Concept]:
    """Guarantee all len(HEADER_TITLES) headers exist as concept files, even
    ones no page in any source document had substantive content on --
    summary_agent reads every header's concept file, so each must exist. Used by "smart" and "smart_watchlist_only" only -- see
    build_ticker_bundle. `documents` (filenames only, for the placeholder's
    body text) is every document the bundle was built from -- there's no
    single page to cite for something absent from all of them."""
    present = {c.title for c in concepts}
    backfilled = list(concepts)
    docs_label = ", ".join(documents) if documents else "the ingested documents"
    for _, title in PRIORITY_CONCEPTS:
        if title not in present:
            backfilled.append(Concept(
                type=WATCHLIST_TYPE, title=title,
                body=f"No page in {docs_label} was found to substantively discuss {title}.",
                description="Not addressed in the ingested documents.",
                resource="", tags=[], extra={"source_pages": [], "sources": []},
            ))
    return backfilled


def _extract_smart_concepts(contents: list[DocumentContent], ticker: str, mode: str, max_workers: int) -> list[Concept]:
    """Shared per-page LLM extraction for "smart" and "smart_watchlist_only"
    -- only the raw-concept post-processing differs (see the drop_off_watchlist
    branch below). Runs over every document in `contents` (one company's
    full folder, not just one file) and merges checklist-header matches
    together ACROSS documents as well as pages, so e.g. a header discussed
    in both the annual report and a broker note becomes one concept file
    citing both."""
    drop_off_watchlist = mode != "smart"
    raw_concepts: list[Concept] = []

    for content in contents:
        doc_name = _document_name(content.source_uri)
        report_name = f"{ticker} - {doc_name}"
        pages_with_text = [p for p in content.pages if p.text.strip()]
        print(f"[build_bundle] {doc_name}: extracting from {len(pages_with_text)} page(s), "
              f"{min(max_workers, len(pages_with_text)) if pages_with_text else 0} at a time (mode={mode})...")

        results: dict[int, list[_ConceptOut]] = {}
        # ThreadPool carries the trace context into each thread (app/tracing.py).
        with ThreadPool(max_workers=max(1, min(max_workers, len(pages_with_text) or 1))) as ex:
            futures = {ex.submit(extract_page, p, report_name, mode, content.source_uri): p for p in pages_with_text}
            for fut in as_completed(futures):
                page = futures[fut]
                try:
                    results[page.page_number] = fut.result(timeout=120)
                except Exception as e:
                    print(f"  WARNING: page {page.page_number} failed: {e}")
                    results[page.page_number] = []

        for page_number in sorted(results):
            for item in results[page_number]:
                if not item.title.strip() or not item.body.strip() or _is_vacuous(item.body):
                    continue
                matched_title = _TITLE_LOOKUP.get(item.title.strip().lower())
                if matched_title is not None:
                    item_type, item_title = WATCHLIST_TYPE, matched_title
                elif drop_off_watchlist:
                    continue  # hard enforcement for smart_watchlist_only, see okf/smart_build.py's same drop
                else:
                    item_type, item_title = item.type.strip() or "Concept", item.title.strip()
                raw_concepts.append(Concept(
                    type=item_type, title=item_title, body=item.body.strip(),
                    description=item.description.strip(),
                    resource=f"{content.source_uri}#page={page_number}",
                    tags=[t.strip() for t in item.tags if t.strip()],
                ))

    print(f"[build_bundle] {len(raw_concepts)} concept fragment(s) extracted across {len(contents)} document(s); merging...")

    # Checklist-header matches fold together across pages AND documents into
    # one file per header; anything else "smart" mode extracted is already
    # 1:1 with its own page and just gets that single page wrapped (via
    # _merge_fragments's single-fragment path) for a consistent format.
    groups: dict[str, list[Concept]] = defaultdict(list)
    passthrough: list[Concept] = []
    watchlist_titles = set(HEADER_TITLES)
    for c in raw_concepts:
        (groups[c.title] if c.title in watchlist_titles else passthrough).append(c)

    concepts = [_merge_fragments([c]) for c in passthrough]
    concepts += [_merge_fragments(fragments) for fragments in groups.values()]
    return concepts


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


def _iter_sections(content: DocumentContent, max_level: int) -> list[dict]:
    """Walk every page's markdown line-by-line and split it into sections at
    each heading of level <= max_level. Any content before the first
    qualifying heading is kept as a leading "Overview" section. Ported from
    OKF Wiki Builder V3.0.8's okf/quick_build.py."""
    sections: list[dict] = []
    current = {"title": "Overview", "level": 0, "page": None, "lines": []}
    started = False

    for page in content.pages:
        for line in page.text.splitlines():
            m = _HEADING_RE.match(line)
            if m and len(m.group(1)) <= max_level:
                if started or current["lines"]:
                    sections.append(current)
                current = {"title": m.group(2), "level": len(m.group(1)), "page": page.page_number, "lines": []}
                started = True
            else:
                if current["page"] is None:
                    current["page"] = page.page_number
                current["lines"].append(line)

    if current["lines"] or not sections:
        sections.append(current)

    return sections


def _extract_quick_concepts(contents: list[DocumentContent], max_heading_level: int) -> list[Concept]:
    """No LLM calls: split into concepts at markdown heading boundaries.
    Ported from OKF Wiki Builder V3.0.8's okf/quick_build.py, adapted to
    wrap each section in the same "## From [DocName, page N]" format the
    other two modes use (see _merge_fragments), since a quick-built section
    is still exactly one page's content -- and to run over every document
    in `contents`, not just one file."""
    concepts = []
    for content in contents:
        sections = _iter_sections(content, max_heading_level)
        print(f"[build_bundle] {_document_name(content.source_uri)}: split into {len(sections)} section(s) "
              f"at heading level <= {max_heading_level} (mode=quick, no LLM calls)...")

        for sec in sections:
            body = "\n".join(sec["lines"]).strip()
            if not body:
                continue
            description = next(
                (line.strip() for line in sec["lines"] if line.strip() and not _HEADING_RE.match(line)), ""
            )[:160]
            page = sec["page"] or 1
            concepts.append(Concept(
                type="Section", title=sec["title"], body=body, description=description,
                resource=f"{content.source_uri}#page={page}",
            ))
    return [_merge_fragments([c]) for c in concepts]


def build_ticker_bundle(
    ticker: str, contents: list[DocumentContent], company_name: str = "",
    mode: str = "smart_watchlist_only", max_workers: int | None = None,
) -> Path:
    """Build ticker's OKF bundle from EVERY document in `contents` (a
    company's whole document folder -- see ingestion/fetch_and_ingest_batch.py
    and ingestion/doc_parser.py) and write it to data/bundles/<TICKER>/ in
    one pass. `mode` is one of "quick", "smart", "smart_watchlist_only"
    (default) -- see the module docstring. "smart" and
    "smart_watchlist_only" guarantee the checklist-header concepts exist,
    for summary_agent, which reads the bundle header by header;
    "quick" skips that guarantee -- a quick-built bundle's sections are
    named after whatever headings the source documents happen to have, so
    backfilling placeholder headers alongside them would just add 5
    near-certainly-empty files, not a real guarantee that means anything.

    Building from every document in one pass (rather than once per
    document) matters for two reasons: a checklist header discussed in more
    than one document gets merged into a single concept file citing all of
    them instead of the later document's build silently overwriting the
    earlier one's, and the OKF bundle can state, per concept and at the
    bundle root (see the "Sources" concept below), exactly which source
    document(s) it came from."""
    if not contents:
        raise ValueError(f"build_ticker_bundle({ticker!r}): no documents given")
    max_workers = max_workers or CONCEPT_EXTRACTION_MAX_WORKERS
    doc_names = [_document_name(c.source_uri) for c in contents]

    if mode == "quick":
        concepts = _extract_quick_concepts(contents, QUICK_MAX_HEADING_LEVEL)
    elif mode in ("smart", "smart_watchlist_only"):
        concepts = _extract_smart_concepts(contents, ticker, mode, max_workers)
        concepts = _backfill_missing_headers(concepts, doc_names)
    else:
        raise ValueError(f"Unknown mode: {mode!r} (expected 'quick', 'smart', or 'smart_watchlist_only')")

    print(f"[build_bundle] {ticker}: {len(concepts)} concept(s) after merge"
          f"{'+backfill' if mode != 'quick' else ''} from {len(contents)} document(s) "
          f"({'all ' + str(len(HEADER_TITLES)) + ' checklist headers guaranteed present' if mode != 'quick' else 'no checklist-header guarantee in quick mode'})")

    # Bundle-level provenance, on top of every concept's own per-source
    # `sources` frontmatter (see _merge_fragments): a "Sources" concept at
    # the bundle root listing every document ingested, so the OKF bundle
    # states its provenance both per-concept and as a whole.
    sources_body = "\n".join(
        f"- **{name}** ({c.document_type}, {c.publication_year or 'year unknown'}) -- `{c.source_uri}`"
        for name, c in zip(doc_names, contents)
    )
    concepts.append(Concept(
        type="Meta", title="Sources", path="sources",
        body=f"Documents this bundle was built from:\n\n{sources_body}",
        description="Source documents and provenance for this bundle.",
    ))

    used_paths: set[str] = set()
    for concept in concepts:
        if concept.path:  # "sources" above already has its final root-level path
            used_paths.add(concept.path)
            continue
        type_slug, title_slug = slugify(concept.type), slugify(concept.title)
        base, n = f"{type_slug}/{title_slug}", 2
        path = base
        while path in used_paths:
            path = f"{base}-{n}"
            n += 1
        used_paths.add(path)
        concept.path = path

    bundle_dir = BUNDLE_DIR / ticker.upper()
    # A re-ingest (--force) rebuilds the bundle from scratch rather than
    # writing over it in place -- BundleWriter only ever writes files, never
    # deletes, so a prior run's concept files would otherwise survive a
    # header rename/removal (e.g. questions.yaml's watchlist changing) as
    # orphaned .md files that summary_agent would still pick up as concepts. The prior build is archived
    # rather than deleted, so earlier bundles can still be compared against.
    _archive_existing_bundle(bundle_dir)
    writer = BundleWriter(bundle_dir)
    type_names: dict[str, str] = {}
    for concept in concepts:
        writer.write_concept(concept)
        if "/" in concept.path:
            type_slug = concept.path.split("/", 1)[0]
            type_names.setdefault(type_slug, concept.type)
    for type_slug, type_name in sorted(type_names.items()):
        writer.register_subdirectory(".", type_slug, title=type_name)
    writer.log(f"Built (mode={mode}) from {', '.join(doc_names)} ({len(concepts)} concept(s)).")
    writer.finalize(bundle_title=company_name or ticker)

    return bundle_dir
