"""Write a run's flagged stocks as flagged.csv, its watchlist companies as
watchlist.csv, and both as report.md."""

import csv
import datetime
import pathlib

from . import config
from .screener import CRITERIA, CRITERIA_LABELS

COLUMNS = ["rank", "ticker", "name", "score", "criteria_met", "new_to_you", "new_since_last_run", "last_run",
           "price", "currency", "pe", "peg", "pb", "range_52w", "div_yield",
           "market_cap_sgd_b", "traded_value_sgd_m"]
WATCHLIST_COLUMNS = ["ticker", "name", "score", "criteria_met", "score_change", "flagged", "passes_floors",
                     "price", "price_change_pct", "last_run", "currency", "pe", "peg", "pb", "range_52w", "div_yield",
                     "market_cap_sgd_b", "traded_value_sgd_m", "approved_by", "approved_on"]


def _fmt(x, nd=2):
    """`x` for a CSV or report cell: "" for None, floats to `nd` decimals."""
    return "" if x is None else f"{x:.{nd}f}" if isinstance(x, float) else str(x)


def run_label(run_id: str | None) -> str:
    """A run folder name (2026-10-17_204744) as a day and time people read:
    "Fri 17 Oct 2026, 8:47pm". Returns the name unchanged if it isn't one."""
    if not run_id:
        return ""
    try:
        t = datetime.datetime.strptime(run_id, "%Y-%m-%d_%H%M%S")
    except ValueError:
        return run_id
    ampm = "am" if t.hour < 12 else "pm"
    return f"{t:%a} {t.day} {t:%b %Y}, {t.hour % 12 or 12}:{t:%M}{ampm}"


def previous_flagged(run_dir: pathlib.Path) -> tuple[set[str] | None, str | None]:
    """(tickers flagged by the most recent earlier run, that run's folder
    name), or (None, None) on a first run."""
    earlier = sorted(p for p in config.OUTPUT_DIR.glob("*/flagged.csv") if p.parent != run_dir)
    if not earlier:
        return None, None
    with open(earlier[-1], newline="", encoding="utf-8") as f:
        return {r["ticker"] for r in csv.DictReader(f)}, earlier[-1].parent.name


def previous_watchlist(run_dir: pathlib.Path) -> tuple[dict[str, dict], str | None]:
    """(the most recent earlier run's watchlist rows by ticker, that run's
    folder name), for score and price changes since then; ({}, None) if none."""
    earlier = sorted(p for p in config.OUTPUT_DIR.glob("*/watchlist.csv") if p.parent != run_dir)
    if not earlier:
        return {}, None
    with open(earlier[-1], newline="", encoding="utf-8") as f:
        return {r["ticker"]: r for r in csv.DictReader(f)}, earlier[-1].parent.name


def _write(rows: list[dict], columns: list[str], path: pathlib.Path) -> None:
    """Write `rows` to the CSV at `path` with `columns` (prices to 4 decimals, others to 2)."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            # Prices keep 4 decimals: SGX trades in half-cents (0.525), and the
            # next run's price change is computed from this file.
            w.writerow({**{k: _fmt(r.get(k), 4 if k == "price" else 2) for k in columns},
                        "criteria_met": "; ".join(CRITERIA_LABELS[c] for c in r["criteria_met"])})


def write_csv(rows: list[dict], path: pathlib.Path) -> None:
    """Write the flagged stocks to flagged.csv."""
    _write(rows, COLUMNS, path)


def write_watchlist_csv(rows: list[dict], path: pathlib.Path) -> None:
    """Write the watchlist stocks' results to watchlist.csv."""
    _write(rows, WATCHLIST_COLUMNS, path)


def _mark(r: dict, c: str, v, nd=2) -> str:
    """Cell value `v` for column `c`, bold if that criterion is met for row `r`."""
    return f"**{_fmt(v, nd)}**" if c in r["criteria_met"] else _fmt(v, nd)


