"""Judge calibration: how far to trust each automated metric, measured against
your `human` scores (the golden labels every LLM-judged metric needs).

Every run you scored is compared with what the code checks and judge said on
their own (score.combine without your score):

                      you: 0 (real failure)    you: 1 (acceptable)
  automated: fail     confirmed fail           false fail (judge too strict)
  automated: pass     false pass (missed)      confirmed pass

Failures reach you through the review queues; passes only through the spot
checks (a few passing runs queued each evaluation, datasets.queue_spot_checks),
so the false-pass rate is unknown until you've scored some of those.

Everything calibration reports (counts, ratings, kappa) uses only runs dated from config.KAPPA_SINCE
(EVAL_TRENDS_SINCE, 2026-11-20 by default: when V2's checks started), so every table describes the
same checks and the same companies, named in each table. The case sheets in the Excel file list every
reviewed run, older ones too.

Per metric: a run that failed exactly one metric gives that metric your verdict
(0 = the metric was right, 1 = it was wrong). A judge counts as failed whenever its score is below
its pass mark, even on a run a code check already failed (failed_metrics()). A run that failed several is
split using your reviewer note when it names the metric ("faithfulness fail
correct; completeness wrong"); otherwise it's counted as ambiguous. Once a
metric has CALIBRATION_MIN such reviews, it's rated: fails trusted if at most
CALIBRATION_MAX_FALSE_FAIL of its fails were overruled by you.
Ready to gate (gate_readiness(), per unit and metric): all three of kappa with you (config.GATE_KAPPA_MIN,
its interval from config.GATE_KAPPA_LOW_MIN, past the "rough" minimum), fails trusted, and stable in the
regression checks (not flipping between repetitions of the same test in 2 or more of the last 5 checks).

Agreement per unit (agreement()): Cohen's kappa between the automated verdict and yours, plus
fail precision (a fail is a real problem) and fail recall (a real problem gets a fail). You review
nearly every fail but only a few passes (spot checks), so each reviewed run is weighted by how much
of its row it stands for (e.g. 5 spot checks out of 580 passing pages count 116 each); unweighted
counts would distort kappa and recall either way (one false pass among 10 spot checks out of 900
passes stands for about 90 missed problems). Kappa needs reviewed passes: until
some spot checks are scored it reads "n/a". It counts only runs (and your reviews of runs) dated
from config.KAPPA_SINCE (2026-11-20 by default, when V2's checks started).

Alongside the counts, every case is listed in evals/output/calibration_cases.xlsx:
one sheet per metric (each run it failed: your verdict on it, its score and comment,
the other metrics that failed, your human score and note, the input and output in
short, and a link to the run in LangSmith), plus the reviewed passes.

    python -m evals.calibrate        # writes calibration.md and calibration_cases.xlsx (free: LangSmith only)
"""

import argparse
import dataclasses
import datetime
import json
import random
import re

from . import config

CASES_FILE = "calibration_cases.xlsx"
EXCERPT = 300   # characters of a run's input / output shown per case


def _note_verdict(note: str, metric: str) -> bool | None:
    """What your reviewer `note` says about `metric` ("judge.faithfulness"): True if it says the
    metric's fail was right ("faithfulness fail correct"), False if wrong ("completeness wrong"),
    None if the note doesn't name it or doesn't say."""
    short = metric.split(".", 1)[-1]
    names = {short, short.replace("_", " "), short.replace("_", "-")}
    for name in names:
        for m in re.finditer(re.escape(name), note or "", flags=re.I):
            clause = re.split(r"[;\n.]", note[m.end():], maxsplit=1)[0][:80].lower()
            if re.search(r"\b(wrong|incorrect|disagree|mistaken|false fail|false pass|missed|shouldn't|should not|"
                         r"too strict)\b", clause):
                return False
            if re.search(r"\b(correct|right|agree|valid|true fail|fair)\b", clause):
                return True
    return None


def _fails(metric: str, value) -> bool | None:
    """True if a `metric` score `value` is below its pass mark (config.THRESHOLDS; default 1.0 for
    code checks, 0.5 for the judge, as score.combine), False if not, None if it wasn't scored."""
    if value is None or isinstance(value, str):
        return None
    return float(value) < config.THRESHOLDS.get(metric, 1.0 if metric.startswith("code.") else 0.5)


def _info_only() -> set:
    """The code checks that never fail a run (checks.INFO_ONLY)."""
    from . import checks
    return set(checks.INFO_ONLY)


def failed_metrics(row: dict) -> list[str]:
    """Every metric a reviewed run (a collect() row) failed: its verdict's failed list, plus each judge
    metric whose score is below its pass mark. When a code check fails a run, score.combine() lists
    only the code checks, so a judge that also failed (e.g. faithfulness on a page that failed an OCR
    check) would otherwise be missing from calibration's ratings and case sheets."""
    out = list(row["failed"])
    out += sorted(m for m, v in row.get("scores", {}).items()
                  if m.startswith("judge.") and m not in out and _fails(m, v))
    return out


def metric_verdicts(row: dict) -> dict[str, str]:
    """Your verdict on each metric a reviewed run failed (failed_metrics(), for a collect() row whose
    automated verdict is fail): {metric: "right" | "wrong" | "ambiguous"}. The note decides when it
    names the metric; otherwise a run's only failed metric takes your score (0 = right); else it's
    ambiguous. {} for a run the automation passed or didn't score."""
    if row.get("automated") is not False:
        return {}
    failed = failed_metrics(row)
    out = {}
    for metric in failed:
        said = _note_verdict(row["note"], metric)
        if said is None and len(failed) == 1:
            said = row["human"] == 0   # the only failed metric: your verdict is its verdict
        out[metric] = "ambiguous" if said is None else ("right" if said else "wrong")
    return out


def _run_links(client, recs) -> dict[str, str]:
    """A LangSmith link to each record's run (its trace, opened at the run): {run_id: url};
    runs whose project isn't known are left out."""
    try:
        base = f"{client._host_url}/o/{client._get_tenant_id()}/projects/p"
    except Exception:  # noqa: BLE001 -- no tenant: no links
        return {}
    return {r.run_id: f"{base}/{r.project_id}/r/{r.run_id}?trace_id={r.trace_id}"
            for r in recs if r.project_id}


def collect(client=None, judge: str | None = None) -> list[dict]:
    """Every run you scored `human`, in this project and config.REVIEWS_FROM (V1's), with the
    automated verdict on its own: [{unit, run_id, label, ticker, date, human: 0|1,
    report, automated: True|False|None, failed: [metrics], note, scores: {metric: score},
    comments: {metric: comment}, stored: {judge metric: score before any re-judge}, failing: [every
    metric below its pass mark, info-only checks aside], inputs, outputs, url, judge}]. `judge`: whose judge.* verdicts to
    use -- a model name (default config.JUDGE_MODEL: its re-judged scores, rejudge.py, replace a
    run's stored judge.* scores wherever it has them) or "stored" (the scores the loop wrote, by
    whichever judge was current then). Row "judge": the model used, "stored", or "none" (no judge
    score: nothing to judge, or a unit without a judge, so the verdict is the code checks'). Code checks are
    always the stored ones. Network only (LangSmith); nothing is judged again."""
    from . import datasets, rejudge, score
    client = client or datasets._client()
    human = datasets._human_scores(client)
    units = tuple(u for u in config.UNITS if u != config.HUMAN_UNIT)
    recs = datasets._records_for(client, human, units=units)
    notes = datasets._notes(client, [r.run_id for r in recs])
    links = _run_links(client, recs)
    model = config.JUDGE_MODEL if judge is None else judge
    rejudged = {} if model == "stored" else rejudge.load(client, [r.run_id for r in recs], model)
    rows = []
    for r in recs:
        kept = {k: v for k, v in r.scores.items() if k != score.HUMAN_KEY
                and not (r.run_id in rejudged and k.startswith("judge."))}
        bare = dataclasses.replace(r, scores={**kept, **rejudged.get(r.run_id, {})})
        if not any(k.startswith(("code.", "judge.")) for k in bare.scores):
            continue   # never scored by the loop: nothing to compare
        v = score.combine(bare)
        # Each loaded score is {score, comment, layer} (score._load_existing).
        metrics = {k: v for k, v in bare.scores.items() if k.startswith(("code.", "judge."))}
        rows.append({"unit": r.unit, "run_id": r.run_id, "label": r.label(), "ticker": r.ticker, "report": r.report,
                     "date": r.start_time[:10], "human": 1 if human[r.run_id][0] >= 0.5 else 0,
                     "automated": v.get("pass"), "failed": list(v.get("failed") or []),
                     "note": notes.get(r.run_id, ""),
                     "scores": {k: v.get("score") if isinstance(v, dict) else v for k, v in metrics.items()},
                     "comments": {k: (v.get("comment") or "") if isinstance(v, dict) else "" for k, v in metrics.items()},
                     # The judge scores you saw when reviewing (before any re-judge): what your note is about.
                     "stored": {k: v.get("score") for k, v in r.scores.items()
                                if k.startswith("judge.") and isinstance(v, dict)},
                     "failing": sorted(k for k, v in metrics.items() if isinstance(v, dict)
                                       and k not in _info_only() and _fails(k, v.get("score"))),
                     "inputs": r.inputs, "outputs": r.outputs, "url": links.get(r.run_id, ""),
                     "judge": (model if r.run_id in rejudged else "stored"
                               if any(k.startswith("judge.") and v.get("score") is not None for k, v in metrics.items()
                                      if isinstance(v, dict)) else "none")})
    return rows


def _rating(right: int, wrong: int) -> str:
    """The rating for a metric's `right` and `wrong` attributed fails: "fails trusted" (at least
    CALIBRATION_MIN, at most CALIBRATION_MAX_FALSE_FAIL overruled), "not trusted (n of m fails
    overruled)" or "too few reviews (n of CALIBRATION_MIN)". One of the three conditions for
    gate_readiness(); on its own it doesn't make a metric ready to gate."""
    n = right + wrong
    if n < config.CALIBRATION_MIN:
        return f"too few reviews ({n} of {config.CALIBRATION_MIN})"
    if wrong / n <= config.CALIBRATION_MAX_FALSE_FAIL:
        return "fails trusted"
    return f"not trusted ({wrong} of {n} fails overruled)"


# A metric whose reviewed passes hide a problem this often or less is rated "rare misses", more often "misses problems".
PASS_MISS_OK = 0.05


def _pass_rating(right: int, wrong: int) -> str:
    """The rating for a metric's reviewed passes: `right` (you found no problem of its kind) and `wrong`
    (it passed a problem you found): "too few reviews (n of CALIBRATION_MIN)", "clean (0 of n missed)",
    "rare misses (k of n missed)" (at most PASS_MISS_OK) or "misses problems (k of n missed)"."""
    n = right + wrong
    if n < config.CALIBRATION_MIN:
        return f"too few reviews ({n} of {config.CALIBRATION_MIN})"
    if not wrong:
        return f"clean (0 of {n} missed)"
    return f"{'rare misses' if wrong / n <= PASS_MISS_OK else 'misses problems'} ({wrong} of {n} missed)"


