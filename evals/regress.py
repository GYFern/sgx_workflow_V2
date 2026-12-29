"""Phase 6: the dev and regression checks. Run one split of a unit's dataset
through the agent's current code (targets.py), score every output with the
same checks and judge as live traces (x REPETITIONS), and judge the result by
that split's own rule. Each test ends up:

  pass        passed every repetition
  fail        failed every repetition it was scored in
  flaky       passed some repetitions and failed others (usually judge variance)
  not scored  its judge didn't run, or its re-run crashed (e.g. Gemini out of
              credits) -- neither passed nor failed

Regression set (`--set regression`; run after every weekly run): an absolute bar.
  PASS        no test fails (flaky tests are listed, but don't fail the check)
  FAIL        a test fails: something that worked is broken -- investigate it as
              a bug in this version, not as a new dev case
  INCOMPLETE  nothing failed but some tests weren't scored
Its baseline is the last known good version, for "what broke since then".

Dev set (`--set dev`; run by hand while you change an agent): progress.
  IMPROVED / SAME / WORSE   pass rate on the tests the baseline also ran,
                            against the baseline's (a low pass rate is normal)
  FIRST       no baseline yet: this check becomes it
  INCOMPLETE  some tests weren't scored
Dev tests that passed every repetition in the last GRADUATE_AFTER dev checks are
listed as ready to graduate; you move them (`python -m evals.sets graduate`).

    python -m evals.regress --unit summary.answer --set dev --version prompt-v2
    python -m evals.regress --unit summary.answer --set regression --version prompt-v2
    python -m evals.regress --unit summary.answer --set both --version prompt-v2 --set-baseline-if-pass

A split's first fully scored check becomes its baseline. Later baselines change
only with --set-baseline, or with --set-baseline-if-pass when the check is good
(regression: PASS; dev: IMPROVED). Baselines: evals/data/baselines.json; every
check's per-test results: evals/data/history.json; every check is also a
LangSmith experiment on the dataset, viewable side by side.

Each unit runs in its own process (the agent's `app` package must be first
on sys.path); `run_unit()` starts it, `main()` is that process.
"""

import argparse
import datetime
import json
import os
import pathlib
import sys

from . import config


def run_unit(unit: str, version: str, split: str = config.REGRESSION, set_baseline: bool = False,
             set_baseline_if_pass: bool = False) -> dict:
    """Run one unit's check of `split` (config.DEV / config.REGRESSION) in its own process (paid:
    Gemini + judge); returns its summary. `set_baseline` saves it as the split's baseline whatever
    it scores; `set_baseline_if_pass` only if it's good (regression PASS, dev IMPROVED)."""
    out = config.OUTPUT_DIR / "regress" / f"{datetime.datetime.now():%Y-%m-%d_%H%M%S}_{unit}_{split}_{version}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "evals.regress", "--unit", unit, "--set", split, "--version", version,
           "--json", str(out)]
    if set_baseline:
        cmd.append("--set-baseline")
    elif set_baseline_if_pass:
        cmd.append("--set-baseline-if-pass")
    env = {**os.environ, "WORKFLOW_RUN_ID": f"eval-{version}", "PYTHONIOENCODING": "utf-8"}
    # Its output passes through this process, so it reaches the terminal or evals.log
    # and the loop's loop.log; no window when run in the background.
    from . import progress
    code = progress.run_child(cmd, cwd=config.WORKFLOW_DIR, env=env)
    if code != 0 or not out.exists():
        return {"unit": unit, "split": split, "version": version,
                "error": f"{split} check failed to run (exit {code})"}
    data = json.loads(out.read_text(encoding="utf-8"))
    return data[0] if isinstance(data, list) else data

