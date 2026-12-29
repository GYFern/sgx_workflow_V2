"""The improvement loop: all six phases in one command.

    python -m evals.loop                                  # last 7 days of traces
    python -m evals.loop --thread weekly-2026-10-19_131735   # one workflow run (what a weekly run starts)
    python -m evals.loop --days 3 --units summary.answer,analyst.call
    python -m evals.loop --examples unsupported_claim [--unit summary.answer]   # Phase 4 drill-down only
    python -m evals.loop --no-regress                     # skip Phase 6 (no Gemini re-runs)
    python -m evals.loop --promote-reviewed               # only: failures you scored 0 -> dev tests (free)

  1. traces      every agent run is traced to LangSmith already (sgx_tracing.py)
  2. collect     unit runs from project sgx-workflow-v2   (records.py)
  3. score       code checks + GPT-5.6-luna judge + your reviews   (score.py)
  4. patterns    failures counted, categorised, clustered   (patterns.py)
  5. datasets    failures + a few passing spot checks -> your review queues; the ones you score
                 human = 0 -> dev tests; a few passing runs -> regression tests   (datasets.py)
  6. regression  current agents re-run on the REGRESSION set: every test must pass   (regress.py)
  +  calibration your human scores vs the automated verdicts   (calibrate.py)
  +  trends      every metric's score over time, with intervals   (trends.py)

The dev set (your confirmed failures) isn't run here: run it by hand while you change an
agent (`python -m evals.regress --unit <unit> --set dev --version <name>`).
Writes evals/output/<thread or timestamp>/report.md and records.jsonl, and rebuilds
evals/output/eval_timings.xlsx (each stage's time, every loop; timings.py).
Costs: GPT-5.6-luna for every record not yet judged; Gemini for every
regression test (x2 repetitions) in step 6.
"""

import argparse
import dataclasses
import datetime
import json
import os
import pathlib
import re
import time
from collections import Counter, defaultdict

from . import (calibrate, config, datasets, patterns, progress, records, regress, score, timings, token_tracker,
               trends, unit_tests)


def run_improvement_loop(days: float = 7, thread: str | None = None, units=config.UNITS, rescore: bool = False,
                         run_regression: bool = True, add_tests: bool = True, review: bool = True,
                         version: str | None = None, run_unit_tests: bool = True,
                         set_baseline_if_pass: bool = False, seed: bool = True) -> dict:
    """Run the whole eval loop (phases 2-6, calibration, unit tests, report) for one workflow run
    (`thread`) or the last `days`, logging everything to evals/output/<run>/loop.log.
    Paid: the judge on unscored records (all with `rescore`) and, with `run_regression`,
    Gemini re-runs of the regression set. `set_baseline_if_pass`: a unit whose regression check
    is PASS becomes its last known good version. `seed`: add passing runs to the regression sets
    and queue spot checks. Returns the summary dashboard dict also written into report.md.
    """
    started = datetime.datetime.now()
    out_dir = config.OUTPUT_DIR / (thread or f"{started:%Y-%m-%d_%H%M%S}")
    out_dir.mkdir(parents=True, exist_ok=True)
    # Everything printed (regression checks and unit tests too) is also kept in loop.log
    # next to the report, appended run after run, however the loop was started.
    try:
        with progress.log_to(out_dir / "loop.log"):
            return _run(started, out_dir, days, thread, units, rescore, run_regression, add_tests, review,
                        version, run_unit_tests, set_baseline_if_pass, seed)
    finally:
        # Rebuilt from the loop logs once this one's is complete (a loop that crashed counts too).
        progress.say(timings.refresh())


