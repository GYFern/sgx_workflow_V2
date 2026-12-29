"""Environment config and shared paths for the Research agent (V3).

V3 is V2's ingestion half only: it builds each company's OKF knowledge
bundle and stops there. V2's retrieval, reranking, RAG answering, web-search
fallback and research reports are not part of V3 -- summary_agent reads the
bundles directly.
"""

import os
import pathlib

from dotenv import dotenv_values, load_dotenv

load_dotenv()

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "data"
OCR_CACHE_DIR = DATA_DIR / "ocr_cache"       # stage 1 output (raw PaddleOCR-VL result), keyed by file hash -- PDFs only
RESOLVED_CACHE_DIR = DATA_DIR / "resolved_cache"  # stage 2 output (fully-resolved DocumentContent), keyed by file hash, any format
BUNDLE_DIR = DATA_DIR / "bundles"             # stage 3 output: one OKF bundle per ticker
# Kept under V2's name so summary_agent can read V2 or V3 interchangeably.
QUESTIONS_PATH = REPO_ROOT / "questions_V2.yaml"

# Source documents live outside the repo, one subfolder per company -- see
# ingestion/doc_parser.py and ingestion/fetch_and_ingest_batch.py. Every
# document a bundle is built from must already be sitting in
# DOCS_ROOT_DIR/<folder>/.
DOCS_ROOT_DIR = REPO_ROOT.parent / "Data_Reports_for Agents"
COMPANIES_FILE = pathlib.Path(os.environ.get("COMPANIES_FILE", REPO_ROOT / "companies.csv"))

# --- Gemini (cloud API: vision/table description and concept extraction) ---
# GOOGLE_API_KEY is read from the project's .env files before the process
# environment: a Windows user-level GOOGLE_API_KEY holds a different key, and
# load_dotenv() alone never overrides an existing variable.
GOOGLE_API_KEY = dotenv_values(REPO_ROOT / ".env").get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_API_KEY", "")

VISION_MODEL = os.environ.get("VISION_MODEL", "gemini-3.5-flash-lite")
CONCEPT_MODEL = os.environ.get("CONCEPT_MODEL", "gemini-3.5-flash-lite")

# --- Stage 3 (ingestion/build_bundle.py): bundle-build mode ---
# quick: no LLM, split by markdown heading boundaries (fastest/cheapest, but
#   no per-page relevance judgment -- see the module docstring).
# smart: LLM-extracted, open-ended concepts per page, on top of the same
#   checklist-header extraction watchlist_only alone does.
# smart_watchlist_only (default): LLM-extracted, but ONLY the checklist
#   headers -- this project's original single mode.
BUILD_MODE = os.environ.get("BUILD_MODE", "smart_watchlist_only")
QUICK_MAX_HEADING_LEVEL = int(os.environ.get("QUICK_MAX_HEADING_LEVEL", "2"))

# --- Stage 1: PaddleOCR-VL (WS2's hosted OCR/layout-parsing service) ---
# The service address is set in .env only (no default in code), so it stays
# out of the repo. Only PDF ingestion needs it; ingestion/pdf_parser.py stops
# with a clear message if it is missing.
PADDLE_OCR_BASE_URL = os.environ.get("PADDLE_OCR_BASE_URL", "").rstrip("/")
PADDLE_OCR_TIMEOUT = int(os.environ.get("PADDLE_OCR_TIMEOUT", "3600"))
# After stage 2: correct PaddleOCR-VL's page text with the PDF's own text layer
# (ingestion/text_layer.py). Applied when pages are read, so cached reports get it
# too, with no new OCR or image descriptions. 0 turns it off.
TEXT_LAYER_FIX = os.environ.get("TEXT_LAYER_FIX", "1") != "0"
# Also after stage 2: add each page's footnotes, which PaddleOCR-VL finds but leaves out of
# its text, at the end of the page (ingestion/footnotes.py). Applied when pages are read,
# like TEXT_LAYER_FIX. 0 turns it off.
KEEP_FOOTNOTES = os.environ.get("KEEP_FOOTNOTES", "1") != "0"

# --- Concurrency for the Gemini-bound fan-outs (stage 2 image description,
# stage 3 concept extraction) and for batching multiple PDFs through
# stages 1/3 at once. ---
IMAGE_DESCRIPTION_MAX_WORKERS = int(os.environ.get("IMAGE_DESCRIPTION_MAX_WORKERS", "8"))
CONCEPT_EXTRACTION_MAX_WORKERS = int(os.environ.get("CONCEPT_EXTRACTION_MAX_WORKERS", "5"))
MAX_CONCURRENT_PDFS = int(os.environ.get("MAX_CONCURRENT_PDFS", "2"))
