"""Consolidated token usage and estimated cost across every agent.

Each Gemini-using agent appends one row per call to its own
data/token_usage.xlsx (same columns everywhere, see any agent's
app/token_tracker.py), and so does the eval loop for its OpenAI judge calls
(evals/token_tracker.py, agent "evals"). This module stacks those logs,
prices each row, and writes data/token_costs.xlsx:

- All calls:  every row from every agent, with Agent and Est. Cost (USD)
- By run:     totals per orchestrator run and agent (Run ID from WORKFLOW_RUN_ID)
- Evaluation: evaluation only -- the judge's OpenAI calls and the regression
              check's Gemini re-runs (Run ID eval-*), per eval run, kind and stage
  Both have a Started column (the date each run began), and a Run ID reused later (the
  same commit's regression check on another day) gets one set of rows per check.
- By agent:   totals per agent, stage and model
- By day:     totals per day, including the Google Search grounding charge

The workbook is rebuilt from the agents' logs every time, never appended to,
so it can't drift from them or double-count. Costs are estimates: they use
the list prices in config.PRICES_PER_M_TOKENS and assume no other use of the
same Google Cloud project (which shares the daily free grounding allowance).
"""

import csv
from collections import defaultdict

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from . import config

_TOKEN_COLUMNS = ["Date", "Time", "Stage", "Method", "Model", "Report", "Question",
                  "Input Tokens", "Output Tokens", "Total Tokens", "Run ID"]


def _int(v) -> int:
    """`v` as an int (0 if blank or not a number)."""
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _row_cost(model: str, tokens_in: int, tokens_out: int) -> float | None:
    """Estimated USD for one call from PRICES_PER_M_TOKENS (None if the model isn't priced)."""
    price = config.PRICES_PER_M_TOKENS.get(model or "")
    return None if price is None else (tokens_in * price[0] + tokens_out * price[1]) / 1_000_000


def load_calls() -> list[dict]:
    """Every logged LLM call (Gemini, and the evals' OpenAI judge), from every log and parked CSV."""
    calls = []
    for agent, path in config.TOKEN_LOGS.items():
        raw = []
        if path.exists():
            rows = list(load_workbook(path, read_only=True).active.iter_rows(values_only=True))
            raw += rows[1:]  # header may predate the Run ID column, so read by position
        pending = path.with_name("token_usage_pending.csv")  # rows parked while the xlsx was open in Excel
        if pending.exists():
            with open(pending, newline="", encoding="utf-8") as f:
                raw += list(csv.reader(f))
        for r in raw:
            if not r or not r[0]:
                continue
            d = dict(zip(_TOKEN_COLUMNS, list(r) + [None] * (len(_TOKEN_COLUMNS) - len(r))))
            tin, tout = _int(d["Input Tokens"]), _int(d["Output Tokens"])
            calls.append({
                "Agent": agent, "Date": str(d["Date"]), "Time": str(d["Time"] or ""), "Run ID": d["Run ID"] or "",
                "Stage": d["Stage"] or "", "Method": d["Method"] or "", "Model": d["Model"] or "",
                "Report": d["Report"] or "", "Question": d["Question"] or "",
                "Input Tokens": tin, "Output Tokens": tout, "Total Tokens": tin + tout,
                "Grounded": d["Method"] == "google_search",
                "Est. Cost (USD)": _row_cost(d["Model"], tin, tout),
            })
    calls.sort(key=lambda c: (c["Date"], c["Time"]))
    return calls


def _grounding_rule(model: str) -> tuple[str, dict] | None:
    """The Google Search grounding rule matching `model`: (model family prefix, rule), or None."""
    for prefix, rule in config.GROUNDING_RULES.items():
        if (model or "").startswith(prefix):
            return prefix, rule
    return None


def _grounding_cost_by_day(calls: list[dict]) -> dict[str, float]:
    """USD charged per day for grounded prompts beyond the free allowance.

    The allowance is per day for Gemini 2.5 and per month for Gemini 3+, so
    each model family's prompts are counted through its own period in date
    order, and a prompt is charged on the day it pushed the count past free."""
    used: dict[tuple, int] = defaultdict(int)
    charge: dict[str, float] = defaultdict(float)
    for c in calls:  # already sorted by date and time
        found = c["Grounded"] and _grounding_rule(c["Model"])
        if not found:
            continue
        family, rule = found
        period = c["Date"] if rule["period"] == "day" else c["Date"][:7]
        used[(family, period)] += 1
        if used[(family, period)] > rule["free"]:
            charge[c["Date"]] += rule["usd_per_1000"] / 1000
    return charge


