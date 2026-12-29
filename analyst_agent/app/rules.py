"""Applies Investment_Guidelines.docx's numeric criteria -- "The Right
Valuation" bands and "The Right Numbers" thresholds -- in code, so every
pass/fail is exact and reproducible. The LLM later interprets these
results; it never re-derives them.

Each N-year-trend line item also gets a trend description and an outlier
check. Keep the thresholds below in step with the guidelines document.
"""

import dataclasses

MET, NOT_MET, NA = "met", "not met", "n/a"
SYMBOL = {MET: "✅", NOT_MET: "❌", NA: "⚪"}


# ------------------------------------------------------------ formatting

def fmt(v: float | None, unit: str = "") -> str:
    """`v` for display: "n/a" for None, "12.34%" with unit "%", "1.2M" for millions,
    thousands separators from 100, else up to 3 significant decimals.
    """
    if v is None:
        return "n/a"
    if unit == "%":
        return f"{v:.2f}%"
    if abs(v) >= 1e6:
        return f"{v / 1e6:,.1f}M"
    if abs(v) >= 100:
        return f"{v:,.0f}"
    return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) < 1 else f"{v:.2f}"


# ------------------------------------------------------------- valuation

@dataclasses.dataclass
class ValuationResult:
    metric: str
    value: str
    band: str                 # the guideline band the value falls in
    status: str               # MET (desirable) / NOT_MET / NA
    criterion: str            # what the guidelines call desirable
    note: str = ""
    # False for a row shown for context only -- e.g. forward P/E when the
    # trailing P/E is available and is the one assessed.
    scored: bool = True


def _pe_band(v: float) -> str:
    """The guideline band for a P/E ratio `v` (Undervalued ... Grossly overvalued; negative
    earnings are "Not meaningful").
    """
    if v <= 0:
        return "Not meaningful (negative earnings)"
    if v < 5:
        return "Undervalued"
    if v <= 15:
        return "Fair value"
    if v <= 20:
        return "Slightly overvalued"
    return "Grossly overvalued"


def _peg_band(v: float) -> str:
    """The guideline band for a PEG ratio `v` (Undervalued ... Grossly overvalued; negative
    growth or earnings are "Not meaningful").
    """
    if v <= 0:
        return "Not meaningful (negative growth or earnings)"
    if v < 0.5:
        return "Undervalued"
    if v <= 1:
        return "Fair value"
    if v <= 2:
        return "Slightly overvalued"
    return "Grossly overvalued"


def evaluate_valuation(val: dict[str, float | None]) -> list[ValuationResult]:
    """Assess each valuation metric in `val` (P/E, PEG, P/B, yield, ...) against its guideline
    band. Trailing P/E is scored; forward P/E only when trailing is missing. Returns one
    ValuationResult per metric (value, band, met / not met / n/a, scored or informational).
    """
    out = []
    good_pe = ("Undervalued", "Fair value")

    # Trailing P/E is assessed by default (actual earnings); forward P/E
    # (analyst estimates) is used only when trailing is missing. A negative
    # trailing P/E isn't "missing" -- it means losses, which isn't desirable.
    trailing, forward = val.get("pe_trailing"), val.get("pe_forward")
    use_forward = trailing is None and forward is not None
    for key, name, v in (("pe_trailing", "P/E (trailing)", trailing), ("pe_forward", "P/E (forward)", forward)):
        assessed = (key == "pe_forward") == use_forward
        band = _pe_band(v) if v is not None else "No data"
        status = NA if v is None else (MET if band in good_pe else NOT_MET)
        if not assessed:
            note = "Shown for context; trailing P/E is the one assessed." if key == "pe_forward" else ""
        elif key == "pe_forward":
            note = "Assessed because trailing P/E is missing (forward P/E rests on analyst estimates)."
        else:
            note = "Negative: the company made a loss over the trailing twelve months." if v is not None and v <= 0 else ""
        out.append(ValuationResult(name, fmt(v), band, status, "Undervalued or fair value (P/E ≤ 15)",
                                   note=note, scored=assessed))

    v = val.get("peg")
    band = _peg_band(v) if v is not None else "No data"
    out.append(ValuationResult("PEG ratio", fmt(v), band,
                               NA if v is None or v <= 0 else (MET if band in good_pe else NOT_MET),
                               "Undervalued or fair value (PEG ≤ 1)",
                               note="Yahoo's PEG uses analyst growth estimates."))

    v = val.get("pb")
    band = ("Undervalued" if v <= 1 else "Fair value or overvalued (industry-dependent)") if v is not None else "No data"
    out.append(ValuationResult("P/B ratio", fmt(v), band, NA if v is None else (MET if v <= 1 else NOT_MET),
                               "Undervalued (P/B ≤ 1)"))

    v = val.get("week52_pct")
    band = ("Reasonable" if v < 50 else "Expensive") if v is not None else "No data"
    out.append(ValuationResult("Position in 52-week range", fmt(v, "%"), band,
                               NA if v is None else (MET if v < 50 else NOT_MET), "Reasonable (< 50%)"))

    v = val.get("div_yield")
    band = ("Good dividend play" if v >= 4 else "Poor dividend play") if v is not None else "No data"
    out.append(ValuationResult("Dividend yield", fmt(v, "%"), band,
                               NA if v is None else (MET if v >= 4 else NOT_MET), "Good dividend play (≥ 4%)"))
    return out


