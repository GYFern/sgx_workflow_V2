"""Environment config and shared paths for the Summary agent.

The Summary agent reads Research_Agent_V3's outputs (its OKF bundles and
questions_V2.yaml) but never imports its code -- both projects have an
`app` package, so importing across them would collide. The few pieces it
needs (question loading, chunk splitting, a Gemini call) are small enough
to keep here.
"""

import os
import pathlib

from dotenv import dotenv_values, load_dotenv

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

# This project's own .env wins; anything it doesn't set (notably
# GOOGLE_API_KEY) falls through to the research agent's .env
# (Research_Agent_V3, the workflow's), so the key lives in one place.
load_dotenv(REPO_ROOT / ".env")
RESEARCH_AGENT_DIR = pathlib.Path(os.environ.get("RESEARCH_AGENT_DIR", REPO_ROOT.parent / "Research_Agent_V3"))
load_dotenv(RESEARCH_AGENT_DIR / ".env")

QUESTIONS_PATH = pathlib.Path(os.environ.get("SUMMARY_QUESTIONS_PATH", RESEARCH_AGENT_DIR / "questions_V2.yaml"))
BUNDLE_DIR = RESEARCH_AGENT_DIR / "data" / "bundles"
OUTPUT_DIR = pathlib.Path(os.environ.get("SUMMARY_OUTPUT_DIR", REPO_ROOT / "output"))
DATA_DIR = REPO_ROOT / "data"  # token_usage.xlsx (app/token_tracker.py)

# The catch-all class for a chunk that doesn't help answer any of its
# header's questions.
OTHERS_ID = "others"
OTHERS_LABEL = "Others"

# --- method "llm": Gemini classifies a concept's chunks in batches ---
# GOOGLE_API_KEY is read from the project's .env files before the process
# environment: a Windows user-level GOOGLE_API_KEY holds a different key, and
# load_dotenv() alone never overrides an existing variable.
GOOGLE_API_KEY = (dotenv_values(REPO_ROOT / ".env").get("GOOGLE_API_KEY")
                  or dotenv_values(RESEARCH_AGENT_DIR / ".env").get("GOOGLE_API_KEY")
                  or os.environ.get("GOOGLE_API_KEY", ""))
# gemini-3.5-flash-lite for every Gemini agent. Prices are in
# orchestrator/app/config.py.
CLASSIFIER_MODEL = os.environ.get("CLASSIFIER_MODEL", "gemini-3.5-flash-lite")
LLM_BATCH_SIZE = int(os.environ.get("LLM_BATCH_SIZE", "15"))  # chunks per Gemini call

# --- summary report (app/summarise.py): one cited prose summary per question ---
# Fiscal years in the quantitative section's trend table (app/quant.py) --
# shares REPORT_YEARS with Research_Agent_V3 (read from its .env) so the
# workflow's reports show the same span.
QUANT_YEARS = int(os.environ.get("QUANT_YEARS", os.environ.get("REPORT_YEARS", "5")))

# Each summary is written from ALL chunks the llm classified under its
# question -- no further ranking or cap.
SUMMARY_MODEL = os.environ.get("SUMMARY_MODEL", "gemini-3.5-flash-lite")

# --- method "cross_encoder": local (question, chunk) relevance scoring ---
CROSS_ENCODER_MODEL = os.environ.get("CROSS_ENCODER_MODEL", "BAAI/bge-reranker-base")
# bge-reranker scores are sigmoid-squashed to 0..1; a chunk whose BEST
# question scores below this goes to "others". Tuned on QC7.SI against
# --method llm (2026-10-06): scores are tiny for most chunks (median ~0.006),
# and every threshold above ~0.0005 only lowered agreement with llm --
# re-check with --method both's comparison.md threshold sweep.
CROSS_ENCODER_THRESHOLD = float(os.environ.get("CROSS_ENCODER_THRESHOLD", "0.0005"))