def _run(started, out_dir, days, thread, units, rescore, run_regression, add_tests, review, version,
         run_unit_tests, set_baseline_if_pass=False, seed=True) -> dict:
    """The loop itself (run_improvement_loop's body, inside the log). Same arguments,
    plus when it `started` and its `out_dir`; returns the dashboard dict.
    """
    token_tracker.RUN_ID = f"eval-{out_dir.name}"   # this loop's judge calls in token_costs.xlsx
    progress.say(f"[{progress.stamp()}] [evals] project {config.PROJECT}, "
                 + (f"workflow run {thread}" if thread else f"last {days:g} day(s)")
                 + (", re-judging everything (--rescore)" if rescore else "") + f"; judge {config.JUDGE_MODEL}")

    progress.step("2/6", "collecting the traced units from LangSmith")
    recs = records.collect(units, days=days, thread=thread, wait=bool(thread))
    progress.say(f"  {len(recs)} unit run(s): " + ", ".join(f"{u} {n}" for u, n in Counter(r.unit for r in recs).items()))

    progress.step("3/6", f"scoring: code checks, {config.JUDGE_MODEL} judge, your reviews")
    score.score_all(recs, rescore=rescore)
    # Saved now, so the paid scoring is never lost if a later step fails.
    with open(out_dir / "records.jsonl", "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(dataclasses.asdict(r), ensure_ascii=False, default=str) + "\n")
    verdicts = Counter({True: "passed", False: "failed", None: "not scored"}[r.verdict.get("pass")] for r in recs)
    progress.say("  " + ", ".join(f"{n} {v}" for v, n in verdicts.items())
                 + f"; judge so far: {token_tracker.summary()}")

    # Every step from here talks to LangSmith or OpenAI. A dropped connection
    # (seen twice: "SSL: UNEXPECTED_EOF" from apac.api.smith.langchain.com
    # after the long scoring step) is retried, and if it persists the step is
    # skipped and named in the report instead of losing the whole report.
    errors: list[str] = []

    fails = patterns.failures(recs)
    progress.step("4/6", f"finding failure patterns in {len(fails)} failure(s) "
                         f"(categories, then {config.JUDGE_MODEL} clustering)")
    clusters = _step("clustering failures", lambda: patterns.cluster(fails), {}, errors)
    progress.say(f"  {sum(len(p) for p in clusters.values())} pattern(s) in {len(clusters)} category(ies)")
    # eval.category / eval.pattern feedback, so LangSmith can filter on them
    progress.say("  labelling failures in LangSmith (eval.category, eval.pattern)...")
    labelled = _step("labelling failures in LangSmith", lambda: patterns.write_labels(recs, fails), 0, errors)

    # Failures (and a few passing spot checks) go to your review queues; runs you scored human = 0
    # become dev tests; a few passing runs become regression tests.
    progress.step("5/6", "queueing failures and spot checks for your review; your 0s -> dev tests; "
                         "passing runs -> regression tests")
    if review:   # every existing queue gets the `human` 0/1 rubric item, even with no new failures
        _step("setting up review queues' human rubric", datasets.ensure_review_rubrics, {}, errors)
    queued = _step("queueing for review", lambda: datasets.queue_for_review(fails), {}, errors) if fails and review else {}
    progress.say("  failures queued for your review: " + (", ".join(f"{u} {n}" for u, n in queued.items()) or "none"))
    spot = (_step("queueing spot checks", lambda: datasets.queue_spot_checks(recs), {}, errors)
            if review and seed else {})
    progress.say("  passing runs queued as spot checks: " + (", ".join(f"{u} {n}" for u, n in spot.items()) or "none"))
    promoted = _step("adding your reviewed failures as dev tests", datasets.promote_reviewed, {}, errors) if add_tests else {}
    added = promoted.get("added", {})
    progress.say("\n".join("  " + line for line in datasets.describe_promotion(promoted)) if add_tests
                 else "  not adding reviewed failures as tests (--no-tests)")
    seeded = _step("adding passing runs to the regression sets", lambda: datasets.seed_regression(recs), {}, errors) \
        if seed and add_tests else {}
    progress.say("  passing runs added to the regression sets: "
                 + (", ".join(f"{u} {n}" for u, n in seeded.items()) or "none"))

    regression = []
    if run_regression:
        version = version or sgx_version()
        progress.step("6/6", f"regression-set checks of the current agents ({version}), one unit at a time")
        for i, u in enumerate(config.REGRESSION_UNITS, start=1):
            progress.say(f"  [{progress.stamp()}] regression check {i}/{len(config.REGRESSION_UNITS)}: {u}")
            s = regress.run_unit(u, version, config.REGRESSION, set_baseline_if_pass=set_baseline_if_pass)
            regression.append(s)
            progress.say(f"  [{progress.stamp()}] {u}: {s.get('status') or s.get('skipped') or s.get('error')}")

    progress.step("+", "judge calibration: your human scores vs the automated verdicts (free)")
    calibration = _step("calibrating the judge", calibrate.run, {}, errors)   # also writes calibration_cases.xlsx
    progress.step("+", "metric trends: every score so far, with intervals (free)")
    kappa = calibrate.metric_kappa_text(calibration)   # shown beside each metric's trend
    example = calibrate.kappa_example_lines(calibration)   # a worked kappa example under the trends table
    metric_trends = _step("reading metric trends", lambda: trends.run(kappa=kappa, kappa_example=example), {}, errors)   # also writes metric_scores.xlsx
    sets = _step("reading the dev and regression sets", datasets.status, {}, errors)

    unit_results = []
    if run_unit_tests:
        progress.step("+", "unit tests of code-only rules (free, no LLM)")
        unit_results = [_step(f"unit tests {s}", lambda s=s: unit_tests.run_suite(s, out_dir),
                              {"suite": s, "error": "didn't run (see errors)"}, errors)
                        for s in unit_tests.SUITES]

    progress.step("+", "reading your checkpoint decisions, refreshing token_costs.xlsx, writing the report")
    decisions = _step("reading your checkpoint decisions",
                      lambda: records.human_decisions(days=days, thread=thread), [], errors)
    token_tracker.flush()
    run_ids = [token_tracker.RUN_ID] + ([f"eval-{version}"] if regression else [])
    costs_note, cost_lines = _step("refreshing token_costs.xlsx", lambda: _refresh_costs(run_ids, started),
                                   ("", ["(couldn't read the token logs; see errors)"]), errors, waits=())
    links = datasets.links()
    dashboard = {
        "units_collected": len(recs), "failures": len(fails),
        "not_scored": sum(1 for r in recs if r.verdict.get("pass") is None),
        "by_category": {f"{u}/{c}": n for (u, c), n in patterns.counts(fails).most_common()},
        "labelled_in_langsmith": labelled, "queued_for_review": queued,
        "spot_checks_queued": spot, "dev_tests_added_from_your_reviews": added,
        "regression_tests_added_from_passing_runs": seeded, "awaiting_your_review": promoted.get("awaiting", {}),
        **({"reviewed_but_image_gone": len(promoted["lost"])} if promoted.get("lost") else {}),
        "regression": {s["unit"]: s.get("status") or s.get("skipped") or s.get("error") for s in regression},
        "sets": {u: f"dev {s['dev']}, regression {s['regression']}" for u, s in sets.items()},
        # All three conditions (calibrate.gate_readiness): kappa with you, fails trusted, stable.
        "ready_to_gate": sorted(k for k, g in calibration.get("gate", {}).items() if g["ready"]),
        "kappa": {u: (None if a["kappa"] is None else round(a["kappa"], 2))
                  for u, a in calibration.get("agreement", {}).items()},
        "metric_kappa": {k: (None if a["kappa"] is None else round(a["kappa"], 2))
                         for k, a in calibration.get("metric_agreement", {}).items()},
        # Per unit, condition 2 alone: at most 20% of the metric's reviewed fails overruled.
        "fails_trusted": sorted(f"{u} · {m}" for u, per in calibration.get("slices", {}).items()
                                for m, v in per.items() if v["rating"] == "fails trusted"),
        "unit_tests": {s["suite"]: (f"{s['passed']}/{s['tests']} passed" if "tests" in s else s.get("error"))
                       for s in unit_results},
        "token_costs": costs_note,
        **({"errors": errors} if errors else {}),
    }
    report = out_dir / "report.md"
    report.write_text("\n".join(_report(recs, fails, clusters, promoted if add_tests else None, queued, regression,
                                        decisions, dashboard,
                                        thread, days, started, links, unit_results, cost_lines,
                                        spot=spot, seeded=seeded, sets=sets, calibration=calibration,
                                        metric_trends=metric_trends)),
                      encoding="utf-8")
    if thread:
        _step("adding the evaluation's token cost to the workflow run's summary.md",
              lambda: add_cost_to_workflow_summary(thread, cost_lines, report), None, errors, waits=())
    progress.end()
    progress.say(f"[{progress.stamp()}] finished in "
                 f"{progress.duration((datetime.datetime.now() - started).total_seconds())}")
    progress.say("\nToken cost of this evaluation (estimated from list prices):")
    progress.say("\n".join(cost_lines))
    print(f"REPORT: {report}", flush=True)
    return dashboard


def _step(name: str, fn, default, errors: list[str], waits=(15, 60, 120)):
    """Run one step, retrying after a pause when it fails (a new connection
    usually works); after the last try, record the error and return `default`.
    The steps retried here are safe to repeat: tests and review items already
    added are skipped."""
    for attempt in range(len(waits) + 1):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if attempt == len(waits):
                msg = f"{name} failed after {attempt + 1} tries: {e.__class__.__name__}: {str(e)[:300]}"
                print(f"  {msg}")
                errors.append(msg)
                return default
            print(f"  {name} failed ({e.__class__.__name__}); retrying in {waits[attempt]}s...")
            time.sleep(waits[attempt])


_COSTS_SCRIPT = """import json, sys
from app import costs
calls = costs.load_calls()
print(json.dumps({"path": str(costs.write_workbook(calls) or ""),
                  "breakdown": costs.evaluation_breakdown(json.loads(sys.argv[1]), sys.argv[2], calls)}))
"""


def _refresh_costs(run_ids: list[str], since: datetime.datetime) -> tuple[str, list[str]]:
    """Rebuild orchestrator/data/token_costs.xlsx (its Evaluation sheet has this
    loop's judge calls and the regression check's Gemini re-runs), and return
    (where it was written, this loop's cost breakdown as markdown lines). Read
    from the logs, so the regression checks' own processes are counted too."""
    import subprocess
    import sys
    orchestrator = config.WORKFLOW_DIR / "orchestrator"
    proc = subprocess.run([sys.executable, "-c", _COSTS_SCRIPT, json.dumps(run_ids), f"{since:%Y-%m-%d %H:%M:%S}"],
                          cwd=orchestrator, capture_output=True, text=True, encoding="utf-8", timeout=300,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[-300:])
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    note = (f"{out['path']} (sheet Evaluation, Run ID eval-...)" if out["path"]
            else "token_costs.xlsx is open in Excel, not refreshed (python -m app.main costs in orchestrator/)")
    return note, out["breakdown"]


SUMMARY_COST_HEADING = "## Evaluation token usage and estimated cost"


def add_cost_to_workflow_summary(thread: str, cost_lines: list[str], report: pathlib.Path,
                                 finished: datetime.datetime | None = None) -> pathlib.Path | None:
    """Write this loop's token cost (the judge's OpenAI calls and the regression checks' Gemini
    re-runs, `cost_lines` from _refresh_costs) into the workflow run's own summary,
    orchestrator/output/<thread>/summary.md, as its "Evaluation token usage and estimated cost"
    section. The weekly run writes summary.md before its evaluation starts, so this fills it in
    afterwards. `finished` is when the evaluation ended (default: now). Replaces the section if an earlier loop for the thread wrote one; goes just before
    "## Gemini token usage..." (else "## Log", else at the end). Returns the file changed, or None
    when the thread has no summary.md (e.g. a loop over several days, or a `research` run)."""
    path = config.WORKFLOW_DIR / "orchestrator" / "output" / thread / "summary.md"
    if not path.exists():
        return None
    lines = path.read_text(encoding="utf-8").split("\n")
    if SUMMARY_COST_HEADING in lines:   # drop the earlier loop's section, up to the next heading
        start = lines.index(SUMMARY_COST_HEADING)
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        del lines[start:end]
    section = [SUMMARY_COST_HEADING, "",
               f"Evaluation finished {finished or datetime.datetime.now():%Y-%m-%d %H:%M}; report: `{report}`. Estimated from "
               f"list prices (`PRICES_PER_M_TOKENS` in orchestrator/app/config.py): the {config.JUDGE_MODEL} "
               "judge's calls (OpenAI) and the regression checks' re-runs of the agents (Gemini). Every "
               "evaluation: sheet Evaluation of `data/token_costs.xlsx`.", "", *cost_lines, ""]
    at = next((i for i, l in enumerate(lines) if l.startswith("## Gemini token usage")),
              next((i for i, l in enumerate(lines) if l == "## Log"), len(lines)))
    lines[at:at] = section
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def sgx_version() -> str:
    """A version name for the agents' current code: "commit-<hash>", or "current-<date>" without git."""
    import sgx_tracing
    return f"commit-{sgx_tracing._git_commit()}" if sgx_tracing._git_commit() else f"current-{datetime.date.today()}"


# ----------------------------------------------------------------- report

def _mean(xs):
    """The mean of the non-None values in `xs` (None if there are none)."""
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _reason(comment: str) -> str:
    """A not-scored reason without its record-specific detail, so they group:
    "too little in common to tell (p63: 3, p64: 2, p65: 1)" -> "too little in common to tell"."""
    text = re.sub(r"<Future at 0x[0-9a-f]+ state=\w+ raised (\w+)>", r"\1", (comment or "no reason given").strip())
    text = re.sub(r"<[^<>]*>", "", text)   # any other "<... at 0x...>"
    text = re.sub(r"\s*\(.*$", "", text)
    text = re.sub(r"^(\w+): \1\[", r"\1[", text)   # "RetryError: RetryError[..." -> "RetryError[..."
    return text.strip() or "no reason given"


def _report(recs, fails, clusters, promoted, queued, regression, decisions, dashboard, thread, days, started,
            links=None, unit_results=None, cost_lines=None, spot=None, seeded=None, sets=None,
            calibration=None, metric_trends=None) -> list[str]:
    """The report.md lines: summary, LangSmith links, scores by unit, failures by category
    with patterns and examples, your review (queued, spot checks, promoted to dev tests, awaiting,
    lost images), the dev and regression sets, regression-set results, judge calibration, metric
    trends, unit-test results, token cost, your checkpoint decisions. `promoted` is
    datasets.promote_reviewed()'s result, or None with --no-tests; `spot`, `seeded`, `sets`,
    `calibration` and `metric_trends` are the matching steps' results ({} or None when skipped).
    """
    lines = [f"# Evaluation report -- {thread or f'last {days:g} day(s)'}", "",
             f"_Run {started:%Y-%m-%d %H:%M} · LangSmith project `{config.PROJECT}` · judge {config.JUDGE_MODEL} · "
             f"faithfulness minimum {config.FAITHFULNESS_MIN} (every answer)_", "",
             "## Summary", "", "```", json.dumps(dashboard, indent=2), "```", ""]
    lines += _links_section(links or {}, thread)

    lines += ["## Scores by unit", "",
              "Passed is out of the records that could be scored: a record whose main judge should have run "
              "and didn't (timeout, crash, over the image limit) is **not scored**, neither passed nor failed.",
              "", "| Unit | Records | Passed (of scored) | Not scored | Metric means |", "|---|---|---|---|---|"]
    by_unit = defaultdict(list)
    for r in recs:
        by_unit[r.unit].append(r)
    not_scored = []   # (unit, metric, count, records with the metric, Counter of reasons)
    for unit, rs in sorted(by_unit.items()):
        metrics = sorted({m for r in rs for m in r.scores if m != score.HUMAN_KEY})
        parts = []
        for m in metrics:
            vals = [r.scores[m] for r in rs if m in r.scores]
            scored = [s["score"] for s in vals if s["score"] is not None]
            # "(377/391 scored)" when some records couldn't be scored, so a mean never hides its coverage
            cover = f" ({len(scored)}/{len(vals)} scored)" if len(scored) < len(vals) else ""
            if not m.endswith("scorer_error"):   # a crashed scorer has no mean; it's listed under "Not scored"
                parts.append(f"{m.split('.', 1)[1]} {_mean(scored):.2f}{cover}" if scored
                             else f"{m.split('.', 1)[1]} - (0/{len(vals)} scored)")
            if len(scored) < len(vals):
                reasons = Counter(_reason(s["comment"]) for s in vals if s["score"] is None)
                not_scored.append((unit, m, len(vals) - len(scored), len(vals), reasons))
        passed = sum(1 for r in rs if r.verdict.get("pass") is True)
        unscored = [r for r in rs if r.verdict.get("pass") is None]
        scored = len(rs) - len(unscored)
        rate = f"{passed} of {scored} ({passed / scored:.0%})" if scored else "-"
        lines.append(f"| {unit} | {len(rs)} | {rate} | {len(unscored)} | {', '.join(parts)} |")
        if unscored:
            reasons = Counter(_reason(r.verdict.get("reason", "")) for r in unscored)
            not_scored.append((unit, "record (main judge)", len(unscored), len(rs), reasons))
    if not_scored:
        lines += ["", "### Not scored", "",
                  "Records a check couldn't score (no score is not a pass). In LangSmith: filter the project by "
                  f"feedback `<metric>` = `{score.NOT_SCORED}`; the comment is the reason.", ""]
        for unit, m, n, total, reasons in not_scored:
            why = "; ".join(f"{c} {r}" for r, c in reasons.most_common(4))
            lines.append(f"- {unit} · `{m}`: {n} of {total} -- {why}")

    lines += ["", "## Failures by category", ""]
    if not fails:
        lines.append("No failures.")
    for (unit, cat), n in patterns.counts(fails).most_common():
        lines += [f"### {unit} · {cat} ({n})", ""]
        for p in clusters.get((unit, cat), []):
            lines.append(f"- **{p.get('name')}** ({len(p.get('members', []))}): {p.get('description', '')}"
                         + (f" _Fix to try: {p['suggested_fix']}_" if p.get("suggested_fix") else ""))
        unassigned = sum(1 for r in fails if r.unit == unit and patterns.categorize(r) == cat
                         and r.pattern == patterns.UNASSIGNED)
        if unassigned:
            lines.append(f"- _{unassigned} not assigned to a pattern by the clusterer (`eval.pattern` = "
                         f"`{patterns.UNASSIGNED}`)_")
        if clusters.get((unit, cat)):
            lines.append(f"- In LangSmith: filter `{config.PROJECT}` by feedback `eval.pattern` = a name above "
                         f"(or `eval.category` = `{cat}`)" + (f" and metadata `workflow_run_id` = `{thread}`" if thread else ""))
        for ex in patterns.examples(fails, cat, unit, n=2):
            lines += [f"- Example: {ex['label']} (run `{ex['run_id']}`)", f"  - {ex['reasons'][:400]}"]
        lines.append("")

    lines += ["## Your review, dev tests and regression tests", "",
              "Failures and a few passing spot checks go to your review queues. Score a run `human` = 0 "
              "(not acceptable) to make it a dev test, 1 if it's fine; in the Reviewer Note say which check was "
              "wrong. Passing runs are added to the regression sets.", "",
              "- Failures queued for your review in LangSmith (one queue per unit, "
              f"`{config.review_queue('<unit>')}`): {', '.join(f'{u} {n}' for u, n in queued.items()) or 'none'}",
              "- Passing runs queued as spot checks (score them too; a 0 is a failure the judge missed): "
              + (", ".join(f"{u} {n}" for u, n in (spot or {}).items()) or "none")]
    lines += (datasets.describe_promotion(promoted) if promoted is not None
              else ["- Reviewed failures not added as tests (--no-tests)"])
    lines.append("- Passing runs added to the regression sets: "
                 + (", ".join(f"{u} {n}" for u, n in (seeded or {}).items()) or "none"))
    lines.append("")
    if sets:
        lines += ["### The dev and regression sets", "",
                  "Dev: failures you confirmed; run by hand while you change an agent (`python -m evals.regress "
                  "--unit <unit> --set dev --version <name>`), its pass rate should rise. Regression: cases that "
                  "pass; checked below after every weekly run, every test should pass.", "",
                  *datasets.describe_status(sets), ""]
    if regression:
        lines += ["## Regression-set check", "",
                  "PASS: no regression test fails. FAIL: a test that passed before fails now -- a bug in this "
                  "version, except on a set's first check, where it passed only in the production run it was "
                  "added from (see the unit's lines). Flaky tests (pass some repetitions, fail others) are listed "
                  "but don't fail the check.", ""]
        for s in regression:
            lines += regress.describe(s)
        lines.append("")
    if calibration:
        lines += ["## Judge calibration", "",
                  "Your `human` scores vs the code checks and judge on their own. A metric is ready to gate when "
                  "it agrees with you (kappa), its fails are trusted (at most "
                  f"{config.CALIBRATION_MAX_FALSE_FAIL:.0%} of at least {config.CALIBRATION_MIN} reviewed fails "
                  "overruled) and it's stable in the regression checks; see the Ready to gate table. "
                  "Also: `python -m evals.calibrate`.", "",
                  *calibrate.describe(calibration), ""]
    if metric_trends:
        lines += ["## Metric trends", "", *trends.describe(metric_trends), ""]

    if unit_results:
        lines += ["## Unit tests (code-only rules)", ""]
        for s in unit_results:
            lines += unit_tests.describe(s, (links or {}).get("unit_tests", {}).get(s["suite"], ""))
        lines.append("")

    if cost_lines:
        lines += ["## Token cost of this evaluation", "",
                  "Estimated from list prices (`PRICES_PER_M_TOKENS` in orchestrator/app/config.py): the "
                  f"{config.JUDGE_MODEL} judge's calls, and the regression checks' Gemini re-runs of the agents. "
                  "All evaluations: sheet Evaluation of orchestrator/data/token_costs.xlsx.", "", *cost_lines, ""]

    if decisions:
        lines += ["## Your checkpoint decisions", ""]
        for d in decisions:
            o = d.outputs
            summary = "; ".join(f"{k}: {', '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in o.items() if v)
            lines.append(f"- {d.inputs.get('checkpoint')} ({d.workflow_run or d.inputs.get('thread_id', '')}): {summary}")
        lines.append("")
    return lines


def _links_section(links: dict, thread: str | None) -> list[str]:
    """Where everything in this report is in LangSmith."""
    lines = ["## Find it in LangSmith", "",
             "Datasets and the review queues belong to the workspace, not the tracing project, so open them "
             "from these links (or the left sidebar's **Datasets & Experiments** / **Annotation Queues**), "
             "not from the project's own tabs.", ""]
    if links.get("project"):
        lines.append(f"- Traces: [{config.PROJECT}]({links['project']})"
                     + (f" -- filter by metadata `workflow_run_id` = `{thread}`" if thread else ""))
        lines.append("- Judge runs (the claims, facts and verdicts behind each judge score, with tokens and cost): "
                     "tag `eval-judge` in the same project, or click a `judge.*` score's source on a run")
    for unit, url in links.get("datasets", {}).items():
        lines.append(f"- Dev and regression tests for {unit}: [{config.dataset_name(unit)}]({url}) "
                     f"(splits `dev` and `regression`; Experiments tab: the checks)")
    for unit, url in links.get("queues", {}).items():
        lines.append(f"- Failures of {unit} to review: [{config.review_queue(unit)}]({url})")
    if links.get("error"):
        lines.append(f"- (couldn't look up the links: {links['error']})")
    return lines + [""]


def main() -> None:
    """Command line: parse the flags and run the loop (or the --examples drill-down only)."""
    p = argparse.ArgumentParser(description="Run the eval improvement loop (see evals/README.md)")
    p.add_argument("--days", type=float, default=7, help="look back this many days (default 7)")
    p.add_argument("--thread", help="only this workflow run, e.g. weekly-2026-10-19_131735")
    p.add_argument("--units", help=f"comma-separated, from {', '.join(config.UNITS)}")
    p.add_argument("--rescore", action="store_true", help="judge again even records already scored")
    p.add_argument("--no-regress", action="store_true", help="skip the regression check (no Gemini re-runs)")
    p.add_argument("--no-tests", action="store_true",
                   help="don't add tests: neither your 0s (dev) nor passing runs (regression)")
    p.add_argument("--no-seed", action="store_true",
                   help="don't add passing runs to the regression sets or queue spot checks")
    p.add_argument("--promote-reviewed", action="store_true",
                   help="only add the failures you scored human = 0 as dev tests, and show what's "
                        "awaiting review (free: no judge, no Gemini)")
    p.add_argument("--no-review", action="store_true", help="don't add failures to the review queue")
    p.add_argument("--no-unit-tests", action="store_true", help="skip the unit tests of code-only rules")
    p.add_argument("--set-baseline-if-pass", action="store_true",
                   help="a unit whose regression-set check passes becomes its last known good version")
    p.add_argument("--version", help="name for the agents' current version in the regression check")
    p.add_argument("--examples", metavar="CATEGORY", help="only show failures in this category (Phase 4 drill-down)")
    p.add_argument("--unit", help="with --examples: only this unit")
    p.add_argument("--resend-scores", metavar="FOLDER",
                   help="only re-send the scores saved in FOLDER/records.jsonl to the LangSmith runs missing them (free)")
    args = p.parse_args()
    units = tuple(u.strip() for u in args.units.split(",")) if args.units else config.UNITS

    if args.resend_scores:
        score.resend(args.resend_scores)
        return
    if args.promote_reviewed:
        datasets.ensure_review_rubrics()
        print("\n".join(datasets.describe_promotion(datasets.promote_reviewed())))
        return

    if args.examples:
        token_tracker.RUN_ID = "eval-examples"
        recs = records.collect(units, days=args.days, thread=args.thread)
        score.score_all(recs, rescore=args.rescore)
        for ex in patterns.examples(patterns.failures(recs), args.examples, args.unit, n=10):
            print(f"\n=== {ex['unit']} · {ex['label']}  (run {ex['run_id']}, workflow {ex['workflow_run']})")
            print(f"failed: {', '.join(ex['failed'])}\nwhy: {ex['reasons']}\noutput: {ex['output']}")
        return

    import sgx_tracing
    try:
        dashboard = run_improvement_loop(days=args.days, thread=args.thread, units=units, rescore=args.rescore,
                                         run_regression=not args.no_regress, add_tests=not args.no_tests,
                                         review=not args.no_review, version=args.version,
                                         run_unit_tests=not args.no_unit_tests,
                                         set_baseline_if_pass=args.set_baseline_if_pass, seed=not args.no_seed)
    finally:
        sgx_tracing.flush()  # send the judge runs before exiting
    print(json.dumps(dashboard, indent=2))


if __name__ == "__main__":
    main()
