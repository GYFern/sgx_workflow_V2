# sgx_workflow: instructions for Claude

An SGX stock-research workflow: a LangGraph orchestrator driving five agents
(search -> extraction -> Research_Agent_V3 bundle -> summary -> analyst), with
human checkpoints. Each folder has its own README.md.

## Rule: keep the READMEs in step with the code

**Every code change must update the README(s) it affects, in the same piece
of work, before reporting the change as done.** The user runs this project
from the READMEs, so a stale README is a bug.

After any edit to code, config, a .bat file or .env.example:

1. Find the READMEs that describe what changed. Usually the changed agent's
   own README; also `orchestrator/README.md` when the change affects how
   the workflow runs, what an agent receives or returns, a checkpoint, or a
   command. Search them for the old name, value, flag, path or behaviour.
2. Update every place that's now wrong or incomplete, including:
   - commands, flags and examples (`--approve`, `--stub`, ...);
   - defaults and settings tables (thresholds, models, paths, env vars);
   - file and folder names, output columns, report layout;
   - diagrams and step lists of the workflow;
   - known limitations or caveats the change adds or removes.
3. Match the README's existing style: plain sentences, tables for settings
   and columns, real examples (actual tickers, paths, outputs).
4. In the final message, list which READMEs were updated. If a change
   needed no README update, say so and why.

Also keep `.env.example` in step with any setting added, renamed or removed.

## Rule: a docstring on every function written

**Every function or method written (or substantially rewritten) gets a
succinct docstring saying what it does, what its inputs are and what it
returns**, so a reader can use it without reading the body.

- Start with one line on what it does and why it exists.
- Name the inputs that aren't obvious from their names and types: units,
  allowed values, defaults that matter (e.g. `since: "YYYY-MM-DD HH:MM:SS",
  when the loop started`).
- Say what it returns (shape and meaning, e.g. `(score 0-1 | None, reason)`)
  or, if it returns nothing, what it changes (a file written, feedback
  posted, a field set on the record).
- Mention side effects a caller must know about: paid API calls, network,
  files written, mutated arguments.
- Keep it short: a line or two for simple functions, a few lines at most for
  complex ones. Match the style of the surrounding module (plain sentences,
  no boilerplate `Args:`/`Returns:` blocks unless the module already uses them).

## Other project conventions

- **Python:** the shared environment is `..\.venv_invest` relative to this
  folder (`Investment_Workflow\.venv_invest`). Plain `python` on PATH is
  LibreOffice's, so call `.venv_invest/Scripts/python.exe` explicitly.
- **Agents are separate programs.** Every agent has a top-level `app`
  package, so the orchestrator runs each as a subprocess (`app/agents.py`)
  and never imports one agent from another.
- **`docx_report.py` is identical in summary_agent and analyst_agent.**
  Edit one, then copy it to the other.
- **`app/tracing.py` is identical in all five agents and the orchestrator**
  (LangSmith hooks from `sgx_tracing.py`). Edit one, then copy it to the
  others. A new LLM step that should be evaluated gets a
  `@unit("<agent>.<step>", inputs=..., outputs=...)` and matching checks in
  `evals/` (see `evals/README.md`).
- **Tracing in tests:** point LangSmith at a dummy address
  (`LANGSMITH_ENDPOINT=http://127.0.0.1:9`) or set `LANGSMITH_TRACING=false`
  so tests never send runs to the user's LangSmith account. The eval loop's
  judge (GPT-5.6-luna) and regression check (Gemini) are paid steps.
- **API keys:** never print or log a key's value. Keys are read from each
  agent's `.env`, falling back to `Research_Agent_V3/.env` (key B), in
  preference to the Windows `GOOGLE_API_KEY` variable, which must not be
  deleted.
- **Test without spending:** `python -m app.main weekly --dry-run` in
  `orchestrator/` fakes every paid or file-changing stage. Tests that write
  files go in the scratchpad, never into agent `output/` or `data/` folders.
- **Don't run paid steps** (Gemini calls, report downloads) without the
  user's go-ahead.
