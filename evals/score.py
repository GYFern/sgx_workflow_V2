"""Phase 3: enrich each record with the three scoring layers and combine them.

  layer 1  code checks   (checks.py)  -- every record, free, exact
  layer 2  LLM judge     (judge.py)   -- every record, GPT-5.6-luna
  layer 3  human review  (LangSmith feedback "human", 0-1) -- sparse, authoritative

Combining is a decision rule, not an average (an average would hide a wrong
page number behind a well-written answer):
  1. a human score, if there is one, decides (>= 0.5 passes);
  2. otherwise any failed code check fails the record;
  3. otherwise, if the unit's main judge should have run and didn't, the
     record is NOT SCORED ("pass": None) -- neither passed nor failed;
  4. otherwise any judge metric below its mark fails it -- faithfulness
     below 0.95 always does, for every answer.

Scores are written back to the run in LangSmith as feedback ("eval.<name>",
plus "eval.combined"), so they're visible on the trace and a record is only
judged (and paid for) once. A run with any metric below its pass mark also gets
"eval.failed", naming those metrics ("judge.faithfulness, code.ocr_words"), since
LangSmith shows every score the same way whether or not it passed.

    python -m evals.score --label-failed     # add eval.failed to runs scored before it existed (free)
    python -m evals.score --rescore-code --dry-run   # re-run the code checks on v3.page runs since
                                                     # KAPPA_SINCE, keeping the judge scores (free); lists changes
    python -m evals.score --rescore-code     # ... and replace the changed scores in LangSmith
    python -m evals.score --rejudge-citations ID1,ID2 [--dry-run]   # PAID: re-judge citation accuracy
                                                     # alone on those runs and replace it
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import checks, config, judge, progress, token_tracker

HUMAN_KEY = "human"  # feedback key you set in LangSmith (annotation queue / trace view)
FAILED_KEY = "eval.failed"  # feedback naming the metrics below their pass mark (below_mark)
NOT_SCORED = "not_scored"  # feedback value for a check that couldn't score this record (the reason is the comment)


def _layer(fn, rec, layer: str) -> dict:
    """Run one layer of scorers (`fn` = checks.run or judge.run) on `rec`; returns
    {metric: {"score", "comment", "layer", "info"?}}. A scorer that raises becomes
    <layer>.scorer_error instead of stopping the loop.
    """
    try:
        results = fn(rec)
    except Exception as e:  # noqa: BLE001 -- a broken scorer is reported, not fatal
        return {f"{layer}.scorer_error": {"score": None, "comment": f"{e.__class__.__name__}: {e}", "layer": layer}}
    # Judge results carry a third item: the judge run's id and a summary for the feedback.
    return {name: {"score": r[0], "comment": r[1], "layer": layer, **({"info": r[2]} if len(r) > 2 else {})}
            for name, r in results.items()}


# Each unit's main judge metric: if it should have run and didn't, the record is "not scored".
MAIN_JUDGE = {"summary.answer": "judge.faithfulness", "analyst.call": "judge.faithfulness",
              "v3.page": "judge.faithfulness", "v3.image": "judge.image_faithfulness"}
# Reasons a judge legitimately had nothing to judge -- those records are decided by their code checks.
NOTHING_TO_JUDGE = ("nothing to judge", "not applicable", "not judged: decorative", "not judged: unclear")


def unjudged(rec) -> str:
    """Why the record's main judge didn't produce a score when it should have
    ("" if it did, or if there was legitimately nothing to judge)."""
    key = MAIN_JUDGE.get(rec.unit)
    if not key:
        return ""   # search and extraction have no judge
    if rec.unit == "summary.answer" and "code.no_evidence" in rec.scores:
        return ""   # no chunks answered the question: nothing to judge
    if rec.unit == "v3.page" and not rec.outputs.get("concepts"):
        return ""   # no concepts extracted from the page: nothing to judge
    s = rec.scores.get(key)
    if s is None:
        err = (rec.scores.get("judge.scorer_error") or {}).get("comment", "")
        return f"{key} didn't run" + (f": {err[:150]}" if err else "")
    if s["score"] is None and not str(s.get("comment", "")).startswith(NOTHING_TO_JUDGE):
        return f"{key} not scored: {str(s.get('comment', ''))[:150]}"
    return ""


def combine(rec) -> dict:
    """{'pass': True|False|None, 'failed': [metric, ...], 'decided_by':
    'human'|'error'|'code'|'not_scored'|'judge'}. None = not scored: the main
    judge should have run and didn't, so the record is neither passed nor failed."""
    human = rec.scores.get(HUMAN_KEY, {}).get("score")
    if human is not None:
        return {"pass": human >= 0.5, "failed": [] if human >= 0.5 else [HUMAN_KEY], "decided_by": "human"}
    if rec.error:
        return {"pass": False, "failed": ["run_error"], "decided_by": "error"}
    failed_code = [n for n, s in rec.scores.items() if s["layer"] == "code" and n not in checks.INFO_ONLY
                   and s["score"] is not None and s["score"] < config.THRESHOLDS.get(n, 1.0)]
    if failed_code:
        return {"pass": False, "failed": failed_code, "decided_by": "code"}
    # Main judge didn't run (timeout, crash, over the image cap): we don't know, so it is
    # neither a pass nor a fail -- "pass": None. A failed code check above still fails it.
    missing = unjudged(rec)
    if missing:
        return {"pass": None, "failed": [], "decided_by": "not_scored", "reason": missing}
    failed_judge = [n for n, s in rec.scores.items() if s["layer"] == "judge" and s["score"] is not None
                    and s["score"] < config.THRESHOLDS.get(n, 0.5)]
    return {"pass": not failed_judge, "failed": failed_judge, "decided_by": "judge"}


