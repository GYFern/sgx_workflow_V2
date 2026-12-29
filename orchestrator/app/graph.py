"""The LangGraph workflow wiring the five agents together, with five human
touchpoints.

    weekly:   search -> shortlist -> await_shortlist_approval -> extract ─┐   HUMAN: keep/drop/add companies
    research: (one company you name) ─────────────────────────────────────┤
                                              v
                                   check_documents <──────────┐
                                     │ any report missing?    │
                                     ├─ yes -> await_uploads ─┘   HUMAN: upload a missing/outdated report, or skip
                                     v
                      weekly only: await_ingest_approval          HUMAN: confirm which companies to ingest (cost)
                                     v
        register -> ingest (Research_Agent_V3: build the knowledge bundle) -> summarise -> analyse
                                                                │
                                                       await_approval      HUMAN: approve watchlist
                                                                │
                                                        update_watchlist -> finish

Each company carries a status through the stages (shortlisted -> ready ->
registered -> ingested -> summarised -> analysed -> approved),
or `missing`, `outdated`, `skipped`, `failed` or `declined`. A stage only works on the
companies the previous stage passed on, so one company's failure doesn't
stop the rest.

The human touchpoints are LangGraph interrupts. The workflow's state is
saved to a SQLite checkpoint, so a paused workflow can be resumed days later
from a new terminal (`python -m app.main resume ...`).
"""

import datetime
import functools
import operator
import os
import sqlite3
import subprocess
from typing import Annotated, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import agents, config, costs
from .tracing import enabled as tracing_enabled, unit

RECOMMENDED_VERDICTS = ("Buy", "Watchlist")


class State(TypedDict, total=False):
    thread_id: str
    mode: str                       # "weekly" or "research"
    stub: list[str]                 # stages to fake (see config.STAGES)
    top_n: int
    search_run: str                 # the flagged.csv the shortlist came from
    alternates: dict[str, dict]     # next-ranked new flagged stocks, offered at the shortlist checkpoint
    companies: dict[str, dict]      # ticker -> {ticker, company, folder, status, ...}
    approved_by: str
    evals: list[str]                # this run's --evals words (config.EVAL_OPTIONS), overriding .env
    log: Annotated[list[str], operator.add]


# ----------------------------------------------------------------- helpers

@unit("human.decision", inputs=lambda a: {"checkpoint": a["checkpoint"], "thread_id": a["thread_id"],
                                          "offered": a["offered"]},
      outputs=lambda decision: decision)
def _record_decision(checkpoint: str, thread_id: str, offered: list[dict], decision: dict) -> dict:
    """Your answer at a checkpoint, traced as a human label for the eval
    pipeline (evals/human.py): what was offered and what you decided."""
    return decision


def _stubbed(state: State, stage: str) -> bool:
    """Whether `stage` is faked in this run (--stub / --dry-run)."""
    return stage in state.get("stub", [])


def _log_dir(state: State):
    """This run's output folder, orchestrator/output/<thread id>."""
    return config.OUTPUT_DIR / state["thread_id"]


def _with(state: State, *statuses: str) -> list[dict]:
    """The run's companies whose status is one of `statuses`."""
    return [c for c in state.get("companies", {}).values() if c["status"] in statuses]


def _set(companies: dict, ticker: str, **fields) -> dict:
    """A copy of `companies` with `fields` updated on `ticker`'s entry."""
    return {**companies, ticker: {**companies[ticker], **fields}}


def _run_stage(state: State, stage: str, args: list[str], cwd, tickers: list[str]) -> tuple[float, str]:
    """Run one agent over `tickers`; returns (start time, log line)."""
    since = agents.now()
    if not tickers:
        # Never call an agent with an empty --only: they read that as "every company".
        return since, f"{stage}: no companies left to process"
    if _stubbed(state, stage):
        return since, f"[stub] {stage}: would run `python {' '.join(args)}` for {', '.join(tickers)}"
    ok, log_path = agents.run(stage, args, cwd, _log_dir(state), tickers)
    took = agents.duration(agents.now() - since)
    return since, f"{stage}: exit {'ok' if ok else 'with errors'} in {took} for {len(tickers)} companies (log: {log_path})"


