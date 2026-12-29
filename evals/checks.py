"""Phase 3, layer 1: code-based checks. Fast, free and exact; they run on
every record before any LLM judge.

Each check returns (score, comment); score 1.0 = pass, 0.0 = fail, a
fraction for rates, None = not applicable. Checks in GATING decide pass /
fail; the rest are recorded for information only.
"""

import datetime
import functools
import json
import logging
import re
import threading
import unicodedata
from collections import Counter

from . import config, records

Result = tuple[float | None, str]

ASSESSMENTS = ("Desirable", "Partly desirable", "Undesirable", "Insufficient evidence")
_PAGE_REF = re.compile(r"\bp{1,2}\.\s?\d+")
_VACUOUS = re.compile(
    r"\b(not (?:found|present|available|discussed|mentioned)\b.{0,20}\bpage|"
    r"no (?:information|details|content|data)\b.{0,20}\b(?:found|available|provided)|"
    r"is not (?:present|found|discussed|mentioned)\b)", re.IGNORECASE)  # same rule as V3's build_bundle.py
_NUMBER = re.compile(r"\d[\d,]*\.?\d*")


def _ok(passed: bool, comment: str = "") -> Result:
    """A pass/fail check result: (1.0 or 0.0, comment)."""
    return (1.0 if passed else 0.0), comment


def _numbers(text: str) -> set[str]:
    """Numbers worth comparing: 3+ digits or with a decimal point, commas removed."""
    out = set()
    for n in _NUMBER.findall(text or ""):
        n = n.replace(",", "").rstrip(".")
        if len(n.replace(".", "")) >= 3 or "." in n:
            out.add(n)
    return out


# ------------------------------------------------------------------ summary

def summary_checks(rec) -> dict[str, Result]:
    """Code checks for one summary answer: no error, citations present, cited pages among the
    chunks it was given. Returns {metric: (score | None, comment)}; an answer with no
    evidence gets only code.no_evidence (nothing to check).
    """
    v = records.summary_view(rec)
    out = {"code.no_error": _ok(not rec.error and not v["error"], rec.error or ("summariser error" if v["error"] else ""))}
    if v["no_evidence"]:
        # "Nothing answers this" is a valid answer; it's a recall question for
        # V3/classification (needs a golden set), not a summary failure.
        out["code.no_evidence"] = (None, "no chunks answered this question")
        return out
    out["code.citations_present"] = _ok(bool(v["sources"]) and bool(v["claims"]),
                                        "" if v["sources"] else "answer has no citations")
    bad = [s for s in v["sources"] if s[1] is None or
           not any(c.get("document") == s[0] and str(c.get("page")) == str(s[1]) for c in v["chunks"])]
    out["code.citations_resolve"] = _ok(not bad, f"sources not among the input chunks: {bad}" if bad else "")
    out["code.citation_coverage"] = citation_coverage(rec.outputs.get("answer", "") or "", records._SUP_RE.search)
    return out


# Abbreviations a full stop doesn't end a sentence after ("Mr. Charoen", "Pte. Ltd. is").
_ABBREV = {"mr", "mrs", "ms", "dr", "prof", "st", "no", "nos", "co", "ltd", "inc", "corp", "pte", "plc", "bhd",
           "sdn", "pcl", "vs", "approx", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct",
           "nov", "dec", "e.g", "i.e", "etc", "fig", "p", "pp", "vol", "jr", "sr"}


def _sentences(text: str) -> list[str]:
    """Split text into sentences: at line breaks, and at ". ", "! ", "? " followed by a capital,
    a digit or a bracket, but not after a known abbreviation ("Mr.", "Pte. Ltd.", "p.") or a
    single capital letter (an initial, "A. Smith"). Markdown bullets and headings are left on
    their own lines. Returns the non-empty sentences, stripped."""
    out = []
    for line in re.split(r"\n+", text or ""):
        start = 0
        for m in re.finditer(r"[.!?](?:</sup>|\))?\s+(?=[A-Z0-9(\"'“])", line):
            before = re.findall(r"([A-Za-z.]+)\.?$", line[start:m.start() + 1].rstrip("."))
            word = before[-1].lower().rstrip(".") if before else ""
            if m.group(0)[0] == "." and (word in _ABBREV or re.fullmatch(r"[a-z]", word)):
                continue
            out.append(line[start:m.end()].strip())
            start = m.end()
        out.append(line[start:].strip())
    return [s for s in out if s]


def citation_coverage(text: str, is_cited, limit: int = 5) -> Result:
    """Information only: the share of factual sentences in `text` that carry a citation.
    `is_cited(sentence)` says whether one does (a summary's <sup>[n]</sup> marker, an analyst's
    "(doc.pdf, p. N)"). Factual = at least 4 words of 3+ letters, or a number; headings
    ("# ...", a short line ending in ":") don't count. Returns (share 0-1 | None, comment listing
    up to `limit` uncited sentences, those with numbers first); None if there are no factual
    sentences. The other citation checks only look at citations that are there; this one
    catches claims with none."""
    factual = []
    for s in _sentences(text):
        plain = re.sub(r"<sup>.*?</sup>|<[^<>]+>|[*_`#>]", "", s).strip(" -•")
        if plain.endswith(":") and len(plain) < 80:
            continue
        has_num = bool(re.search(r"\d", _PAREN.sub("", plain)))
        if has_num or len(re.findall(r"[A-Za-z]{3,}", plain)) >= 4:
            factual.append((s, plain, has_num))
    if not factual:
        return None, "no factual sentences"
    uncited = [(plain, has_num) for s, plain, has_num in factual if not is_cited(s)]
    score = round(1 - len(uncited) / len(factual), 3)
    if not uncited:
        return score, ""
    with_num = sum(1 for _, n in uncited if n)
    shown = [f"'{p[:140]}{'...' if len(p) > 140 else ''}'" for p, _ in sorted(uncited, key=lambda x: not x[1])[:limit]]
    return score, (f"{len(uncited)} of {len(factual)} factual sentences have no citation"
                   f"{f' ({with_num} with numbers)' if with_num else ''}: " + "; ".join(shown))


# ------------------------------------------------------------------ analyst

