"""Phase 5: failures go to your review queues; the ones you confirm become
development tests; passing runs seed the regression tests. One LangSmith
dataset per unit ("sgx-workflow-v2-summary.answer", ...), with two splits:

  dev         failures you confirmed (human = 0). The capability set: what the
              agent can't do yet. Its pass rate should rise as you fix things.
  regression  cases the agent handles: dev tests that graduated (passed
              GRADUATE_AFTER dev checks in a row, moved by you with
              `python -m evals.sets graduate`) plus a few passing production runs
              added each weekly evaluation (seed_regression). Every test should pass.

Every failure is added to its unit's annotation queue, with a few passing runs
as spot checks (so the judge's false passes can be measured, calibrate.py). A
run you score with feedback key "human" = 0 (not acceptable) -- in a queue or
on the trace -- becomes a dev test the next time the loop runs (or
`--promote-reviewed`); a run you score 1 never does. Reviews you give in V1's
project (config.REVIEWS_FROM) count too.

Each test freezes the unit's INPUTS exactly as traced -- the chunks a
summary was written from, the evidence an analyst call was given, the OCR
text of a page, the image itself -- so it stays the same test even after
bundles are rebuilt. The "expected behaviour" is what the unit must achieve
on those inputs: passing every check, with faithfulness >= 0.95 (no reference
answers yet; a `golden` field is reserved for references you add later).
Your human score also decides the live record's verdict (score.py).

history.json keeps every dev/regression check's per-test results, for
graduation and flaky-test tracking (record_check, ready_to_graduate, flaky).

Your reviewer note -- what you write in a review queue's "Reviewer Note" box,
which LangSmith saves as feedback "note" on the run -- is copied into each
test's metadata as `review_note`, so it shows in the dataset's Examples tab.
LangSmith's own "Add to dataset" copies only inputs and outputs, so
sync_review_notes() also backfills tests added that way.
"""

import datetime
import json
import random

from . import config, smithdb
from .checks import INPUT_CHECKS
from .patterns import category_of

HUMAN_KEY = "human"   # same feedback key as score.HUMAN_KEY (not imported: score imports the judge)
NOTE_KEY = "note"     # the feedback key LangSmith gives a review queue's "Reviewer Note"


def _client():
    """A LangSmith client (imported here so the module loads without langsmith)."""
    from langsmith import Client
    return Client()


def _dataset(client, unit: str):
    """`unit`'s test dataset in LangSmith (splits dev and regression), created (with a description)
    if it doesn't exist."""
    name = config.dataset_name(unit)
    if client.has_dataset(dataset_name=name):
        return client.read_dataset(dataset_name=name)
    return client.create_dataset(dataset_name=name, description=(
        f"Tests for {unit}, frozen inputs (evals/datasets.py). Split dev: failures you confirmed "
        f"(pass rate should rise). Split regression: cases that pass (all should pass). "
        f"Expected: every check passes and faithfulness >= {config.FAITHFULNESS_MIN}."))


def expected(unit: str) -> dict:
    """The reference outputs stored with each of `unit`'s tests: what a passing re-run must meet."""
    if unit == "v3.image":
        return {"all_checks_pass": True,
                "image_faithfulness_min": config.THRESHOLDS["judge.image_faithfulness"]}
    return {"all_checks_pass": True, "faithfulness_min": config.FAITHFULNESS_MIN,
            **({"citations_resolve": True} if unit == "summary.answer" else {})}


def _frozen_inputs(r) -> dict | None:
    """The test's inputs. An image test also freezes the image itself (from
    V3's OCR cache), so it stays the same test if the cache is rebuilt or
    deleted; None if the image is already gone."""
    if r.unit != "v3.image":
        return r.inputs
    from . import records
    image = records.image_view(r)["image_b64"]
    return {**r.inputs, "image_b64": image} if image else None