def _finish_stage(state: State, stage: str, items: list[dict], found: dict, new_status: str, line: str) -> dict:
    """Move each company to `new_status` if its output was found, else to failed."""
    companies = dict(state["companies"])
    for c in items:
        if c["ticker"] in found:  # not `if found.get(...)`: ingest records no extra fields ({})
            companies = _set(companies, c["ticker"], status=new_status, **found[c["ticker"]])
        else:
            companies = _set(companies, c["ticker"], status="failed",
                             reason=f"{stage} produced no output (see output/{state['thread_id']}/{stage}.log)")
    return {"companies": companies, "log": [line]}


# ------------------------------------------------------------ weekly entry

def search(state: State) -> dict:
    """Node: run search_agent (unless stubbed) and load its newest flagged.csv.
    Returns the state update (screen rows, log line); raises if the agent fails.
    """
    if _stubbed(state, "search"):
        line = "[stub] search: using the newest existing search_agent run"
    else:
        ok, log_path = agents.run("search", ["-m", "app.main"], config.SEARCH_AGENT_DIR, _log_dir(state))
        if not ok:
            raise RuntimeError(f"search_agent failed; see {log_path}")
        line = "search: screened SGX"
    path, _ = agents.latest_flagged()
    if path is None:
        raise RuntimeError("no search_agent output to shortlist from")
    return {"search_run": str(path), "log": [f"{line} -> {path}"]}


def _from_screen(r: dict) -> dict:
    """A company entry (status "shortlisted") from one flagged.csv row."""
    return {"ticker": r["ticker"], "company": r["name"], "folder": agents.folder_name(r["name"]),
            "status": "shortlisted", "screen_rank": r["rank"], "screen_score": r["score"],
            "criteria_met": r.get("criteria_met", "")}


def shortlist(state: State) -> dict:
    """Top N flagged stocks not already researched or on the watchlist, plus
    the next N as alternates for the shortlist checkpoint."""
    _, rows = agents.latest_flagged()
    skip = agents.tracked_tickers() | agents.watchlist_tickers()
    eligible = [r for r in rows if r["ticker"] not in skip]
    n = state.get("top_n", config.TOP_N)
    companies = {r["ticker"]: _from_screen(r) for r in eligible[:n]}
    alternates = {r["ticker"]: _from_screen(r) for r in eligible[n:2 * n]}
    return {"companies": companies, "alternates": alternates,
            "log": [f"shortlist: {', '.join(companies) or 'nothing new'} "
                    f"(skipped {len(skip)} already researched or on the watchlist)"]}


def await_shortlist_approval(state: State) -> dict:
    """HUMAN TOUCHPOINT: approve the shortlist before anything is downloaded.
    Keep any shortlisted company or alternate, and add companies of your own
    (`resume --add` looks up their name and folder and passes them in)."""
    shown = ("ticker", "company", "screen_rank", "screen_score", "criteria_met")
    answer = interrupt({
        "type": "approve_shortlist",
        "message": "Approve the companies to research; their annual reports are downloaded next. "
                   "--approve keeps shortlisted companies or alternates, --add brings in any other SGX "
                   "ticker. Companies not approved or added are dropped from this run.",
        "companies": [{k: c[k] for k in shown} for c in state.get("companies", {}).values()],
        "alternates": [{k: c[k] for k in shown} for c in state.get("alternates", {}).values()],
    }) or {}
    offered = {**state.get("alternates", {}), **state.get("companies", {})}
    kept = [t for t in answer.get("approve", []) if t in offered]
    companies = {t: offered[t] for t in kept}
    added = [c["ticker"] for c in answer.get("add", []) if c["ticker"] not in companies]
    for c in answer.get("add", []):
        companies.setdefault(c["ticker"], {**c, "status": "shortlisted", "added_by_you": True})
    _record_decision("shortlist", state["thread_id"],
                     [{**{k: c[k] for k in shown}, "alternate": t not in state.get("companies", {})}
                      for t, c in offered.items()],
                     {"kept": kept, "added": added,
                      "dropped": [t for t in offered if t not in kept]})
    return {"companies": companies,
            "log": [f"shortlist approval: kept {kept or 'none'}, added {added or 'none'}"]}


