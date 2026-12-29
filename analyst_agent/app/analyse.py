"""Runs the four-pillar analysis of one summary report against
Investment_Guidelines.docx, then the verdict.

    The right valuation  <- report's "Valuation" section      } rules.py applies the thresholds,
    The right numbers    <- report's "N-year trend" table      } the LLM interprets (1 call)
    The right management <- Remuneration, Insider Transactions,
                            Management qualifications & experience   (1 call)
    The right business   <- Understanding the business fundamentals,
                            Company Growth, Key risks and challenges (1 call)
    Verdict              <- decided in code by the guidelines' "Overall verdict
                            rule" (app/verdict.py); the LLM explains it (1 call)
"""

import dataclasses

from pydantic import BaseModel

from app.config import ANALYST_MODEL
from app.guidelines import Guidelines
from app.llm import generate_structured
from app.report_parser import SummaryReport
from app.rules import (
    MET, SYMBOL, LineItemResult, ValuationResult, evaluate_numbers, evaluate_valuation, fmt, score,
)
from app.verdict import PillarResult, VerdictRule, assessment_credit, decide, parse_rule, pillar_result

MANAGEMENT_SECTIONS = ["Remuneration", "Insider Transactions", "Management qualifications and experience"]
BUSINESS_SECTIONS = ["Understanding the business fundamentals", "Company Growth", "Key risks and challenges"]

ASSESSMENTS = ("Desirable", "Partly desirable", "Undesirable", "Insufficient evidence")


def _pick(value: str, allowed: tuple[str, ...], default: str) -> str:
    """Snap a model-returned label onto the allowed set (case/spacing-insensitive)."""
    norm = (value or "").strip().lower()
    return next((a for a in allowed if a.lower() == norm), default)


# ------------------------------------------------------------- schemas

class _LineComment(BaseModel):
    line_item: str
    comment: str


class _CategoryComment(BaseModel):
    category: str
    comment: str


class _QuantOut(BaseModel):
    valuation_analysis: str
    numbers_analysis: str
    category_comments: list[_CategoryComment]
    line_item_comments: list[_LineComment]


class _Item(BaseModel):
    guideline_question: str
    finding: str
    assessment: str
    reasoning: str


class _QualOut(BaseModel):
    items: list[_Item]
    pillar_summary: str


class _VerdictOut(BaseModel):
    rationale: str
    strengths: list[str]
    concerns: list[str]
    what_would_change_the_view: list[str]


# ------------------------------------------------------------- prompts

_COMMON = f"""
You are a disciplined equity analyst applying the user's own investment
framework ("Investment Guidelines") to one company. Be thorough, organised
and systematic. Base every statement on the material provided -- no outside
knowledge about the company. When evidence is missing, say so plainly
rather than guessing. Where you state a fact from the qualitative evidence,
keep its page reference in parentheses exactly as given, e.g.
"(Q&M_2025_AR.pdf, p. 41)".

When you state a fact, stay close to the evidence's own words and keep its
nuance; as a rule of thumb, use the words and phrases the evidence uses.
Your interpretation is your own, but it must not restate the facts more
broadly or more strongly than the evidence does:
- Don't overgeneralise. Keep every qualifier the evidence gives a statement:
  "mainly", "most", "some", "about", "expected to", "as at <date>",
  "excluding X", the period, segment or property a figure applies to. Never
  widen it: "mainly from the North Region" must not become "exclusively",
  "all" or "entirely"; a plan or forecast must not become a fact; one
  segment's, property's or year's figure must not read as the whole
  company's.
- Don't misrepresent through word choice. Don't swap the evidence's word for
  a stronger, weaker or differently loaded one: "declined" not "collapsed",
  "stable" not "strong", "plans to" not "will", "strategically located in
  suburban regions" not "located exclusively in the suburbs".
""".strip()

_QUANT_PROMPT = f"""
{_COMMON}

You are analysing two pillars: THE RIGHT VALUATION and THE RIGHT NUMBERS.

The pass/fail results, bands, trends and outlier flags you are given were
computed in code directly from the guidelines' thresholds. They are
AUTHORITATIVE: never recompute, re-band or contradict them. Your job is to
interpret them.

The valuation metrics and line-item values come from Yahoo Finance, not the
report: when you state one of these figures, cite it as "(Yahoo Finance)",
never with a page reference. A page reference is only for a fact from the
QUALITATIVE CONTEXT, e.g. an outlier's cause: "FY2024 at 0.211 against
~0.039 in other years (Yahoo Finance), in line with the renovation works
described in the report (<document>, p. <page>)", with the document and page
exactly as the qualitative context gives them.

- valuation_analysis: what the valuation metrics say together (e.g. is the
  market pricing in growth? is any metric sending a different signal from
  the others?), metric by metric, then an overall view.
- line_item_comments: one entry per line item, in the order given, using
  its exact name. In 2-3 sentences cover: its level against the guideline
  criterion, its TREND across the years, and any OUTLIER year -- and what
  might explain an outlier, but only if the qualitative context supports
  it (cite it); otherwise say the cause isn't evident from the data.
  Note when only two years of data are available.
- category_comments: one per category (Income performance, Management
  effectiveness, Cash flow health, Balance sheet health) drawing the line
  items together.
- numbers_analysis: overall view of the numbers pillar.
""".strip()