def analyst_checks(rec) -> dict[str, Result]:
    """Code checks for one analyst call, by its kind: assessments valid and findings cited
    (management / business), complete (quant / verdict), cited pages in the evidence.
    Returns {metric: (score | None, comment)}.
    """
    o, kind = rec.outputs, rec.inputs.get("kind", "")
    out = {"code.no_error": _ok(not rec.error and "_shape_error" not in o, rec.error or o.get("_shape_error", ""))}
    if kind in ("management", "business"):
        items = o.get("items") or []
        invalid = [it.get("assessment") for it in items if it.get("assessment") not in ASSESSMENTS]
        out["code.assessments_valid"] = _ok(bool(items) and not invalid,
                                            f"invalid assessments: {invalid}" if invalid else ("" if items else "no items"))
        # "(Yahoo Finance)" cites the figures computed in code (the management
        # call's financial context), which have no page.
        uncited = [it.get("guideline_question", "")[:60] for it in items
                   if it.get("assessment") != "Insufficient evidence"
                   and not (_PAGE_REF.search(it.get("finding", "")) or _YAHOO.search(it.get("finding", "")))]
        out["code.findings_cited"] = _ok(not uncited, f"findings without a page reference: {uncited}" if uncited else "")
        # Within each finding, every factual sentence should carry its own reference.
        findings = "\n".join(it.get("finding", "") for it in items if it.get("assessment") != "Insufficient evidence")
        out["code.citation_coverage"] = citation_coverage(findings, lambda s: bool(_page_refs(s) or _YAHOO.search(s)))
    elif kind == "quant":
        out["code.complete"] = _ok(bool(o.get("valuation_analysis")) and bool(o.get("line_item_comments")),
                                   "missing valuation analysis or line-item comments")
    elif kind == "verdict":
        out["code.complete"] = _ok(bool(o.get("rationale")) and bool(o.get("strengths") or o.get("concerns")),
                                   "missing rationale, strengths or concerns")
    out["code.findings_pages_resolve"] = findings_pages_resolve(rec.inputs.get("user_content", ""), o)
    return out


_PAREN = re.compile(r"\(([^()]*\bpp?\.\s?\d[^()]*)\)")              # "(Thai Bev AR 2025.pdf, p. 76; ...)"
_YAHOO = re.compile(r"\(\s*Yahoo Finance\s*\)", re.I)                 # the analyst's citation for figures from code
# Pages: one, a range, or a comma list of either ("pp. 2, 6, 107", "pp. 19-21, 30"; from 2026-12-07).
_DOC_PAGE = re.compile(r"^\s*(?P<doc>.+?\.[A-Za-z]{2,5}),\s*pp?\.\s?"
                       r"(?P<pages>\d+(?:\s*[-–]\s*\d+)?(?:\s*,\s*\d+(?:\s*[-–]\s*\d+)?)*)\s*$")
_BARE_PAGE = re.compile(r"\bpp?\.\s?(\d+)(?:\s*[-–]\s*(\d+))?")


def _page_refs(text: str) -> list[tuple[str | None, int]]:
    """Page references as (document, page): "(Thai Bev AR 2025.pdf, p. 76; ...)"
    gives one per part, and "(Doc.pdf, pp. 2, 6, 107)" one per listed page; a bare "p. 76" or "pp. 12-13" gives (None, page).
    Pages here are the summary report's labels -- positions in the file."""
    refs = []
    for group in _PAREN.findall(text or ""):
        for part in group.split(";"):
            m = _DOC_PAGE.match(part)
            if m:
                for piece in m["pages"].replace("–", "-").split(","):
                    a, _, b = piece.strip().partition("-")
                    refs += [(m["doc"].strip(), p) for p in range(int(a), int(b or a) + 1)]
            else:
                for a, b in _BARE_PAGE.findall(part):
                    refs += [(None, p) for p in range(int(a), int(b or a) + 1)]
    for a, b in _BARE_PAGE.findall(_PAREN.sub(" ", text or "")):   # "see p. 64" outside brackets
        refs += [(None, p) for p in range(int(a), int(b or a) + 1)]
    return refs


def findings_pages_resolve(user_content: str, outputs: dict) -> Result:
    """Every page the analyst cites must be a page in the evidence it was
    given (the summary report's page references) -- the analyst's version of
    the summary's citations_resolve. Catches invented pages and printed folio
    numbers copied from the text instead of the evidence's labels. A bare
    "p. N" passes if any evidence document has page N."""
    cited = _page_refs(json.dumps(outputs, ensure_ascii=False))
    if not cited:
        return None, "no page references in the output"
    evidence = set(_page_refs(user_content))
    evidence_pages = {p for _, p in evidence}
    if not evidence:
        return 0.0, f"cites {len(cited)} page(s) but the evidence has no page references"
    bad = sorted({(d, p) for d, p in cited
                  if (d is not None and (d, p) not in evidence) or (d is None and p not in evidence_pages)},
                 key=lambda x: (x[0] or "", x[1]))
    return _ok(not bad, "pages not in the evidence: " + "; ".join(f"{d + ', ' if d else ''}p. {p}" for d, p in bad[:8])
               if bad else "")


# ------------------------------------------------------------------ V3 page

def page_checks(rec) -> dict[str, Result]:
    """Code checks for one V3 page: no error, page label matches the PDF, no vacuous
    fragments, and the OCR text against the PDF's text layer -- numbers both ways (number coverage
    under its own, stricter metric on table pages), word precision and coverage (coverage not
    scored on brand pages), and (information only) local line order and numbers in the fragments
    that aren't on the page. Reads the PDF. Returns {metric: (score | None, comment)}.
    """
    v = records.page_view(rec)
    out = {"code.no_error": _ok(not rec.error and "_shape_error" not in rec.outputs, rec.error or "")}
    n = rec.inputs.get("page_number")
    out["code.page_matches_pdf"] = page_matches_pdf(v["pdf_path"], n, rec.inputs.get("text", ""))
    vacuous = [c.get("title") for c in v["concepts"] if _VACUOUS.search(c.get("body", ""))]
    out["code.no_vacuous"] = _ok(not vacuous, f"'not found' style fragments: {vacuous}" if vacuous else "")
    text = rec.inputs.get("text", "")
    out["code.input_garbled"] = input_garbled(text)
    out["code.ocr_numbers"] = ocr_numbers(v["pdf_path"], n, text)
    # Table pages get their own metric with a stricter pass mark: a dropped column or header row
    # loses only a few of a page's numbers (Thai Bev p. 208: 0.79, p. 351: 0.80, p. 215: 0.83).
    number_key = "code.ocr_table_number_coverage" if "<table" in text else "code.ocr_number_coverage"
    out[number_key] = ocr_number_coverage(v["pdf_path"], n, text)
    out["code.ocr_line_order"] = ocr_line_order(v["pdf_path"], n, text)   # information only
    # Brand pages (product grids: labels around images) score low on word precision and coverage
    # for no real reason: their small label boxes miss or double the text layer's labels. Pages whose
    # text layer is garbled (mis-encoded fonts) aren't a fair reference for them either.
    figures = text.count("[Figure:")
    skip = ((None, f"brand page ({figures} images): labels around images, not meaningful")
            if figures >= BRAND_PAGE_FIGURES else garbled_layer(v["pdf_path"], n))
    out["code.ocr_words"] = skip or ocr_words(v["pdf_path"], n, text)
    out["code.ocr_coverage"] = skip or ocr_coverage(v["pdf_path"], n, text)
    # Information only: numbers in the fragments that aren't on the page
    # (rewording like "S$1.2 million" for "1,200,000" also counts here).
    page_nums, frag_nums = _numbers(rec.inputs.get("text", "")), _numbers(v["answer"])
    if frag_nums:
        kept = len(frag_nums & page_nums) / len(frag_nums)
        out["code.numbers_on_page"] = (round(kept, 3), _missing_numbers(v["concepts"], page_nums))
    return out


