"""Per-batch-run duration log, written to Excel -- how long a whole
fetch_and_ingest_batch.py run took and which reports were part of it.

Separate from app/token_tracker.py's per-Gemini-call log: this is one row
per batch invocation (ingestion/fetch_and_ingest_batch.py's run_batch), not
per API call. See app/report_tracker.py for the equivalent log kept for
app/research_report.py's report-generation runs (python -m app.main) --
split into its own file/sheet so the two stages' durations don't mix."""

import datetime
import threading

from openpyxl import Workbook, load_workbook

from app.config import DATA_DIR

BATCH_LOG_PATH = DATA_DIR / "batch_log.xlsx"

_SHEET_NAME = "Batch Runs"
_COLUMNS = [
    "Date", "Start Time", "End Time", "Duration",
    "Tickers File", "Reports Processed", "Succeeded", "Skipped", "Failed",
]

_lock = threading.Lock()


def _ensure_workbook() -> None:
    if BATCH_LOG_PATH.exists():
        return
    BATCH_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.active.title = _SHEET_NAME
    wb.active.append(_COLUMNS)
    wb.save(BATCH_LOG_PATH)


def _format_duration(seconds: float) -> str:
    total = int(round(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def log_batch_run(
    start: datetime.datetime,
    end: datetime.datetime,
    tickers_file: str,
    reports: list[str],
    succeeded: int,
    skipped: int,
    failed: int,
) -> None:
    """Appends one row to data/batch_log.xlsx summarizing a whole batch run.

    `reports` is every ticker/report from that run, in the order they were
    attempted; `succeeded`/`skipped`/`failed` are just the counts (per-report
    outcome isn't tracked here -- see the run's own console output for that)."""
    row = [
        start.strftime("%Y-%m-%d"),
        start.strftime("%H:%M:%S"),
        end.strftime("%H:%M:%S"),
        _format_duration((end - start).total_seconds()),
        tickers_file,
        ", ".join(reports),
        succeeded,
        skipped,
        failed,
    ]
    with _lock:
        _ensure_workbook()
        wb = load_workbook(BATCH_LOG_PATH)
        wb[_SHEET_NAME].append(row)
        wb.save(BATCH_LOG_PATH)
