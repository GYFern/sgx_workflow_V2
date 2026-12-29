"""Renders an Analysis as analysis_report.md (verdict first, then each
pillar in the framework's order) plus analysis.json for downstream use."""

import dataclasses
import json
import re
from datetime import datetime
from pathlib import Path

from app.analyse import BUSINESS_SECTIONS, MANAGEMENT_SECTIONS, Analysis
from app.config import ANALYST_MODEL, GUIDELINES_PATH
from app.docx_report import write_docx_beside
from app.rules import SYMBOL, fmt

_ASSESS_ICON = {"Desirable": "✅", "Partly desirable": "🟡", "Undesirable": "❌", "Insufficient evidence": "⚪"}


def _met(p) -> str:
    """"✅ Met" or "❌ Not met" for pillar result `p`."""
    return "✅ Met" if p.is_met else "❌ Not met"


def _verdict_icon(label: str) -> str:
    """A coloured dot for verdict `label`: green for buy, red for avoid/sell, else yellow."""
    low = label.lower()
    return "🟢" if "buy" in low else "🔴" if ("avoid" in low or "sell" in low) else "🟡"


def _qual_section(title: str, pillar, result, sections: list[str]) -> list[str]:
    """Markdown lines for one qualitative pillar (management or business): its result, the
    guideline questions with assessments, then each finding. `sections` names the summary
    report sections it used as evidence.
    """
    lines = [f"## {title} — {_met(result)}", "",
             f"_{result.basis}; Desirable = 1, Partly desirable = ½, Undesirable or insufficient evidence = 0. "
             f"Evidence: summary report sections {', '.join(sections)}._", "", pillar.summary, "",
             "| # | Guideline question | Assessment |", "|---|---|---|"]
    for i, item in enumerate(pillar.items, start=1):
        lines.append(f"| {i} | {item.guideline_question} | {_ASSESS_ICON[item.assessment]} {item.assessment} |")
    lines.append("")
    for i, item in enumerate(pillar.items, start=1):
        lines += [f"### {i}. {item.guideline_question}", "",
                  f"**Assessment:** {_ASSESS_ICON[item.assessment]} {item.assessment}", "",
                  f"**Finding.** {item.finding}", "", f"**Reasoning.** {item.reasoning}", ""]
    return lines