def _missing_numbers(concepts: list[dict], page_nums: set[str], limit: int = 15) -> str:
    """Comment for code.numbers_on_page: how many fragment numbers aren't in the page text, and
    which, each with the fragment it's in, e.g. "2 number(s) not found on the page: 1.2
    ('Revenue'), 2027 ('Outlook')". Numbers as _numbers() writes them (commas removed). At most
    `limit` listed; "" when none are missing."""
    missing: dict[str, list[str]] = {}
    for c in concepts:
        title = (c.get("title") or "untitled").strip()
        for n in _numbers(f"{c.get('title', '')}: {c.get('body', '')}") - page_nums:
            missing.setdefault(n, [])
            if title not in missing[n]:
                missing[n].append(title)
    if not missing:
        return ""
    shown = [f"{n} ({', '.join(repr(t[:60]) for t in titles[:2])})" for n, titles in sorted(missing.items())[:limit]]
    more = f"; and {len(missing) - limit} more" if len(missing) > limit else ""
    return f"{len(missing)} number(s) not found on the page: " + "; ".join(shown) + more


_PDF_LOCK = threading.Lock()   # pages are scored in parallel; one PDF reader at a time
logging.getLogger("pypdf").setLevel(logging.ERROR)  # font warnings (e.g. "fontTools is required") flood evals.log


@functools.lru_cache(maxsize=8)
def _pdf_reader(pdf_path: str):
    """A pypdf reader for the PDF at `pdf_path`."""
    from pypdf import PdfReader
    return PdfReader(pdf_path)


@functools.lru_cache(maxsize=8)
def _pdfium_doc(pdf_path: str):
    """A pypdfium2 document for the PDF at `pdf_path` (used to clip text to the page)."""
    import pypdfium2
    return pypdfium2.PdfDocument(pdf_path)


_TOKEN = re.compile(r"\w+")
OFF_PAGE_MIN_WORDS = 5   # this many more words with the page's edges ignored: the page has hidden text


def _clipped_text(pdf_path: str, page_number: int) -> str | None:
    """The page's text layer clipped to its visible area (crop box), or None when that's no different
    from the whole text layer (nearly every page). Some reports place a table that spans two facing
    pages whole on both, shifted so each shows its half: FCT AR 2025 p. 211 holds p. 210's three
    columns beyond its left edge, which pypdf's extract_text() returns as if visible. None too if
    pypdfium2 can't read the file. Call with _PDF_LOCK held (PDFium isn't thread-safe).
    Characters are kept by where their box's centre is, one by one: PDFium's own get_text_bounded()
    drops spaces between words on some pages ("cashflowhedges", CapitaLand Investment AR 2025 p. 167)."""
    try:
        page = _pdfium_doc(pdf_path)[page_number - 1]
        textpage = page.get_textpage()
        whole = textpage.get_text_range()
        if len(whole) != textpage.count_chars():
            return None
        left, bottom, right, top = page.get_cropbox()
        kept = []
        for i, ch in enumerate(whole):
            if not ch.isspace():
                x0, y0, x1, y1 = textpage.get_charbox(i)
                if not (left <= (x0 + x1) / 2 <= right and bottom <= (y0 + y1) / 2 <= top):
                    continue
            kept.append(ch)
        clipped = "".join(kept)
    except Exception:  # noqa: BLE001 -- pypdfium2 missing or can't read the file: keep pypdf's text
        return None
    hidden = len(_TOKEN.findall(whole)) - len(_TOKEN.findall(clipped))
    return clipped if hidden >= OFF_PAGE_MIN_WORDS else None


@functools.lru_cache(maxsize=4096)
def _layer_text(pdf_path: str, page_number: int) -> str:
    """The PDF's own text layer for one page, counted by position in the file
    (page 1 = the first page, usually the cover; printed page numbers are
    never used). Normally pypdf's extract_text(); on a page with text placed
    beyond its edges (half of a two-page table), only the visible text, read
    with pypdfium2 (_clipped_text). Raises for a missing file or a page beyond the end."""
    with _PDF_LOCK:
        reader = _pdf_reader(pdf_path)
        if not 1 <= page_number <= len(reader.pages):
            raise IndexError(f"page {page_number} is beyond the PDF's {len(reader.pages)} pages")
        clipped = _clipped_text(pdf_path, page_number)
        return clipped if clipped is not None else (reader.pages[page_number - 1].extract_text() or "")


def _pdf_page_count(pdf_path: str) -> int:
    """The number of pages in the PDF at `pdf_path`."""
    with _PDF_LOCK:
        return len(_pdf_reader(pdf_path).pages)


# A page with this many images (V3's "[Figure: ...]" descriptions) is a brand page: a product grid
# whose labels sit around images. Same rule as V3's text-layer fix (10+ image blocks); on Thai Bev
# AR 2025 the two counts pick out the same 23 pages.
BRAND_PAGE_FIGURES = 10
_FIGURE = re.compile(r"\[Figure:.*?\]", re.DOTALL)   # V3's chart/image descriptions (Gemini's words, not the PDF's)
_WORD = re.compile(r"[a-z]{4,}")


# A text layer with at least this share of mis-encoded words (garbled_share) isn't a fair reference for
# the word checks (ocr_words, ocr_coverage), which then aren't scored. Food Empire AR 2025's fonts map
# letters to other characters ("7he", "IolloZinJ" for "following"): 81 of its 165 pages are at 0.08 or
# more; the 17 other reports have 0-3 such pages each (UOB none). On your reviewed runs from 2026-11-20
# (checked 2026-12-02), skipping at 0.08 removed 70 of 104 false fails and none of the 12 real ones,
# which sat on pages at most 0.067. The number checks still run on these pages.
GARBLED_LAYER_SKIP = 0.08
_ANY_TOKEN = re.compile(r"[^\W_]+")


