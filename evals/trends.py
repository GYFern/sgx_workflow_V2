"""Metric trends: every score the loop has written, kept as a long-term record, so each (unit,
metric) gets a mean and pass rate you can trust -- with a 95% interval that narrows as reports
accumulate -- and a week-by-week trend.

The scores are read back from LangSmith (the code./judge. feedback on every run the loop scored,
in this project and config.REVIEWS_FROM, i.e. V1's too), so the record starts with all the history
there is and needs no log of its own.

Reliable score: the mean (and pass rate against the metric's pass mark) over a date range, with a
95% bootstrap interval that resamples REPORTS, not runs: pages and questions from one report fail
together, so resampling runs would make the interval look narrower than it is.

Checks change (V2's OCR fixes, a judge prompt edit), and scores before and after a change measure
different things: compare like with like by choosing the date range (config.TRENDS_SINCE, the
notebook's SINCE/UNTIL). Dates are run dates (the weekly loop scores runs as they finish).

    python -m evals.trends                          # writes evals/output/metric_scores.xlsx (free)
    python -m evals.trends --since 2026-11-20 --until 2026-12-31
"""

import argparse
import datetime
import random
import statistics
from collections import defaultdict

from . import config

TRENDS_FILE = "metric_scores.xlsx"
BOOTSTRAP = 2000
MIN_REPORTS = 5   # reports behind a score before its interval is more than a first read
PASS_RATE_GOOD = 0.75   # Summary sheet: a pass rate above this is shaded green, else red


def collect(client=None) -> list[dict]:
    """Every code./judge. score on every run the loop scored (runs with eval.combined), in this project
    and config.REVIEWS_FROM: [{unit, metric, date, report, ticker, workflow_run, run_id, score,
    pass_mark, passed}]. `passed` is None for information-only metrics (no pass mark); scores the
    loop couldn't give (not_scored) are left out. Network only (LangSmith); nothing is scored again."""
    from . import datasets, records, score, smithdb
    client = client or datasets._client()
    rows = []
    for project in (config.PROJECT, *config.REVIEWS_FROM):
        if not client.has_project(project):
            continue
        for unit in config.UNITS:
            if unit == config.HUMAN_UNIT:
                continue
            f = f'and(eq(name, "{unit}"), eq(feedback_key, "eval.combined"))'
            recs = [records._record(run, unit) for run in smithdb.query_runs(   # since config.HISTORY_SINCE
                client, project, filter=f, fields=["ID", "NAME", "START_TIME", "INPUTS", "EXTRA", "METADATA"])]
            score._load_existing(client, recs)
            for r in recs:
                for metric, s in r.scores.items():
                    value = s.get("score") if isinstance(s, dict) else s
                    if value is None:
                        continue
                    mark = config.THRESHOLDS.get(metric)
                    rows.append({"unit": unit, "metric": metric, "date": r.start_time[:10], "report": r.report,
                                 "ticker": r.ticker, "workflow_run": r.workflow_run, "run_id": r.run_id,
                                 "score": float(value), "pass_mark": mark,
                                 "passed": None if mark is None else float(value) >= mark})
    return rows


def _week(date: str) -> str:
    """The Monday of `date`'s week ("YYYY-MM-DD"), for weekly trends."""
    d = datetime.date.fromisoformat(date)
    return (d - datetime.timedelta(days=d.weekday())).isoformat()


def _interval(groups: list[list[float]], seed: str) -> tuple[float, float] | None:
    """95% bootstrap interval of the pooled mean of `groups` (one list of values per report),
    resampling whole reports. None with fewer than 2 reports."""
    if len(groups) < 2:
        return None
    rng = random.Random(seed)
    means = []
    for _ in range(BOOTSTRAP):
        pick = [rng.choice(groups) for _ in groups]
        values = [v for g in pick for v in g]
        means.append(sum(values) / len(values))
    means.sort()
    return means[int(0.025 * BOOTSTRAP)], means[int(0.975 * BOOTSTRAP) - 1]


