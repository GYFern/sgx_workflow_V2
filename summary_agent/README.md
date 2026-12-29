# Summary Agent

Sorts every chunk of each Research_Agent_V3 concept file under the question it
best answers. This is a classification problem: for each checklist header, the
classes are that header's questions in `Research_Agent_V3/questions_V2.yaml`,
plus **Others** for chunks that don't help answer any of them.

A chunk is one `## From [Doc, page N]` section of a concept file in
`Research_Agent_V3/data/bundles/<TICKER>/`, the same unit Research_Agent_V2's
reranker scored (V2 is kept in `Research_Agent_V2/` for reference only).

## Run

From `summary_agent/`, with the shared environment active (`..\..\.venv_invest\Scripts\Activate.ps1`; it lives in `Investment_Workflow\`):

```
python -m app.main --only QC7.SI                         # llm (default)
python -m app.main --only QC7.SI --method cross_encoder  # local, free
python -m app.main --only QC7.SI --method both           # both + comparison.md
python -m app.main                                       # every live bundle
```

Add `--summarise` to also write the summary report (below), or summarise an
existing run on its own:

```
python -m app.main --only QC7.SI --summarise             # classify + summarise
python -m app.summarise --only QC7.SI                    # newest run with llm labels
python -m app.summarise --only QC7.SI --run 2026-10-06_174430
```

`GOOGLE_API_KEY` is read from `../Research_Agent_V3/.env`. Copy `.env.example`
to `.env` to override any setting.

## Methods

| Method | How it labels a chunk | "Others" when | Cost |
|---|---|---|---|
| `llm` | Gemini reads 15 chunks at a time with the header's questions and picks one id (with a reason) per chunk | the model says no question fits | ~2–3 flash-lite calls per concept |
| `cross_encoder` | `bge-reranker-base` scores every (question, chunk) pair; the top-scoring question wins | top score < `CROSS_ENCODER_THRESHOLD` | free, local |

On QC7.SI (2026-10-06), the cross-encoder's top-scoring question matched the
llm's label for 66% of chunks. Its scores are too poorly calibrated for a
threshold to pick out "Others" reliably. `--method both` writes a threshold
sweep in `comparison.md` so you can re-tune it.

## Summary report

**Example:** [examples/N2IU.SI/summary_report.md](examples/N2IU.SI/summary_report.md)
(and its [Word copy](examples/N2IU.SI/summary_report.docx)), Mapletree Pan Asia
Commercial Trust's summary from 2026-12-18, written from the
[example bundle](../Research_Agent_V3/examples/N2IU.SI/index.md). It's a snapshot of
`output/N2IU.SI/2026-12-18_163455/llm/` for reading on GitHub, with each annual-report
citation link pointing at the
[annual report in the repo](<../Data_Reports_for Agents/Mapletree Pan Asia Commercial Trust/Mapletree Pan Asia Commercial Trust_2025_AR.pdf>) in place of the local file path. On GitHub a
link opens the PDF at page 1; opened locally, `#page=N` jumps to the cited page. `output/`
stays out of git.

`app/summarise.py` writes `llm/summary_report.md`, plus the same report as
`llm/summary_report.docx` for reading in Word. To convert an older report:
`python -m app.docx_report <path>/summary_report.md`.

1. **Quantitative indicators:** the same yfinance valuation ratios and
   N-year trend table that opened Research_Agent_V2's reports. They come from
   `get_quantitative_indicators()`, loaded from
   `Research_Agent_V3/mcp_servers/yfinance_server.py`, so the numbers match.
   They're fetched live when the report is written, so they can be newer than
   the bundle. The number of years follows `REPORT_YEARS` in Research_Agent_V3's `.env` (5); override
   it with `QUANT_YEARS`. Yahoo's free data usually has only 4 usable fiscal
   years, so the table shows what's available ("4-year trend") and skips empty
   years. If yfinance has no data, the section says so. Unlike
   V2, there's no web-search fallback.
2. **Qualitative summaries:** one prose summary per question, built from the
   chunks the **llm** method sorted under it (Others are not summarised).

- **Chunk selection:** every chunk the llm classified under a question is
  used, with no further ranking or cap. The classification already filtered
  out irrelevant chunks.
- **Footnote citations:** the model marks claims with chunk numbers, and the
  code turns them into superscript footnotes <sup>[1]</sup>, <sup>[2]</sup>…
  (`<sup>[1]</sup>` in the Markdown, true superscript in the .docx) numbered
  in order of first use.
  A **Sources** list under each answer links every footnote to its
  `Doc, p. N`. Chunks from the same page share a footnote. A number that
  doesn't match a real chunk is dropped, so a footnote can't point at an
  invented page. If the model writes its own source list, it's replaced.
- The question's `instructions` from `questions_V2.yaml` are passed to the
  model as answer-scope guidance.
- **Wording close to the source** (from 2026-11-20): the model is told to use
  the chunks' own words and phrases and keep their nuance. It mustn't
  overgeneralise, i.e. drop a qualifier ("mainly", "expected to", "as at",
  "excluding X", the segment or year a figure applies to) and so widen a
  statement ("mainly from the North Region" → "exclusively"), and it mustn't
  misrepresent through word choice, i.e. swap the source's word for a stronger,
  weaker or loaded one ("declined" → "collapsed", "plans to" → "will"). When
  unsure, it quotes or closely paraphrases the chunk. The analyst agent has the
  same rule.
- A summary that comes back with no citations is flagged with ⚠.

## Output

Each run gets its own timestamped folder, so earlier runs are never overwritten:

```
output/<TICKER>/<YYYY-MM-DD_HHMMSS>/
├── llm/
│   ├── <concept>.md            chunks grouped under each question, then Others
│   ├── index.md                chunk counts per question, per concept
│   ├── classifications.json    one row per chunk (id, page, score/reason, text)
│   ├── summary_report.md       (--summarise) cited prose summary per question
│   └── summary_report.docx     the same report as a Word document (app/docx_report.py)
├── cross_encoder/ ...
└── comparison.md               (--method both) agreement, threshold sweep, disagreements
```

Each file's header records the source bundle's build time, matching the
`Research_Agent_V3/data/bundles/_archive/<TICKER>/<stamp>/` folder name if that
bundle is later replaced.

A concept whose title isn't a `questions_V2.yaml` header has no classes, so all
of its chunks go to Others.

**Example classification:** [examples/N2IU.SI/classification/index.md](examples/N2IU.SI/classification/index.md),
the chunk counts per question for Mapletree Pan Asia Commercial Trust, linking to each
concept's file (e.g. [remuneration.md](examples/N2IU.SI/classification/remuneration.md)),
where every chunk sits under the question the llm method chose, with its one-line reason.
It's a snapshot of `output/N2IU.SI/2026-12-18_163455/llm/` (the `<concept>.md` files and
`index.md`), with citation links pointing at the annual report the same way as the example summary
report.

