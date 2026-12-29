"""MCP server exposing Alpha Vantage fundamental data.

Run standalone for debugging:
    python mcp_servers/alphavantage_server.py
"""

import httpx
from mcp.server.fastmcp import FastMCP

from app.config import ALPHA_VANTAGE_API_KEY

mcp = FastMCP("alphavantage")

_BASE_URL = "https://www.alphavantage.co/query"


@mcp.tool()
def get_insider_transactions(ticker: str, limit: int = 10) -> str:
    """Get the most recent insider transactions (buys/sells by executives,
    directors, and other key stakeholders) for a ticker, via Alpha Vantage's
    INSIDER_TRANSACTIONS endpoint.

    Note: this endpoint, like most of Alpha Vantage's fundamental-data
    endpoints, covers US-listed securities only -- a non-US ticker (e.g. an
    SGX ".SI" symbol) comes back with no data rather than an error;
    confirmed empty for QC7.SI and D05.SI during testing.

    Args:
        ticker: Stock ticker, e.g. "AAPL". US-listed only.
        limit: Max number of most recent transactions to return (default 10).
    """
    if not ALPHA_VANTAGE_API_KEY:
        return "Alpha Vantage API key not configured (set ALPHA_VANTAGE_API_KEY in .env)."

    resp = httpx.get(_BASE_URL, params={
        "function": "INSIDER_TRANSACTIONS", "symbol": ticker.upper(), "apikey": ALPHA_VANTAGE_API_KEY,
    }, timeout=30)
    resp.raise_for_status()
    payload = resp.json()

    # Alpha Vantage reports errors and rate-limit throttling as 200 OK JSON
    # bodies under one of these keys instead of an HTTP error status.
    for error_key in ("Error Message", "Note", "Information"):
        if error_key in payload:
            return f"Alpha Vantage error: {payload[error_key]}"

    rows = payload.get("data") or []
    if not rows:
        return (
            f"No insider transaction data available from Alpha Vantage for {ticker!r} "
            f"(this endpoint covers US-listed securities only)."
        )

    rows = sorted(rows, key=lambda r: r.get("transaction_date", ""), reverse=True)[:limit]
    lines = [
        "| Date | Insider | Title | Type | Shares | Price |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        txn_type = {"A": "Acquisition", "D": "Disposal"}.get(
            r.get("acquisition_or_disposal"), r.get("acquisition_or_disposal", "")
        )
        lines.append(
            f"| {r.get('transaction_date', '')} | {r.get('executive', '')} | {r.get('executive_title', '')} "
            f"| {txn_type} | {r.get('shares', '')} | {r.get('share_price', '')} |"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run()
