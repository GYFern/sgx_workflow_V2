"""Run and resume the investment workflow (see app/graph.py).

    python -m app.main weekly                         # screen -> top 5 new -> approve shortlist -> reports -> bundle -> summary -> analyst -> approve
    python -m app.main research --ticker QC7.SI       # start at the research agent (V3 bundle) for a company you uploaded a report for
    python -m app.main status                         # every run and what it's waiting for
    python -m app.main resume --thread <id> --skip C07.SI          # after uploading reports
    python -m app.main resume --thread <id> --approve F34.SI --add S68.SI   # shortlist: keep F34, add S68
    python -m app.main resume --thread <id> --approve 5E2.SI        # approve ingestion (weekly) or the watchlist
    python -m app.main retry --thread <id>            # re-run the stage that crashed
    python -m app.main cancel --thread <id>           # stop a run for good: waiting, stopped or still running

Add --dry-run to `weekly`/`research` to fake every stage that costs money or
edits another agent's files, or --stub ingest,summary,... to fake some.
"""

import argparse
import csv
import datetime
import os

from langgraph.types import Command

from . import agents, config, costs
from .graph import build
from .tracing import flush, metadata


def _cfg(thread_id: str) -> dict:
    """The LangGraph config selecting run `thread_id`'s checkpoint."""
    return {"configurable": {"thread_id": thread_id}}


def _pending(app, thread_id: str) -> dict | None:
    """What run `thread_id` is waiting for at a checkpoint (the interrupt's payload), or None."""
    state = app.get_state(_cfg(thread_id))
    return state.interrupts[0].value if state.interrupts else None


def show(app, thread_id: str) -> None:
    """Print where a run stands: finished, waiting for a person, or stopped."""
    state = app.get_state(_cfg(thread_id))
    pending = state.interrupts[0].value if state.interrupts else None
    print(f"\n=== run {thread_id}")
    for line in state.values.get("log", [])[-6:]:
        print(f"  - {line}")
    marker = agents.cancel_marker(thread_id)
    if marker.exists():
        print(f"\n  CANCELLED ({marker.read_text(encoding='utf-8').strip()}). Nothing more will run for it.")
    elif pending:
        print(f"\n  WAITING FOR YOU ({pending['type']}): {pending['message']}")
        for c in pending["companies"]:
            if pending["type"] == "approve_shortlist":
                print(_screen_line(c))
            elif pending["type"] == "upload":
                print(f"    - {c['ticker']} {c['company']}: {c['issue']}\n        folder: {c['folder']}")
            elif pending["type"] == "approve_ingest":
                cost = ("already ingested and up to date: no cost" if c["up_to_date"]
                        else f"~{c['est_gemini_calls']} Gemini calls ({c['pdf_pages']} PDF pages)")
                other = f" + {len(c['other_documents'])} non-PDF document(s), uncounted" if c["other_documents"] else ""
                print(f"    - {c['ticker']} {c['company']}: {cost}{other}\n        documents: {', '.join(c['documents'])}")
            else:
                rec = "RECOMMENDED" if c["recommended"] else "not recommended"
                stub = " [dry-run verdict]" if c.get("stub") else ""
                print(f"    - {c['ticker']} {c['company']}: {c['verdict']} ({c['pillars_met']}/4 pillars){stub} - {rec}"
                      + (f"\n        report: {c['analysis_report']}" if c.get("analysis_report") else ""))
        if pending["type"] == "approve_shortlist":
            if not pending["companies"]:
                print("    (nothing new in this screen)")
            if pending["alternates"]:
                print("\n  Alternates (next in the ranking; you can approve these too):")
                for c in pending["alternates"]:
                    print(_screen_line(c))
            print(f"\n  Then: python -m app.main resume --thread {thread_id} --approve TICKER,... [--add TICKER,...]"
                  f"\n        (--approve all keeps the whole shortlist; --approve none drops it)")
        elif pending["type"] == "upload":
            print(f"\n  Then: python -m app.main resume --thread {thread_id} [--skip TICKER,...]")
        else:
            if pending["type"] == "approve_ingest":
                print(f"\n  Total if all approved: ~{pending['total_gemini_calls']} Gemini calls for bundle building, "
                      f"plus summary and analyst calls per company.")
            print(f"\n  Then: python -m app.main resume --thread {thread_id} --approve TICKER,... (or --approve none)")
    elif state.next:
        print(f"\n  STOPPED before {state.next[0]} (a stage raised an error). "
              f"Fix it, then: python -m app.main retry --thread {thread_id}")
    else:
        print(f"\n  FINISHED -> {config.OUTPUT_DIR / thread_id / 'summary.md'}")