def extract(state: State) -> dict:
    """Node: run the extraction agent for the shortlisted companies and record what it
    found per ticker (status, fiscal year, whether the report is outdated).
    """
    items = _with(state, "shortlisted")
    tickers = [c["ticker"] for c in items]
    since, line = _run_stage(state, "extract", ["-m", "app.main", "--only", ",".join(tickers)],
                             config.EXTRACTION_AGENT_DIR, tickers)
    manifest = {} if _stubbed(state, "extract") else agents.extraction_manifest(since)
    companies = dict(state["companies"])
    expected = expected_fiscal_year()
    for t in tickers:
        m = manifest.get(t, {})
        fy = int(m["fiscal_year"]) if (m.get("fiscal_year") or "").isdigit() else None
        companies = _set(companies, t, folder=m.get("folder") or companies[t]["folder"],
                         download=m.get("status", "not run"), fiscal_year=fy,
                         # A report older than the latest one counts as a failed download.
                         outdated=fy is not None and fy < expected)
    return {"companies": companies, "log": [line]}


def expected_fiscal_year(today: datetime.date | None = None) -> int:
    """The newest fiscal year whose annual report should be out by now.
    December year-ends publish by April, so from May last year's report is
    due; before May, the year before's."""
    today = today or datetime.date.today()
    return today.year - 1 if today.month >= 5 else today.year - 2


# ------------------------------------------------- reports + human upload

def check_documents(state: State) -> dict:
    """Node: look in each company's report folder and set its status to ready, missing or
    outdated.
    """
    companies = dict(state["companies"])
    for c in _with(state, "shortlisted", "missing", "uploaded"):
        docs = agents.documents(c["folder"])
        if not docs:
            status = "missing"
        elif c["status"] == "shortlisted" and c.get("outdated"):
            status = "outdated"  # asked once; resuming without --skip accepts what's in the folder
        else:
            status = "ready"
        companies = _set(companies, c["ticker"], status=status, documents=[p.name for p in docs])
    return {"companies": companies}


def await_uploads(state: State) -> dict:
    """HUMAN TOUCHPOINT 1: upload a report the extraction agent couldn't get."""
    missing = _with(state, "missing", "outdated")
    expected = expected_fiscal_year()
    answer = interrupt({
        "type": "upload",
        "message": "These companies have no annual report, or only an outdated one. Save the latest report "
                   "(PDF, DOCX, ...) into the folder shown, then resume. Resuming without adding a newer report "
                   "continues with the outdated one; companies you list under --skip are dropped from this run.",
        "companies": [{"ticker": c["ticker"], "company": c["company"],
                       "folder": str(config.DOCS_ROOT_DIR / c["folder"]),
                       "issue": (f"only FY{c['fiscal_year']} found (FY{expected} expected)" if c["status"] == "outdated"
                                 else f"no report found (download: {c.get('download') or 'not attempted'})")}
                      for c in missing],
    }) or {}
    skip = {t.upper() for t in answer.get("skip", [])}
    companies = dict(state["companies"])
    for c in missing:
        companies = _set(companies, c["ticker"], status="skipped" if c["ticker"] in skip else "uploaded")
    _record_decision("upload", state["thread_id"],
                     [{"ticker": c["ticker"], "status": c["status"], "download": c.get("download", "")} for c in missing],
                     {"skipped": sorted(skip), "uploaded": [c["ticker"] for c in missing if c["ticker"] not in skip]})
    return {"companies": companies, "log": [f"upload: skipped {sorted(skip) or 'none'}; re-checking the rest"]}


def route_after_check(state: State) -> str:
    """Next node after check_documents: wait for uploads, ask to ingest (weekly runs),
    register (research runs), or finish when nothing is ready.
    """
    if _with(state, "missing", "outdated"):
        return "await_uploads"
    if not _with(state, "ready"):
        return "finish"
    # A research run was started by a person for a company they chose, so it
    # goes straight on; a weekly (scheduled) run must be confirmed first.
    return "await_ingest_approval" if state["mode"] == "weekly" else "register"


