# Orchestrator

A LangGraph workflow that wires the five agents together, with checkpoints
where a person (the human in the loop, HITL) takes over:

```
 weekly:   search_agent ─> shortlist top 5 new ─> HUMAN 1: approve / edit the shortlist
                                                            │
                                                  extraction_data_agent ─┐
 research: one company you name (no screen needed) ──────────────────────┤
                                                                         v
                                                       report on disk and current?
                                         no ──> HUMAN 2: upload the report, or skip it
                                                                         │ yes
                                    weekly only: HUMAN 3: confirm which companies to ingest
                                                                         │
                                                                         v
   register in companies.csv ─> Research_Agent_V3: build the knowledge bundle
                            ─> summary_agent ─> analyst_agent (verdict)
                                                                         │
                                       HUMAN 4: approve the watchlist from the verdicts
                                                                         │
                                       search_agent/watchlist.csv (screened every week)
```

| Touchpoint | When | What you do |
|---|---|---|
| **Approve the shortlist** (weekly runs only) | Straight after the screen, before any report is downloaded | The run lists the top 5 flagged stocks you haven't researched and aren't on your watchlist, plus the next 5 as alternates. `resume --approve` the ones to keep (shortlisted or alternates; `all` keeps the top 5, `none` drops them) and `--add` any other SGX ticker, flagged or not. Added tickers are checked on Yahoo straight away, so a typo is caught here. There's no limit of 5. Companies you don't keep or add are dropped from this run |
| **Upload a report** | Extraction found no annual report, or only an outdated one (e.g. FY2024 when FY2025 is due) | Save the report into the folder shown, then `resume`. `--skip` drops a company. For an outdated report, resuming without adding a newer one continues with the old report |
| **Confirm ingestion** (weekly runs only) | All reports are in place, before any Gemini spend | `resume --approve` the companies to ingest, or `--approve none`. The run shows each company's documents and estimated Gemini calls: about one per PDF page, or none if its bundle is already up to date. Companies not approved are dropped. A `research` run skips this step, since you started it yourself |
| **Start at research** | You have a report for a company the screen didn't shortlist | Put the report in its folder and run `research --ticker` (see [Starting at research for one company](#starting-at-research-for-one-company) for which folder). The workflow starts at the research agent (Research_Agent_V3's bundle build), so there's no screen and no download |
| **Approve the watchlist** | The analyst has given verdicts | `resume --approve` the companies to add. Buy and Watchlist verdicts are marked as recommended, but you can approve any analysed company |

## Run

