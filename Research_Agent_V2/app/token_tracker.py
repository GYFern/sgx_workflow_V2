"""Per-call token usage log for every Gemini request, written to an Excel
sheet -- lets you see input/output token cost broken down by pipeline stage
(describing images, creating bundles, answering questions) plus which report
or question the call was for. Called from app/llm_client.py, the single
choke point all three stages already go through.

Rows are appended immediately after each call rather than batched, so a
crash mid-run doesn't lose earlier rows; a lock serializes writes since
image description and concept extraction both run several calls
concurrently via ThreadPoolExecutor, and openpyxl's load-append-save cycle
isn't safe against concurrent writers to the same file.
"""

import datetime
import threading

from openpyxl import Workbook, load_workbook

from app.config import DATA_DIR

TOKEN_LOG_PATH = DATA_DIR / "token_usage.xlsx"

_SHEET_NAME = "Token Usage"
_COLUMNS = [
    "Date", "Time", "Stage", "Method", "Model", "Report", "Question",
    "Input Tokens", "Output Tokens", "Total Tokens",
]

_lock = threading.Lock()


def _ensure_workbook() -> None:
    if TOKEN_LOG_PATH.exists():
        return
    TOKEN_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.active.title = _SHEET_NAME
    wb.active.append(_COLUMNS)
    wb.save(TOKEN_LOG_PATH)


def log_usage(
    stage: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    report: str = "",
    question: str = "",
    method: str = "",
) -> None:
    """Appends one row to data/token_usage.xlsx for a single Gemini call.

    `report` and `question` are free-text context for that row -- e.g. which
    PDF was being described/bundled, or which question was being answered
    and for which ticker -- left blank where not applicable. `method`
    disambiguates within the "Answering Question" stage specifically: the
    direct RAG answer and the SearXNG web-search fallback both log under
    that same stage (a question can trigger both, one after the other, when
    the RAG answer is judged poor), so without this column there'd be no way
    to tell from the log alone which path actually produced a given call."""
    now = datetime.datetime.now()
    row = [
        now.strftime("%Y-%m-%d"),
        now.strftime("%H:%M:%S"),
        stage,
        method,
        model,
        report,
        question,
        prompt_tokens,
        completion_tokens,
        prompt_tokens + completion_tokens,
    ]
    with _lock:
        _ensure_workbook()
        wb = load_workbook(TOKEN_LOG_PATH)
        wb[_SHEET_NAME].append(row)
        wb.save(TOKEN_LOG_PATH)