def _human_scores(client) -> dict[str, tuple[float, str]]:
    """Your latest "human" score on every run, wherever you gave it (a review queue or the
    trace): {run_id: (score 0-1, "YYYY-MM-DD" it was given)}. Read from the feedback itself,
    not the queues, so a review LangSmith has since moved out of a queue still counts."""
    latest: dict[str, tuple[float, datetime.datetime]] = {}
    for fb in client.list_feedback(feedback_key=[HUMAN_KEY]):
        if fb.score is None or fb.run_id is None:
            continue
        rid, when = str(fb.run_id), fb.modified_at or fb.created_at
        if rid not in latest or (when and latest[rid][1] and when > latest[rid][1]):
            latest[rid] = (float(fb.score), when)
    return {rid: (s, when.date().isoformat() if when else "") for rid, (s, when) in latest.items()}


def _notes(client, run_ids) -> dict[str, str]:
    """Your latest reviewer note on each of `run_ids` (feedback "note", its text in the comment):
    {run_id: note}. Runs without one are left out."""
    latest: dict[str, tuple[str, datetime.datetime | None]] = {}
    for fb in smithdb.feedback(client, run_ids, keys=[NOTE_KEY]):
        text = (fb.comment or "").strip()
        if not text or fb.run_id is None:
            continue
        rid, when = str(fb.run_id), fb.modified_at or fb.created_at
        if rid not in latest or (when and latest[rid][1] and when > latest[rid][1]):
            latest[rid] = (text, when)
    return {rid: text for rid, (text, _) in latest.items()}


def _example_run(ex) -> str | None:
    """The run a test came from: in metadata for the loop's tests, on the example itself for
    tests added with LangSmith's "Add to dataset"."""
    rid = (ex.metadata or {}).get("source_run_id") or getattr(ex, "source_run_id", None)
    return str(rid) if rid else None


def sync_review_notes(client=None) -> dict[str, int]:
    """Copy your reviewer note on each test's source run into the test's metadata (`review_note`),
    for every regression dataset, so it shows in the Examples tab. Updates only tests whose note is
    missing or has changed; a test whose run has no note is left alone. Network only (LangSmith).
    Returns {unit: number of tests updated}."""
    client = client or _client()
    updated: dict[str, int] = {}
    for unit in config.REGRESSION_UNITS:
        name = config.dataset_name(unit)
        if not client.has_dataset(dataset_name=name):
            continue
        examples = list(client.list_examples(dataset_name=name))
        notes = _notes(client, {_example_run(ex) for ex in examples})
        for ex in examples:
            note = notes.get(_example_run(ex) or "")
            meta = dict(ex.metadata or {})
            if note and meta.get("review_note") != note:
                meta["review_note"] = note
                client.update_example(example_id=ex.id, metadata=meta)
                updated[unit] = updated.get(unit, 0) + 1
    return updated


def _source_runs(client, dataset_id) -> set[str]:
    """The run ids the dataset's tests came from: the loop's tests record theirs in metadata
    (`source_run_id`); tests you add with LangSmith's "Add to dataset" carry it on the example
    itself. Used so a run already in the dataset, either way, isn't added twice."""
    out = set()
    for ex in client.list_examples(dataset_id=dataset_id):
        rid = _example_run(ex)
        if rid:
            out.add(rid)
    return out


def _records_for(client, run_ids, units=config.REGRESSION_UNITS) -> list:
    """Records (records.Record) for the LangSmith runs `run_ids` of `units` (default: the
    regression units), looked up in this project and the config.REVIEWS_FROM projects (V1's),
    with their automated scores loaded from LangSmith (not your human score)."""
    from . import records, score
    recs, found = [], set()
    ids = list(dict.fromkeys(str(i) for i in run_ids))
    for project in (config.PROJECT, *config.REVIEWS_FROM):
        todo = [i for i in ids if i not in found]
        if not todo or not client.has_project(project):
            continue
        for run in smithdb.query_runs(client, project, ids=todo):   # since config.HISTORY_SINCE
            found.add(str(run.id))
            if run.name in units:
                recs.append(records._record(run, run.name))
    score._load_existing(client, recs)
    return recs


def _example(unit: str, r, inputs: dict, split: str, source: str, failed: list[str], **meta) -> dict:
    """One dataset example for record `r` in `split` (config.DEV / config.REGRESSION): its frozen
    `inputs`, the expected behaviour and its original output, and metadata saying where it came
    from (`source`: "production_failure", "production_pass", "v1_import") and which `report`."""
    return {"inputs": inputs, "split": split,
            "outputs": {"expected": expected(unit), "golden": None, "original_output": r.outputs},
            "metadata": {"source": source, "report": r.report,
                         "category": (category_of(failed) if failed else
                                      "human_flagged" if source == "production_failure" else "passing"),
                         "failed": failed, "source_run_id": r.run_id, "ticker": r.ticker,
                         "workflow_run": r.workflow_run, "added": datetime.date.today().isoformat(), **meta}}


