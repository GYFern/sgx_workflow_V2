"""Phase 2: pull evaluation-unit runs out of LangSmith as compact records.

A weekly run is one large trace (hundreds of Gemini calls), so the unit of
evaluation is a child run, not the root: each `sgx_tracing.unit` the agents
mark (one summary answer, one analyst call, one report page...). They're
listed with `is_root=False` filtered by run name.

Each record keeps: inputs, outputs, latency, error, the child LLM/tool runs
(model, tokens, error) and the run's metadata (workflow run, git commit).
`view()` reshapes a record into the fields the scorers read -- question,
answer, contexts, cited pages -- which also map straight onto DeepEval's
LLMTestCase (input, actual_output, retrieval_context).
"""

import dataclasses
import datetime
import functools
import re
import threading
import time
import urllib.parse
import urllib.request

from . import config, smithdb


@dataclasses.dataclass
class Record:
    unit: str
    run_id: str
    trace_id: str
    inputs: dict
    outputs: dict
    error: str | None = None
    latency_ms: float | None = None
    start_time: str = ""
    metadata: dict = dataclasses.field(default_factory=dict)
    children: list[dict] = dataclasses.field(default_factory=list)  # LLM / tool runs inside the unit
    scores: dict = dataclasses.field(default_factory=dict)          # filled by score.py
    verdict: dict = dataclasses.field(default_factory=dict)         # filled by score.py
    already_scored: bool = False
    pattern: str = ""                                               # sub-pattern, filled by patterns.cluster()
    project_id: str = ""                                            # LangSmith project (session) id, for run links

    @property
    def ticker(self) -> str:
        """The ticker the record is about ("" if its inputs don't name one)."""
        return str(self.inputs.get("ticker") or "")

    @property
    def workflow_run(self) -> str:
        """The workflow run (thread id) that produced the record ("" if not run by the orchestrator)."""
        return str(self.metadata.get("workflow_run_id") or "")

    @property
    def report(self) -> str:
        """The annual report (or company, for summary/analyst units) the record is about: V3 units
        name the report, the others the ticker. Tests are spread and split by it, since pages
        and questions from the same report are near-duplicates."""
        return str(self.inputs.get("report") or self.ticker or "")

    def label(self) -> str:
        """Short description for reports."""
        i = self.inputs
        if self.unit == "summary.answer":
            return f"{self.ticker} · {i.get('question', '')[:80]}"
        if self.unit == "analyst.call":
            return f"{self.ticker} · {i.get('kind', '')}"
        if self.unit == "v3.page":
            return f"{i.get('report', self.ticker)} · page {i.get('page_number')}"
        if self.unit == "v3.image":
            return f"{i.get('report', self.ticker)} · page {i.get('page_number')} · image {i.get('image_id', '')[:24]}"
        return self.ticker or self.unit


# The fields of the LLM runs inside a unit that _attach_children reads (their own tokens: an LLM
# run's usage is its own, so v2's "no child totals" change doesn't affect it).
_CHILD_FIELDS = ["ID", "NAME", "RUN_TYPE", "ERROR", "OUTPUTS", "EXTRA", "METADATA", "PARENT_RUN_IDS",
                 "PROMPT_TOKENS", "COMPLETION_TOKENS"]


def _client():
    """A LangSmith client (imported here so the module loads without langsmith)."""
    from langsmith import Client
    return Client()


def _record(run, unit: str) -> Record:
    """A Record from one LangSmith run of `unit` (a v2 run from smithdb.query_runs, fields
    smithdb.RUN_FIELDS): inputs, outputs, error, latency, metadata, its project, and whether an
    earlier loop already scored it. Fields the query didn't select come back empty."""
    start, end = getattr(run, "start_time", None), getattr(run, "end_time", None)
    latency = (end - start).total_seconds() * 1000 if end and start else None
    extra = getattr(run, "extra", None) or {}
    return Record(
        unit=unit, run_id=str(run.id), trace_id=str(getattr(run, "trace_id", None) or run.id),
        inputs=getattr(run, "inputs", None) or {}, outputs=getattr(run, "outputs", None) or {},
        error=getattr(run, "error", None), latency_ms=latency, start_time=start.isoformat() if start else "",
        metadata=getattr(run, "metadata", None) or extra.get("metadata") or {},
        already_scored="eval.combined" in (getattr(run, "feedback_stats", None) or {}),
        project_id=str(getattr(run, "project_id", None) or ""),
    )


