"""Correct PaddleOCR-VL's page text with the PDF's own text layer (applied after stage 2).

PaddleOCR-VL is good at layout -- which blocks a page has, where, and its tables
and charts -- but on short lines it misreads characters ("Unventures"), skips
lines (a "Director" or "Chairman" role title), and sometimes puts a block in the
wrong place in its reading order. On directors' profile pages that attaches roles
to the wrong company. A digital PDF's text layer has the exact characters and
every line, but no reliable whole-page order. So for each page:

1. PaddleOCR's blocks are kept: their layout, tables and charts.
2. Each text block's content is replaced by the text-layer text inside its box.
3. Text-layer lines no block covers are added back, unless the page already has
   them as often as the text layer does (a box too small to catch its line).
4. Blocks are re-sorted top to bottom within each run of the same column.

Pages are left as PaddleOCR read them when there is nothing to take or the result
would be worse: scanned pages (no text layer), pages with a table (rebuilt row by
row, a table's columns would mix), pages with 10+ images (product-brand grids,
whose labels have no true order), pages whose text layer is garbled (fonts that
map letters to other characters: Food Empire AR 2025's "7he" for "The"), and any
page where the blocks and the stored figure descriptions don't line up.

Trial on Thai Bev AR 2025 (394 pages, 2026-11-11): fixed every error found by
hand on the directors' pages (p. 32, 45, 46), with small regressions on 5 pages
and no content lost. Turn off with TEXT_LAYER_FIX=0.
"""
import logging
import re
from pathlib import Path

from pypdf import PdfReader

# pypdf warns about every font it can't fully decode ("fontTools is required..."); the text
# it extracts is still what the checks below need.
logging.getLogger("pypdf").setLevel(logging.ERROR)

# Labels PaddleOCR-VL leaves out of its markdown (its model_settings.markdown_ignore_labels).
_IGNORE = {"number", "footnote", "header", "header_image", "footer", "footer_image", "aside_text"}
# Blocks whose content is plain text, refilled from the text layer.
_TEXTLIKE = {"text", "paragraph_title", "doc_title", "figure_title", "reference_content", "content", "vision_footnote"}
_FIGURE_RE = re.compile(r"\[Figure:.*?\]", re.S)
_MAX_IMAGES = 10
# A text layer with at least this share of mis-encoded words is worse than PaddleOCR's reading of
# the page image: Food Empire AR 2025's fonts give "7he", "IolloZinJ" (following), "VtatementV"
# (statements), 13-30% of the words on 81 of its 165 pages. Other reports: 0-3 pages each at 8% or
# more (2026-12-02). Same rule as evals/checks.py garbled_share / GARBLED_LAYER_SKIP: keep them in step.
GARBLED_MAX = 0.08
_ANY_TOKEN = re.compile(r"[^\W_]+")


def _garbled_token(token: str) -> bool:
    """Whether a text-layer token looks mis-encoded: a digit glued to letters ("7he", "2rdinary"; not
    "1st", "30s", "FY2025", "3M"), an upper-case letter after a lower-case one inside it ("eVolXtion"),
    or a letter outside Latin scripts."""
    if re.search(r"\d[^\W\d_]|[^\W\d_]\d", token) and not (
            re.fullmatch(r"\d+(st|nd|rd|th|s|m|b|k|x)", token, re.I)
            or re.fullmatch(r"[A-Z]{1,4}\d+[A-Z]?|\d+[A-Z]{1,3}", token)):
        return True
    return bool(re.search(r"[a-z][A-Z]", token)) or any(ord(c) > 0x24F and c.isalpha() for c in token)


def garbled_share(text: str) -> float:
    """Share of `text`'s tokens (3+ characters, with a letter; ligatures expanded) that look
    mis-encoded (_garbled_token): 0.0 for a sound text layer, 0.1-0.3 for a garbled one."""
    import unicodedata
    tokens = [t for t in _ANY_TOKEN.findall(unicodedata.normalize("NFKC", text or ""))
              if len(t) >= 3 and re.search(r"[^\W\d_]", t)]
    return sum(map(_garbled_token, tokens)) / len(tokens) if tokens else 0.0


def garbled(pieces: list) -> bool:
    """Whether a page's text-layer `pieces` (from _pieces) are too garbled to use (GARBLED_MAX)."""
    return garbled_share(" ".join(p[3] for p in pieces)) >= GARBLED_MAX


def _mul(m, n):
    """Product of two PDF 6-number matrices (m, then n)."""
    a, b, c, d, e, f = m
    A, B, C, D, E, F = n
    return [a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, e * A + f * C + E, e * B + f * D + F]