def render(a: Analysis, generated: datetime) -> str:
    """The whole analysis report as markdown: verdict, valuation, numbers, the qualitative
    pillars and the method, for analysis `a` generated at `generated`.
    """
    r, v = a.report, a.verdict

    lines = [
        f"# {r.company} ({r.ticker}) — investment analysis",
        "",
        f"_Generated: {generated:%Y-%m-%d %H:%M:%S} · Model: {ANALYST_MODEL} · "
        f"Framework: {GUIDELINES_PATH.name} · Source: {r.path.parent.parent.name}/llm/{r.path.name}_",
        "",
        f"_Summary report: {r.meta_line.strip('_')}_",
        "",
        f"## Verdict: {_verdict_icon(a.verdict_label)} {a.verdict_label.upper()} — {a.pillars_met} of 4 pillars met",
        "",
        "| Pillar | Result | Basis |",
        "|---|---|---|",
        *[f"| {p.name} | {_met(p)} | {p.basis} |" for p in a.pillars.values()],
        "",
        "**How the verdict is decided** (Investment_Guidelines.docx, Overall verdict rule): a pillar is met if "
        f"{a.rule.fraction_text} of its criteria are met; then "
        + ", ".join(f"{n} pillar{'s' if n != 1 else ''} met → {lab}" for n, lab in sorted(a.rule.mapping.items()) if n > 0)
        + ". Applied in code, so the same inputs always give the same verdict. For management and business, "
        "a Partly desirable question earns half credit. Criteria that can't be assessed (missing data, "
        "insufficient evidence) count as not met.",
        "",
        *[f"_⚠ {w}_" for w in a.rule.warnings],
        v.rationale,
        "",
        "**Key strengths**", "",
        *[f"- {s}" for s in v.strengths], "",
        "**Key concerns**", "",
        *[f"- {c}" for c in v.concerns], "",
        "**What would change the view**", "",
        *[f"- {w}" for w in v.what_would_change_the_view], "",
        "---", "",
    ]

    # 1. Valuation
    lines += [f"## 1. The right valuation — {_met(a.pillars['valuation'])}", "",
              f"_{a.pillars['valuation'].basis}. Bands and pass/fail applied in code from the guidelines._", "",
              "| Metric | Value | Guideline band | Desirable? | Guideline criterion |", "|---|---|---|---|---|"]
    for res in a.valuation:
        tag = SYMBOL[res.status] + ("" if res.scored else " (informational)")
        lines.append(f"| {res.metric} | {res.value} | {res.band} | {tag} | {res.criterion} |")
    notes = [f"{res.metric}: {res.note}" for res in a.valuation if res.note]
    lines += ["", *[f"_{n}_" for n in notes], "", a.valuation_analysis, "", "---", ""]

    # 2. Numbers
    years = a.numbers[0].years if a.numbers else []
    lines += [f"## 2. The right numbers — {_met(a.pillars['numbers'])}", "",
              f"_{a.pillars['numbers'].basis}, counting each guideline check. Thresholds, trends and outliers "
              f"computed in code from the guidelines; an outlier is a year that stands well apart from the "
              f"other years (see README)._", "",
              a.numbers_analysis, ""]
    for category in dict.fromkeys(li.category for li in a.numbers):
        items = [li for li in a.numbers if li.category == category]
        lines += [f"### {category}", "",
                  "| Line item | " + " | ".join(f"FY{y}" for y in years) + " | Guideline checks | Outliers |",
                  "|---|" + "---|" * len(years) + "---|---|"]
        for li in items:
            checks = "<br>".join(f"{SYMBOL[c.status]} {c.criterion}" for c in li.checks)
            if li.outliers.startswith("None"):
                outlier = "—"
            elif li.outliers.startswith("Not assessable"):
                outlier = "n/a (< 3 points)"
            elif li.outliers.startswith("No single outlier"):
                outlier = "Volatile (no single outlier)"
            else:
                outlier = li.outliers
            lines.append(f"| {li.name} | " + " | ".join(fmt(v, li.unit) for v in li.values) + f" | {checks} | {outlier} |")
        lines.append("")
        for li in items:
            detail = "; ".join(f"{c.criterion}: {c.detail}" for c in li.checks)
            lines += [f"**{li.name}.** {a.line_item_comments.get(li.name, '').strip()}", "",
                      f"<sub>Trend: {li.trend} · Checks: {detail} · Outliers: {li.outliers}"
                      + ("".join(f" · {n}" for n in li.notes)) + "</sub>", ""]
        if category in a.category_comments:
            lines += [f"_{category} overall:_ {a.category_comments[category]}", ""]
    lines += ["---", ""]

    lines += _qual_section("3. The right management", a.management, a.pillars["management"], MANAGEMENT_SECTIONS)
    lines += ["---", ""]
    lines += _qual_section("4. The right business", a.business, a.pillars["business"], BUSINESS_SECTIONS)
    lines += ["---", "", "_This analysis applies the framework in Investment_Guidelines.docx to the summary report's "
              "evidence. It is an aid to your own judgement, not financial advice._", ""]
    return "\n".join(lines)


# ------------------------------------------------------------ footnotes
#
# The LLM cites evidence inline, as the summary report's page references
# arrive: "(Q&M_2025_AR.pdf, p. 41; Q&M_2025_AR.pdf, p. 5, 7)". These are
# turned into superscript footnote numbers, numbered per section (heading)
# in order of first use, with a Sources list of links at the section's end
# -- the same layout as the summary report.

_DOC = r"[^();]+?\.(?:pdf|docx?|xlsx?|pptx?|html?|txt|md)"
_PART_RE = re.compile(rf"^\s*(?P<doc>{_DOC}),\s*pp?\.\s*(?P<pages>\d+(?:\s*(?:,|and|&|-|–)\s*\d+)*)(?P<rest>.*)$",
                      re.I)
# Market-data figures are cited "(Yahoo Finance)" (analyse.py): a footnote too, with one Sources
# entry per section linking to the company's Yahoo Finance page.
YAHOO = "Yahoo Finance"
_YAHOO_RE = re.compile(r"^\s*Yahoo Finance\s*$", re.I)
_PAREN_RE = re.compile(rf"\s*\((?=[^()]*(?:{_DOC},\s*pp?\.\s*\d|\bYahoo Finance\b))[^()]*\)", re.I)
_SOURCE_LINE_RE = re.compile(r"^\d+\.\s+\[(?P<label>.+?),\s*p\.\s*(?P<page>\d+)\]\((?P<url>[^)]+)\)")


def source_links(summary_path: Path) -> dict[tuple[str, str], str]:
    """(document, page) -> link, from the summary report's Sources lists. A
    page the summary never cited gets its document's link with the page
    swapped in (the links end in #page=N)."""
    links = {}
    if summary_path.exists():
        for line in summary_path.read_text(encoding="utf-8").splitlines():
            m = _SOURCE_LINE_RE.match(line.strip())
            if m:
                links[(m["label"], m["page"])] = m["url"]
    return links


def _link_for(doc: str, page: str, links: dict) -> str | None:
    """The link to page `page` of document `doc`: an exact match in `links`, else another
    page's link to the same PDF with its #page= changed (None if the document has none).
    """
    if (doc, page) in links:
        return links[(doc, page)]
    other = next((url for (d, _), url in links.items() if d == doc and "#page=" in url), None)
    return re.sub(r"#page=\d+", f"#page={page}", other) if other else None