_QUAL_PROMPT = f"""
{_COMMON}

You are analysing ONE pillar of the framework (named below) using the
summary-report sections mapped to it.

Go through EVERY guideline question for this pillar, in order. For each:
- guideline_question: the guideline's QUESTION sentence only, as written
  (not the criteria text that follows it).
- finding: what the evidence shows -- concrete facts, names, figures and
  dates, each with its page reference. Figures from the FINANCIAL CONTEXT
  come from Yahoo Finance, not the report: cite them as "(Yahoo Finance)",
  never with a page reference.
- assessment: exactly one of {", ".join(ASSESSMENTS)}, judged against what
  the guideline says is desirable.
- reasoning: why, tying the finding to the guideline's criterion. Use the
  financial context where the guideline calls for it (e.g. pay relative to
  profit, buybacks relative to valuation).

Then:
- pillar_summary: one paragraph weighing the items together.
""".strip()

_VERDICT_PROMPT = f"""
{_COMMON}

The VERDICT HAS ALREADY BEEN DECIDED in code by the guidelines' Overall
verdict rule (shown below), from which pillars are met. Do not question,
soften or change it -- explain it.

- rationale: 2-3 paragraphs. Open by stating the verdict and how many
  pillars are met under the rule, then walk through each pillar: why it is
  or isn't met (with its criteria count) and what drives that. Close with
  the overall picture -- e.g. a sound business held back by price, or the
  reverse -- in plain terms.
- strengths / concerns: the most decision-relevant points, most important
  first, each starting with its pillar name and a colon, e.g.
  "Valuation: ..." (name the pillar once, only at the start).
- what_would_change_the_view: what it would take to change the VERDICT
  under the rule -- i.e. which unmet pillar(s) could most plausibly become
  met, how many more criteria each needs (given below), and which specific
  criteria those could be. Where a criterion has a guideline threshold, use
  THAT threshold exactly (e.g. trailing P/E at or below 15, P/B at or below
  1, net profit margin above 8%) -- never invent a looser one. Also note
  any met pillar that is only just met and could slip.
""".strip()


# ------------------------------------------------------- input builders

def _valuation_block(results: list[ValuationResult]) -> str:
    """The valuation results as a markdown table for the model's prompt."""
    lines = ["| Metric | Value | Guideline band | Desirable? | Criterion |", "|---|---|---|---|---|"]
    for r in results:
        tag = SYMBOL[r.status] + ("" if r.scored else " (informational)")
        lines.append(f"| {r.metric} | {r.value} | {r.band} | {tag} | {r.criterion} |")
    return "\n".join(lines)


def _numbers_block(items: list[LineItemResult]) -> str:
    """The financial line items (values per year, checks, trend, outliers) as a list for the
    model's prompt.
    """
    out = []
    for li in items:
        values = ", ".join(f"FY{y}: {fmt(v, li.unit)}" for y, v in zip(li.years, li.values))
        checks = "; ".join(f"{SYMBOL[c.status]} {c.criterion} ({c.detail})" for c in li.checks)
        notes = (" Notes: " + " ".join(li.notes)) if li.notes else ""
        out.append(f"- [{li.category}] {li.name} -- {values}\n  Checks: {checks}\n"
                   f"  Trend: {li.trend}\n  Outliers: {li.outliers}{notes}")
    return "\n".join(out)


def _sections_block(report: SummaryReport, headers: list[str]) -> str:
    """The summary report's answers under each of `headers`, as markdown for the model's prompt
    (missing sections are marked).
    """
    out = []
    for h in headers:
        out.append(f"## {h}")
        answers = report.sections.get(h)
        if not answers:
            out.append("_(section missing from the summary report)_")
        for a in answers or []:
            out += [f"### {a.question}", a.text, ""]
    return "\n".join(out)


