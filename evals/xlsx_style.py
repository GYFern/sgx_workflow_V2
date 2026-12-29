"""Formatting for the Summary sheets of calibration_cases.xlsx (calibrate.write_cases) and
metric_scores.xlsx (trends.write), so both read the same way:

- results (table cells) in black, in bordered tables with a dark header row and banded rows;
- notes and explanations in blue-grey, wrapped to a readable width, **bold** kept from the text;
- the worked kappa example in a shaded box;
- kappa and rating cells shaded by how good they are (green / yellow / red / grey, text stays black).

SummarySheet writes row by row (title, heading, notes, table) and styles as it goes.
"""

import math

from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.styles import Alignment, Border, Font as _Font, PatternFill, Side

TITLE = "1F3864"        # navy: sheet title and section headings
HEADER = "1F4E78"       # table header fill (white text)
NOTE = "44546A"         # blue-grey: every note and explanation
BAND = "F2F2F2"         # every other table row
BOX = "E8F0FA"          # the worked example's box
FILLS = {"good": "C6EFCE", "mixed": "FFEB9C", "bad": "FFC7CE", "none": "E7E6E6"}
NOTE_WIDTH = 140        # notes are wrapped across the first columns adding up to about this many characters

def Font(**kw) -> _Font:
    """An openpyxl Font in Calibri unless `name` is given, so every cell uses the same typeface."""
    return _Font(name=kw.pop("name", "Calibri"), **kw)


_thin = Side(style="thin", color="BFBFBF")
_BORDER = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)

LEGEND = ("Colours: green = ready to gate or a condition met, kappa substantial or better, fails trusted, or clean "
          "passes; yellow = kappa moderate, or rare missed problems; red = not ready or a condition not met, kappa fair "
          "or worse, fails not trusted, or passes that miss problems; grey = not measured yet (n/a, too few reviews). "
          "Only the shading changes: the results themselves are in black.")
KAPPA_LEGEND = ("Colours in the Kappa with you column: green = substantial or better; yellow = moderate; red = fair "
                "or worse; grey = n/a (not measurable yet). Only the shading changes: the results are in black.")


def kappa_grade(text) -> str | None:
    """The shade for a kappa cell from its text ("0.40 (fair)", "0.83 (almost perfect), rough",
    "n/a: ..."): "good", "mixed", "bad", "none" (n/a), or None (no shading, e.g. "-")."""
    t = str(text or "")
    if t.startswith("n/a"):
        return "none"
    if "almost perfect" in t or "substantial" in t:
        return "good"
    if "moderate" in t:
        return "mixed"
    if any(w in t for w in ("fair", "slight", "poor")):
        return "bad"
    return None


def rating_grade(text) -> str | None:
    """The shade for a metric's rating (calibrate._rating, _pass_rating): "good" fails trusted or clean,
    "mixed" rare misses, "bad" not trusted or misses problems, "none" too few reviews; None otherwise."""
    t = str(text or "")
    return ("good" if t.startswith(("fails trusted", "clean")) else "mixed" if t.startswith("rare misses")
            else "bad" if t.startswith(("not trusted", "misses problems"))
            else "none" if t.startswith("too few") else None)


def gate_grade(text) -> str | None:
    """The shade for a Ready to gate cell (calibrate.gate_rows): "good" yes, "none" a condition not
    measurable yet (not measured yet, too few reviews, no reviewed fails, n/a), "bad" no; None otherwise."""
    t = str(text or "")
    if t.startswith("no: ") and any(w in t for w in ("not measured yet", "too few reviews", "no reviewed fails", "n/a")):
        return "none"
    return "good" if t.startswith("yes") else "bad" if t.startswith("no") else None


def _rich(text: str, size: float, color: str, bold: bool = False) -> CellRichText | str:
    """`text` with **bold** markers turned into bold runs (markers and backticks dropped), in the given
    font size and colour; a plain string if there's nothing to make bold."""
    text = text.replace("`", "")
    if "**" not in text:
        return text
    parts = text.split("**")
    blocks = [TextBlock(InlineFont(rFont="Calibri", sz=size, color=color, b=bold or i % 2 == 1), p)
              for i, p in enumerate(parts) if p]
    return CellRichText(blocks)