def await_ingest_approval(state: State) -> dict:
    """HUMAN TOUCHPOINT: confirm which companies to ingest. Ingestion is where
    a weekly run starts spending (about one Gemini call per report page), so
    an unattended scheduled run never gets past here on its own."""
    ready = _with(state, "ready")
    rows = [{"ticker": c["ticker"], "company": c["company"], **agents.ingest_estimate(c["ticker"], c["folder"])}
            for c in ready]
    answer = interrupt({
        "type": "approve_ingest",
        "message": "Approve the companies to ingest (build a knowledge bundle, then summarise and analyse). "
                   "Bundle building costs about one Gemini call per report page; companies not approved are "
                   "dropped from this run.",
        "companies": rows,
        "total_gemini_calls": sum(r["est_gemini_calls"] for r in rows),
    }) or {}
    approve = {t.upper() for t in answer.get("approve", [])}
    companies = dict(state["companies"])
    for c in ready:
        if c["ticker"] not in approve:
            companies = _set(companies, c["ticker"], status="declined", reason="not approved for ingestion")
    _record_decision("ingest", state["thread_id"], rows,
                     {"approved": sorted(approve), "declined": [c["ticker"] for c in ready if c["ticker"] not in approve]})
    return {"companies": companies,
            "log": [f"ingest approval: approved {sorted(approve) or 'none'} for ingestion"]}


def route_after_ingest_approval(state: State) -> str:
    """Next node after the ingest checkpoint: register if anything is ready, else finish."""
    return "register" if _with(state, "ready") else "finish"


# ----------------------------------------------------- research pipeline

def register(state: State) -> dict:
    """Node: add the ready companies to Research_Agent_V3/companies.csv (unless stubbed)
    and mark them registered.
    """
    items = _with(state, "ready")
    if _stubbed(state, "register"):
        line = f"[stub] register: would add {', '.join(c['ticker'] for c in items)} to Research_Agent_V3/companies.csv"
    else:
        added = agents.register_companies(items)
        line = f"register: added {', '.join(added) or 'none (all already listed)'} to Research_Agent_V3/companies.csv"
    companies = dict(state["companies"])
    for c in items:
        companies = _set(companies, c["ticker"], status="registered")
    return {"companies": companies, "log": [line]}


def ingest(state: State) -> dict:
    """Node: run V3's ingestion for the registered companies (with --force where a newer
    report was uploaded) and mark those with a bundle as ingested.
    """
    items = _with(state, "registered")
    stale = [c["ticker"] for c in items if agents.needs_reingest(c["ticker"], c["folder"])]
    fresh = [c["ticker"] for c in items if c["ticker"] not in stale]
    lines = []
    for tickers, extra in ((fresh, []), (stale, ["--force"])):  # --force: a newer report was uploaded
        if tickers:
            _, line = _run_stage(state, "ingest", ["-m", "ingestion.fetch_and_ingest_batch", "--only",
                                                   ",".join(tickers), *extra], config.RESEARCH_AGENT_DIR, tickers)
            lines.append(line)
    found = {c["ticker"]: {} for c in items if _stubbed(state, "ingest") or agents.has_bundle(c["ticker"])}
    return _finish_stage(state, "ingest", items, found, "ingested", "; ".join(lines))


def summarise(state: State) -> dict:
    """Node: run the summary agent for the ingested companies and record each one's
    summary_report.md.
    """
    items = _with(state, "ingested")
    tickers = [c["ticker"] for c in items]
    since, line = _run_stage(state, "summary", ["-m", "app.main", "--only", ",".join(tickers), "--summarise"],
                             config.SUMMARY_AGENT_DIR, tickers)
    found = {}
    for t in tickers:
        path = None if _stubbed(state, "summary") else agents.summary_report(t, since)
        if path or _stubbed(state, "summary"):
            found[t] = {"summary_report": str(path or "")}
    return _finish_stage(state, "summary", items, found, "summarised", line)


