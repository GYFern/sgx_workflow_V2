"""Replace a run's reviewer note in LangSmith, without finding it in the annotation queue.

The note is the `note` feedback a review queue's "Reviewer Note" box writes; calibration reads
the latest one per run. This rewrites that note's text (or adds one, if you scored the run but left no note), then shows how
calibration will read it, metric by metric. Free: LangSmith only.

    python -m evals.note <run id> "code.ocr_coverage wrong: text layer garbled; code.ocr_words wrong"
    python -m evals.note <run id>                    # just show the current note and how it reads

The run id is the evaluated unit's run (e.g. v3.page), not the trace: in LangSmith, the ID button
beside the unit's name in the run panel; or the run listed in calibration.md.
"""

import argparse

from . import config, smithdb  # config also loads the project .env before the LangSmith client is made
from .datasets import HUMAN_KEY, NOTE_KEY, _client

_VERDICT = {True: "fail was right", False: "fail was wrong", None: "not said (ambiguous if it failed)"}


def notes_on(client, run_id: str) -> list:
    """The `note` feedback on run `run_id`, latest first (by modified or created time)."""
    fb = list(client.list_feedback(run_ids=[run_id], feedback_key=[NOTE_KEY]))
    return sorted(fb, key=lambda f: f.modified_at or f.created_at, reverse=True)


def set_note(run_id: str, text: str, client=None, add: bool = False) -> str:
    """Make `text` run `run_id`'s latest reviewer note: rewrites the latest `note` feedback, or
    creates one if the run has none but you scored it `human` (or `add` is True). Refuses (ValueError) a run with neither a
    note nor a `human` score unless `add`, since that is usually a trace id pasted by mistake.
    Changes LangSmith. Returns "updated" or "added"."""
    client = client or _client()
    existing = notes_on(client, run_id)
    if existing:
        client.update_feedback(existing[0].id, comment=text)
        return "updated"
    human = list(client.list_feedback(run_ids=[run_id], feedback_key=[HUMAN_KEY]))
    if not human and not add:
        raise ValueError(
            f"run {run_id} has no reviewer note and no human score. "
            "If that's a trace id (from the browser's address bar), use the unit's own run id instead "
            "(the ID button beside 'v3.page' in the run panel). To add a note anyway: --add.")
    # LangSmith requires the project on new feedback: the run's own (from its human score), else V2's.
    project = (getattr(human[0], "session_id", None) if human else None) or smithdb.project_id(client, config.PROJECT)
    client.create_feedback(run_id, key=NOTE_KEY, comment=text, session_id=project)
    return "added"


def describe(run_id: str, client=None) -> list[str]:
    """Lines showing run `run_id`'s latest note and how calibration reads it (calibrate._note_verdict)
    for each metric the run failed (from its eval.failed feedback), or for every metric it has a
    score for when it has no eval.failed."""
    import re
    from .calibrate import _note_verdict
    from .score import FAILED_KEY
    client = client or _client()
    notes = notes_on(client, run_id)
    if not notes:
        return [f"run {run_id}: no reviewer note"]
    text = notes[0].comment or ""
    feedback = list(client.list_feedback(run_ids=[run_id]))
    failed = sorted({m for f in feedback if f.key == FAILED_KEY
                     for m in re.findall(r"(?:code|judge)\.[a-z_]+", f"{f.value or ''} {f.comment or ''}")})
    keys = failed or sorted({f.key for f in feedback if f.key.startswith(("code.", "judge."))})
    lines = [f"note: {text}", "failed metrics, as calibration reads the note:" if failed
             else "no eval.failed on this run; every scored metric, as calibration reads the note:"]
    lines += [f"  {k}: {_VERDICT[_note_verdict(text, k)]}" for k in keys]
    return lines


def main() -> None:
    """Command line: set (or just show) a run's reviewer note and print how it reads."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("run_id", help="the evaluated unit's run id (not the trace id)")
    p.add_argument("text", nargs="?", help="the new note; leave out to only show the current one")
    p.add_argument("--add", action="store_true", help="add a note even to a run with no note and no human score")
    a = p.parse_args()
    client = _client()
    if a.text is not None:
        try:
            print(f"note {set_note(a.run_id, a.text, client, add=a.add)}")
        except ValueError as e:
            raise SystemExit(str(e))
    print("\n".join(describe(a.run_id, client)))
    if a.text is not None:
        print("Re-run python -m evals.calibrate and python -m evals.trends to update the workbooks.")


if __name__ == "__main__":
    main()