def _evaluator(unit: str, total: int = 0):
    """A LangSmith evaluator: the same code checks + judge as live traces.
    Prints progress over the `total` repetitions it will score."""
    from . import checks, progress, records, score, token_tracker
    judged = progress.Counter(total, f"[{unit}] re-run and judged", extra=token_tracker.summary)

    def evaluate_output(inputs: dict, outputs: dict, reference_outputs: dict, run) -> dict:
        """LangSmith evaluator for one repetition: its scores as feedback results; counts progress.
        `run` is the re-run's LangSmith run: if the agent crashed (run.error, e.g. Gemini out of
        credits), the repetition is not scored instead of scoring its empty output."""
        try:
            if getattr(run, "error", None):
                return _crashed(run.error)
            return _score(inputs, outputs)
        finally:
            judged.tick()

    def _crashed(error: str) -> dict:
        """Feedback for a repetition whose re-run crashed: only "combined" = not_scored, with the
        error's first line as the reason. An empty output would otherwise be scored as a real
        answer (no error, nothing to judge) and could pass."""
        first = next((ln.strip() for ln in str(error).splitlines() if ln.strip()), "unknown error")
        return {"results": [{"key": "combined", "value": score.NOT_SCORED,
                             "comment": f"re-run crashed: {first}"[:1000]}]}

    def _score(inputs: dict, outputs: dict) -> dict:
        """Score one re-run's output with the live checks and judge (input checks left out);
        returns {"results": [{key, score | value, comment}, ...]} including "combined".
        """
        rec = records.from_io(unit, inputs, outputs)
        score.score_record(rec)
        # Input checks (OCR, page label) see only the frozen input, which the re-run never
        # changes: judge the re-run on what it produced.
        for name in checks.INPUT_CHECKS:
            rec.scores.pop(name, None)
        rec.verdict = score.combine(rec)
        results = [{"key": n, "score": s["score"], "comment": (s["comment"] or "")[:1000]}
                   for n, s in rec.scores.items() if s["score"] is not None]
        if rec.verdict["pass"] is None:   # the main judge didn't run: neither passed nor failed
            results.append({"key": "combined", "value": score.NOT_SCORED,
                            "comment": rec.verdict.get("reason", "")[:1000]})
        else:
            results.append({"key": "combined", "score": 1.0 if rec.verdict["pass"] else 0.0,
                            "comment": ", ".join(rec.verdict["failed"])})
        return {"results": results}
    return evaluate_output


def _load_baselines() -> dict:
    """evals/data/baselines.json as {"<dataset>:<split>": baseline}, or {} if it doesn't exist yet."""
    return json.loads(config.BASELINES.read_text(encoding="utf-8")) if config.BASELINES.exists() else {}


def _save_baselines(b: dict) -> None:
    """Write the baselines `b` to evals/data/baselines.json."""
    config.BASELINES.parent.mkdir(parents=True, exist_ok=True)
    config.BASELINES.write_text(json.dumps(b, indent=2), encoding="utf-8")


def _outcome(passes: list) -> str:
    """One test's outcome from its repetitions (True pass, False fail, None not scored):
    "pass", "fail", "flaky" or "not_scored"."""
    if True in passes and False in passes:
        return "flaky"
    if False in passes:
        return "fail"
    if None in passes or not passes:
        return "not_scored"
    return "pass"


def _skip_reason(split: str, name: str) -> str:
    """Why a split has nothing to run yet, and how it gets tests."""
    if split == config.DEV:
        return f"no dev tests yet in {name} (score a failure human = 0 in a review queue to add one)"
    return (f"no regression tests yet in {name} (each weekly evaluation adds passing runs; "
            f"graduated dev tests join too)")


