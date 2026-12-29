"""Put a page's footnotes back into its text (applied after stage 2, with the text-layer fix).

PaddleOCR-VL finds footnotes -- the numbered notes at the bottom of a page -- and labels
them `footnote`, but leaves them out of the page markdown (its default
markdown_ignore_labels), so the text-layer fix (text_layer.py) skips them too. The tables
keep their superscripts ("FY25 ^3") while the notes they point to ("3 Affected by ongoing
AEI works from April 2025") are lost. On Frasers Centrepoint Trust AR 2025: 94 footnote
blocks on 22 of 222 pages.

For each page, its `footnote` blocks, top to bottom, are added at the end of the page text
under a "Footnotes:" line, one note per line. Each block's text is the PDF's text layer
inside the block's box (exact characters, and note numbers PaddleOCR sometimes drops), each
line given to the smallest box holding it and only pieces PaddleOCR also read there (so a
running footer inside the box stays out). PaddleOCR's own reading is used instead on scanned
pages, when the text layer has clearly less, or when it has put a word in a different place
(Thai Bev AR 2025 p. 122). A note given twice by overlapping boxes, or already in the page
text, is added once at most. Notes PaddleOCR ties to a table or chart (`vision_footnote`)
are already in the text and are left alone.

PaddleOCR also labels many notes `footer`, like the running footer: those are added too unless
they are the running footer (_is_note, running_footers). FCT AR 2025: 35 such blocks, e.g. p. 30's
"9 Excludes Hougang Mall due to ongoing AEI works."

Trial (2026-11-13, cached OCR, no new calls): Frasers Centrepoint Trust AR 2025, 22 pages
gained their notes, all numbered and none repeated; Thai Bev AR 2025, 3 pages. Turn off with
KEEP_FOOTNOTES=0.
"""
import difflib
import re
from pathlib import Path

from pypdf import PdfReader

from ingestion.text_layer import _flat, _inside, _pieces, _rows, garbled

HEADING = "Footnotes:"
# Note markers: a number ("1 ", "10 ", "(1) ", "1. "), a bracketed letter ("(a) ", "a) ") or a
# symbol ("* ", "† ", "^ ").
_NUMBER_RE = re.compile(r"^\(?(\d{1,3})[.)]?\s")
_OTHER_MARKER_RE = re.compile(r"^(\([a-z]\)|[a-z]\)|[*†‡#^§]+)\s")
# PaddleOCR writes a superscript note marker as LaTeX: "$ ^{(1)} $", "$ ^{{3}} $" -> "(1)", "3".
_SUPERSCRIPT_RE = re.compile(r"\$\s*\^\{+([^{}$]*)\}+\s*\$")
# A `footer` block is a note unless it's the running footer: the report's name ("Annual Report"),
# a bare page number, the same words (digits aside) as footer blocks on RUNNING_PAGES+ pages and
# RUNNING_SHARE+ of the report (a real note can repeat: FCT AR 2025's "Excludes Hougang Mall due
# to ongoing AEI works." is on 3 of 222 pages, under 5%), or boilerplate: the statements' "notes
# form an integral part of ..." line (OCR'd "from" on QAF AR 2026 p. 127) and "intentionally left blank".
RUNNING_PAGES = 3
RUNNING_SHARE = 0.05
_RUNNING_RE = re.compile(r"annual\s+report|integral\s+part\s+of|intentionally\s+left\s+blank", re.I)


def _footer_key(text: str) -> str:
    """A footer block's words without digits, to spot the running footer repeated across pages
    ("Frasers Centrepoint Trust 52" and "... 53" share a key)."""
    return " ".join(w for w in _flat(_SUPERSCRIPT_RE.sub(r"", text or "")).split() if not w.isdigit())


def running_footers(raw_pages: list[dict]) -> frozenset[str]:
    """The _footer_key of every `footer` block text found on RUNNING_PAGES or more pages, and at
    least RUNNING_SHARE of the pages, of a document (`raw_pages`, its PaddleOCR results): its
    running footer, in whatever form it takes."""
    pages_with: dict[str, set[int]] = {}
    for i, page in enumerate(raw_pages):
        for b in (page.get("prunedResult") or {}).get("parsing_res_list") or []:
            if b.get("block_label") == "footer":
                pages_with.setdefault(_footer_key(b.get("block_content")), set()).add(i)
    least = max(RUNNING_PAGES, RUNNING_SHARE * len(raw_pages))
    return frozenset(k for k, pages in pages_with.items() if len(pages) >= least)