def below_mark(scores: dict) -> list[str]:
    """The code./judge. metrics in `scores` ({metric: {"score", ...}} or {metric: score}) below their
    pass mark (config.THRESHOLDS; default 1.0 for code checks, 0.5 for the judge, as combine()):
    code checks first, then judge metrics, each alphabetically. Information-only checks
    (checks.INFO_ONLY) and unscored metrics are left out. Unlike combine()'s "failed", which lists
    only the code checks once one fails, this lists every metric that missed its mark."""
    out = []
    for name, s in scores.items():
        value = s.get("score") if isinstance(s, dict) else s
        if (not name.startswith(("code.", "judge.")) or name in checks.INFO_ONLY
                or value is None or isinstance(value, str)):
            continue
        if float(value) < config.THRESHOLDS.get(name, 1.0 if name.startswith("code.") else 0.5):
            out.append(name)
    return sorted(out, key=lambda n: (not n.startswith("code."), n))


def _failed_comment(names: list[str], scores: dict) -> str:
    """eval.failed's comment: each metric with its score and pass mark, e.g.
    "judge.faithfulness 0.9412 < 0.95"."""
    def value(n):
        """The score of metric `n` in `scores`."""
        s = scores[n]
        return float(s.get("score") if isinstance(s, dict) else s)
    return "; ".join(f"{n} {value(n):.4g} < {config.THRESHOLDS.get(n, 1.0 if n.startswith('code.') else 0.5):g}"
                     for n in names)


def score_record(rec, with_judge: bool = True) -> None:
    """Score one record in place: code checks, then (with_judge, and if it has output)
    the judge, then the combined verdict. Paid when the judge runs. Sets rec.scores and rec.verdict.
    """
    rec.scores.update(_layer(checks.run, rec, "code"))
    code_failed = any(s["layer"] == "code" and n not in checks.INFO_ONLY and s["score"] is not None
                      and s["score"] < config.THRESHOLDS.get(n, 1.0) for n, s in rec.scores.items())
    # The judge still runs when a code check failed -- its reasons help
    # explain the failure -- but not on a crashed run with no output.
    if with_judge and not rec.error and rec.outputs:
        rec.scores.update(_layer(judge.run, rec, "judge"))
    rec.verdict = combine(rec)
    rec.verdict["code_failed"] = code_failed