def _screen_line(c: dict) -> str:
    """One shortlist line for `c`: rank, ticker, company, screen score and criteria met."""
    return (f"    - #{c['screen_rank']} {c['ticker']} {c['company']}: {c['screen_score']}/5"
            + (f" ({c['criteria_met']})" if c.get("criteria_met") else ""))


def _sgx(ticker: str) -> str:
    """A ticker as Yahoo spells SGX ones: 's68' -> 'S68.SI'."""
    return ticker if "." in ticker else f"{ticker}.SI"


def _unmangle(ticker: str, offered: set[str]) -> str:
    """Undo PowerShell reading an unquoted ticker as a number: 5E2 arrives as
    500, so 500.SI becomes 5E2.SI when 5E2.SI was offered and 500.SI wasn't."""
    code = ticker.removesuffix(".SI")
    if ticker in offered or not code.replace(".", "", 1).isdigit():
        return ticker
    for t in offered:
        try:
            if float(t.removesuffix(".SI")) == float(code):
                return t
        except ValueError:
            pass
    return ticker


def _invoke(app, payload, thread_id: str) -> None:
    """Run (or resume) the graph for `thread_id` with `payload`, as one LangSmith trace;
    prints where it stopped. Agents it starts may make paid calls.
    """
    # Each weekly/research/resume/retry call is one LangSmith trace, named
    # and tagged with the thread so a run's traces can be found together.
    # WORKFLOW_RUN_ID also tags the runs recorded in this process (your
    # checkpoint decisions), as it does for the agents' runs.
    os.environ["WORKFLOW_RUN_ID"] = thread_id
    cfg = {**_cfg(thread_id), "run_name": f"workflow {thread_id}", "tags": ["workflow"],
           "metadata": metadata(thread_id=thread_id, dry_run=thread_id.endswith("-dry"))}
    try:
        app.invoke(payload, cfg)
    except agents.Cancelled as e:
        print(f"\n  {e}; stopped.")
    except Exception as e:  # state is checkpointed before the failing stage; `retry` re-runs it
        print(f"\n  ERROR: {e.__class__.__name__}: {e}")
    show(app, thread_id)


def _stubs(args) -> list[str]:
    """The stages to fake from --dry-run / --stub; exits on an unknown stage name."""
    if args.dry_run:
        return list(config.STAGES)
    stubs = [s.strip() for s in (args.stub or "").split(",") if s.strip()]
    unknown = set(stubs) - set(config.STAGES)
    if unknown:
        raise SystemExit(f"unknown stage(s) {sorted(unknown)}; choose from {', '.join(config.STAGES)}")
    return stubs


def _company_for(ticker: str, company: str | None, folder: str | None) -> dict:
    """Company name and report folder: from the arguments, else V3's
    companies.csv, else Yahoo's name with the extraction agent's folder rule."""
    if config.COMPANIES_CSV.exists():
        with open(config.COMPANIES_CSV, newline="", encoding="utf-8") as f:
            known = {r["ticker"].strip().upper(): r for r in csv.DictReader(f)}
        if ticker in known:
            company = company or known[ticker]["company_name"]
            folder = folder or known[ticker]["folder"]
    if not company:
        import yfinance as yf
        info = yf.Ticker(ticker).info
        company = info.get("longName") or info.get("shortName")
        if not company:
            raise SystemExit(f"Yahoo has no company for {ticker}; pass --company")
    return {"ticker": ticker, "company": company, "folder": folder or agents.folder_name(company),
            "status": "shortlisted"}


_EVALS_HELP = ("this run's automatic evaluation, overriding .env; words, later ones win: "
               + "; ".join(f"{k} = {v}" for k, v in config.EVAL_OPTIONS.items()))


def _evals(parts: list[str] | None) -> list[str]:
    """The `--evals` words ("no-regress,baseline-if-pass" and "no-regress baseline-if-pass" both
    work), lower-cased, in order; stops with a message on a word not in config.EVAL_OPTIONS."""
    words = [w.lower() for part in parts or [] for w in part.replace(",", " ").split()]
    unknown = [w for w in words if w not in config.EVAL_OPTIONS]
    if unknown:
        raise SystemExit(f"--evals: unknown {unknown}; use {', '.join(config.EVAL_OPTIONS)}")
    return words


