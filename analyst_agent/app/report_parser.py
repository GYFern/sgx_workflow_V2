"""Parses a summary_agent summary report back into structured parts: the
valuation figures, the N-year trend table, and each qualitative answer.

Footnote markers ("[1, 3]") are swapped for their page references
("(Q&M_2025_AR.pdf, p. 41; ...)") inline, so an answer keeps its evidence
when it's handed to the LLM on its own, away from its Sources list.
"""

import dataclasses
import math
import re
from pathlib import Path

_TITLE_RE = re.compile(r"^# (?P<company>.+) \((?P<ticker>[^()]+)\) — summary report\s*$")
_NUM_RE = r"(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)"
# "[1, 3]", or superscript "<sup>[1, 3]</sup>" in reports from 2026-10-19 on.
_FOOTNOTE_RE = re.compile(r"\s*(?:<sup>)?\[(\d+(?:\s*,\s*\d+)*)\](?:</sup>)?")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")

# Valuation bullet label (prefix) -> key
_VALUATION_KEYS = {
    "P/E (trailing)": "pe_trailing",
    "P/E (forward)": "pe_forward",
    "PEG ratio": "peg",
    "P/B ratio": "pb",
    "Position in 52-week range": "week52_pct",
    "Dividend yield": "div_yield",
}


@dataclasses.dataclass
class Answer:
    question: str
    text: str  # prose with inline page references


@dataclasses.dataclass
class SummaryReport:
    path: Path
    company: str
    ticker: str
    meta_line: str                          # the report's "_Generated: ..._" line
    valuation: dict[str, float | None]      # see _VALUATION_KEYS
    trend_years: list[str]                  # oldest -> newest
    trend: dict[str, list[float | None]]    # row label -> values, oldest -> newest
    sections: dict[str, list[Answer]]       # qualitative header -> answers


def _to_float(s: str) -> float | None:
    """`s` as a float (None if it isn't a number or is NaN)."""
    try:
        v = float(s)
    except ValueError:
        return None
    return None if math.isnan(v) else v


def _parse_valuation(lines: list[str]) -> dict[str, float | None]:
    """The valuation metrics from the summary report's valuation lines ("- P/E (trailing): 12.3"),
    as {key: value or None}.
    """
    out = {key: None for key in _VALUATION_KEYS.values()}
    for line in lines:
        if not line.startswith("- "):
            continue
        for label, key in _VALUATION_KEYS.items():
            if line[2:].startswith(label):
                m = re.search(r":\s*" + _NUM_RE, line)
                out[key] = _to_float(m.group(1)) if m else None
    return out


def _parse_trend(lines: list[str]) -> tuple[list[str], dict[str, list[float | None]]]:
    """The summary report's financial trend table: (fiscal years, {row name: values per year})."""
    rows = [line for line in lines if line.startswith("|")]
    if len(rows) < 3:
        return [], {}
    split = lambda row: [c.strip() for c in row.strip().strip("|").split("|")]
    years = [y[:4] if re.match(r"\d{4}", y) else y for y in split(rows[0])[1:]]
    trend = {}
    for row in rows[2:]:  # rows[1] is the |:---| separator
        cells = split(row)
        trend[cells[0]] = [_to_float(c) for c in cells[1:]]
    # The table is newest-first; everything downstream works oldest-first.
    return years[::-1], {label: values[::-1] for label, values in trend.items()}


def _inline_footnotes(body: list[str]) -> str:
    """Answer prose with "[n]" replaced by the matching Sources entry, minus
    the Sources list and the "_Based on N chunk(s)_" note."""
    if "**Sources**" in body:
        cut = body.index("**Sources**")
        prose, source_lines = body[:cut], body[cut + 1:]
    else:
        prose, source_lines = body, []
    sources = {}
    for line in source_lines:
        m = re.match(r"^(\d+)\.\s+(.*)$", line)
        if m:
            sources[int(m.group(1))] = _MD_LINK_RE.sub(r"\1", m.group(2)).strip()

    def repl(m: re.Match) -> str:
        """Replace numbered citation markers with their source labels "(doc, p. N)"."""
        labels = [sources[int(n)] for n in re.findall(r"\d+", m.group(1)) if int(n) in sources]
        return f" ({'; '.join(labels)})" if labels else m.group(0)

    text = "\n".join(line for line in prose if not line.startswith("_Based on")).strip()
    text = _MD_LINK_RE.sub(r"\1", text)  # older reports cited with inline links
    return _FOOTNOTE_RE.sub(repl, text) if sources else text


def parse_summary_report(path: Path) -> SummaryReport:
    """Parse a summary agent's summary_report.md into a SummaryReport: company, ticker,
    its sections and their answers, valuation metrics and the trend table.
    Raises ValueError if it isn't one.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    m = _TITLE_RE.match(lines[0]) if lines else None
    if not m:
        raise ValueError(f"{path} doesn't start with a summary_agent title line")
    meta_line = next((line for line in lines[1:6] if line.startswith("_Generated")), "")

    # Split into blocks by heading: (level, title, body lines)
    blocks: list[tuple[int, str, list[str]]] = []
    for line in lines[1:]:
        h = re.match(r"^(#{2,3}) (.+)$", line)
        if h:
            blocks.append((len(h.group(1)), h.group(2).strip(), []))
        elif blocks and line.strip() not in ("", "---"):
            blocks[-1][2].append(line.strip())

    valuation, years, trend = {}, [], {}
    sections: dict[str, list[Answer]] = {}
    current_header = None
    for level, title, body in blocks:
        if level == 2:
            current_header = None if title.startswith("Quantitative indicators") else title
            if current_header:
                sections[current_header] = []
        elif title.startswith("Valuation"):
            valuation = _parse_valuation(body)
        elif re.match(r"\d+-year trend", title):
            years, trend = _parse_trend(body)
        elif current_header:
            sections[current_header].append(Answer(title, _inline_footnotes(body)))

    return SummaryReport(path, m.group("company"), m.group("ticker"), meta_line,
                         valuation or _parse_valuation([]), years, trend, sections)