def _financial_context(valuation: list[ValuationResult], numbers: list[LineItemResult], report: SummaryReport) -> str:
    """Compact figures the management pillar needs (pay vs profit, buybacks vs price)."""
    net_income = report.trend.get("Net income", [])
    ni = ", ".join(f"FY{y}: {fmt(v)}" for y, v in zip(report.trend_years, net_income)) or "n/a"
    picks = {li.name: li for li in numbers}
    lines = [f"Net income: {ni}"]
    for name in ("Net profit growth", "ROE", "Free cash flow", "Dividend payout ratio", "Cash ratio"):
        li = picks.get(name)
        if li:
            lines.append(f"{name}: " + ", ".join(f"FY{y}: {fmt(v, li.unit)}" for y, v in zip(li.years, li.values)))
    lines += [f"{r.metric}: {r.value} ({r.band})" for r in valuation if r.metric in ("P/E (trailing)", "P/B ratio")]
    return "\n".join(lines)


# --------------------------------------------------------- the analysis

@dataclasses.dataclass
class QualPillar:
    summary: str
    items: list[_Item]


@dataclasses.dataclass
class Analysis:
    report: SummaryReport
    valuation: list[ValuationResult]
    numbers: list[LineItemResult]
    valuation_analysis: str
    numbers_analysis: str
    category_comments: dict[str, str]
    line_item_comments: dict[str, str]
    management: QualPillar
    business: QualPillar
    rule: VerdictRule
    pillars: dict[str, PillarResult]   # valuation / numbers / management / business
    verdict_label: str
    pillars_met: int
    verdict: _VerdictOut               # the LLM's explanation of the verdict


def _norm(s: str) -> str:
    """`s` lower-cased with everything but letters and digits removed (for loose matching)."""
    return "".join(ch for ch in s.lower() if ch.isalnum())


def _match_line_comments(numbers: list[LineItemResult], comments: list[_LineComment]) -> dict[str, str]:
    """Map the model's comments onto our line items. The model sometimes
    renames an item ("NAV/Share" for "NAV per share"), so: exact name, then
    a loose alphanumeric match, then same position in the list."""
    by_norm = {_norm(c.line_item): c.comment for c in comments}
    out = {}
    for i, li in enumerate(numbers):
        key = _norm(li.name)
        comment = by_norm.get(key) or next((c for k, c in by_norm.items() if key in k or k in key), None)
        if comment is None and i < len(comments) and len(comments) == len(numbers):
            comment = comments[i].comment
        out[li.name] = comment or "_(no commentary returned for this line item)_"
    return out


def _clean_question(q: str) -> str:
    """First line only -- the model sometimes copies the criteria text too."""
    return " ".join(q.strip().splitlines()[0].split()) if q.strip() else q


def _qual_pillar(name: str, guideline_text: str, evidence: str, extra: str, ticker: str, header: str) -> QualPillar:
    """Assess one qualitative pillar `name` against its guideline questions using the summary
    report `evidence`. One Gemini call. Returns the QualPillar (summary and one assessed item
    per question, assessments normalised).
    """
    user = (f"{header}\n\n--- PILLAR ---\n{name}\n\n--- GUIDELINES FOR THIS PILLAR ---\n{guideline_text}\n\n"
            f"{extra}--- EVIDENCE (summary report sections) ---\n{evidence}")
    out = generate_structured(ANALYST_MODEL, _QUAL_PROMPT, user, _QualOut,
                              stage="Analysing Pillar", report=ticker, question=name)
    for item in out.items:
        item.assessment = _pick(item.assessment, ASSESSMENTS, "Insufficient evidence")
        item.guideline_question = _clean_question(item.guideline_question)
    return QualPillar(out.pillar_summary, out.items)