def check(unit: str, version: str, split: str = config.REGRESSION, set_baseline: bool = False,
          set_baseline_if_pass: bool = False) -> dict:
    """Run `unit`'s check of `split` (config.DEV / config.REGRESSION): re-run every test of that
    split with the current code (x REPETITIONS), score each with the live checks and judge, judge
    the result by the split's rule (module docstring) and record it in history.json. Paid (Gemini
    + judge). Saves the split's baseline if it has none, with `set_baseline`, or with
    `set_baseline_if_pass` when the check is good -- never when a test wasn't scored.
    Returns the summary dict describe() reads.
    """
    from langsmith import Client
    from langsmith.evaluation import evaluate

    from . import datasets, judge, score
    from .targets import TARGETS

    client = Client()
    name = config.dataset_name(unit)
    examples = datasets._examples(client, unit, split)
    if not examples:
        return {"unit": unit, "split": split, "version": version, "skipped": _skip_reason(split, name)}

    print(f"[{unit}] {split}: {len(examples)} test(s) x {config.REPETITIONS} repetition(s), version {version}: "
          f"each re-runs the agent (Gemini), then the checks and judge", flush=True)
    # Every test must be judged: an unjudged image would count as passing. The per-loop cap
    # (EVAL_MAX_IMAGES) is for live traces only.
    judge._image_budget["left"] = 10 ** 9
    results = evaluate(TARGETS[unit], data=examples, evaluators=[_evaluator(unit, len(examples) * config.REPETITIONS)],
                       experiment_prefix=f"{name}-{split}-{version}", num_repetitions=config.REPETITIONS,
                       max_concurrency=4, metadata={"version": version, "unit": unit, "split": split,
                                                    "judge": config.JUDGE_MODEL})

    # Faithfulness >= 0.95 (image faithfulness >= 0.9 for images) is part of every repetition's
    # pass; the tests below it in some repetition are listed too.
    from . import calibrate, checks
    info_only = set(checks.INFO_ONLY)   # never fail a run, so never make a test flaky
    hard_metric = HARD_MINIMUM.get(unit, "judge.faithfulness")
    hard_min = config.THRESHOLDS[hard_metric]
    per_example: dict[str, dict] = {}
    for row in results:
        ex_id = str(row["example"].id)
        evals = {r.key: r for r in row["evaluation_results"]["results"]}
        e = per_example.setdefault(ex_id, {"passes": [], "faithfulness": [], "unjudged": [], "failing": [],
                                           "label": _label(unit, row["example"]),
                                           "category": (row["example"].metadata or {}).get("category", "")})
        combined = evals.get("combined")
        if combined is None or combined.value == score.NOT_SCORED:   # no verdict at all is unjudged too
            e["passes"].append(None)
            e["unjudged"].append({"repetition": len(e["passes"]),
                                  "reason": (combined.comment if combined else "") or "no verdict"})
        else:
            e["passes"].append(combined.score == 1.0)
            e["failing"].append({k for k, r in evals.items() if k != "combined" and k not in info_only
                                 and r.score is not None and calibrate._fails(k, r.score)})
        if hard_metric in evals and evals[hard_metric].score is not None:
            e["faithfulness"].append(evals[hard_metric].score)

    outcome = {i: _outcome(e["passes"]) for i, e in per_example.items()}
    by = {k: sorted(i for i, o in outcome.items() if o == k) for k in ("pass", "fail", "flaky", "not_scored")}
    passed, failed, flaky, not_scored = by["pass"], by["fail"], by["flaky"], by["not_scored"]
    scored = [i for i in per_example if i not in not_scored]
    below_min = sorted(i for i, e in per_example.items() if any(f < hard_min for f in e["faithfulness"]))
    try:  # the dataset's comparison view, opened on this experiment
        ds = client.read_dataset(dataset_name=name)
        exp = client.read_project(project_name=results.experiment_name)
        experiment_url = f"{ds.url}/compare?selectedSessions={exp.id}"
    except Exception:  # noqa: BLE001
        experiment_url = ""
    date = datetime.datetime.now().isoformat(timespec="seconds")
    labels = {i: e["label"] for i, e in per_example.items()}
    summary = {"unit": unit, "split": split, "version": version, "dataset": name,
               "experiment": results.experiment_name, "experiment_url": experiment_url, "date": date,
               "tests": len(per_example), "tests_scored": len(scored),
               "pass_rate": round(len(passed) / len(scored), 3) if scored else 0.0,
               "passed": passed, "failed": failed, "flaky": flaky, "not_scored": not_scored,
               "labels": labels, "below_faithfulness_min": below_min,
               "not_scored_detail": [{"test": i, "label": labels[i], "unjudged": per_example[i]["unjudged"]}
                                     for i in not_scored],
               "hard_metric": hard_metric, "hard_min": hard_min,
               # per repetition of a test (each is a run in LangSmith), as its "combined" average counts it
               "runs_passed": sum(e["passes"].count(True) for e in per_example.values()),
               "runs_not_scored": sum(e["passes"].count(None) for e in per_example.values()),
               "runs_total": sum(len(e["passes"]) for e in per_example.values())}
    # Per test, the metrics that failed in some scored repetitions and passed in others: whether a
    # metric is stable enough to gate on (calibrate.gate_readiness) is read from these.
    flips = {i: sorted(set().union(*e["failing"]) - set.intersection(*e["failing"]))
             for i, e in per_example.items() if len(e["failing"]) > 1}
    summary["flaky_metrics"] = {i: m for i, m in flips.items() if m}
    datasets.record_check(unit, split, version, date, outcome, summary["flaky_metrics"])

    key = f"{name}:{split}"
    baselines = _load_baselines()
    base = baselines.get(key)
    summary["first_check"] = not base   # no earlier version of this set to compare with
    if base:
        common = set(base["tests_run"]) & set(scored)   # an unscored test can't be compared
        was_passing = set(base["passed"]) & common
        summary.update(baseline_version=base["version"], common_tests=len(common),
                       baseline_pass_rate=round(len(was_passing) / len(common), 3) if common else 0.0,
                       pass_rate_on_common=round(len(set(passed) & common) / len(common), 3) if common else 0.0,
                       regressed=sorted(was_passing - set(passed)))
    if split == config.REGRESSION:
        summary["status"] = "FAIL" if failed else "INCOMPLETE" if not_scored else "PASS"
        good = summary["status"] == "PASS"
    else:
        if not_scored:
            summary["status"] = "INCOMPLETE"
        elif not base:
            summary["status"] = "FIRST"
        else:
            now, then = summary["pass_rate_on_common"], summary["baseline_pass_rate"]
            summary["status"] = "IMPROVED" if now > then else "WORSE" if now < then else "SAME"
        good = summary["status"] == "IMPROVED"
        summary["ready_to_graduate"] = datasets.ready_to_graduate(unit, list(per_example))
    summary["gate_passed"] = good or summary["status"] in ("SAME", "FIRST")
    summary["recurring_flaky"] = datasets.flaky(unit, split)

    save = set_baseline or not base or (set_baseline_if_pass and good)
    if not_scored and save:
        # A check that wasn't fully scored never becomes the reference.
        summary["baseline_not_saved"] = f"{len(not_scored)} test(s) not scored"
    elif set_baseline_if_pass and not save:
        summary["baseline_kept"] = f"this check is {summary['status']}, not " + (
            "PASS" if split == config.REGRESSION else "IMPROVED")
    elif save:
        baselines[key] = {"version": version, "experiment": summary["experiment"], "date": date,
                          "pass_rate": summary["pass_rate"], "passed": passed, "tests_run": sorted(per_example)}
        _save_baselines(baselines)
        summary["baseline_set"] = True
        summary["first_run"] = not base
    return summary


