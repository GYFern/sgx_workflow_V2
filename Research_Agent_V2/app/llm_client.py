"""Shared client for Google's Gemini API (google.genai).

Ported from OKF Wiki Builder V3.0.8's llm_client.py -- same retry
convention and JSON-mode/vision call shapes, adapted to read from
app.config instead of pydantic-settings.
"""
import base64
import time
from types import SimpleNamespace
from typing import TypeVar

from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import BaseModel

from app.config import GOOGLE_API_KEY
from app.token_tracker import log_usage

_T = TypeVar("_T", bound=BaseModel)
_client = genai.Client(api_key=GOOGLE_API_KEY)

# Linear backoff on transient API errors (e.g. 429/503 under concurrent
# load), then give up and let the caller's own fallback take over.
_MAX_RETRIES = 3
_RETRY_DELAY = 8  # seconds; backs off 8s, 16s, 24s


class StructuredResult:
    """`.parsed` / `.usage`, matching the shape callers depend on."""

    def __init__(self, parsed, usage):
        self.parsed = parsed
        self.usage = usage


def _usage_tokens(response) -> tuple[int, int]:
    usage = getattr(response, "usage_metadata", None)
    prompt_tokens = getattr(usage, "prompt_token_count", 0) if usage else 0
    completion_tokens = getattr(usage, "candidates_token_count", 0) if usage else 0
    return prompt_tokens or 0, completion_tokens or 0


def generate_structured(
    model: str,
    system_prompt: str,
    user_content: str,
    schema: type[_T],
    temperature: float = 0,
    max_tokens: int | None = None,
    stage: str = "",
    report: str = "",
    question: str = "",
    method: str = "",
) -> StructuredResult:
    """JSON-generation, constrained to `schema` (a Pydantic model) via
    Gemini's native response_schema= structured-output support.

    Retries on transient APIError (e.g. 429/503 under concurrent load).
    `stage`/`report`/`question`/`method` are optional context for the
    token-usage log (app/token_tracker.py) -- pass `stage` to have this call
    logged at all.
    """
    model_config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        temperature=temperature,
        response_mime_type="application/json",
        response_schema=schema,
    )
    if max_tokens is not None:
        model_config.max_output_tokens = max_tokens

    last_error: Exception | None = None
    for attempt in range(_MAX_RETRIES):
        try:
            response = _client.models.generate_content(
                model=model,
                contents=[user_content],
                config=model_config,
            )
            prompt_tokens, completion_tokens = _usage_tokens(response)
            if stage:
                log_usage(stage, model, prompt_tokens, completion_tokens, report, question, method)
            return StructuredResult(
                parsed=response.parsed,
                usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
            )
        except APIError as e:
            last_error = e
            if attempt < _MAX_RETRIES - 1:
                time.sleep(_RETRY_DELAY * (attempt + 1))
                continue
    raise last_error


def generate_text(
    model: str,
    system_prompt: str,
    user_content: str,
    temperature: float = 0,
    stage: str = "",
    report: str = "",
    question: str = "",
    method: str = "",
) -> str:
    """Plain (non-JSON) text generation -- used for the web-search fallback
    synthesis, which doesn't need a structured schema. `stage`/`report`/
    `question`/`method` are optional context for the token-usage log (see
    generate_structured's docstring)."""
    model_config = types.GenerateContentConfig(system_instruction=system_prompt, temperature=temperature)

    last_error: Exception | None = None
    for attempt in range(_MAX_RETRIES):
        try:
            response = _client.models.generate_content(model=model, contents=[user_content], config=model_config)
            if stage:
                prompt_tokens, completion_tokens = _usage_tokens(response)
                log_usage(stage, model, prompt_tokens, completion_tokens, report, question, method)
            return (response.text or "").strip()
        except APIError as e:
            last_error = e
            if attempt < _MAX_RETRIES - 1:
                time.sleep(_RETRY_DELAY * (attempt + 1))
                continue
    raise last_error


def _sniff_mime_type(image_bytes: bytes) -> str:
    """Detect image MIME type from its own magic bytes -- Gemini's
    Part.from_bytes requires an explicit mime_type. PaddleOCR-VL only ever
    emits PNG or JPEG, so this only needs to distinguish those two."""
    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return "image/jpeg"


def generate_vision(
    model: str, prompt: str, image_b64: str, temperature: float = 0, stage: str = "", report: str = ""
) -> tuple[str, float, bool]:
    """Describe a base64-encoded image given a text prompt, via Gemini.

    Returns (description, elapsed_seconds, thinking_leaked) -- thinking_leaked
    is always False (Gemini 2.5 Flash-Lite has thinking off by default);
    kept only so callers don't need a different return shape per backend.
    `stage`/`report` are optional context for the token-usage log (see
    generate_structured's docstring).
    """
    raw_b64 = image_b64.split(",", 1)[1] if "," in image_b64 else image_b64
    image_bytes = base64.b64decode(raw_b64)
    image_part = types.Part.from_bytes(data=image_bytes, mime_type=_sniff_mime_type(image_bytes))
    model_config = types.GenerateContentConfig(temperature=temperature)

    start = time.monotonic()
    last_error: Exception | None = None
    for attempt in range(_MAX_RETRIES):
        try:
            response = _client.models.generate_content(model=model, contents=[image_part, prompt], config=model_config)
            elapsed = time.monotonic() - start
            if stage:
                prompt_tokens, completion_tokens = _usage_tokens(response)
                log_usage(stage, model, prompt_tokens, completion_tokens, report)
            return (response.text or "").strip(), elapsed, False
        except APIError as e:
            last_error = e
            if attempt < _MAX_RETRIES - 1:
                time.sleep(_RETRY_DELAY * (attempt + 1))
                continue
    raise last_error