# --------------------------------------------------------------- numbers

@dataclasses.dataclass
class Check:
    criterion: str
    status: str
    detail: str


@dataclasses.dataclass
class LineItemResult:
    category: str
    name: str
    unit: str
    years: list[str]
    values: list[float | None]  # oldest -> newest, aligned with years
    checks: list[Check]
    trend: str
    outliers: str
    notes: list[str]


def _series(years, values):
    """The (year, value) pairs of `years` and `values` that have a value."""
    return [(y, v) for y, v in zip(years, values) if v is not None]


def _gt(threshold: float, unit: str = ""):
    """A check function: is the latest value above `threshold` (in `unit`)?"""
    def check(pts):
        """Check (year, value) points `pts`: met if the latest is above the threshold; the
        detail says how many years met it.
        """
        if not pts:
            return Check(f"> {fmt(threshold, unit)}", NA, "no data")
        met_years = [y for y, v in pts if v > threshold]
        y, v = pts[-1]
        return Check(f"> {fmt(threshold, unit)}", MET if v > threshold else NOT_MET,
                     f"latest FY{y} {fmt(v, unit)}; met in {len(met_years)} of {len(pts)} year(s)")
    return check


def _lt(threshold: float, unit: str = ""):
    """A check function: is the latest value below `threshold` (in `unit`)?"""
    def check(pts):
        """Check (year, value) points `pts`: met if the latest is below the threshold; the
        detail says how many years met it.
        """
        if not pts:
            return Check(f"< {fmt(threshold, unit)}", NA, "no data")
        met_years = [y for y, v in pts if v < threshold]
        y, v = pts[-1]
        return Check(f"< {fmt(threshold, unit)}", MET if v < threshold else NOT_MET,
                     f"latest FY{y} {fmt(v, unit)}; met in {len(met_years)} of {len(pts)} year(s)")
    return check


def _positive(unit: str = ""):
    """A check function: is the value positive in every year?"""
    def check(pts):
        """Check (year, value) points `pts`: met if every value is positive; the detail names
        the years that weren't.
        """
        if not pts:
            return Check("Positive", NA, "no data")
        neg = [y for y, v in pts if v <= 0]
        return Check("Positive", NOT_MET if neg else MET,
                     f"positive in all {len(pts)} year(s)" if not neg else f"not positive in FY{', FY'.join(neg)}")
    return check


def _monotonic(direction: str, label: str):
    """A check function named `label`: does the value rise (`direction` "up") or fall every
    year?
    """
    def check(pts):
        """Check (year, value) points `pts` for a steady rise or fall; n/a with fewer than 2 years."""
        if len(pts) < 2:
            return Check(label, NA, f"needs ≥ 2 years of data (have {len(pts)})")
        diffs = [b[1] - a[1] for a, b in zip(pts, pts[1:])]
        ok = all(d > 0 for d in diffs) if direction == "up" else all(d < 0 for d in diffs)
        caveat = " (only 2 years of data)" if len(pts) == 2 else ""
        return Check(label, MET if ok else NOT_MET, f"across FY{pts[0][0]}–FY{pts[-1][0]}{caveat}")
    return check


_GROWING = _monotonic("up", "Growing consecutively")
_INCREASING = _monotonic("up", "Increasing")
_DECREASING = _monotonic("down", "Decreasing")

# (category, display name, trend-table row label, unit, checks) -- mirrors
# "THE RIGHT NUMBERS" in Investment_Guidelines.docx.
NUMBERS_SPEC = [
    ("Income performance", "Revenue growth", "Revenue growth %", "%", [_gt(15, "%"), _GROWING]),
    ("Income performance", "Net profit margin", "Net profit margin %", "%", [_gt(8, "%"), _GROWING]),
    ("Income performance", "Net profit growth", "Net profit growth %", "%", [_gt(15, "%"), _GROWING]),
    ("Income performance", "Diluted EPS", "Diluted EPS", "", [_GROWING]),
    ("Income performance", "Dividend payout ratio", "Dividend payout ratio %", "%", [_gt(15, "%"), _GROWING]),
    ("Management effectiveness", "ROA", "Return on assets %", "%", [_GROWING]),
    ("Management effectiveness", "ROE", "Return on equity %", "%", [_gt(15, "%"), _GROWING]),
    ("Management effectiveness", "Operating CF / Net income", "Operating CF / Net income", "", [_positive(), _GROWING]),
    ("Management effectiveness", "CAPEX ratio", "CAPEX ratio (CapEx / Net income)", "", [_lt(0.8)]),
    ("Cash flow health", "Free cash flow", "Free cash flow", "", [_positive(), _GROWING]),
    ("Cash flow health", "Free cash flow growth", "Free cash flow growth %", "%", [_gt(15, "%")]),
    ("Balance sheet health", "Current ratio", "Current ratio", "", [_gt(1)]),
    ("Balance sheet health", "Cash ratio", "Cash ratio", "", [_gt(0.5)]),
    ("Balance sheet health", "Total debt / EBITDA", "Total debt / EBITDA", "", [_DECREASING]),
    ("Balance sheet health", "Total debt / Shareholder equity", "Total debt / Shareholder equity", "", [_DECREASING]),
    ("Balance sheet health", "NAV per share", "NAV (book value) per share", "", [_INCREASING]),
]


