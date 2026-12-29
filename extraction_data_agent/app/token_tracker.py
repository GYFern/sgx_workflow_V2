"""Per-call token usage log for every Gemini request, written to
data/token_usage.xlsx: one row per Google-Search-grounded call made while
looking for a company's annual report (app/finder.py). Method is
"google_search" when the call actually ran a search -- Google bills those
per grounded prompt beyond a free daily allowance -- else "no_search".

Every agent in the workflow that calls Gemini (Research_Agent_V3,
extraction_data_agent, summary_agent, analyst_agent) keeps a log with these
same columns, so orchestrator/app/costs.py can stack them into one workbook.
`Run ID` is the orchestrator's workflow run (the WORKFLOW_RUN_ID it sets for
each agent it starts); it's blank when the agent is run on its own.

Rows are appended immediately after each call, so a crash mid-run doesn't
lose earlier rows. If the spreadsheet is locked (open in Excel), the row is
parked in token_usage_pending.csv and merged in on the next write. A lock
serializes writes from calls made concurrently.
"""

import csv
import datetime
import os
import threading

from openpyxl import Workbook, load_workbook

from app.config import DATA_DIR

TOKEN_LOG_PATH = DATA_DIR / "token_usage.xlsx"
PENDING_PATH = DATA_DIR / "token_usage_pending.csv"  # rows parked while the spreadsheet is locked

_SHEET_NAME = "Token Usage"
_COLUMNS = [
    "Date", "Time", "Stage", "Method", "Model", "Report", "Question",
    "Input Tokens", "Output Tokens", "Total Tokens", "Run ID",
]

_lock = threading.Lock()


def _ensure_workbook() -> None:
    """Create data/token_usage.xlsx with its header row if it doesn't exist."""
    if TOKEN_LOG_PATH.exists():
        return
    TOKEN_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.active.title = _SHEET_NAME
    wb.active.append(_COLUMNS)
    wb.save(TOKEN_LOG_PATH)


def _ensure_header(sheet) -> None:
    """Logs started before a column existed (e.g. Run ID) get it added to the header."""
    for i, name in enumerate(_COLUMNS, start=1):
        if not sheet.cell(row=1, column=i).value:
            sheet.cell(row=1, column=i, value=name)


def log_usage(stage: str, model: str, prompt_tokens: int, completion_tokens: int,
              report: str = "", question: str = "", method: str = "") -> None:
    """Appends one row to data/token_usage.xlsx for a single Gemini call."""
    now = datetime.datetime.now()
    row = [
        now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), stage, method, model, report, question,
        prompt_tokens, completion_tokens, prompt_tokens + completion_tokens,
        os.environ.get("WORKFLOW_RUN_ID", ""),
    ]
    with _lock:
        _write_row(row)


def _write_row(row: list) -> None:
    """Append `row` (and any rows parked in the pending CSV) to the spreadsheet; if it's
    locked (open in Excel), park the row in the pending CSV instead.
    """
    try:
        _ensure_workbook()
        wb = load_workbook(TOKEN_LOG_PATH)
        sheet = wb[_SHEET_NAME]
        _ensure_header(sheet)
        if PENDING_PATH.exists():
            with PENDING_PATH.open(newline="", encoding="utf-8") as f:
                for pending in csv.reader(f):
                    sheet.append([int(x) if x.isdigit() else x for x in pending])
        sheet.append(row)
        wb.save(TOKEN_LOG_PATH)
        PENDING_PATH.unlink(missing_ok=True)
    except PermissionError:
        with PENDING_PATH.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(row)
        print(f"    [token_tracker] {TOKEN_LOG_PATH.name} is locked (open in Excel?) -- "
              f"row saved to {PENDING_PATH.name}; it'll be merged in on the next write")