def analyse(state: State) -> dict:
    """Node: run the analyst for the summarised companies and record each verdict
    (a fake Watchlist verdict when stubbed).
    """
    items = _with(state, "summarised")
    tickers = [c["ticker"] for c in items]
    since, line = _run_stage(state, "analyst", ["-m", "app.main", "--only", ",".join(tickers)],
                             config.ANALYST_AGENT_DIR, tickers)
    if _stubbed(state, "analyst"):
        found = {t: {"verdict": "Watchlist", "pillars_met": 2, "analysis_report": "", "stub_verdict": True}
                 for t in tickers}
    else:
        found = {t: a for t in tickers if (a := agents.analysis(t, since))}
    return _finish_stage(state, "analyst", items, found, "analysed", line)


def route_after_analyse(state: State) -> str:
    """Next node after analyse: the watchlist approval if anything was analysed, else finish."""
    return "await_approval" if _with(state, "analysed") else "finish"


# ------------------------------------------------- human watchlist approval

def await_approval(state: State) -> dict:
    """HUMAN TOUCHPOINT 2: approve which analysed companies join the watchlist."""
    analysed = _with(state, "analysed")
    answer = interrupt({
        "type": "approve_watchlist",
        "message": "Approve the companies to add to search_agent/watchlist.csv, which is screened every week. "
                   "Recommended = analyst verdict Buy or Watchlist; you may approve any analysed company.",
        "companies": [{"ticker": c["ticker"], "company": c["company"], "verdict": c["verdict"],
                       "pillars_met": c["pillars_met"], "recommended": c["verdict"] in RECOMMENDED_VERDICTS,
                       "analysis_report": c.get("analysis_report", ""), "stub": c.get("stub_verdict", False)}
                      for c in analysed],
    }) or {}
    approve = {t.upper() for t in answer.get("approve", [])}
    companies = dict(state["companies"])
    for c in analysed:
        companies = _set(companies, c["ticker"], status="approved" if c["ticker"] in approve else "declined")
    approved_by = answer.get("approved_by") or config.APPROVED_BY
    _record_decision("watchlist", state["thread_id"],
                     [{"ticker": c["ticker"], "verdict": c["verdict"], "pillars_met": c["pillars_met"],
                       "recommended": c["verdict"] in RECOMMENDED_VERDICTS} for c in analysed],
                     {"approved": sorted(approve), "declined": [c["ticker"] for c in analysed if c["ticker"] not in approve],
                      "approved_by": approved_by})
    out = {"companies": companies, "approved_by": approved_by,
           "log": [f"approval: {approved_by} approved {sorted(approve & set(companies)) or 'none'}"]}
    if answer.get("evals"):   # `resume ... --evals ...` at this step: added after any given at the start
        out["evals"] = [*state.get("evals", []), *answer["evals"]]
        out["log"].append(f"evaluation options for this run: {', '.join(answer['evals'])}")
    return out


def update_watchlist(state: State) -> dict:
    """Node: add the approved companies to search_agent/watchlist.csv (unless stubbed).
    Returns the state update with a log line.
    """
    items = _with(state, "approved")
    if not items:
        return {"log": ["watchlist: nothing approved"]}
    if _stubbed(state, "watchlist"):
        return {"log": [f"[stub] watchlist: would add {', '.join(c['ticker'] for c in items)} to search_agent/watchlist.csv"]}
    added = agents.add_to_watchlist(items, state.get("approved_by") or config.APPROVED_BY)
    return {"log": [f"watchlist: added {', '.join(added) or 'none (already on it)'} to search_agent/watchlist.csv"]}