def _garbled_token(token: str) -> bool:
    """Whether a text-layer token looks mis-encoded: a digit glued to letters ("7he", "2rdinary"; not
    "1st", "30s", "FY2025", "3M"), an upper-case letter after a lower-case one inside it ("eVolXtion";
    also run-together words like "HighlightsFinancial"), or a letter outside Latin scripts."""
    if re.search(r"\d[^\W\d_]|[^\W\d_]\d", token) and not (
            re.fullmatch(r"\d+(st|nd|rd|th|s|m|b|k|x)", token, re.I)
            or re.fullmatch(r"[A-Z]{1,4}\d+[A-Z]?|\d+[A-Z]{1,3}", token)):
        return True
    return bool(re.search(r"[a-z][A-Z]", token)) or any(ord(c) > 0x24F and c.isalpha() for c in token)


def garbled_tokens(text: str) -> list[str]:
    """The tokens of `text` (3+ characters, with a letter; ligatures expanded) that _garbled_token flags."""
    return [t for t in _ANY_TOKEN.findall(unicodedata.normalize("NFKC", text or ""))
            if len(t) >= 3 and re.search(r"[^\W\d_]", t) and _garbled_token(t)]


def garbled_share(text: str) -> float:
    """Share of `text`'s tokens (3+ characters, with a letter) that look mis-encoded (_garbled_token):
    0.0 for a sound text layer (most pages of most reports), 0.1-0.3 for a garbled one."""
    tokens = [t for t in _ANY_TOKEN.findall(unicodedata.normalize("NFKC", text or ""))
              if len(t) >= 3 and re.search(r"[^\W\d_]", t)]
    return sum(map(_garbled_token, tokens)) / len(tokens) if tokens else 0.0


INPUT_GARBLED_MIN_TOKENS = 20   # fewer words than this (outside chart descriptions): too little to tell


def input_garbled(text: str) -> Result:
    """Is the page text V3 was given readable? 1 - garbled_share of it, chart descriptions (Gemini's
    words), table markup and the literal "\\n" inside table cells left out, HTML codes decoded. Low means V3 worked from
    mis-encoded text: its text-layer fix took in a garbled layer (Food Empire AR 2025 before
    2026-12-02: "7he 2rdinary 5eVolXtion"). The OCR checks can't see this, since they compare that
    text with the same garbled layer, and neither can the judge, whose context is that text.
    Returns (score 0-1 | None when too little text, comment with the share and examples)."""
    import html
    # Table cells keep HTML codes ("US&#x27;000": "x27" would look like a digit glued to letters).
    plain = html.unescape(re.sub(r"<[^<>]+>", " ", _FIGURE.sub(" ", text or ""))).replace("\\n", " ")
    tokens = [t for t in _ANY_TOKEN.findall(unicodedata.normalize("NFKC", plain))
              if len(t) >= 3 and re.search(r"[^\W\d_]", t)]
    if len(tokens) < INPUT_GARBLED_MIN_TOKENS:
        return None, f"too little text to tell ({len(tokens)} words outside chart descriptions)"
    share = garbled_share(plain)
    if share == 0:
        return 1.0, ""
    examples = ", ".join(list(dict.fromkeys(garbled_tokens(plain)))[:8])
    return round(1 - share, 3), f"{share:.1%} of the page text's words look mis-encoded, e.g. {examples}"


def garbled_layer(pdf_path: str, page_number) -> Result | None:
    """(None, reason) when the page's text layer is too garbled to compare the OCR with
    (garbled_share >= GARBLED_LAYER_SKIP), else None -- also when the layer can't be read, which the
    checks themselves report. Reads the PDF."""
    if not pdf_path or not isinstance(page_number, int):
        return None
    try:
        layer = _layer_text(pdf_path, page_number)
    except Exception:  # noqa: BLE001 -- missing file or page: ocr_words / ocr_coverage say why
        return None
    share = garbled_share(layer)
    if share < GARBLED_LAYER_SKIP:
        return None
    examples = ", ".join(dict.fromkeys(garbled_tokens(layer)))
    return None, (f"text layer garbled ({share:.0%} of its words mis-encoded, e.g. {examples[:80]}): "
                  "not a fair reference for the OCR")


def _tokens(text: str) -> set[str]:
    """Words of 4+ letters and the numbers _numbers() compares, lower-cased."""
    return set(_WORD.findall((text or "").lower())) | _numbers(text)


def page_matches_pdf(pdf_path: str, page_number, text: str) -> Result:
    """Does V3's page label point to the page its text came from? Compares the
    page text (chart descriptions removed) with the PDF's text layer for the
    labelled page and both neighbours, on the words and numbers distinctive to
    each of the three (words they all share -- running headers, "Group",
    "2025" -- are dropped). Fails only on clear evidence: a neighbour matches
    much better (off by one) or the labelled page is beyond the end of the
    file. No score when the evidence is thin: scanned pages (no text layer),
    nearly empty or chart-only pages, or too little in common to tell."""
    if not pdf_path or not str(pdf_path).lower().endswith(".pdf") or not isinstance(page_number, int):
        return None, "not a PDF page"
    try:
        count = _pdf_page_count(pdf_path)
    except Exception as e:  # noqa: BLE001 -- missing file, encrypted PDF
        return None, f"couldn't open the PDF: {e.__class__.__name__}"
    if not 1 <= page_number <= count:
        return 0.0, f"page {page_number} is beyond the PDF's {count} pages"
    own = _FIGURE.sub(" ", text or "")
    if len(own.strip()) < 50 or len(_tokens(own)) < 8:
        return None, "too little text outside chart descriptions to compare"
    candidates = [p for p in (page_number - 1, page_number, page_number + 1) if 1 <= p <= count]
    try:
        layers = {p: _tokens(_layer_text(pdf_path, p)) for p in candidates}
    except Exception as e:  # noqa: BLE001
        return None, f"couldn't read the PDF text layer: {e.__class__.__name__}"
    if len(_layer_text(pdf_path, page_number).strip()) < 50:
        return None, "page has no text layer (scanned)"
    shared = set.intersection(*layers.values()) if len(layers) > 1 else set()
    mine = _tokens(own)
    overlap = {p: len(mine & (toks - shared)) for p, toks in layers.items()}
    best = max(overlap, key=overlap.get)
    here = overlap[page_number]
    detail = ", ".join(f"p{p}: {overlap[p]}" for p in candidates)
    if best == page_number and here >= 3:
        return 1.0, ""
    if best != page_number and overlap[best] >= 5 and overlap[best] >= 2 * here:
        return 0.0, (f"text matches file page {best} better than the labelled page {page_number} "
                     f"(distinctive words in common: {detail})")
    return None, f"too little in common to tell ({detail})"