def score_all(recs, client=None, rescore: bool = False, write_feedback: bool = True) -> None:
    """Score every record (in parallel), reusing earlier scores from
    LangSmith for records already judged, and add human scores."""
    client = client or _client()
    done = [r for r in recs if r.already_scored and not rescore]
    todo = [r for r in recs if r not in done]
    _load_existing(client, done)
    # Reused records whose main judge never ran (timeout, crash, image cap) are judged again now,
    # so a "not scored" record doesn't stay that way forever. Only those records cost anything.
    retry = [r for r in done if unjudged(r)]
    for r in retry:
        r.scores = {}
        done.remove(r)
    todo += retry
    by_unit = ", ".join(f"{u} {n}" for u, n in Counter(r.unit for r in todo).items())
    progress.say(f"  scoring {len(todo)} record(s) ({len(done)} already scored in LangSmith"
                 + (f"; {len(retry)} re-judged because their judge didn't run last time" if retry else "") + ")"
                 + (f": {by_unit}" if by_unit else ""))
    scored = progress.Counter(len(todo), "scored", extra=token_tracker.summary)
    with ThreadPoolExecutor(max_workers=config.JUDGE_WORKERS) as ex:
        futures = {ex.submit(score_record, r): r for r in todo}
        for fut in as_completed(futures):
            fut.result()
            scored.tick()
    _add_human(client, recs)
    for r in recs:
        r.verdict = combine(r)
    if write_feedback and todo:
        progress.say(f"  writing scores to LangSmith for {len(todo)} record(s)"
                     + (" (removing the old automated scores first)" if any(r.already_scored for r in todo) else ""))
        _send(client, todo, replace=[r for r in todo if r.already_scored])  # --rescore: keep "human" scores


def _send(client, recs, replace=()) -> int:
    """Write `recs`' scores to LangSmith (in parallel), first deleting the old automated
    scores of the records in `replace`. Returns how many records failed to write."""
    replace = {id(r) for r in replace}
    written = progress.Counter(len(recs), "written")
    project_id = _project_id(client)

    def one(r):
        """Replace (if asked) and write one record's scores, in the run's own project; True if every
        write went through. LangSmith now requires the project on feedback, so a record whose
        project is unknown is skipped (old scores kept) and counted as failed."""
        pid = r.project_id or project_id
        if r.run_id and not pid:
            print(f"    couldn't write feedback for {r.run_id}: its LangSmith project id is unknown")
            return False
        if id(r) in replace:
            _delete_automated_feedback(client, r)
        return _write_feedback(client, r, pid)

    failed = 0
    with ThreadPoolExecutor(max_workers=config.JUDGE_WORKERS) as ex:
        for fut in as_completed([ex.submit(one, r) for r in recs]):
            failed += not fut.result()
            written.tick()
    if failed:
        progress.say(f"  {failed} record(s) couldn't be written to LangSmith (reasons above); "
                     "re-send them later with: python -m evals.loop --resend-scores <output folder>")
    return failed


def resend(out_dir) -> None:
    """Re-send the saved scores in `out_dir`/records.jsonl to LangSmith, for the runs
    there that don't have them (no eval.combined), without judging again (free).
    Partial scores on those runs are replaced; your "human" scores and the category
    labels are kept. Prints how many were sent and how many are still missing."""
    import json
    from pathlib import Path
    from .records import Record
    path = Path(out_dir) / "records.jsonl"
    with open(path, encoding="utf-8") as f:
        recs = [Record(**json.loads(line)) for line in f if line.strip()]
    client = _client()
    missing = _without_scores(client, recs)
    progress.say(f"  {len(recs)} record(s) in {path}; {len(missing)} have no scores in LangSmith")
    if missing:
        _send(client, missing, replace=missing)
        still = _without_scores(client, missing)
        progress.say(f"  done: {len(missing) - len(still)} sent, {len(still)} still missing")


def _without_scores(client, recs) -> list:
    """The records in `recs` whose run has no eval.combined feedback in LangSmith."""
    from . import smithdb
    have = {str(fb.run_id) for fb in smithdb.feedback(client, [r.run_id for r in recs], keys=["eval.combined"])}
    return [r for r in recs if r.run_id and r.run_id not in have]


def _client():
    """A LangSmith client (imported here so the module loads without langsmith)."""
    from langsmith import Client
    return Client()


