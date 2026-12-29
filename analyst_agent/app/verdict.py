"""The guidelines' "Overall verdict rule", applied in code:

    a pillar is MET if at least half of its criteria are met;
    the verdict follows from how many of the four pillars are met
    (1 -> avoid/sell, 2 -> watchlist, 3 or 4 -> buy).

Both parts are read from Investment_Guidelines.docx (app/guidelines.py), so
editing the rule there changes the verdict without touching code. The LLM
explains the verdict; it never decides it -- the same inputs always give
the same answer.

What counts as a criterion, per pillar:
    valuation  -- each scored valuation metric (5)
    numbers    -- each "Desirable if ..." check across the line items (23)
    management -- each guideline question
    business   -- each guideline question
For management and business, a question assessed "Desirable" counts 1,
"Partly desirable" counts 0.5 (half credit -- the user's choice: such items
are genuine trade-offs, meeting some of the guideline's conditions but not
all), and "Undesirable" / "Insufficient evidence" count 0. Any criterion
that can't be assessed counts as NOT met -- absent evidence isn't evidence
of quality.
"""

import dataclasses
import math
import re

DEFAULT_FRACTION = 0.5
DEFAULT_MAPPING = {1: "Avoid / Sell", 2: "Watchlist", 3: "Buy", 4: "Buy"}

_FRACTION_WORDS = {"half": 0.5, "one third": 1 / 3, "a third": 1 / 3, "two thirds": 2 / 3,
                   "two-thirds": 2 / 3, "three quarters": 0.75, "majority": 0.5000001}
_MAPPING_RE = re.compile(r"^\s*(\d)\s*pillars?\s*(?:are\s*|is\s*)?met\s*[–—:\-]+\s*(.+?)\s*$", re.IGNORECASE)


@dataclasses.dataclass
class VerdictRule:
    fraction: float           # share of a pillar's criteria that must be met
    fraction_text: str        # how the guidelines phrase it, e.g. "at least half"
    mapping: dict[int, str]   # pillars met -> verdict label
    text: str                 # the rule as written in the document
    warnings: list[str]


@dataclasses.dataclass
class PillarResult:
    name: str
    met: float                # can be fractional: "Partly desirable" earns half credit
    total: int
    is_met: bool
    needed: int               # criteria needed to meet the pillar

    @property
    def basis(self) -> str:
        """"<met>/<total> criteria met (needs ≥ <needed>)" for the report."""
        return f"{self.met:g}/{self.total} criteria met (needs ≥ {self.needed})"


def _label(raw: str) -> str:
    """'avoid/sell' -> 'Avoid / Sell'."""
    return " / ".join(part.strip().title() for part in raw.split("/"))


def parse_rule(text: str) -> VerdictRule:
    """Read the verdict rule from the guidelines' wording (e.g. "at least half of the criteria"):
    the fraction of criteria a pillar needs, with warnings where it had to assume.
    """
    warnings = []
    fraction, fraction_text = None, ""
    lowered = text.lower()
    pct = re.search(r"at least\s+(\d+(?:\.\d+)?)\s*%", lowered)
    if pct:
        fraction, fraction_text = float(pct.group(1)) / 100, f"at least {pct.group(1)}%"
    else:
        for word, value in _FRACTION_WORDS.items():
            if word in lowered:
                fraction, fraction_text = value, f"at least {word}" if word != "majority" else "a majority"
                break
    if fraction is None:
        fraction, fraction_text = DEFAULT_FRACTION, "at least half"
        warnings.append("Couldn't read the pillar-met threshold from the guidelines; assumed 'at least half'.")

    mapping = {}
    for line in text.splitlines():
        m = _MAPPING_RE.match(line)
        if m:
            mapping[int(m.group(1))] = _label(m.group(2))
    if not mapping:
        mapping = dict(DEFAULT_MAPPING)
        warnings.append("Couldn't read the pillars-met → verdict mapping from the guidelines; used the default.")
    if 0 not in mapping:
        # The guidelines start at 1 pillar; 0 can only be at least as bad.
        mapping[0] = mapping[min(mapping)]
    return VerdictRule(fraction, fraction_text, mapping, text.strip(), warnings)


ASSESSMENT_CREDIT = {"Desirable": 1.0, "Partly desirable": 0.5, "Undesirable": 0.0, "Insufficient evidence": 0.0}


def assessment_credit(assessments: list[str]) -> float:
    """The criteria met by a list of assessments (Desirable 1, Partly desirable ½, else 0)."""
    return sum(ASSESSMENT_CREDIT.get(a, 0.0) for a in assessments)


def pillar_result(name: str, met: float, total: int, rule: VerdictRule) -> PillarResult:
    """Whether pillar `name` is met: `met` credit out of `total` criteria against the rule's
    fraction (rounded up, at least 1).
    """
    # "At least half" of 5 criteria means 3. round() first so float noise
    # (e.g. 0.5 * 4 = 2.0000000001) can't push the ceiling up a whole step.
    needed = max(1, math.ceil(round(rule.fraction * total, 9))) if total else 1
    return PillarResult(name, met, total, total > 0 and met >= needed, needed)


def decide(pillars: list[PillarResult], rule: VerdictRule) -> tuple[str, int]:
    """(verdict label, number of pillars met)."""
    n = sum(p.is_met for p in pillars)
    return rule.mapping.get(n, rule.mapping[max(k for k in rule.mapping if k <= n)]), n