def main() -> None:
    """Command line: weekly, research, resume, retry, cancel, costs and status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)

    for name in ("weekly", "research"):
        p = sub.add_parser(name)
        p.add_argument("--dry-run", action="store_true", help="fake every stage (no costs, no edits to other agents)")
        p.add_argument("--stub", help=f"comma-separated stages to fake: {', '.join(config.STAGES)}")
        if name == "weekly":
            p.add_argument("--top", type=int, default=config.TOP_N, help="companies to take from the screen")
            p.add_argument("--evals", nargs="+", help=_EVALS_HELP)
        else:
            p.add_argument("--ticker", required=True)
            p.add_argument("--company", help="defaults to companies.csv or Yahoo")
            p.add_argument("--folder", help="folder under 'Data_Reports_for Agents' (default: derived from the name)")

    p = sub.add_parser("resume")
    p.add_argument("--thread", required=True)
    # nargs="+": "A,B", "A, B" and "A B" all work -- PowerShell splits "A, B"
    # into separate arguments at the space.
    p.add_argument("--skip", nargs="+", help="upload step: tickers to drop instead of uploading a report")
    p.add_argument("--approve", nargs="+", help="approval steps: tickers to keep / ingest / add to the watchlist, "
                                                "'all' (shortlist step only) or 'none'")
    p.add_argument("--add", nargs="+", help="shortlist step: other SGX tickers to research in this run")
    p.add_argument("--approved-by", help=f"name recorded on the watchlist (default {config.APPROVED_BY})")
    p.add_argument("--evals", nargs="+", help="watchlist step: " + _EVALS_HELP)

    p = sub.add_parser("retry")
    p.add_argument("--thread", required=True)

    p = sub.add_parser("cancel", help="stop a run for good, whether it's waiting, stopped or running")
    p.add_argument("--thread", required=True)

    p = sub.add_parser("costs", help="Gemini token usage and estimated cost, per run or overall")
    p.add_argument("--thread", help="one run's breakdown by agent and stage")

    p = sub.add_parser("status")
    p.add_argument("--thread")

    args = parser.parse_args()
    app, saver = build()

    if getattr(args, "thread", None) and not app.get_state(_cfg(args.thread)).values:
        runs = sorted({c.config["configurable"]["thread_id"] for c in saver.list(None)})
        close = [t for t in runs if args.thread in t]
        if len(close) == 1:  # e.g. the timestamp without its "weekly-" prefix
            print(f"(using run {close[0]})")
            args.thread = close[0]
        else:
            raise SystemExit(f"there's no run called {args.thread}"
                             + (f"; did you mean {' or '.join(close)}?" if close else
                                "; see `python -m app.main status` for every run's thread id"))
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    if args.cmd in ("resume", "retry") and agents.cancel_marker(args.thread).exists():
        raise SystemExit(f"run {args.thread} was cancelled; start a new run instead")

    if args.cmd == "weekly":
        thread_id = f"weekly-{stamp}" + ("-dry" if args.dry_run else "")
        _invoke(app, {"thread_id": thread_id, "mode": "weekly", "stub": _stubs(args), "top_n": args.top,
                      "companies": {}, "evals": _evals(args.evals), "log": []}, thread_id)

    elif args.cmd == "research":
        ticker = args.ticker.strip().upper()
        company = _company_for(ticker, args.company, args.folder)
        thread_id = f"research-{ticker}-{stamp}" + ("-dry" if args.dry_run else "")
        _invoke(app, {"thread_id": thread_id, "mode": "research", "stub": _stubs(args),
                      "companies": {ticker: company}, "log": [f"research: started for {ticker} ({company['company']})"]},
                thread_id)

    elif args.cmd == "resume":
        pending = _pending(app, args.thread)
        if not pending:
            raise SystemExit(f"run {args.thread} isn't waiting for input (see `status --thread {args.thread}`)")
        split = lambda parts: [t.strip().upper() for t in ",".join(parts or []).split(",")
                               if t.strip() and t.strip().lower() != "none"]
        if args.evals and pending["type"] != "approve_watchlist":
            raise SystemExit("--evals applies at the watchlist step (or when starting: weekly --evals ...)")
        if args.add and pending["type"] != "approve_shortlist":
            raise SystemExit("--add only applies at the shortlist step")
        if pending["type"] == "approve_shortlist":
            if args.approve is None and not args.add:
                raise SystemExit("this run is waiting for shortlist approval; pass --approve TICKER,... "
                                 "(or all / none) and/or --add TICKER,...")
            shortlisted = [c["ticker"] for c in pending["companies"]]
            offered = set(shortlisted) | {c["ticker"] for c in pending["alternates"]}
            keep = list(dict.fromkeys(  # "all" = the whole shortlist; may be combined with alternates
                t for a in split(args.approve)
                for t in (shortlisted if a == "ALL" else [_unmangle(_sgx(a), offered)])))
            unknown = set(keep) - offered
            if unknown:
                raise SystemExit(f"{sorted(unknown)} weren't shortlisted or alternates; use --add for those")
            # Look added companies up now (V3's companies.csv, else Yahoo), so a
            # mistyped ticker stops here instead of failing a later stage.
            add = [_company_for(t, None, None) for t in dict.fromkeys(_sgx(t) for t in split(args.add))
                   if t not in keep]
            answer = {"approve": keep, "add": add}
        elif pending["type"] == "upload":
            if args.approve:
                raise SystemExit("this run is waiting for report uploads, not approval; use --skip (or nothing)")
            answer = {"skip": split(args.skip)}
        else:  # approve_ingest or approve_watchlist
            what = "ingestion approval" if pending["type"] == "approve_ingest" else "watchlist approval"
            if args.approve is None:
                raise SystemExit(f"this run is waiting for {what}; pass --approve TICKER,... or --approve none")
            offered = {c["ticker"] for c in pending["companies"]}
            unknown = set(split(args.approve)) - offered
            if unknown:
                raise SystemExit(f"{sorted(unknown)} weren't offered for {what}; choose from {sorted(offered)}")
            answer = {"approve": split(args.approve), "approved_by": args.approved_by or config.APPROVED_BY}
            if args.evals:
                answer["evals"] = _evals(args.evals)
        _invoke(app, Command(resume=answer), args.thread)

    elif args.cmd == "retry":
        if _pending(app, args.thread):
            raise SystemExit("this run is waiting for your input; use `resume`, not `retry`")
        _invoke(app, None, args.thread)

    elif args.cmd == "cancel":
        marker = agents.cancel_marker(args.thread)
        state = app.get_state(_cfg(args.thread))
        pending = _pending(app, args.thread)
        if marker.exists():
            raise SystemExit(f"run {args.thread} is already cancelled ({marker.read_text(encoding='utf-8').strip()})")
        if not pending and not state.next:
            raise SystemExit(f"run {args.thread} has already finished; there's nothing to cancel")
        where = (f"it had been waiting for you ({pending['type']}); that step is dropped" if pending
                 else f"it had reached stage {state.next[0]}")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"cancelled {datetime.datetime.now():%Y-%m-%d %H:%M:%S} {where}\n", encoding="utf-8")
        print(f"Cancelled run {args.thread} ({where}). Nothing more will run for it.")
        if not pending:
            print(f"If it's running in another terminal, it stops within {config.CANCEL_POLL_SECONDS} seconds "
                  f"(the agent it's running is stopped too) and starts no further stage.")

    elif args.cmd == "costs":
        calls = costs.load_calls()
        if args.thread:
            print(f"\n=== Gemini usage for run {args.thread}\n")
            print("\n".join(costs.markdown_for_run(args.thread, calls)))
        else:
            print("\n=== Gemini usage by agent (all time)\n")
            for g in sorted(costs._totals(calls, ("Agent",)), key=lambda g: g["Agent"]):
                print(f"  {g['Agent']:30} {g['Calls']:6,} calls {g['Total Tokens']:13,} tokens  "
                      f"est. ${g['Est. Cost (USD)']:.4f}")
            runs = sorted({c["Run ID"] for c in calls if c["Run ID"]})
            print(f"\n  Runs with tagged usage: {', '.join(runs) or 'none yet'}")
        path = costs.write_workbook(calls)
        print(f"\n  Workbook: {path or 'not refreshed -- token_costs.xlsx is open in Excel'}")

    elif args.cmd == "status":
        threads = [args.thread] if args.thread else sorted(
            {c.config["configurable"]["thread_id"] for c in saver.list(None)})
        if not threads:
            print("No workflow runs yet.")
        for t in threads:
            show(app, t)


if __name__ == "__main__":
    try:
        main()
    finally:
        flush()  # send queued LangSmith runs before exiting
