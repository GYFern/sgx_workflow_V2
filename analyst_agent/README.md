# Analyst Agent

Analyses a summary_agent summary report against
`../Investment_Guidelines.docx` and gives a verdict (**Buy**, **Watchlist** or
**Avoid / Sell**) using the guidelines' Overall verdict rule.

The guidelines' four-pillar framework maps onto the summary report like this:

| Pillar | Summary report section(s) | How it's assessed |
|---|---|---|
| The right valuation | Valuation | Bands and pass/fail **applied in code**, then interpreted by the LLM |
| The right numbers | N-year trend (4 years with current Yahoo data) | Thresholds, trend and outlier per line item **computed in code**, then interpreted by the LLM |
| The right management | Remuneration, Insider Transactions, Management qualifications and experience | LLM assesses each guideline question. It also sees Company Growth's capital-allocation answer and key figures (net income, P/E, P/B), because the guidelines ask about pay relative to profit and buybacks relative to valuation |
| The right business | Understanding the business fundamentals, Company Growth, Key risks and challenges | LLM assesses each guideline question |
| **Verdict** | all four pillars | **Decided in code** by the Overall verdict rule; the LLM explains it |

## The verdict rule

[app/verdict.py](app/verdict.py) reads the guidelines' **Overall verdict rule**
section and applies it in code, so the same inputs always give the same
verdict:

1. **A pillar is met** if at least half of its criteria are met. The
   threshold is read from the document's wording ("at least half").
2. **The verdict** follows from how many pillars are met: 1 → Avoid / Sell,
   2 → Watchlist, 3 or 4 → Buy. This mapping is read from the document's
   "N pillar met – label" lines, so editing them in Word changes the verdict
   without code changes. 0 pillars gets the same label as 1.

What counts as a criterion:

| Pillar | Criteria | Met when |
|---|---|---|
| Valuation | the 5 scored metrics (trailing P/E, PEG, P/B, 52-week position, dividend yield) | the metric is in a desirable band |
| Numbers | every "Desirable if…" check across the line items (23) | the check passes |
| Management | each guideline question (7) | Desirable = 1, **Partly desirable = ½**, otherwise 0 |
| Business | each guideline question (4) | Desirable = 1, **Partly desirable = ½**, otherwise 0 |

**Partly desirable** earns half credit. These are genuine trade-offs, where
the evidence meets some of a guideline's conditions but not all (e.g. pay has
a bonus component, but it's mostly fixed and rose while profit fell). So
"at least half" of 4 business questions can be met as 1 Desirable + 2
Partly desirable = 2.

A criterion that can't be assessed (missing data, insufficient evidence)
counts as **not met**: absent evidence isn't evidence of quality. The
management and business credits still depend on the LLM's per-question
judgement, so a borderline question can move a pillar.

## Run