def _load_existing(client, recs) -> None:
    """Rebuild scores from the code./judge. feedback written on an earlier loop (the latest of each
    metric, if it was written twice), in place on `recs`. Network only (smithdb.feedback)."""
    from . import smithdb
    by_id = {r.run_id: r for r in recs if r.run_id}
    when: dict[tuple[str, str], object] = {}
    for fb in smithdb.feedback(client, list(by_id)):
        rec = by_id.get(str(fb.run_id))
        if rec and fb.key.startswith(("code.", "judge.")):
            at, k = fb.modified_at or fb.created_at, (rec.run_id, fb.key)
            if k in when and at and when[k] and at <= when[k]:
                continue
            when[k] = at
            layer = fb.key.split(".", 1)[0]
            rec.scores[fb.key] = {"score": fb.score, "comment": fb.comment or "", "layer": layer}


def _add_human(client, recs) -> None:
    """Add your human scores (feedback key "human") from LangSmith to `recs`, in place."""
    from . import smithdb
    by_id = {r.run_id: r for r in recs if r.run_id}
    for fb in smithdb.feedback(client, list(by_id), keys=[HUMAN_KEY]):
        rec = by_id.get(str(fb.run_id))
        if rec and fb.score is not None:
            rec.scores[HUMAN_KEY] = {"score": float(fb.score), "comment": fb.comment or "", "layer": "human"}


def _project_id(client):
    """The tracing project's id, for feedback's session_id (None if it can't be read: feedback is
    then written only for records that know their own project)."""
    from . import smithdb
    return smithdb.project_id(client, config.PROJECT)


LABEL_KEYS = ("eval.category", "eval.pattern")   # failure labels written by patterns.write_labels


def _delete_automated_feedback(client, rec, keep_judge: bool = False, drop_labels: bool = False) -> None:
    """Delete `rec`'s earlier code.*, judge.*, eval.combined and eval.failed feedback in LangSmith
    (--rescore); your human scores and notes are always kept. `keep_judge` keeps the judge.* scores
    (rescore_code); `drop_labels` also deletes the eval.category/eval.pattern labels (otherwise kept,
    and replaced by patterns.write_labels). Errors are printed, not raised.
    """
    if not rec.run_id:
        return
    prefixes = ("code.",) if keep_judge else ("code.", "judge.")
    keys = ("eval.combined", FAILED_KEY, *(LABEL_KEYS if drop_labels else ()))
    try:
        for fb in client.list_feedback(run_ids=[rec.run_id]):
            if fb.key.startswith(prefixes) or fb.key in keys:
                client.delete_feedback(fb.id)
    except Exception as e:  # noqa: BLE001
        print(f"    couldn't remove old scores for {rec.run_id}: {e.__class__.__name__}: {e}")


def _write_feedback(client, rec, project_id, layers=("code", "judge"), only=()) -> bool:
    """Scores as feedback on the run, in project `project_id` (required by LangSmith). A judge
    score links to its judge run (source_run_id: LangSmith shows it as the score's source) and
    carries the judge model, metric, threshold, cost and what failed (source_info). A run with a
    metric below its pass mark also gets eval.failed (below_mark, over every layer), naming them.
    Only the scores of `layers` are written (rescore_code: ("code",)), and with `only` just those
    metrics (rejudge_citations); eval.combined always is.
    Returns False if a write failed or the project is missing (the error is printed)."""
    if not rec.run_id:
        return True
    if not project_id:
        print(f"    couldn't write feedback for {rec.run_id}: its LangSmith project id is unknown")
        return False
    # No trace_id: with one, the SDK sends feedback from a background queue that drops
    # writes silently when LangSmith pushes back; without it each write is sent now.
    where = {"session_id": project_id}
    try:
        for name, s in rec.scores.items():
            if s["layer"] not in layers or (only and name not in only):
                continue
            if s["score"] is None and s.get("comment"):
                # Not scored (scanned page, nothing to judge, ...): recorded too, so LangSmith can
                # filter on value "not_scored" and the report can show coverage.
                client.create_feedback(rec.run_id, key=name, value=NOT_SCORED, comment=s["comment"][:2000], **where)
                continue
            if s["score"] is not None:
                info = s.get("info") or {}
                source = ({"source_run_id": info["judge_run_id"], "feedback_source_type": "model",
                           "source_info": info.get("source_info")} if info.get("judge_run_id") else {})
                client.create_feedback(rec.run_id, key=name, score=s["score"], comment=(s["comment"] or "")[:2000],
                                       **where, **source)
        if rec.verdict["pass"] is None:
            client.create_feedback(rec.run_id, key="eval.combined", value=NOT_SCORED,
                                   comment=rec.verdict.get("reason", ""), **where)
        else:
            client.create_feedback(rec.run_id, key="eval.combined", score=1.0 if rec.verdict["pass"] else 0.0,
                                   comment=", ".join(rec.verdict["failed"]), **where)
        failing = below_mark(rec.scores)
        if failing:
            client.create_feedback(rec.run_id, key=FAILED_KEY, value=", ".join(failing),
                                   comment=_failed_comment(failing, rec.scores), **where)
    except Exception as e:  # noqa: BLE001
        print(f"    couldn't write feedback for {rec.run_id}: {e.__class__.__name__}: {e}")
        return False
    return True