def _automated_failures(rec) -> list[str]:
    """The metrics the code checks and judge failed `rec` on, ignoring input checks (OCR, page
    label: a re-run can't change them) and your own score. Empty if they passed it."""
    from . import score
    verdict = score.combine(rec)   # rec.scores holds no human score here
    return [m for m in (verdict.get("failed") or []) if m not in INPUT_CHECKS]


def promote_reviewed(client=None) -> dict:
    """Add every run you scored human = 0 to its unit's dev split, if it isn't in the dataset
    yet (either split); also count what's still awaiting your review. Runs from this project and
    config.REVIEWS_FROM (V1's) count. A v3.image failure whose image is no longer in V3's OCR
    cache can't be frozen, so it's listed under "lost" instead.
    New tests carry your reviewer note (`review_note`); afterwards every test's note is synced
    (sync_review_notes), which also covers tests you added through LangSmith's UI.
    Network only (LangSmith; reads V3's OCR cache for images): no judge, no Gemini.
    Returns {"added": {unit: n}, "lost": [{unit, label, run_id, reviewed}],
             "awaiting": {unit: n}, "awaiting_lost": [{unit, label, run_id}],
             "notes": {unit: tests whose note was copied or updated}}."""
    client = client or _client()
    human = _human_scores(client)
    rejected = [rid for rid, (s, _) in human.items() if s < 0.5]
    added: dict[str, int] = {}
    lost: list[dict] = []
    by_unit: dict[str, list] = {}
    for r in _records_for(client, rejected):
        by_unit.setdefault(r.unit, []).append(r)
    notes = _notes(client, rejected)
    for unit, recs in by_unit.items():
        ds = _dataset(client, unit)
        existing = _source_runs(client, ds.id)
        examples = []
        for r in recs:
            if r.run_id in existing:
                continue
            inputs = _frozen_inputs(r)
            if inputs is None:
                lost.append({"unit": unit, "label": r.label(), "run_id": r.run_id, "reviewed": human[r.run_id][1]})
                continue
            examples.append(_example(unit, r, inputs, config.DEV, "production_failure", _automated_failures(r),
                                     reviewed=human[r.run_id][1],
                                     **({"review_note": notes[r.run_id]} if r.run_id in notes else {})))
        if examples:
            client.create_examples(dataset_id=ds.id, examples=examples)
            added[unit] = len(examples)
    awaiting, awaiting_lost = _awaiting_review(client, human)
    return {"added": added, "lost": lost, "awaiting": awaiting, "awaiting_lost": awaiting_lost,
            "notes": sync_review_notes(client)}


def _awaiting_review(client, human: dict) -> tuple[dict, list]:
    """Runs in each unit's review queue -- this project's and V1's (config.REVIEWS_FROM) -- that
    you haven't scored yet: ({unit: n}, and the v3.image ones whose image has already gone from
    V3's OCR cache, so they could no longer become tests: [{unit, label, run_id}]). V1's queues
    are counted as "<unit> (<project> queue)". Reads the OCR cache for queued images."""
    from . import records
    counts: dict[str, int] = {}
    gone: list[dict] = []
    for project, unit in ((p, u) for p in (config.PROJECT, *config.REVIEWS_FROM) for u in config.UNITS):
        queues = list(client.list_annotation_queues(name=config.review_queue(unit, project)))
        if not queues:
            continue
        waiting = [run for run in smithdb.queue_runs(client, queues[0].id) if str(run.id) not in human]
        if waiting:
            counts[unit if project == config.PROJECT else f"{unit} ({project} queue)"] = len(waiting)
        if unit == "v3.image":
            for run in waiting:
                rec = records._record(run, unit)
                if not records.image_view(rec)["image_b64"]:
                    gone.append({"unit": unit, "label": rec.label(), "run_id": rec.run_id})
    return counts, gone