def collect(units=config.UNITS, days: float = 7, thread: str | None = None, wait: bool = False) -> list[Record]:
    """Unit runs from the last `days` in the project, optionally only those
    from one workflow run (`thread`). With `wait`, retry for a few minutes
    when nothing has arrived yet -- LangSmith ingests runs with a short lag."""
    client = _client()
    start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    for attempt in range(6 if wait else 1):
        records = []
        for unit in units:
            runs = smithdb.query_runs(client, config.PROJECT, is_root=False, filter=f'eq(name, "{unit}")',
                                      since=start)
            n = len(records)
            for run in runs:
                rec = _record(run, unit)
                if thread is None or rec.workflow_run == thread:
                    records.append(rec)
            if len(units) > 1:
                print(f"    [{datetime.datetime.now():%H:%M:%S}] {unit}: {len(records) - n}", flush=True)
        if records or not wait:
            break
        print(f"  no traced units for {thread or 'this period'} yet; waiting for LangSmith ({attempt + 1}/6)...")
        time.sleep(30)
    _attach_children(client, records)
    return records


def _attach_children(client, records: list[Record]) -> None:
    """The LLM and tool runs inside each unit -- one query per trace, not
    one per unit (a weekly trace holds thousands of runs). Each LLM run is attached to the
    record that is its direct parent (the last of its parent_run_ids, which list root first)."""
    by_id = {r.run_id: r for r in records}
    traces = {r.trace_id: r.project_id for r in records}
    if len(traces) > 1:
        print(f"    reading the LLM calls inside {len(traces)} traces...", flush=True)
    for trace_id, project in traces.items():
        if not project:
            continue
        for run in smithdb.trace_runs(client, trace_id, project, filter='eq(run_type, "llm")', fields=_CHILD_FIELDS):
            parent = by_id.get(str((run.parent_run_ids or [None])[-1]))
            if parent is None:
                continue
            usage = (run.outputs or {}).get("usage_metadata") or {}
            parent.children.append({
                "name": run.name, "run_type": str(run.run_type or "").lower(), "error": run.error,
                "model": (run.metadata or (run.extra or {}).get("metadata") or {}).get("ls_model_name", ""),
                "input_tokens": usage.get("input_tokens") or run.prompt_tokens,
                "output_tokens": usage.get("output_tokens") or run.completion_tokens,
            })


def human_decisions(days: float = 7, thread: str | None = None) -> list[Record]:
    """Your checkpoint answers (shortlist, upload, ingest, watchlist)."""
    return collect(units=(config.HUMAN_UNIT,), days=days, thread=thread)


def from_io(unit: str, inputs: dict, outputs: dict) -> Record:
    """A record for an offline regression test (Phase 5/6): same scorers,
    no LangSmith run behind it."""
    return Record(unit=unit, run_id="", trace_id="", inputs=inputs or {}, outputs=outputs or {})


# ------------------------------------------------------------------ views

_SUP_RE = re.compile(r"<sup>\[([\d,\s]+)\]</sup>")
_SOURCE_RE = re.compile(r"^\[?(?P<doc>.+?),\s*p\.\s*(?P<page>\d+)\]?(?:\(.*\))?$")
NO_EVIDENCE_PREFIXES = ("_The classified chunks don't answer", "_No chunks were classified")


def _plain(text: str) -> str:
    """Answer text with <sup>[1, 2]</sup> markers shown as [1, 2]."""
    return _SUP_RE.sub(lambda m: f" [{m.group(1)}]", text or "").strip()