def finish(state: State) -> dict:
    """Write output/<thread>/summary.md: every company's final status and the
    run's Gemini token usage and estimated cost; refresh data/token_costs.xlsx."""
    out = _log_dir(state)
    out.mkdir(parents=True, exist_ok=True)
    lines = [f"# Workflow run {state['thread_id']}", "",
             f"Mode: {state['mode']}" + (f" · stubbed stages: {', '.join(state['stub'])}" if state.get("stub") else ""),
             f"Finished: {datetime.datetime.now():%Y-%m-%d %H:%M}", "",
             "| Ticker | Company | Final status | Verdict | Notes |", "|---|---|---|---|---|"]
    for c in state.get("companies", {}).values():
        verdict = f"{c['verdict']} ({c['pillars_met']}/4)" if c.get("verdict") else ""
        lines.append(f"| {c['ticker']} | {c['company']} | {c['status']} | {verdict} | {c.get('reason', '')} |")
    timings = agents.run_timings(out)
    if timings:
        lines += ["", "## Stage timings", "", "| Stage | Started | Took | Companies | Result |", "|---|---|---|---|---|"]
        lines += [f"| {t['stage']} | {t['started']} | {t['duration']} | {t['companies']} | "
                  f"{'ok' if t['ok'] == 'True' else 'errors'} |" for t in timings]
        total = sum(float(t["seconds"]) for t in timings)
        lines += ["", f"Agents ran for {agents.duration(total)} in total (time waiting for you not included). "
                      f"Every run's timings: `data/stage_timings.csv`."]
    evaluation = _start_evaluation(state)
    if evaluation:
        lines += ["", "## Evaluation", "", evaluation]
    calls = costs.load_calls()
    lines += ["", "## Gemini token usage and estimated cost", "", *costs.markdown_for_run(state["thread_id"], calls)]
    lines += ["", "## Log", "", *[f"- {l}" for l in state.get("log", [])], ""]
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    workbook = costs.write_workbook(calls)
    return {"log": [f"finished -> {out / 'summary.md'}"
                    + (f"; costs -> {workbook}" if workbook else "; token_costs.xlsx is open, not refreshed")]}


def evaluation_options(state: State) -> dict:
    """What this run's automatic evaluation does: the .env defaults (EVALS_AFTER_WEEKLY,
    EVALS_REGRESSION, EVALS_SET_BASELINE_IF_PASS), then the run's own `--evals` words in the
    order given (state["evals"]; later words win). Returns {"run", "regress", "baseline_if_pass"}."""
    opts = {"run": config.EVALS_AFTER_WEEKLY, "regress": config.EVALS_REGRESSION,
            "baseline_if_pass": config.EVALS_SET_BASELINE_IF_PASS}
    for word in state.get("evals", []):
        if word == "off":
            opts["run"] = False
        elif word == "full":
            opts.update(run=True, regress=True, baseline_if_pass=False)
        elif word == "regress":
            opts.update(run=True, regress=True)
        elif word == "no-regress":   # no regression check, so no baseline either
            opts.update(run=True, regress=False, baseline_if_pass=False)
        elif word == "baseline-if-pass":   # a baseline comes only from a regression check
            opts.update(run=True, regress=True, baseline_if_pass=True)
        elif word == "no-baseline":
            opts.update(run=True, baseline_if_pass=False)
    if not opts["regress"]:   # e.g. EVALS_REGRESSION=false with EVALS_SET_BASELINE_IF_PASS=true
        opts["baseline_if_pass"] = False
    return opts


