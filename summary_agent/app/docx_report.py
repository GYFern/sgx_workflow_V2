"""Write a Markdown report as a Word document (.docx), for easier reading.

summary_agent and analyst_agent each keep an identical copy of this file
(both have an `app` package, so neither can import the other's). It covers
the Markdown those reports use: headings, paragraphs with bold/italic/links
and <sup> citation markers,
bullet and numbered lists, tables (including <br> line breaks in cells) and
--- rules. Numbered lists keep the report's own numbers, so each "Sources"
list restarts at 1 instead of continuing Word's numbering from the last one.

Run directly to convert existing reports:
    python -m app.docx_report <report.md> [<report.md> ...]
"""

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from markdown_it import MarkdownIt

_md = MarkdownIt("commonmark").enable("table")
# markdown-it rejects file:// links by default (a guard for untrusted input);
# these reports are generated locally and cite their sources as
# file:///...pdf#page=N links, so accept every link.
_md.validateLink = lambda url: True
_TEXT_WIDTH_CM = 17.0  # A4 (21 cm) minus 2 cm margins
_ALIGN = {"left": WD_ALIGN_PARAGRAPH.LEFT, "right": WD_ALIGN_PARAGRAPH.RIGHT,
          "center": WD_ALIGN_PARAGRAPH.CENTER}
_LINK_BLUE = RGBColor(0x05, 0x63, 0xC1)


def _setup(doc: Document) -> None:
    """Set up `doc` as A4 with 2 cm margins and Calibri 10.5 pt body text."""
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)  # A4
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Cm(2.0))
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(10.5)
    normal.paragraph_format.space_after = Pt(6)


