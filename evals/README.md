# Evals: the agent improvement loop

Traces every agent run to LangSmith, scores what the agents produced, finds
recurring failures, turns the ones you confirm into **development tests**, keeps
a **regression set** of cases that already work, and checks whether a change to
an agent makes it better (dev) without breaking anything (regression) before
you ship it. The six phases follow "Architecting the Agent Improvement Loop:
Production-Grade Eval Pipelines".

```
 1 trace      every agent run -> LangSmith project sgx-workflow-v2    (sgx_tracing.py, automatic)
 2 collect    pull the evaluation units out of the traces             (records.py)
 3 score      code checks -> GPT-5.6-luna judge -> your reviews         (checks.py, judge.py, score.py)
 4 patterns   count, categorise and cluster the failures              (patterns.py)
 5 datasets   failures + spot checks -> your review queues; scored 0 -> dev tests;
              a few passing runs -> regression tests                  (datasets.py, targets.py)
 6 regress    re-run the REGRESSION set on the current agents: all must pass  (regress.py)
 + calibrate  your human scores vs the automated verdicts             (calibrate.py)
              all of it: python -m evals.loop                         (loop.py)
 dev set      run by hand while you change an agent: python -m evals.regress --set dev
```

## Status: in progress

The evaluation is ongoing, and its numbers are early reads, not settled results. Every weekly
run adds traces, review-queue items and regression tests, so the samples keep growing:

