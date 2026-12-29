"""The one Gemini call both steps use: JSON constrained to a Pydantic
schema, with linear backoff on transient errors."""

import threading
import time
from typing import TypeVar

from pydantic import BaseModel

from app.config import GOOGLE_API_KEY
from app.tracing import wrap_gemini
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
                raise RuntimeError("GOOGLE_API_KEY is not set (looked in summary_agent/.env and Research_Agent_V3/.env)")
            _client = wrap_gemini(genai.Client(api_key=GOOGLE_API_KEY), "summary_agent")  # traced when tracing is on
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


def generate_structured(
    model: str, system_prompt: str, user_content: str, schema: type[_T],
    stage: str = "", report: str = "", question: str = "", method: str = "llm",
) -> _T:
    """`stage`/`report`/`question`/`method` are context for the token-usage
    log (app/token_tracker.py) -- pass `stage` to have the call logged."""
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
                log_usage(stage, model, *_usage_tokens(response), report=report, question=question, method=method)
            if isinstance(response.parsed, schema):
                return response.parsed
            raise ValueError(f"response did not parse as {schema.__name__}")
        except (APIError, ValueError) as e:
            if attempt == 2:
                raise
            print(f"    [llm] retrying after error: {e}")
            time.sleep(8 * (attempt + 1))