def _label(unit: str, example) -> str:
    """The test's short description, as the report shows records."""
    from . import records
    try:
        return records.from_io(unit, example.inputs or {}, {}).label()
    except Exception:  # noqa: BLE001
        return str(example.id)


HARD_MINIMUM = {"v3.image": "judge.image_faithfulness"}   # unit -> its hard-minimum metric (default faithfulness)


def _count(n: int, total: int) -> str:
    """"3 of 4 (75%)": counts first, since a percentage of a handful of tests is noisy."""
    return f"{n} of {total} ({n / total:.0%})" if total else f"{n} of 0"


FIRST_FAIL = "  - Failing on re-run (first check of this set, so no earlier version to compare with: these passed in the production run they were added from and failed when re-run on the same inputs by the same version -- run-to-run variation in the agent's output or the judge's score, not a bug from a change; compare the original run with the re-runs in the experiment):"   # describe()'s line for failing tests on a set's first check


def _named(labels: dict, test_id: str) -> str:
    """A test as the report names it: its label and its id, e.g. "ME8U.SI · quant (test `d860f3a2-…`)",
    so the id can be copied straight into `python -m evals.sets demote/graduate --test <id>`.
    `labels` is check()'s {test id: label} for the tests this check ran; a test without one (e.g. a
    recurring-flaky test since demoted) is shown by its id, as no longer in this set."""
    label = labels.get(test_id)
    return f"{label} (test `{test_id}`)" if label else f"test `{test_id}` (no longer in this set)"