def label_failed(client=None, project: str | None = None, dry_run: bool = False) -> dict:
    """Add eval.failed to every run in `project` (default config.PROJECT) the loop scored (it has
    eval.combined) that has a metric below its pass mark and no eval.failed yet, from the run's stored
    code./judge. scores (the latest of each). Writes feedback to LangSmith unless `dry_run`; nothing is
    judged again (free). Returns {"scored": runs looked at, "failing": runs with a metric below its
    mark, "had_label": already labelled, "written": labels written, "errors": writes that failed}."""
    from . import records, smithdb
    client = client or _client()
    project = project or config.PROJECT
    pid = _project_id(client) if project == config.PROJECT else smithdb.project_id(client, project)
    out = dict.fromkeys(("scored", "failing", "had_label", "written", "errors"), 0)
    for unit in config.UNITS:
        if unit == config.HUMAN_UNIT:
            continue
        f = f'and(eq(name, "{unit}"), eq(feedback_key, "eval.combined"))'
        ids = [str(run.id) for run in smithdb.query_runs(client, project, filter=f, fields=["ID"])]
        out["scored"] += len(ids)
        for start in range(0, len(ids), 100):
            latest, labelled = {}, set()
            for fb in smithdb.feedback(client, ids[start:start + 100]):
                rid = str(fb.run_id)
                if fb.key == FAILED_KEY:
                    labelled.add(rid)
                elif fb.key.startswith(("code.", "judge.")):
                    old = latest.setdefault(rid, {}).get(fb.key)
                    if old is None or fb.created_at > old[0]:
                        latest[rid][fb.key] = (fb.created_at, fb.score)
            for rid, scores in latest.items():
                scores = {k: v[1] for k, v in scores.items()}
                failing = below_mark(scores)
                if not failing:
                    continue
                out["failing"] += 1
                if rid in labelled:
                    out["had_label"] += 1
                    continue
                if dry_run:
                    continue
                try:
                    client.create_feedback(rid, key=FAILED_KEY, value=", ".join(failing),
                                           comment=_failed_comment(failing, scores), session_id=pid)
                    out["written"] += 1
                except Exception as e:  # noqa: BLE001
                    print(f"    couldn't label {rid}: {e.__class__.__name__}: {e}")
                    out["errors"] += 1
    return out


def _score_of(s) -> float | None:
    """A stored or new score entry's value, rounded for comparison (None if unscored or absent)."""
    v = (s or {}).get("score")
    return None if v is None or isinstance(v, str) else round(float(v), 4)