def _totals(calls: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """Group `calls` by `keys` and total each group's calls, tokens, grounded prompts and
    cost; returns one dict per group (keys' values + totals).
    """
    groups: dict[tuple, dict] = {}
    for c in calls:
        k = tuple(c[x] for x in keys)
        g = groups.setdefault(k, {**dict(zip(keys, k)), "Calls": 0, "Input Tokens": 0, "Output Tokens": 0,
                                  "Total Tokens": 0, "Grounded Prompts": 0, "Est. Cost (USD)": 0.0,
                                  "Unpriced Calls": 0})
        g["Calls"] += 1
        for t in ("Input Tokens", "Output Tokens", "Total Tokens"):
            g[t] += c[t]
        g["Grounded Prompts"] += c["Grounded"]
        if c["Est. Cost (USD)"] is None:
            g["Unpriced Calls"] += 1
        else:
            g["Est. Cost (USD)"] += c["Est. Cost (USD)"]
    return list(groups.values())


RUN_GAP_HOURS = 6   # a Run ID's calls this far apart are separate runs (a regression version checked again)


def _with_start_dates(calls: list[dict]) -> list[dict]:
    """`calls` (sorted by date and time) each copied with "Started": the date its run began. A Run ID
    reused later, e.g. eval-commit-23507b2 when the same commit is checked again days later, starts a
    new run after a gap of RUN_GAP_HOURS, so each check gets its own row; a run past midnight keeps
    its start date. Calls without a Run ID start on their own date."""
    import datetime
    out, last, start = [], {}, {}
    for c in calls:
        try:
            when = datetime.datetime.fromisoformat(f"{c['Date'][:10]} {c['Time'] or '00:00:00'}")
        except ValueError:
            out.append({**c, "Started": c["Date"]})
            continue
        rid = c["Run ID"]
        if not rid:
            out.append({**c, "Started": c["Date"]})
            continue
        if rid not in last or when - last[rid] > datetime.timedelta(hours=RUN_GAP_HOURS):
            start[rid] = c["Date"]
        last[rid] = when
        out.append({**c, "Started": start[rid]})
    return out


def run_summary(run_id: str, calls: list[dict] | None = None) -> list[dict]:
    """Per agent and stage totals for one orchestrator run."""
    calls = load_calls() if calls is None else calls
    return _totals([c for c in calls if c["Run ID"] == run_id], ("Agent", "Stage", "Model"))


def evaluation_calls(calls: list[dict]) -> list[dict]:
    """The evaluation's calls: the judge's (agent "evals") and the regression
    check's Gemini re-runs of the agents (Run ID eval-<version>)."""
    return [{"Kind": "judge (OpenAI)" if c["Agent"] == "evals" else "regression re-run (Gemini)", **c}
            for c in calls if c["Agent"] == "evals" or str(c["Run ID"]).startswith("eval-")]


def evaluation_breakdown(run_ids, since: str, calls: list[dict] | None = None) -> list[str]:
    """Markdown lines: one eval loop's token cost by kind (OpenAI judge /
    Gemini re-runs), agent, stage and model, with subtotals and the total.
    `run_ids` are the loop's Run IDs (eval-<thread>, eval-<version>);
    `since` ("YYYY-MM-DD HH:MM:SS", when the loop started) leaves out earlier
    loops that used the same Run ID."""
    calls = load_calls() if calls is None else calls
    mine = [c for c in evaluation_calls(calls)
            if c["Run ID"] in run_ids and f"{c['Date']} {c['Time']}" >= since]
    if not mine:
        return ["No evaluation calls were logged for this loop."]
    rows = _totals(mine, ("Kind", "Agent", "Stage", "Model"))

    def cost(g):
        """A group's cost as "$0.1234", noting unpriced calls."""
        return f"${g['Est. Cost (USD)']:.4f}" + (f" (+{g['Unpriced Calls']} unpriced)" if g["Unpriced Calls"] else "")

    def line(label, g, bold=False):
        """One markdown table row for group `g` under `label` (cost in bold if `bold`)."""
        b = "**" if bold else ""
        return (f"| {label} | {g['Calls']:,} | {g['Input Tokens']:,} | {g['Output Tokens']:,} | "
                f"{b}{cost(g)}{b} |")

    lines = ["| Kind / agent / stage / model | Calls | Input tokens | Output tokens | Est. cost (USD) |",
             "|---|---|---|---|---|"]
    for kind in sorted({g["Kind"] for g in rows}):
        sub = sorted((g for g in rows if g["Kind"] == kind), key=lambda g: (g["Agent"], g["Stage"]))
        for g in sub:
            lines.append(line(f"{kind} · {g['Agent']} · {g['Stage']} · {g['Model']}", g))
        lines.append(line(f"**{kind}: subtotal**", _totals([c for c in mine if c["Kind"] == kind], ())[0], bold=True))
    lines.append(line("**Total**", _totals(mine, ())[0], bold=True))
    return lines


def write_workbook(calls: list[dict] | None = None):
    """Rebuild data/token_costs.xlsx from every log (sheets By run, Evaluation, By agent,
    By day, All calls, Notes). Returns its path, or None if it's open in Excel.
    """
    calls = load_calls() if calls is None else calls
    grounding = _grounding_cost_by_day(calls)
    by_day = _totals(calls, ("Date",))
    for g in by_day:
        usd = grounding.get(g["Date"], 0.0)
        g["Grounding Charge (USD)"] = usd
        g["Day Total (USD)"] = g["Est. Cost (USD)"] + usd
    # One row per run, by the date it started: a Run ID used again later (a regression version checked
    # on another day) gets its own rows, so each check's cost matches its report.
    started = _with_start_dates(calls)
    sheets = {
        "By run": sorted(_totals([c for c in started if c["Run ID"]], ("Started", "Run ID", "Agent")),
                         key=lambda g: (g["Run ID"], g["Started"], g["Agent"])),
        "Evaluation": sorted(_totals(evaluation_calls(started), ("Started", "Run ID", "Kind", "Agent", "Stage", "Model")),
                             key=lambda g: (g["Started"], g["Run ID"], g["Kind"], g["Agent"], g["Stage"])),
        "By agent": sorted(_totals(calls, ("Agent", "Stage", "Model")), key=lambda g: (g["Agent"], g["Stage"])),
        "By day": sorted(by_day, key=lambda g: g["Date"]),
        "All calls": [{k: v for k, v in c.items() if k != "Grounded"} for c in calls],
    }
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        if not rows:
            ws.append(["(no rows yet)"])
            continue
        header = list(rows[0])
        ws.append(header)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for r in rows:
            ws.append([r[h] for h in header])
        for col, h in enumerate(header, start=1):
            if "USD" in h:
                for (cell,) in ws.iter_rows(min_row=2, min_col=col, max_col=col):
                    cell.number_format = "$#,##0.0000"
            elif "Tokens" in h:
                for (cell,) in ws.iter_rows(min_row=2, min_col=col, max_col=col):
                    cell.number_format = "#,##0"
        ws.freeze_panes = "A2"
    note = wb.create_sheet("Notes")
    for line in [
        "Estimated cost from list prices (orchestrator/app/config.py: PRICES_PER_M_TOKENS, GROUNDING_RULES), "
        "from ai.google.dev/gemini-api/docs/pricing (2026-10-09 / 2026-10-13) and, for the OpenAI judge, "
        "DeepEval's model price table.",
        "Evaluation sheet: Run ID eval-<thread or timestamp> is an eval loop's judging of a workflow run; "
        "eval-<version> (e.g. eval-commit-e47e492) is a dev or regression-set check: its Gemini re-runs and their judging. "
        f"Started (By run, Evaluation) is the date a run began: a Run ID used again after {RUN_GAP_HOURS} hours "
        "(the same commit checked on another day) gets separate rows, one per check. "
        "OpenAI judge calls are logged from 2026-10-28; earlier evaluations show only their Gemini re-runs.",
        "Input tokens include tool-use tokens (search results, URL context pages); output tokens include thinking.",
        "Grounding charge assumes nothing else used the same Google Cloud project's free allowance "
        "(per day for Gemini 2.5, per month for Gemini 3+).",
        "Rows logged before 2026-10-13 have no Run ID, and their counts exclude tool-use/thinking tokens.",
        "Rebuilt from each agent's data/token_usage.xlsx on every run -- edit those, not this file.",
    ]:
        note.append([line])
    config.COST_WORKBOOK.parent.mkdir(parents=True, exist_ok=True)
    try:
        wb.save(config.COST_WORKBOOK)
        return config.COST_WORKBOOK
    except PermissionError:  # open in Excel: skip this refresh; the next one catches up
        return None


def markdown_for_run(run_id: str, calls: list[dict] | None = None) -> list[str]:
    """Markdown lines: one workflow run's Gemini cost by agent, stage and model, with the total."""
    rows = run_summary(run_id, calls)
    if not rows:
        return ["No Gemini calls were logged for this run."]
    lines = ["| Agent | Stage | Model | Calls | Input tokens | Output tokens | Est. cost (USD) |",
             "|---|---|---|---|---|---|---|"]
    for g in sorted(rows, key=lambda g: (g["Agent"], g["Stage"])):
        cost = f"${g['Est. Cost (USD)']:.4f}" + (f" (+{g['Unpriced Calls']} unpriced)" if g["Unpriced Calls"] else "")
        lines.append(f"| {g['Agent']} | {g['Stage']} | {g['Model']} | {g['Calls']} | {g['Input Tokens']:,} | "
                     f"{g['Output Tokens']:,} | {cost} |")
    total = sum(g["Est. Cost (USD)"] for g in rows)
    grounded = sum(g["Grounded Prompts"] for g in rows)
    lines += ["", f"**Total: {sum(g['Calls'] for g in rows)} Gemini calls, "
                  f"{sum(g['Total Tokens'] for g in rows):,} tokens, est. ${total:.4f}**"
              + (f" + {grounded} Google Search grounded prompts (charged only beyond the free allowance: "
                 f"see the By day sheet in {config.COST_WORKBOOK.name})" if grounded else "")]
    return lines