def pass_verdicts(row: dict) -> dict[str, str]:
    """Your verdict on each metric a reviewed run (a collect() row the automation scored) passed:
    {metric: "right" | "wrong" | "cant_tell"}, read by metric_view() (you scored the run 1: right; your
    note names the metric as missed: wrong; else can't tell). Info-only checks are left out (they never
    fail a run). {} for a run the automation didn't score."""
    if row.get("automated") is None:
        return {}
    out = {}
    for metric, value in row["scores"].items():
        if metric in _info_only() or _fails(metric, value) is not False:
            continue
        real = metric_view(row, metric)[0]
        out[metric] = "cant_tell" if real is None else ("wrong" if real else "right")
    return out


def _company_labels(rows: list[dict]) -> None:
    """Give each row a "company" label shared by all units: "U11.SI (United Overseas Bank)". The ticker
    and name come from v3 report names ("U11.SI - United Overseas Bank_2025_AR.pdf"); v3.image rows carry
    only the name, other units only the ticker. Sets row["company"] in place; returns nothing."""
    names, tickers = {}, {}
    for r in rows:
        m = re.match(r"(\S+\.SI) - (.+?)(?:_\d{4}_AR| AR \d{4})?\.pdf$", r.get("report") or "")
        if m:
            names[m[1]], tickers[m[2]] = m[2], m[1]
    for r in rows:
        t = tickers.get(r["ticker"], r["ticker"])
        r["company"] = f"{t} ({names[t]})" if t in names else t


def _companies(names: list[str]) -> str:
    """Companies as one table cell: "U11.SI (United Overseas Bank), 544.SI", or "-"."""
    return ", ".join(names) or "-"


def _review_counts(rows: list[dict]) -> dict[str, dict]:
    """How many of `rows` (reviewed runs with "company" set) each company has: {company: {"reviews": n,
    "screening_only": True if they're all stock-screening runs (search.stock), i.e. none of them is
    from a researched annual report}}, companies sorted."""
    out: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: r["company"]):
        n = out.setdefault(r["company"], {"reviews": 0, "screening_only": True})
        n["reviews"] += 1
        n["screening_only"] &= r["unit"] == "search.stock"
    return out


def calibrate(rows: list[dict]) -> dict:
    """Agreement between your scores and the automated verdicts in `rows` (collect()):
    {"units": {unit: {confirmed_fail, false_fail, confirmed_pass, false_pass, not_scored, reviewed}},
     "metrics": {metric: {right, wrong, ambiguous, rating}} (every unit together),
     "slices": {unit: {metric: {right, wrong, ambiguous, rating}}} (each unit on its own: one metric,
     e.g. judge.faithfulness, judges different tasks in v3.page, summary.answer and analyst.call),
     "ambiguous": [rows needing a note],
     "passes": {metric: {right, wrong, cant_tell, rating}} and "pass_slices": {unit: {metric: {...}}}
     (the same for the metric's reviewed passes, pass_verdicts(): right = clean pass, wrong = a missed
     problem)}. Each unit, metric and slice also has "companies": the sorted companies its reviewed runs
     come from (row "company", set by compute(), else "ticker"). Ratings: _rating(), _pass_rating()."""
    units: dict[str, dict] = {}
    metrics: dict[str, dict] = {}
    slices: dict[str, dict] = {}
    passes: dict[str, dict] = {}
    pass_slices: dict[str, dict] = {}
    ambiguous = []
    for row in rows:
        u = units.setdefault(row["unit"], {**dict.fromkeys(
            ("reviewed", "confirmed_fail", "false_fail", "confirmed_pass", "false_pass", "not_scored"), 0),
            "companies": set()})
        u["reviewed"] += 1
        u["companies"].add(row.get("company") or row["ticker"])
        if row["automated"] is None:
            u["not_scored"] += 1
            continue
        key = ("confirmed_fail" if row["human"] == 0 else "false_fail") if row["automated"] is False \
            else ("false_pass" if row["human"] == 0 else "confirmed_pass")
        u[key] += 1
        verdicts = metric_verdicts(row)
        for metric, said in verdicts.items():
            for m in (metrics.setdefault(metric, {"right": 0, "wrong": 0, "ambiguous": 0, "companies": set()}),
                      slices.setdefault(row["unit"], {}).setdefault(
                          metric, {"right": 0, "wrong": 0, "ambiguous": 0, "companies": set()})):
                m[said] += 1
                m["companies"].add(row.get("company") or row["ticker"])
        unsure = [m for m, said in verdicts.items() if said == "ambiguous"]
        if unsure:
            ambiguous.append({**row, "unsure": unsure})
        for metric, said in pass_verdicts(row).items():
            for m in (passes.setdefault(metric, {"right": 0, "wrong": 0, "cant_tell": 0, "companies": set()}),
                      pass_slices.setdefault(row["unit"], {}).setdefault(
                          metric, {"right": 0, "wrong": 0, "cant_tell": 0, "companies": set()})):
                m[said] += 1
                m["companies"].add(row.get("company") or row["ticker"])
    for m in [*metrics.values(), *(m for per in slices.values() for m in per.values())]:
        m["rating"] = _rating(m["right"], m["wrong"])
    for m in [*passes.values(), *(m for per in pass_slices.values() for m in per.values())]:
        m["rating"] = _pass_rating(m["right"], m["wrong"])
    for m in [*units.values(), *metrics.values(), *(m for per in slices.values() for m in per.values()),
              *passes.values(), *(m for per in pass_slices.values() for m in per.values())]:
        m["companies"] = sorted(m["companies"])
    return {"units": units, "metrics": metrics, "slices": slices, "ambiguous": ambiguous,
            "passes": passes, "pass_slices": pass_slices}


def slice_rows(c: dict) -> list[tuple]:
    """calibrate()'s per-unit slices as (unit, metric, right, wrong, ambiguous, rating), by unit, then
    the most-reviewed metric first."""
    return [(unit, metric, m["right"], m["wrong"], m["ambiguous"], m["rating"])
            for unit, per in sorted(c.get("slices", {}).items())
            for metric, m in sorted(per.items(), key=lambda kv: (-(kv[1]["right"] + kv[1]["wrong"]), kv[0]))]


# Fields shown first in an excerpt (the content), and fields left out (housekeeping the case's other
# columns already give, or images).
_FIRST = ("question", "text", "user_content", "description", "answer", "concepts", "ticker")
_SKIP = ("source_uri", "mode", "pdf_hash", "image_b64_chars", "report", "page_number", "image_id")


def _excerpt(data: dict, limit: int = EXCERPT) -> str:
    """A run's inputs or outputs in short: "key: value" per field, content fields first (_FIRST),
    housekeeping left out (_SKIP), cut so the whole is at most `limit` characters (the run link
    has them in full)."""
    parts = []
    items = sorted((data or {}).items(), key=lambda kv: _FIRST.index(kv[0]) if kv[0] in _FIRST else len(_FIRST))
    for k, v in items:
        if k in _SKIP or k.endswith("_b64") or v in (None, "", [], {}):
            continue   # housekeeping, images and empty fields
        text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
        parts.append(f"{k}: {' '.join(text.split())}")
    out = " | ".join(parts)
    return out if len(out) <= limit else out[:limit - 1] + "…"


_CASE_COLUMNS = (("Your verdict on this metric", 14), ("Unit", 14), ("Company", 12), ("Run", 40),
                 ("Date", 11), ("Metric score", 9), ("Metric comment", 60), ("Other metrics failed", 28),
                 ("Your human score", 9), ("Your note", 50), ("Input (short)", 60), ("Output (short)", 60),
                 ("LangSmith", 12))


def case_rows(rows: list[dict]) -> dict[str, list[list]]:
    """The cases behind calibrate()'s counts, as table rows for write_cases(): {metric: [row]} for
    every reviewed run a metric failed (columns _CASE_COLUMNS), and "Reviewed passes" for runs the
    automation passed and you scored (spot checks: confirmed passes and false passes)."""
    out: dict[str, list[list]] = {}
    for row in rows:
        common = [row["unit"], row["ticker"], row["label"], row["date"]]
        tail = [row["human"], row["note"], _excerpt(row["inputs"]), _excerpt(row["outputs"]), row["url"]]
        for metric, said in metric_verdicts(row).items():
            others = ", ".join(m for m in failed_metrics(row) if m != metric)
            out.setdefault(metric, []).append(
                [said, *common, row["scores"].get(metric), row["comments"].get(metric, ""), others, *tail])
        if row["automated"] is True:
            said = "confirmed pass" if row["human"] == 1 else "false pass"
            out.setdefault("Reviewed passes", []).append([said, *common, None, "", "", *tail])
    order = {"wrong": 0, "false pass": 0, "ambiguous": 1, "right": 2, "confirmed pass": 2}
    for cases in out.values():
        cases.sort(key=lambda c: (order.get(c[0], 3), c[1], c[3]))
    return out


def _excel_safe(row: list) -> list:
    """`row` with the control characters Excel can't store (openpyxl's ILLEGAL_CHARACTERS_RE, e.g.
    from a page with a broken font encoding) removed from its strings; other values unchanged."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    return [ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in row]


_RATE_COLUMNS = ("Fail precision", "Fails you agreed with", "Judge fails you reviewed", "Judge fails in all",
                 "Fail recall", "Fails you agreed with (weighted)", "Passes you disagreed with",
                 "Passes you disagreed with (weighted)")


def _rate_cells(a: dict, r: dict) -> list:
    """The cells under _RATE_COLUMNS for one agreement row: fail precision and the counts it's worked out
    from, then fail recall and its counts. `a` is the agreement() or metric_agreement() row (counts),
    `r` its display row (precision and recall as text). Weighted counts to one decimal, "-" if none."""
    w = lambda v: "-" if v is None else round(v, 1)
    return [r["precision"], a["agreed_fails"], a["reviewed_fails"], a["fails"],
            r["recall"], w(a["w_agreed_fails"]), a["missed"], w(a["w_missed"])]


def _tickers(names: list[str]) -> str:
    """Companies as tickers only, for the Summary tables: "U11.SI (United Overseas Bank)" -> "U11.SI";
    the names are in the sheet's opening lines (scope_lines). "-" if none."""
    return ", ".join(n.split(" (")[0] for n in names) or "-"


# Summary sheet columns (characters). The agreement tables line up: unit, what's compared, kappa, interval,
# the rate columns, passes reviewed, can't tell, companies, note; the rating tables use A-F, companies from G.
_SUMMARY_WIDTHS = (16, 30, 22, 14, 12, 12, 12, 12, 12, 12, 12, 12, 22, 10, 24, 44)


