"""Environment config and shared paths for the Research agent."""

import pathlib

from dotenv import dotenv_values, load_dotenv
import os

load_dotenv()

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
MCP_SERVERS_DIR = REPO_ROOT / "mcp_servers"
DATA_DIR = REPO_ROOT / "data"
OCR_CACHE_DIR = DATA_DIR / "ocr_cache"       # stage 1 output (raw PaddleOCR-VL result), keyed by file hash -- PDFs only
RESOLVED_CACHE_DIR = DATA_DIR / "resolved_cache"  # stage 2 output (fully-resolved DocumentContent), keyed by file hash, any format
BUNDLE_DIR = DATA_DIR / "bundles"             # stage 3 output: one OKF bundle per ticker
QUESTIONS_PATH = REPO_ROOT / "questions_V2.yaml"

# Source documents live outside the repo, one subfolder per company -- see
# ingestion/doc_parser.py and ingestion/fetch_and_ingest_batch.py. No
# SearXNG fetch step in V2: every document a bundle is built from must
# already be sitting in DOCS_ROOT_DIR/<folder>/.
DOCS_ROOT_DIR = REPO_ROOT.parent / "Data_Reports_for Agents"
COMPANIES_FILE = pathlib.Path(os.environ.get("COMPANIES_FILE", "companies.csv"))
REPORT_OUT_DIR = pathlib.Path(os.environ.get("REPORT_OUT_DIR", "reports"))
REPORT_YEARS = int(os.environ.get("REPORT_YEARS", "5"))

SEARXNG_URL = os.environ.get("SEARXNG_URL", "http://localhost:8080")

# --- Gemini (cloud API, used for everything an LLM touches: vision/table
# description, concept extraction, QA answer generation, and the web-search
# fallback synthesis) ---
# GOOGLE_API_KEY is read from the project's .env files before the process
# environment: a Windows user-level GOOGLE_API_KEY holds a different key, and
# load_dotenv() alone never overrides an existing variable.
GOOGLE_API_KEY = dotenv_values(REPO_ROOT / ".env").get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_API_KEY", "")
VISION_MODEL = os.environ.get("VISION_MODEL", "gemini-2.5-flash-lite")
CONCEPT_MODEL = os.environ.get("CONCEPT_MODEL", "gemini-2.5-flash-lite")
ANSWER_MODEL = os.environ.get("ANSWER_MODEL", "gemini-2.5-flash-lite")

# --- Alpha Vantage (mcp_servers/alphavantage_server.py) -- insider
# transactions alongside the Insider Transactions header's RAG answer (see
# app/research_report.py). US-listed securities only; see that server's
# module docstring. ---
ALPHA_VANTAGE_API_KEY = os.environ.get("ALPHA_VANTAGE_API_KEY", "")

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

# --- Concurrency for the Gemini-bound fan-outs (stage 2 image description,
# stage 3 concept extraction) and for batching multiple PDFs through
# stages 1/3 at once. ---
IMAGE_DESCRIPTION_MAX_WORKERS = int(os.environ.get("IMAGE_DESCRIPTION_MAX_WORKERS", "8"))
CONCEPT_EXTRACTION_MAX_WORKERS = int(os.environ.get("CONCEPT_EXTRACTION_MAX_WORKERS", "5"))
MAX_CONCURRENT_PDFS = int(os.environ.get("MAX_CONCURRENT_PDFS", "2"))

# --- Stage 4: retrieval/QA (app/retrieval/) ---
# Bi-encoder (dense) + BM25 (lexical) hybrid search over each ticker's OKF
# concepts' tags, fused via Reciprocal Rank Fusion; the guaranteed concept
# for a question's own checklist header is always included on top of
# whatever hybrid search finds. See app/retrieval/qa_pipeline.py.
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
CROSS_ENCODER_MODEL = os.environ.get("CROSS_ENCODER_MODEL", "BAAI/bge-reranker-base")
BM25_TOP_K = int(os.environ.get("BM25_TOP_K", "2"))
VECTOR_TOP_K = int(os.environ.get("VECTOR_TOP_K", "2"))
RRF_K = int(os.environ.get("RRF_K", "60"))
RRF_THRESHOLD = float(os.environ.get("RRF_THRESHOLD", "0.02"))  # only len(HEADER_TITLES) guaranteed concepts/ticker (vs. source's ~50+), so a much lower bar than that project's 0.85
RERANK_TOP_K = int(os.environ.get("RERANK_TOP_K", "10"))
QA_MAX_OUTPUT_TOKENS = int(os.environ.get("QA_MAX_OUTPUT_TOKENS", "2048"))