def _hyperlink(paragraph, url: str):
    """Open a clickable link (python-docx has no hyperlink API, so build the
    XML); the link's text runs are appended into the returned w:hyperlink."""
    r_id = paragraph.part.relate_to(url, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    paragraph._p.append(link)
    return link


def _add_text(paragraph, text: str, bold=False, italic=False, code=False, link=None, small=False,
              sup=False) -> None:
    """Add `text` to `paragraph` as one run with the given formatting, or as a hyperlink when
    `link` is a URL.
    """
    if not text:
        return
    if link is None:
        run = paragraph.add_run(text)
        run.bold, run.italic = bold or None, italic or None
        if sup:  # <sup>[1, 2]</sup> citation markers
            run.font.superscript = True
        if code:
            run.font.name = "Consolas"
        if small:  # <sub>...</sub> captions: small grey text
            run.font.size = Pt(8.5)
            run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
        return
    # Inside a hyperlink: a raw w:r with link styling.
    r = OxmlElement("w:r")
    rpr = OxmlElement("w:rPr")
    for tag, val in (("w:color", "0563C1"), ("w:u", "single")):
        el = OxmlElement(tag)
        el.set(qn("w:val"), val)
        rpr.append(el)
    if bold:
        rpr.append(OxmlElement("w:b"))
    if italic:
        rpr.append(OxmlElement("w:i"))
    r.append(rpr)
    t = OxmlElement("w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    r.append(t)
    link.append(r)


def _inline(paragraph, inline_token) -> None:
    """Render an `inline` token's children (text, bold, italic, links, breaks)."""
    bold = italic = small = sup = False
    link = None
    for child in inline_token.children or []:
        t = child.type
        if t == "text":
            _add_text(paragraph, child.content, bold, italic, link=link, small=small, sup=sup)
        elif t == "code_inline":
            _add_text(paragraph, child.content, bold, italic, code=True, link=link)
        elif t == "strong_open":
            bold = True
        elif t == "strong_close":
            bold = False
        elif t == "em_open":
            italic = True
        elif t == "em_close":
            italic = False
        elif t == "link_open":
            link = _hyperlink(paragraph, child.attrs.get("href", ""))
        elif t == "link_close":
            link = None
        elif t in ("softbreak",):
            _add_text(paragraph, " ", bold, italic, link=link)
        elif t == "hardbreak" or (t == "html_inline" and re.fullmatch(r"<br\s*/?>", child.content.strip(), re.I)):
            paragraph.add_run().add_break()
        elif t == "html_inline":
            # <sub>/<small> captions become small text, <sup> citation
            # markers superscript; any other tag is dropped rather than printed.
            tag = child.content.strip().lower()
            if re.fullmatch(r"<(sub|small)\b[^>]*>", tag):
                small = True
            elif re.fullmatch(r"</(sub|small)>", tag):
                small = False
            elif re.fullmatch(r"<sup\b[^>]*>", tag):
                sup = True
            elif tag == "</sup>":
                sup = False


def _rule(doc: Document) -> None:
    """A horizontal rule as a paragraph bottom border (not a table)."""
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(6)
    ppr = p._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", "BFBFBF")):
        bottom.set(qn(k), v)
    borders.append(bottom)
    ppr.append(borders)


def _shade(cell, hex_fill: str) -> None:
    """Fill table cell `cell` with background colour `hex_fill` (e.g. "D9E2F3")."""
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    for k, v in (("w:val", "clear"), ("w:color", "auto"), ("w:fill", hex_fill)):
        shd.set(qn(k), v)
    tcpr.append(shd)


def _table(doc: Document, tokens: list, i: int) -> int:
    """Render the table starting at tokens[i] (table_open); return the index after table_close."""
    rows, aligns, j = [], [], i + 1
    current = None
    while tokens[j].type != "table_close":
        tok = tokens[j]
        if tok.type == "tr_open":
            current = []
        elif tok.type == "tr_close":
            rows.append(current)
        elif tok.type in ("th_open", "td_open"):
            style = tok.attrs.get("style", "") or ""
            m = re.search(r"text-align:(\w+)", style)
            current.append({"header": tok.type == "th_open", "align": m.group(1) if m else None, "inline": None})
        elif tok.type == "inline" and current is not None:
            current[-1]["inline"] = tok
        j += 1
    if not rows:
        return j + 1
    ncols = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=ncols)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    # Column widths in proportion to each column's longest text (clamped, so
    # one long cell can't squeeze the rest), filling the text width.
    def _text_len(spec) -> int:
        """The longest line of a table cell's text (links counted by their text), for column widths."""
        if spec["inline"] is None:
            return 0
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", spec["inline"].content)  # link text only
        return max((len(part) for part in re.split(r"<br\s*/?>", text)), default=0)
    def _longest_word(spec) -> int:
        """The longest word in a table cell's text, so a column is never narrower than it."""
        if spec["inline"] is None:
            return 0
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", spec["inline"].content)
        return max((len(w) for w in re.split(r"\s+|<br\s*/?>", text)), default=0)
    weights = [min(max((_text_len(r[c]) for r in rows if c < len(r)), default=0), 45) or 3 for c in range(ncols)]
    # Each column first gets room for its longest unbreakable word, so short
    # values like "1.73%" never break mid-number; the rest of the width is
    # shared in proportion to each column's longest text.
    min_cm = [0.2 * min(max((_longest_word(r[c]) for r in rows if c < len(r)), default=0), 18) + 0.45
              for c in range(ncols)]
    spare = max(_TEXT_WIDTH_CM - sum(min_cm), 0)
    widths = [Cm(m + spare * w / sum(weights)) for m, w in zip(min_cm, weights)]
    small = Pt(9) if ncols >= 5 else Pt(9.5)
    for r_idx, row in enumerate(rows):
        for c_idx, spec in enumerate(row):
            cell = table.cell(r_idx, c_idx)
            cell.width = widths[c_idx]  # Word reads widths per cell
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            if spec["align"]:
                p.alignment = _ALIGN.get(spec["align"])
            if spec["inline"] is not None:
                _inline(p, spec["inline"])
            for run in p.runs:
                run.font.size = small
                if spec["header"]:
                    run.bold = True
            if spec["header"]:
                _shade(cell, "E7EEF7")
    doc.add_paragraph().paragraph_format.space_after = Pt(2)  # breathing room after the table
    return j + 1


def markdown_to_docx(markdown: str, out_path: Path) -> Path:
    """Convert `markdown` (headings, paragraphs, lists, tables, links, footnote markers) to a
    Word document at `out_path`; returns the path.
    """
    doc = Document()
    _setup(doc)
    tokens = _md.parse(markdown)
    list_stack: list[dict] = []  # {"ordered": bool}
    item_number: list[str] = []  # the current ordered item's own number, per level
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        t = tok.type
        if t == "heading_open":
            # "#" is the report title (Word's Title style); "##" -> Heading 1, ...
            h = doc.add_heading(level=min(int(tok.tag[1]) - 1, 4))
            _inline(h, tokens[i + 1])
            i += 3
            continue
        if t == "table_open":
            i = _table(doc, tokens, i)
            continue
        if t == "hr":
            _rule(doc)
        elif t in ("bullet_list_open", "ordered_list_open"):
            list_stack.append({"ordered": t == "ordered_list_open"})
            item_number.append("")
        elif t in ("bullet_list_close", "ordered_list_close"):
            list_stack.pop()
            item_number.pop()
        elif t == "list_item_open":
            item_number[-1] = tok.info or ""
        elif t == "paragraph_open":
            inline = tokens[i + 1]
            if list_stack:
                depth = len(list_stack)
                p = doc.add_paragraph()
                fmt = p.paragraph_format
                fmt.left_indent = Cm(0.75 * depth)
                fmt.first_line_indent = Cm(-0.5)
                fmt.space_after = Pt(2)
                marker = f"{item_number[-1]}." if list_stack[-1]["ordered"] else "•"
                p.add_run(f"{marker}\t")
                fmt.tab_stops.add_tab_stop(Cm(0.75 * depth))
            else:
                p = doc.add_paragraph()
            _inline(p, inline)
            i += 3
            continue
        elif t == "fence" or t == "code_block":
            p = doc.add_paragraph()
            _add_text(p, tok.content.rstrip("\n"), code=True)
        i += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(out_path)
    return out_path


def write_docx_beside(md_path: Path) -> Path | None:
    """Save <report>.docx next to <report>.md. A conversion failure never
    stops the run -- the Markdown report is already written."""
    try:
        return markdown_to_docx(md_path.read_text(encoding="utf-8"), md_path.with_suffix(".docx"))
    except PermissionError:
        print(f"    [docx] {md_path.with_suffix('.docx').name} is open in Word -- not updated")
    except Exception as e:  # noqa: BLE001 -- report and carry on
        print(f"    [docx] couldn't write {md_path.with_suffix('.docx').name}: {e.__class__.__name__}: {e}")
    return None


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        out = write_docx_beside(Path(arg))
        print(f"{arg} -> {out}" if out else f"{arg} -> failed")