def _start_evaluation(state: State) -> str:
    """At the end of a weekly run, start the eval loop (evals/loop.py) for
    this thread in the background, so the command returns straight away, with the
    regression/baseline options from evaluation_options(). Skipped for dry runs, when
    tracing is off, or when turned off (EVALS_AFTER_WEEKLY=false or `--evals off`).
    Returns a line for summary.md."""
    opts = evaluation_options(state)
    if state["mode"] != "weekly":
        return ""
    if not opts["run"]:
        return "Not evaluated: turned off (`--evals off`)." if state.get("evals") else ""
    if set(state.get("stub", [])) >= set(config.STAGES):
        return "Not evaluated: dry run (every stage was faked)."
    if not tracing_enabled():
        return "Not evaluated: LangSmith tracing is off (no LANGSMITH_API_KEY)."
    thread = state["thread_id"]
    report = config.WORKFLOW_DIR / "evals" / "output" / thread / "report.md"
    log = _log_dir(state) / "evals.log"
    flags = ([] if opts["regress"] else ["--no-regress"]) + (["--set-baseline-if-pass"] if opts["baseline_if_pass"] else [])
    cmd = [config.PYTHON, "-m", "evals.loop", "--thread", thread, *flags]
    what = ("no regression-set checks" if not opts["regress"]
            else "regression-set checks; a unit that passes becomes its last known good version"
            if opts["baseline_if_pass"] else "regression-set checks; baselines left alone")
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            subprocess.Popen(cmd, cwd=config.WORKFLOW_DIR,
                             stdout=f, stderr=subprocess.STDOUT,
                             # PYTHONUNBUFFERED: write each line as it's printed, so evals.log shows
                             # the loop's steps in order instead of all at the end.
                             env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
                             # CREATE_NO_WINDOW, not DETACHED_PROCESS: a detached process has no console,
                             # so each Python it starts (evals/regress.py) would pop up a window.
                             creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    except Exception as e:  # noqa: BLE001 -- evaluation must never fail the workflow
        return f"Evaluation couldn't start: {e.__class__.__name__}: {e}"
    again = " ".join(["python -m evals.loop --thread", thread, *flags])
    return (f"Evaluation started in the background (GPT-5.6-luna judge, LangSmith project "
            f"`{os.environ.get('LANGSMITH_PROJECT', '')}`; {what}). Report when done: `{report}` "
            f"(progress: `{log}`). Run it again any time with `{again}` in `sgx_workflow/`.")


# ------------------------------------------------------------------ graph

def _cancellable(fn):
    """Check for `cancel` before every stage (agents.run also checks while an
    agent is running), so a cancelled run never starts another stage."""
    @functools.wraps(fn)
    def node(state: State) -> dict:
        """Stop if the run was cancelled, else run the wrapped node."""
        agents.check_cancelled(state["thread_id"])
        return fn(state)
    return node


def build():
    """The workflow graph: every node (each checking for cancellation first), its edges
    and routes, compiled with the SQLite checkpointer.
    """
    g = StateGraph(State)
    for name, fn in [("search", search), ("shortlist", shortlist),
                     ("await_shortlist_approval", await_shortlist_approval), ("extract", extract),
                     ("check_documents", check_documents), ("await_uploads", await_uploads),
                     ("await_ingest_approval", await_ingest_approval),
                     ("register", register), ("ingest", ingest),
                     ("summarise", summarise), ("analyse", analyse), ("await_approval", await_approval),
                     ("update_watchlist", update_watchlist), ("finish", finish)]:
        g.add_node(name, _cancellable(fn))

    g.add_conditional_edges(START, lambda s: "search" if s["mode"] == "weekly" else "check_documents",
                            ["search", "check_documents"])
    g.add_edge("search", "shortlist")
    # Always stop at the shortlist checkpoint, even with nothing new: you may want to add companies.
    g.add_edge("shortlist", "await_shortlist_approval")
    g.add_conditional_edges("await_shortlist_approval", lambda s: "extract" if s["companies"] else "finish",
                            ["extract", "finish"])
    g.add_edge("extract", "check_documents")
    g.add_conditional_edges("check_documents", route_after_check,
                            ["await_uploads", "await_ingest_approval", "register", "finish"])
    g.add_edge("await_uploads", "check_documents")
    g.add_conditional_edges("await_ingest_approval", route_after_ingest_approval, ["register", "finish"])
    g.add_edge("register", "ingest")
    g.add_edge("ingest", "summarise")
    g.add_edge("summarise", "analyse")
    g.add_conditional_edges("analyse", route_after_analyse, ["await_approval", "finish"])
    g.add_edge("await_approval", "update_watchlist")
    g.add_edge("update_watchlist", "finish")
    g.add_edge("finish", END)

    config.CHECKPOINT_DB.parent.mkdir(parents=True, exist_ok=True)
    saver = SqliteSaver(sqlite3.connect(config.CHECKPOINT_DB, check_same_thread=False))
    return g.compile(checkpointer=saver), saver