def describe_promotion(p: dict) -> list[str]:
    """Report lines for promote_reviewed()'s result `p`: tests added from your reviews, reviewed
    failures that couldn't become tests, and what's still awaiting your review."""
    if not p:
        return ["- (your reviews weren't read; see errors)"]
    lines = [f"- New dev tests from your reviews (scored `human` = 0): "
             f"{', '.join(f'{u} {n}' for u, n in p['added'].items()) or 'none'}"]
    if p.get("notes"):
        lines.append("- Reviewer notes copied into tests' metadata (`review_note`): "
                     + ", ".join(f"{u} {n}" for u, n in p["notes"].items()))
    if p["lost"]:
        lines.append("- Reviewed but can't become tests (image no longer in V3's OCR cache, rebuilt since the "
                     "failure). To keep one, re-run V3's OCR for that report, then `--promote-reviewed`:")
        lines += [f"  - {x['unit']} · {x['label']} (run `{x['run_id']}`, you scored 0 on {x['reviewed']})"
                  for x in p["lost"]]
    lines.append("- Awaiting your review (in the queues, no `human` score yet): "
                 + (", ".join(f"{u} {n}" for u, n in p["awaiting"].items()) or "none"))
    if p["awaiting_lost"]:
        lines.append(f"  - {len(p['awaiting_lost'])} of the v3.image ones can no longer become tests "
                     "(image gone from V3's OCR cache):")
        lines += [f"    - {x['label']} (run `{x['run_id']}`)" for x in p["awaiting_lost"]]
    return lines


# ------------------------------------------------- dev and regression sets

def _examples(client, unit: str, split: str | None = None) -> list:
    """`unit`'s tests in `split` (config.DEV / config.REGRESSION; None = both); [] if no dataset yet."""
    name = config.dataset_name(unit)
    if not client.has_dataset(dataset_name=name):
        return []
    return list(client.list_examples(dataset_name=name, **({"splits": [split]} if split else {})))


def _split_of(ex) -> str:
    """The split (config.DEV / config.REGRESSION) an example is in; "" if none."""
    sp = (ex.metadata or {}).get("dataset_split") or []
    sp = [sp] if isinstance(sp, str) else sp
    return next((x for x in sp if x in config.SPLITS), "")


def _automatic_pass(rec) -> bool:
    """Whether `rec` passed on its code checks and judge alone (ignoring any human score), with
    its main judge actually having judged something -- a candidate regression test or spot check."""
    import dataclasses
    from . import score
    bare = dataclasses.replace(rec, scores={k: v for k, v in rec.scores.items() if k != score.HUMAN_KEY})
    if score.combine(bare).get("pass") is not True:
        return False
    main = score.MAIN_JUDGE.get(rec.unit)
    return not main or (rec.scores.get(main) or {}).get("score") is not None


def _spread(recs: list, n: int, avoid_reports: set, seed: str) -> list:
    """Up to `n` of `recs`, one per report as far as possible, preferring reports not in
    `avoid_reports` (so the set covers different reports); random but repeatable for `seed`."""
    rng = random.Random(seed)
    pool = recs[:]
    rng.shuffle(pool)
    pool.sort(key=lambda r: r.report in avoid_reports)   # new reports first (stable: keeps the shuffle)
    picked, used = [], set()
    for r in pool:
        if len(picked) < n and r.report not in used:
            picked.append(r)
            used.add(r.report)
    for r in pool:   # fewer reports than n: fill up with more from the same reports
        if len(picked) < n and r not in picked:
            picked.append(r)
    return picked


