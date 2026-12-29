"""Environment config and shared paths for the Extraction Data agent.

Reads search_agent's latest flagged.csv, finds each top company's latest
annual report with Gemini + Google Search, and saves the PDF where
Research_Agent_V3's ingestion expects it: Data_Reports_for Agents/<folder>/.
"""

import os
import pathlib

from dotenv import dotenv_values, load_dotenv

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

# This project's own .env wins; anything it doesn't set (notably
# GOOGLE_API_KEY) falls through to the research agent's .env, so the key
# lives in one place. RESEARCH_AGENT_DIR is the workflow's research agent,
# Research_Agent_V3.
load_dotenv(REPO_ROOT / ".env")
RESEARCH_AGENT_DIR = pathlib.Path(os.environ.get("RESEARCH_AGENT_DIR", REPO_ROOT.parent / "Research_Agent_V3"))
load_dotenv(RESEARCH_AGENT_DIR / ".env")

# GOOGLE_API_KEY is read from the project's .env files before the process
# environment: a Windows user-level GOOGLE_API_KEY holds a different key, and
# load_dotenv() alone never overrides an existing variable.
GOOGLE_API_KEY = (dotenv_values(REPO_ROOT / ".env").get("GOOGLE_API_KEY")
                  or dotenv_values(RESEARCH_AGENT_DIR / ".env").get("GOOGLE_API_KEY")
                  or os.environ.get("GOOGLE_API_KEY", ""))
# gemini-3.5-flash-lite for every Gemini agent. Prices are in
# orchestrator/app/config.py.
# It supports both Google Search grounding and URL context (tested 2026-10-13).
EXTRACTION_MODEL = os.environ.get("EXTRACTION_MODEL", "gemini-3.5-flash-lite")

SEARCH_AGENT_OUTPUT_DIR = pathlib.Path(os.environ.get(
    "SEARCH_AGENT_OUTPUT_DIR", REPO_ROOT.parent / "search_agent" / "output"))
# Companies already researched are skipped.
TRACKED_CSV = pathlib.Path(os.environ.get("TRACKED_CSV", RESEARCH_AGENT_DIR / "companies.csv"))
DOCS_ROOT_DIR = pathlib.Path(os.environ.get("DOCS_ROOT_DIR", REPO_ROOT.parent / "Data_Reports_for Agents"))
OUTPUT_DIR = pathlib.Path(os.environ.get("EXTRACTION_OUTPUT_DIR", REPO_ROOT / "output"))
DATA_DIR = REPO_ROOT / "data"  # token_usage.xlsx (app/token_tracker.py)

TOP_N = int(os.environ.get("TOP_N", 5))
# Candidate PDFs downloaded per company before giving up on a search round.
MAX_DOWNLOADS_PER_COMPANY = int(os.environ.get("MAX_DOWNLOADS_PER_COMPANY", 4))
# Annual reports run 100+ pages; anything much shorter is a circular,
# notice or results announcement.
MIN_PAGES = 40
MAX_PDF_BYTES = 120 * 1024 * 1024

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
}
