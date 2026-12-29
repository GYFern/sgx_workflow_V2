"""Paths to the five agents and the orchestrator's own state.

The agents are run as subprocesses, never imported: each one has its own
top-level `app` package, so importing two of them into one process would
collide. Each agent already takes `--only <tickers>`, which is all the
orchestrator needs to drive it.
"""

import getpass
import os
import pathlib
import sys

from dotenv import load_dotenv

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW_DIR = REPO_ROOT.parent
load_dotenv(REPO_ROOT / ".env")

PYTHON = sys.executable  # the shared .venv_invest every agent runs in

SEARCH_AGENT_DIR = WORKFLOW_DIR / "search_agent"
EXTRACTION_AGENT_DIR = WORKFLOW_DIR / "extraction_data_agent"
RESEARCH_AGENT_DIR = WORKFLOW_DIR / "Research_Agent_V3"   # builds the knowledge bundles
SUMMARY_AGENT_DIR = WORKFLOW_DIR / "summary_agent"
ANALYST_AGENT_DIR = WORKFLOW_DIR / "analyst_agent"

DOCS_ROOT_DIR = WORKFLOW_DIR / "Data_Reports_for Agents"   # where annual reports live
COMPANIES_CSV = RESEARCH_AGENT_DIR / "companies.csv"        # V3's registry of researched companies
WATCHLIST_CSV = SEARCH_AGENT_DIR / "watchlist.csv"          # screened every week by search_agent

CHECKPOINT_DB = REPO_ROOT / "data" / "checkpoints.sqlite"   # paused workflows survive restarts
OUTPUT_DIR = REPO_ROOT / "output"                           # per-run stage logs

TOP_N = int(os.environ.get("TOP_N", 5))
APPROVED_BY = os.environ.get("APPROVED_BY") or getpass.getuser()

# Files V3's ingestion can read (Research_Agent_V3/ingestion/doc_parser.py's
# SUPPORTED_SUFFIXES).
DOC_SUFFIXES = {".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".txt", ".md"}

# Stages that can be stubbed for a dry run: they log what they would do and
# pretend to succeed, so the wiring and the human touchpoints can be tested
# without Gemini costs or edits to the agents' real files.
STAGES = ("search", "extract", "register", "ingest", "summary", "analyst", "watchlist")

# Passed to every agent the orchestrator runs, so the whole workflow uses
# Research_Agent_V3 (the agents default to it too when run on their own):
# - RESEARCH_AGENT_DIR: summary_agent reads its bundles, questions and
#   yfinance_server.py from here; every agent falls back to its .env for
#   GOOGLE_API_KEY.
# - TRACKED_CSV: search_agent and extraction_data_agent treat companies in it
#   as already researched.
AGENT_ENV = {
    "RESEARCH_AGENT_DIR": str(RESEARCH_AGENT_DIR),
    "TRACKED_CSV": str(COMPANIES_CSV),
}

# --- Token cost tracking (app/costs.py) ---
# Each Gemini-using agent logs every call to its own data/token_usage.xlsx;
# app/costs.py stacks them into data/token_costs.xlsx. search_agent makes no
# Gemini calls, so it has no log.
TOKEN_LOGS = {
    "extraction_data_agent": EXTRACTION_AGENT_DIR / "data" / "token_usage.xlsx",
    "Research_Agent_V3": RESEARCH_AGENT_DIR / "data" / "token_usage.xlsx",
    "summary_agent": SUMMARY_AGENT_DIR / "data" / "token_usage.xlsx",
    "analyst_agent": ANALYST_AGENT_DIR / "data" / "token_usage.xlsx",
    # The eval loop's OpenAI judge calls (evals/token_tracker.py). The
    # regression check's Gemini re-runs are in the agents' own logs, Run ID eval-*.
    "evals": WORKFLOW_DIR / "evals" / "data" / "token_usage.xlsx",
    # V2 is no longer in the workflow (a reference copy is kept in
    # sgx_workflow_V2/Research_Agent_V2/, else the sibling folder); its
    # log is included as history.
    "Research_Agent_V2 (history)": next(
        (d / "Research_Agent_V2" / "data" / "token_usage.xlsx" for d in (WORKFLOW_DIR, WORKFLOW_DIR.parent)
         if (d / "Research_Agent_V2").exists()), WORKFLOW_DIR / "Research_Agent_V2" / "data" / "token_usage.xlsx"),
}
COST_WORKBOOK = REPO_ROOT / "data" / "token_costs.xlsx"

# Run the eval loop (sgx_workflow/evals/) in the background when a weekly run
# finishes. It scores this run's traces with GPT-5.6-luna (OpenAI cost).
EVALS_AFTER_WEEKLY = os.environ.get("EVALS_AFTER_WEEKLY", "true").lower() != "false"
# What that automatic evaluation does (one run can override both with --evals, see EVAL_OPTIONS):
# regression checks re-run the agents on the regression set -- cases that pass; your confirmed
# failures (the dev set) are run by hand, evals/README.md -- (Gemini cost) ...
EVALS_REGRESSION = os.environ.get("EVALS_REGRESSION", "true").lower() != "false"
# ... and a unit whose regression check is PASS becomes its last known good version (off by default).
EVALS_SET_BASELINE_IF_PASS = os.environ.get("EVALS_SET_BASELINE_IF_PASS", "false").lower() == "true"
# `--evals` words, for one weekly run's evaluation (later words win):
EVAL_OPTIONS = {"off": "no evaluation", "full": "evaluation with regression-set checks, baseline left alone",
                "regress": "run the regression-set checks", "no-regress": "skip the regression-set checks",
                "baseline-if-pass": "a unit whose regression-set check passes becomes its last known good version",
                "no-baseline": "never change a baseline"}

# How long each agent stage took, every run (one row per stage per run).
STAGE_TIMINGS_CSV = REPO_ROOT / "data" / "stage_timings.csv"
# Print "still running" when an agent has been silent this long.
HEARTBEAT_SECONDS = int(os.environ.get("HEARTBEAT_SECONDS", 60))
# `cancel --thread <id>` leaves data/cancelled/<id>.txt; a running workflow
# checks for it before each stage and every CANCEL_POLL_SECONDS while an
# agent runs (then stops the agent).
CANCELLED_DIR = REPO_ROOT / "data" / "cancelled"
CANCEL_POLL_SECONDS = 2

# Gemini API paid-tier prices, USD per 1M tokens (input, output; output
# includes thinking). From ai.google.dev/gemini-api/docs/pricing, last updated
# 2026-10-09 -- re-check that page if you change model or prices change.
# A model missing here is still counted in tokens; its cost shows as blank.
PRICES_PER_M_TOKENS = {
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    # OpenAI, the eval judge (output includes reasoning tokens; cached-input
    # discounts ignored). From openai.com/api/pricing as listed in DeepEval's
    # model table (deepeval/models/llms/constants.py).
    "gpt-5.6-luna": (0.20, 1.20),   # the judge from 2026-11-23
    "gpt-5-mini": (0.25, 2.00),     # the judge until 2026-11-23 (older logs)
    "gpt-4o-mini": (0.15, 0.60),
}
# Grounding with Google Search, by model family: the free allowance (per day
# for 2.5 models, per month for Gemini 3+; shared across the Google Cloud
# project, so other use of the same key counts too), then USD per 1,000
# grounded prompts. Matched on the model name's prefix.
GROUNDING_RULES = {
    "gemini-2.5": {"period": "day", "free": 1500, "usd_per_1000": 35.0},
    "gemini-3": {"period": "month", "free": 5000, "usd_per_1000": 14.0},
}