def _is_note(block: dict, running: frozenset[str]) -> bool:
    """Whether a PaddleOCR block holds footnotes: every `footnote` block, and a `footer` block
    that isn't the running footer. PaddleOCR labels many notes `footer` (Frasers Centrepoint Trust
    AR 2025: 35 blocks, e.g. p. 30's "Excludes Hougang Mall due to ongoing AEI works.")."""
    label = block.get("block_label")
    if label == "footnote":
        return True
    if label != "footer":
        return False
    text = block.get("block_content") or ""
    key = _footer_key(text)
    return len(key.split()) >= 2 and key not in running and not _RUNNING_RE.search(text)


def _moved(ocr: list[str], layer: list[str]) -> bool:
    """Whether the text layer's words (`layer`) have a word of 3+ characters in a different place
    from PaddleOCR's reading (`ocr`): a word dropped at one point and added at another."""
    dropped, added = set(), set()
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ocr, layer, autojunk=False).get_opcodes():
        if op in ("delete", "replace"):
            dropped.update(w for w in ocr[i1:i2] if len(w) > 2)
        if op in ("insert", "replace"):
            added.update(w for w in layer[j1:j2] if len(w) > 2)
    return bool(dropped & added)


def _notes(lines: list[str]) -> list[str]:
    """One footnote block's `lines` joined into notes. A line starts a new note when it begins
    with a marker; a numbered one only when its number follows the previous note's (so a
    wrapped "30 September 2025." stays with its note). Any other line continues the note above."""
    notes: list[str] = []
    last = None   # the previous note's number
    for line in (" ".join(l.split()) for l in lines):
        if not line:
            continue
        num = _NUMBER_RE.match(line)
        starts = (not notes or (num and (last is None or int(num.group(1)) == last + 1))
                  or (not num and _OTHER_MARKER_RE.match(line)))
        if starts:
            notes.append(line)
            last = int(num.group(1)) if num else None
        else:
            notes[-1] = re.sub(r"(\w)- (\w)", r"\1\2", f"{notes[-1]} {line}")   # hyphenated across lines
    return notes