def _plain_words(text: str) -> list[str]:
    """Words of 4+ letters, lower-cased, with ligatures expanded (NFKC: "ﬁ" -> "fi")
    and words broken across lines rejoined ("reve-\\nnue" -> "revenue")."""
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"<[^<>]+>", " ", text)   # V3's OCR keeps tables as HTML: <td style="text-align: center">
    text = text.replace("\\n", "\n")        # table cells can hold a literal "\n" ("\nChiang" read as "nchiang")
    text = re.sub(r"-\s*\n\s*", "", text)
    return _WORD.findall(text.lower())


def _word_counts(pdf_path: str, page_number, ocr_text: str):
    """Word counts (4+ letters, normalised by _plain_words) of the OCR text, chart descriptions
    left out, and of the PDF's text layer for that page. Returns (ocr Counter, layer Counter, None)
    or (None, None, reason it can't be compared). Reads the PDF."""
    if not pdf_path or not isinstance(page_number, int):
        return None, None, "no PDF path recorded"
    try:
        layer = _layer_text(pdf_path, page_number)
    except Exception as e:  # noqa: BLE001
        return None, None, f"couldn't read the PDF text layer: {e.__class__.__name__}"
    if len(layer.strip()) < 50:
        return None, None, "page has no text layer (scanned)"
    ocr = Counter(_plain_words(_FIGURE.sub(" ", ocr_text or "")))
    if len(ocr) < 10:
        return None, None, "too few words outside chart descriptions"
    return ocr, Counter(_plain_words(layer)), None


def _short_of(have: Counter, want: Counter, n: int = 6) -> str:
    """The words `have` has fewer of than `want`, most short first, as "director 2 of 5, ..."."""
    gaps = sorted(((w, have[w], c) for w, c in want.items() if have[w] < c), key=lambda x: (x[1] - x[2], x[0]))
    return ", ".join(f"{w} {h} of {c}" for w, h, c in gaps[:n])


def ocr_words(pdf_path: str, page_number, ocr_text: str) -> Result:
    """Information only: OCR word precision -- of the OCR text's word occurrences (4+ letters,
    chart descriptions left out), the share the PDF's text layer for that page also has, each
    word counted at most as often as the layer has it. Low means misread words or repeated text
    (a table row written twice). Order is ignored, so columns read in another order don't count.
    Returns (score 0-1 | None, comment naming the words the OCR has too many of)."""
    ocr, layer, why = _word_counts(pdf_path, page_number, ocr_text)
    if why:
        return None, why
    total = sum(ocr.values())
    score = sum((ocr & layer).values()) / total
    extra = _short_of(layer, ocr)
    return round(score, 3), (f"{total - sum((ocr & layer).values())} of {total} OCR words not in the text layer "
                             f"(or more often than there): {extra}" if extra else "")


_FIGURE_LABELS = ("image", "chart")   # PaddleOCR block labels that V3 sends to Gemini as figures
_FIGURE_LOCK = threading.Lock()


@functools.lru_cache(maxsize=16)
def _file_sha256(path: str) -> str:
    """SHA-256 hex digest of a file's content: V3's key for its caches (ingestion/doc_cache.py)."""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


@functools.lru_cache(maxsize=4)
def _figure_boxes_by_page(pdf_hash: str) -> dict:
    """{page_number: (ocr width, ocr height, [image/chart block boxes [x0, y0, x1, y1]])} for one
    document, from V3's OCR cache (data/ocr_cache/<pdf_hash>.json); {} if it isn't cached. Only the
    boxes are kept: the cache file itself is tens to hundreds of MB (it holds the images)."""
    path = config.V3_OCR_CACHE / f"{pdf_hash}.json"
    if not pdf_hash or not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for i, page in enumerate(raw.get("raw_pages") or []):
        pruned = page.get("prunedResult") or {}
        boxes = [b["block_bbox"] for b in pruned.get("parsing_res_list") or []
                 if b.get("block_label") in _FIGURE_LABELS and b.get("block_bbox")]
        if boxes and pruned.get("width") and pruned.get("height"):
            out[i + 1] = (pruned["width"], pruned["height"], boxes)
    return out


@functools.lru_cache(maxsize=4096)
def _figure_text(pdf_path: str, page_number: int) -> str | None:
    """The text layer's text inside the page's image/chart boxes in V3's OCR cache: a vector
    chart's labels and axis numbers, e.g. FCT AR 2025 p. 52's "Wearing Apparel & Footwear" and
    "-10.0%". Characters are kept by where their box's centre is (pypdfium2), mapped onto the OCR
    image, which shows the page's crop box. None when there's nothing to go on: the PDF's OCR isn't
    cached, the page has no figure box, or pypdfium2 can't read the file. Reads the PDF and, once
    per document, V3's OCR cache."""
    try:
        with _FIGURE_LOCK:   # pages are scored in parallel; hash and load each document once
            figures = _figure_boxes_by_page(_file_sha256(pdf_path)).get(page_number)
    except OSError:
        return None
    if not figures:
        return None
    width, height, boxes = figures
    try:
        with _PDF_LOCK:   # PDFium isn't thread-safe
            page = _pdfium_doc(pdf_path)[page_number - 1]
            textpage = page.get_textpage()
            text = textpage.get_text_range()
            if len(text) != textpage.count_chars():
                return None
            left, bottom, right, top = page.get_cropbox()
            sx, sy = width / (right - left), height / (top - bottom)
            kept = []
            for i, ch in enumerate(text):
                if ch.isspace():
                    kept.append(ch)
                    continue
                x0, y0, x1, y1 = textpage.get_charbox(i)
                px, py = ((x0 + x1) / 2 - left) * sx, (top - (y0 + y1) / 2) * sy
                if any(b[0] - 6 <= px <= b[2] + 6 and b[1] - 6 <= py <= b[3] + 6 for b in boxes):
                    kept.append(ch)
    except Exception:  # noqa: BLE001 -- pypdfium2 missing or can't read the file
        return None
    return "".join(kept)