def _write_summary(ws, c: dict):
    """Fill the Summary sheet `ws` of calibration_cases.xlsx from calibrate()'s result `c`, styled with
    xlsx_style.SummarySheet: title and scope (cut-off, reviews counted), a colour legend and a link down
    to the method notes, the Ready to gate table (gate_rows, GATE_NOTES), the agreement tables per unit and per metric (each with its reading notes), the
    two rating tables (fails), the two pass tables (clean or missed problems, PASS_NOTES), then how kappa, its
    bootstrap 95% interval (kappa_interval_lines), fail precision and fail recall are worked out (with the worked
    example in a box), and what the other sheets hold. Results in black, notes in blue-grey."""
    from .xlsx_style import LEGEND, SummarySheet, gate_grade, kappa_grade, rating_grade
    s = SummarySheet(ws, _SUMMARY_WIDTHS)
    s.title("Judge calibration: how far the automated verdicts agree with your reviews")
    s.note(f"Written {datetime.datetime.now():%Y-%m-%d %H:%M} from your human scores in "
           f"{', '.join((config.PROJECT, *config.REVIEWS_FROM))}.")
    s.blank()
    s.notes(scope_lines(c))
    s.blank()
    s.note(LEGEND)
    link_row = s.note(" ") if c.get("agreement") else None
    ci_links = []
    s.blank()
    if c.get("gate"):
        s.heading(f"Ready to gate: which metrics could fail a regression check on their own ({_since_text(c)})")
        s.table(list(GATE_COLUMNS), [list(r) for r in gate_rows(c)],
                grade={2: gate_grade, 3: gate_grade, 4: gate_grade, 5: gate_grade}, left=(0, 1, 3, 4, 5))
        s.notes(GATE_NOTES)
        s.blank()
    if c.get("agreement"):
        s.heading(f"Agreement per unit: the whole run's verdict (all its metrics) against yours "
                  f"(weighted Cohen's kappa; {_since_text(c)})")
        rows = []
        for unit, a in sorted(c["agreement"].items()):
            r = dict(zip(("unit", "kappa", "ci", "precision", "recall", "fails", "passes", "note"),
                         agreement_rows({"agreement": {unit: a}})[0]))
            rows.append([unit, "whole run (all metrics)", r["kappa"], r["ci"], *_rate_cells(a, r), r["passes"], "-",
                         _tickers(a.get("companies", [])), a["note"]])
        s.table(["Unit", "Verdict compared", "Kappa", "95% interval", *_RATE_COLUMNS, "Passes reviewed",
                 "Can't tell", "Companies", "Note"], rows, grade={2: kappa_grade}, left=(0, 1, 2, 12, 14, 15))
        ci_links.append(s.note(" "))
        s.notes(coverage_lines(c))
        s.blank()
    if c.get("metric_agreement"):
        s.heading(f"Agreement per metric, within its unit (weighted Cohen's kappa; {_since_text(c)})")
        rows = []
        for (_, a), r in zip(sorted(c["metric_agreement"].items()), metric_agreement_rows(c)):
            r = dict(zip(("unit", "metric", "kappa", "ci", "precision", "recall", "fails", "passes", "cant_tell",
                          "companies", "note"), r))
            rows.append([r["unit"], r["metric"], r["kappa"], r["ci"], *_rate_cells(a, r), r["passes"],
                         r["cant_tell"], _tickers(a.get("companies", [])), r["note"]])
        s.table(["Unit", "Metric", "Kappa", "95% interval", *_RATE_COLUMNS, "Metric passes reviewed", "Can't tell",
                 "Companies", "Note"], rows, grade={2: kappa_grade}, left=(0, 1, 2, 12, 14, 15))
        ci_links.append(s.note(" "))
        s.notes(METRIC_NOTES)
        s.blank()
    rating_head = ["Unit", "Metric", "Rating", "Fail was right", "Fail was wrong", "Ambiguous", "Companies"]
    s.heading(f"Each metric's rating, over all units ({_since_text(c)})")
    s.table(rating_head, [["all units", metric, m["rating"], m["right"], m["wrong"], m["ambiguous"],
                           _tickers(m.get("companies", []))]
                          for metric, m in sorted(c.get("metrics", {}).items(),
                                                  key=lambda kv: -(kv[1]["right"] + kv[1]["wrong"]))],
            grade={2: rating_grade}, merge_last=12, left=(0, 1, 2, 6))
    s.blank()
    s.heading(f"Per unit: each metric's rating where it judges that unit's task ({_since_text(c)})")
    s.table(rating_head, [[unit, metric, rating, right, wrong, amb,
                           _tickers(c["slices"][unit][metric].get("companies", []))]
                          for unit, metric, right, wrong, amb, rating in slice_rows(c)],
            grade={2: rating_grade}, merge_last=12, left=(0, 1, 2, 6))
    s.blank()
    pass_head = ["Unit", "Metric", "Pass rating", "Pass was right", "Pass was wrong (missed)", "Can't tell",
                 "Companies"]
    order = lambda kv: (-(kv[1]["right"] + kv[1]["wrong"]), kv[0])
    s.heading(f"Each metric's passes, over all units: clean or missing problems ({_since_text(c)})")
    s.table(pass_head, [["all units", metric, m["rating"], m["right"], m["wrong"], m["cant_tell"],
                         _tickers(m.get("companies", []))]
                        for metric, m in sorted(c.get("passes", {}).items(), key=order)],
            grade={2: rating_grade}, merge_last=12, left=(0, 1, 2, 6))
    s.blank()
    s.heading(f"Per unit: each metric's passes where it judges that unit's task ({_since_text(c)})")
    s.table(pass_head, [[unit, metric, m["rating"], m["right"], m["wrong"], m["cant_tell"],
                         _tickers(m.get("companies", []))]
                        for unit, per in sorted(c.get("pass_slices", {}).items())
                        for metric, m in sorted(per.items(), key=order)],
            grade={2: rating_grade}, merge_last=12, left=(0, 1, 2, 6))
    s.notes(PASS_NOTES)
    s.blank()
    if c.get("agreement"):
        method = s.heading("How the numbers are worked out")
        s.notes(KAPPA_NOTES)
        s.blank()
        s.notes(kappa_example_lines(c), boxed=True)
        s.blank()
        intervals = s.notes(kappa_interval_lines(c))
        for r in (ci_links if intervals else []):
            s.link(r, f"95% interval: a bootstrap ({BOOTSTRAP:,} redraws of your reviews, 2.5th to 97.5th "
                      f"percentile of the redrawn kappas). How it's built, step by step: row {intervals} ↓", intervals)
        s.blank()
        s.notes(RATE_NOTES)
        s.blank()
        s.link(link_row, "How kappa, its 95% interval (the bootstrap), fail precision and fail recall are worked "
                         f"out, with a worked example on your data: jump to row {method} ↓", method)
    s.heading("The other sheets")
    s.note("Each metric's sheet lists its cases: wrong (you overruled it) first, then ambiguous (several metrics "
           "failed and the note doesn't say which), then right. Filter the first column to pick one kind. The case "
           "sheets list every reviewed run, including those before the cut-off (see the Date column).")