def page_footnotes(raw_page: dict, pdf_page=None, running: frozenset[str] = frozenset()) -> list[str]:
    """The notes in one page's `footnote` blocks, and its `footer` blocks that aren't the running
    footer (_is_note), top to bottom, one string per note. `raw_page` is the page's PaddleOCR
    result (ocr_cache raw_pages[i]); `pdf_page` (a pypdf page, optional) supplies the exact text
    inside each block's box when it has a usable (not garbled) text layer; `running` is the document's running footers
    (running_footers()). Returns [] when the page has no such blocks."""
    pruned = raw_page.get("prunedResult") or {}
    all_blocks = [b for b in pruned.get("parsing_res_list") or [] if b.get("block_bbox")]
    blocks = sorted((b for b in all_blocks if _is_note(b, running)),
                    key=lambda b: (b["block_bbox"][1], b["block_bbox"][0]))
    if not blocks:
        return []
    owned: dict[int, list] = {id(b): [] for b in blocks}
    sy = 1.0
    if pdf_page is not None and pruned.get("width") and pruned.get("height"):
        try:
            pieces, pw, ph = _pieces(pdf_page)
            sx, sy = pruned["width"] / pw, pruned["height"] / ph
            # Same placement as text_layer.refine_page: each piece by its estimated midpoint. A garbled
            # text layer (mis-encoded fonts, text_layer.garbled) is no use: PaddleOCR's reading instead.
            points = [] if garbled(pieces) else [
                ((x + 0.25 * fs * min(len(t), 80)) * sx, (y - 0.3 * fs) * sy, t) for x, y, fs, t in pieces]
        except Exception:  # noqa: BLE001 -- an odd text layer: fall back to PaddleOCR's text
            points = []
        area = lambda b: (b["block_bbox"][2] - b["block_bbox"][0]) * (b["block_bbox"][3] - b["block_bbox"][1])
        for p in points:
            # Each line goes to the smallest box holding it, so overlapping footnote boxes don't
            # repeat it and a footer sharing the footnotes' area keeps its own text.
            holders = [b for b in all_blocks if _inside(p[0], p[1], b["block_bbox"])]
            if holders:
                best = min(holders, key=area)
                if id(best) in owned:
                    owned[id(best)].append(p)
    notes: list[str] = []
    for b in blocks:
        ocr_lines = _SUPERSCRIPT_RE.sub(r"\1", b.get("block_content") or "").splitlines()
        # Only text-layer pieces PaddleOCR also read in this box (most of their words): a running
        # footer ("Frasers Centrepoint Trust ... Annual Report 2025") can lie inside the box.
        ocr_words = set(_flat(" ".join(ocr_lines)).split())
        mine = [p for p in owned[id(b)] if not ocr_words
                or sum(w in ocr_words for w in _flat(p[2]).split()) >= 0.5 * max(1, len(_flat(p[2]).split()))]
        layer_lines = [t for _, _, t in _rows(mine, 1.5 * sy)]
        # The text layer has the exact characters and keeps note numbers PaddleOCR sometimes drops,
        # but can misplace a word (a quoted "ThaiBev" on Thai Bev AR 2025 p. 122): PaddleOCR's
        # reading instead when the text layer moved a word, or has clearly less than PaddleOCR read.
        layer_words = _flat(" ".join(layer_lines)).split()
        ocr_words_seq = _flat(" ".join(ocr_lines)).split()
        use_layer = (layer_lines and len(layer_words) >= 0.8 * len(ocr_words_seq)
                     and not _moved(ocr_words_seq, layer_words))
        for note in _notes(layer_lines if use_layer else ocr_lines):
            # Overlapping boxes can still give a note twice, or a piece of one: keep the fullest.
            f = f" {_flat(note)} "
            if not f.strip() or any(f in f" {_flat(n)} " for n in notes):
                continue
            parts = [i for i, n in enumerate(notes) if f" {_flat(n)} " in f]   # pieces of this note
            at = parts[0] if parts else len(notes)                            # it takes the first one's place
            notes = [n for i, n in enumerate(notes) if i not in parts]
            notes.insert(at, note)
    return notes


def with_footnotes(page_text: str, notes: list[str]) -> str:
    """`page_text` with `notes` added at the end under a "Footnotes:" line, leaving out any
    note the text already contains (compared as lower-case letters and digits). Returns
    `page_text` unchanged when nothing is left to add."""
    have = f" {_flat(page_text)} "
    new = [n for n in notes if _flat(n) and f" {_flat(n)} " not in have]
    if not new:
        return page_text
    return f"{page_text.rstrip()}\n\n{HEADING}\n" + "\n".join(new)


def add_footnotes(pages: list, raw_pages: list[dict], pdf_path: str | Path | None = None) -> tuple[list, int]:
    """Stage-2 `pages` (PageContent, `page_number` 1-based into `raw_pages`) with each page's
    footnotes added to its text (page.text is changed in place). `pdf_path` gives the exact
    text from the PDF's text layer; without it, or if the PDF can't be read or its page count
    doesn't match, PaddleOCR's text of each note is used. Returns (pages, number of pages
    that gained notes)."""
    reader = None
    if pdf_path is not None:
        try:
            reader = PdfReader(str(pdf_path))
            if len(reader.pages) != len(raw_pages):
                reader = None
        except Exception:  # noqa: BLE001 -- unreadable PDF: PaddleOCR's text of the notes
            reader = None
    running = running_footers(raw_pages)
    changed = 0
    for page in pages:
        i = page.page_number - 1
        if not 0 <= i < len(raw_pages):
            continue
        try:
            notes = page_footnotes(raw_pages[i], reader.pages[i] if reader else None, running)
            text = with_footnotes(page.text, notes)
        except Exception as e:  # noqa: BLE001 -- one odd page mustn't stop the report
            print(f"[footnotes] page {page.page_number} kept without its footnotes ({e.__class__.__name__})")
            continue
        if text != page.text:
            page.text = text
            changed += 1
    return pages, changed