| | Now (calibration of 2026-12-23) | What grows it |
|---|---|---|
| Human reviews behind calibration | 301 since 2026-11-20: 6 researched companies, plus 2 stocks from screening only | Reviewing each week's queues |
| Agreement with the judges | Kappa intervals still wide (analyst.call 0.78, 95% interval 0.36 to 1.00; v3.page 0.45, 0.31 to 0.60); analyst.call is below the "rough" minimum of 15 spot checks and 30 reviews, and search.stock has no spot checks yet | More reviewed fails and spot checks per unit |
| Ready to gate | No metric yet: every regression FAIL still needs a human look | Condition 3 (stability) is measured from the next regression check on |
| Regression tests | 10 to 12 per unit (last check 2026-12-18), each run twice | Each week's promoted reviews add cases |
| Unit tests | 12 pytest rule tests for the search agent ([unit tests](#unit-tests-rules-no-trace-can-show)) | More rules covered, and tests for other agents' code-computed criteria |

So treat any single metric's score, kappa or pass rate here as provisional: the intervals in
[calibration.md](examples/calibration.md) and [metric_scores.xlsx](examples/metric_scores.xlsx)
narrow as more runs are reviewed, which is what the "rough" notes and the Ready-to-gate
rule are there to show.

**Examples** ([examples/](examples/)), snapshots of `output/` for reading on GitHub:

| File | What it shows |
|---|---|
| [research-N2IU.SI-2026-12-18_161436/report.md](examples/research-N2IU.SI-2026-12-18_161436/report.md) | One loop's report on the N2IU.SI research run: failures by category, review queues, regression checks, calibration and metric trends |
| [calibration.md](examples/calibration.md) | Cumulative judge calibration: agreement (kappa), pass tables, Ready to gate (as of 2026-12-23) |
| [calibration_cases.xlsx](examples/calibration_cases.xlsx) | Every reviewed case behind calibration.md: input, output, metric comment, human score and note |
| [metric_scores.xlsx](examples/metric_scores.xlsx) | Every score the loop has written, with the weekly trend per metric |

In the copies, local paths are repo-relative, LangSmith links keep their name but not
the URL (they need a login to the workspace), and file paths inside the workbook's cut-off
inputs read `<local path>`. The live `output/` folder stays out of git.

## V2: what changed from V1 (sgx_workflow)

V1 put every confirmed failure into one "regression" dataset per unit and gated
it as a regression suite (every test must pass, and nothing that passed may
fail). But a set of known failures is a **development (capability) set**: its
pass rate is low by nature and should rise, so V1's check read FAIL almost every
week and stopped telling you anything. And nothing protected what already
worked: a change that fixed 2 failures but broke 10 good answers went unnoticed,
since those 10 were never in a dataset. V2 separates the two:

| | Development set (`dev` split) | Regression set (`regression` split) |
|---|---|---|
| Holds | Failures you confirmed (`human` = 0), V1's 13 tests | Graduated dev tests, plus passing production runs added each weekly evaluation |
| Good looks like | Pass rate going **up** over versions; low is normal | **Every** test passes |
| Status | `IMPROVED` / `SAME` / `WORSE` against its baseline (`FIRST`, `INCOMPLETE`) | `PASS` / `FAIL` / `INCOMPLETE` |
| A failing test means | Not fixed yet | A bug in this version: something that worked is broken |
| When it runs | By hand, while you change an agent | After every weekly run (automatic) |
| Moves | Graduates to regression after passing 2 dev checks in a row (`python -m evals.sets graduate`; your decision) | Demote a bad seed with `python -m evals.sets demote` |

Also new in V2:

- **Flaky tests** (pass some repetitions, fail others) are listed separately and
  don't fail a regression check; a test flaky in 2 or more of its last 5 checks is
  flagged as likely judge variance. Results are reported as counts first
  ("3 of 4 (75%)"), since a percentage of a handful of tests is noisy.
- **Judge calibration** ([calibrate.py](calibrate.py)): your `human` scores are
  the golden labels for every reference-free metric. Each metric gets a
  false-fail rating ("fails trusted" or not); spot checks (a few
  passing runs queued for you each week) measure false passes. A **Ready to gate** table
  says which metrics could fail a regression check on their own (kappa with you, fails
  trusted, stable in the regression checks).
- **Reviewer notes are read**: "faithfulness fail correct; completeness wrong"
  tells calibration which metric was right when a run failed several.
- **Its own LangSmith project** (`sgx-workflow-v2`): datasets, queues and
  experiments are separate from V1's. Reviews you give in V1's queues
  (`sgx-workflow-dev-review-<unit>`) still become V2 dev tests
  (`EVAL_REVIEWS_FROM`), and `python -m evals.sets import` copies V1's tests in.
- Every check's per-test results are kept in `evals/data/history.json`
  (graduation and flakiness); V1's baselines are archived in `evals/data/v1/`.

Not built yet (V2's step 4): reference-based metrics, which need reference
answers you write for a small set of reports, and a held-out test set split by
report (see "What is evaluated" and "Reference answers").

## What is evaluated, per agent

"Built" means the metric runs today. Every metric needs **golden labels**, i.e.
verified judgements, but of two kinds:

- **Reference-free** metrics (faithfulness, citation accuracy, relevancy) compare
  the output with its own inputs. Their golden labels are your `human` scores on
  the judge's verdicts, which calibrate the judge (see "Judge calibration"). No
  reference answer is needed.
- **Reference-based** metrics compare the output with **a reference answer you
  write** (key facts, relevant pages, your assessment). Those are marked "Yes" in
  the "Reference answers needed?" column and are not built yet.

How each built metric's score is calculated is in "Metric reference" near the end.

| Agent | Metric | Layer | Reference answers needed? | Status |
|---|---|---|---|---|
| **Search** | Rules applied correctly (thresholds, floors, ranking) | Code (unit tests) | No; made-up quotes only | **Built**: `search_agent/tests/`, run by every loop |
| | Yahoo data plausible (P/E, P/B, yield, 52-week position) | Code | No | **Built** |
| | Yahoo data consistent (yield = rate ÷ price) | Code | No | **Built** |
| | Yahoo data accurate vs the annual report | Code + LLM extraction | Yes (light): figures from each report | Not built |
| | Usefulness of the shortlist | Human (your shortlist decisions) | No; recorded automatically | **Recorded** (`human.decision`) |
| **Extraction** | Report found | Code | No | **Built** |
| | Fiscal year is the latest due | Code | No | **Built** |
| **Research_Agent_V3** | Page label points to the right page (`page_matches_pdf`); no "not found" fragments | Code | No | **Built** |
| | OCR numbers match the PDF's text layer (chart descriptions excluded) | Code | No | **Built** |
| | OCR words match the PDF's text layer: precision and coverage, counted (information only) | Code | No | **Built** |
| | Fragments faithful to their page | LLM judge (DeepEval faithfulness) | No | **Built** |
| | Chart and image descriptions faithful to the image (`v3.image`) | LLM judge that sees the image (GPT-5.6-luna vision) | No | **Built**, at most `EVAL_MAX_IMAGES` per loop; failures you confirm become dev tests |
| | Recall / precision per checklist header | Code against your labels | **Yes**: pages per question | Not built |
| **Summary** | Citations present and resolve to input chunks | Code | No | **Built** |
| | Every factual sentence carries a citation (`citation_coverage`, information only) | Code | No | **Built** |
| | Faithfulness (minimum 0.95, every answer) | LLM judge (DeepEval) | No | **Built** |
| | Answer relevancy | LLM judge (DeepEval) | No | **Built** |
| | Citation accuracy (cited page supports the claim) | LLM judge (custom) | No | **Built** |
| | Completeness (key-fact recall) | LLM judge against a fact list | **Yes**: key facts per question | Not built |
| | Correct "not disclosed" answers | Code / LLM against your labels | **Yes**, including No cases | Not built |
| **Analyst** | Assessments valid; findings cite a page; cited pages are in its evidence (`findings_pages_resolve`) | Code | No | **Built** |
| | Every factual sentence of a finding carries a page reference (`citation_coverage`, information only) | Code | No | **Built** |
| | Faithfulness to the evidence (minimum 0.95) | LLM judge (DeepEval) | No | **Built** |
| | Agrees with the code-computed results and verdict | LLM judge (DeepEval G-Eval) | No | **Built** |
| | Citation accuracy: each cited page supports its finding | LLM judge (custom) against the evidence sentences tagged with that page | No | **Built** |
| | Assessments match your own judgement | Code against your labels | **Yes**: your assessment per question | Not built |
| | Verdict rule applied correctly | Code (unit tests) | No | Not built (unit tests) |

**Reference answers.** The reference-based metrics can share one annotation
effort. For each (company, question), record the relevant pages, the key facts
and your assessment, and V3 recall, summary completeness and analyst agreement
are all scored from that one record. Do it for a small, chosen set of reports
(10-20 cases), not for every failure; split by report, so a report used for
development is never in a held-out test set (pages and questions from the same
report are near-duplicates). The datasets already reserve a `golden` field for
it, and every test records its `report` in metadata.

## Setup

Keys go in `sgx_workflow_V2/.env` (copy `sgx_workflow_V2/.env.example`). They win
over Windows variables of the same name; leave one empty to use the Windows
variable instead.

| Setting | Default | Meaning |
|---|---|---|
| `OPENAI_API_KEY` | (Windows variable) | the GPT-5.6-luna judge |
| `LANGSMITH_API_KEY` | (Windows variable) | tracing, datasets, experiments. With no key, tracing is off and agents run as before |
| `LANGSMITH_ENDPOINT` | `https://api.smith.langchain.com` (US) | must match the region of the account the key belongs to, or every request fails with **403 Forbidden**. The region is in the address you log in at: `apac.smith.langchain.com` → `https://apac.api.smith.langchain.com`; `eu.smith.langchain.com` → `https://eu.api.smith.langchain.com`. This project's `.env` uses APAC |
| `LANGSMITH_PROJECT` | `sgx-workflow-v2` | V2's tracing project (V1 is `sgx-workflow-dev`). Dataset, queue and experiment names start with it, so V1, V2 and a later production project never mix |
| `LANGSMITH_TRACING` | `true` when a key is set | `false` switches tracing off |
| `EVAL_JUDGE_MODEL` | `gpt-5.6-luna` | the judge (set in `evals/config.py`; `gpt-5-mini` until 2026-11-23, when it was being deprecated; `gpt-4o-mini` until 2026-10-28). See "Changing the judge model" under Caveats |
| `EVAL_JUDGE_REASONING_EFFORT` | (empty) | the judge's reasoning effort, `low` / `medium` / `high`, sent with every judge call; empty = the API's default for the model. See "Faithfulness: borderline claims" under Judge calibration |
| `EVAL_FAITHFULNESS_RULES` | `deepeval` | faithfulness verdict rules: `deepeval` (its own: only a direct contradiction is unfaithful) or `wording` (also an overgeneralised or reworded claim, or a wrong count or figure: `judge.WORDING_RULE`) |
| `EVAL_FAITHFULNESS_MIN` | `0.95` | hard minimum, for **every** answer |
| `EVAL_REPETITIONS` | `2` | runs of each dev or regression test (LLM output varies) |
| `EVAL_MAX_IMAGES` | `50` | V3 image descriptions judged per loop (each is a vision call, about $0.001-0.005); the rest are listed as not scored |
| `EVAL_JUDGE_WORKERS` | `8` | records judged in parallel |
| `EVAL_REVIEWS_FROM` | `sgx-workflow-dev` | other projects whose `human`-reviewed runs also become V2 dev tests, and whose queues are counted under "awaiting your review" (V1's, so the backlog you review there still counts); empty for none |
| `EVAL_SEED_PER_RUN` | `2` | passing runs added to each unit's regression set per evaluation, spread over reports |
| `EVAL_REGRESSION_MAX` | `20` | stop seeding a unit's regression set at this many tests (each is re-run with Gemini, twice, every weekly evaluation) |
| `EVAL_SPOT_CHECKS` | `5` | passing runs per judged unit queued for your review per evaluation, to measure false passes and kappa (up to 20 a week over the 4 judged units). Was 2 until 2026-11-23 |
| `EVAL_GRADUATE_AFTER` | `2` | dev checks in a row a test must pass every repetition of to be ready to graduate |
| `EVAL_CALIBRATION_MIN` | `10` | reviews of a metric's fails before calibration rates it; "fails trusted" if at most 20% were overruled (one of the three Ready to gate conditions) |
| `EVAL_HISTORY_SINCE` | `2026-01-01` | the earliest run date LangSmith's run queries look at, for every "all history" lookup (your reviewed runs, calibration counts, metric trends). LangSmith's v2 queries see only the last 24 hours without a start date, so this must be before your first traced run |
| `EVAL_TRENDS_SINCE` | `2026-11-20` | the report's *Metric trends* count runs from this date (`""` = all history), and so does the whole *Judge calibration* section: counts, metric ratings and kappa (the reviews and the scored runs they're weighted by; only the cases file's case sheets list older reviews). Default: when V2's checks started |
| `EVALS_AFTER_WEEKLY` | `true` | (orchestrator) start the loop when a weekly run finishes |
| `EVALS_REGRESSION` | `true` | (orchestrator) that loop runs the regression-set checks; `false` adds `--no-regress` |
| `EVALS_SET_BASELINE_IF_PASS` | `false` | (orchestrator) that loop adds `--set-baseline-if-pass`: a unit whose regression-set check is PASS becomes its last known good version |

Packages: `langsmith`, `openai`, `deepeval`, `pypdf`, `pypdfium2`, `pytest` in the shared `.venv_invest`
(`pip install -r evals/requirements.txt`).

## Run

From `sgx_workflow_V2/`, with `..\.venv_invest\Scripts\Activate.ps1` active:

```
python -m evals.loop                                   # last 7 days of traces, all phases
python -m evals.loop --thread weekly-2026-10-19_131735   # one workflow run
python -m evals.loop --days 3 --units summary.answer,analyst.call
python -m evals.loop --no-regress                      # phases 1-5 only (no Gemini re-runs)
python -m evals.loop --no-seed                         # no passing runs -> regression sets, no spot checks
python -m evals.loop --no-unit-tests                   # skip the unit tests of code-only rules
python -m evals.loop --promote-reviewed                # only: failures you scored human = 0 -> dev tests, and reviewer notes -> tests' metadata; also adds the human rubric item to review queues missing it (free)
python -m evals.loop --examples unsupported_claim --unit summary.answer   # read one failure category
python -m evals.loop --resend-scores evals/output/weekly-2026-10-26_095257  # re-send saved scores (free)
python -m evals.regress --unit summary.answer --set dev --version prompt-v2          # the dev set: is it fixed?
python -m evals.regress --unit summary.answer --set regression --version prompt-v2   # the regression set: anything broken?
python -m evals.regress --unit summary.answer --set both --version prompt-v2 --set-baseline-if-pass   # before shipping
python -m evals.regress --unit summary.answer --set dev --version prompt-v2 --set-baseline
python -m evals.loop --thread <run> --set-baseline-if-pass   # the loop's regression checks: a unit that passes becomes its last known good version
python -m evals.sets status                            # dev/regression sizes, graduations due, flaky tests (free)
python -m evals.sets graduate --unit summary.answer    # ready dev tests -> regression set (free)
python -m evals.sets demote --unit summary.answer --test <id>   # a regression test back to dev (free)
python -m evals.sets import --from-project sgx-workflow-dev     # one-off: V1's tests -> V2's dev set (free)
python -m evals.calibrate                              # judge calibration -> evals/output/calibration.md + calibration_cases.xlsx (free)
python -m evals.trends [--since D] [--until D]        # metric trends -> evals/output/metric_scores.xlsx (free; also reads calibration for the kappa column)
python -m evals.rejudge [--dry-run] [--force]         # PAID: re-judge your reviewed runs with the current judge
python -m evals.calibrate --judge stored              # calibration with the original (older) judge's verdicts
python -m evals.note <run id> "code.ocr_coverage wrong: ...; code.ocr_words wrong: ..."   # replace a run's reviewer note (or add one to a run you scored without a note; --add: to any run), then show how calibration reads it (free; writes feedback)
python -m evals.note <run id>                         # show a run's note and how each metric's clause reads
python -m evals.score --label-failed [--dry-run]      # add eval.failed to runs scored before 2026-11-24 (free; writes feedback)
python -m evals.score --rescore-code --dry-run        # re-run the code checks on v3.page runs since 2026-11-20, judge scores kept; list what would change (free)
python -m evals.score --rescore-code [--since D] [--units u1,u2]   # ... and replace the changed code scores, eval.combined and eval.failed (free; writes feedback)
python -m evals.score --rejudge-citations ID1,ID2 [--dry-run]     # PAID: re-judge judge.citation_accuracy alone on those runs (summary answers, analyst calls) and replace it, eval.combined and eval.failed
python -m evals.timings                               # stage timings of every loop -> evals/output/eval_timings.xlsx (free; reads the loop logs)
```

**Which command when.** A weekly run starts only the plain
`python -m evals.loop --thread <run>` (see below), and that one full loop
already does the routine work: phase 5 adds the runs you scored `human` = 0 as
dev tests and seeds the regression sets, phase 6 runs the regression-set
checks, and the report includes the judge calibration. Everything else above is
a manual tool for one of these situations:

| Situation | Command |
|---|---|
| First use of V2 (once) | `python -m evals.sets import --from-project sgx-workflow-dev`, then `python -m evals.loop --promote-reviewed` (your V1 reviews) |
| You ran `python -m app.main research --ticker …` (not evaluated automatically) | `python -m evals.loop --thread <research run id>` (the id is in `python -m app.main status`) |
| You've just scored runs `human` = 0 in the queues and want them as dev tests now, not after next week's run | `python -m evals.loop --promote-reviewed` (free) |
| You changed an agent (e.g. a summary prompt) and want to know if it fixes the known failures | `python -m evals.regress --unit summary.answer --set dev --version prompt-v2` |
| ... and that it didn't break what worked | the same with `--set regression` (or `--set both` for both) |
| The dev check is IMPROVED and the regression check PASS, and you're keeping the change | `--set both --set-baseline-if-pass` (or `--set-baseline` on each set) |
| A dev check says tests are ready to graduate | `python -m evals.sets graduate --unit <unit>` |
| A seeded regression test turns out to be a bad case (e.g. you'd score it 0) | `python -m evals.sets demote --unit <unit> --test <id>` (the ID is next to the test's label in the report's "Failing now" line) |
| You want to know whether to trust the judge before acting on a FAIL | `python -m evals.calibrate` |
| You want several days of traces evaluated at once, not one run (e.g. several research runs) | `python -m evals.loop --days 3`, with `--units summary.answer` to limit it to some units |
| You want a cheaper or quicker loop | add `--no-regress` (no Gemini re-runs), `--no-seed` or `--no-unit-tests` |
| You want to read every failure of one kind, e.g. while fixing a prompt | `python -m evals.loop --examples unsupported_claim --unit summary.answer` |
| The loop's report says writing scores to LangSmith failed | `python -m evals.loop --resend-scores evals/output/<run>` (free) |

**The ones you'll use most** form one cycle:

1. Score failures and spot checks `human` = 0/1 in the review queues, with a
   Reviewer Note saying which check was wrong (e.g. "faithfulness fail correct;
   completeness wrong", "wrong DPU: report says 12.10"). To fix a note later
   without finding the run in the queue: `python -m evals.note <run id> "<new note>"`
   (the unit's run id from the ID button beside e.g. `v3.page`, not the trace id
   in the address bar; with no note text it just shows how the note reads).
2. Run `--promote-reviewed` to add the 0s as dev tests.
3. Fix the agent.
4. Run `evals.regress --unit … --set dev --version …` until it's IMPROVED.
5. Run `--set regression` (or `--set both`) to make sure nothing broke, and
   save the baselines once you keep the change.
6. Graduate the dev tests the check lists as ready (`evals.sets graduate`).

A baseline never changes on its own, except a set's first fully scored check
when it has none, or a good check (regression PASS, dev IMPROVED) when you
turned on `--set-baseline-if-pass` (for the automatic run:
`EVALS_SET_BASELINE_IF_PASS` or `--evals baseline-if-pass`).

**Automatically:** when a weekly run finishes (after your watchlist
approval), the orchestrator starts `python -m evals.loop --thread <run>` in
the background and notes it in the run's `summary.md`. It runs hidden, with
no window (its regression re-runs too). Progress goes to
`orchestrator/output/<run>/evals.log`; the loop is done when that log ends
with the report path. Dry runs, `research` runs and runs
with tracing off are skipped. It checks the **regression set** only; the dev
set is yours to run while you work on an agent. Whether it runs the
regression-set checks, and whether a passing check becomes the last known good
version, is set in `.env` (`EVALS_AFTER_WEEKLY`, `EVALS_REGRESSION`,
`EVALS_SET_BASELINE_IF_PASS`) or for one run with the orchestrator's `--evals`
(e.g. `weekly --evals no-regress`, or
`resume --thread <id> --approve J69U.SI --evals baseline-if-pass` at the
watchlist step). See "Evaluation at the end of a weekly run" in
[../orchestrator/README.md](../orchestrator/README.md).

**Progress** (terminal or `evals.log`, [progress.py](progress.py)): each step
starts with a timestamped header (`[14:02:11] [3/6] scoring: ...`) and ends
with how long it took. Long steps print a counter about every 5% (numbers
below are illustrative):
```
[14:02:11] [3/6] scoring: code checks, gpt-5.6-luna judge, your reviews
  scoring 412 record(s) (0 already scored in LangSmith): v3.page 391, summary.answer 16, analyst.call 5
    [14:05:40] scored 21/412 (5%) · 3m 29s elapsed, ~1h 4m left · 63 judge calls, 310,442 tokens, ~$0.21
  ...
  371 passed, 33 failed, 8 not scored; judge so far: 1,240 judge calls, 6,102,330 tokens, ~$4.10
  (took 1h 9m)
```
Counters cover collecting (per unit), scoring (with the judge's calls, tokens
and estimated cost so far), writing scores to LangSmith, clustering (per
category), and each regression check (`[v3.page] re-run and judged 12/38 ...`,
from its own process). The time left is a straight-line estimate from the
pace so far. The loop ends with its total time and a **token cost
breakdown** of this loop, also in the report ("Token cost of this
evaluation"), e.g.:
```
| Kind / agent / stage / model | Calls | Input tokens | Output tokens | Est. cost (USD) |
| judge (OpenAI) · evals · judge.faithfulness · gpt-5-mini | 1,180 | 5,210,400 | 1,402,113 | $4.1069 |
| ...
| **judge (OpenAI): subtotal** | ... |
| regression re-run (Gemini) · summary_agent · Writing Summary · gemini-3.5-flash-lite | 32 | 208,076 | 7,965 | $0.0823 |
| ...
| **regression re-run (Gemini): subtotal** | ... |
| **Total** | ... |
```
It's read from the token logs (see "Cost log (Excel)"), so it includes the
regression checks' own processes: their Gemini re-runs and their judging.
It counts this loop's Run IDs (`eval-<run>`, `eval-<version>`) from the time
the loop started, so an earlier loop with the same version isn't added in.
A loop for one workflow run (`--thread <run>`, which is what the orchestrator
starts) also copies this table into that run's
`orchestrator/output/<run>/summary.md`, as the section **Evaluation token
usage and estimated cost**, just above the run's own Gemini costs. The weekly
run writes `summary.md` before its evaluation starts, so the section appears
only when the loop finishes. Re-running the loop for the same run replaces the
section rather than adding a second one. A loop over several days
(`--days`) has no single `summary.md` and leaves them alone.

**Log file:** however the loop is started (terminal or after a weekly run),
everything it prints is also written to `evals/output/<run or
timestamp>/loop.log`, next to the report: the regression checks' and unit
tests' output too (their processes print through the loop), and the
traceback if the loop crashes. Re-running the same workflow run appends to
it under a new `===== <date time>  loop <arguments> =====` header, so earlier
runs' logs are kept even though the report is replaced. A progress bar
(LangSmith's, in a regression check) is logged as its final state, not every
redraw.

**Output:** `evals/output/<run or timestamp>/report.md` (summary, scores by
unit, failures by category with patterns and examples, your review and the
dev and regression sets, regression-set results, judge calibration,
the loop's token cost by kind, agent, stage and model,
your checkpoint decisions) and `records.jsonl` (every record and score).
`records.jsonl` is written as soon as scoring finishes. Each later step that
talks to LangSmith or OpenAI (clustering, adding tests, queueing for
review, reading your decisions) is retried after 15 s, 60 s and 120 s if
the connection drops; if it still fails, the report is written anyway and
its summary lists the step under `errors`. Rerunning the loop for the same
thread finishes those steps cheaply: scores already in LangSmith are reused,
and tests or review items already added are skipped.
Every score is also written to its run in LangSmith as feedback. The report
starts with **Find it in LangSmith**: direct links to the traces, each
unit's dataset (splits `dev` and `regression`) and each review queue.

**Missing scores in LangSmith.** Each score is sent straight away (in
parallel), so a write LangSmith rejects is printed ("couldn't write feedback
for ...") and counted at the end of the step. Up to 2026-10-29 scores went
through the SDK's background queue, which dropped writes silently: the
2026-10-26 rescore saved scores on only 267 of its 515 runs. A run without
`eval.combined` on its Feedback tab is one of those. Its scores are still in
the loop's `records.jsonl` and `report.md`. `--resend-scores <output folder>`
sends them to every run there missing them, without judging again (free; it
replaces any partial scores on those runs, keeps your `human` scores and the
category labels, then says how many are still missing). A normal re-run
would judge those runs again instead (paid), as they look unscored.

### Finding things in LangSmith

Your account is in the APAC region: open `apac.smith.langchain.com`.

| What | Where |
|---|---|
| Traces of a workflow run | Tracing project `sgx-workflow-v2` (V1's runs: `sgx-workflow-dev`), filter metadata `workflow_run_id` = the thread id |
| Scores on a run | The run's **Feedback** tab: `code.*`, `judge.*`, `eval.combined`, and your `human`. A score's **Reasoning** is why (e.g. the judge's explanation of a faithfulness score); `eval.category` only names the failed check. LangSmith shows every score alike, pass or fail, so a run with a metric below its pass mark also gets **`eval.failed`**, naming them (e.g. `judge.faithfulness`; its comment: `judge.faithfulness 0.9412 < 0.95`) |
| Runs that failed one metric | Tracing project, filter by feedback `eval.failed` (its value lists every metric below its pass mark, e.g. `code.ocr_coverage, code.ocr_number_coverage`) |
| How a judge score was reached | Click the `judge.*` score's source on the Feedback tab, or filter the project by tag `eval-judge` (see "Judge runs" below) |
| Dev and regression tests, and their checks | Left sidebar **Datasets & Experiments**: `sgx-workflow-v2-<unit>`; the **Examples** tab filters by split (`dev`, `regression`), the **Experiments** tab has the checks (`sgx-workflow-v2-<unit>-dev-<version>`, `...-regression-<version>`) |
| Failures and spot checks to review | Left sidebar **Annotation Queues**: `sgx-workflow-v2-review-<unit>`, one queue per unit (e.g. `sgx-workflow-v2-review-v3.page`). V1's queues (`sgx-workflow-dev-review-<unit>`) still count: a `human` score there becomes a V2 dev test |
| Failures of one category or pattern | Tracing project, filter by feedback `eval.category` or `eval.pattern` (see "Phase 4: patterns") |
| Records a check couldn't score | Tracing project, filter by feedback `<metric>` (e.g. `code.page_matches_pdf`) = `not_scored`; the comment says why |

Datasets and annotation queues belong to the **workspace**, not the tracing
project. The tracing project's own *Datasets & Experiments* tab only lists
datasets linked to it, so it shows "No datasets for sgx-workflow-v2" until
you click **Add existing datasets** there and pick the
`sgx-workflow-v2-*` datasets (a one-time step; the SDK can't make that
link). The report's links and the left sidebar work without it.

**Cost:**
- OpenAI (GPT-5.6-luna): every record not yet judged. Records are judged
  once; later loops reuse their scores from LangSmith (`--rescore` judges
  again, replacing the earlier `code.*`, `judge.*`, `eval.combined` and `eval.failed` scores
  on the run; your `human` scores are kept, and the `eval.category` and
  `eval.pattern` labels are rewritten in Phase 4).
- Gemini: the regression-set check re-runs each regression test twice
  (at most `EVAL_REGRESSION_MAX` = 20 per unit, so up to 40 re-runs per unit per
  week). `--no-regress` skips it. Dev checks cost the same per test but only
  run when you start them.

**Cost log (Excel).** Every OpenAI judge call (DeepEval's metrics, the
citation and image judges, failure clustering) is logged to
`evals/data/token_usage.xlsx` ([token_tracker.py](token_tracker.py)), with the
same columns as the agents' Gemini logs: Stage is the metric (`judge.faithfulness`,
... or `eval.patterns`), Report the unit, Question the record judged, and
Run ID `eval-<thread or timestamp>` for the loop's judging or
`eval-<version>` inside a regression check. The regression check's Gemini
re-runs are logged by the agents themselves, also under `eval-<version>`. At
the end of each loop, `orchestrator/data/token_costs.xlsx` is rebuilt; its
**Evaluation** sheet has just these calls, per eval run, kind (`judge
(OpenAI)` or `regression re-run (Gemini)`), agent, stage and model, with tokens
and estimated cost. Its **Started** column is the date each run began. The
same commit checked on another day reuses its `eval-<version>` Run ID but gets
its own rows (e.g. `eval-commit-23507b2` on 2026-11-23 and 2026-11-26). This
week's cost is then the rows for both Run IDs, `eval-<thread>` and
`eval-<version>`, on this week's Started date, the same calls as the report's
cost table. The report's summary says where it was written (or that
the workbook was open in Excel; then run `python -m app.main costs` in
`orchestrator/`). Judge calls are logged from 2026-10-28; earlier evaluations
show only their Gemini re-runs. Prices: `PRICES_PER_M_TOKENS` in
`orchestrator/app/config.py`; output tokens include GPT-5.6-luna's reasoning.

**Stage timings (Excel).** `evals/output/eval_timings.xlsx` ([timings.py](timings.py),
from 2026-11-27) gives how long each stage of each loop took. It's the eval
loop's counterpart of the orchestrator's `timings.csv`. It's rebuilt from every
loop's `evals/output/<run>/loop.log`, whose step headers are timestamped, so it
also covers loops run before it existed (from 2026-11-13, the first loop with a
log). The loop rebuilds it when it finishes, even after a crash; to rebuild it
yourself, run `python -m evals.timings` (free: it reads only the logs).

| Sheet | One row per | Columns |
|---|---|---|
| By run | loop | Run, Started, Finished ("stopped early" if it crashed), Total (min), minutes per stage, Records, Failures, Judge calls and cost of the scoring step |
| Stages | stage of a loop, plus each unit's regression check (`regression · v3.page`) | Run, Stage, Started, Seconds, Duration, Detail (e.g. `301 passed, 83 failed; 486 judge calls, ~$0.44`, or a unit's PASS/FAIL) |
| Notes | stage | what each stage covers |

The stages are collect, score, patterns, review queues and tests, regression,
calibration, trends, unit tests and report. A stage runs from its header to the
next one. E.g. weekly-2026-11-26_173535 took 19.1 min: score 7.8 and regression
7.0 (summary.answer 2m 3s, analyst.call 2m 34s, v3.page 1m 17s, v3.image 1m 4s).
Cost per stage is in `token_costs.xlsx` above. If the workbook is open in Excel,
it isn't rebuilt, and the loop's last line says so.

## Phase 1: what is traced

Every agent wraps its Gemini client, so each Gemini call is an LLM run, and
marks one function as its **evaluation unit**: one traced run per call, with
the inputs and outputs the scorers need.

| Unit | Agent, function | Traced inputs | Traced outputs |
|---|---|---|---|
| `search.stock` | search_agent `evaluate()` | the Yahoo fields the metrics come from | metrics, criteria met, score |
| `extraction.company` | extraction_data_agent `fetch_report()` | ticker, company | status, fiscal year, pages, source URL, notes |
| `v3.image` | Research_Agent_V3 `_describe_image()` | report, document hash, page number, image id (not the image: the eval loads it from V3's OCR cache) | the description |
| `v3.page` | Research_Agent_V3 `extract_page()` | page text (OCR), page number, document URI | concept fragments |
| `summary.answer` | summary_agent `summarise_question()` | question, every chunk (document, page, text) | answer with footnotes, sources |
| `analyst.call` | analyst_agent `generate_structured()` | kind (quant/management/business/verdict), user content | the structured output (the numbers call's with any missing "(Yahoo Finance)" labels added in code, from 2026-12-03) |
| `human.decision` | orchestrator checkpoints | what was offered | what you decided |

A weekly run is **one connected trace**: the orchestrator passes each graph
node's trace context to the agent it starts (`SGX_TRACE_PARENT`), and every
run is tagged with `workflow_run_id`, `project` and `git_commit`. Agents run
on their own are traced too, as separate traces.

How it's wired: [../sgx_tracing.py](../sgx_tracing.py), imported by each
agent's `app/tracing.py` (identical copies). If tracing is off or the module
is missing, every hook is a no-op.

## Phase 2: collecting

`records.collect()` lists unit runs with `is_root=False`, filtered by run
name, since a whole weekly run is far too big to judge as one item. Each
record keeps the inputs, outputs, latency, error, metadata, and the child
LLM runs (model, tokens, errors). `records.*_view()` reshape a record into
question / answer / contexts / cited pages, the same fields as DeepEval's
`LLMTestCase` (`input`, `actual_output`, `retrieval_context`).

Every LangSmith read goes through [smithdb.py](smithdb.py), which uses LangSmith's
SmithDB-backed v2 methods (`client.runs.query`, `client.traces.list_runs`,
`client.annotation_queues.items.*`; needs `langsmith>=0.16`). The old `list_runs`,
`list_runs_from_annotation_queue` and `add_runs_to_annotation_queue` stop working on LangSmith
Cloud on 31 January 2027 ([migration guide](https://docs.langchain.com/langsmith/smithdb-sdk-migration)).
Feedback on many runs is read with `smithdb.feedback` (from 2026-12-02), not one
`list_feedback` call per 100 runs. `list_feedback` pages by offset, 100 items at a time, and
a page boundary among items with the same timestamp (a bulk write gives hundreds) skips some:
after a re-score, 4-6 of 420 runs read as missing scores they had. `smithdb.feedback` reads 5
runs at a time (25 when it asks for one or two keys), so each request fits on one page, and
reads a request that fills a page again run by run.

The v2 methods are async, so smithdb.py runs them to completion and returns plain lists. Three
differences matter here:

- **A query without a start date sees only the last 24 hours.** smithdb.py always passes one:
  the loop's window (`--days`), or `EVAL_HISTORY_SINCE` for all-history lookups.
- **Queue items are lookup keys, not runs.** Adding a run to a review queue needs its project
  and start time, and "awaiting your review" reads each queued run from its own project.
- **Feedback must name the run's project.** Every score is written with its run's project id. If
  that id can't be found, the scores aren't written, and the run is reported as failed to write.

## Phase 3: three scoring layers

| Unit | Layer 1: code checks (free) | Layer 2: GPT-5.6-luna judge |
|---|---|---|
| summary.answer | no error; citations present; every cited page is among the input chunks; share of factual sentences cited (information only) | **faithfulness** (DeepEval); answer relevancy (DeepEval); citation accuracy (custom: does each cited page support its claim?) |
| analyst.call | no error; assessments valid; findings cite a page; every cited page is in the evidence it was given; output complete; share of findings' factual sentences cited (information only) | **faithfulness** (DeepEval); consistency with the code-computed results and decided verdict (DeepEval G-Eval), for quant and verdict calls; citation accuracy (custom: does the evidence tagged with each cited page support the finding?), for calls that cite pages |
| v3.image | no error (a non-empty description) | **image faithfulness**: GPT-5.6-luna sees the image and checks every statement in the description (custom judge) |
| v3.page | no error; page label matches the PDF page; no "not found" fragments; the page text V3 was given isn't mis-encoded (`input_garbled`); OCR numbers match the PDF's text layer, and the text layer's numbers are in the OCR (stricter on table pages); OCR word precision and coverage; local line order (information only) | **faithfulness** of the fragments to the page (DeepEval) |
| extraction.company | report found; fiscal year current | none |
| search.stock | P/E, P/B, yield plausible; yield = rate ÷ price; 52-week position 0-100% | none |

**Judge runs.** Every judge score has its own LangSmith run in
`sgx-workflow-v2`, named `judge.<metric>` and tagged `eval-judge`, with
metadata `scored_run_id` (the run it judged), `unit`, `ticker`,
`workflow_run_id`, `judge_model` and `threshold`. It shows:

| Metric | The run's output |
|---|---|
| faithfulness | `claims` found in the output, each with its `verdict` (`yes` / `no` / `idk`) and reason; `facts_in_context` found in the source text; `not_supported`: the claims that lost points. Score = claims not contradicted ÷ all claims |
| answer relevancy | `statements` in the answer with verdicts; `not_relevant` |
| consistency | the criteria and the `evaluation_steps` G-Eval derived from them |
| citation accuracy | each cited `claim` with `supported` and reason (analyst calls also show the `cited` pages); `not_supported` |

Under it are the GPT-5.6-luna calls themselves (faithfulness makes four:
facts, claims, verdicts, reason), each with its prompt, tokens and cost.
The score on the judged run links to this run (its source), and carries
the judge model, metric, threshold, DeepEval's cost estimate (`cost_usd`)
and the `not_supported` claims. Scores given before this was added
(2026-10-23) have no judge run; `--rescore` re-judges them (paid).

**The five OCR checks.** All compare V3's page text with the PDF's own text layer for that page. Except for `ocr_number_coverage`, V3's `[Figure: ...]` chart descriptions are left out: Gemini reads those numbers off chart images, which the text layer doesn't have, and they aren't OCR (on 2026-10-26 they caused 2 of the 3 `ocr_numbers` failures). Chart numbers are checked by the image judge instead (see "Image descriptions" below).

**Only the visible text layer** (from 2026-11-20). Some PDFs hold text beyond a page's edges, and a plain text extraction (pypdf's `extract_text()`) returns it as if it were on the page, so the checks expected text the page doesn't show. Two cases were found in the cached reports:

- **Tables spread over two facing pages**, placed whole on both pages and shifted so each shows its half. Frasers Centrepoint Trust AR 2025 p. 211 holds p. 210's three columns (Causeway Point, Northpoint City, Tampines 1) beyond its left edge. Also FCT p. 68-69 and 206-213, Seatrium p. 226-233, CapitaLand Investment p. 194-199, CapitaLand Ascendas REIT p. 48-73, QAF p. 198-207.
- **The printer's slug** in the trim area: every ComfortDelGro AR 2025 page carries "25_0091_ComfortDelGro AR 2025-37-FA-5.indd 10", whose numbers counted as missing from the OCR.

So when a page has at least 5 more words in its whole text layer than inside its visible area (the crop box), the checks use only the visible text, read character by character with `pypdfium2`. Every other page keeps pypdf's text, so scores there don't change. On the 12 cached reports (offline, 2026-11-20), 194 of 3,566 pages used the visible text. On those pages, 354 scores went up and 5 went down a little, e.g. FCT p. 211's `ocr_coverage` rose from about 0.5 to 0.96 and Seatrium p. 226's `ocr_table_number_coverage` from 0.32 to 1.0. ComfortDelGro's number coverage, which failed at 0.0-0.36 because of the slug, now isn't scored on most of pages 1-102: the slug held most of their numbers. One drop is a reader difference: pypdfium2 reads Thai Bev p. 11's axis labels as whole numbers ("3,500"), where pypdf split them into digits, so they now count as missing (0.88 → 0.59), like other charts' axis labels. If pypdfium2 isn't installed, the checks use pypdf's text everywhere, as before.

**After V3's text-layer correction** (from 2026-11-11, `Research_Agent_V3/ingestion/text_layer.py`): on pages it rewrites, the text blocks *come from* the PDF's text layer, so these checks no longer test PaddleOCR-VL there and score near 1 by construction. They still aren't meaningless:

- **They check the correction itself.** Precision drops if it repeats text (a line added back that a block already had); coverage drops if it loses text (a line neither kept in a block nor added back); `ocr_line_order` tests its re-sorting of blocks, since only the order *within* a block comes from the text layer.
- **They still test PaddleOCR on the pages it leaves alone**, which is where the known errors remain: pages with a table (Thai Bev: 236 of 391, e.g. p. 208's dropped column), product-brand pages (10+ images) and scanned pages (no text layer, so not scored).
- `page_matches_pdf` is unaffected.
- **Footnotes** (from 2026-11-13, `Research_Agent_V3/ingestion/footnotes.py`; from 2026-11-20 also the notes PaddleOCR labels `footer`, e.g. FCT p. 52's "10 Retail Sales Index, (2017 = 100) …", whose numbers `ocr_number_coverage` had listed as missing) are added at the end of a page's text, mostly from the text layer, so on the pages that have them they count toward these checks like corrected text does.

What none of them can see now is an error **in the text layer itself** (a font without a proper character map decoding as gibberish, hidden text): the correction copies it and the checks, which treat the layer as the truth, agree with it. And when a bundle is rebuilt with the correction, scores for corrected pages jump because of the correction, not because the OCR improved, so don't compare scores across a rebuild. Bundles built before it, and their runs in LangSmith, still carry PaddleOCR's text.

- `code.ocr_numbers` (pass mark 0.9): share of the OCR text's numbers (3+ digits or a decimal point, commas removed) found in the text layer. Numbers only, because a misread number changes an analysis and numbers can be matched exactly.
- `code.ocr_number_coverage` (pass mark 0.8; failures are `ocr_dropped`): the reverse of `ocr_numbers` -- of the text layer's numbers, the share the OCR text has too, **counted**. `ocr_numbers` catches a misread number but not a missing one: a dropped table column removes numbers without adding wrong ones, so it stays at 1.00, and a page the OCR read no numbers from isn't scored at all. Chart descriptions count here (a chart's numbers belong in its description). The running header ("Annual Report 2025") and the printed page number are left out, or every page would miss them. The comment lists the missing numbers, e.g. `6 of 29 text-layer numbers not in the OCR: 17516377 x3, 2024, 17106940, 409437`. On 2026-10-26 (offline trial): 287 pages scored, 12 below 0.8 -- dropped columns (Thai Bev AR p. 208's 2024 separate statements, p. 326-328), chart axis labels the description skipped (p. 6-10), and p. 75, where the OCR has none of the page's 29 numbers. Not scored with fewer than 5 numbers in the text layer. It can't catch numbers that are all present but attached to the wrong labels (p. 123: "Authorised share capital" and "Issued and fully paid-up capital" come before both their values, so the pairing is lost).

  **Chart axes** (from 2026-11-20; this check and `ocr_table_number_coverage`). A chart drawn as vector graphics has its axis ticks and axis years in the text layer, but Gemini's description gives the data, not the axis, so they counted as dropped: FCT AR 2025 p. 52's -10.0% ... 12.0% (0.80), p. 57's 82.0% ... 98.0% and 4Q 2019 ... 3Q 2025 (0.65), Thai Bev p. 11's 500 ... 3,500 (0.59). Now numbers inside an `image` or `chart` box (the same boxes and V3 OCR cache as `ocr_coverage`'s chart labels) that form an **evenly spaced run of 4 or more** and are missing from the OCR aren't counted; the comment ends with them, e.g. `14 chart axis numbers not counted (82.0, 84.0, ...)`. Signs are dropped when numbers are read, so -10 ... 12 counts as 0 ... 12. Every other chart number still counts: with -7.7% taken out of p. 52's description, 7.7 is reported missing. Data values that happen to be evenly spaced (four bars at 2, 4, 6 and 8) would be taken for an axis. On the 12 cached reports (offline, 2026-11-20), 50 of 750 chart pages scored higher, none lower, and 28 now pass (e.g. FCT p. 52 → 0.966, p. 57 → 1.0, Thai Bev p. 11 → 1.0).
- `code.ocr_table_number_coverage` (pass mark 0.9; failures are `ocr_dropped`): the same check on pages with a table (the page text has `<table`), under its own name so the stricter mark is visible. A dropped column or header row loses only a few of a table page's numbers: on Thai Bev AR 2025 (2026-11-12) p. 208's dropped 2024 column scored 0.79, p. 351's garbled header 0.80 and p. 215's dropped column and header row 0.83, all of which passed 0.8. At 0.9, 15 of 213 table pages fail; p. 218's misaligned row (0.946) still passes. Scores before 2026-11-12 are all under `ocr_number_coverage`.
- `code.ocr_words` (pass mark 0.95, from 2026-11-12; failures are `ocr_garbled`; not scored on brand pages): word **precision** -- of the OCR text's words (4+ letters), the share the text layer also has, **counted**: a word the OCR has 5 times and the layer 2 times scores 2 of 5. Low means misread words or **repeated text** (a table row written twice). The comment names the words the OCR has too many of. Pages where it is low usually have text inside images (tenant names, logos). On 2026-10-26: mean 0.990, 4 of 375 pages below 0.9. (Before 2026-11-10 it compared distinct words, so it couldn't see repeats.)
- `code.ocr_coverage` (pass mark 0.9, from 2026-11-12; failures are `ocr_dropped`; not scored on brand pages): word **coverage** -- of the text layer's words, the share the OCR text has, counted the same way. Low means text the OCR **left out**: a skipped paragraph, a table's column headers, output cut off. Precision can't see that (every word the OCR did write is on the page). The comment gives the OCR/layer length ratio and the words most under-counted, e.g. `OCR/layer length 0.32; under-counted: chief 0 of 10, appointed 0 of 7`. Watermarks and text drawn twice in the PDF lower it too, so it's a lead to check, not proof.

  **Running headers and section tabs** (from 2026-11-20; also `ocr_number_coverage` and `ocr_table_number_coverage`). Most reports repeat lines on every page that the OCR leaves out on purpose (PaddleOCR labels them header or footer): the report's name ("Seatrium Limited Annual Report 2025"), section tabs ("Contents · Overview · Business review · Asset portfolio · …" on 107 of FCT AR 2025's 222 pages) and statement headers ("Notes to the financial statements"). They don't help an answer, but they counted as dropped text, e.g. FCT's `under-counted: asset 0 of 1, business 0 of 1, contents 0 of 1, corporate 0 of 1, …`. Now a **running line** -- a text-layer line in the **top 10% or bottom 8%** of the visible page whose words (digits aside) are on at least 10% of the report's pages and at least 3 -- isn't counted when the OCR doesn't have it; when the OCR has it, it still counts as found. The comment says how many words were left out, e.g. `; 14 words of running headers/section tabs not counted`. Each report's text layer is read once to find them (`pypdfium2`, by each character's position; without it nothing is left out). Only the page's edges count because that's where borders sit (tabs and report names 4-7% from the top, footers 95-97% down), while lines repeated lower down are content: Thai Bev AR 2025's subsidiaries table repeats its column headers ("Company / Location · Type of Business · Paid-up Capital · No. of Shares Issued · % Shareholding Held") on PDF p. 80-120 at 13-17% down, and a dropped header row there must still be caught. On the 18 cached reports (offline, 2026-11-20): `ocr_coverage` rose on 3,261 pages and 166 now pass (FCT 30, Seatrium 30, Frasers Logistics & Commercial Trust 27, Jardine Matheson 17), number coverage rose on 285 pages and 12 now pass, and no score went down. Thai Bev's running lines are its report name and the "Financial Statements" tab. Since running headers no longer cost a few percent, the 0.9 pass mark (set below with them) is now slightly more lenient.

  **Chart labels** (from 2026-11-19). A chart drawn as vector graphics has its labels in the text layer, but the OCR text only has them inside Gemini's `[Figure: ...]` description, which the word metrics otherwise leave out. So the text-layer words inside an `image` or `chart` box (the boxes PaddleOCR found, read from V3's OCR cache `Research_Agent_V3/data/ocr_cache/<pdf hash>.json`) are looked for in the page's figure descriptions, and the words outside the boxes in the rest of the OCR text, as before. The comment then says how many chart-label words the descriptions have and which are missing, e.g. `chart labels in figure descriptions 31 of 34; chart labels missing: petrol 0 of 1, service 0 of 1, stations 0 of 1` when Gemini leaves a bar out. A chart the OCR didn't find has no box, so its labels still count as dropped text. Labels drawn into a picture (a raster image) aren't in the text layer, so only `judge.image_faithfulness` (v3.image) checks those. Characters are placed by their own boxes (read with `pypdfium2`) onto the OCR's page image, which shows the page's crop box. If the PDF's OCR isn't cached or `pypdfium2` isn't installed, the check works as before. On Frasers Centrepoint Trust AR 2025 (offline, 2026-11-19), 24 pages scored higher and none lower, and 11 that failed only because of chart labels now pass (e.g. p. 52's Chart 9, retail sales growth: 0.835 → 0.96). A running header that sits inside a full-page image's box shows up under "chart labels missing" (FCT p. 50, 56: `frasers`, `centrepoint`, `annual`); that's harmless.

  On 2026-10-26 (offline trial): mean 0.942, 47 of 375 pages below 0.9, 18 below 0.8; the lowest (Thai Bev AR p. 190, 0.31) was missing most of the page's text, and on the statements of changes in equity (p. 212, 214) the numbers were there but column headers like "reserve" weren't.

  **How the word pass marks were set** (2026-11-12, Thai Bev AR 2025 after V3's text-layer fix): `ocr_words` has median 1.0, and 0.95 fails 10 pages once brand pages are skipped (16 with them), including p. 351's garbled header (0.927). `ocr_coverage` has median 0.971 (running headers alone cost a few percent), so only severe loss stands out: p. 212/214's missing column headers (0.43-0.47) and p. 75, where the OCR lost most of the page (0.40). 0.9 fails 34 pages once brand pages are skipped. **Brand pages** are product grids whose labels sit around images (p. 52-72): a page with 10 or more `[Figure: ...]` descriptions, the same rule as V3's text-layer fix. Their small label boxes miss or double the text layer's labels, so both word metrics are low for no real reason and neither is scored there. Neither metric sees a dropped column (p. 208, 215, 218 score 0.96-1.0 on both): that's `ocr_table_number_coverage`'s job. In all, 47 of Thai Bev's 391 pages fail at least one OCR check, so expect that many more pages per report in the review queue.

- `code.ocr_line_order` (information only, never fails a page): **local reading order**. Each OCR line is matched to the same line in the text layer (also joined with the next 1-2 lines, as the PDF wraps lines the OCR keeps whole; for a repeated line like "2023 – Present", the occurrence nearest the previous match). An **inversion** is two consecutive OCR lines that are 1-3 lines the other way round in the text layer: a swap that can put an item under the wrong heading. Big jumps (a sidebar, a name block stored mid-page) are layout and not counted, since the text layer has no reliable whole-page order. Score = consecutive pairs in order ÷ all pairs; the comment quotes each inversion, e.g. `OCR has "2023 - Present" before "Thai Beverage Training Co., Ltd. (August 2024)", the PDF the other way round` (Thai Bev AR p. 46, where this put a 2024 role under 2023). On 2026-10-26 (offline trial): 133 pages scored, 33 with an inversion. About 17 were brand pages (p. 52-71), labels around product images with no true order; the rest were mostly real: CV pages where a role title or date heading moved (p. 32, 39, 45, 46, 49, 50) and swapped paragraphs (p. 251). One-word lines (6+ characters) are matched too: without them p. 32's "Chairman", moved below the company it belongs to, wasn't seen. Not scored for most table pages: V3 writes tables as cells, the layer as rows, so fewer than 5 lines match. It also can't see numbers parted from their labels (p. 123).

The other four count words and ignore order, so columns or sidebars read in a different order than the text layer stores them don't lower either score. That's why there's no word error rate (WER): it needs a reliable reading order, and a PDF's text layer doesn't have one. Table markup (`<td style=...>`), ligatures and words broken across lines are normalised first.

**Image descriptions (`v3.image`).** V3 has Gemini describe every image on a page; the description goes into the page text as `[Figure: ...]`, and its numbers are read off the image, so no text layer can check them. Each description is traced as a `v3.image` unit that records which image it was (document hash, page, image id), not the image. The eval loads the image from V3's OCR cache (`Research_Agent_V3/data/ocr_cache/<hash>.json`) and GPT-5.6-luna looks at it at high detail: it lists every statement in the description (each number with what it measures, labels, years, units, trends) as `supported`, `contradicted` or `not visible`. Score = supported / all; pass mark 0.9; failures are `chart_misread`. **Estimated values** (from 2026-11-20): Gemini reads unlabelled chart points off the axis and hedges them ("FY24 is approximately 14.0"); the judge used to call these `not visible`, since no label prints that number, which failed correct descriptions (FCT AR 2025 p. 30, monthly shopper traffic). Now printed values (data labels, table cells) must still match exactly, but a hedged estimate ("approximately", "about", "around", "~") is `supported` when the point sits within about 5% of the axis range of it and `contradicted` only when clearly elsewhere. An estimate on a chart with no axis scale or gridlines can't be checked either way: it's `unscaled estimate` and left out of the score (the comment says how many), and an image with nothing else to check isn't scored. The judge run shows each statement and verdict, with the image in its GPT-5.6-luna call. Not judged, at no cost, and listed under "Not scored": images V3 called decorative or unclear (its fixed answers), images no longer in the OCR cache, and anything over `EVAL_MAX_IMAGES` (50) per loop. Descriptions are made once per report (later runs read `resolved_cache`), so images appear in the eval only for newly ingested reports. Failures you confirm (score `human` = 0) become dev tests (see Phase 5 and 6).

**Citation accuracy for the analyst.** The analyst never sees the report's pages: its evidence is the summary report, whose sentences end in references like "(Thai Bev AR 2025.pdf, p. 123)". So each cited claim in its output (the text before each reference; split at references, not at full stops, so "Mr." doesn't break a claim) is checked against the evidence sentences tagged with the same document and page (`records.analyst_claims`, at most 40 claims, one GPT-5.6-luna call per call). That asks whether the analyst cited its evidence correctly; whether the summary cited the report correctly is the summary's own citation accuracy. It differs from faithfulness, which pools all the evidence and only fails on contradictions: a figure that is in the evidence but under another page passes faithfulness and fails citation accuracy. Pass mark 0.9, as for the summary; failures are counted as `wrong_citation`.

**Not scored records.** A record whose main judge didn't run is counted apart: the report's **Passed (of scored)** column is out of the records that were scored, a **Not scored** column counts the rest, and `not_scored` appears in the summary. In LangSmith its `eval.combined` feedback has value `not_scored`. The next loop judges these records again (only them, so only they cost anything), so a timeout or the image cap doesn't leave a record unjudged for good. The regression check treats them the same way: an unjudged test is not scored, and the check is **INCOMPLETE** rather than PASS (see Phase 6). Before this rule, such records counted as passed: on 2026-10-26, two V3 pages whose judge timed out and a summary answer that was never judged.

**Not scored.** A check can decline to score a record: a scanned page has no text layer to compare, a page has no numbers, an answer cites no pages, or a judge call timed out (`judge.scorer_error`). That is not a pass. Each such check is written to the run as feedback with value `not_scored` and the reason as comment, and the report shows coverage: a mean reads `page_matches_pdf 1.00 (377/391 scored)`, and a **Not scored** list under "Scores by unit" counts the reasons per unit and metric, e.g. `v3.page · code.page_matches_pdf: 14 of 391 -- 12 too little text outside chart descriptions to compare; 1 too little in common to tell; 1 page has no text layer`.

**The two page-number checks.**

- `code.page_matches_pdf` (V3 pages): does the page label point to the page
  its text came from? Pages are counted by **position in the file** on both
  sides (page 1 = the first page, usually the cover; printed page numbers
  play no part). The page's text, with V3's `[Figure: ...]` chart
  descriptions removed, is compared with the PDF's own text layer for the
  labelled page and both neighbours, on the words and numbers distinctive
  to each (words all three share, like running headers, are dropped). It
  fails only on clear evidence: a neighbour shares at least twice as many
  distinctive words (off by one, or a stale cache), or the page is beyond
  the end of the file. Scanned pages, nearly empty or chart-only pages, and
  close calls get no score rather than a guess. On the 391 pages of
  2026-10-26: 377 pass, 14 no score, none failed; with every label shifted
  by one page, 369 failed and 8 got no score.
- `code.findings_pages_resolve` (analyst calls): every page the output cites,
  as "(Thai Bev AR 2025.pdf, p. 76)" or a bare "p. 76", must be a page in the
  evidence it was given. Catches invented pages, the wrong document, and
  printed folio numbers copied from the text instead of the evidence's
  labels. Failures are counted as `unresolvable_citation`. Whether the cited
  page actually supports the finding is a judge question (not built for the
  analyst; the summary has `citation_accuracy`).

**Layer 3, your review:** failures are added to LangSmith annotation
queues, one per unit, so you can work through one kind of output at a time:
`sgx-workflow-v2-review-v3.page`, `-summary.answer`, `-analyst.call`,
`-search.stock`, and so on (a queue is created the first time that unit has a
failure). Each evaluation also queues a few runs that **passed** (spot checks,
`EVAL_SPOT_CHECKS` per judged unit), so calibration can see what the judge
misses. Give a run a score with feedback key
**`human`** (1 = acceptable, 0 = not), in the queue or on the trace. It
decides the record's verdict, and a 0 makes it a dev test (see Phase
5); nothing becomes a dev test without it. V1's queues
(`sgx-workflow-dev-review-<unit>`) still work: a score you give there counts
the same (`EVAL_REVIEWS_FROM`).

Every review queue comes with `human` already in its **Feedback rubric**
(right-hand panel), plus instructions at the top of that panel. In the queue,
set `human` there, then go to the next item. Two things that look like
scoring but **don't count**: marking an item done (it moves to *Completed*
either way), and typing `human=0` in the **Reviewer Note**. The note is
saved as feedback `note`; its text is copied into the test's metadata and
read by the judge calibration. When a run failed several checks, say which
were right: "faithfulness fail correct; completeness wrong", or "wrong DPU:
report says 12.10" (see "Judge calibration"). The loop creates new queues with the rubric item. At the start of
Phase 5, and with `--promote-reviewed`, it adds the item to any existing
queue that lacks it, keeps rubric items you added yourself, and fills in the
queue's instructions if they're empty (free, LangSmith only). The rubric
item uses the workspace's `human` feedback config (continuous, 0-1), which is
created if it's missing. Your checkpoint decisions are also
traced (`human.decision`) and listed in the report.

**Combining:** a decision rule, not an average.
1. A human score decides, if there is one.
2. Otherwise any failed code check fails the record.
3. Otherwise, if the unit's **main judge** should have run and didn't (a timeout, a crash, an
   image over `EVAL_MAX_IMAGES`), the record is **not scored**: neither passed nor failed. The
   main judge is faithfulness for summary answers, analyst calls and V3 pages, and image
   faithfulness for images. A legitimate "nothing to judge" doesn't count: no chunks answered
   the question, a page with no concepts, a decorative or unclear image. Those are decided by
   their code checks.
4. Otherwise any judge metric below its mark fails it:

| Metric | Pass mark |
|---|---|
| faithfulness | **0.95**, every answer |
| citation accuracy | 0.9 |
| answer relevancy | 0.7 |
| consistency | 0.7 |
| OCR numbers | 0.9 |

Information-only signals that never fail a record:
- `code.no_evidence`: a question no chunk answered. This is a recall issue,
  which needs reference answers (the relevant pages).
- `code.numbers_on_page`: share of the numbers in V3's fragments that appear in the page
  text it was given. Its comment lists the ones that don't, each with its fragment, e.g.
  `2 number(s) not found on the page: 1.2 ('Revenue'); 2027 ('Outlook')` (at most 15;
  commas removed). A reworded figure ("S$1.2 million" for "1,200,000") is listed too,
  which is why it's information only. Scores from before 2026-11-10 give only the count.
- `code.ocr_line_order`: local line order (see "The five OCR checks" above). OCR word precision
  and coverage were information only until 2026-11-12 and now have pass marks.
- `code.citation_coverage` (summary answers; analyst management and business findings):
  share of factual sentences that carry a citation; the comment quotes the ones that don't.
  The other citation metrics only check citations that are there, so an answer with one
  footnote in ten sentences passed them all. Information only until its comments show
  where a pass mark belongs: a sentence like "the report doesn't give a total" needs no
  citation but is counted. On 2026-10-26 (offline trial): all 12 summary answers 1.00;
  the management call 0.93 (1 of 14 sentences).

None of these metrics needs reference answers; their golden labels are your
`human` scores, which calibrate them (see "Judge calibration"). Completeness
(key-fact recall), V3's header recall and agreement with your own assessments
need reference answers; the datasets reserve a `golden` field for when you add
them.

## Phase 4: patterns

Each failure gets a category from its first failed check, in priority order:
- **crashes:** `crashed`;
- **structural problems:** `missing_citations`, `unresolvable_citation`,
  `bad_page_number`, `report_not_found`, `outdated_report`;
- **data and OCR problems:** `garbled_input` (V3's page text itself is mis-encoded, e.g. a garbled text layer taken in by V3: `code.input_garbled`), `ocr_misread`, `ocr_dropped` (text or numbers the OCR left out), `ocr_garbled` (repeated or garbled text), `data_anomaly`, `chart_misread` (an image description the image doesn't support);
- **judgement calls:** `unsupported_claim`, `wrong_citation`,
  `contradicts_computed_results`, `off_topic`.

Within a category with 3 or more failures, GPT-5.6-luna groups the judges'
reasons into named patterns with a fix to try. That's a minimal version of
the Insights Agent. `--examples <category>` prints the failures in one
category.

Every failure in the category is clustered: it's sent in batches of 60
(`CLUSTER_BATCH` in `patterns.py`), and each later batch is given the
pattern names found so far, so a pattern with the same name merges across
batches. A failure the clusterer leaves out of every pattern is counted as
`unassigned` in the report. Pattern names are chosen fresh each loop, so
compare patterns within one run and categories across runs.

**Searching by category and pattern in LangSmith.** Each failed run gets two
feedback labels: `eval.category` (e.g. `unsupported_claim`) and
`eval.pattern` (e.g. `financial_inaccuracies`, or `unassigned`; none for
categories too small to cluster). In Tracing → `sgx-workflow-v2`, filter by
feedback `eval.pattern` = a pattern name, plus metadata `workflow_run_id`
= the thread id, to list every run in that pattern; select them and **Add
to annotation queue** to review one kind of failure at a time. (The
annotation queue itself is a review list with little filtering, so filter
in the project first.) Labels are replaced each time the loop scores a run,
and removed from runs that now pass.

## Phase 5: your review decides the dev tests; passing runs seed the regression tests

Each unit has one LangSmith dataset, `sgx-workflow-v2-<unit>` (for `summary.answer`,
`analyst.call`, `v3.page` and `v3.image`), with two **splits**:

| Split | What goes in | How |
|---|---|---|
| `dev` | failures you confirmed | you score a run `human` = 0 (this phase); V1's 13 tests via `python -m evals.sets import` |
| `regression` | cases the agent handles | passing runs added each evaluation (this phase); dev tests you graduate (`python -m evals.sets graduate`) |

A test's split is a label on it, so moving one (graduate, demote) is a metadata
change; nothing re-runs. The Examples tab filters by split.

**Only failures you confirm become dev tests.** Every failure goes to its unit's review
queue; nothing is added to the dev set until you've looked at it. Score a run with feedback
key **`human`**, in the queue (the `human` item in its Feedback rubric, not the Reviewer
Note) or on the trace:

| Your score | Means | What happens |
|---|---|---|
| `human` = 0 | a real failure | becomes a dev test the next time the loop runs, or straight away with `python -m evals.loop --promote-reviewed` (free: no judge, no Gemini) |
| `human` = 1 | fine (e.g. the judge was wrong) | never becomes a dev test; counts as a false fail in the calibration |
| no score | not reviewed yet | stays in the queue, counted under "Awaiting your review" |

The loop never waits for you: it queues, adds whatever you've scored 0 so far, and
finishes. Unreviewed failures are picked up by a later loop once you score them, however
long that takes, because your scores are read from the `human` feedback itself (not from
the queues), in this project and in V1's (`EVAL_REVIEWS_FROM`). A *passing* run you think is
bad can become a dev test too: score it 0 (that's what spot checks are for).

**Seeding the regression set.** Without it the regression set would hold only former
failures. Each evaluation adds up to `EVAL_SEED_PER_RUN` (2) runs per unit that passed
their code checks and judge (with the main judge actually having judged something, and not
scored 0 by you), preferring reports the set doesn't have yet, one per report, until the set
has `EVAL_REGRESSION_MAX` (20) tests. Their metadata `source` is `production_pass`. They
don't need your review: a regression test is re-run and judged afresh, so a seed only adds
an input to test; its old output is kept for reference but not compared. If one turns out
to be a bad case, `python -m evals.sets demote --unit <unit> --test <id>` moves it to dev (the
test's ID is next to its label in the report's regression-check lines).
`--no-seed` turns seeding (and the spot checks) off for one loop.

**Adding a test yourself in LangSmith** ("Add to dataset" on a run) works too; pick the
split there. The checks re-run its inputs and score the result the same way (they don't
read Reference Outputs). Such a test is linked to its run, not to a `human` score, and the
promote step recognises it, so scoring that run 0 later won't add it twice. Except for
images: a `v3.image` run added this way doesn't freeze the image, so score it 0 instead.
To tell them apart in a dataset's Examples tab: the loop's tests have Reference Outputs
`{"golden":null,"expected":…}` and empty run-metadata columns; yours have the run's own
output and its metadata (agent, thread_id, git_commit…).
- **Frozen inputs:** each test keeps the inputs exactly as traced (the
  chunks, the evidence, the page text), so it stays the same test after
  bundles are rebuilt. An image test also freezes **the image itself**
  (base64, from V3's OCR cache, typically 10-100 KB) when it's added, so it
  survives the cache being rebuilt or deleted from then on. When V3's input itself
  changes, a test's frozen input can be refreshed on purpose: on 2026-11-12 the
  `v3.page` tests on Thai Bev pp. 23, 29, 39, 51 and 134 got the text from V3's
  text-layer fix in place of PaddleOCR's (metadata `input_refreshed`; the old text is in
  V1's dataset version history). Their reviewed errors were the extraction's, not the
  OCR's, so they still test the same thing on the text V3 now produces.
- **Images have a deadline.** Until you review it, an image failure has only
  V3's OCR cache to take its image from. If that report's cache is rebuilt
  first, it can't become a test. The report says so, both ways: under
  "Awaiting your review" (`N of the v3.image ones can no longer become
  tests`) and, once you've scored it 0, under "Reviewed but can't become
  tests". Re-running V3's OCR for that report brings the image back; then run
  `--promote-reviewed`.
- **Expected behaviour:** pass every check, with faithfulness ≥ 0.95
  (image tests: image faithfulness ≥ 0.9).
- **Metadata:** `source` (`production_failure`, `production_pass`, or V1's tests:
  `v1_import` with `imported_from`), `report` (the annual report, or the ticker for
  summary and analyst tests: what a held-out split will be made by), the failure category
  (from the automated checks it failed; `human_flagged` if they passed it and you didn't;
  `passing` for seeds), the failed metrics, the source run, the date you reviewed it, the
  date it was added, and `graduated` / `demoted` dates when it moved.
- **Your reviewer note** (`review_note` in metadata). The "Reviewer Note" box in a review
  queue is saved by LangSmith as feedback `note` on the *run*, so it doesn't appear in the
  dataset or in experiments (fresh re-runs) by itself, and "Add to dataset" doesn't copy
  it. Every promote step (each loop, or `--promote-reviewed`) copies each test's note from
  its source run into the test's metadata, for tests you added through the UI too, and
  updates it if you edit the note. It then shows as a column in the Examples tab.
- **Only what a re-run can change is scored.** OCR and page-label checks (`page_matches_pdf`,
  `ocr_numbers`, `ocr_number_coverage`, `ocr_table_number_coverage`, `ocr_words`, `ocr_coverage`, `ocr_line_order`, `input_garbled`: `checks.INPUT_CHECKS`) look at V3's *input*, which a test
  freezes; re-running the extraction can't change them, so the checks leave them
  out, and they don't count towards a test's category: a page failing OCR numbers and
  faithfulness is an `unsupported_claim` test.

**In the report**, section "Your review, dev tests and regression tests":
```
- Failures queued for your review in LangSmith (...): v3.page 12, summary.answer 3
- Passing runs queued as spot checks (score them too; a 0 is a failure the judge missed): v3.page 2, summary.answer 2
- New dev tests from your reviews (scored `human` = 0): summary.answer 2, v3.image 1
- Reviewed but can't become tests (image no longer in V3's OCR cache, ...):
  - v3.image · Thai Bev AR 2025.pdf · page 87 · image img-3 (run `01a1…`, you scored 0 on 2026-11-12)
- Awaiting your review (in the queues, no `human` score yet): v3.page 12, v3.page (sgx-workflow-dev queue) 71
- Passing runs added to the regression sets: v3.page 2, summary.answer 2
```
followed by the sets themselves (also `python -m evals.sets status`):
```
| Unit | Dev tests | Regression tests | Ready to graduate | Flaky (2 or more of last 5 checks) |
| summary.answer | 6 | 4 | 1 | - |
```
The summary has `spot_checks_queued`, `dev_tests_added_from_your_reviews`,
`regression_tests_added_from_passing_runs`, `awaiting_your_review`, `sets` and, if any,
`reviewed_but_image_gone`.

Search is plain code (unit tests are the right tool) and extraction depends
on the live web, so their failures are reported but not replayed.

The **target functions** ([targets.py](targets.py)) are thin wrappers. Each
rebuilds the unit's arguments from the frozen inputs and calls the agent's
own function, with the agent's current prompt and model, and nothing else.

## Unit tests: rules no trace can show

Some metrics are about code, not LLM output: is a rule applied correctly?
Those are pytest tests with made-up inputs (free, no Gemini, no Yahoo),
listed in `evals/unit_tests.py` (`SUITES`). Every loop runs them and the
report has a **Unit tests (code-only rules)** section, e.g.
`search.rules: PASS -- 44 of 44 tests passed`; the summary shows
`unit_tests`.

| Suite | Folder | Tests |
|---|---|---|
| `search.rules` | `search_agent/tests/` | each Right Valuation rule at its boundary (P/E <= 15, PEG <= 1, P/B <= 1 with the currency conversion, 52-week position < 50%, yield >= 4% with the trailing fallback, converted to the trading currency: real Thai Bev and NS8U quotes), the score, flagging at 3 of 5 and the ranking, the size/liquidity/name floors, the SGD conversion, and when PEG is fetched from Yahoo |

**In LangSmith.** The tests use LangSmith's pytest plugin, so with a key
each run is an experiment on the dataset `sgx-workflow-v2-search.rules`
(Datasets & Experiments): one row per test with its inputs, the values
it computed, and pass/fail. Each test's trace contains its `search.stock`
run, inside the experiment, never in the `sgx-workflow-v2` tracing project
the loop scores. To run them without sending anything, set
`LANGSMITH_TEST_TRACKING=false`; tracing is then switched off too.

## Phase 6: dev and regression checks

`regress.py` runs one split of a unit's dataset through the current agent twice per
test, scores the outputs with the same checks and judge as live traces, and judges
the result by that split's own rule. Every check is also a LangSmith experiment on the
dataset (`sgx-workflow-v2-<unit>-<split>-<version>`), comparable side by side.

```
python -m evals.regress --unit summary.answer --set dev --version prompt-v2
python -m evals.regress --unit summary.answer --set regression --version prompt-v2
python -m evals.regress --unit summary.answer --set both --version prompt-v2
```

`--set` is required, so a check never re-runs more tests (and spends more Gemini) than you
meant. The weekly evaluation runs `--set regression` for every unit; the dev set is yours
to run while you work on an agent.

**What each unit's check scores** (the same checks and judges as live traces,
on the re-run's output):

| Unit | Scored in a dev or regression check | Not scored there (input checks) |
|---|---|---|
| `summary.answer` | no error, citations present and resolving, faithfulness (hard minimum 0.95), answer relevancy, citation accuracy | - |
| `analyst.call` | no error, assessments valid, findings cited, cited pages in the evidence (`findings_pages_resolve`), complete, faithfulness (hard minimum 0.95), consistency, **citation accuracy** | - |
| `v3.page` | no error, no vacuous fragments, numbers on page (info), faithfulness (hard minimum 0.95) | page label (`page_matches_pdf`), page text not mis-encoded (`input_garbled`), OCR numbers, OCR number coverage (table pages: OCR table number coverage), OCR words, OCR coverage, OCR line order |
| `v3.image` | no error, image faithfulness (hard minimum 0.9) | - |
| search rules | unit tests, run every loop (see "Unit tests") | - |

Input checks still score every live trace and appear in the report; they're left out only
where the frozen input makes them meaningless.

An image test (`v3.image`) re-runs V3's current Gemini vision prompt and model on the
frozen image, then the image judge looks at the same image and checks the new
description. Each repetition costs one Gemini vision call and one GPT-5.6-luna vision
call. Every image test is judged: `EVAL_MAX_IMAGES` limits live traces only.

**Each test's outcome**, from its 2 repetitions (a repetition passes when every scored
metric passes, faithfulness ≥ 0.95 included):

| Outcome | Means |
|---|---|
| pass | passed every repetition |
| fail | failed every repetition it was scored in |
| flaky | passed some repetitions and failed others: usually judge variance, sometimes an unstable agent |
| not scored | its main judge didn't run, or its re-run crashed, and it didn't fail another repetition |

**Regression set: an absolute bar.**

| Status | When | What to do |
|---|---|---|
| **PASS** | no test fails (flaky ones are listed but don't count) | ship |
| **FAIL** | a test fails | something that worked is broken: treat it as a bug in this version, not as a new dev case |
| **INCOMPLETE** | nothing failed, but a test wasn't scored | re-run the check |

Its baseline is the **last known good version**: the report compares with it
("Against the last known good (commit-e47e492), on the 8 tests both ran: 88% now vs
100% then") and lists the tests failing now. The gate itself doesn't depend on it.

**A set's first check** (from 2026-11-24) has no earlier version, so a FAIL there isn't "a bug in
this version": the test passed in the production run it was seeded from and failed when the same
version re-ran it on the same inputs, which is run-to-run variation (the agent's output or the
judge's score). The report says "Failing on re-run (first check of this set ...)" instead of
"Failing now", and since the first check is always saved as the reference, a failing one reads
"saved as the first reference version (first check of this set; it includes 1 failing test(s),
so it isn't a known good version)". E.g. 2026-11-20: analyst.call's U11.SI · management call
passed in the weekly run, was seeded, and failed both re-runs.

**Dev set: progress.**

| Status | When |
|---|---|
| **IMPROVED** | the pass rate on the tests the baseline also ran is higher than the baseline's |
| **SAME** / **WORSE** | equal / lower |
| **FIRST** | no baseline yet: this check becomes it |
| **INCOMPLETE** | a test wasn't scored |

A low dev pass rate is normal: these are the known failures. What matters is the
direction. The report also lists dev tests that passed in the baseline but not now, and
the tests **ready to graduate**: those that passed every repetition in each of their last
`EVAL_GRADUATE_AFTER` (2) scored dev checks. Graduating is your call:
`python -m evals.sets graduate --unit <unit>` moves them all, or `--test <id> ...` some.

**Flaky tests.** A flaky test never fails a regression check, but it's listed, and a
test flaky in 2 or more of its last 5 checks gets its own line ("likely judge variance;
look at the judge's reasons on them"). If the judge's reasons differ between the two
repetitions, the judge prompt is the thing to fix; if the agent's outputs differ, the
agent is unstable on that input. From 2026-12-23 each check also names the metrics that
flipped (failed in one repetition of a test, passed in the other), e.g. "Metrics that flipped
between repetitions of the same test: judge.citation_accuracy on 2 tests". A metric that flips
on the same test in 2 or more of the last 5 checks isn't stable enough to gate on (calibration's
Ready to gate table, condition 3).

**History.** Every check's outcome per test is appended to `evals/data/history.json`
(`{"<dataset>:<split>": [{version, date, results: {test id: outcome}, flaky_metrics: {test id:
[metrics that flipped]}}]}`; `flaky_metrics` from 2026-12-23); graduation, flakiness and
calibration's stability condition are read from it. It's local to this folder: delete it and graduation starts
counting again.

**Not scored tests and INCOMPLETE.** A test is left out of the pass rate and of the
comparison with the baseline, so a network problem can't show up as a regression, but a
check can't pass without checking everything. A test that failed in one repetition and
wasn't judged in another counts as failed.

**A crashed re-run is not scored either.** If the agent's re-run itself raises (e.g.
Gemini's `402 RESOURCE_EXHAUSTED` when prepaid credits run out), that repetition gets only
`combined` = `not_scored`, with `re-run crashed: <error>` as the reason; its empty output
isn't scored. (In V1, before 2026-11-10, it was: on 2026-10-28 every Gemini call failed
with 402 and three checks reported PASS.)

**Reading the report's lines for a unit:**

```
- summary.answer dev set (prompt-v2): **IMPROVED**
  - Passed every repetition: 3 of 6 (50%) scored tests; failed: 2; flaky: 1
  - Against the baseline (commit-e47e492), on the 6 tests both ran: 50% now vs 33% then
  - Flaky (passed some repetitions, failed others; not counted as a failure): SGX:Y92 · What is the dividend policy? (test `5f1c2e0a-…`)
  - Below faithfulness 0.95 in at least one repetition: 3 of 6 tests
  - Ready to graduate to the regression set: 1 test(s) (`python -m evals.sets graduate --unit summary.answer`, or `--test <id>` for some): SGX:Y92 · What is the dividend policy? (test `5f1c2e0a-…`)
  - LangSmith experiment: `sgx-workflow-v2-summary.answer-dev-prompt-v2-1a2b3c4d`
- summary.answer regression set (prompt-v2): **FAIL**
  - Passed every repetition: 7 of 8 (88%) scored tests; failed: 1
  - Against the last known good (commit-e47e492), on the 8 tests both ran: 88% now vs 100% then
  - Failing now (a bug in this version: these passed in the last known good version, or passed when added since):
    - Y92 · What were the main drivers of revenue growth? (test `9b7e4d21-…`)
    - A test that turns out to be a bad case (you'd score its original answer 0): `python -m evals.sets demote --unit summary.answer --test <id>`
```

Counts come first: with a handful of tests, "1 of 3" says more than "33%".

**Every test the report names carries its ID** (from 2026-12-08), in the failing, flaky,
recurring-flaky, not-scored, "passed in the baseline, not now" and ready-to-graduate lines:
copy it into `python -m evals.sets demote` or `graduate --test <id>`. A recurring-flaky test
that has since left the set (e.g. was demoted) shows as "test `<id>` (no longer in this set)".
To check your human score on a test's original run, look its label up in the **Reviewed runs**
sheet of `calibration_cases.xlsx` (the Run column uses the same labels).

**Where else you see it:** the JSON summary (`evals/output/regress/<date>_<unit>_<split>_<version>.json`:
`status`, `passed`, `failed`, `flaky`, `not_scored` (test IDs), `labels`,
`ready_to_graduate`, `recurring_flaky`, `flaky_metrics`); the loop's dashboard (`regression`: each unit's
status); LangSmith, in the experiment, where an unjudged repetition's `combined` feedback
has value `not_scored` with the reason as comment.

**Baselines** are kept per unit and split in `evals/data/baselines.json`
(`"sgx-workflow-v2-summary.answer:dev"`). A set's first fully scored check becomes its
baseline. After that it changes only with `--set-baseline`, or with
`--set-baseline-if-pass` when the check is good (regression PASS, dev IMPROVED); otherwise
the report says `baseline kept (...): this check is WORSE, not IMPROVED`. A check with any
test not scored never becomes a baseline, even with `--set-baseline`. V1's baselines are in
`evals/data/v1/` for reference; V2's datasets start fresh.

A split with no tests yet is skipped: "no dev tests yet ..." or "no regression tests yet
(each weekly evaluation adds passing runs; graduated dev tests join too)".

## Judge calibration

Your `human` scores are the golden labels for every reference-free metric: the only way
to know whether a FAIL means the agent is wrong or the judge is. Every loop's report has a
**Judge calibration** section, and `python -m evals.calibrate` writes the same to
`evals/output/calibration.md` (free: LangSmith only, nothing is judged again), with every
case behind the counts in `evals/output/calibration_cases.xlsx` (below).

Every run you've scored (this project and V1's) is compared with what the code checks and
judge said on their own, without your score.

**One cut-off and the companies, stated up front** (from 2026-11-24). The section counts only
runs dated from `EVAL_TRENDS_SINCE` (2026-11-20, when V2's checks started): every table in it,
the counts, the metric ratings and both kappa tables, so they all describe the same checks and
the same companies. It opens with the cut-off, then how many of your reviews are counted and how
many aren't, with the number per company (this wording from 2026-12-16):

```
Cut-off: runs from 2026-11-20 (EVAL_TRENDS_SINCE; when V2's checks started). The tables below count only runs, and your reviews of runs, dated from then.
Counted: 248 review(s) of runs from 2026-11-20. Reviews per company: F03.SI (Food Empire) 96, ME8U.SI (Mapletree Industrial Trust) 47, ...; stock screening only: 544.SI 5, 9A4U.SI 1.
Not counted: 53 review(s) of runs before 2026-11-20. Reviews per company: J69U.SI (Frasers Centrepoint Trust) 50; stock screening only: 544.SI 1, 9A4U.SI 1, ME8U.SI (Mapletree Industrial Trust) 1.
In both lists: 544.SI, 9A4U.SI, ME8U.SI (Mapletree Industrial Trust). You reviewed runs of them from before and after the cut-off; only the later reviews count.
```

- The numbers are **reviews** (runs you scored), not companies. What decides the list is the date
  the run happened, so a company whose runs you reviewed on both sides of the cut-off is in both.
- **"Stock screening only"**: in that list, the only runs of the company you scored are the search
  agent's (`search.stock`), none from its annual report. Such a company may have no name shown:
  names come from the annual-report runs.

Each table has a **Companies** column: the companies its
reviewed runs come from ("-" = none reviewed since the cut-off). The cases file's Summary sheet
has the same lines and columns; its case sheets still list every review, with its date, and
the cut-off notebook shows calibration from any date.

| | You: 0 (real failure) | You: 1 (acceptable) |
|---|---|---|
| **Automated: fail** | confirmed fail | **false fail** (too strict) |
| **Automated: pass** | **false pass** (missed it) | confirmed pass |

```
| Unit | Reviewed | Agreed | False fails (of automated fails) | False passes (of spot-checked passes) | Not scored |
| summary.answer | 13 | 10 of 13 (77%) | 2 of 12 (17%) | 1 of 1 (100%) | 0 |

| Metric | Fail was right | Fail was wrong | Ambiguous (several metrics failed, no note) | Rating |
| judge.faithfulness | 9 | 2 | 1 | fails trusted |
| judge.answer_relevancy | 0 | 1 | 1 | too few reviews (1 of 10) |
```

- **Per metric.** A run that failed exactly one metric gives that metric your verdict
  (0: the metric was right; 1: it was wrong). A run that failed several is split using your
  Reviewer Note when it names the metric: "faithfulness fail correct; completeness wrong"
  (words like *correct*, *right*, *agree* vs *wrong*, *incorrect*, *too strict* after the
  metric's name). Otherwise it's counted as ambiguous and listed, so you can add a note.
  **A judge counts as failed whenever its score is below its pass mark** (from 2026-12-04), even
  on a run a code check already failed. The run's verdict lists only the code checks then
  (`eval.failed`: code checks decide first), so before this a faithfulness fail on a page that also
  failed an OCR check was left out of the rating and its sheet, even when your note named it
  (on 2026-12-04, v3.page faithfulness went from 4 reviewed fails, UOB only, to 15: 7 right,
  8 overruled, **not trusted**).
- **Rating.** Once `EVAL_CALIBRATION_MIN` (10) of a metric's fails are reviewed, it's
  **fails trusted** if you overruled at most 20% of them, otherwise **not trusted**:
  improve that judge prompt before letting its FAILs block a version. (Called "trusted to
  gate" until 2026-12-23; it's now one of the three conditions below.)
- **Ready to gate** (from 2026-12-23, `gate_readiness`). Whether a metric could fail its unit's
  regression check on its own, without you reviewing its fails first. Listed for the metrics with
  their own kappa (`config.METRIC_KAPPA`: the judges), per unit, and all three must hold:

  | Condition | Met when | Why it's needed |
  |---|---|---|
  | 1. Agrees with you | kappa at least `GATE_KAPPA_MIN` (0.6) and its 95% interval from `GATE_KAPPA_LOW_MIN` (0.4), past the "rough" minimum of reviews (15 spot checks, 30 reviews) | Kappa counts reviewed fails and passes, so a metric that misses problems can't meet it |
  | 2. Fails trusted | the per-unit rating above: at most 20% of at least 10 reviewed fails overruled | Kappa can be substantial while many fails are false alarms (high recall, many clean passes): summary.answer citation accuracy had kappa 0.68 with 58% fail precision. A false alarm blocks a good change |
  | 3. Stable | it didn't flip on the same regression test in 2 or more of the unit's last 5 regression checks (`datasets.flaky_metrics`, from history.json) | A metric that flips would block and unblock the same change at random. Recorded from 2026-12-23, so it reads "not measured yet" until a regression check has run since |

  The table is in the report, `calibration.md` and at the top of the cases file's Summary sheet;
  the dashboard lists the ready ones as `ready_to_gate` (e.g. "summary.answer ·
  judge.answer_relevancy"). Nothing acts on it yet: every regression FAIL still needs your look.
  On 2026-12-23 no metric was ready (none had a regression check with flips recorded; the closest,
  summary.answer answer relevancy, met condition 1 with kappa 0.88 but had 5 of 10 reviewed fails).
- **Per unit** (from 2026-11-20). One metric can judge different tasks: `judge.faithfulness`
  checks extracted concepts against a page (`v3.page`), an answer against report chunks
  (`summary.answer`) and a write-up against its evidence (`analyst.call`). The per-metric
  table is a headline over all of them, dominated by the unit with the most reviews, so a
  second table rates each (unit, metric) slice on its own, with the same rule, e.g.
  `judge.faithfulness` "not trusted (6 of 10)" overall but, per unit, v3.page 2 right / 5
  wrong, summary.answer 2 / 0, analyst.call 0 / 1, each still "too few reviews". A unit's
  gate should rely on its own slice: the dashboard lists `fails_trusted` ("summary.answer ·
  judge.faithfulness"; `slices_trusted_to_gate` until 2026-12-23, and the pooled
  `metrics_trusted_to_gate` was dropped then, as a gate is per unit). The report, `calibration.md` and the cases
  file's Summary sheet all have the table; the notebook below has it for a cut-off date.
- **False passes** can only be measured on passing runs you've reviewed, which is why each
  evaluation queues a few as spot checks. Until you've scored some, the column reads
  "unknown".
- **Agreement per unit: kappa, fail precision, fail recall** (from 2026-11-23). A table per
  unit gives Cohen's kappa between the automated verdict and yours, with a 95% interval
  (bootstrap: your reviewed fails and reviewed passes are each redrawn with replacement, same
  size, weighted as in the real table, 2,000 times; the 2.5th and 97.5th percentiles of the 2,000
  kappas are the interval; per metric, the redraw is within the four run x metric groups. The cases
  file's Summary spells this out step by step with your numbers, `kappa_interval_lines`, linked
  from under each agreement table), and two plain rates: **fail precision** (a fail is a real problem: confirmed
  fails ÷ reviewed fails) and **fail recall** (a real problem gets a fail). Kappa and recall
  need reviewed passes, so they read "n/a: no spot checks scored yet" until you've scored
  some ("n/a: no runs reviewed yet" for a unit scored in the date range but not reviewed); a unit with no judge (`search.stock`) gets no spot checks and stays "n/a".
  **Formula:** kappa = (observed agreement − chance agreement) ÷ (1 − chance agreement), where
  chance agreement = (its fail rate × your fail rate) + (its pass rate × your pass rate).
  **Grey case, "n/a: no real problems found yet"** (from 2026-12-16; it used to read "0.00
  (poor)"): when you found nothing wrong in any reviewed run, chance agreement equals the
  observed agreement, so the formula gives 0 however good the judge is. On 2026-12-16
  `summary.answer` faithfulness had 2 fails you overruled and 41 passes you agreed with
  (standing for 57): both agreements are 57/59 = 96.6%. Kappa can't be measured until you find a
  real problem, so read the passes reviewed and fail precision instead. Likewise "n/a: every
  reviewed run is a real problem" if you scored them all 0. Both tables (per unit and per metric)
  do this, and the report, `calibration.md` and the Summary sheets of `calibration_cases.xlsx`
  and `metric_scores.xlsx` carry the formula and this note (`KAPPA_NOTES` in `calibrate.py`).
  **A worked example on your own data** (from 2026-12-18) follows it in both Summary sheets
  (`kappa_example_lines`): the unit with the most reviews that has a kappa, step by step, e.g.
  for `v3.page` on 2026-12-18: each reviewed fail stands for 132 / 93 = 1.42 runs and each
  reviewed pass for 735 / 53 = 13.87; the weighted table 53.9 / 78.1 / 41.6 / 693.4 (867 runs);
  observed 86.2%, chance 77.1%, kappa 0.40, as in the table (0.29 without the weights). It's
  rebuilt with the files, so it always matches the current numbers.
  **Fail precision and fail recall, broken down** (from 2026-12-18): in the cases file's Summary
  sheet, both agreement tables (per unit and per metric) show the counts each rate is worked out
  from, right after it, and the formulas in the sheet's closing *How the numbers are worked out*
  section (`RATE_NOTES`):

  | Rate | Formula | Columns after it |
  |---|---|---|
  | Fail precision | fails you agreed with ÷ judge fails you reviewed (not weighted: the weight cancels) | Fails you agreed with, Judge fails you reviewed, Judge fails in all |
  | Fail recall | fails you agreed with (weighted) ÷ (that + passes you disagreed with (weighted)) | Fails you agreed with (weighted), Passes you disagreed with, Passes you disagreed with (weighted) |

  E.g. `v3.page` per unit on 2026-12-18: precision 38 ÷ 93 = 41% (of 124 fails in all); recall
  50.7 ÷ (50.7 + 42.1) = 55%, where 3 passes you disagreed with stand for 42.1. In this sheet the
  "n of N" Fails reviewed column is split into Judge fails you reviewed and Judge fails in all;
  `calibration.md` and the report keep the shorter table.
  **Weighted:** you review some of a unit's fails and a few of its passes, so each reviewed run
  stands for its share of all the unit's fails or passes (counted from each run's
  `eval.combined` in this project and V1's; for a run you've scored, from its automated verdict
  instead, since your score overwrites `eval.combined`: from 2026-12-18, before which a fail you
  overruled was counted as a pass, e.g. `v3.page` showed 124 fails instead of 132), e.g. 5 spot checks of 580 passing pages count 116
  each. Unweighted counts distort kappa and recall either way: one false pass among 10 spot
  checks of 900 passes stands for about 90 missed problems (in a test, kappa 0.70 unweighted,
  0.53 weighted). The note says "rough" below 15 spot checks or 30 reviews per unit, where the
  interval is too wide to tell "moderate" from "good". This kappa is per unit: a spot check
  passes every metric, so a 0 on it can't be pinned on one without a note (see *Agreement per
  metric* below for the metrics that get their own). Kappa tracks overall
  agreement over time; for a gate, precision and recall say which way the judge is wrong. The
  dashboard has `kappa` per unit, and the cases file's Summary sheet has the table.
  **Date range** (from 2026-11-24): like the rest of the section, the table counts only runs
  from `EVAL_TRENDS_SINCE` (2026-11-20), both your reviews and the totals they're weighted by,
  and its heading says so ("runs from 2026-11-20"). A unit scored since then but not reviewed
  gets a row reading "n/a: no runs reviewed yet".
  **Under the table, a note says how to read it** (from 2026-11-23): what the 15 and 30 are
  (fixed thresholds, `KAPPA_MIN_PASSES` and `KAPPA_MIN_REVIEWS` in `calibrate.py`), why 15 (the
  "rule of three": with no false pass in n spot checks, up to about 3/n of the *passed runs*
  could still be real problems, with 95% confidence, so ~20% at 15; it assumes random,
  independent spot checks, and isn't the share of real problems missed), and per unit
  where the "n of N" counts come from, e.g. "analyst.call: 16 scored runs (9 fails, 7 passes)
  from 4 report(s) (AP4.SI, J69U.SI, U11.SI, Y92.SI); your 2 review(s) from 1 (J69U.SI)". One
  report gives several runs (4 analyst calls, many pages or questions); a report is the annual
  report for v3 units, the company for the others. The cases file's *Scored runs* sheet names
  the reports behind each unit and date (Reports column).
- **Agreement per metric, within its unit** (from 2026-11-23). For the metrics that matter most
  for gating, a second table gives the same kappa, fail precision and recall on *one metric's*
  verdict instead of the run's. Which ones is `METRIC_KAPPA` in `evals/config.py`:

  | Unit | Metrics |
  |---|---|
  | `v3.page` | `judge.faithfulness` |
  | `v3.image` | `judge.image_faithfulness` |
  | `summary.answer` | `judge.faithfulness`, `judge.answer_relevancy`, `judge.citation_accuracy` |
  | `analyst.call` | `judge.faithfulness`, `judge.citation_accuracy` |

  The metric's verdict is its own score against its pass mark (a run that failed a code check
  still has its judge verdicts). Your verdict on the metric is read from each review, first rule
  that applies: **(1)** your note names it: it decides, read against the score *you saw* when
  reviewing (the stored one, before any re-judge), so "faithfulness correct" on a fail means a
  real problem even if the new judge now passes it (a false pass), and "faithfulness wrong" or
  "faithfulness missed" on a pass means a problem the judge missed; **(2)** you scored the run 1:
  no problem; **(3)** you scored it 0, it's the run's only failed metric and the note names no
  other: a real problem; **(4)** otherwise *can't tell*, left out (the *Can't tell* column). So a
  spot check you score 0 needs a note naming the metric it missed to count. The *Metric passes
  reviewed* column reads e.g. "19 of 20 (all metrics passed for 15 runs)" (this wording from
  2026-12-16): the metric passed on 20 runs and 19 of your reviews could be used, 15 of them on
  runs that passed overall (spot checks) and 4 on runs that another metric failed. Reviews are weighted
  in four groups (run fail/pass × metric fail/pass), each standing for its group's total from the
  metric's stored scores; a group with runs but no usable review is left out (the note says how
  many runs). Like the per-unit table, it counts only runs (and your reviews of runs) from
  `EVAL_TRENDS_SINCE` (2026-11-20). On 2026-11-23, before that date range was added (all history): `v3.page` faithfulness 0.10 (slight), from 5 of 76 metric fails and
  14 of 484 passes; most others "n/a" until a reviewed run passes (or fails) that metric. The
  dashboard has `metric_kappa`, the metric trends table a *Kappa with you* column, and the cases
  file a *Metric agreement* sheet (each case and why) and *Scored runs by metric* (the totals).
- Input checks (OCR, page label) are calibrated too, but read them with care: a `v3.page`
  you score 1 may have had a real OCR problem that didn't spoil its fragments.

**Re-judging your reviewed runs after a judge change** (`evals/rejudge.py`, from 2026-11-23).
Your `human` scores don't depend on the judge, but calibration compares them with the judge's
verdicts, and after a change every stored verdict is the old judge's. `python -m evals.rejudge`
runs the current judge (`EVAL_JUDGE_MODEL`, the loop's own judge code) on every run you've scored
and writes each result to the run as `rejudge.<model>.<metric>` feedback, e.g.
`rejudge.gpt-5.6-luna.judge.faithfulness`, linked to its judge run. The stored `judge.*` scores
stay as they were, so the metric trends keep the old judge's history. Calibration then uses the
current judge's re-judged scores wherever a run has them (the report's first line says how many),
and `--judge stored` shows the old verdicts on the same cases. Code checks aren't re-run. Runs
already re-judged with the current model are skipped (`--force` redoes them); `--dry-run` lists
them for free. Pages with no extracted concepts have nothing to judge, so their verdict is the
code checks' under any judge.

On 2026-11-23, re-judging the 50 reviewed runs with gpt-5.6-luna (from gpt-5-mini) cost $0.14
(138 calls). 32 had something to judge, and the overall verdict changed on 7, all from fail to
pass: 6 that you had scored acceptable (false fails gone: FCT p. 124, 125, 203, the charts on
p. 28 and 30, the analyst's verdict) and 1 you had scored a real failure (p. 116: faithfulness
0.93 -> 1.0, a problem the new judge misses). It is more lenient on faithfulness: it also gave
1.0 to the two FCT summary answers you failed (one for "exclusively", an overgeneralisation),
which still fail on citation accuracy. Re-judged runs aren't random spot checks, so kappa on them
(which counts the ones the new judge passes as reviewed passes) is not a fair estimate; wait for
scored spot checks.

**Faithfulness: borderline claims** (2026-11-23). DeepEval's faithfulness judge sorts each claim
as `yes`, `no` or `borderline`, and its own rules say "only use 'no' if the context DIRECTLY
CONTRADICTS the claim" and "borderline for claims not backed up by context OR factually incorrect
but non-contradictory". Borderline counts as faithful. So gpt-5.6-luna spotted an
overgeneralisation ("exclusively" where the report says "primarily"; FCT p. 116's "will not be
involved" stated more widely than the page) and still scored 1.0. Two settings now change that:
`EVAL_FAITHFULNESS_RULES=wording` adds a rule to the verdict prompt (an overgeneralised or reworded
claim, or a wrong count, number or label, is `no`; a detail the context just doesn't mention stays
`borderline`), and `EVAL_JUDGE_REASONING_EFFORT` sets the reasoning effort. Both default to the old
behaviour.

Experiment (2026-11-23, $0.56, gpt-5.6-luna on the 29 reviewed runs with a faithfulness score,
labelled per run: 8 faithfulness problems from the review notes, 21 faithful):

| Variant | Problems caught (of 8) | False fails (of 21) |
|---|---|---|
| default | 3 | 2 |
| `wording` | 4 | 8 |
| `high` effort | 2 | 2 |
| `wording` + `high` | 6 | 7 |

High effort alone doesn't help; the wording rule does, most with high effort (it caught both
summaries and p. 116). No variant caught p. 209 (five rows where the page shows six) or p. 83. The
extra fails flag rewordings such as "confirmed" for what the page states, which the stricter
wording standard (the agents' own rule since 2026-11-20) may count as real. Each variant ran once,
and the same run can score differently from call to call (p. 201: 0.86, 0.93, 1.00), so differences
of one run are noise.

**The cases** (`evals/output/calibration_cases.xlsx`, from 2026-11-20; rewritten by every
`python -m evals.calibrate` and every loop; close it in Excel first: if it's open it can't be
rewritten, and `python -m evals.calibrate` prints "NOT written: ..." while `calibration.md` is still
updated). To see *which* runs a metric got wrong, not just how many:

- **Summary** sheet: the cut-off and companies, then the tables above (from the cut-off, each with a
  Companies column of tickers; the company names are in the opening lines). Laid out to read
  (from 2026-12-18, `evals/xlsx_style.py`, shared with `metric_scores.xlsx`):

  | Part | How it looks |
  |---|---|
  | Title, cut-off, reviews counted | Navy title; the opening lines as notes |
  | Notes and explanations | Blue-grey text, wrapped to a readable width, key terms in bold |
  | Results tables | Black text, borders, a navy header row, every other row shaded |
  | Kappa cells | Shaded green (substantial or better), yellow (moderate), red (fair or worse), grey (n/a) |
  | Ready to gate cells | Shaded green (yes, or a condition met), red (no), grey (a condition that can't be measured yet: not measured yet, too few reviews, n/a) |
  | Rating cells | Shaded green (fails trusted, clean), yellow (rare misses), red (not trusted, misses problems), grey (too few reviews) |
  | Worked kappa example | In a pale blue box |

  Order: the opening lines, a colour legend and a link down to the method notes; the **Ready to
  gate** table with how to read it (from 2026-12-23); the agreement tables per unit and per metric (they share columns: the per-unit table's *Verdict compared* is
  the whole run's verdict, all metrics together, where the per-metric table has *Metric*; its
  *How to read this table* notes, also in `calibration.md`, open with how that verdict,
  `eval.combined`, is made by `score.combine` and list, per unit, the code checks and judges that
  count towards it with their pass marks, e.g. `v3.page`: 9 code checks plus `judge.faithfulness`
  (0.95, the main judge); `search.stock`: 5 code checks, no judge; `combined_lines`); the two
  rating tables (unit, metric, rating, then the counts); the two **pass tables**; then **How the
  numbers are worked out** (kappa, the worked example, fail precision and recall) and what the other
  sheets hold.

  **Pass tables** (from 2026-12-18): the fail ratings' mirror image, to see which metrics pass
  cleanly and which pass problems you found. Over all units, then per unit, for every metric that
  passed on a run you reviewed (from the cut-off; info-only checks left out), read by the same rules
  as the metric agreement (`pass_verdicts`, `metric_view`):

  | Column | Meaning |
  |---|---|
  | Pass was right | You scored the run 1, or your note says the pass was right |
  | Pass was wrong (missed) | Your note names the metric as missed ("faithfulness missed: ...") |
  | Can't tell | You scored the run 0 and the note doesn't name this metric; not in the rating |
  | Pass rating | *too few reviews* under `CALIBRATION_MIN` (10) told passes; *clean* (none missed, green); *rare misses* (up to `PASS_MISS_OK` = 5% in `calibrate.py`, yellow); *misses problems* (more, red) |

  E.g. on 2026-12-18: `v3.page · judge.faithfulness` rare misses (1 of 75 missed), `v3.page ·
  code.ocr_words` clean (0 of 40 missed). Even clean, no miss in n passes still allows up to about
  3/n of them to hide a problem (the rule of three). The counts aren't weighted: for the weighted
  view of misses, see Fail recall in the per-metric agreement table.
- **One sheet per metric** (`code.ocr_table_number_coverage`, `judge.faithfulness`, ...): every
  reviewed run it failed (a judge: whenever its score was below its mark, as above), **wrong** first (you overruled it), then **ambiguous** (several
  metrics failed and the note doesn't say), then **right**. Filter the first column to pick one.
- **Reviewed passes**: runs the automation passed that you scored (spot checks), as
  confirmed pass or false pass. Appears once you've scored some.
- **Reviewed runs**: every run you scored, once: date, automated verdict, your score and note.
- **Scored runs**: how many runs the automation passed and failed, per unit and run date
  (from `eval.combined`): the totals kappa is weighted by. The Reports column names the
  reports those runs came from.
- **Metric agreement**: for each metric in `METRIC_KAPPA`, every reviewed run it has a score on:
  outcome (confirmed fail, false fail, false pass, confirmed pass, can't tell), run verdict,
  metric score now and the score you saw before any re-judge, your verdict on the metric and
  **why** (e.g. "your note: its fail was right", "you scored the run 1 (acceptable)"), score,
  note and link.
- **Scored runs by metric**: per unit, metric and run date, the runs in each group the per-metric
  kappa is weighted by (run fail/pass × metric fail/pass).

| Column | Example |
|---|---|
| Your verdict on this metric | wrong |
| Unit, Company, Run, Date | v3.page · J69U.SI · Frasers Centrepoint Trust_2025_AR.pdf · page 102 · 2026-11-13 |
| Metric score, Metric comment | 0.833 · 1 of 6 text-layer numbers not in the OCR: 2025 |
| Other metrics failed | code.ocr_coverage (or empty) |
| Your human score, Your note | 1 · ocr_table_number_coverage check is wrong |
| Input (short), Output (short) | the first 300 characters, content first: page text, question, analyst input, image description, stock quote |
| LangSmith | **open**: the run in LangSmith, with its full input, output and every score |

Inputs and outputs are cut short because they're whole pages, reports or images; the link has
them in full.

**Calibration from a cut-off date** ([calibration_cutoff.ipynb](calibration_cutoff.ipynb)):
a notebook that reads this file and recomputes each metric's counts and rating (same rule as
above, overall and per unit) and each unit's kappa, fail precision and fail recall for runs
dated on or after `CUTOFF`, lists the cases behind a number, and counts false passes from the
spot checks. Kappa filters both the reviewed runs and the totals they're weighted by (the
*Scored runs* sheet) by the same date, using calibration's own functions, so with `CUTOFF` set to
`EVAL_TRENDS_SINCE` (2026-11-20) it matches the report's table. Change `CUTOFF` and re-run to try another date, e.g. 2026-11-20 to
count only runs scored by V2's checks (the `Date` column is the run's date, which is when the
weekly loop scored it). Run `python -m evals.calibrate` first if you've reviewed more since. If the file is open in Excel when calibration runs, it can't be rewritten: the
report says so, and `python -m evals.calibrate` after closing it writes it again.


## Metric trends

Each week's report gives every metric's mean for that run, which jumps around with whichever
report came through. **Metric trends** keeps the long view: every score the loop has ever written
(read back from LangSmith, V1's runs included, so the record starts with all the history there
is), summarised as a **reliable score** per (unit, metric) over a date range. `trends.py`, free
(LangSmith only, about a minute), runs in every loop and as `python -m evals.trends`.

- **Reliable score:** the mean score and the pass rate (against the metric's pass mark), each with
  a **95% bootstrap interval**. The bootstrap resamples **reports, not runs**: pages or questions of
  one report pass or fail together, so 723 FCT, Thai Bev and Q&M pages are closer to 3 data points
  than 723, and resampling runs would make the interval look narrower than it is. The interval
  narrows as reports accumulate; below 5 reports the note says "rough". On 2026-11-23, every
  `v3.page` metric rested on 1-3 reports, while `search.stock` (103 companies) already had tight
  intervals, e.g. `code.yield_consistent` 0.937 [0.895-0.970].
  **How it's built** (spelled out under the table in `metric_scores.xlsx`'s Summary, with an example
  on your data, from 2026-12-18; `interval_lines`): group the metric's runs by report; draw as many
  reports as there are, with replacement (a report can come twice or not at all, bringing all its
  runs each time); pool the drawn runs and take their mean score and pass rate; repeat 2,000 times
  (`BOOTSTRAP`); the 2.5th and 97.5th percentiles of the 2,000 values are the interval. It's how
  sure the mean is, not the spread of the raw scores. The draws are seeded, so the same scores give
  the same interval.
- **Date range:** the report counts runs since `EVAL_TRENDS_SINCE` (default 2026-11-20, when V2's
  checks started: earlier scores measured V1's checks, and a check change moves scores as much as
  an agent change). For any other range, use the notebook.
- **Output:** a *Metric trends* table in each report, and `evals/output/metric_scores.xlsx`:
  *Summary* (the table, with a *Kappa with you* column: the metric's kappa from the judge
  calibration for the metrics in `METRIC_KAPPA`, or why it has none, e.g. "n/a: no real problems
  found yet"; "-" for the rest; how kappa is worked out is under the table, with a worked example in a
  box; styled like the cases file's Summary: black results, blue-grey notes, kappa cells shaded by
  strength, header row frozen; from 2026-12-18 the *Mean* cell is green at or above the metric's
  pass mark and red below it, the *Pass rate* cell green above 75% (`PASS_RATE_GOOD` in
  `trends.py`) and red at or below, both on the figure before the brackets, and neither shaded for
  a metric with no pass mark ("-"); the colour key is at the top of the sheet), *Weekly* (each metric's mean, pass rate, runs and reports per week, from
  Monday), *By report* (each metric's mean, pass rate and runs per report, with its first and last
  run date, oldest first) and *Scores* (every score: unit, metric, run date, report, ticker,
  workflow run, run id, score, pass mark, passed).
- **Notebook** ([metric_trends.ipynb](metric_trends.ipynb)): set `SINCE` / `UNTIL` for the
  reliable score over any date range, see one unit's metrics week by week and **by report** (one
  row per report, oldest first, with the runs behind each figure: whether a weak metric is one
  unusual report or all of them, e.g. `v3.page` faithfulness 0.868 on Riverstone against 0.982 on
  Thai Bev), and compare two ranges
  side by side (e.g. before and after a prompt change: overlapping intervals mean the data can't
  tell them apart yet). It uses `trends.py`'s own functions, so it matches the report for the
  same dates.

## Metric reference: how each score is derived

Every metric is a score from 0 to 1, written to its run in LangSmith as feedback under the
key shown, with a comment saying why. Four kinds:

- **Pass/fail check**: 1 or 0. Pass mark 1, so any 0 fails the record.
- **Share**: a fraction (what passed ÷ what was checked). Fails below its pass mark.
- **Information only**: a share that never fails a record (`checks.INFO_ONLY`); a lead to look at.
- **Not scored**: the metric didn't apply or couldn't be computed. Feedback value `not_scored`,
  the reason as comment; never counted as a pass (see "Not scored" in Phase 3).

"Numbers" below always means `checks._numbers()`: runs of digits with 3+ digits or a decimal point,
commas removed ("1,200,000" → `1200000`, "12.5" → `12.5`; "25" and "2" are ignored). "Words" means
`checks._plain_words()`: lower-cased words of 4+ letters, after expanding ligatures, removing table
markup and rejoining words broken across lines. `[Figure: ...]` means V3's image descriptions inside
the page text, which the OCR checks leave out (Gemini wrote them from the image; they aren't OCR).

### search.stock (code, [checks.py](checks.py) `search_checks`)

| Metric | Derivation | Pass mark | Not scored when |
|---|---|---|---|
| `code.pe_plausible` | 1 if 2 ≤ P/E ≤ 100 (or P/E missing), else 0. The P/E is Yahoo's `trailingPE` = price ÷ trailing-12-month EPS | 1 | – |
| `code.pb_plausible` | 1 if P/B ≥ 0.1 (or missing). P/B = price ÷ (`bookValue` × FX from reporting to trading currency) | 1 | – |
| `code.yield_plausible` | 1 if dividend yield ≤ 15% (or missing). Yield = Yahoo's `dividendYield`, else `trailingAnnualDividendYield` × 100 × the reporting-to-trading currency factor (see the search_agent README) | 1 | – |
| `code.yield_consistent` | Implied dividend = yield × price. 1 if \|implied − `dividendRate`\| ≤ 0.005 + 15% of implied, i.e. Yahoo's own dividend rate agrees with the yield it reports, within 15% plus half a cent. The half cent is because Yahoo rounds `dividendRate` to the cent: a 1-cent dividend can be ±50% off. Without it, 9 of 96 stocks on 2026-10-26 failed, all small dividends under S$0.04 on penny stocks, none with a wrong yield; with it, none. Still catches a rate in the wrong currency (Thai Bev's THB dividend would be ~20× off) | 1 | left out when price, rate or yield is missing |
| `code.range_valid` | 1 if 0 ≤ 52-week position ≤ 100, where position = (price − 52w low) ÷ (52w high − 52w low) × 100 | 1 | left out when the position is missing |

There is no P/E = price ÷ EPS check: Yahoo computes `trailingPE` from that same (rounded) EPS, so it
can't disagree; a wrong EPS gives a wrong but consistent P/E, which `pe_plausible` catches if extreme.

### extraction.company (code, `extraction_checks`)

| Metric | Derivation | Pass mark |
|---|---|---|
| `code.no_error` | 1 if the run raised nothing and status isn't `error`. The comment shows the error only; it's blank when the run didn't error | 1 |
| `code.report_found` | 1 if status is `downloaded` or `already had it`. The comment gives the status and the agent's notes, e.g. why each candidate PDF was rejected ("'annual report' not on its first pages") | 1 |
| `code.fiscal_year_current` | 1 if the report's fiscal year ≥ the latest due: last year from May, else the year before (same rule as the orchestrator). Only when a report was found | 1 |

### v3.page (code, `page_checks`; judge, [judge.py](judge.py))

| Metric | Derivation | Pass mark | Not scored when |
|---|---|---|---|
| `code.no_error` | 1 if the run raised nothing and the output has the expected shape | 1 | – |
| `code.page_matches_pdf` | Take the page text without `[Figure: ...]`, and the PDF text layer of the labelled page and both neighbours (by position in the file). Drop words/numbers all three share (running headers). Count each candidate's distinctive words in common with the page text. 1 if the labelled page has the most (and ≥ 3); 0 if a neighbour has ≥ 5 and ≥ 2× the labelled page's, or the label is beyond the end of the file | 1 | scanned page; < 50 characters or < 8 words outside figures; neither rule clear ("too little in common") |
| `code.no_vacuous` | 1 if no fragment body matches the "not found" phrases (e.g. "not found … page", "no information … available"; same rule as V3's `build_bundle.py`) | 1 | – |
| `code.input_garbled` (from 2026-12-02) | Is the page text V3 was given readable? 1 − the share of its words (3+ characters, with a letter; chart descriptions, table markup and literal `\n` in table cells left out) that look mis-encoded: a digit glued to letters ("7he", not "FY2025" or "1st"), a capital inside a word ("eVolXtion"), a non-Latin letter. Catches a garbled text layer that V3's text-layer fix took in (Food Empire AR 2025: "7he 2rdinary 5eVolXtion"), which the OCR checks can't see (they compare that text with the same layer) and the judge can't either (it's the judge's context). The comment gives the share and examples. A run failing it is categorised `garbled_input` | **0.92** | < 20 words outside chart descriptions |
| `code.ocr_numbers` | distinct numbers in the OCR text (no figures) that are also in the text layer ÷ distinct numbers in the OCR text | 0.9 | no PDF path; scanned page; no numbers on the page |
| `code.ocr_number_coverage` | numbers in the text layer, counted, without the running header (lines with "Annual Report 20xx") and the printed page number (a number of 1-3 digits within 30 of the file position, on the first or last 3 lines). Score = Σ min(count in OCR, count in layer) ÷ Σ count in layer, with the OCR text **including** chart descriptions. Chart axis numbers (inside an image/chart box, an evenly spaced run of 4+) that the OCR lacks are left out of the layer's count, as are running-line numbers the OCR lacks | 0.8 | page has a table (see the next row); no PDF path; scanned page; < 5 numbers in the text layer |
| `code.ocr_table_number_coverage` | as `ocr_number_coverage`, on pages whose text has a `<table` | **0.9** | no PDF path; scanned page; < 5 numbers in the text layer |
| `code.ocr_words` | word **precision**, counted: Σ min(count in OCR, count in layer) ÷ Σ count in OCR. A word the OCR has 5 times and the layer 2 times contributes 2 of 5 | 0.95 | scanned page; < 10 distinct OCR words; brand page (10+ `[Figure: ...]`); garbled text layer (see below) |
| `code.ocr_coverage` | word **coverage**, counted: Σ min(count in OCR, count in layer) ÷ Σ count in layer; layer words inside an image/chart box (from V3's OCR cache) are looked for in the page's `[Figure: ...]` descriptions; running-line words (top 10% / bottom 8% of the page, on 10%+ of the report's pages) the OCR lacks aren't counted | 0.9 | as above; < 10 words in the layer; brand page (10+ `[Figure: ...]`); garbled text layer |
| `code.ocr_line_order` | OCR lines (no figures) matched to text-layer lines, normalised (lower case, punctuation and markdown removed; 6+ characters, so role titles like "Chairman" count), nearest occurrence to the previous match. Inversion = consecutive matched OCR lines whose layer positions step back 1-3 lines. Score = 1 − inversions ÷ consecutive pairs | info | scanned page; < 5 OCR lines match |
| `code.numbers_on_page` | distinct numbers in the fragments that are also in the page text V3 was given (figures included) ÷ distinct numbers in the fragments | info | fragments have no numbers |
| `judge.faithfulness` | DeepEval FaithfulnessMetric, GPT-5.6-luna. Context = the page text; output = the fragment bodies. The page text is V3's OCR, so this judge can't see OCR errors: a column the OCR dropped is simply absent from its context. Those are the OCR checks' job. Titles are left out: a title is the checklist concept the fragment was filed under (a classification label such as "Remuneration"), not a statement about the page, so the judge used to count it as an unsupported claim. Whether a fragment went under the right concept is a classification question this metric doesn't cover. The judge lists the facts in the context and the claims in the output, then gives each claim a verdict: `yes` (supported), `no` (contradicted), `idk` (not addressed). Score = claims not contradicted (`yes` + `idk`) ÷ all claims | **0.95** (hard minimum) | no fragments (nothing to judge, decided by code checks); judge timeout or crash → record not scored |

**Garbled text layer** (from 2026-12-02). Some PDFs' fonts map letters to other characters in the
text layer, while the page itself (and so the OCR) reads fine: Food Empire AR 2025 has "7he" for
"The", "IolloZinJ" for "following", "VtatementV" for "statements". Against such a layer, `ocr_words`
and `ocr_coverage` fail pages the OCR read correctly. So a page whose text layer has 8% or more
mis-encoded words (`checks.garbled_share`: a digit glued to letters, a capital inside a word, a
non-Latin letter; `GARBLED_LAYER_SKIP` = 0.08) isn't scored on those two, with the comment
"text layer garbled (N% of its words mis-encoded, e.g. ...)". It's worked out from the PDF alone,
so a bad OCR can't trigger it. Food Empire: 81 of 165 pages; the 17 other reports: 0-3 pages each
(UOB none). On the reviewed runs from 2026-11-20, it removed 70 of 104 false fails and none of the
12 real ones (those pages were at most 0.067). The number checks still run on these pages. What
it leaves: lightly garbled pages below 0.08, and false fails with other causes (a page border).
The same garbling also reached V3's own page text: on pages without a table, V3's text-layer fix
replaced PaddleOCR's reading with the garbled layer, so the OCR checks compared that text with
itself (1.0) and the judge saw it as context. `code.input_garbled` (above) now flags those runs, and
V3 keeps PaddleOCR's text on such pages from 2026-12-02 (Research_Agent_V3 README, "Garbled text
layers").

### v3.image (judge)

| Metric | Derivation | Pass mark | Not scored when |
|---|---|---|---|
| `code.no_error` | 1 if the run raised nothing and the description isn't empty | 1 | – |
| `judge.image_faithfulness` | GPT-5.6-luna sees the image (high detail) and lists every factual statement in V3's description (each number with what it measures, labels, years, units, trends), each `supported`, `contradicted`, `not visible` or `unscaled estimate`. Hedged estimates of unlabelled points are judged against the axis (within about 5% of its range); printed values must match exactly. Score = `supported` ÷ all statements except `unscaled estimate`, so an invented detail ("not visible") counts against it like a wrong one | 0.9 (hard minimum in regression) | decorative or unclear image (V3's fixed answer); image not in the OCR cache; over `EVAL_MAX_IMAGES`; judge found no statements |

### summary.answer (code, `summary_checks`; judge)

| Metric | Derivation | Pass mark | Not scored when |
|---|---|---|---|
| `code.no_error` | 1 if the run raised nothing and the answer isn't an `_Error` message | 1 | – |
| `code.no_evidence` | always not scored, with "no chunks answered this question": marks an answer that says nothing in the report answers the question. The other checks and judges are skipped for it | info | (always) |
| `code.citations_present` | 1 if the answer has sources and at least one footnoted claim | 1 | no-evidence answers |
| `code.citations_resolve` | 1 if every source (document, page) is among the chunks the summariser was given | 1 | no-evidence answers |
| `code.citation_coverage` | factual sentences with a `<sup>[n]</sup>` marker ÷ all factual sentences. Factual = a number, or 4+ words of 3+ letters; headings and short lines ending in ":" don't count. Sentences are split at ". " etc. but not after abbreviations ("Mr.", "Pte. Ltd.", "Jan.") or initials. The comment lists up to 5 uncited sentences, those with numbers first. The checks above only look at citations that are there; this catches claims with none | info | no-evidence answers; no factual sentences |
| `judge.faithfulness` | as for v3.page, with context = every chunk's text and output = the answer | **0.95** (hard minimum) | no-evidence answers; timeout → not scored |
| `judge.answer_relevancy` | DeepEval AnswerRelevancyMetric: the judge splits the answer into statements and marks each relevant to the question or not. Score = relevant (`yes` + `idk`) ÷ all statements | 0.7 | – |
| `judge.cita
Ftion_accuracy` | Claims = the text before each footnote marker (the last clause). For each, the judge gets the claim and the full text of the cited page(s) and says supported (every figure, name, date and direction is stated in or follows from the cited text) or not. Score = 1 − unsupported ÷ claims judged. When a claim fails, a second call (only then) gives the judge every other page the summariser was given and asks which states the missing fact; the reason then ends "(stated on uncited Thai Bev AR 2025.pdf, p. 253)" or "(no other page given states it)", so you can tell a citation left off from a claim that may be invented. Pages it names that weren't given, or that the claim already cites, are dropped | 0.9 | no footnoted claims |

### analyst.call (code, `analyst_checks`; judge)

| Metric | Derivation | Pass mark | Not scored when |
|---|---|---|---|
| `code.no_error` | 1 if the run raised nothing and the output has the expected shape | 1 | – |
| `code.assessments_valid` | (management, business) 1 if there are items and every assessment is one of Desirable, Partly desirable, Undesirable, Insufficient evidence | 1 | other kinds |
| `code.findings_cited` | (management, business) 1 if every finding not assessed "Insufficient evidence" has a page reference ("p. 76") or "(Yahoo Finance)" | 1 | other kinds |
| `code.citation_coverage` | (management, business) as for the summary, over the findings (not "Insufficient evidence"), with a citation = a page reference like "(Thai Bev AR 2025.pdf, p. 123)" or "(Yahoo Finance)". The analyst cites figures from its financial context (Yahoo, computed in code) as "(Yahoo Finance)"; those sentences aren't sent to `judge.citation_accuracy` (it checks page claims) but `judge.faithfulness` checks them against the figures given. `findings_cited` asks for one reference per finding; this asks for one per factual sentence. Reasoning, quant comments and verdicts interpret numbers computed in code, so they aren't expected to cite and aren't counted | info | other kinds; no factual sentences |
| `code.complete` | (quant) 1 if it has a valuation analysis and line-item comments; (verdict) 1 if it has a rationale and strengths or concerns | 1 | other kinds |
| `code.findings_pages_resolve` | Page references are read from the output and from the evidence it was given (the summary report). 1 if every cited (document, page) is in the evidence; a bare "p. N" passes if any evidence document has page N | 1 | output cites no pages |
| `judge.faithfulness` | as for v3.page, with context = the evidence (`user_content`) and output = everything the analyst wrote (findings, reasoning, summaries, comments, rationale) | **0.95** (hard minimum) | timeout → not scored |
| `judge.consistency` | (quant, verdict) DeepEval G-Eval. From a written criterion (never call a failed check met, a different band or trend; never argue for a different verdict), the judge derives evaluation steps, then scores the output against the input 0–10, scaled to 0–1. GPT-5.6-luna gives no token probabilities, so it's the plain score, not a probability-weighted one | 0.7 | other kinds |
| `judge.citation_accuracy` | Claims = each sentence (or clause) of the output that a reference like "(Thai Bev AR 2025.pdf, p. 123)" closes, numbered in the order they appear (verdict call: rationale, then strengths, then concerns; `what_would_change_the_view` isn't judged), at most 40. A reference listing pages with commas, "(MIT AR 2025.pdf, pp. 2, 6, 107)", counts as one claim citing each page (from 2026-12-07; before, it was skipped and the claims after it were numbered one lower. The 3 runs since 2026-11-20 it affected were re-judged with `--rejudge-citations`). Only that sentence: uncited text before it, such as the previous item's reasoning, isn't part of the claim (it used to be, which failed claims for interpretive reasoning that was never meant to be cited). Within a claim, the judge checks only the facts (figures, names, dates, events, direction of change); the analyst's own judgements in the same sentence ("strong alignment", "modest", "desirable") are reasoning and can't fail it, unless they assert a new fact ("pay fell"). Figures the sentence attributes to "(Yahoo Finance)" aren't required in the cited pages (from 2026-11-20): a numbers comment can give an outlier's figures from Yahoo and its cause from a page in one sentence ("FY2024 at 0.211 … (Yahoo Finance), in line with the AEI works at Tampines 1 (FCT AR 2025, p. 8)"), and only the cause is checked. Cited text = the evidence sentences tagged with that same document and page. Judged as for the summary. Score = 1 − unsupported ÷ claims judged | 0.9 | output has no document-and-page references |

### The record's verdict: `eval.combined`

Not an average. In order: a `human` score decides if there is one (≥ 0.5 = pass); a run error fails
it; any code check below its pass mark fails it (information-only ones never do); if the unit's
main judge should have run and didn't, it's `not_scored`; otherwise any judge metric below its pass
mark fails it. Value 1 = pass, 0 = fail. Its failed metrics give the failure category (Phase 4).

**`eval.failed`** (from 2026-11-24) names every metric below its pass mark, information-only checks
aside, code checks first: e.g. `judge.faithfulness`, or `code.ocr_coverage, code.ocr_number_coverage`.
It's written only when something missed its mark, so on the Feedback tab it marks the failing runs
and says which chips failed (LangSmith can't style a chip by its pass mark). Unlike
`eval.combined`'s comment, which lists only the code checks once one fails, it also lists judge
metrics below their mark, and it ignores your `human` score. Its comment gives each score and
mark (`judge.faithfulness 0.9412 < 0.95`). Runs scored before it existed got it from
`python -m evals.score --label-failed` (2026-11-24: 19 of 585 scored runs in `sgx-workflow-v2`;
V1's project wasn't changed); the command skips runs that already have it.

**Changing a code check: re-score past runs with `--rescore-code`** (from 2026-12-02). The loop
reuses the scores already in LangSmith, so a changed check only reaches new runs, and the trends
and calibration would mix the old rule with the new. `python -m evals.score --rescore-code`
re-runs the code checks on runs the loop scored since `--since` (default `KAPPA_SINCE`,
2026-11-20) and, for each run whose code scores changed, replaces its `code.*` scores,
`eval.combined` and `eval.failed`. It keeps the stored judge scores (unlike `loop --rescore`,
which judges again: paid, and the judge's own variation would change verdicts too), your
`human` scores and notes. A run that only gains a new check, with nothing else moved, just gets
that check's feedback added. A run that now passes its automated checks loses its stale
`eval.category` / `eval.pattern` labels. A run whose check can't read its input now (a PDF that
moved) is left as it is. Default unit: `v3.page` only, since extraction's
`fiscal_year_current` depends on today's date. Free: no LLM call; it reads the PDFs. Run it with
`--dry-run` first: it lists each metric's moves (`code.ocr_words: fail -> unscored: 35`), the
automated verdicts that change, and every run. Then re-run `evals.calibrate` and `evals.trends`.

**Changing how citation claims are cut: re-judge citation accuracy alone with `--rejudge-citations`**
(from 2026-12-07). A change to the claims (e.g. the page parser) changes what the judge sees, but
the loop reuses stored judge scores. `python -m evals.score --rejudge-citations ID1,ID2` re-judges
only `judge.citation_accuracy` on those summary-answer or analyst-call runs (scored since `--since`,
default 2026-11-20; one judge call each, paid) and replaces that score, `eval.combined` and
`eval.failed`. Faithfulness, consistency and the code scores stay as they are, unlike `loop --rescore`,
where the judge's own variation would move them too. Your `human` scores and notes are kept, and a run
that now passes loses its `eval.category` / `eval.pattern` labels. `--dry-run` lists the runs and
their claim counts without a judge call. The whole call is re-judged, so claims that didn't change can
get a different verdict too. On 2026-12-07 (comma-listed pages): ME8U.SI verdict 0.5 -> 0.429,
F03.SI management 0.885 -> 0.889, U11.SI management 1.0 -> 0.938; no verdict changed. Then re-run
`evals.calibrate` and `evals.trends`.

## Caveats

- **The judge is GPT-5.6-luna and the agents are Gemini.** Different model
  families avoid a judge favouring its own model's mistakes, but the judge
  can still be wrong. Your `human` scores override it; use them on
  borderline cases.
- **Changing the judge model.** Scores from different judges aren't
  comparable, so after a change:
  - re-judge the runs you compare with `--rescore` (records are otherwise
    judged once, so old scores from the previous judge would stay);
  - set fresh baselines (`evals/data/baselines.json` holds the previous
    judge's results), as in Phase 6;
  - treat the calibration as starting again: your `human` scores still stand, but
    they were compared with the old judge's verdicts until you `--rescore`.
  
  GPT-5.6-luna is a reasoning model: it accepts only its default temperature
  (`config.JUDGE_SAMPLING` leaves temperature out for gpt-5 and o-series
  models, and sends 0 for others), so the same output can be judged slightly
  differently from one call to the next; the 2 repetitions of each test help
  here. It returns no token probabilities, so G-Eval (consistency) uses the
  judge's plain 0-10 score instead of a probability-weighted one. It costs
  $0.20 / $1.20 per million input / output tokens (GPT-5-mini: $0.25 / $2.00;
  GPT-4o-mini: $0.15 / $0.60), and its hidden reasoning is billed as output; each
  judge run in LangSmith shows its tokens and cost. It reads images, so it also
  judges `v3.image`.

  **The switch to GPT-5.6-luna (2026-11-23).** Every judge score before that date
  is GPT-5-mini's. So for the `judge.*` metrics: the calibration and kappa (your
  reviews so far compared GPT-5-mini's verdicts), the metric trends (set
  `EVAL_TRENDS_SINCE` / the notebooks' `SINCE` to 2026-11-23 to see GPT-5.6-luna
  alone) and the dev and regression baselines all describe the old judge. The
  code checks (`code.*`) don't change.
- **Faithfulness ≠ completeness.** A summary can pass every metric here and
  still miss the most important page. Recall needs reference answers (the relevant pages).
- **LangSmith lags a little.** Runs appear in LangSmith shortly after they
  end, so a `--thread` loop waits up to 3 minutes for them.