class SummarySheet:
    """Writes a Summary sheet row by row in the shared style. `ws`: an openpyxl worksheet; `widths`:
    the column widths (characters), which also set how far notes are wrapped (NOTE_WIDTH). Gridlines
    are hidden: the tables have their own borders."""

    def __init__(self, ws, widths: tuple):
        """Set the column widths and hide gridlines; `self.row` is the last row written (0 = none)."""
        self.ws, self.widths, self.row = ws, widths, 0
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
        ws.sheet_view.showGridLines = False
        total, self.note_cols = 0, len(widths)
        for i, w in enumerate(widths, start=1):
            total += w
            if total >= NOTE_WIDTH:
                self.note_cols = i
                break
        self.note_chars = sum(widths[:self.note_cols])

    def blank(self, n: int = 1):
        """Leave `n` empty rows."""
        self.row += n

    def title(self, text: str):
        """The sheet's title: large, bold, navy."""
        self.row += 1
        cell = self.ws.cell(row=self.row, column=1, value=text)
        cell.font = Font(size=15, bold=True, color=TITLE)
        self.ws.row_dimensions[self.row].height = 24

    def heading(self, text: str):
        """A section heading above a table or a block of notes: bold, navy, with a line under it."""
        self.row += 1
        cell = self.ws.cell(row=self.row, column=1, value=text)
        cell.font = Font(size=12, bold=True, color=TITLE)
        for col in range(1, self.note_cols + 1):
            self.ws.cell(row=self.row, column=col).border = Border(bottom=Side(style="medium", color=TITLE))
        self.ws.row_dimensions[self.row].height = 20
        return self.row

    def note(self, text: str, boxed: bool = False):
        """One note line in blue-grey, wrapped across the first columns. Markdown-ish text from the
        report: "- " starts a bullet, "  - " a sub-bullet, "**x**" is bold, a short line ending in ":"
        is a bold sub-heading, "" an empty row. `boxed`: shade it (the worked example). Returns the row."""
        self.row += 1
        r = self.row
        if not text.strip():
            if boxed:
                self._box(r)
            self.ws.row_dimensions[r].height = 6
            return r
        text = text.replace("**", "\0").replace("*", "").replace("\0", "**")   # drop markdown italics
        sub = text.startswith("  - ")
        if text.startswith("- ") or sub:
            text = ("◦ " if sub else "• ") + text.lstrip()[2:]
        head = text.endswith(":") and len(text) < 120 and not text.startswith(("•", " "))
        cell = self.ws.cell(row=r, column=1, value=_rich(text, 10, NOTE, bold=head))
        cell.font = Font(size=10, color=NOTE, bold=head)
        cell.alignment = Alignment(wrap_text=True, vertical="top", indent=3 if sub else 0)
        if self.note_cols > 1:
            self.ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=self.note_cols)
        # Excel doesn't size merged rows to fit, so estimate: about 1 character per width unit at 10pt.
        lines = max(1, math.ceil(len(text.replace("**", "")) / (self.note_chars * (0.9 if sub else 1.0))))
        self.ws.row_dimensions[r].height = 14 * lines + 4
        if boxed:
            self._box(r)
        return r

    def notes(self, lines: list[str], boxed: bool = False):
        """note() for each of `lines`; returns the first row written (or None if no lines)."""
        first = None
        for line in lines:
            r = self.note(line, boxed)
            first = first or r
        return first

    def _box(self, r: int):
        """Shade row `r` across the note columns (the worked example's box)."""
        for col in range(1, self.note_cols + 1):
            self.ws.cell(row=r, column=col).fill = PatternFill("solid", fgColor=BOX)

    def table(self, header: list, rows: list[list], grade: dict | None = None, merge_last: int = 0,
              left: tuple = (0, 1), shades: list[dict] | None = None):
        """A bordered table: `header` in white on navy, then `rows` in black with every other row banded.
        `grade`: {column index (0-based): function(value) -> "good" / "mixed" / "bad" / "none" / None},
        to shade those cells (kappa_grade, rating_grade). `merge_last`: if > 0, merge the last column's
        cell across to this column (1-based), so a long last column (companies) fits on one line. `left`:
        the columns (0-based) aligned left (names, text); the rest are centred. `shades`: per row,
        {column index (0-based): "good" / "mixed" / "bad" / "none"}, for shading that depends on other
        cells of the row (e.g. a mean against its pass mark); it takes precedence over `grade`.
        Returns the header's row number."""
        self.row += 1
        head = self.row
        for col, value in enumerate(header, start=1):
            cell = self.ws.cell(row=head, column=col, value=value)
            cell.font = Font(bold=True, color="FFFFFF", size=10)
            cell.fill = PatternFill("solid", fgColor=HEADER)
            cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
            cell.border = _BORDER
        self._merge(head, len(header), merge_last, header=True)
        for i, values in enumerate(rows):
            self.row += 1
            band = PatternFill("solid", fgColor=BAND) if i % 2 else None
            for col, value in enumerate(values, start=1):
                cell = self.ws.cell(row=self.row, column=col, value=value)
                cell.font = Font(color="000000", size=10)
                cell.border = _BORDER
                cell.alignment = Alignment(wrap_text=True, vertical="top",
                                           horizontal=None if col - 1 in left else "center")
                shade = ((shades[i] if shades else {}).get(col - 1)
                         or (grade or {}).get(col - 1, lambda v: None)(value))
                if shade:
                    cell.fill = PatternFill("solid", fgColor=FILLS[shade])
                elif band:
                    cell.fill = band
            self._merge(self.row, len(values), merge_last, fill=band)
        return head

    def _merge(self, r: int, last: int, to: int, header: bool = False, fill=None):
        """Merge row `r`'s cell in column `last` across to column `to` (no-op if `to` <= `last`),
        keeping the border, header fill or band on the merged cells."""
        if to <= last:
            return
        for col in range(last + 1, to + 1):
            cell = self.ws.cell(row=r, column=col)
            cell.border = _BORDER
            if header:
                cell.fill = PatternFill("solid", fgColor=HEADER)
            elif fill:
                cell.fill = fill
        self.ws.merge_cells(start_row=r, start_column=last, end_row=r, end_column=to)

    def link(self, cell_row: int, text: str, target_row: int):
        """Put `text` in column A of `cell_row` as a link to row `target_row` of this sheet."""
        cell = self.ws.cell(row=cell_row, column=1)
        cell.value = text
        cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{self.ws.title}'!A{target_row}")
        cell.font = Font(size=10, color="0563C1", underline="single")
        self.ws.row_dimensions[cell_row].height = 18