def rescore_code(since: str = config.KAPPA_SINCE, units=("v3.page",), dry_run: bool = False, client=None) -> dict:
    """Re-run the code checks (free: no LLM call) on the runs of `units` since `since` ("YYYY-MM-DD")
    that the loop scored, keeping their stored judge scores, so a changed check applies to past runs.
    For each run whose code scores change: its code.* scores, eval.combined and eval.failed are
    replaced in LangSmith, and a run that now passes its automated checks loses its eval.category /
    eval.pattern labels; a run that only gains a new check (nothing else moved) just gets that
    check's feedback added. Your human scores and notes are kept. A run whose check now can't read its
    input ("couldn't ...", e.g. a PDF that moved) is left as it is. Default units: v3.page only --
    extraction's checks depend on today's date. Reads the PDFs; writes nothing with `dry_run`.
    Returns {"runs": n looked at, "changed": [{"rec", "diff": {metric: (old, new)}, "before", "after"}],
    "skipped": [(label, reason)], "written": n, "errors": n}; before/after are automated verdicts (combine)."""
    import datetime
    from . import records
    client = client or _client()
    days = (datetime.datetime.now() - datetime.datetime.fromisoformat(since)).total_seconds() / 86400
    recs = [r for r in records.collect(tuple(units), days=days) if r.already_scored]
    _load_existing(client, recs)
    progress.say(f"  re-running the code checks on {len(recs)} scored run(s) since {since}: "
                 + ", ".join(f"{u} {n}" for u, n in Counter(r.unit for r in recs).items()))
    out = {"runs": len(recs), "changed": [], "skipped": [], "written": 0, "errors": 0}
    done = progress.Counter(len(recs), "re-checked")
    for r in recs:   # one at a time: the PDF readers are locked anyway
        old = {k: s for k, s in r.scores.items() if s["layer"] == "code"}
        new = _layer(checks.run, r, "code")
        done.tick()
        lost = [k for k, s in new.items() if _score_of(s) is None and _score_of(old.get(k)) is not None
                and str(s.get("comment", "")).startswith("couldn't")]
        if lost:
            out["skipped"].append((r.label(), new[lost[0]]["comment"]))
            continue
        diff = {k: (_score_of(old.get(k)), _score_of(new.get(k))) for k in set(old) | set(new)
                if _score_of(old.get(k)) != _score_of(new.get(k))}
        if not diff:
            continue
        before, marked = combine(r), below_mark(r.scores)
        r.scores = {**{k: s for k, s in r.scores.items() if s["layer"] != "code"}, **new}
        after = combine(r)
        # Only new metrics, and nothing else moved: just add their feedback (a new check on every run).
        only_added = (all(k not in old for k in diff) and below_mark(r.scores) == marked
                      and (before["pass"], sorted(before["failed"])) == (after["pass"], sorted(after["failed"])))
        out["changed"].append({"rec": r, "diff": diff, "before": before, "after": after, "only_added": only_added})
    if dry_run or not out["changed"]:
        return out
    changed = [c["rec"] for c in out["changed"]]
    _add_human(client, changed)   # eval.combined carries your score, as the loop writes it
    project_id = _project_id(client)
    done = progress.Counter(len(out["changed"]), "written")

    def one(c) -> bool:
        """Write one changed run's new scores; True if every write went through."""
        r = c["rec"]
        r.verdict = combine(r)
        pid = r.project_id or project_id
        if c["only_added"]:
            return _write_added(client, r, pid, list(c["diff"]))
        _delete_automated_feedback(client, r, keep_judge=True, drop_labels=c["after"]["pass"] is True)
        return _write_feedback(client, r, pid, layers=("code",))

    with ThreadPoolExecutor(max_workers=config.JUDGE_WORKERS) as ex:
        for fut in as_completed([ex.submit(one, c) for c in out["changed"]]):
            out["written" if fut.result() else "errors"] += 1
            done.tick()
    return out


CITATION_KEY = "judge.citation_accuracy"


