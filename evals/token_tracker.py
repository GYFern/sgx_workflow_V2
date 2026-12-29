"""Per-call token usage log for every OpenAI (judge) request the evals make,
written to evals/data/token_usage.xlsx with the same columns as the agents'
Gemini logs, so orchestrator/app/costs.py stacks it into token_costs.xlsx
(the "Evaluation" sheet there also picks up the regression check's Gemini
re-runs, which the agents log themselves under Run ID `eval-<version>`).

- Stage:    the metric (judge.faithfulness, ...) or eval.patterns (clustering)
- Report:   the unit judged (summary.answer, ...)
- Question: the record judged, as the report labels it
- Run ID:   `eval-<thread or timestamp>` for the loop's judging,
            `eval-<version>` inside a regression check (WORKFLOW_RUN_ID)

Every call through a client from `logged()` is counted, whoever makes it
(DeepEval's metrics or evals' own judges). Rows are buffered and written
every FLUSH_EVERY calls and at exit: one workbook save per call would slow
a loop of ~1,500 judge calls. If the spreadsheet is locked (open in Excel),
rows are parked in token_usage_pending.csv and merged in on the next write.
"""

import atexit
import contextvars
import csv
import datetime
import os
import pathlib
import threading

from openpyxl import Workbook, load_workbook

DATA_DIR = pathlib.Path(__file__).resolve().parent / "data"
TOKEN_LOG_PATH = DATA_DIR / "token_usage.xlsx"
PENDING_PATH = DATA_DIR / "token_usage_pending.csv"  # rows parked while the spreadsheet is locked
FLUSH_EVERY = 50

_SHEET_NAME = "Token Usage"
_COLUMNS = [
    "Date", "Time", "Stage", "Method", "Model", "Report", "Question",
    "Input Tokens", "Output Tokens", "Total Tokens", "Run ID",
]

RUN_ID = ""   # set by evals.loop; otherwise WORKFLOW_RUN_ID (a regression check) is used
# What the current thread is judging: {"stage", "report", "question"}
context: contextvars.ContextVar[dict] = contextvars.ContextVar("eval_token_context", default={})

_buffer: list[list] = []
_lock = threading.Lock()
totals = {"calls": 0, "input": 0, "output": 0, "cost": 0.0}   # this process, for progress lines


def summary() -> str:
    """'123 judge calls, 456,789 tokens, ~$0.12' so far in this process."""
    t = totals
    return f"{t['calls']} judge calls, {t['input'] + t['output']:,} tokens, ~${t['cost']:.2f}"


def logged(client):
    """Count the tokens of every chat completion `client` makes (create and parse)."""
    targets = [getattr(client, "chat", None)] + [getattr(getattr(client, "beta", None), "chat", None)]
    for chat in filter(None, targets):
        completions = getattr(chat, "completions", None)
        for name in ("create", "parse"):
            fn = getattr(completions, name, None)
            if fn is None or getattr(fn, "_eval_logged", False):
                continue
            setattr(completions, name, _counting(fn))
    return client


def _counting(fn):
    """Wrap a client method `fn` so each call's token usage is logged; returns the wrapper."""
    def call(*args, **kwargs):
        """Call the wrapped method, log its usage (if the response has any) and return the response."""
        resp = fn(*args, **kwargs)
        usage = getattr(resp, "usage", None)
        if usage is not None:
            log_usage(kwargs.get("model", "") or getattr(resp, "model", ""),
                      usage.prompt_tokens or 0, usage.completion_tokens or 0)
        return resp
    call._eval_logged = True
    return call


def log_usage(model: str, prompt_tokens: int, completion_tokens: int) -> None:
    """Buffer one row for a single OpenAI call (completion tokens include reasoning)."""
    now = datetime.datetime.now()
    ctx = context.get()
    row = [
        now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), ctx.get("stage", "judge"), "openai", model,
        ctx.get("report", ""), ctx.get("question", ""),
        prompt_tokens, completion_tokens, prompt_tokens + completion_tokens,
        RUN_ID or os.environ.get("WORKFLOW_RUN_ID", ""),
    ]
    with _lock:
        totals["calls"] += 1
        totals["input"] += prompt_tokens
        totals["output"] += completion_tokens
        totals["cost"] += _price(model, prompt_tokens, completion_tokens)
        _buffer.append(row)
        if len(_buffer) >= FLUSH_EVERY:
            _flush_locked()


def _price(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Estimated USD from DeepEval's price table (0 if the model isn't in it)."""
    try:
        from deepeval.models.llms.constants import OPENAI_MODELS_DATA
        data = OPENAI_MODELS_DATA.get(model)
        return prompt_tokens * (data.input_price or 0) + completion_tokens * (data.output_price or 0)
    except Exception:  # noqa: BLE001
        return 0.0


def flush() -> None:
    """Write buffered rows to the spreadsheet now (also runs at exit)."""
    with _lock:
        _flush_locked()


atexit.register(flush)


def _flush_locked() -> None:
    """Append the buffered rows (and any parked in the pending CSV) to the spreadsheet;
    if it's locked (open in Excel), park them in the pending CSV instead. Caller holds _lock.
    """
    if not _buffer:
        return
    rows = list(_buffer)
    _buffer.clear()
    try:
        _ensure_workbook()
        wb = load_workbook(TOKEN_LOG_PATH)
        sheet = wb[_SHEET_NAME]
        if PENDING_PATH.exists():
            with PENDING_PATH.open(newline="", encoding="utf-8") as f:
                for pending in csv.reader(f):
                    sheet.append([int(x) if x.isdigit() else x for x in pending])
        for row in rows:
            sheet.append(row)
        wb.save(TOKEN_LOG_PATH)
        PENDING_PATH.unlink(missing_ok=True)
    except PermissionError:
        with PENDING_PATH.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows(rows)
        print(f"    [token_tracker] {TOKEN_LOG_PATH.name} is locked (open in Excel?) -- "
              f"{len(rows)} row(s) saved to {PENDING_PATH.name}; they'll be merged in on the next write")


def _ensure_workbook() -> None:
    """Create evals/data/token_usage.xlsx with its header row if it doesn't exist."""
    if TOKEN_LOG_PATH.exists():
        return
    TOKEN_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.active.title = _SHEET_NAME
    wb.active.append(_COLUMNS)
    wb.save(TOKEN_LOG_PATH)