def describe_trend(pts, unit: str) -> str:
    """A one-sentence description of (year, value) points `pts` in `unit`: the values in
    order and their overall shape (rose, fell, mixed).
    """
    if not pts:
        return "No data."
    path = " → ".join(f"FY{y} {fmt(v, unit)}" for y, v in pts)
    if len(pts) == 1:
        return f"{path} (single year; no trend)."
    moves = ["rose" if b[1] > a[1] else "fell" if b[1] < a[1] else "was flat" for a, b in zip(pts, pts[1:])]
    if len(moves) == 1:
        shape = moves[0]
    elif all(m == "rose" for m in moves):
        shape = "rising each year"
    elif all(m == "fell" for m in moves):
        shape = "falling each year"
    else:
        shape = ", then ".join(moves)
    return f"{path}: {shape}."


def _median(xs: list[float]) -> float:
    """The median of `xs` (non-empty)."""
    s = sorted(xs)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def find_outliers(pts, unit: str) -> str:
    """Each year is compared against the OTHER years (leave-one-out):

    - 3 points: an outlier when the other two agree (within 25% of each
      other) and this one departs from their average by > 50%, or flips sign.
    - 4+ points: an outlier when it sits more than 3 robust standard
      deviations (1.4826 x MAD) from the others' median AND more than 50%
      away from it, or flips sign against others that all share one sign.
      Median/MAD rather than mean/stdev so one extreme year can't hide
      another.
    """
    if len(pts) < 3:
        return f"Not assessable (only {len(pts)} data point{'s' if len(pts) != 1 else ''})."
    tiny = 1e-9
    flagged = []
    for i, (y, v) in enumerate(pts):
        others = [p[1] for j, p in enumerate(pts) if j != i]
        if len(others) == 2:
            centre = sum(others) / 2
            consistent = max(others) - min(others) <= 0.25 * max(max(abs(o) for o in others), tiny)
            departs = abs(v - centre) > 0.5 * max(abs(centre), tiny)
        else:
            centre = _median(others)
            robust_sd = 1.4826 * _median([abs(o - centre) for o in others])
            consistent = True  # the MAD term already scales with how much the others vary
            departs = abs(v - centre) > max(3 * robust_sd, 0.5 * max(abs(centre), tiny))
        same_sign = all(o > 0 for o in others) or all(o < 0 for o in others)
        flips = same_sign and abs(centre) > tiny and (v > 0) != (centre > 0)
        if consistent and (departs or flips):
            flagged.append((y, f"FY{y} ({fmt(v, unit)} vs ~{fmt(centre, unit)} in the other years)"))
    if not flagged:
        return "None detected."
    if len(flagged) > 1:
        # Several years each "standing out" means the series swings between
        # levels -- volatility, not one unusual year.
        years = " and ".join(f"FY{y}" for y, _ in flagged)
        return f"No single outlier: {years} each depart from the rest, so the series is volatile rather than having one unusual year."
    return f"Outlier: {flagged[0][1]}."


def evaluate_numbers(years: list[str], trend: dict[str, list[float | None]]) -> list[LineItemResult]:
    """Assess each financial line item in NUMBERS_SPEC from the summary report's trend table
    (`years`, `trend` = {row name: values per year}): its checks, trend description and
    outliers. Returns one LineItemResult per item, with notes for missing rows.
    """
    out = []
    for category, name, row, unit, checks in NUMBERS_SPEC:
        values = trend.get(row, [None] * len(years))
        pts = _series(years, values)
        notes = []
        if not pts:
            notes.append(f"Row '{row}' missing or empty in the summary report.")
        else:
            missing = [f"FY{y}" for y, v in zip(years, values) if v is None]
            # Growth rows are always blank in the earliest year (no prior
            # year to grow from) -- only worth noting for other rows.
            if missing and not (row.endswith("growth %") and missing == [f"FY{years[0]}"]):
                notes.append(f"No value for {', '.join(missing)}; checks use the remaining years only.")
        if name == "Dividend payout ratio" and any(v > 100 for _, v in pts):
            over = [f"FY{y}" for y, v in pts if v > 100]
            notes.append(f"Above 100% in {', '.join(over)}: dividends exceeded that year's earnings.")
        out.append(LineItemResult(category, name, unit, years, values, [c(pts) for c in checks],
                                  describe_trend(pts, unit), find_outliers(pts, unit), notes))
    return out


def score(statuses: list[str]) -> str:
    """"<met>/<assessed> criteria met" for `statuses`, noting how many weren't assessable."""
    met, assessed = statuses.count(MET), sum(s != NA for s in statuses)
    return f"{met}/{assessed} criteria met" + (f" ({statuses.count(NA)} not assessable)" if NA in statuses else "")