def _watchlist_section(rows: list[dict], missing: list[dict], previous_run: str | None) -> list[str]:
    """The report's Watchlist section: each watchlist stock's criteria and change since
    `previous_run`, plus those with no Yahoo data (`missing`). [] if there are none.
    """
    if not rows and not missing:
        return []
    compared = (f"The Change and Price change columns compare with the previous run, "
                f"**{run_label(previous_run)}**." if previous_run
                else "This is the first run with watchlist results, so there are no changes to show yet.")
    lines = [
        "## Watchlist",
        "",
        f"Every company in your watchlist (`search_agent/watchlist.csv`), whether or not it is flagged. {compared}",
        "",
        "| Ticker | Name | Met | Change | P/E | PEG | P/B | 52w pos % | Div yld % | Price | Price change | Flagged? |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        change = r.get("score_change")
        change = "" if change is None else "no change" if change == 0 else f"{change:+d}"
        pct = r.get("price_change_pct")
        status = "**yes**" if r["flagged"] else "no" if r["passes_floors"] else "no (below size/liquidity floors)"
        lines.append(
            f"| {r['ticker']} | {r['name']} | {r['score']}/5 | {change} | {_mark(r, 'pe', r['pe'], 1)} | "
            f"{_mark(r, 'peg', r['peg'])} | {_mark(r, 'pb', r['pb'])} | {_mark(r, 'range_52w', r['range_52w'], 0)} | "
            f"{_mark(r, 'div_yield', r['div_yield'], 1)} | {_fmt(r['price'], 3)} {r['currency'] or ''} | "
            f"{'' if pct is None else f'{pct:+.1f}%'} | {status} |")
    if missing:
        lines += ["", "No Yahoo data for: " + ", ".join(f"{e['ticker']} ({e.get('company_name', '')})" for e in missing)
                  + ". Check the ticker in `watchlist.csv`."]
    return lines + [""]


def write_report(rows: list[dict], universe_size: int, screened_size: int,
                 dropped: set[str], path: pathlib.Path, run_id: str,
                 watch_rows: list[dict] = (), watch_missing: list[dict] = (),
                 flagged_previous_run: str | None = None, watch_previous_run: str | None = None) -> None:
    """Write report.md: the screen's funnel, the flagged stocks (new since the last run
    marked) and the watchlist section.
    """
    yes = lambda b: "**new**" if b else ""
    since = (f"**New since last run** compares with the run on **{run_label(flagged_previous_run)}**."
             if flagged_previous_run else "This is the first run, so nothing is marked new since the last run.")
    lines = [
        f"# SGX valuation screen — {run_label(run_id)}",
        "",
        f"_Run folder: `output/{run_id}/`_",
        "",
        *_watchlist_section(list(watch_rows), list(watch_missing), watch_previous_run),
        "## Flagged stocks",
        "",
        f"Screened {screened_size} SGX stocks with market cap ≥ S${config.MIN_MARKET_CAP_SGD / 1e9:g}B "
        f"and average daily traded value ≥ S${config.MIN_TRADED_VALUE_SGD / 1e6:g}M "
        f"(from {universe_size} returned by Yahoo). **{len(rows)} meet at least "
        f"{config.MIN_CRITERIA} of the 5 Right Valuation criteria.**",
        "",
        "Criteria (Investment_Guidelines.docx): " + ", ".join(CRITERIA_LABELS[c] for c in CRITERIA) + ".",
        "Negative P/E and P/B count as not met.",
        since,
        "",
        "| # | Ticker | Name | Met | P/E | PEG | P/B | 52w pos % | Div yld % | New to you | New since last run |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['rank']} | {r['ticker']} | {r['name']} | {r['score']}/5 | {_mark(r, 'pe', r['pe'], 1)} | "
            f"{_mark(r, 'peg', r['peg'])} | {_mark(r, 'pb', r['pb'])} | {_mark(r, 'range_52w', r['range_52w'], 0)} | "
            f"{_mark(r, 'div_yield', r['div_yield'], 1)} | {yes(r['new_to_you'])} | {yes(r['new_since_last_run'])} |")
    lines += ["", "Bold values are the criteria each stock meets."]
    if dropped:
        lines += ["", f"No longer flagged since the last run ({run_label(flagged_previous_run)}): "
                      f"{', '.join(sorted(dropped))}."]
    lines += ["", "_A valuation flag is a prompt to research, not a buy signal — check the Right Numbers "
              "and Right Management before acting._", ""]
    path.write_text("\n".join(lines), encoding="utf-8")