## Token usage

Every Gemini call is logged to `data/token_usage.xlsx`, one row per call:

| Stage | Report | Question |
|---|---|---|
| Classifying Chunks | ticker | concept and chunk range, e.g. `Remuneration (chunks 1-15)` |
| Writing Summary | ticker | the question being summarised |

The columns match `Research_Agent_V3/data/token_usage.xlsx`, so the two sheets
can be stacked to see a ticker's total cost across both agents. Calls whose
output fails to parse and is retried are logged too, because their tokens are
still billed. The cross-encoder runs locally and isn't logged.

## Tracing

When `LANGSMITH_API_KEY` is set (in `sgx_workflow_V2/.env` or Windows), every run
is traced to LangSmith (project `sgx-workflow-v2`): each Gemini call, and one
evaluation unit per item, `summary.answer`: each question's answer, with every chunk it was written from. Run from the orchestrator, these runs nest
under the workflow's trace. The eval loop checks the citations, and a GPT-5.6-luna judge scores faithfulness (minimum 0.95), answer relevancy and citation accuracy. Failed answers you confirm in review (score `human` = 0) become regression tests that re-run `summarise_question()` on the same chunks. See [../evals/README.md](../evals/README.md).

Tracing is wired in `app/tracing.py`, the same file in every agent; with no key
it does nothing and the agent runs as before.
