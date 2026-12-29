"""LangSmith tracing shared by the orchestrator and every agent (Phase 1 of
the eval pipeline, see evals/README.md).

Every agent is a separate program with its own `app` package, so this lives
at the top of sgx_workflow/ under a name no agent uses. Agents import it
through their own app/tracing.py (identical in every agent), which falls back
to no-ops if this file can't be found; with tracing off, every hook here is a
no-op too, so the agents run exactly as before.

What it provides:
- keys and settings from sgx_workflow/.env (they win over Windows variables);
- `wrap_gemini(client)`: every Gemini call becomes a traced LLM run;
- `unit(name, inputs=..., outputs=...)`: marks a function as an evaluation
  unit -- one traced run per call, its inputs/outputs shaped into the
  fields the evaluators need (see evals/records.py);
- `agent_run(name)`: the agent's root run, attached under the orchestrator
  node that started it (the parent's trace headers arrive in
  SGX_TRACE_PARENT), so a weekly run is one connected trace;
- `handoff_env()`: the env var an orchestrator node passes to an agent;
- `ThreadPool`: a thread pool that carries the trace context into threads.
"""

import contextlib
import functools
import json
import os
import pathlib
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

WORKFLOW_DIR = pathlib.Path(__file__).resolve().parent
DEFAULT_PROJECT = "sgx-workflow-v2"  # sgx_workflow_V2 (V1 traced to "sgx-workflow-dev"); prod comes later
PARENT_ENV = "SGX_TRACE_PARENT"


def _load_env() -> None:
    """sgx_workflow/.env values win over Windows variables of the same name
    (only non-empty ones), then dev defaults fill in what's unset."""
    try:
        from dotenv import dotenv_values
        for key, value in dotenv_values(WORKFLOW_DIR / ".env").items():
            if value:
                os.environ[key] = value
    except Exception:  # noqa: BLE001 -- no dotenv or unreadable .env: use the environment as is
        pass
    os.environ.setdefault("LANGSMITH_PROJECT", DEFAULT_PROJECT)
    if os.environ.get("LANGSMITH_API_KEY"):
        os.environ.setdefault("LANGSMITH_TRACING", "true")


_load_env()

try:
    from langsmith import traceable as _traceable
    from langsmith.run_helpers import get_current_run_tree, trace as _trace, tracing_context
    from langsmith.utils import ContextThreadPoolExecutor as ThreadPool
    _AVAILABLE = True
except Exception:  # noqa: BLE001 -- langsmith missing: tracing stays off
    ThreadPool = ThreadPoolExecutor
    _AVAILABLE = False


def enabled() -> bool:
    """True when tracing is on: langsmith is installed, LANGSMITH_TRACING is "true" and a
    LANGSMITH_API_KEY is set.
    """
    return (_AVAILABLE and os.environ.get("LANGSMITH_TRACING", "").lower() == "true"
            and bool(os.environ.get("LANGSMITH_API_KEY")))


@functools.lru_cache(maxsize=1)
def _git_commit() -> str:
    """The short git commit hash of sgx_workflow ("" if git or the repo isn't available)."""
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=WORKFLOW_DIR,
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:  # noqa: BLE001
        return ""


def metadata(**extra) -> dict:
    """Tags every run: which workflow run caused it, which project
    (dev/prod) and which code version -- what Phase 6 compares."""
    return {"workflow_run_id": os.environ.get("WORKFLOW_RUN_ID", ""),
            "project": os.environ.get("LANGSMITH_PROJECT", DEFAULT_PROJECT),
            "git_commit": _git_commit(), **extra}


def wrap_gemini(client, agent: str = ""):
    """A google-genai Client whose calls are traced as LLM runs."""
    if not enabled():
        return client
    try:
        import warnings
        from langsmith.wrappers import wrap_gemini as _wrap
        warnings.filterwarnings("ignore", message=r".*wrap_gemini is in beta.*")
        return _wrap(client, tracing_extra={"metadata": metadata(agent=agent), "tags": [agent] if agent else []})
    except Exception:  # noqa: BLE001 -- tracing must never break an agent
        return client


def unit(name: str, inputs=None, outputs=None):
    """Decorator: each call is one traced evaluation unit named `name`.

    `inputs(args: dict) -> dict` shapes the bound arguments into the fields
    the evaluators read; `outputs(result) -> dict` does the same for the
    return value. Both must only read -- never change -- what they get."""
    def decorate(fn):
        """Wrap `fn` as a traced unit (or return it unchanged when langsmith isn't installed)."""
        if not _AVAILABLE:
            return fn
        traced = _traceable(name=name, run_type="chain", tags=["eval-unit", name],
                            process_inputs=_safe(inputs), process_outputs=_safe(outputs))(fn)

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            """Call `fn`, traced with the unit's metadata when tracing is enabled; returns `fn`'s result."""
            if not enabled():
                return fn(*args, **kwargs)
            return traced(*args, **kwargs, langsmith_extra={"metadata": metadata(eval_unit=name)})
        return wrapper
    return decorate


def _safe(shape):
    """A shaping function that can't fail the traced call: on error the run
    records the error instead of the fields."""
    if shape is None:
        return None

    def shaped(value):
        """`shape(value)`, or {"_shape_error": ...} if shaping raised."""
        try:
            return shape(value)
        except Exception as e:  # noqa: BLE001
            return {"_shape_error": f"{e.__class__.__name__}: {e}"}
    return shaped


@contextlib.contextmanager
def agent_run(agent: str):
    """Wrap an agent's whole run: one root run named after the agent,
    attached under the orchestrator node that started it when there is one."""
    if not enabled():
        yield
        return
    try:
        parent = json.loads(os.environ.get(PARENT_ENV) or "null")
    except ValueError:
        parent = None
    try:
        ctx = tracing_context(parent=parent) if parent else contextlib.nullcontext()
        with ctx, _trace(name=agent, run_type="chain", inputs={"argv": sys.argv[1:]},
                         metadata=metadata(agent=agent), tags=["agent", agent]):
            yield
    finally:
        flush()


def handoff_env() -> dict:
    """{SGX_TRACE_PARENT: ...} for an agent subprocess started from inside a
    traced function (an orchestrator node), so its runs join this trace."""
    if not enabled():
        return {}
    run = get_current_run_tree()
    return {PARENT_ENV: json.dumps(run.to_headers())} if run else {}


def flush() -> None:
    """Send queued runs before the process exits."""
    if not enabled():
        return
    try:
        from langsmith.run_trees import get_cached_client
        get_cached_client().flush()
    except Exception:  # noqa: BLE001
        pass