From `orchestrator/`, with the shared environment active (`..\..\.venv_invest\Scripts\Activate.ps1`; it lives in `Investment_Workflow\`):

```
python -m app.main weekly                     # the full weekly flow
python -m app.main research --ticker V03.SI   # start at research for one company
python -m app.main status                     # every run and what it's waiting for
python -m app.main cancel --thread <id>       # stop a run for good (see "Cancelling a run")
```

### Starting at research for one company

You don't need to record the ticker or company name anywhere first.
`research --ticker` works them out:

1. **Company name:** from `Research_Agent_V3/companies.csv` if the ticker is
   already there, otherwise from Yahoo (`V03.SI` → Venture Corporation
   Limited).
2. **Report folder:** from that name, with Limited, Ltd, Corporation,
   Holdings and Group removed and "Real Estate Investment Trust" shortened to
   REIT: `Data_Reports_for Agents\Venture\`.
3. **Registration:** the run's register stage adds the row
   (`Venture,V03.SI,Venture Corporation Limited`) to
   `Research_Agent_V3/companies.csv`, which keeps the pairing from then on.

So just save the annual report in that folder and run the command. If the
folder is empty, the run pauses and prints its exact path; save the report
there and `resume`.

If your report is already in a folder with another name, or Yahoo doesn't
know the ticker:

```
python -m app.main research --ticker V03.SI --folder "Venture Corp"
python -m app.main research --ticker V03.SI --company "Venture Corporation Limited" --folder "Venture Corp"
```

When a run reaches a touchpoint, it pauses and prints what it needs and the
exact command to continue:

```
python -m app.main resume --thread <id> --approve all                       # shortlist: keep the top 5
python -m app.main resume --thread <id> --approve F34,P8Z --add S68          # shortlist: keep two, add your own
python -m app.main resume --thread <id>                     # after uploading
python -m app.main resume --thread <id> --skip C07.SI       # drop a company instead
python -m app.main resume --thread <id> --approve 5E2.SI       # ingestion: which to ingest
python -m app.main resume --thread <id> --approve C09.SI,5E2.SI [--approved-by name]   # watchlist
python -m app.main resume --thread <id> --approve C09.SI --evals no-regress           # watchlist, and this run's evaluation options
python -m app.main resume --thread <id> --approve none
python -m app.main retry  --thread <id>                     # re-run a stage that crashed
python -m app.main cancel --thread <id>                     # stop the run for good
```

**`<id>` is the run's thread id**, printed on the `=== run ...` line and in
the `Then:` command:

| Run started with | Thread id looks like |
|---|---|
| `weekly` | `weekly-2026-10-19_131735` |
| `weekly --dry-run` | `weekly-2026-10-19_131735-dry` |
| `research --ticker QC7.SI` | `research-QC7.SI-2026-10-19_131735` |

You can type just part of it, e.g. `--thread 2026-10-19_131735`. If that
matches exactly one run, the command uses it and prints
`(using run weekly-2026-10-19_131735)`. If it matches several, you get a
"did you mean…" list instead. `python -m app.main status` lists every run's
thread id.

A paused run is saved in `data/checkpoints.sqlite`, so you can resume it days
later from any terminal. Each run writes its stage logs and a final
`summary.md` to `output/<thread id>/`.

### Cancelling a run

`python -m app.main cancel --thread weekly-2026-10-21_175847` stops a run for
good, at any point:

| The run is… | What `cancel` does |
|---|---|
| waiting for you (shortlist, upload, ingestion or watchlist) | nothing more runs. A paused run isn't using anything, but this marks it as abandoned |
| stopped by an error | `retry` is refused from now on |
| running in another terminal | within 2 seconds the agent it's running is stopped (its whole process tree), the stage is logged as `cancelled` in `<stage>.log` and `timings.csv`, and no further stage starts. That terminal prints `run ... was cancelled during <stage>; stopped.` |
| finished | refused: there's nothing to cancel |

A cancelled run can't be resumed or retried; start a new one instead.
`status` still lists it, as `CANCELLED (cancelled 2026-10-21 18:13:54 it had
been waiting for you (upload); that step is dropped)`. An agent stopped mid-stage may leave a partial
output folder behind; nothing reads it unless you rerun that agent yourself.
No `summary.md` is written and no evaluation starts for a cancelled run.

`cancel` leaves a marker file, `data/cancelled/<thread id>.txt`, which the
run checks before every stage and every 2 seconds while an agent runs
(`CANCEL_POLL_SECONDS` in `app/config.py`).

### Approving the shortlist (weekly runs)

Right after the screen, before any report is downloaded, a weekly run pauses
with the top 5 flagged stocks you haven't researched and aren't on your
watchlist, plus the next 5 in the ranking as alternates.

**What you'll see:**

```
WAITING FOR YOU (approve_shortlist): ...
  - #2 F34.SI Wilmar International Limited: 4/5 (P/E <= 15; P/B <= 1; ...)
  - #7 5E2.SI Seatrium Limited: 4/5 ...
  ... (top 5)
Alternates (next in the ranking; you can approve these too):
  - #11 P8Z.SI Bumitama Agri Ltd.: 4/5 ...
  ... (next 5)
```

**How you answer:**

```
python -m app.main resume --thread <id> --approve all                  # keep the top 5 as they are
python -m app.main resume --thread <id> --approve F34, P8Z --add S68   # keep Wilmar, take an alternate, add SGX
python -m app.main resume --thread <id> --approve all, HMN             # top 5 plus one alternate
python -m app.main resume --thread <id> --approve none --add S68 D05   # only your own picks
```

| Flag | Takes | Notes |
|---|---|---|
| `--approve` | tickers from the top 5 or the alternates, `all` (the whole top 5) or `none` | `all` can be combined with alternates, e.g. `--approve all, HMN` |
| `--add` | any other SGX ticker, flagged or not | Each is checked on Yahoo before the run continues, so a typo (e.g. `ZZZZ9`) stops with an error instead of failing later |

- You can leave off `.SI` (`S68` becomes `S68.SI`), and separate tickers with
  commas, spaces or both.
- **PowerShell reads some tickers as numbers:** an unquoted `5E2` reaches the
  workflow as `500`. `--approve` turns it back into the shortlisted ticker,
  but for `--add` write `5E2.SI` or `'5E2'`.
- There's no limit of 5: everything you keep or add goes on to extraction.
- Companies you don't keep or add are dropped from this run.
- The run pauses here even when the screen finds nothing new, so you can
  still add your own picks (`--approve none --add ...`).

### Weekly schedule

The Windows Task Scheduler task **"SGX Search Agent"** runs `run_weekly.bat`
every Monday at 10:30am (Friday 6:05pm until 2026-12-07). If the PC was off
then, it runs soon after you next log in, and it wakes the PC from sleep. But
if the PC is shutting down as the task starts, the run counts as started and
failed, so Windows doesn't retry it: the task's last result is `3221225794`
(`0xC0000142`) and nothing reaches the log. That's what happened on Friday
2026-12-04, which is why it moved to Monday morning. If it happens, run
`python -m app.main weekly` yourself. The batch file runs
`python -m app.main weekly` and appends the output to
`output/scheduled_runs.log`.

A scheduled run doesn't notify you when it pauses. After it runs, check
`python -m app.main status` for runs waiting on an upload or an approval.
A scheduled run spends nothing until you approve the shortlist (report
downloads use Google Search on Gemini), and nothing beyond those downloads
until you approve ingestion.

To check the task: `Get-ScheduledTask -TaskName "SGX Search Agent" | Get-ScheduledTaskInfo`.

### Progress and timings

While an agent runs (search, extraction, bundle building, summary, analyst),
its output is shown live in your terminal, each line tagged with its stage,
and saved to `output/<thread id>/<stage>.log`:

```
  [ingest] started 14:42:55: python -m ingestion.fetch_and_ingest_batch --only F34.SI,5E2.SI  (...)
  [ingest] ...the agent's own progress lines...
  [ingest] still running (3m 00s so far)
  [ingest] finished in 24m 10s
```

If an agent prints nothing for a minute, a "still running" line appears, so
you can tell a long step from a stuck one. Set `HEARTBEAT_SECONDS` to change
the interval.

Each stage's duration is recorded in three places:

| Where | What |
|---|---|
| the stage's log line (`status`) | e.g. `ingest: exit ok in 24m 10s for 5 companies` |
| `output/<thread id>/summary.md` | a **Stage timings** table for the run, plus the total time agents ran (time waiting for you isn't counted) |
| `data/stage_timings.csv` | one row per stage per run (`run_id, stage, started, seconds, duration, ok, companies, tickers`), for comparing runs |

The evaluation that follows a weekly run times its own stages (collect, score,
regression, ...) in `../evals/output/eval_timings.xlsx`; see
[../evals/README.md](../evals/README.md), "Stage timings".

Timings are per stage, covering all of its companies together, since each
agent processes the run's companies in one go. Stubbed stages aren't timed.
If a run re-ingests some companies with `--force`, ingest has two rows.

### Token usage and cost

Every agent that calls Gemini logs each call (tokens, model, stage, ticker)
to its own `data/token_usage.xlsx`:

| Agent | Gemini calls logged |
|---|---|
| extraction_data_agent | Google-Search-grounded searches for annual reports |
| Research_Agent_V3 | image/table description and bundle building |
| summary_agent | classifying chunks and writing summaries |
| analyst_agent | pillar assessments and the verdict |
| search_agent | none; it makes no Gemini calls |
| evals | not Gemini: the eval loop's OpenAI judge calls (GPT-5.6-luna), in `evals/data/token_usage.xlsx`, same columns |

The orchestrator passes each agent `WORKFLOW_RUN_ID` (the run's thread id), so
every row is tagged with the run that caused it. Rows from an agent run on
its own have a blank Run ID. Token counts include what Google bills: tool-use
input tokens such as search results and URL-context pages, and thinking
tokens as output.

[app/costs.py](app/costs.py) stacks all the logs and prices them into
**`data/token_costs.xlsx`**, with sheets By run, **Evaluation**, By agent,
By day (including Google Search grounding charges) and All calls. The
Evaluation sheet has only the evaluation's cost: the judge's OpenAI calls and
the dev and regression-set checks' Gemini re-runs of the agents (Run ID `eval-*`), per
eval run, kind, agent, stage and model. By run and Evaluation have a
**Started** column, the date each run began. A regression check's Run ID is
`eval-commit-<hash>`, so checking the same commit again on another day reuses it
(e.g. `eval-commit-23507b2` on 2026-11-23 and 2026-11-26). Calls more than 6 hours
after that Run ID's previous call (`RUN_GAP_HOURS`) start a new run with its own
rows, so each check's rows add up to its report's cost table. The eval loop rebuilds the workbook
when it finishes and prints that loop's own breakdown (`costs.evaluation_breakdown`)
at the end of its output and report (see [../evals/README.md](../evals/README.md)). Prices are in
[app/config.py](app/config.py) (`PRICES_PER_M_TOKENS`, `GROUNDING_RULES`,
including GPT-5.6-luna and GPT-4o-mini for the judge); re-check them on the
provider's pricing page if you change model. The workbook is
rebuilt from the agents' logs each time, never appended to, and each run's
`summary.md` ends with that run's cost by agent and stage. Once a weekly run's
evaluation finishes, its `summary.md` also has the evaluation's own cost (judge
and regression re-runs) in the section just above that one.

```
python -m app.main costs                   # totals per agent (all time) + refresh the workbook
python -m app.main costs --thread <id>     # one run, by agent and stage
```

### Dry runs

`--dry-run` fakes every stage that costs money or edits another agent's files.
It logs what each stage would do, gives every company a fake "Watchlist"
verdict, and still stops at every touchpoint. Use it to check the wiring.
`--stub` fakes only the stages you list:

```
python -m app.main weekly --dry-run
python -m app.main weekly --stub register,ingest,summary,analyst,watchlist   # real screen + downloads
```

Stages: `search, extract, register, ingest, summary, analyst, watchlist`.

### Continuing from a search you ran on its own

If you ran search_agent by itself (`python -m app.main` in `search_agent/`)
and then decide to take its results through the rest of the workflow, start a
weekly run with the search stage stubbed:

```
python -m app.main weekly --stub search
```

- **`--stub search`** skips the screen and uses the **newest** run in
  `search_agent/output/`, i.e. the `flagged.csv` you just made. The first log
  line shows which run it picked, e.g.
  `[stub] search: using the newest existing search_agent run -> ...\output\2026-10-19_123500\flagged.csv`.
- **Every other stage runs for real**: the shortlist checkpoint, report
  downloads, the upload and ingestion checkpoints, bundle building, summary,
  analyst and the watchlist approval. It costs the same as a normal weekly
  run, minus the screen (which is free anyway).
- **No new search output is written**, so the next weekly run (e.g. Monday's)
  compares with your own search run, not with this one.
- **Run it before any newer search run.** "Newest" means the latest folder in
  `search_agent/output/`. If another search ran since yours (e.g. the
  scheduled Monday run), that one is used instead.
- Without `--stub search`, `weekly` would run a fresh screen first. That's
  harmless but adds another run folder, and the shortlist would come from the
  new screen rather than yours.

### Tracing and evaluation

Every run is traced to LangSmith (project `sgx-workflow-v2`; V1, the
`sgx_workflow` folder, traces to `sgx-workflow-dev`) when
`LANGSMITH_API_KEY` is set in `sgx_workflow_V2/.env` or Windows. See
[../evals/README.md](../evals/README.md) for the whole eval pipeline.

- **One trace per command.** Each `weekly`, `research`, `resume` or `retry`
  is a trace named `workflow <thread id>`. Each agent's runs nest under the
  graph node that started it: the orchestrator passes the node's trace
  context to the agent in `SGX_TRACE_PARENT`.
- **Your checkpoint answers are traced** as `human.decision` runs (shortlist,
  upload, ingest, watchlist): what was offered and what you decided. They're
  human labels for the evaluation.
- **Evaluation at the end of a weekly run.** When a weekly run finishes
  (after your watchlist approval), `python -m evals.loop --thread <id>`
  starts in the background:
  - it scores the run's traced units with code checks and a GPT-5.6-luna
    judge, queues failures (and a few passing spot checks) for your review,
    adds the runs you scored `human` = 0 to the **dev** sets, adds a few
    passing runs to the **regression** sets, and checks the regression sets:
    every regression test must still pass. The dev sets (your known failures)
    aren't run here; you run them while you change an agent;
  - the run's `summary.md` gets an **Evaluation** section with the report's
    path (`sgx_workflow_V2/evals/output/<thread id>/report.md`). When the loop
    finishes, it adds an **Evaluation token usage and estimated cost** section
    to the same `summary.md`. That section shows the GPT-5.6-luna judge's calls
    and the regression-set checks' Gemini re-runs, with tokens, estimated cost,
    subtotals and the total;
  - progress goes to `output/<thread id>/evals.log`, and a copy to
    `sgx_workflow_V2/evals/output/<thread id>/loop.log` next to the report (the
    one kept when you re-run the evaluation yourself).

  It's skipped for dry runs, `research` runs and when tracing is off. It
  costs OpenAI calls (the judge) and Gemini calls (regression re-runs).

  **Choosing what it does.** Defaults go in `sgx_workflow_V2/.env`, and one run
  can override them with `--evals`:

  | `.env` setting | Default | Meaning |
  |---|---|---|
  | `EVALS_AFTER_WEEKLY` | `true` | `false`: no automatic evaluation |
  | `EVALS_REGRESSION` | `true` | `false`: skip the regression-set checks (no Gemini re-runs) |
  | `EVALS_SET_BASELINE_IF_PASS` | `false` | `true`: a unit whose regression-set check is PASS becomes its last known good version (the baseline the report compares with). A FAIL or INCOMPLETE check never does |

  For one run, add `--evals` when you start it or at the watchlist step. A
  weekly run with no analysed company ends without a watchlist step, so set
  it at the start if you know you'll want it:

  ```
  python -m app.main weekly --evals no-regress
  python -m app.main resume --thread <id> --approve J69U.SI --evals baseline-if-pass
  ```

  | `--evals` word | This run's evaluation |
  |---|---|
  | `off` | none |
  | `full` | regression-set checks, baselines left alone (the defaults) |
  | `regress` / `no-regress` | run / skip the regression-set checks. `no-regress` also means no baseline |
  | `baseline-if-pass` | regression-set checks, and a unit that passes becomes its last known good version |
  | `no-baseline` | never change a baseline |

  Words can be combined (`--evals no-regress` or `--evals regress,baseline-if-pass`).
  Later words win, and words given at the watchlist step come after those given at
  the start. `summary.md`'s Evaluation section says which options the run used,
  and the log lists any `--evals` you gave. A baseline you want regardless of the
  result is still a manual `python -m evals.regress ... --set regression --set-baseline`
  (see [../evals/README.md](../evals/README.md)).

## How it fits the agents

- **Research agent = Research_Agent_V3.** V3 only builds the knowledge
  bundle; summary_agent reads it directly. V2's RAG research report isn't
  part of the workflow. The agents still default to V2 when run on their own,
  so the orchestrator passes two environment variables to every agent it runs
  (`AGENT_ENV` in [app/config.py](app/config.py)):
  - `RESEARCH_AGENT_DIR=../Research_Agent_V3`: summary_agent reads its
    bundles, `questions_V2.yaml` and `yfinance_server.py` from there, and every
    agent falls back to its `.env` for `GOOGLE_API_KEY`.
  - `TRACKED_CSV=../Research_Agent_V3/companies.csv`: search_agent and
    extraction_data_agent use it to tell which companies are already researched.

- **Subprocesses, not imports.** Each agent runs as
  `python -m ... --only <tickers>` in its own folder. The agents all have a
  top-level package called `app`, so importing two of them into one process
  would collide. Each stage's output goes to `output/<thread>/<stage>.log`.
- **Per-company tracking.** A company passes a stage only if that agent wrote
  a new output file for it during the stage: a bundle (its `index.md`), a
  `summary_report.md`, or an `analysis.json`.
  A company that fails is marked `failed`, and the rest carry on.
- **Never an empty `--only`.** The agents read an empty `--only` as "every
  company", so a stage with no companies left is skipped instead.
- **Edits to other agents' files.** The orchestrator makes two:
  - It appends companies to `Research_Agent_V3/companies.csv` (V3 only
    ingests listed companies).
  - It appends approved companies to `search_agent/watchlist.csv`.

  Both skip tickers that are already listed.
- **Re-ingesting.** V3 skips companies it has already ingested. When a
  company's folder has a document newer than its bundle (you uploaded a newer
  report), the orchestrator adds `--force`.
- **What the weekly shortlist skips:** companies already in `companies.csv` or on
  the watchlist. The watchlist is screened by search_agent itself every week.

## Before a real (non-dry) run

- Ingestion needs what Research_Agent_V3 needs: its `.env` and the
  PaddleOCR service for PDFs. SearXNG is no longer needed. See its README.
- **Cost.** Ingesting an annual report costs about one Gemini call per page,
  so a 200-page report means about 200 calls. Weekly runs stop for your
  approval before ingesting anything; the 5 reports shortlisted on
  2026-10-12 came to about 880 calls.
- The watchlist currently holds search_agent's **dummy** test rows, including
  City Developments, which is why the shortlist skips it. Replace them with
  your real watchlist first.
