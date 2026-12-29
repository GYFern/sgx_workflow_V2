"""Environment config and shared paths for the Analyst agent.

Reads summary_agent's summary reports and Investment_Guidelines.docx; never
imports either sibling agent's code (all three have an `app` package).
"""

import os
import pathlib

from dotenv import dotenv_values, load_dotenv

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW_DIR = REPO_ROOT.parent

# This project's .env wins; anything unset (notably GOOGLE_API_KEY) falls
# through to the research agent's, so the key lives in one place.
# RESEARCH_AGENT_DIR is the workflow's research agent, Research_Agent_V3.
load_dotenv(REPO_ROOT / ".env")
RESEARCH_AGENT_DIR = pathlib.Path(os.environ.get("RESEARCH_AGENT_DIR", WORKFLOW_DIR / "Research_Agent_V3"))
load_dotenv(RESEARCH_AGENT_DIR / ".env")

SUMMARY_AGENT_DIR = pathlib.Path(os.environ.get("SUMMARY_AGENT_DIR", WORKFLOW_DIR / "summary_agent"))
GUIDELINES_PATH = pathlib.Path(os.environ.get("GUIDELINES_PATH", WORKFLOW_DIR / "Investment_Guidelines.docx"))
OUTPUT_DIR = pathlib.Path(os.environ.get("ANALYST_OUTPUT_DIR", REPO_ROOT / "output"))
DATA_DIR = REPO_ROOT / "data"  # token_usage.xlsx (app/token_tracker.py)

# GOOGLE_API_KEY is read from the project's .env files before the process
# environment: a Windows user-level GOOGLE_API_KEY holds a different key, and
# load_dotenv() alone never overrides an existing variable.
GOOGLE_API_KEY = (dotenv_values(REPO_ROOT / ".env").get("GOOGLE_API_KEY")
                  or dotenv_values(RESEARCH_AGENT_DIR / ".env").get("GOOGLE_API_KEY")
                  or os.environ.get("GOOGLE_API_KEY", ""))
# Same model as the other agents by default. The analysis is judgement-heavy,
# so a stronger model is worth trying via ANALYST_MODEL.
# gemini-3.5-flash-lite for every Gemini agent. Prices are in
# orchestrator/app/config.py.
# Only ~4 calls per ticker.
ANALYST_MODEL = os.environ.get("ANALYST_MODEL", "gemini-3.5-flash-lite")