def describe(s: dict) -> list:
    """Report lines for one unit's dev or regression check (check()'s summary `s`). Every test it
    names carries its id (_named), for the sets commands."""
    split = s.get("split", config.REGRESSION)
    if "skipped" in s or "error" in s:
        return [f"- **{s['unit']}** ({split}): {s.get('skipped') or s.get('error')}"]
    labels = s.get("labels", {})
    n, n_scored = s["tests"], s.get("tests_scored", s["tests"])
    lines = [f"- **{s['unit']}** {split} set ({s['version']}): **{s['status']}**"]
    lines.append(f"  - Passed every repetition: {_count(len(s['passed']), n_scored)} scored tests"
                 + (f"; failed: {len(s['failed'])}" if s.get("failed") else "")
                 + (f"; flaky: {len(s['flaky'])}" if s.get("flaky") else "")
                 + (f"; not scored: {len(s['not_scored'])} of {n}" if s.get("not_scored") else ""))
    if "baseline_version" in s:
        what = "last known good" if split == config.REGRESSION else "baseline"
        lines.append(f"  - Against the {what} ({s['baseline_version']}), on the {s['common_tests']} tests both ran: "
                     f"{s['pass_rate_on_common']:.0%} now vs {s['baseline_pass_rate']:.0%} then")
    if split == config.REGRESSION and s.get("failed"):
        lines.append(FIRST_FAIL if s.get("first_check") else
                     "  - Failing now (a bug in this version: these passed in the last known good version, or passed "
                     "when added since):")
        lines += [f"    - {_named(labels, i)}" for i in s["failed"]]
        lines.append(f"    - A test that turns out to be a bad case (you'd score its original answer 0): "
                     f"`python -m evals.sets demote --unit {s['unit']} --test <id>`")
    if split == config.DEV and s.get("regressed"):
        lines.append(f"  - Passed in the baseline, not now: {len(s['regressed'])} -- "
                     + "; ".join(_named(labels, i) for i in s["regressed"][:5]))
    if s.get("flaky"):
        lines.append("  - Flaky (passed some repetitions, failed others; not counted as a failure): "
                     + "; ".join(_named(labels, i) for i in s["flaky"][:5]))
    if s.get("flaky_metrics"):
        by_metric: dict[str, int] = {}
        for metrics in s["flaky_metrics"].values():
            for m in metrics:
                by_metric[m] = by_metric.get(m, 0) + 1
        lines.append("  - Metrics that flipped between repetitions of the same test (whether each is stable "
                     "enough to gate on: calibration's Ready to gate table): "
                     + ", ".join(f"{m} on {n} test{'' if n == 1 else 's'}" for m, n in sorted(by_metric.items())))
    if s.get("recurring_flaky"):
        lines.append(f"  - Flaky in 2 or more of the last 5 checks: {len(s['recurring_flaky'])} test(s) -- likely judge "
                     "variance; look at the judge's reasons on them: "
                     + "; ".join(_named(labels, i) for i in list(s["recurring_flaky"])[:5]))
    for t in s.get("not_scored_detail", []):
        reps = " and ".join(str(u["repetition"]) for u in t["unjudged"])
        lines.append(f"  - Not scored: {_named(labels, t['test'])}, repetition {reps} "
                     f"({t['unjudged'][0]['reason'][:150]}); re-run the check")
    below = s.get("below_faithfulness_min") or []
    if below:
        metric = s.get("hard_metric", "judge.faithfulness").split(".", 1)[1].replace("_", " ")
        lines.append(f"  - Below {metric} {s.get('hard_min')} in at least one repetition: {len(below)} of {n} tests")
    if s.get("ready_to_graduate"):
        lines.append(f"  - Ready to graduate to the regression set: {len(s['ready_to_graduate'])} test(s) "
                     f"(`python -m evals.sets graduate --unit {s['unit']}`, or `--test <id>` for some): "
                     + "; ".join(_named(labels, i) for i in s["ready_to_graduate"]))
    if s.get("baseline_not_saved"):
        lines.append(f"  - NOT saved as the baseline: {s['baseline_not_saved']}; re-run once every test is scored")
    if s.get("baseline_kept"):
        lines.append(f"  - baseline kept ({s.get('baseline_version', '')}): {s['baseline_kept']}")
    if s.get("baseline_set"):
        failing = len(s.get("failed") or [])
        if split == config.REGRESSION and s.get("first_run") and failing:
            # The first check is always saved, PASS or not: it's the reference later checks compare with.
            lines.append(f"  - saved as the first reference version (first check of this set; it includes "
                         f"{failing} failing test(s), so it isn't a known good version)")
        else:
            lines.append("  - saved as the new " + ("last known good version" if split == config.REGRESSION else "baseline")
                         + (" (first check of this set)" if s.get("first_run") else ""))
    lines.append(f"  - LangSmith experiment: `{s['experiment']}`"
                 + (f" -- [open]({s['experiment_url']})" if s.get("experiment_url") else ""))
    return lines


def main() -> None:
    """Command line: run one unit's dev and/or regression check in this process and print its report lines."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--unit", required=True, choices=sorted(config.REGRESSION_UNITS))
    p.add_argument("--set", required=True, choices=[*config.SPLITS, "both"], dest="split",
                   help="dev (your confirmed failures; progress), regression (cases that pass; must all pass), "
                        "or both (dev first)")
    p.add_argument("--version", required=True, help="a name for the code/prompt version under test, e.g. prompt-v2")
    p.add_argument("--set-baseline", action="store_true", help="save this check as the set's baseline")
    p.add_argument("--set-baseline-if-pass", action="store_true",
                   help="save it as the baseline only if it's good (regression PASS, dev IMPROVED)")
    p.add_argument("--json", help="write the summary here (used by evals.loop)")
    args = p.parse_args()

    # The agent's `app` package must be importable as `app`.
    sys.path.insert(0, str(config.REGRESSION_UNITS[args.unit]))
    splits = list(config.SPLITS) if args.split == "both" else [args.split]
    summaries = []
    for split in splits:
        summary = check(args.unit, args.version, split, args.set_baseline, args.set_baseline_if_pass)
        print("\n".join(describe(summary)), flush=True)
        summaries.append(summary)
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(summaries if len(summaries) > 1 else summaries[0], indent=2),
                                           encoding="utf-8")


if __name__ == "__main__":
    main()
