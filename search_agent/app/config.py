"""Screening thresholds and shared paths for the Search agent.

The valuation thresholds mirror "THE RIGHT VALUATION" in
Investment_Guidelines.docx. A stock is flagged when it meets at least
MIN_CRITERIA of them; it is ranked by how many it meets.
"""

import os
import pathlib

from dotenv import load_dotenv

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")

OUTPUT_DIR = pathlib.Path(os.environ.get("SEARCH_OUTPUT_DIR", REPO_ROOT / "output"))
# Tickers already in the research pipeline, so the report can say which
# flagged stocks are new to you.
TRACKED_CSV = pathlib.Path(os.environ.get(
    "TRACKED_CSV", REPO_ROOT.parent / "Research_Agent_V3" / "companies.csv"))
# Human-approved companies to monitor every run, whether or not they pass the
# floors or are flagged. Approving a company = adding a row here.
WATCHLIST_CSV = pathlib.Path(os.environ.get("WATCHLIST_CSV", REPO_ROOT / "watchlist.csv"))

# --- universe: SGX-listed ordinary shares, REITs and business trusts ---
EXCHANGE = "SES"
# Size and liquidity floors, in SGD. Set low enough to reach small caps like
# Q&M and QAF; the smallest STI constituents (Oct 2026) sit around S$3.3B
# market cap and S$5-14M average daily traded value.
MIN_MARKET_CAP_SGD = float(os.environ.get("MIN_MARKET_CAP_SGD", 3e8))
MIN_TRADED_VALUE_SGD = float(os.environ.get("MIN_TRADED_VALUE_SGD", 5e5))  # avg 3-month volume x price
# Yahoo lists HK stocks' SDRs and preference shares on SGX; their market cap
# and P/B belong to the underlying company or don't apply, so drop them.
EXCLUDE_NAME_MARKERS = ("SDR", "NCCPS", "NCPS", "PREF", "PERP")

# --- THE RIGHT VALUATION (desirable when the condition holds) ---
PE_MAX = 15.0           # undervalued (<5) or fair value (5-15); P/E <= 0 excluded
PEG_MAX = 1.0           # undervalued (<0.5) or fair value (0.5-1); Yahoo trailingPegRatio
PB_MAX = 1.0            # undervalued (<= 1); P/B <= 0 excluded
RANGE_52W_MAX = 50.0    # position in 52-week range, %: < 50 is reasonable
DIV_YIELD_MIN = 4.0     # dividend yield, %: >= 4 is good

MIN_CRITERIA = int(os.environ.get("MIN_CRITERIA", 3))  # of the 5 above, to be flagged

# A screen returning fewer SGX stocks than this is treated as a failed Yahoo
# call, not a real result (a normal screen returns ~240 above the cap cut).
MIN_UNIVERSE = int(os.environ.get("MIN_UNIVERSE", 50))