def summarise(rows: list[dict], since: str = "", until: str = "") -> list[dict]:
    """The reliable score of each (unit, metric) over runs dated `since` to `until` (inclusive,
    "YYYY-MM-DD"; "" = no limit): [{unit, metric, runs, reports, first, last, mean, mean_ci,
    pass_mark, pass_rate, pass_ci, note}], intervals by resampling reports (_interval). `note` says
    when it rests on fewer than MIN_REPORTS reports."""
    by_key: dict[tuple, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    dates: dict[tuple, list] = defaultdict(list)
    for r in rows:
        if (since and r["date"] < since) or (until and r["date"] > until):
            continue
        key = (r["unit"], r["metric"])
        by_key[key][r["report"]].append(r)
        dates[key].append(r["date"])
    out = []
    for (unit, metric), reports in sorted(by_key.items()):
        groups = list(reports.values())
        scores = [[x["score"] for x in g] for g in groups]
        flat = [v for g in scores for v in g]
        mark = groups[0][0]["pass_mark"]
        passes = [[1.0 if x["passed"] else 0.0 for x in g] for g in groups] if mark is not None else None
        seed = f"{unit}{metric}{since}{until}"
        out.append({"unit": unit, "metric": metric, "runs": len(flat), "reports": len(groups),
                    "first": min(dates[(unit, metric)]), "last": max(dates[(unit, metric)]),
                    "mean": statistics.fmean(flat), "mean_ci": _interval(scores, seed),
                    "pass_mark": mark,
                    "pass_rate": statistics.fmean(v for g in passes for v in g) if passes else None,
                    "pass_ci": _interval(passes, seed + "pass") if passes else None,
                    "note": "" if len(groups) >= MIN_REPORTS else f"rough: {len(groups)} of {MIN_REPORTS} reports"})
    return out


def weekly(rows: list[dict]) -> list[dict]:
    """Each (unit, metric)'s scores per week (weeks start on Monday): [{unit, metric, week, runs,
    reports, mean, pass_rate}], for the trend over time."""
    by_key: dict[tuple, list] = defaultdict(list)
    for r in rows:
        by_key[(r["unit"], r["metric"], _week(r["date"]))].append(r)
    out = []
    for (unit, metric, week), rs in sorted(by_key.items()):
        passed = [r["passed"] for r in rs if r["passed"] is not None]
        out.append({"unit": unit, "metric": metric, "week": week, "runs": len(rs),
                    "reports": len({r["report"] for r in rs}), "mean": statistics.fmean(r["score"] for r in rs),
                    "pass_rate": sum(passed) / len(passed) if passed else None})
    return out


def by_report(rows: list[dict]) -> list[dict]:
    """Each (unit, metric)'s scores per report, oldest report first: [{unit, metric, report, ticker,
    first, last, runs, mean, pass_rate}] (`first`/`last`: its run dates). Shows whether a weak
    week or metric comes from one unusual report or from all of them."""
    by_key: dict[tuple, list] = defaultdict(list)
    for r in rows:
        by_key[(r["unit"], r["metric"], r["report"])].append(r)
    out = []
    for (unit, metric, report), rs in by_key.items():
        passed = [r["passed"] for r in rs if r["passed"] is not None]
        dates = [r["date"] for r in rs]
        out.append({"unit": unit, "metric": metric, "report": report, "ticker": rs[0]["ticker"],
                    "first": min(dates), "last": max(dates), "runs": len(rs),
                    "mean": statistics.fmean(r["score"] for r in rs),
                    "pass_rate": sum(passed) / len(passed) if passed else None})
    return sorted(out, key=lambda b: (b["unit"], b["metric"], b["first"], b["report"]))


def summary_rows(summary: list[dict], kappa: dict | None = None) -> list[tuple]:
    """summarise()'s result as display rows: (unit, metric, mean [interval], pass rate [interval],
    pass mark, runs, reports, dates, note), plus, when `kappa` is given ({"unit · metric": text},
    calibrate.metric_kappa_text), the metric's kappa with you ("-" for metrics without one)."""
    num = lambda v, ci: "-" if v is None else f"{v:.3f}" + (f" [{ci[0]:.3f}-{ci[1]:.3f}]" if ci else "")
    pct = lambda v, ci: "-" if v is None else f"{v:.0%}" + (f" [{ci[0]:.0%}-{ci[1]:.0%}]" if ci else "")
    return [(s["unit"], s["metric"], num(s["mean"], s["mean_ci"]), pct(s["pass_rate"], s["pass_ci"]),
             "-" if s["pass_mark"] is None else s["pass_mark"], s["runs"], s["reports"],
             f"{s['first']} to {s['last']}", s["note"],
             *(() if kappa is None else (kappa.get(f"{s['unit']} · {s['metric']}", "-"),))) for s in summary]


SUMMARY_COLUMNS = ("Unit", "Metric", "Mean [95% interval]", "Pass rate [95% interval]", "Pass mark", "Runs",
                   "Reports", "Run dates", "Note")
KAPPA_COLUMN = "Kappa with you"   # added after SUMMARY_COLUMNS when calibration's metric kappas are given


def _columns(kappa) -> tuple:
    """The summary table's columns: SUMMARY_COLUMNS, plus KAPPA_COLUMN when `kappa` is given."""
    return SUMMARY_COLUMNS + (() if kappa is None else (KAPPA_COLUMN,))


def _shades(x: dict) -> dict:
    """The Summary sheet shading for one summarise() row `x`: {2: mean cell, 3: pass-rate cell}, "good" or
    "bad". Mean: good at or above the pass mark (1.000 can't exceed a mark of 1). Pass rate: good above
    PASS_RATE_GOOD. Neither is shaded without a pass mark."""
    if x["pass_mark"] is None:
        return {}
    out = {2: "good" if x["mean"] >= x["pass_mark"] else "bad"}
    if x["pass_rate"] is not None:
        out[3] = "good" if x["pass_rate"] > PASS_RATE_GOOD else "bad"
    return out


def interval_lines(summary: list[dict]) -> list[str]:
    """How the table's 95% intervals (Mean and Pass rate, _interval) are built by bootstrapping reports,
    step by step, with an example from `summary` (summarise()): the metric with the most runs that has a
    pass-rate interval. For the Summary sheet of metric_scores.xlsx."""
    low_i, high_i = int(0.025 * BOOTSTRAP) + 1, int(0.975 * BOOTSTRAP)
    lines = [
        "- **What the interval means**: the range the metric's mean score (or pass rate) would plausibly take "
        "over a different set of reports of the same kind. It is not the spread of the raw scores (not the "
        "2.5th-97.5th percentile of the runs' scores): it says how sure the mean is, not how varied the runs are.",
        "- **Why reports, not runs**: runs from one report hang together (the pages of one PDF share its "
        "scan quality and layout, the questions of one company share its data), so they fail together. Treating "
        "hundreds of pages as hundreds of independent tries would make the interval far too narrow; the report is the real unit "
        "of luck.",
        "- **Step 1, group**: the metric's runs in the date range are grouped by report (the annual report for v3 "
        "units, the company for the others).",
        "- **Step 2, redraw**: draw as many reports as there are, at random **with replacement**: after each pick "
        "the report goes back, so one report can be drawn twice or more and another not at all. A drawn report "
        "brings all of its runs; drawn twice, its runs count twice.",
        "- **Step 3, score the draw**: pool the runs of the drawn reports and take their mean score, and their "
        "pass rate (the share of runs at or above the pass mark).",
        f"- **Step 4, repeat**: steps 2-3 are done {BOOTSTRAP:,} times (BOOTSTRAP in trends.py), giving "
        f"{BOOTSTRAP:,} means and {BOOTSTRAP:,} pass rates.",
        f"- **Step 5, read off the ends**: sort each set. The 2.5th percentile (value number {low_i:,} of "
        f"{BOOTSTRAP:,} in sorted order) is the low end and the 97.5th (number {high_i:,}) the high end, so 95% of the redrawn values fall "
        "inside. The figure before the brackets is from your actual runs, not from the redraws."]
    picked = [x for x in summary if x["pass_ci"]]
    if picked:
        x = max(picked, key=lambda x: x["runs"])
        lines.append(
            f"- **Example, {x['unit']} {x['metric']}**: {x['runs']} runs from {x['reports']} reports. Each round "
            f"draws {x['reports']} reports from those {x['reports']} (e.g. one report twice and another not at all), "
            f"pools their runs, and takes the mean score and the share at or above {x['pass_mark']}. Across the "
            f"{BOOTSTRAP:,} rounds, 95% of the means fall between {x['mean_ci'][0]:.3f} and {x['mean_ci'][1]:.3f} "
            f"and 95% of the pass rates between {x['pass_ci'][0]:.0%} and {x['pass_ci'][1]:.0%}, around the actual "
            f"{x['mean']:.3f} and {x['pass_rate']:.0%}.")
    lines.append(
        f"- **Reading it**: with few reports there are few different draws, so the interval is coarse: under "
        f"{MIN_REPORTS} reports the Note says \"rough\", and with 1 report there is no interval. "
        "[1.000-1.000] means every run scored 1 (to 3 decimals), so every draw does too; it doesn't prove the "
        "metric can't fail. The draws use a fixed random seed per metric and date range, so the same scores "
        "always give the same interval.")
    return lines


def _write_summary(ws, rows: list[dict], since: str, until: str, kappa: dict | None, kappa_example: list[str] | None):
    """Fill the Summary sheet `ws` of metric_scores.xlsx, styled with xlsx_style.SummarySheet: title, date
    range, the summary table (summary_rows() for `since`..`until`; kappa cells shaded by strength when
    `kappa` is given; mean and pass rate shaded against the pass mark and PASS_RATE_GOOD, _shades) with its header frozen, then what the kappa column means, how kappa is worked out
    and `kappa_example` (calibrate.kappa_example_lines) in a box. Results in black, notes in blue-grey."""
    from .xlsx_style import KAPPA_LEGEND, SummarySheet, kappa_grade
    s = SummarySheet(ws, (16, 32, 22, 20, 9, 8, 8, 22, 26, 34))
    s.title("Metric scores: mean and pass rate per unit and metric")
    s.note(f"Runs dated {since or 'any time'} to {until or 'now'}. Written {datetime.datetime.now():%Y-%m-%d %H:%M}.")
    link_row = s.note(" ")
    s.note(f"Colours in Mean [95% interval]: green = the mean is at or above the metric's pass mark, red = below it "
           "(a pass mark of 1 can't be exceeded, so 1.000 counts as green); no colour = no pass mark (\"-\"). "
           f"Colours in Pass rate [95% interval]: green = above {PASS_RATE_GOOD:.0%} of runs at or above the pass mark "
           f"(PASS_RATE_GOOD in trends.py), red = {PASS_RATE_GOOD:.0%} or less; no colour = no pass mark. Both compare "
           "the figure before the brackets (your actual runs), not the interval.")
    if kappa is not None:
        s.note(KAPPA_LEGEND)
    s.blank()
    summary = summarise(rows, since, until)
    head = s.table(list(_columns(kappa)), [list(r) for r in summary_rows(summary, kappa)],
                   shades=[_shades(x) for x in summary],
                   grade=None if kappa is None else {len(SUMMARY_COLUMNS): kappa_grade},
                   left=(0, 1, 8, 9))
    ws.freeze_panes = f"A{head + 1}"
    s.blank()
    ci = s.heading("How the 95% intervals are worked out (a bootstrap over reports)")
    s.notes(interval_lines(summary))
    s.link(link_row, f"Mean [95% interval] and Pass rate [95% interval]: a bootstrap, {BOOTSTRAP:,} redraws of "
                     f"whole reports. How it's built, step by step: row {ci} ↓", ci)
    if kappa is not None:   # what the kappa column means, under the table
        from .calibrate import KAPPA_NOTES
        s.blank()
        s.heading("How to read the kappa column")
        s.note(f"**{KAPPA_COLUMN}**: how far the metric's pass/fail verdict agrees with your reviews, from the judge "
               "calibration; \"-\" = not measured for that metric.")
        s.blank()
        s.notes(KAPPA_NOTES)
        if kappa_example:
            s.blank()
            s.notes(kappa_example, boxed=True)


def write(rows: list[dict], since: str = "", until: str = "", path=None, kappa: dict | None = None,
          kappa_example: list[str] | None = None):
    """Write the record to an Excel file (default evals/output/metric_scores.xlsx): "Summary"
    (summarise() for `since`..`until`, with each metric's kappa with you when `kappa` is given:
    summary_rows(), and a note on how kappa is worked out, with `kappa_example`: a worked example on your
    data, calibrate.kappa_example_lines), "Weekly" (weekly()), "By report" (by_report()) and "Scores" (every score: the
    rows the notebook filters). Returns the file's path."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    path = path or config.OUTPUT_DIR / TRENDS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    _write_summary(ws, rows, since, until, kappa, kappa_example)
    week = wb.create_sheet("Weekly")
    week.append(["Unit", "Metric", "Week (Monday)", "Runs", "Reports", "Mean", "Pass rate"])
    for w in weekly(rows):
        week.append([w["unit"], w["metric"], w["week"], w["runs"], w["reports"], round(w["mean"], 4),
                     None if w["pass_rate"] is None else round(w["pass_rate"], 4)])
    reports = wb.create_sheet("By report")
    reports.append(["Unit", "Metric", "Report", "Ticker", "First run", "Last run", "Runs", "Mean", "Pass rate"])
    for b in by_report(rows):
        reports.append([b["unit"], b["metric"], b["report"], b["ticker"], b["first"], b["last"], b["runs"],
                        round(b["mean"], 4), None if b["pass_rate"] is None else round(b["pass_rate"], 4)])
    raw = wb.create_sheet("Scores")
    cols = ["unit", "metric", "date", "report", "ticker", "workflow_run", "run_id", "score", "pass_mark", "passed"]
    raw.append(cols)
    for r in sorted(rows, key=lambda r: (r["unit"], r["metric"], r["date"])):
        raw.append([r[c] for c in cols])
    for sheet, widths in ((week, (16, 32, 14, 8, 8, 10, 10)), (reports, (16, 32, 44, 10, 11, 11, 7, 9, 10)),
                          (raw, (16, 32, 11, 40, 10, 30, 38, 8, 10, 8))):
        for i, width in enumerate(widths, start=1):
            sheet.column_dimensions[sheet.cell(row=1, column=i).column_letter].width = width
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
    for sheet in (raw, week, reports):
        sheet.auto_filter.ref = sheet.dimensions
    wb.save(path)
    return path


def run(client=None, since: str | None = None, until: str = "", kappa: dict | None = None,
        kappa_example: list[str] | None = None) -> dict:
    """Read every score, write the record (write()) and summarise since `since` (default
    config.TRENDS_SINCE): {"since", "until", "summary": summarise(), "kappa": `kappa` (each metric's
    kappa with you, calibrate.metric_kappa_text; None = no column), "file": path or "", "error": text
    if the file couldn't be written}. `kappa_example`: the worked kappa example for the file's Summary
    sheet (calibrate.kappa_example_lines). Network only (LangSmith)."""
    since = config.TRENDS_SINCE if since is None else since
    rows = collect(client)
    out = {"since": since, "until": until, "summary": summarise(rows, since, until), "kappa": kappa, "file": ""}
    try:
        out["file"] = str(write(rows, since, until, kappa=kappa, kappa_example=kappa_example))
    except OSError as e:   # e.g. the file is open in Excel
        out["error"] = f"{e.__class__.__name__}: {e}"
    return out


def describe(t: dict) -> list[str]:
    """Report lines for run()'s result `t`: each (unit, metric)'s reliable score over its date range,
    and where the full record is."""
    span = f"runs dated {t['since'] or 'any time'} to {t['until'] or 'now'}"
    if not t.get("summary"):
        return [f"- No scored {span} yet."]
    lines = [f"Each metric's score over {span} (`EVAL_TRENDS_SINCE`), with 95% intervals that resample reports; "
             "they narrow as reports accumulate.", "",
             "| " + " | ".join(_columns(t.get("kappa"))) + " |", "|" + "---|" * len(_columns(t.get("kappa")))]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in summary_rows(t["summary"], t.get("kappa"))]
    if t.get("kappa") is not None:
        lines += ["", f"{KAPPA_COLUMN}: how far the metric's verdict agrees with your reviews (judge calibration, "
                  "agreement per metric); \"-\" = not measured for that metric (config.METRIC_KAPPA)."]
    if t.get("file"):
        lines += ["", f"Week by week and every score: `{t['file']}` (notebook: `evals/metric_trends.ipynb`)."]
    elif t.get("error"):
        lines += ["", f"The record couldn't be written ({t['error']}); close it in Excel and run `python -m evals.trends`."]
    return lines


def main() -> None:
    """Command line: read every score, write evals/output/metric_scores.xlsx, print the summary."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--since", default=None, help=f"YYYY-MM-DD (default EVAL_TRENDS_SINCE: {config.TRENDS_SINCE or 'none'})")
    p.add_argument("--until", default="", help="YYYY-MM-DD (default: now)")
    a = p.parse_args()
    from . import calibrate, datasets
    client = datasets._client()
    try:   # each metric's kappa with you, beside its trend (read-only; nothing is written by calibration)
        c = calibrate.compute(client)[0]
        kappa, example = calibrate.metric_kappa_text(c), calibrate.kappa_example_lines(c)
    except Exception as e:  # noqa: BLE001 -- the trends don't depend on it
        print(f"(no kappa column: calibration failed, {e.__class__.__name__}: {e})")
        kappa, example = None, None
    t = run(client, since=a.since, until=a.until, kappa=kappa, kappa_example=example)
    print("\n".join(describe(t)))


if __name__ == "__main__":
    main()
