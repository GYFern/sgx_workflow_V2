"""Progress lines for the terminal and evals.log: timestamped step headers
with how long the previous step took, and N-of-M counters with elapsed time
and an estimate of the time left. Every line is flushed at once, so
evals.log shows where a background loop is while it runs.

log_to() also copies everything printed (and any crash) to a log file, and
run_child() passes a child process's output through it, so the regression
checks and unit tests land in the same file."""

import contextlib
import datetime
import os
import pathlib
import subprocess
import sys
import threading
import time
import traceback

_last_step = {"t": None}


def stamp() -> str:
    """The current time as "HH:MM:SS", for progress lines."""
    return f"{datetime.datetime.now():%H:%M:%S}"


def duration(seconds: float) -> str:
    """`seconds` as a short readable duration: "45s", "3m 12s" or "1h 4m"."""
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}h {m}m" if h else f"{m}m {s}s" if m else f"{s}s"


def say(text: str) -> None:
    """Print `text` and flush at once, so evals.log shows it while the loop runs."""
    print(text, flush=True)


def step(tag: str, title: str) -> None:
    """A step header; closes the previous step with its duration."""
    now = time.monotonic()
    if _last_step["t"] is not None:
        say(f"  (took {duration(now - _last_step['t'])})")
    _last_step["t"] = now
    say(f"\n[{stamp()}] [{tag}] {title}")


def end() -> None:
    """Close the last step."""
    if _last_step["t"] is not None:
        say(f"  (took {duration(time.monotonic() - _last_step['t'])})")
        _last_step["t"] = None


class _Tee:
    """A stream that writes to the original stream and to a log file."""

    def __init__(self, stream, log):
        """Tee to `stream` (the real stdout/stderr) and `log` (an open text file)."""
        self.stream, self.log = stream, log

    def write(self, text: str) -> int:
        """Write `text` to both; returns its length. A log closed meanwhile is skipped."""
        self.stream.write(text)
        try:
            self.log.write(text)
        except ValueError:   # log closed by another thread's late write
            pass
        return len(text)

    def flush(self) -> None:
        """Flush both the stream and the log."""
        self.stream.flush()
        try:
            self.log.flush()
        except ValueError:
            pass

    def isatty(self) -> bool:
        """Whether the real stream is a terminal (decides whether child processes get a window)."""
        return self.stream.isatty()

    def __getattr__(self, name):
        """Anything else (encoding, fileno, ...) comes from the real stream."""
        return getattr(self.stream, name)


@contextlib.contextmanager
def log_to(path):
    """Copy stdout and stderr to `path` (appended, under a header naming the
    command), including the traceback if the block crashes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as log:
        log.write(f"\n===== {datetime.datetime.now():%Y-%m-%d %H:%M:%S}  "
                  f"{pathlib.Path(sys.argv[0]).stem} {' '.join(sys.argv[1:])} =====\n")
        out, err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = _Tee(out, log), _Tee(err, log)
        try:
            yield
        except BaseException:
            log.write(traceback.format_exc())
            raise
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            sys.stdout, sys.stderr = out, err


def run_child(cmd: list[str], cwd, env: dict | None = None, timeout: float | None = None) -> int:
    """Run a child process, printing its output line by line through
    sys.stdout (so log_to() captures it too). No console window when the
    loop itself runs in the background. Returns the exit code."""
    hidden = not sys.stdout.isatty()
    sys.stdout.flush()
    env = {**(env or os.environ), "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if hidden else 0)
    deadline = time.monotonic() + timeout if timeout else None
    for raw in proc.stdout:   # bytes: text mode would turn every "\r" into a new line
        # A progress bar redraws its line with "\r": keep only its latest state.
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n").split("\r")[-1]
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
        if deadline and time.monotonic() > deadline:
            proc.kill()
            break
    return proc.wait()


class Counter:
    """Thread-safe 'done N of M' lines, printed about every `every` items
    (default: ~20 lines over the whole count) and at the last one."""

    def __init__(self, total: int, label: str, every: int | None = None, extra=None):
        """Count to `total`; print about every `every` items (default ~5%). `label` starts
        each line; `extra()`, if given, returns text appended to it (e.g. cost so far).
        """
        self.total, self.label, self.extra = total, label, extra
        self.every = every or max(1, total // 20)
        self.done = 0
        self.started = time.monotonic()
        self._lock = threading.Lock()

    def tick(self, n: int = 1) -> None:
        """Count `n` more done; prints a progress line when due and at the last item."""
        with self._lock:
            self.done += n
            if self.done % self.every and self.done != self.total:
                return
            elapsed = time.monotonic() - self.started
            left = elapsed / self.done * (self.total - self.done) if self.done else 0
            pct = f" ({self.done / self.total:.0%})" if self.total else ""
            line = (f"    [{stamp()}] {self.label} {self.done}/{self.total}{pct} · {duration(elapsed)} elapsed"
                    + (f", ~{duration(left)} left" if self.done < self.total else ""))
            if self.extra:
                try:
                    line += f" · {self.extra()}"
                except Exception:  # noqa: BLE001 -- a progress detail must never stop the loop
                    pass
            say(line)
