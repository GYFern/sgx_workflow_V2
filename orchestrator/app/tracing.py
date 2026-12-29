"""LangSmith tracing hooks from sgx_workflow/sgx_tracing.py (see
evals/README.md). Identical in every agent and the orchestrator -- edit one,
copy to the others.

If sgx_tracing.py isn't found (the agent was copied out of sgx_workflow/),
the hooks below are no-ops and the agent runs untraced.
"""

import contextlib
import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor

_WORKFLOW_DIR = str(pathlib.Path(__file__).resolve().parents[2])
if _WORKFLOW_DIR not in sys.path:
    sys.path.append(_WORKFLOW_DIR)

try:
    from sgx_tracing import ThreadPool, agent_run, enabled, flush, handoff_env, metadata, unit, wrap_gemini
except ImportError:
    ThreadPool = ThreadPoolExecutor

    def enabled() -> bool:
        """No-op fallback: tracing is always off without sgx_tracing.py."""
        return False

    def handoff_env() -> dict:
        """No-op fallback: no trace context to pass to a child process ({})."""
        return {}

    def flush() -> None:
        """No-op fallback: nothing to send."""
        pass

    def metadata(**extra) -> dict:
        """No-op fallback: returns the given metadata fields unchanged."""
        return extra

    def wrap_gemini(client, agent: str = ""):
        """No-op fallback: returns the Gemini client unwrapped."""
        return client

    def unit(name: str, inputs=None, outputs=None):
        """No-op fallback: a decorator that returns the function unchanged."""
        return lambda fn: fn

    @contextlib.contextmanager
    def agent_run(agent: str):
        """No-op fallback: a context manager that traces nothing."""
        yield