def seed_regression(recs, client=None, per_unit: int = config.SEED_PER_RUN) -> dict:
    """Add up to `per_unit` passing runs per regression unit to its regression split, so the set
    reflects ordinary reports and not only former failures. Picks runs that passed their code
    checks and judge (and you didn't score 0), spread over reports the set doesn't have yet,
    and stops at config.REGRESSION_MAX tests per unit. Network only (LangSmith; V3's OCR cache
    for images). Returns {unit: tests added}."""
    client = client or _client()
    added: dict[str, int] = {}
    for unit in config.REGRESSION_UNITS:
        cands = [r for r in recs if r.unit == unit and r.run_id and _automatic_pass(r)
                 and (r.scores.get(HUMAN_KEY) or {}).get("score", 1) >= 0.5]
        if not cands or per_unit <= 0:
            continue
        current = _examples(client, unit)
        room = config.REGRESSION_MAX - sum(1 for ex in current if _split_of(ex) == config.REGRESSION)
        have_runs = {_example_run(ex) for ex in current}
        have_reports = {(ex.metadata or {}).get("report") for ex in current if _split_of(ex) == config.REGRESSION}
        cands = [r for r in cands if r.run_id not in have_runs]
        examples = []
        for r in _spread(cands, min(per_unit, max(room, 0)), have_reports, seed=f"{unit}{len(current)}"):
            inputs = _frozen_inputs(r)
            if inputs is not None:
                examples.append(_example(unit, r, inputs, config.REGRESSION, "production_pass", []))
        if examples:
            client.create_examples(dataset_id=_dataset(client, unit).id, examples=examples)
            added[unit] = len(examples)
    return added


def queue_spot_checks(recs, client=None, per_unit: int = config.SPOT_CHECKS) -> dict:
    """Put up to `per_unit` passing runs per judged unit in its review queue, spread over reports,
    so your scores on them show how often the judge passes something you'd fail (calibrate.py).
    Runs you already scored are skipped. Network only. Returns {unit: queued}."""
    client = client or _client()
    from . import score
    out: dict[str, int] = {}
    for unit in score.MAIN_JUDGE:
        cands = [r for r in recs if r.unit == unit and r.run_id and HUMAN_KEY not in r.scores and _automatic_pass(r)]
        picked = _spread(cands, per_unit, set(), seed=f"spot{unit}{len(recs)}") if per_unit > 0 else []
        if picked and (n := _add_to_queue(client, unit, picked)):
            out[unit] = n
    return out


def import_project(source: str, client=None) -> dict:
    """One-off: copy every test of another project's datasets (V1's "sgx-workflow-dev-<unit>")
    into this project's dev split, keeping inputs, outputs and metadata (source "v1_import",
    plus `imported_from`). Tests whose source run is already here are skipped, so it's safe to
    run again. Network only (LangSmith). Returns {unit: tests copied}."""
    client = client or _client()
    out: dict[str, int] = {}
    for unit in config.REGRESSION_UNITS:
        name = f"{source}-{unit}"
        if not client.has_dataset(dataset_name=name):
            continue
        ds = _dataset(client, unit)
        have = _source_runs(client, ds.id)
        examples = []
        for ex in client.list_examples(dataset_name=name):
            rid = _example_run(ex)
            if rid and rid in have:
                continue
            meta = {k: v for k, v in (ex.metadata or {}).items() if k != "dataset_split"}
            inputs = ex.inputs or {}
            examples.append({"inputs": inputs, "outputs": ex.outputs, "split": config.DEV,
                             "metadata": {**meta, "source": meta.get("source", "v1_import"), "imported_from": name,
                                          **({"source_run_id": rid} if rid else {}),
                                          "report": meta.get("report") or inputs.get("report")
                                          or meta.get("ticker") or inputs.get("ticker", "")}})
        if examples:
            client.create_examples(dataset_id=ds.id, examples=examples)
            out[unit] = len(examples)
    return out


def _history() -> dict:
    """evals/data/history.json: {"<dataset>:<split>": [{version, date, results: {test id:
    "pass" | "fail" | "flaky" | "not_scored"}, flaky_metrics: {test id: [metrics]}}, ...]}, oldest
    first; {} if none yet. flaky_metrics is in checks from 2026-12-23 on."""
    return json.loads(config.HISTORY.read_text(encoding="utf-8")) if config.HISTORY.exists() else {}


def record_check(unit: str, split: str, version: str, date: str, results: dict,
                 flaky_metrics: dict | None = None) -> None:
    """Append one dev/regression check's per-test `results` ({test id: "pass" | "fail" |
    "flaky" | "not_scored"}) to evals/data/history.json (written). `flaky_metrics`: {test id:
    [metrics that failed in some repetitions and passed in others]}, only tests with any; stored
    (even empty) so flaky_metrics() can tell a stable check from one that didn't record it."""
    h = _history()
    entry = {"version": version, "date": date, "results": results}
    if flaky_metrics is not None:
        entry["flaky_metrics"] = flaky_metrics
    h.setdefault(f"{config.dataset_name(unit)}:{split}", []).append(entry)
    config.HISTORY.parent.mkdir(parents=True, exist_ok=True)
    config.HISTORY.write_text(json.dumps(h, indent=1), encoding="utf-8")