def _axis_values(numbers) -> set[str]:
    """The numbers (as _counted_numbers writes them: "10.0", "2024") that make up an evenly spaced
    run of AXIS_RUN or more -- a chart's axis ticks (0, 2, 4 ... 12; 82.0 ... 98.0) or axis years
    (2019 ... 2025). Signs are already gone ("-10.0%" is "10.0"), so -10 ... 12 counts as 0 ... 12.
    Data values rarely fall in such a run; when they do, they're treated as axis too."""
    values = {}
    for n in numbers:
        try:
            values.setdefault(round(float(n), 6), []).append(n)
        except ValueError:
            continue
    xs = sorted(values)
    members: set[float] = set()
    for i, a in enumerate(xs):
        for b in xs[i + 1:]:
            step = round(b - a, 6)
            run = [a, b]
            while round(run[-1] + step, 6) in values:
                run.append(round(run[-1] + step, 6))
            if len(run) >= AXIS_RUN:
                members.update(run)
    return {n for v in members for n in values[v]}


AXIS_RUN = 4


# Running lines: lines in the top RUNNING_TOP or bottom RUNNING_BOTTOM of the visible page whose
# words (digits aside) are on at least RUNNING_LINE_SHARE of a report's pages and RUNNING_LINE_MIN
# pages -- section tabs ("Contents Overview Business review Asset portfolio ...", on 107 of FCT AR
# 2025's 222 pages, at 6% from the top), running headers and footers (95-97% down). PaddleOCR labels
# them header/footer and V3 leaves them out, which is wanted; the coverage checks don't count them
# as missing. Only the edges: a table's column headers repeated over many pages sit lower (Thai Bev
# AR 2025 p. 80-120, at 13-17%) and must still be checked.
RUNNING_LINE_SHARE = 0.10
RUNNING_LINE_MIN = 3
RUNNING_TOP = 0.10
RUNNING_BOTTOM = 0.08
_RUNNING_LOCK = threading.Lock()


def _line_key(line: str) -> str:
    """A text-layer line's words without digits or punctuation, lower-cased ("" if it has none)."""
    return " ".join(re.findall(r"[a-z]+", line.lower()))


@functools.lru_cache(maxsize=4096)
def _edge_text(pdf_path: str, page_number: int) -> str:
    """The text layer's text in the top RUNNING_TOP and bottom RUNNING_BOTTOM of the page's visible
    area (crop box), one line per text line, read with pypdfium2 by each character's position; ""
    if pypdfium2 can't read it."""
    try:
        with _PDF_LOCK:   # PDFium isn't thread-safe
            page = _pdfium_doc(pdf_path)[page_number - 1]
            textpage = page.get_textpage()
            text = textpage.get_text_range()
            if len(text) != textpage.count_chars():
                return ""
            left, bottom, right, top = page.get_cropbox()
            height = top - bottom
            kept = []
            for i, ch in enumerate(text):
                if ch.isspace():
                    kept.append(ch)
                    continue
                x0, y0, x1, y1 = textpage.get_charbox(i)
                down = (top - (y0 + y1) / 2) / height     # 0 at the top of the page, 1 at the bottom
                if left <= (x0 + x1) / 2 <= right and (0 <= down <= RUNNING_TOP or 1 - RUNNING_BOTTOM <= down <= 1):
                    kept.append(ch)
    except Exception:  # noqa: BLE001 -- pypdfium2 missing or can't read the file
        return ""
    return "\n".join(line.strip() for line in "".join(kept).splitlines() if line.strip())


@functools.lru_cache(maxsize=8)
def _running_keys(pdf_path: str) -> frozenset[str]:
    """The _line_key of every running line of the PDF (see RUNNING_LINE_SHARE): lines of the pages'
    top and bottom bands (_edge_text). Reads every page once per document."""
    count: Counter = Counter()
    pages = _pdf_page_count(pdf_path)
    for n in range(1, pages + 1):
        count.update({k for k in map(_line_key, _edge_text(pdf_path, n).splitlines()) if k})
    least = max(RUNNING_LINE_MIN, RUNNING_LINE_SHARE * pages)
    return frozenset(k for k, c in count.items() if c >= least)


def _running_text(pdf_path: str, page_number: int) -> str:
    """The running lines on one page (in its top or bottom band and repeated across the report),
    joined; "" if none or the PDF can't be read."""
    try:
        with _RUNNING_LOCK:   # pages are scored in parallel; read each document once
            keys = _running_keys(pdf_path)
    except Exception:  # noqa: BLE001
        return ""
    return "\n".join(line for line in _edge_text(pdf_path, page_number).splitlines() if _line_key(line) in keys)


def _not_counted(running: Counter, want: Counter, found: Counter) -> Counter:
    """Of `want` (the text layer's words or numbers), those from running lines (`running`) that
    weren't `found` in the OCR: they aren't counted. A running word the OCR has still counts."""
    unfound = want - found
    return Counter({w: min(k, unfound[w]) for w, k in running.items() if unfound[w]})


def ocr_coverage(pdf_path: str, page_number, ocr_text: str) -> Result:
    """OCR word coverage -- of the text layer's word occurrences on that page, the share the OCR
    text has too (counted, order ignored). Low means text the OCR left out: a skipped paragraph,
    missing table rows, output cut off. Running headers, watermarks and duplicated text objects in
    the layer lower it too. Text-layer words inside an image/chart box (a vector chart's labels)
    are looked for in the page's "[Figure: ...]" descriptions, which hold Gemini's reading of the
    chart; words outside the boxes only in the rest of the OCR text. Words of running lines (section
    tabs, running headers: _running_text) that the OCR doesn't have aren't counted. Returns (score
    0-1 | None, comment with the OCR/layer length ratio, the words most under-counted, e.g.
    "director 2 of 5", how many words were matched in chart descriptions, and how many running-line
    words weren't counted)."""
    ocr, layer, why = _word_counts(pdf_path, page_number, ocr_text)
    if why:
        return None, why
    total = sum(layer.values())
    if total < 10:
        return None, "too few words in the text layer"
    found = ocr & layer
    figure_text = _figure_text(pdf_path, page_number) if "[Figure:" in (ocr_text or "") else None
    in_figures = Counter(_plain_words(figure_text)) if figure_text else None
    comment = f"OCR/layer length {sum(ocr.values()) / total:.2f}"
    if in_figures:
        in_figures &= layer                       # counted as extract_text() counts them
        outside = layer - in_figures
        found = ocr & outside
        # A chart's labels: in the figure descriptions, or in prose words not used up above.
        described = Counter(_plain_words(" ".join(_FIGURE.findall(ocr_text)))) + (ocr - found)
        from_figures = described & in_figures
        comment += f"; chart labels in figure descriptions {sum(from_figures.values())} of {sum(in_figures.values())}"
        missing = _short_of(from_figures, in_figures)
        if missing:
            comment += f"; chart labels missing: {missing}"
        found = found + from_figures
    else:
        outside = layer
    running = Counter(_plain_words(_running_text(pdf_path, page_number)))
    skip = _not_counted(running, layer, found)
    if skip:
        total -= sum(skip.values())
        comment += f"; {sum(skip.values())} words of running headers/section tabs not counted"
        if total < 10:
            return None, f"too few words in the text layer once {sum(skip.values())} running-header words are left out"
    short = _short_of(found, outside - skip)
    score = sum(found.values()) / total
    return round(score, 3), (f"{comment}; under-counted: {short}" if short else comment)


