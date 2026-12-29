"""How long each stage of the eval loop took, run by run: evals/output/eval_timings.xlsx.

The workbook is rebuilt from the loops' own logs (evals/output/<run>/loop.log, whose step headers
are timestamped by progress.step), so it covers every loop that wrote a log, including those run
before this file existed, and can't drift from them. The loop rebuilds it when it finishes.

    python -m evals.timings          # rebuild evals/output/eval_timings.xlsx (free, reads logs only)

Sheets:
- By run:  one row per loop: start, total minutes, minutes per stage, records, failures, judge calls
- Stages:  one row per stage, plus each unit's regression check ("regression · v3.page")
- Notes:   what each stage covers
"""

import datetime
import re

from . import config

TIMINGS_FILE = "eval_timings.xlsx"

# Step header -> stage name: (tag, start of the title) as progress.step writes them in loop.py.
STAGES = [("2/6", "", "collect"), ("3/6", "", "score"), ("4/6", "", "patterns"),
          ("5/6", "", "review queues and tests"), ("6/6", "", "regression"),
          ("+", "judge calibration", "calibration"), ("+", "metric trends", "trends"),
          ("+", "unit tests", "unit tests"), ("+", "reading your checkpoint", "report")]
STAGE_NOTES = {
    "collect": "read the week's traced unit runs from LangSmith",
    "score": "code checks and the judge (paid: OpenAI) on runs not yet scored, plus your human scores",
    "patterns": "failure categories, judge clustering (paid: OpenAI), eval.category / eval.pattern labels",
    "review queues and tests": "failures and spot checks to the review queues; your 0s -> dev tests; passing runs -> regression tests",
    "regression": "Gemini re-runs of the regression sets (paid) and their judging, one unit at a time (rows 'regression · <unit>')",
    "calibration": "your human scores vs the automated verdicts; writes calibration_cases.xlsx",
    "trends": "every metric's score over time; writes metric_scores.xlsx",
    "unit tests": "unit tests of the code-only rules (no LLM)",
    "report": "checkpoint decisions, token_costs.xlsx refresh, report.md",
}

_BLOCK = re.compile(r"^===== (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})  (.*?) =====$")
_HEADER = re.compile(r"^\[(\d{2}:\d{2}:\d{2})\] \[([^\]]+)\] (.*)$")
_FINISHED = re.compile(r"^\[(\d{2}:\d{2}:\d{2})\] finished in ")
_UNIT_START = re.compile(r"^  \[(\d{2}:\d{2}:\d{2})\] regression check \d+/\d+: (\S+)$")
_UNIT_END = re.compile(r"^  \[(\d{2}:\d{2}:\d{2})\] ([a-z0-9_.]+): (.*)$")
_RECORDS = re.compile(r"^  (\d+) unit run\(s\)")
_SCORED = re.compile(r"^  (.*?); judge so far: ([\d,]+) judge calls, [\d,]+ tokens, ~\$([\d.]+)")
_FAILURES = re.compile(r"failure patterns in (\d+) failure")


def _stage(tag: str, title: str) -> str | None:
    """The stage name of a step header ([tag] title), or None for a line that isn't a loop step."""
    for t, start, name in STAGES:
        if tag == t and title.startswith(start):
            return name
    return None


def parse_log(path, run: str) -> list[dict]:
    """The loops in one loop.log (each "=====" block with step headers), as
    [{run, started (datetime), finished (datetime | None if it stopped early), records, failures,
    judge_calls, judge_usd, stages: [{stage, started, seconds (None if unfinished), detail}]}].
    `run` names the loop (its output folder); a log with several loops numbers them by start time.
    Times past midnight roll over to the next day."""
    loops, cur, clock = [], None, {}

    def at(hms: str) -> datetime.datetime:
        """The datetime of clock time `hms` in the current loop, rolling past midnight."""
        t = datetime.datetime.combine(clock["day"], datetime.time.fromisoformat(hms))
        while t < clock["last"]:
            t += datetime.timedelta(days=1)
        clock["last"] = t
        return t

    def close(rows: list[dict], when: datetime.datetime) -> None:
        """End the last open row of `rows` at `when`."""
        if rows and rows[-1]["seconds"] is None:
            rows[-1]["seconds"] = (when - rows[-1]["started"]).total_seconds()

    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if m := _BLOCK.match(line):
            start = datetime.datetime.fromisoformat(f"{m[1]} {m[2]}")
            clock.update(day=start.date(), last=start)
            cur = {"run": run, "started": start, "finished": None, "records": None, "failures": None,
                   "judge_calls": None, "judge_usd": None, "detail": "", "stages": [], "units": []}
            loops.append(cur)
            continue
        if cur is None:
            continue
        if m := _HEADER.match(line):
            name = _stage(m[2], m[3])
            if name is None:
                continue
            when = at(m[1])
            close(cur["stages"], when)
            close(cur["units"], when)
            cur["stages"].append({"stage": name, "started": when, "seconds": None, "detail": ""})
            if name == "patterns" and (f := _FAILURES.search(m[3])):
                cur["failures"] = int(f[1])
                cur["stages"][-1]["detail"] = f"{f[1]} failure(s)"
            if name == "regression" and (v := re.search(r"\(([^)]+)\)", m[3])):
                cur["stages"][-1]["detail"] = v[1]
        elif m := _FINISHED.match(line):
            when = at(m[1])
            close(cur["stages"], when)
            close(cur["units"], when)
            cur["finished"] = when
        elif m := _UNIT_START.match(line):
            when = at(m[1])
            close(cur["units"], when)
            cur["units"].append({"stage": f"regression · {m[2]}", "started": when, "seconds": None, "detail": ""})
        elif (m := _UNIT_END.match(line)) and cur["units"] and cur["units"][-1]["stage"].endswith(f" · {m[2]}"):
            close(cur["units"], at(m[1]))
            cur["units"][-1]["detail"] = m[3][:120]
        elif cur["stages"] and (m := _RECORDS.match(line)) and cur["stages"][-1]["stage"] == "collect":
            cur["records"] = int(m[1])
            cur["stages"][-1]["detail"] = f"{m[1]} unit run(s)"
        elif cur["stages"] and (m := _SCORED.match(line)) and cur["stages"][-1]["stage"] == "score":
            cur["judge_calls"], cur["judge_usd"] = int(m[2].replace(",", "")), float(m[3])
            cur["stages"][-1]["detail"] = f"{m[1]}; {m[2]} judge calls, ~${m[3]}"
    loops = [lp for lp in loops if lp["stages"]]   # blocks of other commands (no loop steps)
    if len(loops) > 1:
        for i, lp in enumerate(loops, start=1):
            lp["run"] = f"{run} ({i})"
    return loops


