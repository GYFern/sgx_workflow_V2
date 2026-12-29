# Search Agent

Search Agent does two jobs every run:

1. **Screen** the whole of SGX for stocks that look cheap by the **Right
   Valuation** criteria in `Investment_Guidelines.docx`. The result is the
   **flagged stocks**.
2. **Monitor your watchlist**, the companies you have approved, and report
   where each one stands this week, flagged or not. The result is the
   **watchlist results**.

It doesn't read reports or call an LLM, so it costs nothing to run.

## The files, at a glance

There are two different files called `watchlist.csv`. This README always
names them as below.

| File | Name in this README | Who writes it | What it is |
|---|---|---|---|
| `search_agent/watchlist.csv` | **your watchlist** | You, or the orchestrator when you approve a company | **Input.** The companies you've approved for monitoring. One file; it changes only when you approve or remove a company |
| `output/<run>/flagged.csv` | **flagged stocks** | Search Agent | **Output.** Job 1's result: every SGX stock meeting at least 3 of the 5 criteria, ranked |
| `output/<run>/watchlist.csv` | **watchlist results** | Search Agent | **Output.** Job 2's result: this run's figures for each company in your watchlist. A new copy each run; editing it changes nothing |
| `output/<run>/report.md` | **the report** | Search Agent | **Output.** Both results in one readable page: watchlist results first, then flagged stocks |

`<run>` is the run's time, e.g. `output/2026-10-17_204744/`.

## Run

