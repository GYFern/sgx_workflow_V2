"""Quantitative section of the summary report -- the same yfinance
indicators (valuation + N-year trend) Research_Agent_V2's reports opened with.

Reuses the research agent's own get_quantitative_indicators() rather than a
copy, so the numbers and layout can't drift apart. Research_Agent_V3's
mcp_servers/yfinance_server.py is loaded by file path: it imports nothing
from V3's `app` package, so this
avoids the clash between the two projects' `app` packages.
"""

import importlib.util
from datetime import datetime

from app.config import QUANT_YEARS, RESEARCH_AGENT_DIR

_YFINANCE_SERVER = RESEARCH_AGENT_DIR / "mcp_servers" / "yfinance_server.py"
_module = None


def _yfinance_server():
    """Research_Agent_V3's yfinance_server module, loaded from its file on first use."""
    global _module
    if _module is None:
        spec = importlib.util.spec_from_file_location("v2_yfinance_server", _YFINANCE_SERVER)
        _module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_module)
    return _module


def _demote_headings(markdown: str) -> str:
    """The server's block starts at "#"; the summary report's title already is one."""
    return "\n".join(f"#{line}" if line.startswith("#") else line for line in markdown.splitlines())


def quant_section(ticker: str) -> list[str]:
    """Report lines for the quantitative section. On failure the section
    says so rather than breaking the report -- unlike V2 there's no
    web-search fallback here, since the summary agent has no SearXNG."""
    fetched = datetime.now()
    try:
        block = _yfinance_server().get_quantitative_indicators(ticker, years=QUANT_YEARS)
    except Exception as e:
        block = f"Error fetching yfinance data: {e}"

    if not block.startswith("# Quantitative indicators for"):
        return [f"## Quantitative indicators for {ticker}", "", f"_yfinance data unavailable: {block.strip()}_", ""]
    return [
        _demote_headings(block),
        "",
        f"_(source: [Yahoo Finance](https://finance.yahoo.com/quote/{ticker}) · fetched {fetched:%Y-%m-%d %H:%M:%S})_",
        "",
    ]