def analyse(report: SummaryReport, guidelines: Guidelines) -> Analysis:
    """Run the whole analysis of one company's summary report against the guidelines:
    valuation and numbers in code, then four Gemini calls (quant commentary, management,
    business, verdict). Returns the Analysis.
    """
    ticker = report.ticker
    header = f"COMPANY: {report.company} ({ticker})"
    valuation = evaluate_valuation(report.valuation)
    numbers = evaluate_numbers(report.trend_years, report.trend)

    print("  [1/4] valuation + numbers")
    quant_user = (
        f"{header}\n\n--- GUIDELINES: THE RIGHT VALUATION ---\n{guidelines.text['valuation']}\n\n"
        f"Valuation bands:\n{guidelines.tables}\n\n--- GUIDELINES: THE RIGHT NUMBERS ---\n{guidelines.text['numbers']}\n\n"
        # Yahoo's figures have no page; without the label the model cited an outlier's figures with
        # the pages that explain it (FCT AR 2025: FY2024's 0.211 cited as "p. 8, p. 35").
        f"--- VALUATION RESULTS (Yahoo Finance, computed; cite figures as \"(Yahoo Finance)\"; "
        f"{score([r.status for r in valuation if r.scored])}) ---\n"
        f"{_valuation_block(valuation)}\n\n"
        f"--- NUMBERS RESULTS (Yahoo Finance, computed; cite figures as \"(Yahoo Finance)\"; "
        f"{score([c.status for li in numbers for c in li.checks])}) ---\n"
        f"{_numbers_block(numbers)}\n\n"
        f"--- QUALITATIVE CONTEXT (only for explaining outliers/trends) ---\n"
        f"{_sections_block(report, ['Company Growth', 'Key risks and challenges'])}"
    )
    quant = generate_structured(ANALYST_MODEL, _QUANT_PROMPT, quant_user, _QuantOut,
                                stage="Analysing Pillar", report=ticker, question="Valuation + Numbers")

    print("  [2/4] management")
    management = _qual_pillar(
        "THE RIGHT MANAGEMENT", guidelines.text["management"],
        _sections_block(report, MANAGEMENT_SECTIONS),
        # The guidelines' capital-allocation question lives under Company
        # Growth in the summary report, and pay/buyback judgements need figures.
        f"--- ALSO RELEVANT: capital allocation (from Company Growth) ---\n"
        f"{_sections_block(report, ['Company Growth'])}\n\n"
        # Yahoo's figures have no page; without this the model borrowed a nearby
        # page reference (Thai Bev: Yahoo's net income cited as "p. 312").
        f"--- FINANCIAL CONTEXT (Yahoo Finance; cite as \"(Yahoo Finance)\") ---\n"
        f"{_financial_context(valuation, numbers, report)}\n\n",
        ticker, header,
    )

    print("  [3/4] business")
    business = _qual_pillar("THE RIGHT BUSINESS", guidelines.text["business"],
                            _sections_block(report, BUSINESS_SECTIONS), "", ticker, header)

    print("  [4/4] verdict")
    rule = parse_rule(guidelines.text["verdict"])
    for w in rule.warnings:
        print(f"    WARNING: {w}")
    scored_val = [r for r in valuation if r.scored]
    checks = [c for li in numbers for c in li.checks]
    pillars = {
        "valuation": pillar_result("The right valuation", sum(r.status == MET for r in scored_val), len(scored_val), rule),
        "numbers": pillar_result("The right numbers", sum(c.status == MET for c in checks), len(checks), rule),
        "management": pillar_result("The right management",
                                    assessment_credit([i.assessment for i in management.items]), len(management.items), rule),
        "business": pillar_result("The right business",
                                  assessment_credit([i.assessment for i in business.items]), len(business.items), rule),
    }
    verdict_label, pillars_met = decide(list(pillars.values()), rule)

    def pillar_digest(key, analysis_text, items=()):
        """One pillar's result as text for the verdict prompt: met or not, its basis, the
        analysis and each assessed item.
        """
        p = pillars[key]
        status = "MET" if p.is_met else f"NOT MET ({p.needed - p.met} more needed)"
        lines = [f"## {p.name.upper()}: {status} -- {p.basis}", analysis_text]
        lines += [f"- {i.assessment}: {i.guideline_question} -- {i.finding}" for i in items]
        return "\n".join(lines)

    unmet = "; ".join(f"{li.name}: {c.criterion}" for li in numbers for c in li.checks if c.status != MET)
    verdict_user = "\n\n".join([
        header,
        f"--- OVERALL VERDICT RULE (from the guidelines) ---\n{rule.text}",
        f"--- DECIDED VERDICT ---\n{verdict_label.upper()} ({pillars_met} of 4 pillars met)",
        pillar_digest("valuation", quant.valuation_analysis) + "\n" + _valuation_block(valuation),
        pillar_digest("numbers", quant.numbers_analysis) + "\n"
        + "\n".join(f"- {c.category}: {c.comment}" for c in quant.category_comments)
        + f"\nUnmet checks: {unmet}",
        pillar_digest("management", management.summary, management.items),
        pillar_digest("business", business.summary, business.items),
    ])
    verdict = generate_structured(ANALYST_MODEL, _VERDICT_PROMPT, verdict_user, _VerdictOut,
                                  stage="Verdict", report=ticker, question="Verdict explanation")

    return Analysis(
        report=report, valuation=valuation, numbers=numbers,
        valuation_analysis=quant.valuation_analysis, numbers_analysis=quant.numbers_analysis,
        category_comments={c.category: c.comment for c in quant.category_comments},
        line_item_comments=_match_line_comments(numbers, quant.line_item_comments),
        management=management, business=business,
        rule=rule, pillars=pillars, verdict_label=verdict_label, pillars_met=pillars_met, verdict=verdict,
    )
