"""Re-judge the runs you've reviewed with the current judge model, kept beside the old judge's scores.

Your `human` scores are the golden labels; calibration compares them with the judge's verdicts.
After a judge change (gpt-5-mini -> gpt-5.6-luna on 2026-11-23) every stored verdict is the old
judge's, so the calibration describes a judge you no longer use. This runs the current judge
(config.JUDGE_MODEL, the same judge code as the weekly loop) on every run you've scored, and writes
each result to the run as feedback under its own key, tagged with the model:

    rejudge.<model>.<metric>        e.g. rejudge.gpt-5.6-luna.judge.faithfulness

The stored `judge.*` scores are left alone, so the metric trends keep the old judge's history and
calibration can show either judge on the same cases (`python -m evals.calibrate --judge stored`).
Code checks aren't re-run. Runs already re-judged with this model are skipped (`--force` redoes them).

    python -m evals.rejudge --dry-run     # which runs, no calls (free)
    python -m evals.rejudge               # PAID: judge calls (gpt-5.6-luna), about $1 for ~50 runs
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import config

PREFIX = "rejudge"


def key_for(model: str, metric: str) -> str:
    """The feedback key for `metric` ("judge.faithfulness") re-judged by `model`."""
    return f"{PREFIX}.{model}.{metric}"


def parse_key(key: str) -> tuple[str, str] | None:
    """(model, metric) from a key_for() key, or None for any other key. Model names contain dots
    ("gpt-5.6-luna"), so the metric is found by its "judge." prefix."""
    if not key.startswith(PREFIX + "."):
        return None
    rest = key[len(PREFIX) + 1:]
    at = rest.find(".judge.")
    return (rest[:at], rest[at + 1:]) if at > 0 else None


def load(client, run_ids, model: str) -> dict[str, dict[str, dict]]:
    """The re-judged scores by `model` on `run_ids`: {run_id: {metric: {"score", "comment",
    "layer": "judge"}}} (the latest of each, if written twice); runs without any are left out.
    Network only."""
    latest: dict[tuple[str, str], tuple[dict, object]] = {}
    from . import smithdb
    for fb in smithdb.feedback(client, run_ids):
        parsed = parse_key(fb.key or "")
        if not parsed or parsed[0] != model or fb.run_id is None:
            continue
        k, when = (str(fb.run_id), parsed[1]), fb.modified_at or fb.created_at
        if k not in latest or (when and latest[k][1] and when > latest[k][1]):
            latest[k] = ({"score": fb.score, "comment": fb.comment or "", "layer": "judge"}, when)
    out: dict[str, dict[str, dict]] = {}
    for (rid, metric), (s, _) in latest.items():
        out.setdefault(rid, {})[metric] = s
    return out


def _reviewed_records(client):
    """Records of every run you've scored `human` whose unit has a judge (score.MAIN_JUDGE)."""
    from . import datasets, score
    human = datasets._human_scores(client)
    return datasets._records_for(client, human, units=tuple(score.MAIN_JUDGE))


def _write(client, rec, results: dict, model: str) -> bool:
    """Write one record's re-judged `results` ({metric: {"score", "comment", "info"?}}) as
    rejudge.<model>.<metric> feedback on its run (in the run's own project), linked to the judge
    run like the loop's scores. A judge that gave no score is written as "not_scored".
    Returns False if a write failed or the run's project is unknown (printed; LangSmith requires it)."""
    from . import score
    if not rec.project_id:
        print(f"    couldn't write re-judged scores for {rec.run_id}: its LangSmith project id is unknown")
        return False
    where = {"session_id": rec.project_id}
    try:
        for metric, s in results.items():
            key = key_for(model, metric)
            if s["score"] is None:
                client.create_feedback(rec.run_id, key=key, value=score.NOT_SCORED,
                                       comment=(s.get("comment") or "")[:2000], **where)
                continue
            info = s.get("info") or {}
            source = ({"source_run_id": info["judge_run_id"], "feedback_source_type": "model",
                       "source_info": info.get("source_info")} if info.get("judge_run_id") else {})
            client.create_feedback(rec.run_id, key=key, score=s["score"], comment=(s.get("comment") or "")[:2000],
                                   **where, **source)
    except Exception as e:  # noqa: BLE001
        print(f"    couldn't write re-judged scores for {rec.run_id}: {e.__class__.__name__}: {e}")
        return False
    return True


def run(client=None, dry_run: bool = False, force: bool = False) -> dict:
    """Re-judge every reviewed run with config.JUDGE_MODEL and write the scores (see the module
    docstring). PAID unless `dry_run`: every judge metric of each run's unit (faithfulness makes
    several calls; images are a vision call each). Skips runs already re-judged with this model
    unless `force`. Returns {"model", "runs": n to judge, "skipped": n, "by_unit": {unit: n},
    "written": n, "nothing_to_judge": n (e.g. a page with no extracted concepts: its verdict is
    the code checks' alone), "failed": n, "cost": "calls, tokens, ~$"}."""
    from . import datasets, judge, score, token_tracker
    client = client or datasets._client()
    model = config.JUDGE_MODEL
    recs = [r for r in _reviewed_records(client) if not r.error and r.outputs]
    done = set() if force else set(load(client, [r.run_id for r in recs], model))
    todo = [r for r in recs if r.run_id not in done]
    by_unit: dict[str, int] = {}
    for r in todo:
        by_unit[r.unit] = by_unit.get(r.unit, 0) + 1
    out = {"model": model, "runs": len(todo), "skipped": len(recs) - len(todo), "by_unit": by_unit,
           "written": 0, "nothing_to_judge": 0, "failed": 0, "cost": ""}
    if dry_run or not todo:
        return out
    print(f"Re-judging {len(todo)} reviewed run(s) with {model}: "
          + ", ".join(f"{u} {n}" for u, n in sorted(by_unit.items())))

    def one(rec):
        """Judge one record and write its scores: "written", "nothing_to_judge" or "failed"."""
        results = score._layer(judge.run, rec, "judge")
        if not results:
            return "nothing_to_judge"
        return "written" if _write(client, rec, results, model) else "failed"

    with ThreadPoolExecutor(max_workers=config.JUDGE_WORKERS) as ex:
        for i, fut in enumerate(as_completed([ex.submit(one, r) for r in todo]), start=1):
            out[fut.result()] += 1
            if i % 10 == 0 or i == len(todo):
                print(f"  {i}/{len(todo)} judged ({token_tracker.summary()})")
    token_tracker.flush()
    out["cost"] = token_tracker.summary()
    return out


def main() -> None:
    """Command line: re-judge your reviewed runs with the current judge (paid unless --dry-run)."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dry-run", action="store_true", help="list what would be judged; no calls (free)")
    p.add_argument("--force", action="store_true", help="re-judge runs already re-judged with this model")
    a = p.parse_args()
    r = run(dry_run=a.dry_run, force=a.force)
    units = ", ".join(f"{u} {n}" for u, n in sorted(r["by_unit"].items())) or "none"
    if a.dry_run:
        print(f"Would re-judge {r['runs']} reviewed run(s) with {r['model']} ({units}); "
              f"{r['skipped']} already re-judged with it.")
    else:
        print(f"Re-judged with {r['model']}: {r['written']} written, {r['nothing_to_judge']} with nothing to "
              f"judge (verdict from code checks alone), {r['failed']} failed, "
              f"{r['skipped']} already done. Cost: {r['cost'] or 'none'}. "
              "Next: python -m evals.calibrate (current judge) and --judge stored (the old one).")


if __name__ == "__main__":
    main()