def summary_view(rec: Record) -> dict:
    """question, answer, contexts (chunk texts), and claims: each sentence
    fragment ending in a footnote, with the texts of the pages it cites."""
    i, o = rec.inputs, rec.outputs
    chunks = i.get("chunks") or []
    answer = o.get("answer", "") or ""
    sources = []
    for s in o.get("sources") or []:
        m = _SOURCE_RE.match(s.strip())
        sources.append((m["doc"].strip("[ "), int(m["page"])) if m else (s, None))
    claims, last = [], 0
    for m in _SUP_RE.finditer(answer):
        text = answer[last:m.start()]
        text = re.split(r"(?<=[.;:])\s+", text.strip())[-1] if text.strip() else text  # the clause before the marker
        cited, pages = [], []
        for n in (int(x) for x in re.findall(r"\d+", m.group(1))):
            if 1 <= n <= len(sources):
                doc, page = sources[n - 1]
                pages.append(f"{doc}, p. {page}")
                cited += [c["text"] for c in chunks if c.get("document") == doc and str(c.get("page")) == str(page)]
        claims.append({"claim": _plain(text), "footnotes": m.group(1), "cited": pages, "cited_texts": cited})
        last = m.end()
    return {"question": i.get("question", ""), "answer": _plain(answer), "contexts": [c.get("text", "") for c in chunks],
            "sources": sources, "claims": claims, "chunks": chunks, "pages": _pages(chunks),
            "no_evidence": answer.strip().startswith(NO_EVIDENCE_PREFIXES),
            "error": answer.strip().startswith("_Error")}


def _pages(chunks: list[dict]) -> dict[str, str]:
    """Every page the summariser was given: {"Doc.pdf, p. 12": its chunks' text}."""
    out: dict[str, list[str]] = {}
    for c in chunks:
        out.setdefault(f"{c.get('document')}, p. {c.get('page')}", []).append(c.get("text", ""))
    return {label: "\n".join(texts) for label, texts in out.items()}


def analyst_view(rec: Record) -> dict:
    """The text the analyst wrote for this call, and the evidence it was given."""
    o, kind = rec.outputs, rec.inputs.get("kind", "")
    if kind in ("management", "business"):
        parts = [f"{it.get('finding', '')} {it.get('reasoning', '')}" for it in o.get("items") or []]
        parts.append(o.get("pillar_summary", ""))
    elif kind == "quant":
        parts = [o.get("valuation_analysis", ""), o.get("numbers_analysis", "")]
        parts += [c.get("comment", "") for c in o.get("category_comments") or []]
        parts += [c.get("comment", "") for c in o.get("line_item_comments") or []]
    else:  # verdict
        parts = [o.get("rationale", "")] + list(o.get("strengths") or []) + list(o.get("concerns") or [])
    answer = "\n".join(p for p in parts if p and p.strip())
    return {"kind": kind, "question": f"{kind} analysis for {rec.ticker}", "answer": answer,
            "contexts": [rec.inputs.get("user_content", "")], "items": o.get("items") or [],
            "claims": analyst_claims(rec.inputs.get("user_content", ""), answer)}


MAX_ANALYST_CLAIMS = 40   # cited claims judged per analyst call (one GPT-5.6-luna call either way)


def cited_segments(text: str, last_sentence: bool = False) -> list[tuple[str, list[tuple[str, int]]]]:
    """[(text, [(document, page), ...])]: each stretch of text and the page
    reference that closes it, as in "... 65.84% (Thai Bev AR 2025.pdf, p. 123)."
    Split at the references. With `last_sentence`, a stretch is cut to the
    sentence the reference closes, so uncited text before it (the analyst's
    reasoning, a finding with no reference) isn't counted as part of the
    claim. References without a document are skipped."""
    from .checks import _PAREN, _page_refs, _sentences   # checks imports this module
    out, start = [], 0
    for m in _PAREN.finditer(text or ""):
        refs = [(d, p) for d, p in _page_refs(m.group(0)) if d]
        if not refs:
            continue
        segment = text[start:m.start()]
        segment = re.split(r"\n#+ [^\n]*\n", segment)[-1].strip(" .;:,\n")   # drop "### question" headings
        if last_sentence and segment:
            # Abbreviation-aware ("Mr.", "Pte. Ltd."), and splits at line breaks.
            segment = (_sentences(segment) or [segment])[-1].strip(" .;:,\n")
        if segment:
            out.append((segment[-600:], refs))
        start = m.end()
    return out