def ready_to_graduate(unit: str, test_ids=None) -> list:
    """Dev tests of `unit` that passed every repetition in each of the last config.GRADUATE_AFTER
    dev checks they were scored in (from history.json); limited to `test_ids` if given."""
    checks = _history().get(f"{config.dataset_name(unit)}:{config.DEV}", [])
    ids = set(test_ids) if test_ids is not None else {t for c in checks for t in c["results"]}
    ready = []
    for t in ids:
        runs = [c["results"][t] for c in checks if c["results"].get(t, "not_scored") != "not_scored"]
        if len(runs) >= config.GRADUATE_AFTER and all(x == "pass" for x in runs[-config.GRADUATE_AFTER:]):
            ready.append(t)
    return sorted(ready)


def flaky(unit: str, split: str, last: int = 5) -> dict:
    """Tests of `unit`'s `split` that were flaky (passed some repetitions, failed others) in 2 or
    more of the last `last` checks: {test id: times flaky}. Usually judge variance, not the agent."""
    checks = _history().get(f"{config.dataset_name(unit)}:{split}", [])[-last:]
    counts: dict[str, int] = {}
    for c in checks:
        for t, x in c["results"].items():
            if x == "flaky":
                counts[t] = counts.get(t, 0) + 1
    return {t: n for t, n in counts.items() if n >= 2}


def flaky_metrics(unit: str, split: str = config.REGRESSION, last: int = 5) -> dict:
    """How stable each metric of `unit` is in the last `last` checks of `split` that recorded it (checks
    from 2026-12-23; older ones only have the test's outcome): {"checks": how many of those checks
    recorded it, "recurring": {metric: {test id: times}}}, where a metric is listed when it flipped
    (failed in some repetitions, passed in others) on the same test in 2 or more of them. Read by
    calibrate.gate_readiness()."""
    checks = [c for c in _history().get(f"{config.dataset_name(unit)}:{split}", []) if "flaky_metrics" in c][-last:]
    counts: dict[str, dict[str, int]] = {}
    for c in checks:
        for t, metrics in c["flaky_metrics"].items():
            for m in metrics:
                counts.setdefault(m, {})[t] = counts.setdefault(m, {}).get(t, 0) + 1
    recurring = {m: {t: n for t, n in per.items() if n >= 2} for m, per in counts.items()}
    return {"checks": len(checks), "recurring": {m: per for m, per in recurring.items() if per}}


def move(unit: str, test_ids, to: str, client=None) -> list:
    """Move `unit`'s tests `test_ids` to split `to` (config.DEV / config.REGRESSION), noting the date
    in metadata (`graduated` or `demoted`). A metadata change in LangSmith; nothing re-runs.
    Returns the ids moved (ids not in the dataset, or already there, are skipped)."""
    client = client or _client()
    wanted = {str(t) for t in test_ids}
    moved = []
    for ex in _examples(client, unit):
        if str(ex.id) in wanted and _split_of(ex) != to:
            meta = {k: v for k, v in (ex.metadata or {}).items() if k != "dataset_split"}
            meta["graduated" if to == config.REGRESSION else "demoted"] = datetime.date.today().isoformat()
            client.update_example(example_id=ex.id, split=to, metadata=meta)
            moved.append(str(ex.id))
    return moved


def graduate(unit: str, test_ids=None, client=None) -> list:
    """Move `unit`'s dev tests that are ready (ready_to_graduate; only `test_ids` if given) to the
    regression split. Your decision: the loop only lists them. Returns the ids moved."""
    client = client or _client()
    only = {str(x) for x in test_ids} if test_ids is not None else None
    dev = [str(ex.id) for ex in _examples(client, unit, config.DEV) if only is None or str(ex.id) in only]
    return move(unit, ready_to_graduate(unit, dev), config.REGRESSION, client)