From `search_agent/`, with the shared environment active (`..\..\.venv_invest\Scripts\Activate.ps1`; it lives in `Investment_Workflow\`):

```
python -m app.main
```

In normal use you don't run this yourself. The weekly workflow runs it as its
first stage (see [Inside the weekly workflow](#inside-the-weekly-workflow)).

### Tests of the screening rules

`tests/test_rules.py` checks every rule with made-up quotes (no Yahoo
calls): each criterion at its threshold, the P/B currency conversion, the
score, flagging at `MIN_CRITERIA` and the ranking (`screener.shortlist`),
the size, liquidity and name floors, the SGD conversion, and when PEG is
fetched. From `search_agent/`:

```
python -m pytest tests                                          # results also go to LangSmith
$env:LANGSMITH_TEST_TRACKING="false"; python -m pytest tests     # local only
```

With a LangSmith key each run is an experiment on the dataset
`sgx-workflow-v2-search.rules`. The eval loop runs these tests every time
(see `evals/README.md`, "Unit tests"). Thresholds come from
`app/config.py`, so a changed threshold moves the boundary tests with it.

---

## Job 1: screen SGX → flagged stocks (`output/<run>/flagged.csv`)

1. **Universe.** Yahoo's screener (`yf.screen`) returns every equity on SGX
   (`exchange = SES`), normally about 240 above the market-cap cut. HK SDRs
   and preference shares are dropped, because Yahoo reports the underlying
   company's market cap and P/B for them.
2. **Size and liquidity floors.** Market cap ≥ **S$300M** and average daily
   traded value (3-month average volume × price) ≥ **S$0.5M**, converted to SGD
   for USD-quoted stocks. For comparison, the smallest STI constituents are
   about S$3.3B and S$5M/day.
3. **Right Valuation criteria.** A stock is **flagged** when it meets at least
   **3 of these 5**:

   | Criterion | Desirable when | Source |
   |---|---|---|
   | P/E (trailing) | 0 < P/E ≤ 15 (undervalued or fair value) | Yahoo `trailingPE` |
   | PEG | 0 < PEG ≤ 1 (undervalued or fair value) | Yahoo `trailingPegRatio` |
   | P/B | 0 < P/B ≤ 1 (undervalued) | price ÷ Yahoo `bookValue`, with book value converted to the trading currency |
   | Position in 52-week range | < 50% (reasonable) | (price − 52w low) ÷ (52w high − 52w low) |
   | Dividend yield | ≥ 4% (good) | Yahoo `dividendYield` (forward); if missing, `trailingAnnualDividendYield` converted to the trading currency |

   Negative or missing values count as not met. PEG is looked up one stock at
   a time, so it's skipped when it couldn't lift a stock to 3.
4. **Ranking.** Flagged stocks are ranked by criteria met (out of 5), then by
   market cap.

**Columns in `flagged.csv`**

| Column | Meaning |
|---|---|
| `rank`, `ticker`, `name` | position in the ranking, Yahoo ticker, company name |
| `score`, `criteria_met` | how many of the 5 criteria it meets, and which ones |
| `new_to_you` | `True` if the company isn't in the research agent's tracked file (`TRACKED_CSV`, by default `Research_Agent_V3/companies.csv`), i.e. you haven't researched it yet. It is always checked against that file, never against your watchlist or earlier runs (see [which `companies.csv`](#inside-the-weekly-workflow)) |
| `new_since_last_run` | `True` if it wasn't flagged in the previous run |
| `last_run` | the day and time of that previous run, e.g. `Sat 17 Oct 2026, 8:47pm` (blank on a first run) |
| `price`, `currency` | latest price and its currency |
| `pe`, `peg`, `pb`, `range_52w`, `div_yield` | the five metrics (`range_52w` and `div_yield` in %) |
| `market_cap_sgd_b`, `traded_value_sgd_m` | market cap in S$ billions; average daily traded value in S$ millions |

---

## Job 2: monitor your watchlist → watchlist results (`output/<run>/watchlist.csv`)

### Your watchlist: `search_agent/watchlist.csv` (input)

The companies you've approved for monitoring, one row each:

```
ticker,company_name,approved_by,approved_on,notes
J36.SI,Jardine Matheson Holdings Limited,yifen.gwee,2026-10-13,Analyst verdict: Buy (3/4 pillars)
C07.SI,Jardine Matheson Southeast Asia Limited,yifen.gwee,2026-10-13,Analyst verdict: Buy (3/4 pillars)
```

- **Adding a company:** usually happens through the workflow. When you approve
  a company at the orchestrator's watchlist step (`resume --approve`), it
  appends a row like the ones above. You can also add a row by hand; only
  `ticker` is required.
- **Removing a company:** delete its row. To empty the watchlist, keep only
  the header line.
- **What else uses it:** the weekly workflow's shortlist skips any company on
  your watchlist, since it's already been researched and approved.

### Watchlist results: `output/<run>/watchlist.csv` (output)

Every company on your watchlist gets a row **every run, whatever its size or
score**. A company below the size floors, or meeting fewer than 3 criteria, is
still reported here even though it can't be a flagged stock. Each company is
looked up on its own if the screen didn't return it, and PEG is always fetched.

| Column | Meaning |
|---|---|
| `ticker`, `name`, `score`, `criteria_met` | as in `flagged.csv` |
| `score_change` | change in criteria met since the previous run (blank on its first run) |
| `flagged` | `True` if it's also among this run's flagged stocks |
| `passes_floors` | `True` if it meets the S$300M / S$0.5M-a-day floors |
| `price`, `price_change_pct` | latest price, and % change since the previous run |
| `last_run` | the day and time of the previous run those changes compare with |
| `pe` … `traded_value_sgd_m` | the same metrics as in `flagged.csv` |
| `approved_by`, `approved_on` | copied from your watchlist |

A ticker Yahoo doesn't recognise has no row. The report lists it under
"No Yahoo data" so you can fix the ticker in your watchlist.

---

## The report: `output/<run>/report.md`

1. **Watchlist** section: your watchlist's results, with the met criteria in
   bold, the change since the previous run, and **Flagged?** (yes / no / "no
   (below size/liquidity floors)").
2. **Flagged stocks** section: the ranked table, with **New to you** and
   **New since last run** marks, plus the stocks that dropped off since the
   previous run.

Example: [output/2026-12-15_100227/report.md](output/2026-12-15_100227/report.md),
with its [flagged.csv](output/2026-12-15_100227/flagged.csv) and
[watchlist.csv](output/2026-12-15_100227/watchlist.csv), the one run kept in
git (other runs are ignored).

## Comparisons with the previous run

"Previous run" means the newest earlier folder in `output/` that has the
same file:

- `new_since_last_run` and "dropped off" compare `flagged.csv` files.
- `score_change` and `price_change_pct` compare `watchlist.csv` files.

The two can be different runs (e.g. an older run from before you had a
watchlist), so each names its own: the `last_run` column in each CSV, and in
the report a line under each section, e.g. "compares with the run on
**Sat 17 Oct 2026, 8:47pm**". The report's title shows this run's own day and
time.

## If Yahoo returns nothing

Yahoo's screener occasionally fails and returns no stocks. It happened on
2026-10-17, and that run's folder, `output/2026-10-17_204744/`, has no
flagged stocks for this reason. A screen returning fewer than 50 SGX stocks
(`MIN_UNIVERSE`) is now treated as a failure:

- Search Agent stops with an error and writes no output folder.
- Inside the weekly workflow, the run stops at the search stage. Check it
  with `python -m app.main status` in `orchestrator/` and re-run it with
  `retry` once Yahoo is back.

## Inside the weekly workflow

The orchestrator (`../orchestrator/`) runs this agent as its first stage every
Monday at 10:30am (Task Scheduler task **"SGX Search Agent"**). It then
shortlists the top 5 flagged stocks that are neither researched nor on your
watchlist.

**Which `companies.csv` counts as "researched"** (`new_to_you`):
`new_to_you` is always relative to the research agent's tracked file,
`TRACKED_CSV`. By default that is `Research_Agent_V3/companies.csv`, the
workflow's research agent. Weekly runs and direct runs (`python -m app.main`)
use the same file; to use a different one, set `TRACKED_CSV` in
`search_agent/.env`. A company counts as new to you until it has a row in that
file, even if it's on your watchlist or was flagged in an earlier run.

To schedule the screen on its own instead of the whole workflow, point the
task at `run_search.bat`, which writes its console output to
`output/scheduled_runs.log`:

```powershell
$action = New-ScheduledTaskAction -Execute "C:\Users\yifen.gwee\Desktop\Learning\Investment_Workflow\search_agent\run_search.bat"
Set-ScheduledTask -TaskName "SGX Search Agent" -Action $action
```

## Settings

Defaults are in [app/config.py](app/config.py). Override any of them in
`search_agent/.env` (see `.env.example`):

| Setting | Default | Meaning |
|---|---|---|
| `MIN_MARKET_CAP_SGD` | `300000000` | market-cap floor (S$) |
| `MIN_TRADED_VALUE_SGD` | `500000` | average daily traded value floor (S$) |
| `MIN_CRITERIA` | `3` | criteria (of 5) needed to be flagged |
| `MIN_UNIVERSE` | `50` | fewer stocks than this from Yahoo counts as a failed screen |
| `WATCHLIST_CSV` | `watchlist.csv` | your watchlist |
| `TRACKED_CSV` | `../Research_Agent_V3/companies.csv` | companies counted as already researched |
| `SEARCH_OUTPUT_DIR` | `output` | where run folders are written |

## Caveats

- **Yahoo data can be stale or wrong for SGX names.**
  - P/B is recomputed because Yahoo's own figure mixes currencies for stocks
    that report in USD or IDR. If Yahoo has no exchange rate for a currency,
    P/B is left blank (not met).
  - The trailing dividend yield, used only when Yahoo has no forward yield, has
    the same problem: Yahoo divides a dividend in the reporting currency by the
    price in the trading currency (Thai Bev: THB over SGD = 142.53%; NS8U: HKD
    over USD = 54.76%). It's converted with the same factor as book value
    (5.35% and 6.98%, close to their forward 5.74% and 6.95%); without a rate
    it's left blank (not met). Before 2026-11-10 it wasn't converted, so such a
    stock with no forward yield would have met "yield ≥ 4%" on a wrong number.
  - Other errors still get through. For example, CSE Global's P/E of 0.6 came
    from a trailing EPS of S$1.82 on a S$1.17 share.

  Check the numbers before you act on them.
- **A flag is a reason to research a stock, not a buy signal.** P/B ≤ 1 and a
  low 52-week position also describe falling or structurally cheap stocks.
- **Thinly traded small caps fall below the traded-value floor.** In October
  2026, Q&M traded about S$0.4M/day and QAF about S$0.05M/day. They can still
  be on your watchlist, which reports them regardless.

## Tracing

When `LANGSMITH_API_KEY` is set (in `sgx_workflow_V2/.env` or Windows), every run
is traced to LangSmith (project `sgx-workflow-v2`). It makes no Gemini calls, so
the trace holds one evaluation unit per item, `search.stock`: each stock's screening, with the Yahoo fields its metrics came from. Run from the orchestrator, these runs nest
under the workflow's trace. The eval loop checks those values for plausibility (e.g. a P/E below 2, a yield above 15%, a yield that doesn't equal dividend rate ÷ price). See [../evals/README.md](../evals/README.md).

Tracing is wired in `app/tracing.py`, the same file in every agent; with no key
it does nothing and the agent runs as before.
