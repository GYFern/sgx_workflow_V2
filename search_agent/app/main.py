"""Screen SGX for stocks meeting at least MIN_CRITERIA Right Valuation criteria,
and report on every watchlist company.

    python -m app.main
"""

import csv
import datetime
import pathlib

from . import config
from .tracing import agent_run
from .screener import annotate, evaluate, fetch_quotes, fetch_universe, passes_floors, shortlist
from .writer import (previous_flagged, previous_watchlist, run_label, write_csv, write_report,
                     write_watchlist_csv)


def _tickers(path: pathlib.Path) -> list[dict]:
    """The rows with a ticker in the CSV at `path` ([] if the file doesn't exist)."""
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r.get("ticker", "").strip()]


def screen_watchlist(universe: list[dict], flagged: set[str],
                     run_dir: pathlib.Path) -> tuple[list[dict], list[dict], str | None]:
    """Every watchlist company's metrics, whatever its size or score.

    Stocks the screener already returned reuse that quote; the rest (e.g.
    below its market-cap cut) are fetched one by one. Returns (rows,
    watchlist entries Yahoo had no data for, the previous run compared
    against)."""
    entries = _tickers(config.WATCHLIST_CSV)
    if not entries:
        return [], [], None
    by_symbol = {q["symbol"]: q for q in universe}
    wanted = [e["ticker"].strip().upper() for e in entries]
    extra, missing = fetch_quotes([t for t in wanted if t not in by_symbol])
    annotate(extra)
    by_symbol.update({q["symbol"]: q for q in extra})

    previous, previous_run = previous_watchlist(run_dir)
    last_run = run_label(previous_run)
    rows = []
    for entry, ticker in zip(entries, wanted):
        if ticker not in by_symbol:
            continue
        q = by_symbol[ticker]
        r = evaluate(q, always_peg=True)
        r["approved_by"], r["approved_on"] = entry.get("approved_by", ""), entry.get("approved_on", "")
        r["passes_floors"] = passes_floors(q)
        r["flagged"] = ticker in flagged
        prev = previous.get(ticker)
        r["last_run"] = last_run
        if prev:
            r["score_change"] = r["score"] - int(prev["score"])
            if prev.get("price") and r["price"]:
                r["price_change_pct"] = (r["price"] / float(prev["price"]) - 1) * 100
        rows.append(r)
    rows.sort(key=lambda r: (-r["score"], r["ticker"]))
    return rows, [e for e, t in zip(entries, wanted) if t in missing], previous_run


def main() -> None:
    """Screen SGX stocks from Yahoo and write this run's flagged.csv, watchlist.csv and
    report.md under output/<timestamp>/. Stops if Yahoo returns no stocks.
    """
    run_id = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    run_dir = config.OUTPUT_DIR / run_id

    universe = fetch_universe()
    # Yahoo's screener sometimes returns nothing (an outage or rate limit,
    # e.g. 2026-10-17). Writing that as a normal run would flag nothing and
    # make the next run call every stock "new since last run", so stop here
    # with an error instead -- the orchestrator then halts at this stage.
    if len(universe) < config.MIN_UNIVERSE:
        raise SystemExit(f"Yahoo's screener returned only {len(universe)} SGX stocks (normally ~240) -- "
                         f"most likely a temporary Yahoo problem. Nothing was written; run again later.")
    annotate(universe)
    screened = [q for q in universe if passes_floors(q)]
    print(f"{len(universe)} SGX stocks from Yahoo, {len(screened)} pass the size/liquidity floors")

    rows = shortlist([evaluate(q) for q in screened])

    tracked = {r["ticker"] for r in _tickers(config.TRACKED_CSV)}
    previous, flagged_previous_run = previous_flagged(run_dir)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        r["new_to_you"] = r["ticker"] not in tracked
        r["new_since_last_run"] = previous is not None and r["ticker"] not in previous
        r["last_run"] = run_label(flagged_previous_run)
    dropped = (previous or set()) - {r["ticker"] for r in rows}

    watch_rows, watch_missing, watch_previous_run = screen_watchlist(universe, {r["ticker"] for r in rows}, run_dir)
    print(f"{len(watch_rows)} watchlist companies reported"
          + (f", no Yahoo data for {', '.join(e['ticker'] for e in watch_missing)}" if watch_missing else ""))

    run_dir.mkdir(parents=True, exist_ok=True)
    write_csv(rows, run_dir / "flagged.csv")
    write_watchlist_csv(watch_rows, run_dir / "watchlist.csv")
    write_report(rows, len(universe), len(screened), dropped, run_dir / "report.md", run_id,
                 watch_rows, watch_missing, flagged_previous_run, watch_previous_run)
    print(f"{len(rows)} flagged -> {run_dir}")


if __name__ == "__main__":
    with agent_run("search_agent"):  # LangSmith root run (app/tracing.py)
        main()