def status(client=None) -> dict:
    """Each regression unit's sets: {unit: {"dev": n, "regression": n, "ready_to_graduate": [ids],
    "flaky": {split: {id: times}}, "sources": {source: n}}}. Network only (LangSmith)."""
    client = client or _client()
    out = {}
    for unit in config.REGRESSION_UNITS:
        exs = _examples(client, unit)
        dev_ids = [str(ex.id) for ex in exs if _split_of(ex) == config.DEV]
        sources: dict[str, int] = {}
        for ex in exs:
            src = (ex.metadata or {}).get("source", "unknown")
            sources[src] = sources.get(src, 0) + 1
        out[unit] = {config.DEV: len(dev_ids),
                     config.REGRESSION: sum(1 for ex in exs if _split_of(ex) == config.REGRESSION),
                     "ready_to_graduate": ready_to_graduate(unit, dev_ids),
                     "flaky": {sp: f for sp in config.SPLITS if (f := flaky(unit, sp))}, "sources": sources}
    return out


def describe_status(st: dict) -> list:
    """Report lines for status()'s result: each unit's dev and regression sizes, graduations due, flaky tests."""
    lines = ["| Unit | Dev tests | Regression tests | Ready to graduate | Flaky (2 or more of last 5 checks) |",
             "|---|---|---|---|---|"]
    for unit, s in st.items():
        fl = ", ".join(f"{sp} {len(f)}" for sp, f in s["flaky"].items()) or "-"
        lines.append(f"| {unit} | {s[config.DEV]} | {s[config.REGRESSION]} | "
                     f"{len(s['ready_to_graduate']) or '-'} | {fl} |")
    due = [u for u, s in st.items() if s["ready_to_graduate"]]
    if due:
        lines += ["", f"Ready to graduate (passed every repetition in the last {config.GRADUATE_AFTER} dev "
                  "checks): " + "; ".join(f"`python -m evals.sets graduate --unit {u}`" for u in due)]
    return lines


def links(client=None) -> dict:
    """Direct LangSmith links for the report: the tracing project, each unit's
    dataset (splits dev and regression; its Experiments tab holds the checks) and
    the review queue. Datasets and queues belong to the workspace, so the
    project's own "Datasets & Experiments" tab doesn't list them."""
    client = client or _client()
    out: dict = {"datasets": {}}
    try:
        out["project"] = client.read_project(project_name=config.PROJECT).url
        for unit in config.REGRESSION_UNITS:
            name = config.dataset_name(unit)
            if client.has_dataset(dataset_name=name):
                out["datasets"][unit] = client.read_dataset(dataset_name=name).url
        from .unit_tests import SUITES
        out["unit_tests"] = {s: client.read_dataset(dataset_name=f"{config.PROJECT}-{s}").url for s in SUITES
                             if client.has_dataset(dataset_name=f"{config.PROJECT}-{s}")}
        out["queues"] = {}
        for unit in config.UNITS:
            queues = list(client.list_annotation_queues(name=config.review_queue(unit)))
            if queues:
                out["queues"][unit] = f"{client._host_url}/o/{queues[0].tenant_id}/annotation-queues/{queues[0].id}"
    except Exception as e:  # noqa: BLE001 -- links are a convenience; the report still gets written
        out["error"] = f"{e.__class__.__name__}: {e}"
    return out


HUMAN_RUBRIC = {
    "feedback_key": HUMAN_KEY,
    "description": "1 = acceptable (e.g. the judge was wrong); 0 = a real failure, which becomes a "
                   "dev test. Your score overrides the automated ones.",
}
RUBRIC_INSTRUCTIONS = (
    "Score every run with **human** in the Feedback rubric (1 = acceptable, 0 = not). "
    "Only a human score counts: marking an item done, or writing a score in the Reviewer Note, "
    "doesn't. Use the Reviewer Note for why -- which check was wrong and, if short, the correct value "
    "(e.g. \"faithfulness fail correct; completeness wrong\", \"wrong DPU: report says 12.10\"); it's "
    "copied into the test's metadata and read by the judge calibration. Some runs here passed every "
    "check (spot checks): score them the same way; a 0 there is a failure the judge missed."
)
_RUBRIC_FIELDS = ("feedback_key", "description", "value_descriptions", "score_descriptions", "is_required")