def collect() -> list[dict]:
    """Every loop in every evals/output/<run>/loop.log (parse_log), oldest first."""
    loops = []
    for path in sorted(config.OUTPUT_DIR.glob("*/loop.log")):
        loops += parse_log(path, path.parent.name)
    return sorted(loops, key=lambda lp: lp["started"])


def _minutes(seconds) -> float | None:
    """`seconds` as minutes to one decimal (None stays None)."""
    return None if seconds is None else round(seconds / 60, 1)


def write_workbook(loops: list[dict] | None = None, path=None):
    """Write `loops` (default collect()) to `path` (default evals/output/eval_timings.xlsx): sheets By
    run, Stages and Notes. Returns the path, or None if the file is open in Excel (not written)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from . import progress
    loops = collect() if loops is None else loops
    path = path or config.OUTPUT_DIR / TIMINGS_FILE
    names = [name for _, _, name in STAGES]
    wb = Workbook()
    ws = wb.active
    ws.title = "By run"
    ws.append(["Run", "Started", "Finished", "Total (min)", *[f"{n} (min)" for n in names],
               "Records", "Failures", "Judge calls (scoring)", "Judge cost (scoring, USD)"])
    for lp in loops:
        took = {s["stage"]: s["seconds"] for s in lp["stages"]}
        total = (lp["finished"] - lp["started"]).total_seconds() if lp["finished"] else None
        ws.append([lp["run"], lp["started"], lp["finished"] or "stopped early", _minutes(total),
                   *[_minutes(took.get(n)) for n in names],
                   lp["records"], lp["failures"], lp["judge_calls"], lp["judge_usd"]])
    st = wb.create_sheet("Stages")
    st.append(["Run", "Stage", "Started", "Seconds", "Duration", "Detail"])
    for lp in loops:
        rows = []
        for s in lp["stages"]:
            rows.append(s)
            if s["stage"] == "regression":
                rows += lp["units"]
        for s in rows:
            st.append([lp["run"], s["stage"], s["started"], None if s["seconds"] is None else round(s["seconds"]),
                       "unfinished" if s["seconds"] is None else progress.duration(s["seconds"]), s["detail"]])
    notes = wb.create_sheet("Notes")
    notes.append(["Stage", "What it covers"])
    for n in names:
        notes.append([n, STAGE_NOTES[n]])
    for line in ["", "Rebuilt from each loop's evals/output/<run>/loop.log (the step headers' times) every time the "
                 "loop finishes, or with python -m evals.timings. A stage lasts from its header to the next one; "
                 "the last ends at 'finished in'. A loop that stopped early has no Finished time and its last "
                 "stage is 'unfinished'. Paid stages: score, patterns, regression (judge: OpenAI; re-runs: Gemini); "
                 "their cost is in orchestrator/data/token_costs.xlsx (sheet Evaluation)."]:
        notes.append([line])
    for sheet in (ws, st, notes):
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
    for sheet, col in ((ws, "B"), (ws, "C"), (st, "C")):
        for (cell,) in sheet.iter_rows(min_row=2, min_col=ord(col) - 64, max_col=ord(col) - 64):
            if isinstance(cell.value, datetime.datetime):
                cell.number_format = "yyyy-mm-dd hh:mm:ss"
    for sheet, widths in ((ws, {"A": 34, "B": 19, "C": 19}), (st, {"A": 34, "B": 28, "C": 19, "F": 70}),
                          (notes, {"A": 24, "B": 110})):
        for col, w in widths.items():
            sheet.column_dimensions[col].width = w
    try:
        wb.save(path)
    except PermissionError:
        return None
    return path


def refresh() -> str:
    """Rebuild the workbook; a one-line note of where it went (or why it didn't). Never raises."""
    try:
        path = write_workbook()
    except Exception as e:  # noqa: BLE001 -- timings are a by-product; never fail the loop over them
        return f"stage timings not written: {e.__class__.__name__}: {e}"
    return (f"stage timings: {path}" if path
            else f"stage timings: {TIMINGS_FILE} is open in Excel, not refreshed (python -m evals.timings)")


if __name__ == "__main__":
    print(refresh())