def _counted_numbers(text: str) -> Counter:
    """Numbers as _numbers() normalises them (3+ digits or a decimal, commas removed), counted."""
    out = Counter()
    for n in _NUMBER.findall(text or ""):
        n = n.replace(",", "").rstrip(".")
        if len(n.replace(".", "")) >= 3 or "." in n:
            out[n] += 1
    return out


def _layer_body(layer: str, page_number: int) -> str:
    """The text layer without its running header/footer: lines with "Annual Report 20xx", and
    the printed page number ("325", "/212") on the first or last 3 lines (a number within 30
    of the page's position in the file). Real figures on those lines are kept."""
    lines = layer.splitlines()
    edge = set(range(3)) | set(range(len(lines) - 3, len(lines)))
    out = []
    for i, line in enumerate(lines):
        if re.search(r"annual\s+report\s+20\d\d", line, re.I):
            continue
        if i in edge:
            line = re.sub(r"(?<![\d,.])\d{1,3}(?![\d,.])",
                          lambda m: "" if abs(int(m.group(0)) - page_number) <= 30 else m.group(0), line)
        out.append(line)
    return "\n".join(out)


def ocr_number_coverage(pdf_path: str, page_number, ocr_text: str) -> Result:
    """Of the numbers in the PDF's text layer for that page (counted, header/footer left out),
    the share the OCR text has too -- chart descriptions included, since a chart's numbers
    belong there. The reverse of ocr_numbers: that one catches misread numbers, this one
    numbers the OCR left out (a dropped table column, a skipped line). A chart's axis (numbers
    inside an image/chart box that form an evenly spaced run, _axis_values) isn't counted when
    the OCR doesn't have it: Gemini's description gives the data, not the ticks (FCT AR 2025
    p. 52: -10.0% ... 12.0%; p. 57: 82.0% ... 98.0% and 4Q 2019 ... 3Q 2025). Nor are numbers of
    running lines (running headers: _running_text) that the OCR doesn't have. Returns (score 0-1 |
    None, comment listing the missing numbers, most-missed first, and the axis numbers left out)."""
    if not pdf_path or not isinstance(page_number, int):
        return None, "no PDF path recorded"
    try:
        layer = _layer_text(pdf_path, page_number)
    except Exception as e:  # noqa: BLE001
        return None, f"couldn't read the PDF text layer: {e.__class__.__name__}"
    if len(layer.strip()) < 50:
        return None, "page has no text layer (scanned)"
    want, have = _counted_numbers(_layer_body(layer, page_number)), _counted_numbers(ocr_text)
    axis = Counter()
    figure_text = _figure_text(pdf_path, page_number) if "[Figure:" in (ocr_text or "") else None
    if figure_text:
        in_charts = _counted_numbers(figure_text) & want
        ticks = _axis_values(in_charts)
        short = want - have   # an axis year can also be in the prose ("4Q 2019 - 4Q 2024"), found there
        axis = Counter({n: min(k, short[n]) for n, k in in_charts.items() if n in ticks and short[n]})
        want = want - axis
    running = _not_counted(_counted_numbers(_running_text(pdf_path, page_number)), want, want & have)
    want = want - running
    total = sum(want.values())
    note = (f"{sum(axis.values())} chart axis numbers not counted ("
            + ", ".join(sorted(axis, key=lambda n: float(n))[:8]) + ("..." if len(axis) > 8 else "") + ")"
            if axis else "")
    if total < 5:
        return None, "fewer than 5 numbers in the text layer" + (f" once {note}" if note else "")
    missing = want - have
    score = 1 - sum(missing.values()) / total
    if not missing:
        return 1.0, note
    shown = ", ".join(f"{n}" + (f" x{k}" if k > 1 else "") for n, k in missing.most_common(10))
    return round(score, 3), (f"{sum(missing.values())} of {total} text-layer numbers not in the OCR"
                             f"{' (the OCR has none)' if not have else ''}: {shown}" + (f"; {note}" if note else ""))


def _norm_line(line: str) -> str:
    """A line for order matching: markdown, bullets, tags and punctuation removed, dashes unified,
    lower case. "" for lines under 6 characters. One-word lines count: role titles like "Chairman"
    are what a swap most often moves (Thai Bev AR p. 32, 39)."""
    line = re.sub(r"<[^>]+>", " ", line)
    line = re.sub(r"[–—]", "-", line).lower()
    line = re.sub(r"[^a-z0-9]+", " ", line).strip()
    return line if len(line) >= 6 else ""


def ocr_line_order(pdf_path: str, page_number, ocr_text: str, max_step: int = 3) -> Result:
    """Information only: local reading order. Each OCR line is matched to the same line in the text
    layer (the occurrence nearest the previous match, for repeated lines like "2023 - Present").
    An inversion is a pair of consecutive matched OCR lines whose layer positions step back by 1 to
    `max_step` lines: two neighbouring lines swapped, which can move an item under the wrong
    heading. Big jumps (a sidebar or a name block read elsewhere) are layout, not counted, as the
    text layer has no reliable whole-page order. Tables aren't covered (V3 writes cells, the layer
    rows). Returns (share of consecutive pairs in order | None, comment quoting each inversion)."""
    if not pdf_path or not isinstance(page_number, int):
        return None, "no PDF path recorded"
    try:
        layer = _layer_text(pdf_path, page_number)
    except Exception as e:  # noqa: BLE001
        return None, f"couldn't read the PDF text layer: {e.__class__.__name__}"
    if len(layer.strip()) < 50:
        return None, "page has no text layer (scanned)"
    where: dict[str, list[int]] = {}
    lines = layer.splitlines()
    for i, line in enumerate(lines):
        # A line on its own, and joined with the next 1-2: the PDF wraps long lines the OCR keeps whole.
        for k in (1, 2, 3):
            key = _norm_line(" ".join(lines[i:i + k]))
            if key and (k == 1 or i + k <= len(lines)):
                where.setdefault(key, []).append(i)
    matched: list[tuple[int, str]] = []   # (layer position, OCR line) in OCR order
    for line in _FIGURE.sub(" ", ocr_text or "").splitlines():
        spots = where.get(_norm_line(line))
        if not spots:
            continue
        prev = matched[-1][0] if matched else -1
        # Nearest to just after the previous match; on a tie, the later one.
        pos = min(spots, key=lambda p: (abs(p - (prev + 1)), -p))
        matched.append((pos, line.strip(" #-•*")))
    if len(matched) < 5:
        return None, "fewer than 5 OCR lines match the text layer"
    pairs = list(zip(matched, matched[1:]))
    swaps = [(a, b) for a, b in pairs if 1 <= a[0] - b[0] <= max_step]
    if not swaps:
        return 1.0, ""
    shown = "; ".join(f'OCR has "{a[1][:60]}" before "{b[1][:60]}", the PDF the other way round'
                      for a, b in swaps[:5])
    return round(1 - len(swaps) / len(pairs), 3), f"{len(swaps)} line(s) out of order: {shown}"


