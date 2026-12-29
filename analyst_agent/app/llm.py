"""The one Gemini call every analysis step uses: JSON constrained to a
Pydantic schema, linear backoff on transient errors, token usage logged."""

import threading
import time
from typing import TypeVar

from pydantic import BaseModel

from app.config import GOOGLE_API_KEY
from app.market_labels import label_quant
from app.tracing import unit, wrap_gemini
from app.token_tracker import log_usage

_T = TypeVar("_T", bound=BaseModel)
_client = None
_client_lock = threading.Lock()


def _gemini():
    """The process's one Gemini client (traced), created on first use under a lock."""
    # One client per process, created under a lock: parallel callers (the eval
    # regression check runs 4 at once) would otherwise each create one, and a
    # replaced client is garbage-collected, which closes its connection while
    # its thread is still using it ("the client has been closed").
    global _client
    with _client_lock:
        if _client is None:
            from google import genai
            if not GOOGLE_API_KEY:
                raise RuntimeError("GOOGLE_API_KEY is not set (looked in analyst_agent/.env and Research_Agent_V3/.env)")
            _client = wrap_gemini(genai.Client(api_key=GOOGLE_API_KEY), "analyst_agent")  # traced when tracing is on
        return _client


def _usage_tokens(response) -> tuple[int, int]:
    """(input, output) tokens as Gemini bills them: input includes tool-use
    prompt tokens (e.g. search results or pages read via URL context), output
    includes thinking tokens."""
    usage = getattr(response, "usage_metadata", None)
    if not usage:
        return 0, 0
    n = lambda field: getattr(usage, field, 0) or 0
    return (n("prompt_token_count") + n("tool_use_prompt_token_count"),
            n("candidates_token_count") + n("thoughts_token_count"))


# Which analysis step a call is, from the `question` label analyse.py passes.
CALL_KINDS = {"Valuation + Numbers": "quant", "THE RIGHT MANAGEMENT": "management",
              "THE RIGHT BUSINESS": "business", "Verdict explanation": "verdict"}


def _unit_inputs(args: dict) -> dict:
    """The fields traced for one analyst call (the analyst.call unit): kind, ticker, model,
    schema and the user content.
    """
    return {"kind": CALL_KINDS.get(args.get("question", ""), args.get("question", "")),
            "ticker": args.get("report", ""), "model": args["model"], "schema": args["schema"].__name__,
            "user_content": args["user_content"]}


def _unit_outputs(result) -> dict:
    """The traced output of one analyst call: the structured result as a dict."""
    return result.model_dump() if hasattr(result, "model_dump") else {"output": str(result)}


@unit("analyst.call", inputs=_unit_inputs, outputs=_unit_outputs)
def generate_structured(model: str, system_prompt: str, user_content: str, schema: type[_T],
                        stage: str = "", report: str = "", question: str = "") -> _T:
    """Ask Gemini `model` for JSON matching `schema`, retrying transient errors; logs the
    tokens (stage, report, question) to data/token_usage.xlsx. One paid call (more on
    retries). Returns the parsed schema object; the quant call's has its missing
    "(Yahoo Finance)" labels added (market_labels.py), here so the trace, the judge
    and the eval tests see the same text as the report.
    """
    from google.genai import types
    from google.genai.errors import APIError

    config = types.GenerateContentConfig(
        system_instruction=system_prompt, temperature=0,
        response_mime_type="application/json", response_schema=schema,
    )
    for attempt in range(3):
        try:
            response = _gemini().models.generate_content(model=model, contents=[user_content], config=config)
            # Logged before the parse check: a response that fails to parse
            # (and is retried) still cost tokens.
            if stage:
                log_usage(stage, model, *_usage_tokens(response), report=report, question=question, method="llm")
            if isinstance(response.parsed, schema):
                break
            raise ValueError(f"response did not parse as {schema.__name__}")
        except (APIError, ValueError) as e:
            # Only transient failures are worth retrying: rate limits,
            # server errors, unparseable output. A 4xx like an unknown
            # model or bad key will fail the same way every time.
            code = getattr(e, "code", None)
            permanent = isinstance(e, APIError) and isinstance(code, int) and 400 <= code < 500 and code != 429
            if permanent or attempt == 2:
                raise
            print(f"    [llm] retrying after error: {e}")
            time.sleep(8 * (attempt + 1))
    # Outside the try: a labelling error must not retry (and pay for) the call.
    return label_quant(response.parsed, user_content) if CALL_KINDS.get(question) == "quant" else response.parsed
