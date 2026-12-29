"""Loads Investment_Guidelines.docx and splits it into its four pillars.

The text of each pillar is given to the LLM verbatim, so editing the
document changes the qualitative analysis without touching code. The
numeric thresholds for valuation and numbers are ALSO encoded in
app/rules.py (they're applied in code, not by the LLM) -- keep the two in
step when the document's numbers change.
"""

import dataclasses

import docx

from app.config import GUIDELINES_PATH

PILLARS = ("valuation", "numbers", "management", "business")
_HEADINGS = {
    "THE RIGHT VALUATION": "valuation",
    "THE RIGHT NUMBERS": "numbers",
    "THE RIGHT MANAGEMENT": "management",
    "THE RIGHT BUSINESS": "business",
    "OVERALL VERDICT RULE": "verdict",  # parsed by app/verdict.py
}


@dataclasses.dataclass
class Guidelines:
    text: dict[str, str]  # pillar (or "verdict") -> guideline text
    tables: str           # the valuation band tables, rendered as markdown


def load_guidelines(path=GUIDELINES_PATH) -> Guidelines:
    """Read Investment_Guidelines.docx: the text under each pillar's heading (and the verdict
    section), plus its tables as text. Returns Guidelines.
    """
    document = docx.Document(str(path))
    lines: dict[str, list[str]] = {p: [] for p in (*PILLARS, "verdict")}
    current = None
    for para in document.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        if text.upper() in _HEADINGS:
            current = _HEADINGS[text.upper()]
        elif current:
            lines[current].append(text)

    tables = []
    for table in document.tables:
        rows = [[c.text.strip() for c in row.cells] for row in table.rows]
        if not rows:
            continue
        tables.append("| " + " | ".join(rows[0]) + " |")
        tables.append("|" + "---|" * len(rows[0]))
        tables += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        tables.append("")

    missing = [p for p in PILLARS if not lines[p]]
    if missing:
        raise ValueError(f"{path} has no content under: {', '.join(missing)} -- expected headings {list(_HEADINGS)}")
    return Guidelines(text={p: "\n".join(v) for p, v in lines.items()}, tables="\n".join(tables))
