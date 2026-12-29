"""Plain (synchronous) calls to LangSmith's SmithDB-backed v2 query and annotation-queue methods.

LangSmith retires `list_runs`, `list_runs_from_annotation_queue` and `add_runs_to_annotation_queue`
on 31 January 2027 (https://docs.langchain.com/langsmith/smithdb-sdk-migration). Their replacements
(`client.runs.query`, `client.traces.list_runs`, `client.annotation_queues.items.*`) are async even
on the regular `Client`, while the eval pipeline is synchronous and runs in thread pools. Each
function here runs its call to completion on one background event loop, reads every page, batches
run ids by 100, and returns plain lists, so the callers stay as they were.

Differences from the old calls that the callers rely on:
  - queries take project ids, not names (project_id());
  - a query without a start time sees only the last 24 hours, so every query here passes one
    (config.HISTORY_SINCE unless the caller gives an earlier or later one);
  - only the fields asked for are returned (RUN_FIELDS by default; the run's project is
    `project_id`, its parents `parent_run_ids`, root first);
  - queue listing needs a status and returns lookup keys (run, project, start time), not runs.
"""

import asyncio
import datetime
import threading

from . import config

# The fields records._record and the evals read from a run.
RUN_FIELDS = ["ID", "NAME", "RUN_TYPE", "START_TIME", "END_TIME", "ERROR", "INPUTS", "OUTPUTS", "EXTRA",
              "METADATA", "TRACE_ID", "PROJECT_ID", "PARENT_RUN_IDS", "FEEDBACK_STATS"]
QUEUE_STATUSES = ("needs_my_review", "needs_others_review", "archived")   # every item in a queue
WAITING = ("needs_my_review",)   # not yet reviewed by you: what the old queue listing returned
BATCH = 100   # run ids per query, items per queue add

_loop: asyncio.AbstractEventLoop | None = None
_lock = threading.Lock()
_projects: dict[str, str | None] = {}


def _wait(coro):
    """Run `coro` on the module's background event loop (started on first use) and return its
    result; safe to call from any thread. One loop for every call, so the client's async HTTP
    connection pool is never shared between loops."""
    global _loop
    with _lock:
        if _loop is None:
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, name="smithdb", daemon=True).start()
    return asyncio.run_coroutine_threadsafe(coro, _loop).result()


async def _all(make) -> list:
    """Every item of the async paginator `make()` returns, all pages."""
    return [x async for x in make()]


def _since(since) -> datetime.datetime:
    """`since` ("YYYY-MM-DD", a datetime, or None = config.HISTORY_SINCE) as an aware datetime."""
    if isinstance(since, datetime.datetime):
        return since if since.tzinfo else since.replace(tzinfo=datetime.timezone.utc)
    day = datetime.date.fromisoformat(str(since or config.HISTORY_SINCE)[:10])
    return datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc)


def project_id(client, name: str) -> str | None:
    """The id of the tracing project `name` (cached), or None if it doesn't exist."""
    if name not in _projects:
        try:
            _projects[name] = str(client.read_project(project_name=name).id)
        except Exception:  # noqa: BLE001 -- no such project (or no access)
            _projects[name] = None
    return _projects[name]


def query_runs(client, project: str, *, ids=None, since=None, fields=RUN_FIELDS, **params) -> list:
    """Runs of the tracing project `project` (a name or id) started since `since` (default
    config.HISTORY_SINCE), with `fields` filled in: client.runs.query, all pages. `ids` limits it
    to those runs (batched by 100). Other `params` (filter, is_root, run_type, ...) go to the
    query as they are. [] if the project doesn't exist."""
    pid = project if _is_uuid(project) else project_id(client, project)
    if not pid:
        return []
    base = {"project_ids": [pid], "selects": list(fields), "min_start_time": _since(since), **params}
    if ids is None:
        return _wait(_all(lambda: client.runs.query(**base)))
    ids = list(dict.fromkeys(str(i) for i in ids))
    out = []
    for start in range(0, len(ids), BATCH):
        chunk = ids[start:start + BATCH]
        out += _wait(_all(lambda: client.runs.query(ids=chunk, **base)))
    return out


def trace_runs(client, trace_id: str, project: str, *, filter: str | None = None, fields=RUN_FIELDS) -> list:
    """The runs inside one trace (client.traces.list_runs), optionally filtered (e.g.
    'eq(run_type, "llm")'), in start order. `project` is the trace's project id."""
    kw = {"filter": filter} if filter else {}
    resp = _wait(client.traces.list_runs(str(trace_id), project_id=str(project), selects=list(fields), **kw))
    return list(resp.items or [])


FEEDBACK_PAGE = 100   # items per page of client.list_feedback (the SDK pages by offset)


def feedback(client, run_ids, keys=None) -> list:
    """Every feedback item on `run_ids` (only `keys`, if given), each read exactly once.
    client.list_feedback pages by offset, 100 at a time, and a page boundary falling among items
    with the same timestamp (a bulk write gives hundreds) skips some: on 2026-12-02 a re-score's
    check read 4-6 of 420 runs as missing scores they had. So runs are read a few at a time
    (5, or 25 with `keys`), so a request fits on one page, and a request that fills a page is read
    again run by run."""
    ids = list(dict.fromkeys(str(i) for i in run_ids if i))
    kw = {"feedback_key": list(keys)} if keys else {}
    step = 25 if keys else 5
    out = []
    for start in range(0, len(ids), step):
        chunk = ids[start:start + step]
        got = list(client.list_feedback(run_ids=chunk, **kw))
        if len(got) >= FEEDBACK_PAGE and len(chunk) > 1:
            got = [fb for rid in chunk for fb in client.list_feedback(run_ids=[rid], **kw)]
        out += got
    return out


def queue_items(client, queue_id, statuses=QUEUE_STATUSES) -> list:
    """The run items of an annotation queue with any of `statuses` (default: all of them), each
    with .id (the queue item), .run_id, .project_id and .start_time."""
    out = []
    for status in statuses:
        out += _wait(_all(lambda s=status: client.annotation_queues.items.list(
            str(queue_id), status=s, item_type="RUN")))
    return out


def queue_runs(client, queue_id, statuses=WAITING, fields=RUN_FIELDS) -> list:
    """The runs in an annotation queue with any of `statuses` (default: waiting for your review),
    with `fields` filled in, read from each run's own project."""
    by_project: dict[str, list] = {}
    for it in queue_items(client, queue_id, statuses):
        if it.run_id and it.project_id:
            by_project.setdefault(it.project_id, []).append(it)
    out = []
    for pid, items in by_project.items():
        earliest = min((datetime.datetime.fromisoformat(i.start_time.replace("Z", "+00:00"))
                        for i in items if i.start_time), default=None)
        out += query_runs(client, pid, ids=[i.run_id for i in items], since=earliest, fields=fields)
    return out


def add_to_queue(client, queue_id, runs) -> None:
    """Add `runs` to an annotation queue: [(run_id, project_id, start_time ISO string)], 100 per call."""
    items = [{"item_type": "RUN", "run_id": str(r), "project_id": str(p), "start_time": t} for r, p, t in runs]
    for start in range(0, len(items), BATCH):
        _wait(client.annotation_queues.items.create(str(queue_id), items=items[start:start + BATCH]))


def _is_uuid(s: str) -> bool:
    """True if `s` looks like a UUID (a project id rather than a project name)."""
    import uuid
    try:
        uuid.UUID(str(s))
        return True
    except ValueError:
        return False