def rejudge_citations(run_ids: list[str], since: str = config.KAPPA_SINCE, dry_run: bool = False,
                      client=None) -> dict:
    """Re-judge judge.citation_accuracy alone (PAID: one judge call per run) on the scored summary
    answers and analyst calls `run_ids` since `since`, after a change to how claims are cut (e.g. the
    page parser, 2026-12-07). Replaces that score, eval.combined and eval.failed in LangSmith; the
    other judge scores, code scores, your human scores and notes are kept, and a run that now passes
    its automated checks loses its eval.category / eval.pattern labels. With `dry_run`, no judge
    call and nothing written: lists the runs and their claim counts. Returns {"runs": [{"rec",
    "claims", "old", "new", "before", "after"}], "missing": [run ids not found], "written": n, "errors": n}."""
    import datetime
    from . import judge, records
    client = client or _client()
    days = (datetime.datetime.now() - datetime.datetime.fromisoformat(since)).total_seconds() / 86400
    wanted = {i.strip() for i in run_ids if i.strip()}
    recs = [r for r in records.collect(("summary.answer", "analyst.call"), days=days)
            if r.run_id in wanted and r.already_scored]
    out = {"runs": [], "missing": sorted(wanted - {r.run_id for r in recs}), "written": 0, "errors": 0}
    _load_existing(client, recs)
    for r in recs:
        v = records.analyst_view(r) if r.unit == "analyst.call" else records.summary_view(r)
        out["runs"].append({"rec": r, "claims": len(v["claims"]), "old": _score_of(r.scores.get(CITATION_KEY)),
                            "new": None, "before": combine(r), "after": None})
    if dry_run or not recs:
        return out
    _add_human(client, recs)   # eval.combined carries your score, as the loop writes it
    project_id = _project_id(client)

    def one(c) -> bool:
        """Re-judge one run's citation accuracy and write it; True if every write went through."""
        r = c["rec"]
        new = {k: {"score": res[0], "comment": res[1], "layer": "judge", "info": res[2]}
               for k, res in judge.citation_only(r).items()}
        if CITATION_KEY not in new:
            return True   # nothing to judge now: leave the run as it is
        r.scores[CITATION_KEY] = new[CITATION_KEY]
        c["new"], c["after"] = _score_of(new[CITATION_KEY]), combine(r)
        r.verdict = c["after"]
        try:
            for fb in client.list_feedback(run_ids=[r.run_id]):
                if fb.key in (CITATION_KEY, "eval.combined", FAILED_KEY) or (
                        c["after"]["pass"] is True and fb.key in LABEL_KEYS):
                    client.delete_feedback(fb.id)
        except Exception as e:  # noqa: BLE001
            print(f"    couldn't remove old scores for {r.run_id}: {e.__class__.__name__}: {e}")
            return False
        return _write_feedback(client, r, r.project_id or project_id, layers=("judge",), only=(CITATION_KEY,))

    with ThreadPoolExecutor(max_workers=config.JUDGE_WORKERS) as ex:
        for fut in as_completed([ex.submit(one, c) for c in out["runs"]]):
            out["written" if fut.result() else "errors"] += 1
    return out


def describe_rejudge(res: dict, dry_run: bool) -> list[str]:
    """Report lines for rejudge_citations()'s result: each run's claims, old and new score and verdict."""
    name = {True: "pass", False: "fail", None: "not scored"}
    lines = [f"{len(res['runs'])} run(s) " + ("to re-judge (dry run: no judge call, nothing written)" if dry_run
                                             else f"re-judged; written {res['written']}, errors {res['errors']}")]
    for c in res["runs"]:
        r = c["rec"]
        line = f"  {r.unit} · {r.label()} ({r.run_id}): {c['claims']} claim(s); {CITATION_KEY} {c['old']}"
        if not dry_run:
            line += f" -> {c['new']} | {name[c['before']['pass']]} -> {name[(c['after'] or c['before'])['pass']]}"
        lines.append(line)
    if res["missing"]:
        lines.append(f"Not found among scored summary answers and analyst calls since the start date: {', '.join(res['missing'])}")
    return lines


def _write_added(client, rec, project_id, keys: list[str]) -> bool:
    """Add feedback for `rec`'s metrics `keys` only (new checks on a run whose verdict didn't change),
    as _write_feedback writes them. Returns False if a write failed (the error is printed)."""
    if not (rec.run_id and project_id):
        print(f"    couldn't write feedback for {rec.run_id}: its LangSmith project id is unknown")
        return False
    try:
        for k in keys:
            s = rec.scores.get(k)
            if not s:
                continue
            if s["score"] is None:
                if s.get("comment"):
                    client.create_feedback(rec.run_id, key=k, value=NOT_SCORED, comment=s["comment"][:2000],
                                           session_id=project_id)
            else:
                client.create_feedback(rec.run_id, key=k, score=s["score"], comment=(s["comment"] or "")[:2000],
                                       session_id=project_id)
    except Exception as e:  # noqa: BLE001
        print(f"    couldn't write feedback for {rec.run_id}: {e.__class__.__name__}: {e}")
        return False
    return True