def _ensure_human_config(client) -> None:
    """Make sure the workspace has the feedback config the `human` rubric item points at
    (continuous 0-1). Creating an identical one is a no-op; if a different config already
    exists for "human" it is left as it is. Network only (LangSmith)."""
    try:
        client.create_feedback_config(HUMAN_KEY, feedback_config={"type": "continuous", "min": 0.0, "max": 1.0})
    except Exception:  # noqa: BLE001 -- a different existing "human" config still works as a rubric item
        pass


def _ensure_human_rubric(client, queue) -> None:
    """Add the `human` 0/1 rubric item to an existing review `queue` if it isn't in its Feedback
    rubric yet (keeping any items you added), and set the queue's instructions if it has none.
    Changes the queue in LangSmith; does nothing when both are already there."""
    detail = client.request_with_retries("GET", f"/annotation-queues/{queue.id}").json()
    items = detail.get("rubric_items") or []
    has_human = any(i.get("feedback_key") == HUMAN_KEY for i in items)
    if has_human and detail.get("rubric_instructions"):
        return
    update: dict = {}
    if not has_human:
        _ensure_human_config(client)
        update["rubric_items"] = [{k: i[k] for k in _RUBRIC_FIELDS if i.get(k) is not None} for i in items] \
            + [HUMAN_RUBRIC]
    if not detail.get("rubric_instructions"):
        update["rubric_instructions"] = RUBRIC_INSTRUCTIONS
    client.update_annotation_queue(queue.id, **update)


def _queue(client, unit: str):
    """`unit`'s review queue in LangSmith, created with the `human` 0/1 rubric item if it doesn't
    exist; an existing queue gets the rubric item added if it's missing (_ensure_human_rubric)."""
    name = config.review_queue(unit)
    queues = list(client.list_annotation_queues(name=name))
    if queues:
        _ensure_human_rubric(client, queues[0])
        return queues[0]
    _ensure_human_config(client)
    return client.create_annotation_queue(
        name=name,
        description=f"{unit} failures found by evals/loop.py. Score each run with feedback key 'human' "
                    "(1 = acceptable, 0 = not); a human score overrides the automated ones.",
        rubric_instructions=RUBRIC_INSTRUCTIONS,
        rubric_items=[HUMAN_RUBRIC])


def ensure_review_rubrics(client=None) -> dict[str, str]:
    """Give every existing review queue the `human` 0/1 rubric item and instructions (free,
    LangSmith only). Queues that don't exist yet are left alone; they get it when created.
    Returns {unit: "ok" | error text}."""
    client = client or _client()
    out = {}
    for unit in config.UNITS:
        queues = list(client.list_annotation_queues(name=config.review_queue(unit)))
        if queues:
            try:
                _ensure_human_rubric(client, queues[0])
                out[unit] = "ok"
            except Exception as e:  # noqa: BLE001 -- report and carry on with the other queues
                out[unit] = f"{e.__class__.__name__}: {e}"
    return out


def _add_to_queue(client, unit: str, recs) -> int:
    """Add the runs of records `recs` to `unit`'s review queue, skipping runs already in it (any
    status, reviewed or not). LangSmith needs each run's project and start time; records missing
    either are skipped with a message. Returns how many were added."""
    from . import smithdb
    queue = _queue(client, unit)
    already = {str(i.run_id) for i in smithdb.queue_items(client, queue.id)}
    new, seen = [], set()
    for r in recs:
        if not r.run_id or r.run_id in already or r.run_id in seen:
            continue
        if not (r.project_id and r.start_time):
            print(f"    couldn't queue {r.run_id}: its project or start time is unknown")
            continue
        seen.add(r.run_id)
        new.append((r.run_id, r.project_id, r.start_time))
    if new:
        smithdb.add_to_queue(client, queue.id, new)
    return len(new)


def queue_for_review(fails, client=None) -> dict:
    """Put failed runs in their unit's review queue (LangSmith > Annotation queues,
    one queue per unit, e.g. sgx-workflow-v2-review-v3.page). Returns {unit: runs added}."""
    client = client or _client()
    by_unit: dict = {}
    for r in fails:
        if r.run_id:
            by_unit.setdefault(r.unit, []).append(r)
    return {unit: n for unit, recs in by_unit.items() if (n := _add_to_queue(client, unit, recs))}

