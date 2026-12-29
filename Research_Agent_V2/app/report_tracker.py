"""Per-run duration log for app/research_report.py's generate_reports
(python -m app.main), written to Excel -- how long a whole report-generation
run took and which tickers were part of it.

Kept separate from app/batch_tracker.py's ingestion log (a different stage
of the pipeline, fetch_and_ingest_batch.py) so the two don't mix in one
sheet, even though the row shape is nearly identical. Also separate from
app/token_tracker.py's per-Gemini-call log: this is one row per run, not
per API call.
"""

import datetime
import threading

from openpyxl import Workbook, load_workbook

from app.config import DATA_DIR

REPORT_LOG_PATH = DATA_DIR / "report_log.xlsx"

_SHEET_NAME = "Report Runs"
_COLUMNS = [
    "Date", "Start Time", "End Time", "Duration",
    "Tickers File", "Reports Processed", "Succeeded", "Failed",
]

_lock = threading.Lock()


def _ensure_workbook() -> None:
    if REPORT_LOG_PATH.exists():
        return
    REPORT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.active.title = _SHEET_NAME
    wb.active.append(_COLUMNS)
    wb.save(REPORT_LOG_PATH)


def _format_duration(seconds: float) -> str:
    total = int(round(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def log_report_run(
    start: datetime.datetime,
    end: datetime.datetime,
    tickers_file: str,
    reports: list[str],
    succeeded: int,
    failed: int,
) -> None:
    """Appends one row to data/report_log.xlsx summarizing a whole
    generate_reports() run.

    `reports` is every ticker attempted, in the order they were processed;
    `succeeded`/`failed` are just the counts (per-ticker outcome isn't
    tracked here -- see the run's own console output, or the ticker's
    report file itself, for that)."""
    row = [
        start.strftime("%Y-%m-%d"),
        start.strftime("%H:%M:%S"),
        end.strftime("%H:%M:%S"),
        _format_duration((end - start).total_seconds()),
        tickers_file,
        ", ".join(reports),
        succeeded,
        failed,
    ]
    with _lock:
        _ensure_workbook()
        wb = load_workbook(REPORT_LOG_PATH)
        wb[_SHEET_NAME].append(row)
        wb.save(REPORT_LOG_PATH)
