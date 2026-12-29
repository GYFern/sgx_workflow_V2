"""Cross-ticker summary written to Excel after a batch of research reports.

reports/<TICKER>_<YYYY-MM-DD_HHMMSS>.md stays the detailed, markdown record -- and what gets
handed to a downstream agent in the larger Search -> Research -> Investment
-> Trader workflow, since markdown is what the rest of this pipeline (OKF
bundles, citations, quick-mode's heading splitter) already reads and
writes. This dashboard is a human-facing rollup only: one row per ticker,
built for skimming/sorting many tickers at a glance, which a flat
per-ticker markdown file can't give you -- it is not meant to replace the
markdown reports or be read by another agent.
"""

import pathlib

from openpyxl import Workbook

_COLUMNS = [
    "Ticker", "Company", "P/E (trailing)", "P/B", "Dividend Yield %", "52wk Position %",
    "Qualitative: RAG", "Qualitative: Web Search", "Report", "Generated",
]


def _week52_position(info: dict) -> float | None:
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    low, high = info.get("fiftyTwoWeekLow"), info.get("fiftyTwoWeekHigh")
    if price is None or low is None or high is None or high == low:
        return None
    return round((price - low) / (high - low) * 100, 1)


def build_dashboard(rows: list[dict], out_path: pathlib.Path) -> pathlib.Path:
    """Writes `out_path` (an .xlsx) with one row per ticker.

    Each row in `rows` is a dict with: ticker, company, info (that ticker's
    get_stock_info() dict, or {} if it couldn't be fetched), rag_count,
    web_search_count (how many qualitative questions were answered each
    way -- a quick signal for how much of that ticker's report leaned on
    the ingested bundle vs. the web-search fallback), report_path (the
    matching reports/<TICKER>_<YYYY-MM-DD_HHMMSS>.md, linked as a clickable hyperlink
    cell), generated_at (a datetime -- that ticker's own completion time,
    not a single shared batch-level timestamp, since tickers can finish
    minutes apart given how many Gemini calls each one involves)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Dashboard"
    ws.append(_COLUMNS)

    report_col = _COLUMNS.index("Report") + 1

    for row in rows:
        info = row.get("info") or {}
        dividend_yield = info.get("dividendYield")
        ws.append([
            row["ticker"],
            row["company"],
            info.get("trailingPE"),
            info.get("priceToBook"),  # currency-corrected in get_stock_info()
            round(dividend_yield, 2) if dividend_yield is not None else None,
            _week52_position(info),
            row["rag_count"],
            row["web_search_count"],
            str(row["report_path"]),
            row["generated_at"].strftime("%Y-%m-%d %H:%M:%S"),
        ])
        cell = ws.cell(row=ws.max_row, column=report_col)
        cell.hyperlink = row["report_path"].resolve().as_uri()
        cell.style = "Hyperlink"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path