From `analyst_agent/`, with the shared environment active (`..\..\.venv_invest\Scripts\Activate.ps1`; it lives in `Investment_Workflow\`):

```
python -m app.main --only QC7.SI                  # newest summary report for the ticker
python -m app.main --report <path>\summary_report.md
python -m app.main                                # every ticker with a summary report
```

It makes 4 Gemini calls per ticker. `GOOGLE_API_KEY` is read from
`../Research_Agent_V3/.env`. The model defaults to `gemini-3.5-flash-lite`; set
`ANALYST_MODEL` in a local `.env` to try another.

## Why the numbers are computed in code

The valuation bands and numeric thresholds (P/E ≤ 15, revenue growth > 15%,
CAPEX ratio < 0.8, "growing consecutively"…) are applied in
[app/rules.py](app/rules.py), not by the LLM, so every pass/fail is exact and
repeatable. The LLM is told these results are authoritative and only
interprets them. **If you change a threshold in the guidelines document,
update `rules.py` too.** The management and business guidelines are read from
the document each run, so edits there take effect automatically.

Choices made where the guidelines are silent:

- **P/E:** the trailing P/E (based on actual earnings) is assessed by default.
  The forward P/E (based on analyst estimates) is used only when the trailing
  one is missing, and is otherwise shown for context. A negative trailing P/E
  counts as not desirable (the company made a loss), not as missing.
- **"Growing consecutively"** means every year is higher than the year
  before. Growth-% rows have one fewer data point than the other rows, since
  the earliest year has nothing to grow from.
- **Outlier:** each year is compared with the other years. With 3 data
  points, a year is an outlier when the other two agree (within 25%) and this
  one departs from their average by more than 50%, or has the opposite sign.
  With 4 or more, a year is an outlier when it's more than 3 robust standard
  deviations (1.4826 × MAD) from the other years' median **and** more than 50%
  away from it, or has the opposite sign to all of them. Fewer than 3 data
  points: "not assessable".
- A **dividend payout ratio above 100%** is flagged: it meets the guideline's
  "> 15%", but dividends exceeded earnings that year.

**Wording close to the evidence** (from 2026-11-20, every call): when the model
states a fact, it's told to use the evidence's own words and phrases and keep
their nuance. Its interpretation is its own, but it mustn't restate a fact more
broadly or strongly than the evidence does:
- **no overgeneralising:** keep every qualifier ("mainly", "expected to",
  "as at", "excluding X", the segment, property or year a figure applies to).
  On Frasers Centrepoint Trust, "strategically located in suburban regions" and
  "mainly from the North Region" had become "exclusively";
- **no misrepresenting through word choice:** no stronger, weaker or loaded
  word for the evidence's ("declined" → "collapsed", "plans to" → "will").

The summary agent has the same rule.

## Output

Each run gets its own timestamped folder:

```
output/<TICKER>/<YYYY-MM-DD_HHMMSS>/
├── analysis_report.md   verdict and scorecard first, then the four pillars in order
├── analysis_report.docx the same report as a Word document (app/docx_report.py)
└── analysis.json        the same content, structured, for downstream use
```

**Example:** [examples/N2IU.SI/analysis_report.md](examples/N2IU.SI/analysis_report.md)
(and its [Word copy](examples/N2IU.SI/analysis_report.docx)), Mapletree Pan Asia
Commercial Trust's analysis from 2026-12-18 (verdict: WATCHLIST, 2 of 4 pillars). It's a
snapshot of `output/N2IU.SI/2026-12-18_163617/` for reading on GitHub, with each
annual-report citation link pointing at the
[annual report in the repo](<../Data_Reports_for Agents/Mapletree Pan Asia Commercial Trust/Mapletree Pan Asia Commercial Trust_2025_AR.pdf>) in place of the local file path. On GitHub a
link opens the PDF at page 1; opened locally, `#page=N` jumps to the cited page. `output/`
stays out of git.

**Citations** are footnotes, laid out like the summary report's. The LLM
cites evidence inline as page references, e.g. "(Q&M_2025_AR.pdf, p. 41)".
[app/writer.py](app/writer.py) turns each one into a superscript number
(<sup>[1]</sup>), numbered per section in order of first use. A **Sources**
list at the end of each section links every number to its page in the
report PDF; the links come from the summary report's own Sources lists.
Figures from Yahoo (the net income, ROE and other key figures the management
call is given, and from 2026-11-20 the valuation metrics and line-item values
the valuation + numbers call comments on) are cited as "(Yahoo Finance)"
rather than a page, since they don't come from the report. From 2026-12-02
these are footnotes too: "(Yahoo Finance)" becomes a number like a page
reference, and the section's Sources list gets one entry for it, linked to the
company's Yahoo Finance page (e.g. `3. [Yahoo Finance](https://finance.yahoo.com/quote/U11.SI/)`).
Reports written before then show "(Yahoo Finance)" inline and leave it out of
Sources. Only the plain "(Yahoo Finance)" form is footnoted; other wording in
brackets ("(FY2024, per Yahoo Finance)") stays as written. A page reference in
a numbers comment is only for the cause of an outlier, from the summary report,
e.g. "FY2024 at 0.211 against ~0.039 in other years<sup>[1]</sup>, in line
with the AEI works at Tampines 1<sup>[2]</sup>". Before that, the numbers call wasn't told where its figures
came from, so it cited them with the pages that explained them (Frasers
Centrepoint Trust: 0.211 cited as p. 8 and p. 35, which don't have it).

**Missing "(Yahoo Finance)" labels are added in code** (from 2026-12-03,
[app/market_labels.py](app/market_labels.py)). The numbers call's prompt asks for the label,
but the model sometimes leaves it out (Food Empire, 2026-12-03: none in two re-runs), and a Yahoo
figure in a sentence that cites a page then reads as if the page stated it. After the call, each
sentence (or the part of it up to a page reference) that states a Yahoo figure and has no label
gets one, after its last Yahoo figure: "values shifting upward in FY2024 (0.465) and FY2025
(0.722) (Yahoo Finance) alongside capacity expansion initiatives (Food Empire_2025_AR.pdf, p. 13)".
Nothing else in the text changes, and there is no extra Gemini call.

| Case | Labelled? |
|---|---|
| Every figure is in the input the call was given (a line item's comment: that line item's own figures, its thresholds or the qualitative context) | Yes |
| A figure isn't in that input, e.g. debt/EBITDA "0.385" for 0.535, or a rounded "3.0" | No: the whole stretch is left as written, so a wrong number isn't presented as Yahoo's |
| The figure is also in the qualitative context | No: it may be the report's |
| No figure, e.g. "No outliers are detected ... (p. 154)" | No |
| Management, business and verdict calls | Not touched |

It checks that a figure is in the data, not its sign, or that it's beside the right year; outside
the line-item comments, nor that it's beside the right metric. The labels are added inside the
traced `analyst.call`, so the report, the judge and the eval tests all see the same text. Reports
now have more Yahoo Finance footnotes: about 25 to 40 labels per numbers call, where the model
wrote 0 to 6.

Every Gemini call is logged to `data/token_usage.xlsx`, with the same columns as
the other agents' logs.

## Tracing

When `LANGSMITH_API_KEY` is set (in `sgx_workflow_V2/.env` or Windows), every run
is traced to LangSmith (project `sgx-workflow-v2`): each Gemini call, and one
evaluation unit per item, `analyst.call`: each of the four Gemini calls (valuation + numbers, management, business, verdict), with the evidence it was given. Run from the orchestrator, these runs nest
under the workflow's trace. The eval loop checks the assessments and page references, and a GPT-5.6-luna judge scores faithfulness (minimum 0.95) and agreement with the results computed in code. Failed calls you confirm in review (score `human` = 0) become regression tests that re-run the call with the current prompt. See [../evals/README.md](../evals/README.md).

Tracing is wired in `app/tracing.py`, the same file in every agent; with no key
it does nothing and the agent runs as before.