def describe_rescore(res: dict, dry_run: bool) -> list[str]:
    """Report lines for rescore_code()'s result: what changed, metric by metric and run by run."""
    added = sum(c.get("only_added", False) for c in res["changed"])
    lines = [f"{res['runs']} scored run(s) re-checked; {len(res['changed'])} with changed code scores "
             f"({added} only gain a new check: just that feedback is added)"
             + (" (dry run: nothing written)" if dry_run else f"; written {res['written']}, errors {res['errors']}")]
    moves = Counter()
    for c in res["changed"]:
        for m, (a, b) in c["diff"].items():
            word = lambda v, m=m: ("unscored" if v is None else  # noqa: E731
                                   "pass" if v >= config.THRESHOLDS.get(m, 1.0) else "fail")
            moves[(m, word(a), word(b))] += 1
    for (m, a, b), n in sorted(moves.items()):
        lines.append(f"  {m}: {a} -> {b}: {n}")
    verdicts = Counter((str(c["before"]["pass"]), str(c["after"]["pass"])) for c in res["changed"])
    name = {"True": "pass", "False": "fail", "None": "not scored"}
    lines.append("Automated verdict: " + (", ".join(f"{name[a]} -> {name[b]} {n}" for (a, b), n in sorted(verdicts.items()))
                                          or "no change"))
    for c in sorted(res["changed"], key=lambda c: c["rec"].label()):
        r = c["rec"]
        lines.append(f"  {r.unit} · {r.label()}: " + "; ".join(f"{m} {a} -> {b}" for m, (a, b) in sorted(c["diff"].items()))
                     + f" | {name[str(c['before']['pass'])]} -> {name[str(c['after']['pass'])]}")
    if res["skipped"]:
        lines.append(f"Left as they are ({len(res['skipped'])}): a check couldn't read its input now")
        lines += [f"  {label}: {why[:120]}" for label, why in res["skipped"]]
    return lines


def main() -> None:
    """Command line: --label-failed adds eval.failed to runs scored before it existed; --rescore-code re-runs
    the code checks on scored runs (free) and replaces the scores that changed; --dry-run writes nothing."""
    import argparse
    p = argparse.ArgumentParser(description="Scoring helpers (the loop itself: python -m evals.loop).")
    p.add_argument("--label-failed", action="store_true",
                   help="add eval.failed (the metrics below their pass mark) to scored runs that lack it")
    p.add_argument("--rescore-code", action="store_true",
                   help="re-run the code checks (no judge, free) on scored runs and replace the changed scores")
    p.add_argument("--since", default=config.KAPPA_SINCE, help=f"YYYY-MM-DD (default {config.KAPPA_SINCE})")
    p.add_argument("--units", default="v3.page", help="comma-separated units for --rescore-code (default v3.page)")
    p.add_argument("--rejudge-citations", metavar="RUN_IDS", default="",
                   help="comma-separated run ids: re-judge judge.citation_accuracy alone (PAID) and replace it")
    p.add_argument("--dry-run", action="store_true", help="count and list only; write nothing")
    a = p.parse_args()
    if a.rejudge_citations:
        res = rejudge_citations(a.rejudge_citations.split(","), since=a.since, dry_run=a.dry_run)
        print("\n".join(describe_rejudge(res, a.dry_run)))
        return
    if a.rescore_code:
        res = rescore_code(a.since, units=a.units.split(","), dry_run=a.dry_run)
        print("\n".join(describe_rescore(res, a.dry_run)))
        return
    if not a.label_failed:
        p.error("nothing to do: pass --label-failed, --rescore-code or --rejudge-citations")
    print(label_failed(dry_run=a.dry_run))


if __name__ == "__main__":
    main()
