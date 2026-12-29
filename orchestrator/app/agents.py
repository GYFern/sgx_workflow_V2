"""Run each agent as a subprocess and read back what it wrote.

Every agent writes into its own timestamped output folder, so success for a
ticker means "a new output file for that ticker appeared after the stage
started" -- the exit code alone can't say which tickers in a batch failed.
"""

import csv
import datetime
import json
import os
import pathlib
import re
import subprocess
import threading
import time

from . import config
from .tracing import handoff_env


def duration(seconds: float) -> str:
    """1234.5 -> '20m 34s'."""
    m, s = divmod(round(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s"


class Cancelled(Exception):
    """The run was cancelled with `python -m app.main cancel`."""


def cancel_marker(thread_id: str) -> pathlib.Path:
    """The file whose existence marks run `thread_id` as cancelled (data/cancelled/<id>.txt)."""
    return config.CANCELLED_DIR / f"{thread_id}.txt"


def check_cancelled(thread_id: str) -> None:
    """Raise Cancelled if run `thread_id` has been cancelled; otherwise do nothing."""
    if cancel_marker(thread_id).exists():
        raise Cancelled(f"run {thread_id} was cancelled")


def _kill(proc: subprocess.Popen) -> None:
    """Stop an agent and anything it started (taskkill /T on Windows)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.kill()
    proc.wait()


def run(stage: str, args: list[str], cwd: pathlib.Path, log_dir: pathlib.Path,
        tickers: list[str] = ()) -> tuple[bool, pathlib.Path]:
    """Run `python <args>` in `cwd`. Its output goes to <log_dir>/<stage>.log
    and, line by line, to the console; if it is silent for HEARTBEAT_SECONDS
    a "still running" line is printed. The stage's duration is recorded by
    record_timing(). If the run is cancelled meanwhile, the agent is stopped
    and Cancelled is raised."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{stage}.log"
    # PYTHONIOENCODING: agents print non-ASCII (—, ✅) on Windows.
    # PYTHONUNBUFFERED: send each line as it's printed, not in blocks.
    # WORKFLOW_RUN_ID tags every Gemini call the agent logs with this run
    # (log_dir is output/<thread id>), so app/costs.py can total a run's cost.
    # handoff_env(): the current LangSmith run (this graph node), so the
    # agent's own runs join this trace (app/tracing.py).
    env = {**os.environ, **config.AGENT_ENV, "WORKFLOW_RUN_ID": log_dir.name,
           "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", **handoff_env()}
    started = datetime.datetime.now()
    print(f"\n  [{stage}] started {started:%H:%M:%S}: python {' '.join(args)}  (cwd {cwd.name}, log {log_path})",
          flush=True)
    last_output = [time.monotonic()]

    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n===== {started:%Y-%m-%d %H:%M:%S} python {' '.join(args)}\n")
        log.flush()
        proc = subprocess.Popen([config.PYTHON, *args], cwd=cwd, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")

        def pump():
            """Copy the agent's output lines to its log file and the console as they arrive,
            noting when the last one came (for the stall timeout).
            """
            for line in proc.stdout:
                log.write(line)
                log.flush()
                print(f"  [{stage}] {line.rstrip()}", flush=True)
                last_output[0] = time.monotonic()

        reader = threading.Thread(target=pump, daemon=True)
        reader.start()
        t0 = time.monotonic()
        cancelled = False
        while True:
            try:
                proc.wait(timeout=config.CANCEL_POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if cancel_marker(log_dir.name).exists():
                    print(f"  [{stage}] run cancelled: stopping the agent", flush=True)
                    _kill(proc)
                    cancelled = True
                    break
                if time.monotonic() - last_output[0] >= config.HEARTBEAT_SECONDS:
                    print(f"  [{stage}] still running ({duration(time.monotonic() - t0)} so far)", flush=True)
                    last_output[0] = time.monotonic()
        reader.join(timeout=10)
        seconds = time.monotonic() - t0
        ok = proc.returncode == 0 and not cancelled
        log.write(f"===== {'cancelled' if cancelled else 'finished'} after {duration(seconds)} "
                  f"(exit {proc.returncode})\n")

    print(f"  [{stage}] {'cancelled' if cancelled else 'finished'} after {duration(seconds)}"
          + ("" if ok or cancelled else f" (exit {proc.returncode})"), flush=True)
    record_timing(log_dir, stage, started, seconds, ok, tickers)
    if cancelled:
        raise Cancelled(f"run {log_dir.name} was cancelled during {stage}")
    return ok, log_path


_TIMING_COLUMNS = ["run_id", "stage", "started", "seconds", "duration", "ok", "companies", "tickers"]


def record_timing(log_dir: pathlib.Path, stage: str, started: datetime.datetime, seconds: float,
                  ok: bool, tickers) -> None:
    """Append one stage's duration to output/<thread>/timings.csv (this run)
    and data/stage_timings.csv (every run)."""
    row = [log_dir.name, stage, f"{started:%Y-%m-%d %H:%M:%S}", f"{seconds:.1f}", duration(seconds),
           ok, len(tickers), ",".join(tickers)]
    config.STAGE_TIMINGS_CSV.parent.mkdir(parents=True, exist_ok=True)
    for path in (log_dir / "timings.csv", config.STAGE_TIMINGS_CSV):
        _append_rows(path, _TIMING_COLUMNS, [row])


def run_timings(log_dir: pathlib.Path) -> list[dict]:
    """The stage timings recorded for one run (rows of <log_dir>/timings.csv; [] if none)."""
    path = log_dir / "timings.csv"
    return _read_csv(path) if path.exists() else []


def _newest(paths, since: float) -> pathlib.Path | None:
    """The most recently modified of `paths` changed at or after `since` (epoch seconds), or None."""
    fresh = [p for p in paths if p.stat().st_mtime >= since]
    return max(fresh, key=lambda p: p.stat().st_mtime) if fresh else None


def _read_csv(path: pathlib.Path) -> list[dict]:
    """The rows of the CSV at `path` as dicts keyed by its header."""
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ------------------------------------------------------------------ outputs

def latest_flagged() -> tuple[pathlib.Path | None, list[dict]]:
    """The newest search_agent flagged.csv and its rows ((None, []) if there's no run yet)."""
    runs = sorted((config.SEARCH_AGENT_DIR / "output").glob("*/flagged.csv"))
    return (runs[-1], _read_csv(runs[-1])) if runs else (None, [])


def extraction_manifest(since: float) -> dict[str, dict]:
    """The extraction agent's manifest written since `since`, as {ticker: row} ({} if none)."""
    path = _newest((config.EXTRACTION_AGENT_DIR / "output").glob("*/manifest.csv"), since)
    return {r["ticker"]: r for r in _read_csv(path)} if path else {}


def folder_name(company: str) -> str:
    """Report folder for a company -- the same rule as extraction_data_agent's
    folder_name(), which can't be imported (both packages are called `app`).
    Only used when extraction didn't run; otherwise its manifest's folder wins."""
    name = re.sub(r"Real Estate Investment Trust", "REIT", company, flags=re.I)
    name = re.sub(r"\((?:Holdings|Singapore)\)", "", name)
    name = re.sub(r"\b(Limited|Ltd\.?|Holdings|Corporation|Public Company|Group)\b", "", name, flags=re.I)
    name = re.sub(r'[\\/:*?"<>|.,]', "", name)
    return " ".join(name.split())


def documents(folder: str) -> list[pathlib.Path]:
    """The report files (DOC_SUFFIXES) in a company's folder under Data_Reports_for Agents/,
    sorted; [] if the folder doesn't exist.
    """
    d = config.DOCS_ROOT_DIR / folder
    return sorted(p for p in d.glob("*") if p.is_file() and p.suffix.lower() in config.DOC_SUFFIXES) if d.is_dir() else []


def bundle_dir(ticker: str) -> pathlib.Path:
    """Research_Agent_V3's knowledge-bundle folder for `ticker`."""
    return config.RESEARCH_AGENT_DIR / "data" / "bundles" / ticker


def needs_reingest(ticker: str, folder: str) -> bool:
    """True when the company's folder holds a document newer than its bundle
    -- V3 skips already-ingested tickers unless told to --force."""
    # _archive/ holds bundles replaced by earlier --force runs, not this one.
    files = [p for p in bundle_dir(ticker).rglob("*") if p.is_file() and "_archive" not in p.parts]
    docs = documents(folder)
    return bool(files and docs) and max(p.stat().st_mtime for p in docs) > max(p.stat().st_mtime for p in files)


def ingest_estimate(ticker: str, folder: str) -> dict:
    """What ingesting a company would involve, for the pre-ingestion check.

    V3's concept extraction makes about one Gemini call per page on every
    (re)build -- its OCR/vision caches only save stages 1-2 -- so the page
    count of the company's PDFs approximates the cost. A company whose bundle
    is newer than all its documents is skipped by V3, so it costs nothing.
    Non-PDF documents have no cheap page count and are listed separately."""
    import logging
    from pypdf import PdfReader
    logging.getLogger("pypdf").setLevel(logging.ERROR)  # font-decoding noise

    docs = documents(folder)
    up_to_date = has_bundle(ticker) and not needs_reingest(ticker, folder)
    pages, other = 0, []
    for p in docs:
        try:
            if p.suffix.lower() != ".pdf":
                raise ValueError
            pages += len(PdfReader(p).pages)
        except Exception:
            other.append(p.name)
    return {"documents": [p.name for p in docs], "pdf_pages": pages, "other_documents": other,
            "up_to_date": up_to_date, "est_gemini_calls": 0 if up_to_date else pages}


def has_bundle(ticker: str) -> bool:
    """Whether V3 has already built `ticker`'s bundle (its index.md exists)."""
    # Same test V3's ingestion uses to decide a ticker is already ingested.
    return (bundle_dir(ticker) / "index.md").exists()


def summary_report(ticker: str, since: float) -> pathlib.Path | None:
    """The summary agent's summary_report.md for `ticker` written since `since`, or None."""
    return _newest((config.SUMMARY_AGENT_DIR / "output" / ticker).glob("*/*/summary_report.md"), since)


def analysis(ticker: str, since: float) -> dict | None:
    """The analyst's result for `ticker` written since `since`: {"verdict", "pillars_met",
    "analysis_report" (path of the .docx, else the .md)}; None if there isn't one.
    """
    path = _newest((config.ANALYST_AGENT_DIR / "output" / ticker).glob("*/analysis.json"), since)
    if not path:
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    # Point people at the Word version when the analyst wrote one.
    docx = path.with_name("analysis_report.docx")
    report = docx if docx.exists() else path.with_name("analysis_report.md")
    return {"verdict": data["verdict"]["label"], "pillars_met": data["verdict"]["pillars_met"],
            "analysis_report": str(report)}


# ---------------------------------------------------------------- registries

def tracked_tickers() -> set[str]:
    """The tickers in Research_Agent_V3/companies.csv, upper-cased (empty if the file is missing)."""
    return {r["ticker"].strip().upper() for r in _read_csv(config.COMPANIES_CSV)} if config.COMPANIES_CSV.exists() else set()


def watchlist_tickers() -> set[str]:
    """The tickers on search_agent/watchlist.csv, upper-cased (empty if the file is missing)."""
    return {r["ticker"].strip().upper() for r in _read_csv(config.WATCHLIST_CSV)} if config.WATCHLIST_CSV.exists() else set()


def _append_rows(path: pathlib.Path, header: list[str], rows: list[list[str]]) -> None:
    """Append `rows` to the CSV at `path`, writing `header` first if the file is new or empty
    and fixing a missing final newline.
    """
    # An emptied-out file (0 bytes or only blank lines) needs its header
    # written too -- otherwise the first appended row would be read back as
    # the header and every later read would fail.
    new_file = not path.exists() or not path.read_text(encoding="utf-8").strip()
    if new_file:
        path.write_text("", encoding="utf-8")
    elif not path.read_bytes().endswith(b"\n"):
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n")
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(header)
        w.writerows(rows)


def register_companies(companies: list[dict]) -> list[str]:
    """Add companies to V3's companies.csv (skipping ones already there)."""
    known = tracked_tickers()
    rows = [[c["folder"], c["ticker"], c["company"]] for c in companies if c["ticker"] not in known]
    if rows:
        _append_rows(config.COMPANIES_CSV, ["folder", "ticker", "company_name"], rows)
    return [r[1] for r in rows]


def add_to_watchlist(companies: list[dict], approved_by: str) -> list[str]:
    """Add the approved `companies` not already on search_agent/watchlist.csv, noting who
    approved them and their verdict. Writes the file. Returns the tickers added.
    """
    known = watchlist_tickers()
    today = datetime.date.today().isoformat()
    rows = [[c["ticker"], c["company"], approved_by, today,
             f"Analyst verdict: {c.get('verdict', 'n/a')} ({c.get('pillars_met', '?')}/4 pillars)"]
            for c in companies if c["ticker"] not in known]
    if rows:
        _append_rows(config.WATCHLIST_CSV, ["ticker", "company_name", "approved_by", "approved_on", "notes"], rows)
    return [r[0] for r in rows]


def now() -> float:
    """The current time (epoch seconds) minus 1s, to compare agent output files' mtimes against."""
    # Output mtimes are compared against this; a second's slack covers
    # filesystems with coarse timestamps.
    return time.time() - 1