def analyst_claims(user_content: str, answer: str) -> list[dict]:
    """For the analyst's citation accuracy: each cited claim in its output,
    with the evidence it cites -- the summary-report sentences in its input
    tagged with the same (document, page). The analyst never sees the
    report's pages, only those sentences, so that is what its citation can
    be checked against (whether the summary cited the report correctly is the
    summary's own citation_accuracy)."""
    evidence: dict[tuple[str, int], list[str]] = {}
    for segment, refs in cited_segments(user_content):
        for ref in refs:
            evidence.setdefault(ref, [])
            if segment not in evidence[ref]:
                evidence[ref].append(segment)
    claims = []
    # The evidence keeps whole stretches (more context can only help the judge); the
    # claims are cut to the cited sentence, so the analyst's reasoning isn't judged as cited.
    for segment, refs in cited_segments(answer, last_sentence=True)[:MAX_ANALYST_CLAIMS]:
        cited = [f"[{d}, p. {p}] {s}" for d, p in refs for s in evidence.get((d, p), [])]
        claims.append({"claim": segment, "cited": [f"{d}, p. {p}" for d, p in refs], "cited_texts": cited})
    return claims


DECORATIVE = "Decorative graphic -- no data."            # V3's fixed answers (Research_Agent_V3 pdf_parser.py)
UNCLEAR = "Image unclear -- cannot reliably describe."


@functools.lru_cache(maxsize=2)
def _ocr_images(pdf_hash: str) -> dict:
    """{(page_number, image_id): base64 JPEG} for one document, from V3's OCR
    cache (data/ocr_cache/<pdf_hash>.json). A big report's cache is tens of
    MB, so only the last two documents are kept in memory."""
    import json
    path = config.V3_OCR_CACHE / f"{pdf_hash}.json"
    if not pdf_hash or not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {(i + 1, img_id): b64 for i, page in enumerate(raw.get("raw_pages") or [])
            for img_id, b64 in ((page.get("markdown") or {}).get("images") or {}).items()}


_IMAGE_LOCK = threading.Lock()


def image_view(rec: Record) -> dict:
    """One image description and the image it describes (None if V3's OCR
    cache no longer has it). `kind` is "decorative", "unclear" or "described"."""
    i = rec.inputs
    description = str(rec.outputs.get("description", "") or "")
    kind = ("decorative" if description.strip().startswith(DECORATIVE[:18])
            else "unclear" if description.strip().startswith(UNCLEAR[:13]) else "described")
    image = i.get("image_b64")   # a regression test carries its image frozen in
    if not image:
        with _IMAGE_LOCK:   # images are judged in parallel; load each cache file once
            image = _ocr_images(i.get("pdf_hash", "")).get((i.get("page_number"), i.get("image_id")))
    return {"description": description, "kind": kind, "image_b64": image,
            "page_number": i.get("page_number"), "image_id": i.get("image_id", "")}


def page_view(rec: Record) -> dict:
    """The page text and the concept fragments extracted from it. `answer` is the
    fragment bodies only: a fragment's title is the checklist concept it was filed
    under (a classification label, e.g. "Remuneration"), not a statement about the
    page, so it isn't judged for faithfulness; `titles` keeps them."""
    concepts = rec.outputs.get("concepts") or []
    return {"question": f"Extract checklist concepts from page {rec.inputs.get('page_number')}",
            "answer": "\n\n".join(c.get("body", "") for c in concepts if c.get("body")),
            "titles": [c.get("title", "") for c in concepts],
            "contexts": [rec.inputs.get("text", "")], "concepts": concepts,
            "pdf_path": _uri_to_path(rec.inputs.get("source_uri", "")), "page_number": rec.inputs.get("page_number")}


def _uri_to_path(uri: str) -> str:
    """The local path of a file:// URI ("" for anything else)."""
    if not uri.startswith("file:"):
        return ""
    return urllib.request.url2pathname(urllib.parse.urlparse(uri).path)