def ocr_numbers(pdf_path: str, page_number, ocr_text: str) -> Result:
    """Share of the OCR text's numbers that also appear in the PDF's own text
    layer for that page. Not applicable for scanned PDFs (no text layer).
    V3's `[Figure: ...]` chart descriptions are left out: Gemini reads their
    numbers off chart images, which the text layer doesn't have (on
    2026-10-26 they caused 2 of 3 failures), and they aren't OCR."""
    if not pdf_path or not isinstance(page_number, int):
        return None, "no PDF path recorded"
    ocr_text = _FIGURE.sub(" ", ocr_text or "")
    try:
        layer = _layer_text(pdf_path, page_number)
    except Exception as e:  # noqa: BLE001 -- missing file, encrypted PDF, page out of range
        return None, f"couldn't read the PDF text layer: {e.__class__.__name__}"
    if len(layer.strip()) < 50:
        return None, "page has no text layer (scanned)"
    ocr, ref = _numbers(ocr_text), _numbers(layer)
    if not ocr:
        return None, "no numbers on the page"
    missing = ocr - ref
    return round(1 - len(missing) / len(ocr), 3), (f"{len(missing)} of {len(ocr)} OCR numbers not in the text layer, "
                                                   f"e.g. {sorted(missing)[:5]}" if missing else "")


# --------------------------------------------------------------- extraction

def expected_fiscal_year(today: datetime.date | None = None) -> int:
    """Same rule as the orchestrator: from May, last year's report is due."""
    today = today or datetime.date.today()
    return today.year - 1 if today.month >= 5 else today.year - 2


def extraction_checks(rec) -> dict[str, Result]:
    """Code checks for one extraction result: no error, report found, and (if found) its
    fiscal year is the latest expected. Returns {metric: (score | None, comment)}.
    """
    o = rec.outputs
    status = o.get("status", "")
    # The agent's notes also hold rejection reasons for a report not found;
    # those belong to report_found, so no_error shows them only for an error.
    out = {"code.no_error": _ok(not rec.error and status != "error",
                                rec.error or (o.get("notes", "") if status == "error" else "")),
           "code.report_found": _ok(status in ("downloaded", "already had it"), f"status: {status}; {o.get('notes', '')}")}
    fy = int(o["fiscal_year"]) if str(o.get("fiscal_year", "")).isdigit() else None
    if out["code.report_found"][0]:
        expected = expected_fiscal_year()
        out["code.fiscal_year_current"] = _ok(fy is not None and fy >= expected,
                                              f"FY{fy} found, FY{expected} expected" if fy != expected else "")
    return out


# ------------------------------------------------------------------- search

def search_checks(rec) -> dict[str, Result]:
    """Yahoo data plausibility: values that are possible but usually mean
    bad data (e.g. CSE Global's P/E of 0.6 from a wrong EPS)."""
    q, row = rec.inputs.get("quote") or {}, rec.outputs
    out = {}
    pe, pb, dy = row.get("pe"), row.get("pb"), row.get("div_yield")
    out["code.pe_plausible"] = _ok(pe is None or 2 <= pe <= 100, f"P/E {pe}")
    out["code.pb_plausible"] = _ok(pb is None or pb >= 0.1, f"P/B {pb}")
    out["code.yield_plausible"] = _ok(dy is None or dy <= 15, f"dividend yield {dy}%")
    # No P/E = price / EPS check: Yahoo computes trailingPE from that same EPS, so
    # it can't fail usefully (a wrong EPS gives a wrong but consistent P/E).
    price, rate = q.get("regularMarketPrice"), q.get("dividendRate")
    if price and rate and dy:
        # Yahoo rounds dividendRate to the cent, so a 1-cent dividend can be up to half a cent off:
        # allow that on top of 15%. Compared in money (rate vs yield x price), not in yield.
        implied = dy / 100 * price
        out["code.yield_consistent"] = _ok(abs(implied - rate) <= 0.005 + 0.15 * implied,
                                           f"dividendRate {rate} vs yield x price {implied:.4f} "
                                           f"(rate/price {rate / price * 100:.2f}% vs yield {dy:.2f}%)")
    rng = row.get("range_52w")
    if rng is not None:
        out["code.range_valid"] = _ok(0 <= rng <= 100, f"52-week position {rng:.1f}%")
    return out


def image_checks(rec) -> dict[str, Result]:
    """A V3 image description: it ran and said something. Whether it's right
    is the judge's job (judge.image_faithfulness, which looks at the image)."""
    description = str(rec.outputs.get("description", "") or "").strip()
    return {"code.no_error": _ok(not rec.error and bool(description), rec.error or ("" if description else "empty description"))}


CHECKS = {"summary.answer": summary_checks, "analyst.call": analyst_checks, "v3.page": page_checks,
          "v3.image": image_checks, "extraction.company": extraction_checks, "search.stock": search_checks}
# Checks of a unit's INPUT, not of what its LLM step produced: the page text V3 worked from and its
# label. A regression test freezes the input and re-runs only the LLM step, so these can't change
# there: they are left out of regression scoring and of a test's failure category
# (evals/datasets.py). They still score every live trace.
INPUT_CHECKS = {"code.page_matches_pdf", "code.ocr_numbers", "code.ocr_number_coverage",
                "code.ocr_table_number_coverage", "code.ocr_words", "code.ocr_coverage", "code.ocr_line_order",
                "code.input_garbled"}
# Information-only checks: recorded, never fail a record.
INFO_ONLY = {"code.numbers_on_page", "code.no_evidence", "code.ocr_line_order",
             "code.citation_coverage"}


def run(rec) -> dict[str, Result]:
    """Every code check for `rec`'s unit (CHECKS); {} for a unit without checks."""
    fn = CHECKS.get(rec.unit)
    return fn(rec) if fn else {}