def _pieces(page) -> tuple[list[tuple[float, float, float, str]], float, float]:
    """A PDF page's text-layer pieces as (x, y from the top, font size, text) in points, and the
    page's width and height."""
    box = page.mediabox
    width, height = float(box.width), float(box.height)
    x_off, y_off = float(box.left), float(box.bottom)
    out = []

    def visit(text, cm, tm, font, size):
        """Record one piece of text with its start position and font size."""
        if not text or not text.strip():
            return
        m = _mul(tm, cm)
        fs = (size or 10) * (abs(m[3]) or abs(m[0]) or 1)
        for i, part in enumerate(text.split("\n")):
            if part.strip():
                out.append((m[4] - x_off, height - (m[5] - y_off) + i * fs * 1.2, fs, part.strip()))

    page.extract_text(visitor_text=visit)
    return out, width, height


def _flat(text: str) -> str:
    """Text as lower-case letters and digits, single-spaced, for containment tests."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"<[^>]+>", " ", text.lower())).split())


def _inside(px: float, py: float, box, pad: float = 6) -> bool:
    """Whether point (px, py) is inside `box` [x0, y0, x1, y1], padded by `pad` pixels."""
    return box[0] - pad <= px <= box[2] + pad and box[1] - pad <= py <= box[3] + pad


def _rows(points, y_tol: float) -> list[tuple[float, float, str]]:
    """Points (x, y, text) grouped into lines by height (within `y_tol`), left to right:
    [(y, x, line text)], top to bottom."""
    rows = []
    for px, py, t in sorted(points, key=lambda p: p[1]):
        if rows and abs(rows[-1][0] - py) <= y_tol:
            rows[-1][1].append((px, t))
        else:
            rows.append([py, [(px, t)]])
    out = []
    for py, ps in rows:
        ps.sort()
        text = ""
        for _, t in ps:
            glue = "" if not text or text.endswith(("-", " ")) or t.startswith((" ", ",", ".", ")")) else " "
            text += glue + t
        out.append((py, ps[0][0], " ".join(text.split())))
    return out


def _order(blocks: list[dict], bin_w: float) -> list[dict]:
    """Blocks re-sorted: PaddleOCR's order is walked in runs of blocks in the same column
    (`bin_w`-wide bins; a block wider than a bin spans), each run sorted top to bottom, and
    added lines slotted into the run of their column whose height range is nearest."""
    def col(b):
        """A block's column bin, or "S" when it spans more than one."""
        x0, _, x1, _ = b["block_bbox"]
        return int(x0 // bin_w) if int(x0 // bin_w) == int((x1 - 1) // bin_w) else "S"

    runs: list[list] = []
    for b in (b for b in blocks if not b.get("added")):
        c = col(b)
        if runs and runs[-1][0] == c:
            runs[-1][1].append(b)
        else:
            runs.append([c, [b]])
    for g in (b for b in blocks if b.get("added")):
        c, y = col(g), g["block_bbox"][1]
        same = [r for r in runs if r[0] == c]
        if not same:
            runs.append([c, [g]])
            continue

        def dist(run):
            """How far line `g` lies outside `run`'s height range (0 when inside it)."""
            top = min(b["block_bbox"][1] for b in run[1])
            bottom = max(b["block_bbox"][3] for b in run[1])
            return 0 if top - 20 <= y <= bottom + 20 else min(abs(y - top), abs(y - bottom))
        min(same, key=dist)[1].append(g)
    return [b for _, run in runs for b in sorted(run, key=lambda b: (b["block_bbox"][1], b["block_bbox"][0]))]


def _assemble(blocks: list[dict], figures: list[str]) -> str:
    """Page text from blocks in order, formatted as PaddleOCR's markdown is: titles as headings,
    tables as their HTML, and images and charts as the page's figure descriptions, in order."""
    figs, parts = list(figures), []
    for b in blocks:
        label, content = b["block_label"], (b.get("block_content") or "").strip()
        if label in _IGNORE:
            continue
        if label in ("image", "chart"):
            if figs:
                parts.append(figs.pop(0))
        elif label == "paragraph_title":
            parts.append("## " + content)
        elif label == "doc_title":
            parts.append("# " + content)
        elif content:
            parts.append(content)
    return "\n\n".join(p for p in parts + figs if p)


def refine_page(raw_page: dict, pdf_page, page_text: str, garbled_pages: list | None = None) -> str | None:
    """`page_text` (the stage-2 text of one page) rebuilt from PaddleOCR's blocks and the PDF's text
    layer, or None to keep it as it is (see the module docstring for when). A page kept because its
    text layer is garbled is appended to `garbled_pages` (if given), for the caller's count."""
    pruned = raw_page.get("prunedResult") or {}
    blocks = pruned.get("parsing_res_list") or []
    labels = [b.get("block_label") for b in blocks]
    images = sum(label in ("image", "chart") for label in labels)
    if not blocks or "table" in labels or images >= _MAX_IMAGES:
        return None
    figures = _FIGURE_RE.findall(page_text)
    markdown = (raw_page.get("markdown") or {}).get("text") or ""
    # Each image block must have its description, in order; if one was dropped, don't guess.
    if len(figures) != images or markdown.count("<img") != images:
        return None
    pieces, pw, ph = _pieces(pdf_page)
    if len("".join(p[3] for p in pieces)) < 50:
        return None
    if garbled(pieces):
        if garbled_pages is not None:
            garbled_pages.append(raw_page)
        return None
    sx, sy = pruned["width"] / pw, pruned["height"] / ph
    # Each piece by its midpoint (from its length), not its start: a bullet sits left of the box.
    points = [((x + 0.25 * fs * min(len(t), 80)) * sx, (y - 0.3 * fs) * sy, t) for x, y, fs, t in pieces]
    owned: dict[int, list] = {j: [] for j in range(len(blocks))}
    free = []
    for px, py, t in points:
        for j, b in enumerate(blocks):
            if _inside(px, py, b["block_bbox"]):
                if b["block_label"] in _TEXTLIKE:
                    owned[j].append((px, py, t))
                break
        else:
            free.append((px, py, t))
    y_tol = 1.5 * sy
    new = []
    for j, b in enumerate(blocks):
        b = dict(b)
        if owned[j] and b["block_label"] in _TEXTLIKE:
            lines = _rows(owned[j], y_tol)
            # A paragraph's lines join up; a list's (PaddleOCR's block had line breaks, or the
            # lines are short, like "- Oishi Group ... (February 2024)" / "Audit Committee") don't.
            avg = sum(len(t) for _, _, t in lines) / len(lines)
            sep = "\n" if "\n" in (b.get("block_content") or "") or avg < 60 else " "
            text = sep.join(t for _, _, t in lines)
            if sep == " ":
                text = re.sub(r"(\w)- (\w)", r"\1\2", text)   # words hyphenated across lines
            b["block_content"] = text
        new.append(b)
    bin_w = pruned["height"] * 0.36                         # half an A4 page's width
    by_bin: dict[int, list] = {}
    for px, py, t in free:
        if 0 < py < pruned["height"]:
            by_bin.setdefault(int(px // bin_w), []).append((px, py, t))
    # Counted, so a dropped "Director" is added even when the page has other "Director" lines.
    have = f" {_flat(' '.join(b.get('block_content') or '' for b in new))} "
    layer = f" {_flat(' '.join(t for _, _, t in points))} "
    for pts in by_bin.values():
        for py, px, t in _rows(pts, y_tol):
            f = f" {_flat(t)} "
            if len(t) > 1 and f.strip() and have.count(f) < layer.count(f):
                have += f
                new.append({"block_label": "text", "block_content": t,
                            "block_bbox": [px, py - 8, px + 8, py + 8], "added": True})
    return _assemble(_order(new, bin_w), figures)


def apply_text_layer(pages: list, raw_pages: list[dict], pdf_path: str | Path) -> tuple[list, int]:
    """Stage-2 `pages` (PageContent) with each page's text refined by refine_page(). A page that
    can't be refined, or raises, keeps its text. Returns (pages, number refined)."""
    try:
        reader = PdfReader(str(pdf_path))
    except Exception as e:  # noqa: BLE001 -- unreadable PDF: keep PaddleOCR's text
        print(f"[text layer] skipped, couldn't read {Path(pdf_path).name}: {e.__class__.__name__}")
        return pages, 0
    if len(reader.pages) != len(raw_pages):
        print(f"[text layer] skipped: the PDF has {len(reader.pages)} pages, the OCR {len(raw_pages)}")
        return pages, 0
    refined, skipped = 0, 0
    for page in pages:
        i = page.page_number - 1
        garbled_pages: list = []
        try:
            text = refine_page(raw_pages[i], reader.pages[i], page.text, garbled_pages)
        except Exception as e:  # noqa: BLE001 -- one odd page mustn't stop the report
            print(f"[text layer] page {page.page_number} kept as OCR'd ({e.__class__.__name__})")
            continue
        skipped += len(garbled_pages)
        if text and text != page.text:
            page.text = text
            refined += 1
    if skipped:
        print(f"[text layer] {skipped} page(s) kept as OCR'd: their text layer is garbled "
              f"({GARBLED_MAX:.0%}+ of words mis-encoded)")
    return pages, refined