def footnote_citations(markdown: str, links: dict, market_url: str | None = None) -> str:
    """Turn the inline page references in `markdown` like "(AR 2025.pdf, p. 12)", and the
    market-data citation "(Yahoo Finance)", into numbered footnote markers, with a sources list
    after each block: pages linked via `links`, Yahoo Finance to `market_url` (the company's
    quote page; plain text if None). Returns the new markdown.
    """
    out: list[str] = []
    block: list[str] = []

    def flush():
        """Rewrite the collected `block` of lines with footnote markers and add its sources list."""
        number: dict[tuple[str, str], int] = {}

        def repl(m: re.Match) -> str:
            """Replace one inline reference group with its footnote numbers (unparseable parts kept as text)."""
            nums, leftovers = [], []
            for part in m.group(0).strip()[1:-1].split(";"):
                if _YAHOO_RE.match(part):
                    number.setdefault((YAHOO, ""), len(number) + 1)
                    if number[(YAHOO, "")] not in nums:
                        nums.append(number[(YAHOO, "")])
                    continue
                pm = _PART_RE.match(part)
                if not pm:
                    leftovers.append(part.strip())
                    continue
                for page in re.findall(r"\d+", pm["pages"]):
                    key = (pm["doc"].strip(), page)
                    number.setdefault(key, len(number) + 1)
                    if number[key] not in nums:
                        nums.append(number[key])
                if pm["rest"].strip(" ,"):
                    leftovers.append(pm["rest"].strip(" ,"))
            if not nums:   # e.g. "(FY2024, per Yahoo Finance)": nothing to footnote, keep it as written
                return m.group(0)
            sup = f"<sup>[{', '.join(map(str, sorted(nums)))}]</sup>"
            return sup + (f" ({'; '.join(leftovers)})" if leftovers else "")

        lines = [_PAREN_RE.sub(repl, line) for line in block]
        if number:
            # Sources go after the section's last content line, before any trailing rule.
            end = len(lines)
            while end and lines[end - 1].strip() in ("", "---"):
                end -= 1
            sources = []
            for (doc, page), n in sorted(number.items(), key=lambda kv: kv[1]):
                if doc == YAHOO and not page:
                    sources.append(f"{n}. [{YAHOO}]({market_url})" if market_url else f"{n}. {YAHOO}")
                    continue
                url = _link_for(doc, page, links)
                sources.append(f"{n}. [{doc}, p. {page}]({url.replace(' ', '%20')})" if url else
                               f"{n}. {doc}, p. {page}")
            lines = lines[:end] + ["", "**Sources**", "", *sources] + lines[end:]
        out.extend(lines)
        block.clear()

    for line in markdown.split("\n"):
        if line.startswith("#"):
            flush()
        block.append(line)
    flush()
    return "\n".join(out)


def to_json(a: Analysis) -> dict:
    """Analysis `a` as a JSON-ready dict (written to analysis.json): verdict and rule,
    pillars, valuation and numbers results, and the model's commentary.
    """
    return {
        "company": a.report.company, "ticker": a.report.ticker, "source_report": str(a.report.path),
        "verdict": {"label": a.verdict_label, "pillars_met": a.pillars_met,
                    "rule": dataclasses.asdict(a.rule), **a.verdict.model_dump()},
        "pillars": {k: {**dataclasses.asdict(p), "basis": p.basis} for k, p in a.pillars.items()},
        "valuation": {"analysis": a.valuation_analysis, "results": [dataclasses.asdict(r) for r in a.valuation]},
        "numbers": {"analysis": a.numbers_analysis,
                    "category_comments": a.category_comments, "line_item_comments": a.line_item_comments,
                    "results": [dataclasses.asdict(li) for li in a.numbers]},
        "management": {"summary": a.management.summary, "items": [i.model_dump() for i in a.management.items]},
        "business": {"summary": a.business.summary, "items": [i.model_dump() for i in a.business.items]},
    }


def write(a: Analysis, out_dir: Path, generated: datetime) -> Path:
    """Write analysis.json, analysis_report.md and analysis_report.docx to `out_dir`;
    returns the .md path.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "analysis.json").write_text(json.dumps(to_json(a), indent=2, ensure_ascii=False), encoding="utf-8")
    path = out_dir / "analysis_report.md"
    market = f"https://finance.yahoo.com/quote/{a.report.ticker}/" if a.report.ticker else None
    path.write_text(footnote_citations(render(a, generated), source_links(a.report.path), market), encoding="utf-8")
    write_docx_beside(path)  # same report as analysis_report.docx, for reading
    return path