def write_cases(rows: list[dict], c: dict, path=None):
    """Write the calibration cases to an Excel file (default evals/output/calibration_cases.xlsx):
    a Summary sheet (calibrate()'s per-metric counts and ratings, `c`), one sheet per metric with
    every reviewed run it failed (case_rows; wrong first, then ambiguous, then right), and
    "Reviewed passes"; then "Reviewed runs" (each reviewed run once: date, automated verdict, your
    score) and "Scored runs" (automated passes and fails per unit and date, c["population_by_date"]),
    which the notebook uses for kappa from a cut-off date; then "Metric agreement" (metric_cases() for
    each config.METRIC_KAPPA metric, with how your verdict was read) and "Scored runs by metric" (the
    totals those are weighted by). Each sheet has filters and a link per run. Returns the file's path."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    path = path or config.OUTPUT_DIR / CASES_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    _write_summary(ws, c)
    for name, cases in sorted(case_rows(rows).items(), key=lambda kv: (kv[0] == "Reviewed passes", kv[0])):
        sheet = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "_", name)[:31])
        sheet.append([h for h, _ in _CASE_COLUMNS])
        for case in cases:
            sheet.append(_excel_safe(case[:-1] + ["open" if case[-1] else ""]))
            if case[-1]:
                link = sheet.cell(row=sheet.max_row, column=len(_CASE_COLUMNS))
                link.hyperlink, link.style = case[-1], "Hyperlink"
        for i, (_, width) in enumerate(_CASE_COLUMNS, start=1):
            sheet.column_dimensions[sheet.cell(row=1, column=i).column_letter].width = width
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for line in sheet.iter_rows(min_row=2):
            for cell in line:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.freeze_panes = "B2"
        sheet.auto_filter.ref = sheet.dimensions
    # For a cut-off date (calibration_cutoff.ipynb): every reviewed run once, and the totals kappa is
    # weighted by, both by run date.
    runs = wb.create_sheet("Reviewed runs")
    runs.append(["Unit", "Company", "Run", "Date", "Automated verdict", "Your human score", "Your note", "LangSmith"])
    for r in sorted(rows, key=lambda r: (r["unit"], r["date"], r["label"])):
        verdict = {True: "pass", False: "fail"}.get(r["automated"], "not scored")
        runs.append(_excel_safe([r["unit"], r["ticker"], r["label"], r["date"], verdict, r["human"], r["note"],
                                 "open" if r["url"] else ""]))
        if r["url"]:
            link = runs.cell(row=runs.max_row, column=8)
            link.hyperlink, link.style = r["url"], "Hyperlink"
    scored = wb.create_sheet("Scored runs")
    scored.append(["Unit", "Date", "Automated passes", "Automated fails", "Reports"])
    for (unit, day), n in sorted(c.get("population_by_date", {}).items()):
        scored.append([unit, day, n["pass"], n["fail"], ", ".join(sorted(n.get("reports", ())))])
    # Per metric within its unit (metric_agreement): each case with how your verdict was read, and the
    # totals its reviews are weighted by.
    cases_m = wb.create_sheet("Metric agreement")
    cases_m.append(["Outcome", "Unit", "Metric", "Company", "Run", "Date", "Run verdict", "Metric score",
                    "Metric score you saw (before re-judge)", "Your verdict on the metric", "Why",
                    "Your human score", "Your note", "LangSmith"])
    for unit, metrics in config.METRIC_KAPPA.items():
        for metric in metrics:
            for k in metric_cases(rows, unit, metric, config.KAPPA_SINCE):
                r = k["row"]
                cases_m.append(_excel_safe([
                    k["outcome"], unit, metric, r["ticker"], r["label"], r["date"],
                    "pass" if r["automated"] else "fail", r["scores"].get(metric), r.get("stored", {}).get(metric),
                    {True: "real problem", False: "no problem", None: "can't tell"}[k["real"]],
                    k["why"], r["human"], r["note"], "open" if r["url"] else ""]))
                if r["url"]:
                    link = cases_m.cell(row=cases_m.max_row, column=14)
                    link.hyperlink, link.style = r["url"], "Hyperlink"
    by_metric = wb.create_sheet("Scored runs by metric")
    by_metric.append(["Unit", "Metric", "Date", "Run fail, metric fail", "Run fail, metric pass",
                      "Run pass, metric fail", "Run pass, metric pass"])
    for (unit, day), n in sorted(c.get("population_by_date", {}).items()):
        for metric, cells in sorted(n.get("metrics", {}).items()):
            by_metric.append([unit, metric, day, cells["ff"], cells["fp"], cells["pf"], cells["pp"]])
    for line in cases_m.iter_rows(min_row=2):
        for cell in line:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for sheet, widths in ((runs, (14, 12, 40, 11, 12, 9, 50, 10)), (scored, (16, 11, 16, 14, 60)),
                          (cases_m, (14, 14, 24, 10, 36, 11, 9, 9, 12, 13, 36, 8, 50, 10)),
                          (by_metric, (16, 26, 11, 12, 12, 12, 12))):
        for i, width in enumerate(widths, start=1):
            sheet.column_dimensions[sheet.cell(row=1, column=i).column_letter].width = width
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    wb.save(path)
    return path


def run(client=None, judge: str | None = None) -> dict:
    """Calibrate against every reviewed run and write the cases file (write_cases): compute()'s result
    plus "cases_file" (its path, or "" if it couldn't be written). Network only (LangSmith)."""
    c, rows = compute(client, judge)
    try:
        c["cases_file"] = str(write_cases(rows, c))
    except OSError as e:   # e.g. the file is open in Excel
        c["cases_file"] = ""
        c["cases_error"] = f"{e.__class__.__name__}: {e}"
    return c


def compute(client=None, judge: str | None = None) -> tuple[dict, list[dict]]:
    """Calibrate against every reviewed run without writing anything: (calibrate()'s result plus
    "judge" (whose verdicts, in words), "population_by_date", "agreement" (agreement(): per unit),
    "coverage" (coverage()), "metric_agreement" (metric_agreement(): per metric within its unit) and
    "gate" (gate_readiness(): which metrics are ready to gate; reads evals/data/history.json),
    collect()'s rows, each with "company" set). Everything in the result counts only runs dated from
    config.KAPPA_SINCE (c["kappa_since"]); c["reviews_counted"] and c["reviews_earlier"] say how many
    reviews per company that counts and leaves out (_review_counts()). The returned rows are all of them (the case sheets list every
    review). Network only (LangSmith)."""
    from . import datasets
    client = client or datasets._client()
    rows = collect(client, judge)
    _company_labels(rows)
    since = config.KAPPA_SINCE
    recent = [r for r in rows if r["date"] >= since]
    c = calibrate(recent)
    c["kappa_since"] = since
    c["reviews_counted"] = _review_counts(recent)
    c["reviews_earlier"] = _review_counts([r for r in rows if r["date"] < since])
    model = config.JUDGE_MODEL if judge is None else judge
    kinds = {k: sum(r["judge"] == k for r in recent) for k in (model, "stored", "none")}
    none = f"; {kinds['none']} with no judge score (nothing to judge, or no judge for the unit: code checks only)"
    # The re-judged clause only when something in the date range was re-judged.
    c["judge"] = (f"stored verdicts on {kinds['stored']} reviewed runs (the judge current when each run was "
                  "scored)" + none if model == "stored" or not kinds[model] else
                  f"{model} on {kinds[model]} reviewed runs (re-judged)"
                  + (f", the stored verdicts on {kinds['stored']}" if kinds["stored"] else "") + none)
    # Reviewed runs by their automated verdict, not the stored eval.combined your score overwrote.
    c["population_by_date"] = population_by_date(client, {r["run_id"]: r["automated"] for r in rows})
    pop = population(c["population_by_date"], since)
    units = dict(c["units"])
    for unit in pop:   # a unit scored since then but not reviewed still gets its (n/a) row
        units.setdefault(unit, {**dict.fromkeys(
            ("reviewed", "confirmed_fail", "false_fail", "confirmed_pass", "false_pass", "not_scored"), 0),
            "companies": []})
    c["agreement"] = agreement(units, pop)
    for unit, a in c["agreement"].items():
        a["companies"] = units[unit]["companies"]
    c["coverage"] = coverage(recent, pop)
    c["unit_metrics"] = unit_metrics(recent)
    c["metric_agreement"] = metric_agreement(rows, metric_population(c["population_by_date"], since), since)
    c["gate"] = gate_readiness(c)
    return c, rows


KAPPA_MIN_PASSES = 15   # reviewed passes (spot checks) per unit before kappa is more than a first read
KAPPA_MIN_REVIEWS = 30  # reviews per unit, likewise
BOOTSTRAP = 2000        # resamples for kappa's 95% interval


def population_by_date(client=None, automated: dict[str, bool | None] | None = None) -> dict[tuple[str, str], dict]:
    """How many runs of each judged unit the automation passed and failed, per run date, in this
    project and config.REVIEWS_FROM (V1's): {(unit, "YYYY-MM-DD"): {"pass": n, "fail": n,
    "reports": {report names}, "metrics": {metric: {"ff", "fp", "pf", "pp": n}}}}, from each run's
    stored eval.combined feedback (1 = pass, 0 = fail; written when the loop scored it). A report is
    Record.report: the annual report for v3 units, the company for the others. "metrics" (units in
    config.METRIC_KAPPA only) counts the runs by run verdict, then the metric's own verdict from its
    stored score ("fp" = the run failed, the metric passed); runs without that score are left out.
    The date is the run's, as in the cases file's Date column, so a cut-off filters both alike.
    `automated` ({run_id: True = pass | False = fail | None = not scored}, from collect()) gives the
    verdict for the runs you've scored: scoring a run overwrites its eval.combined with your score,
    so without it a fail you overruled would be counted as a pass. A run it marks None isn't
    counted. Network only."""
    from . import datasets, records, score, smithdb
    client = client or datasets._client()
    out: dict[tuple[str, str], dict] = {}
    for project in (config.PROJECT, *config.REVIEWS_FROM):
        if not client.has_project(project):
            continue
        for unit in score.MAIN_JUDGE:
            wanted = config.METRIC_KAPPA.get(unit, ())
            seen = []   # (run id, day, "f"|"p") for the per-metric counts
            for verdict, value in (("pass", 1), ("fail", 0)):
                f = (f'and(eq(name, "{unit}"), and(eq(feedback_key, "eval.combined"), '
                     f'eq(feedback_score, {value})))')
                for run in smithdb.query_runs(client, project, filter=f,
                                              fields=["ID", "START_TIME", "INPUTS", "EXTRA", "METADATA"]):
                    v = verdict
                    if automated and str(run.id) in automated:   # a run you scored: its automated verdict
                        if automated[str(run.id)] is None:
                            continue
                        v = "pass" if automated[str(run.id)] else "fail"
                    day = run.start_time.date().isoformat() if run.start_time else ""
                    n = out.setdefault((unit, day), {"pass": 0, "fail": 0, "reports": set(), "metrics": {}})
                    n[v] += 1
                    n["reports"].add(records._record(run, unit).report or "(unnamed)")
                    seen.append((str(run.id), day, v[0]))
            if not wanted or not seen:
                continue
            scores = _metric_scores(client, [rid for rid, _, _ in seen], wanted)
            for rid, day, run_v in seen:
                for metric in wanted:
                    failed = _fails(metric, scores.get((rid, metric)))
                    if failed is None:
                        continue
                    per = out[(unit, day)]["metrics"].setdefault(metric, dict.fromkeys(("ff", "fp", "pf", "pp"), 0))
                    per[run_v + ("f" if failed else "p")] += 1
    return out


def _metric_scores(client, run_ids: list[str], metrics) -> dict[tuple[str, str], float | None]:
    """The stored score of each of `metrics` on each run: {(run_id, metric): score} (the latest if
    written twice; None = not scored). Network only (LangSmith feedback, smithdb.feedback)."""
    from . import smithdb
    latest: dict[tuple[str, str], tuple] = {}
    for fb in smithdb.feedback(client, run_ids, keys=metrics):
        key, when = (str(fb.run_id), fb.key), fb.modified_at or fb.created_at
        if key not in latest or (when and latest[key][1] and when > latest[key][1]):
            latest[key] = (fb.score, when)
    return {k: v[0] for k, v in latest.items()}


def population(by_date: dict, since: str = "") -> dict[str, dict]:
    """population_by_date()'s counts added up per unit, for runs dated on or after `since`
    ("YYYY-MM-DD"; "" = all): {unit: {"pass": n, "fail": n, "reports": {report names}}}
    ("reports" is empty for counts read back from the cases file without that column)."""
    out: dict[str, dict] = {}
    for (unit, day), n in by_date.items():
        if day >= since:
            t = out.setdefault(unit, {"pass": 0, "fail": 0, "reports": set()})
            t["pass"] += n["pass"]
            t["fail"] += n["fail"]
            t["reports"] |= set(n.get("reports", ()))
    return out


def coverage(rows: list[dict], pop: dict) -> dict[str, dict]:
    """Which reports the agreement table's counts come from, per unit: {unit: {"runs": scored runs,
    "fails", "passes", "reports": sorted names of the reports behind them, "reviewed": runs you
    scored, "reviewed_reports": sorted names}}, from collect()'s `rows` and population()'s `pop`."""
    out = {}
    for unit in sorted({r["unit"] for r in rows} | set(pop)):
        p = pop.get(unit, {})
        mine = [r for r in rows if r["unit"] == unit and r["automated"] is not None]
        out[unit] = {"runs": p.get("pass", 0) + p.get("fail", 0), "fails": p.get("fail", 0),
                     "passes": p.get("pass", 0), "reports": sorted(p.get("reports", ())),
                     "reviewed": len(mine), "reviewed_reports": sorted({r.get("report") or "(unnamed)" for r in mine})}
    return out


def _names(names: list[str], most: int = 6) -> str:
    """Up to `most` report names, then "+ n more"."""
    shown = ", ".join(names[:most])
    return shown + (f" + {len(names) - most} more" if len(names) > most else "")


def unit_metrics(rows: list[dict]) -> dict[str, list[str]]:
    """The metrics that count towards each unit's combined verdict, from the reviewed runs `rows`
    (collect()): {unit: [metric, ...]}, every code./judge. metric scored on at least one of the unit's
    runs, info-only checks (checks.INFO_ONLY) left out; code checks first, then judges, alphabetically."""
    info = _info_only()
    out: dict[str, set] = {}
    for r in rows:
        out.setdefault(r["unit"], set()).update(m for m in r["scores"] if m.startswith(("code.", "judge."))
                                                and m not in info)
    return {u: sorted(ms, key=lambda m: (not m.startswith("code."), m)) for u, ms in sorted(out.items())}


def _mark(metric: str) -> str:
    """A metric's pass mark as text: "0.95" (config.THRESHOLDS; default 1.0 for code checks, 0.5 for judges)."""
    return f"{config.THRESHOLDS.get(metric, 1.0 if metric.startswith('code.') else 0.5):g}"


def combined_lines(c: dict) -> list[str]:
    """How the per-unit table's verdict (eval.combined, score.combine) is made, and which metrics count
    towards it in each unit (c["unit_metrics"]), with their pass marks. Bullets for the "How to read this
    table" notes (coverage_lines)."""
    from .score import MAIN_JUDGE
    lines = [
        "- **Verdict compared: the run's combined verdict** (`eval.combined`, worked out by score.combine): one "
        "pass or fail per run from all its metrics, the verdict the loop stores and queues fails from. Your "
        "human score (1 = acceptable, 0 = not) is compared with it. In order:",
        "  - A run that errored fails.",
        "  - Else, if any **code check** that counts scores below its pass mark, the run fails (the judges "
        "don't change that).",
        "  - Else, if the unit's **main judge** didn't score the run (timeout, crash, over the image cap), it's "
        "not scored: neither pass nor fail, and left out of this table.",
        "  - Else, if any **judge metric** scores below its pass mark, the run fails; otherwise it passes.",
        f"  - **Info-only checks** ({', '.join(sorted(_info_only()))}) are recorded but never fail a run. For "
        "your reviewed runs the verdict is worked out again from the current scores, with re-judged judge "
        "scores where a re-judge exists (the calibration report, calibration.md, names whose judge scores were used).",
        "- **What counts towards each unit's verdict** (metrics scored on its reviewed runs, pass mark in "
        "brackets; a run fails if any is below its mark):"]
    for unit, metrics in c.get("unit_metrics", {}).items():
        code = [f"{m} ({_mark(m)})" for m in metrics if m.startswith("code.")]
        judges = [f"{m} ({_mark(m)})" + (", main judge" if MAIN_JUDGE.get(unit) == m else "")
                  for m in metrics if m.startswith("judge.")]
        lines.append(f"  - **{unit}**: code checks: {', '.join(code) or 'none'}. Judges: "
                     f"{'; '.join(judges) if judges else 'none (decided by the code checks alone)'}.")
    return lines


def coverage_lines(c: dict) -> list[str]:
    """The note under the agreement table: how the run's combined verdict is made and what counts towards it
    in each unit (combined_lines), what "15 spot checks" and "30 reviews" mean, and per unit
    how many scored runs and reports the "n of N" counts come from (c["coverage"], coverage())."""
    lines = ["", "How to read this table:", "", *combined_lines(c),
             f"- **{KAPPA_MIN_PASSES} spot checks, {KAPPA_MIN_REVIEWS} reviews** (the \"rough\" note): kappa is a first "
             f"read until a unit has at least {KAPPA_MIN_PASSES} spot checks (runs the automation passed that you "
             f"scored) and {KAPPA_MIN_REVIEWS} reviews in all (fails and spot checks). They're fixed thresholds "
             "(KAPPA_MIN_PASSES, KAPPA_MIN_REVIEWS in calibrate.py), not counts from your data: with no false pass in "
             "n spot checks, up to about 3/n of the runs the automation passed could still be real problems (95% "
             f"confidence, the \"rule of three\"): ~{3 / KAPPA_MIN_PASSES:.0%} at {KAPPA_MIN_PASSES}. That's a share of "
             "the passed runs, not of the real problems.",
             "- **\"n of N\"** in Fails reviewed and Passes reviewed (in the cases file: Judge fails you reviewed and "
             "Judge fails in all, and Passes reviewed): N is every run of the unit the loop has scored "
             f"({_since_text(c)}; its stored `eval.combined`, in {', '.join((config.PROJECT, *config.REVIEWS_FROM))}), n the ones you "
             "scored `human`. One report gives several runs (4 analyst calls, many pages or questions). A report is "
             "the annual report for v3 units, the company for the others:"]
    for unit, v in sorted(c.get("coverage", {}).items()):
        mine = (f"your {v['reviewed']} review(s) from {len(v['reviewed_reports'])} "
                f"({_names(v['reviewed_reports']) or 'none'})")
        if not v["runs"]:   # no judge for the unit: no totals counted, N is only what you reviewed
            lines.append(f"  - {unit}: no scored-run totals (no judge for this unit), so N is just the runs you "
                         f"reviewed; {mine}")
            continue
        lines.append(f"  - {unit}: {v['runs']} scored runs ({v['fails']} fails, {v['passes']} passes) from "
                     f"{len(v['reports'])} report(s) ({_names(v['reports']) or 'none'}); {mine}")
    return lines


def _kappa(cf: float, ff: float, fp: float, cp: float) -> float | None:
    """Cohen's kappa for a 2x2 table: automated fail & you fail (`cf`), automated fail & you pass
    (`ff`), automated pass & you fail (`fp`), automated pass & you pass (`cp`); cells may be
    weighted. None when it's undefined (everything in one class on both sides)."""
    n = cf + ff + fp + cp
    if not n:
        return None
    po = (cf + cp) / n
    pe = ((cf + ff) * (cf + fp) + (fp + cp) * (ff + cp)) / n ** 2
    return None if pe >= 1 else (po - pe) / (1 - pe)


def _one_sided(cf: float, ff: float, fp: float, cp: float) -> str:
    """Why kappa would say nothing about the judge for this table (cells as in _kappa): the note to show
    instead when every reviewed run got the same verdict from you, else "". Chance agreement then equals
    the observed agreement, so kappa is 0 however good the judge is."""
    if not cf + fp:
        return "n/a: no real problems found yet"
    if not ff + cp:
        return "n/a: every reviewed run is a real problem"
    return ""


# How kappa is worked out, for people reading the tables: in the report and both Excel files' Summary sheets.
KAPPA_NOTES = [
    "How kappa is worked out:", "",
    "- **Formula**: kappa = (observed agreement - chance agreement) / (1 - chance agreement). 1 = the automated "
    "verdict always agrees with you, 0 = no more often than chance, below 0 = less often than chance.",
    "- **Observed agreement**: the share of runs where the automated verdict and yours match. **Chance agreement**: "
    "(its fail rate x your fail rate) + (its pass rate x your pass rate). Each reviewed run is weighted to stand "
    "for the runs like it that you didn't review.",
    "- **Words**: up to 0 poor, 0.2 slight, 0.4 fair, 0.6 moderate, 0.8 substantial, above 0.8 almost perfect.",
    "- **Grey case, \"n/a: no real problems found yet\"**: you found nothing wrong in any run you reviewed, so the "
    "formula gives 0 however good the judge is. Example: you overrule its 2 fails and agree with its 57 passes. "
    "Observed agreement is 57/59 = 96.6%, and because you always say \"fine\", chance agreement is 96.6% too, so "
    "kappa = 0. That isn't poor agreement: it can't be measured until you find a real problem, so it's shown as "
    "n/a. Read the passes you agreed with and Fail precision instead."]


# How the pass tables (calibrate()'s "passes" and "pass_slices") are read, under them in the Excel Summary sheet.
PASS_NOTES = [
    "", "How to read the pass tables:", "",
    "- **Which passes**: every metric that passed on a run you reviewed (from the cut-off), whether the run "
    "passed overall (a spot check) or another metric failed it. Info-only checks are left out.",
    "- **Pass was right**: you scored the run 1, or your note says the metric's pass was right. **Pass was wrong "
    "(missed)**: your note names the metric as missed (e.g. \"faithfulness missed: ...\"). **Can't tell**: you "
    "scored the run 0 and the note doesn't name this metric; not counted in the rating.",
    f"- **Pass rating**: too few reviews under {config.CALIBRATION_MIN} told passes; \"clean\" if none was missed; "
    f"\"rare misses\" if up to {PASS_MISS_OK:.0%} were (PASS_MISS_OK in calibrate.py); else \"misses problems\". "
    "Even clean, with no miss in n passes up to about 3/n of its passes could still hide a problem (95% "
    "confidence, the rule of three): ~30% at 10, ~6% at 50.",
    "- **Not weighted**: these are counts of your reviews. Many reviewed runs were failed by some other metric "
    "(you review nearly every fail but few passes), so a metric's reviewed passes lean towards runs with problems. For the weighted view of misses, see Fail "
    "recall in the per-metric agreement table (judge metrics only)."]


# What fail precision and fail recall are, and the columns behind them, for the Excel Summary sheet and report.
RATE_NOTES = [
    "How fail precision and fail recall are worked out (the columns after each):", "",
    "- **Fail precision** = fails you agreed with / judge fails you reviewed. When the judge (or check) says "
    "fail, how often it's right. Not weighted: every fail stands for the same number of runs, so the weight "
    "cancels. \"Judge fails in all\" is every fail, reviewed or not, for scale.",
    "- **Fail recall** = fails you agreed with (weighted) / (fails you agreed with (weighted) + passes you "
    "disagreed with (weighted)). Of the real problems, the share it caught. Weighted, because you review most "
    "fails but few passes: each reviewed run is multiplied by how many runs like it it stands for (all fails / "
    "reviewed fails, all passes / reviewed passes; per metric, the same within each group of run fail/pass x "
    "metric fail/pass).",
    "- Fails you overruled (false alarms) count only in precision; passes you disagreed with (misses) only in recall."]


def kappa_interval_lines(c: dict) -> list[str]:
    """How the 95% intervals on kappa (the agreement tables' "95% interval" column) are built by
    bootstrapping, step by step, with an example on your own data: the unit kappa_example_lines uses
    (the most reviews with a kappa) and the unit with the widest interval. [] if no unit has an
    interval yet. For the Summary sheet of calibration_cases.xlsx."""
    done = [(u, a) for u, a in c.get("agreement", {}).items() if a.get("ci")]
    if not done:
        return []
    unit, a = max(done, key=lambda ua: ua[1]["reviewed_fails"] + ua[1]["reviewed_passes"])
    wide_unit, wide = max(done, key=lambda ua: ua[1]["ci"][1] - ua[1]["ci"][0])
    nf, np_, big_f, big_p = a["reviewed_fails"], a["reviewed_passes"], a["fails"], a["passes"]
    lo, hi = a["ci"]
    low_i, high_i = int(0.025 * BOOTSTRAP) + 1, int(0.975 * BOOTSTRAP) + 1
    return [
        "How the 95% intervals on kappa are worked out (a bootstrap):", "",
        "- **What the interval means**: the range kappa would plausibly take if you had reviewed a different "
        "set of runs of the same kind, by the same method. It is not a range of the raw scores, and not a "
        "range of your verdicts.",
        "- **Step 1, split**: your reviewed runs of the unit are split by the automated verdict: the runs it "
        "failed and the runs it passed. Each run keeps your verdict on it (real problem or fine).",
        "- **Step 2, redraw**: from each group, draw as many runs as the group has, at random **with "
        "replacement**: after each pick the run goes back, so one run can be drawn two or three times and "
        "another not at all. The draw's share of real problems therefore differs a little from yours.",
        "- **Step 3, kappa for the draw**: weight the drawn runs exactly as in the real table (each failed run "
        "stands for (all fails / reviewed fails) runs, each passed run for (all passes / reviewed passes)) and "
        "work out kappa with the formula above.",
        f"- **Step 4, repeat**: steps 2-3 are done {BOOTSTRAP:,} times (BOOTSTRAP in calibrate.py), giving "
        f"{BOOTSTRAP:,} kappas.",
        f"- **Step 5, read off the ends**: sort the {BOOTSTRAP:,} kappas. The 2.5th percentile (value number "
        f"{low_i:,} of {BOOTSTRAP:,} in sorted order) is the low end and the 97.5th percentile (number {high_i:,}) "
        "the high end, so 95% of the redrawn kappas fall inside.",
        f"- **Example, {unit}**: each round draws {nf} runs from your {nf} reviewed fails and {np_} from your "
        f"{np_} reviewed passes, weights them by {big_f} / {nf} = {big_f / nf:.2f} and {big_p} / {np_} = "
        f"{big_p / np_:.2f}, and works out kappa. Across the {BOOTSTRAP:,} rounds, 95% of the kappas fall "
        f"between {lo:.2f} and {hi:.2f}: the interval in the table, around the kappa from your actual reviews, "
        f"{a['kappa']:.2f}.",
        "- **Why draw within each group**: you review nearly every fail but only a few passes, so your reviews "
        "aren't one random sample. Redrawing each group on its own keeps that mix and the weights fixed; only "
        "the luck of which runs you happened to review varies.",
        "- **Per metric**: the same, but the redraw is within each of four groups (run fail/pass x metric "
        "fail/pass), each with its own weight. Runs where your verdict on the metric can't be told are left "
        "out.",
        f"- **Reading it**: narrow = enough reviews to pin kappa down. Wide = too few, especially too few real "
        f"problems: e.g. {wide_unit}, {wide['ci'][0]:.2f} to {wide['ci'][1]:.2f}, from "
        f"{wide['reviewed_fails']} reviewed fails. A draw in which kappa can't be worked out (e.g. no real "
        "problem drawn) is skipped. The draws use a fixed random seed per unit (and metric), so the same "
        "reviews always give the same interval."]


def kappa_example_lines(c: dict) -> list[str]:
    """A worked example of the weighted kappa, step by step, on your own data: the unit in
    c["agreement"] with the most reviews that has a kappa, showing what one reviewed run stands for
    (its weight), the weighted 2x2 table, observed and chance agreement and the result, which matches
    the table's kappa. [] if no unit has a kappa yet. For the Summary sheets of calibration_cases.xlsx
    and metric_scores.xlsx."""
    done = [(u, a) for u, a in c.get("agreement", {}).items() if a.get("kappa") is not None]
    if not done:
        return []
    unit, a = max(done, key=lambda ua: ua[1]["reviewed_fails"] + ua[1]["reviewed_passes"])
    cf, nf, fp, np_ = a["agreed_fails"], a["reviewed_fails"], a["missed"], a["reviewed_passes"]
    ff, cp, big_f, big_p = nf - cf, np_ - fp, a["fails"], a["passes"]
    wf, wp = big_f / nf, big_p / np_
    cells = (cf * wf, ff * wf, fp * wp, cp * wp)
    n = sum(cells)
    po = (cells[0] + cells[3]) / n
    judge_f, you_f = (cells[0] + cells[1]) / n, (cells[0] + cells[2]) / n
    pe = judge_f * you_f + (1 - judge_f) * (1 - you_f)
    k = (po - pe) / (1 - pe)
    raw_n = nf + np_
    raw_po, raw_jf, raw_yf = (cf + cp) / raw_n, nf / raw_n, (cf + fp) / raw_n
    raw_pe = raw_jf * raw_yf + (1 - raw_jf) * (1 - raw_yf)
    pct = lambda v: f"{v:.1%}"
    return [
        f"**Worked example: the weighted kappa for {unit} ({_since_text(c)}), from the per-unit table**", "",
        f"- Step 1, the weights. The automation failed {big_f} {unit} runs and you reviewed {nf}, so each failed run "
        f"you reviewed stands for {big_f} / {nf} = {wf:.2f} runs. It passed {big_p} and you reviewed {np_}, so each "
        f"passed run you reviewed stands for {big_p} / {np_} = {wp:.2f} runs. E.g. one passed run you checked and "
        f"found fine counts as {wp:.2f} fine passes.",
        f"- Step 2, the weighted table (your reviews x their weight). Judge fail, you real problem: {cf} x {wf:.2f} = "
        f"{cells[0]:.1f}. Judge fail, you fine: {ff} x {wf:.2f} = {cells[1]:.1f}. Judge pass, you real problem: "
        f"{fp} x {wp:.2f} = {cells[2]:.1f}. Judge pass, you fine: {cp} x {wp:.2f} = {cells[3]:.1f}. "
        f"Total {n:.0f}, every scored run.",
        f"- Step 3, observed agreement = (both fail + both pass) / total = ({cells[0]:.1f} + {cells[3]:.1f}) / "
        f"{n:.0f} = {pct(po)}.",
        f"- Step 4, chance agreement. The judge fails {pct(judge_f)} of runs, you {pct(you_f)}: "
        f"{pct(judge_f)} x {pct(you_f)} + {pct(1 - judge_f)} x {pct(1 - you_f)} = {pct(pe)}.",
        f"- Step 5, kappa = ({pct(po)} - {pct(pe)}) / (100% - {pct(pe)}) = {k:.2f}, as in the table.",
        f"- Without the weights (your {raw_n} reviews as they are): observed {pct(raw_po)}, chance {pct(raw_pe)}, "
        f"kappa {(raw_po - raw_pe) / (1 - raw_pe):.2f}. That describes your review queue, where fails are "
        f"over-represented, not all the runs.",
        "- Per metric, it's the same with four groups (run fail/pass x metric fail/pass), each with its own weight."]


def _strength(k: float) -> str:
    """Landis & Koch's words for a kappa value."""
    for bound, word in ((0, "poor"), (0.2, "slight"), (0.4, "fair"), (0.6, "moderate"), (0.8, "substantial")):
        if k <= bound:
            return word
    return "almost perfect"


def agreement(units: dict, pop: dict) -> dict:
    """Per unit, how far the automated verdict agrees with yours, from calibrate()'s `units` counts
    and population()'s totals `pop`: {unit: {kappa, ci: (low, high), strength, precision, recall,
    reviewed_fails, reviewed_passes, fails, passes, note}}. Reviewed fails stand for all the unit's
    fails and reviewed passes for all its passes (weights = total / reviewed), so the table matches
    the population, not the review queue. ci: 95% bootstrap interval, resampling each row
    separately. precision = confirmed fails / reviewed fails (unweighted: you review nearly every
    fail); recall = weighted confirmed fails / weighted real failures. The counts behind them:
    agreed_fails (confirmed fails), missed (false passes), and w_agreed_fails / w_missed, the same
    weighted (None until both fails and passes are reviewed). `note` says why a figure is missing
    ("n/a: ...") or still rough."""
    out = {}
    for unit, u in units.items():
        cf, ff, fp, cp = u["confirmed_fail"], u["false_fail"], u["false_pass"], u["confirmed_pass"]
        nf, np_ = cf + ff, fp + cp
        totals = pop.get(unit, {})
        big_f, big_p = max(totals.get("fail", 0), nf), max(totals.get("pass", 0), np_)
        row = {"reviewed_fails": nf, "reviewed_passes": np_, "fails": big_f, "passes": big_p,
               "precision": cf / nf if nf else None, "recall": None, "kappa": None, "ci": None,
               "strength": "", "note": "", "agreed_fails": cf, "missed": fp, "w_agreed_fails": None,
               "w_missed": None}
        out[unit] = row
        if not nf or not np_:
            row["note"] = ("n/a: no runs reviewed yet" if not nf and not np_ else
                           "n/a: no spot checks scored yet (only failed runs reviewed)" if not np_
                           else "n/a: no failed runs reviewed")
            continue
        wf, wp = big_f / nf, big_p / np_
        row["w_agreed_fails"], row["w_missed"] = cf * wf, fp * wp
        if cf * wf + fp * wp:
            row["recall"] = cf * wf / (cf * wf + fp * wp)
        row["note"] = _one_sided(cf, ff, fp, cp)
        if row["note"]:
            continue
        row["kappa"] = _kappa(cf * wf, ff * wf, fp * wp, cp * wp)
        rng = random.Random(f"kappa{unit}")
        fails, passes = [1] * cf + [0] * ff, [1] * fp + [0] * cp   # 1 = you scored it a real failure
        boot = []
        for _ in range(BOOTSTRAP):
            sf = sum(rng.choice(fails) for _ in fails)
            sp = sum(rng.choice(passes) for _ in passes)
            k = _kappa(sf * wf, (nf - sf) * wf, sp * wp, (np_ - sp) * wp)
            if k is not None:
                boot.append(k)
        if boot:
            boot.sort()
            row["ci"] = (boot[int(0.025 * len(boot))], boot[min(len(boot) - 1, int(0.975 * len(boot)))])
        if row["kappa"] is None:
            row["note"] = "n/a: every reviewed run has the same verdict on both sides"
            continue
        row["strength"] = _strength(row["kappa"])
        if np_ < KAPPA_MIN_PASSES or nf + np_ < KAPPA_MIN_REVIEWS:
            row["note"] = (f"rough: {np_} of {KAPPA_MIN_PASSES} spot checks, "
                           f"{nf + np_} of {KAPPA_MIN_REVIEWS} reviews")
    return out


def _agreement_rows_with_companies(c: dict) -> list[tuple]:
    """agreement_rows() with a Companies cell before the note (agreement_rows itself keeps its shape
    for the cut-off notebook)."""
    agree = c.get("agreement", {})
    return [(*r[:-1], _companies(agree[r[0]].get("companies", [])), r[-1]) for r in agreement_rows(c)]


def agreement_rows(c: dict) -> list[tuple]:
    """agreement()'s result in `c` as rows: (unit, kappa text, 95% interval, fail precision,
    fail recall, reviewed fails "n of N", reviewed passes "n of N", note)."""
    pct = lambda v: "-" if v is None else f"{v:.0%}"
    rows = []
    for unit, a in sorted(c.get("agreement", {}).items()):
        k = "n/a" if a["kappa"] is None else f"{a['kappa']:.2f} ({a['strength']})"
        ci = "-" if not a["ci"] or a["kappa"] is None else f"{a['ci'][0]:.2f} to {a['ci'][1]:.2f}"
        rows.append((unit, k, ci, pct(a["precision"]), pct(a["recall"]),
                     f"{a['reviewed_fails']} of {a['fails']}", f"{a['reviewed_passes']} of {a['passes']}", a["note"]))
    return rows


# Notes may name a metric by a shorter name ("faithfulness" for the image judge).
_NOTE_ALIASES = {"judge.image_faithfulness": ("judge.faithfulness",)}


def metric_view(row: dict, metric: str) -> tuple[bool | None, str]:
    """Your verdict on `metric` for one reviewed run (a collect() row): (True = the run has the kind of
    problem the metric checks, False = it hasn't, None = can't tell), and why, in words.
    1. Your note decides when it names the metric. It's read against the verdict you saw when you
       reviewed (the stored score, before any re-judge): "faithfulness correct" on a fail = a real
       problem; "faithfulness wrong" (or "missed") on a pass = a real problem the judge missed.
    2. Otherwise a run you scored 1 has no problem, so every metric's pass is right and every fail wrong.
    3. A run you scored 0 is the metric's problem only if it's the run's only failed metric and your
       note doesn't name another one (which would point the 0 elsewhere)."""
    said = None
    for name in (metric, *_NOTE_ALIASES.get(metric, ())):
        said = _note_verdict(row["note"], name)
        if said is not None:
            break
    if said is not None:
        seen = _fails(metric, row.get("stored", {}).get(metric))
        if seen is None:
            seen = _fails(metric, row["scores"].get(metric))
        if seen is not None:
            return (said if seen else not said), (f"your note: its {'fail' if seen else 'pass'} was "
                                                  f"{'right' if said else 'wrong'}")
    if row["human"] == 1:
        return False, "you scored the run 1 (acceptable)"
    if row.get("failing") == [metric] and not any(_note_verdict(row["note"], k) is not None
                                                  for k in row["scores"] if k != metric):
        return True, "you scored the run 0 and it's the only failed metric"
    return None, "you scored the run 0; the note doesn't say whether this metric was the problem"


def metric_population(by_date: dict, since: str = "") -> dict[tuple[str, str], dict[str, int]]:
    """population_by_date()'s per-metric counts added up, for runs dated on or after `since`:
    {(unit, metric): {"ff", "fp", "pf", "pp": n}} (first letter: the run's verdict, second: the
    metric's; f = fail, p = pass)."""
    out: dict[tuple[str, str], dict[str, int]] = {}
    for (unit, day), n in by_date.items():
        if day < since:
            continue
        for metric, cells in n.get("metrics", {}).items():
            t = out.setdefault((unit, metric), dict.fromkeys(("ff", "fp", "pf", "pp"), 0))
            for k, v in cells.items():
                t[k] += v
    return out


def metric_cases(rows: list[dict], unit: str, metric: str, since: str = "") -> list[dict]:
    """Every reviewed run of `unit` the automation scored and `metric` has a score on, dated on or after
    `since`: [{row, stratum: "ff"|"fp"|"pf"|"pp" (run verdict, metric verdict), metric_fails, real
    (metric_view: True/False/None), why, outcome: "confirmed fail" | "false fail" | "false pass" |
    "confirmed pass" | "can't tell"}]."""
    out = []
    for r in rows:
        if r["unit"] != unit or r["automated"] is None or r["date"] < since:
            continue
        failed = _fails(metric, r["scores"].get(metric))
        if failed is None:
            continue
        real, why = metric_view(r, metric)
        outcome = ("can't tell" if real is None else
                   ("confirmed fail" if real else "false fail") if failed else
                   ("false pass" if real else "confirmed pass"))
        out.append({"row": r, "stratum": ("p" if r["automated"] else "f") + ("f" if failed else "p"),
                    "metric_fails": failed, "real": real, "why": why, "outcome": outcome})
    return out


def metric_agreement(rows: list[dict], pop: dict, since: str = "") -> dict[str, dict]:
    """Kappa, fail precision and recall for each metric in config.METRIC_KAPPA within its unit, from
    collect()'s `rows` and metric_population()'s `pop`: {"unit · metric": {unit, metric, kappa, ci,
    strength, precision, recall, reviewed_fails, fails, reviewed_passes, passes, spot_checks,
    cant_tell, left_out, note, companies (of the reviewed runs)}}.
    Reviews are weighted like agreement(), but in four groups (run fail/pass x metric fail/pass), since
    you see nearly every failed run and only a few passing ones: each reviewed run stands for its
    group's total. Runs whose verdict on the metric can't be told (metric_view None) are left out
    (`cant_tell`), and so are groups with runs but no told review (`left_out`: how many runs)."""
    out = {}
    for unit, metrics in config.METRIC_KAPPA.items():
        for metric in metrics:
            cases = metric_cases(rows, unit, metric, since)
            told = {k: [c["real"] for c in cases if c["stratum"] == k and c["real"] is not None]
                    for k in ("ff", "fp", "pf", "pp")}
            total = pop.get((unit, metric), {})
            big = {k: max(total.get(k, 0), len(v)) for k, v in told.items()}
            w = {k: big[k] / len(v) for k, v in told.items() if v}
            nf, np_ = len(told["ff"]) + len(told["pf"]), len(told["fp"]) + len(told["pp"])
            row = {"unit": unit, "metric": metric, "reviewed_fails": nf, "fails": big["ff"] + big["pf"],
                   "reviewed_passes": np_, "passes": big["fp"] + big["pp"], "spot_checks": len(told["pp"]),
                   "cant_tell": sum(c["real"] is None for c in cases),
                   "left_out": sum(big[k] for k, v in told.items() if not v),
                   "kappa": None, "ci": None, "strength": "", "precision": None, "recall": None, "note": "",
                   "agreed_fails": sum(sum(s) for k, s in told.items() if k[1] == "f"),
                   "missed": sum(sum(s) for k, s in told.items() if k[1] == "p"),
                   "w_agreed_fails": None, "w_missed": None,
                   "companies": sorted({k["row"].get("company") or k["row"]["ticker"] for k in cases})}
            out[f"{unit} · {metric}"] = row

            def table(sample):
                """Weighted (cf, ff, fp, cp) for `sample` ({group: [True = real problem]})."""
                cf = sum(w[k] * sum(s) for k, s in sample.items() if k[1] == "f" and s)
                ff = sum(w[k] * (len(s) - sum(s)) for k, s in sample.items() if k[1] == "f" and s)
                fp = sum(w[k] * sum(s) for k, s in sample.items() if k[1] == "p" and s)
                cp = sum(w[k] * (len(s) - sum(s)) for k, s in sample.items() if k[1] == "p" and s)
                return cf, ff, fp, cp

            if not nf or not np_:
                row["note"] = ("n/a: no reviewed run where it failed" if not nf else
                               "n/a: no reviewed run where it passed")
                continue
            cf, ff, fp, cp = table(told)
            row["w_agreed_fails"], row["w_missed"] = cf, fp
            row["precision"] = cf / (cf + ff) if cf + ff else None
            row["recall"] = cf / (cf + fp) if cf + fp else None
            row["note"] = _one_sided(cf, ff, fp, cp)
            if row["note"]:
                continue
            row["kappa"] = _kappa(cf, ff, fp, cp)
            rng = random.Random(f"kappa{unit}{metric}")
            boot = []
            for _ in range(BOOTSTRAP):
                k = _kappa(*table({g: [rng.choice(s) for _ in s] for g, s in told.items()}))
                if k is not None:
                    boot.append(k)
            if boot:
                boot.sort()
                row["ci"] = (boot[int(0.025 * len(boot))], boot[min(len(boot) - 1, int(0.975 * len(boot)))])
            if row["kappa"] is None:
                row["note"] = "n/a: every reviewed run has the same verdict on both sides"
                continue
            row["strength"] = _strength(row["kappa"])
            notes = []
            if len(told["pp"]) < KAPPA_MIN_PASSES or nf + np_ < KAPPA_MIN_REVIEWS:
                notes.append(f"rough: {len(told['pp'])} of {KAPPA_MIN_PASSES} spot checks, "
                             f"{nf + np_} of {KAPPA_MIN_REVIEWS} reviews")
            if row["left_out"]:
                notes.append(f"leaves out {row['left_out']} runs with no review it can use")
            row["note"] = "; ".join(notes)
    return out


def metric_agreement_rows(c: dict) -> list[tuple]:
    """metric_agreement()'s result in `c` as rows: (unit, metric, kappa text, 95% interval, fail
    precision, fail recall, metric fails reviewed "n of N", metric passes reviewed "n of N (all
    metrics passed for k runs)", can't tell, companies, note)."""
    pct = lambda v: "-" if v is None else f"{v:.0%}"
    rows = []
    for _, a in sorted(c.get("metric_agreement", {}).items()):
        k = "n/a" if a["kappa"] is None else f"{a['kappa']:.2f} ({a['strength']})"
        ci = "-" if not a["ci"] or a["kappa"] is None else f"{a['ci'][0]:.2f} to {a['ci'][1]:.2f}"
        rows.append((a["unit"], a["metric"], k, ci, pct(a["precision"]), pct(a["recall"]),
                     f"{a['reviewed_fails']} of {a['fails']}",
                     f"{a['reviewed_passes']} of {a['passes']} (all metrics passed for {a['spot_checks']} run"
                     f"{'' if a['spot_checks'] == 1 else 's'})",
                     str(a["cant_tell"]), _companies(a.get("companies", [])), a["note"]))
    return rows


METRIC_AGREEMENT_COLUMNS = ("Unit", "Metric", "Kappa", "95% interval", "Fail precision", "Fail recall",
                            "Metric fails reviewed", "Metric passes reviewed", "Can't tell", "Companies", "Note")


def metric_kappa_text(c: dict) -> dict[str, str]:
    """Each metric_agreement() kappa in `c` in short, for the metric trends table:
    {"unit · metric": "0.15 (slight), rough" | "n/a: no real problems found yet" (or why else)}."""
    out = {}
    for key, a in c.get("metric_agreement", {}).items():
        out[key] = (a["note"] or "n/a" if a["kappa"] is None else
                    f"{a['kappa']:.2f} ({a['strength']})" + (", rough" if a["note"].startswith("rough") else ""))
    return out


def metric_lines(c: dict) -> list[str]:
    """Report lines for metric_agreement(): the table (its date range in the heading) and how to read it."""
    if not c.get("metric_agreement"):
        return []
    since = _since_text(c)
    lines = ["", "Agreement with you per metric, within its unit (config.METRIC_KAPPA): the same kappa, fail "
             f"precision and recall, but on one metric's verdict instead of the run's ({since}):", "",
             "| " + " | ".join(METRIC_AGREEMENT_COLUMNS) + " |", "|" + "---|" * len(METRIC_AGREEMENT_COLUMNS)]
    lines += ["| " + " | ".join(r) + " |" for r in metric_agreement_rows(c)]
    return lines + METRIC_NOTES


def gate_readiness(c: dict, stability: dict | None = None) -> dict[str, dict]:
    """Whether each config.METRIC_KAPPA metric is ready to gate its unit's regression check on its own,
    from compute()'s result `c`: {"unit · metric": {unit, metric, agrees, fails_trusted, stable: (met
    True | False, why in words), ready: bool}}. All three must be met:
    agrees -- kappa with you at least config.GATE_KAPPA_MIN, its 95% interval from config.GATE_KAPPA_LOW_MIN,
    and past the "rough" minimum of reviews (metric_agreement()); fails_trusted -- its fail rating within the
    unit is "fails trusted" (_rating()); stable -- it didn't flip on the same regression test in 2 or more of the
    last 5 regression checks (datasets.flaky_metrics; not met until a check has recorded it). `stability`:
    {unit: datasets.flaky_metrics(unit)}, read from evals/data/history.json when not given."""
    from . import datasets
    out = {}
    for key, a in sorted(c.get("metric_agreement", {}).items()):
        unit, metric = a["unit"], a["metric"]
        k, ci = a["kappa"], a["ci"]
        if k is None:
            agrees = (False, a["note"] or "n/a")
        elif a["note"].startswith("rough"):
            agrees = (False, f"{k:.2f}, but {a['note']}")
        elif k < config.GATE_KAPPA_MIN:
            agrees = (False, f"{k:.2f} (needs {config.GATE_KAPPA_MIN:.2f})")
        elif not ci or ci[0] < config.GATE_KAPPA_LOW_MIN:
            agrees = (False, f"{k:.2f}, interval from {ci[0]:.2f} (needs {config.GATE_KAPPA_LOW_MIN:.2f})"
                      if ci else f"{k:.2f}, no interval")
        else:
            agrees = (True, f"{k:.2f}, interval {ci[0]:.2f} to {ci[1]:.2f}")
        f = c.get("slices", {}).get(unit, {}).get(metric)
        if not f:
            fails = (False, "no reviewed fails yet")
        else:
            n = f["right"] + f["wrong"]
            fails = (f["rating"] == "fails trusted",
                     f"{f['right']} of {n} fails right" if f["rating"] == "fails trusted" else f["rating"])
        st = (stability or {}).get(unit) if stability is not None else datasets.flaky_metrics(unit)
        st = st or {"checks": 0, "recurring": {}}
        if not st["checks"]:
            stable = (False, "not measured yet (from the next regression check)")
        elif metric in st["recurring"]:
            tests = st["recurring"][metric]
            stable = (False, f"flipped on {len(tests)} test{'' if len(tests) == 1 else 's'} in 2 or more of the "
                             f"last {st['checks']} checks")
        else:
            stable = (True, f"no recurring flips in the last {st['checks']} check{'' if st['checks'] == 1 else 's'}")
        out[key] = {"unit": unit, "metric": metric, "agrees": agrees, "fails_trusted": fails, "stable": stable,
                    "ready": agrees[0] and fails[0] and stable[0]}
    return out


GATE_COLUMNS = ("Unit", "Metric", "Ready to gate", "1. Agrees with you (kappa)", "2. Fails trusted",
                "3. Stable in regression checks")


def gate_rows(c: dict) -> list[tuple]:
    """gate_readiness()'s result in `c` ("gate") as rows: (unit, metric, "yes" | "no", then each condition
    as "yes: why" / "no: why"), the ready ones first."""
    yn = lambda cond: f"{'yes' if cond[0] else 'no'}: {cond[1]}"
    rows = sorted(c.get("gate", {}).values(), key=lambda g: (not g["ready"], g["unit"], g["metric"]))
    return [(g["unit"], g["metric"], "yes" if g["ready"] else "no", yn(g["agrees"]), yn(g["fails_trusted"]),
             yn(g["stable"])) for g in rows]


GATE_NOTES = [
    "", "How to read this table:", "",
    "- **Ready to gate**: whether this metric could fail its unit's regression check on its own, without you "
    "reviewing its fails first. Nothing acts on it yet: every regression FAIL still needs your look.",
    f"- **1. Agrees with you**: kappa with you at least {config.GATE_KAPPA_MIN:.2f} (substantial) and its 95% "
    f"interval starting at {config.GATE_KAPPA_LOW_MIN:.2f} or more, past the \"rough\" minimum of reviews "
    "(the per-metric agreement table). Kappa counts reviewed fails and passes, so a metric that misses "
    "problems can't meet it.",
    f"- **2. Fails trusted**: of its reviewed fails in this unit, at most {config.CALIBRATION_MAX_FALSE_FAIL:.0%} "
    f"were overruled by you, with at least {config.CALIBRATION_MIN} reviewed (the per-unit rating table). "
    "Kappa can be substantial while many fails are false alarms (high recall, many clean passes), and a "
    "false alarm blocks a good change, so this is checked on its own.",
    "- **3. Stable in regression checks**: it didn't flip (fail in one repetition of a test, pass in the "
    "other) on the same test in 2 or more of the unit's last 5 regression checks. A metric that flips "
    "would block and unblock the same change at random. Recorded from 2026-12-23: until a regression "
    "check has run since, it reads \"not measured yet\".",
    "- Only the metrics with their own kappa (config.METRIC_KAPPA) are listed: the judges. The code "
    "checks rarely fail, so they'd seldom reach enough reviews to qualify this way."]


def gate_lines(c: dict) -> list[str]:
    """Report lines for gate_readiness(): the Ready to gate table and how to read it ([] if none)."""
    if not c.get("gate"):
        return []
    lines = ["", f"Ready to gate: which metrics could fail a regression check on their own ({_since_text(c)}):", "",
             "| " + " | ".join(GATE_COLUMNS) + " |", "|" + "---|" * len(GATE_COLUMNS)]
    lines += ["| " + " | ".join(r) + " |" for r in gate_rows(c)]
    return lines + GATE_NOTES


METRIC_NOTES = [
    "", "How your verdict on one metric is read from a review (first that applies):", "",
    "- **Your note names the metric**: it decides, read against the verdict you saw when reviewing "
    "(the stored score, before any re-judge). \"faithfulness correct\" on a fail = a real problem; "
    "\"faithfulness wrong\" or \"faithfulness missed\" on a pass = a problem the judge missed.",
    "- **You scored the run 1**: no problem, so the metric's pass was right (or its fail wrong).",
    "- **You scored the run 0, it's the run's only failed metric, and your note names no other**: a real problem.",
    "- **Otherwise: can't tell**, left out. A spot check you score 0 needs a note naming the metric "
    "it missed (e.g. \"faithfulness missed: ...\") to count.",
    "- **\"n of N\"**: N is every run where the metric failed (or passed), from its stored score; n the "
    "reviewed ones it could use. \"All metrics passed for k runs\": k of those n are runs that passed "
    "overall (the \"spot checks\" in the Note column); in the rest this metric passed but another failed the "
    "run. Each review is weighted within its group (run fail/pass x metric fail/pass), as in the unit table.",
    "- Each case, with its reason: the cases file's *Metric agreement* sheet."]


def _counts_text(counts: dict[str, dict]) -> str:
    """_review_counts()'s result in words, most reviews first, with companies reviewed only on stock
    screening apart: "F03.SI (Food Empire) 96, BS6.SI 37; stock screening only: 544.SI 4"."""
    def names(screening: bool) -> str:
        """The companies that are (or aren't) screening-only, each with its number of reviews."""
        picked = [(k, v["reviews"]) for k, v in counts.items() if v["screening_only"] == screening]
        return ", ".join(f"{k} {n}" for k, n in sorted(picked, key=lambda x: (-x[1], x[0])))
    researched, screened = names(False), names(True)
    return "; ".join(t for t in (researched, screened and f"stock screening only: {screened}") if t)


def scope_lines(c: dict) -> list[str]:
    """The lines opening the calibration section (report and Summary sheet): the date cut-off, then the
    reviews counted and the earlier ones not counted, each as a total and a number per company
    (c["reviews_counted"], c["reviews_earlier"]). A company can be in both."""
    if "kappa_since" not in c:
        return []
    total = lambda counts: sum(v["reviews"] for v in counts.values())
    since, counted, earlier = c["kappa_since"], c.get("reviews_counted", {}), c.get("reviews_earlier", {})
    lines = [f"**Cut-off: {_since_text(c)}** (`EVAL_TRENDS_SINCE`; when V2's checks started). The tables below "
             "count only runs, and your reviews of runs, dated from then." if since else
             "**Cut-off: none, all history** (`EVAL_TRENDS_SINCE` is empty).",
             f"**Counted: {total(counted)} review(s)**" + (f" of runs from {since}" if since else "")
             + (f". Reviews per company: {_counts_text(counted)}." if counted else ".")]
    if earlier:
        lines.append(f"**Not counted: {total(earlier)} review(s)** of runs before {since}. Reviews per company: "
                     f"{_counts_text(earlier)}.")
        both = sorted(set(counted) & set(earlier))
        if both:
            lines.append(f"In both lists: {_companies(both)}. You reviewed runs of them from before and after the "
                         "cut-off; only the later reviews count.")
        lines.append("The reviews not counted are still in the cases file's sheets, and the cut-off notebook shows "
                     "calibration from any date.")
    return lines


def _since_text(c: dict) -> str:
    """The kappa tables' date range in words, from c["kappa_since"]: "runs from 2026-11-20" or "all history"."""
    return f"runs from {c['kappa_since']}" if c.get("kappa_since") else "all history"


def _rate(n: int, total: int) -> str:
    """"2 of 9 (22%)", or "-" when there's nothing to divide by."""
    return f"{n} of {total} ({n / total:.0%})" if total else "-"


def describe(c: dict) -> list[str]:
    """Report lines for calibrate()'s result `c`: per unit, how often the automated verdict matched
    you; which metrics are ready to gate (gate_lines); per metric, its false-fail rating, over every unit and then per unit; runs whose note
    should say which metric was wrong; and where the case list is (run()'s "cases_file")."""
    if not c.get("units"):
        return ["- No reviewed runs yet: score runs `human` 0/1 in the review queues to calibrate the judge."]
    scope = scope_lines(c)
    lines = [x for line in scope for x in (line, "")] + ([f"Judge verdicts: {c['judge']}.", ""] if c.get("judge") else []) + [
        "| Unit | Companies | Reviewed | Agreed | False fails (of automated fails) | False passes (of spot-checked passes) "
        "| Not scored |", "|---|---|---|---|---|---|---|"]
    for unit, u in sorted(c["units"].items()):
        fails = u["confirmed_fail"] + u["false_fail"]
        passes = u["confirmed_pass"] + u["false_pass"]
        agreed = u["confirmed_fail"] + u["confirmed_pass"]
        lines.append(f"| {unit} | {_companies(u.get('companies', []))} | {u['reviewed']} | {_rate(agreed, fails + passes)} "
                     f"| {_rate(u['false_fail'], fails)} "
                     f"| {_rate(u['false_pass'], passes) if passes else 'unknown (no spot checks scored yet)'} "
                     f"| {u['not_scored']} |")
    lines += gate_lines(c)
    if c.get("agreement"):
        lines += ["", *KAPPA_NOTES, "", *RATE_NOTES]
        lines += ["", "Agreement with you, per unit (Cohen's kappa, weighted so reviewed fails and spot checks stand "
                  "for all the unit's fails and passes; fail precision = a fail is a real problem; fail recall = "
                  f"a real problem gets a fail; {_since_text(c)}):", "",
                  "| Unit | Kappa | 95% interval | Fail precision | Fail recall | Fails reviewed | Passes reviewed "
                  "(spot checks) | Companies | Note |", "|---|---|---|---|---|---|---|---|---|"]
        lines += ["| " + " | ".join(r) + " |" for r in _agreement_rows_with_companies(c)]
        lines += coverage_lines(c)
        lines += metric_lines(c)
    if c["metrics"]:
        lines += ["", "| Metric | Fail was right | Fail was wrong | Ambiguous (several metrics failed, no note) | Rating "
                  "| Companies |", "|---|---|---|---|---|---|"]
        for metric, m in sorted(c["metrics"].items(), key=lambda kv: -(kv[1]["right"] + kv[1]["wrong"])):
            lines.append(f"| {metric} | {m['right']} | {m['wrong']} | {m['ambiguous']} | {m['rating']} "
                         f"| {_companies(m.get('companies', []))} |")
        lines += ["", "Per unit (a metric can judge different tasks, e.g. judge.faithfulness in v3.page, "
                  "summary.answer and analyst.call; a unit's gate should rely on its own rating):", "",
                  "| Unit | Metric | Fail was right | Fail was wrong | Ambiguous | Rating | Companies |",
                  "|---|---|---|---|---|---|---|"]
        lines += [f"| {u} | {m} | {r} | {w} | {a} | {rating} | {_companies(c['slices'][u][m].get('companies', []))} |"
                  for u, m, r, w, a, rating in slice_rows(c)]
    if c.get("cases_file"):
        lines += ["", f"Every case (input, output, metric comment, your score and note, link): `{c['cases_file']}`"]
    elif c.get("cases_error"):
        lines += ["", f"The case list couldn't be written ({c['cases_error']}); close it in Excel and run "
                  "`python -m evals.calibrate`."]
    if c["ambiguous"]:
        lines += ["", f"{len(c['ambiguous'])} reviewed run(s) failed several metrics and the note doesn't say which "
                  "were right; add e.g. \"faithfulness fail correct; completeness wrong\" to the Reviewer Note:"]
        lines += [f"- {a['unit']} · {a['label']} (run `{a['run_id']}`): {', '.join(a['unsure'])}"
                  for a in c["ambiguous"][:15]]
    return lines


def main() -> None:
    """Command line: calibrate against every reviewed run; write evals/output/calibration.md and
    the case list (calibration_cases.xlsx)."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--judge", default=None,
                   help=f"whose judge verdicts: a model (default {config.JUDGE_MODEL}, using its re-judged "
                        "scores from `python -m evals.rejudge` where they exist) or 'stored' (the original ones)")
    c = run(judge=p.parse_args().judge)
    out = config.OUTPUT_DIR / "calibration.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join([f"# Judge calibration -- {datetime.datetime.now():%Y-%m-%d %H:%M}", "",
                      f"Your `human` scores vs the code checks and {config.JUDGE_MODEL} judge on their own "
                      f"(projects {', '.join((config.PROJECT, *config.REVIEWS_FROM))}).", "", *describe(c), ""])
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"Written: {out}")
    if c.get("cases_error"):   # e.g. calibration_cases.xlsx open in Excel: say so, don't fail silently
        print(f"NOT written: {config.OUTPUT_DIR / CASES_FILE} ({c['cases_error']}). Close it in Excel and run again.")


if __name__ == "__main__":
    main()
