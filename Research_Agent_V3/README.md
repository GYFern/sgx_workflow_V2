# Research Agent V3

Research_Agent_V2's **ingestion half only**. It builds each company's OKF
knowledge bundle from its documents and stops there. summary_agent reads the
bundles directly, so V2's question-answering stack isn't needed:

| V2 piece | In V3? |
|---|---|
| Ingestion: OCR → image/table description → concept extraction → bundle | **Yes**, plus a text-layer correction of the OCR (below) |
| Retrieval (BM25 + embeddings + RRF), cross-encoder **reranking** | No |
| RAG answering, quality gate, SearXNG web-search fallback | No |
| Research reports (`reports/`), dashboard, `python -m app.main` | No |
| MCP servers | Only `yfinance_server.py`, which summary_agent loads for its quantitative section |

So V3 needs neither `sentence-transformers` nor `torch` (no embedding or
reranker models to download), and no SearXNG.

## Pipeline

```
Data_Reports_for Agents/<folder>/*     every document in the company's folder
        │                              (.pdf, .docx, .pptx, .xlsx/.xls, .txt, .md)
        ▼
ingestion/doc_parser.py                .pdf  -> Stage 1: PaddleOCR-VL layout parsing (data/ocr_cache/)
        │                                      -> Stage 2: Gemini vision describes charts/tables
        │                              other -> parsed directly
        │                              -> data/resolved_cache/<file_hash>.json
        │                              .pdf  -> page text corrected from the PDF's own text layer
        │                                       (ingestion/text_layer.py; not cached)
        │                                    -> footnotes added back at the end of each page
        │                                       (ingestion/footnotes.py; not cached)
        ▼
ingestion/build_bundle.py              Stage 3: one Gemini call per page, extracting a concept
        │                              fragment for each checklist header it covers
        │                              (headers from questions_V2.yaml), merged across pages
        │                              and documents, backfilled so every header exists
        ▼
data/bundles/<TICKER>/                 one concept file per checklist header, each section
                                       headed "## From [Doc, page N]" (summary_agent's chunks)
```

**Example bundle:** [examples/N2IU.SI/](examples/N2IU.SI/index.md) (Mapletree Pan Asia
Commercial Trust, built 2026-12-18 from its FY2025 annual report). It is a snapshot of
`data/bundles/N2IU.SI/` for reading on GitHub, with each citation link pointing at the
[annual report in the repo](<../Data_Reports_for Agents/Mapletree Pan Asia Commercial Trust/Mapletree Pan Asia Commercial Trust_2025_AR.pdf>) in place of the local file path. On
GitHub a link opens the PDF at page 1; opened locally, `#page=N` jumps to the cited page.
Nothing reads `examples/`, and the live
bundles in `data/bundles/` stay out of git.

## OCR correction from the PDF's text layer

PaddleOCR-VL finds a page's layout well (its blocks, tables and charts) but on
short lines it misreads characters, skips lines and sometimes puts a block in the
wrong reading order. On directors' profile pages that attaches roles to the wrong
company: on Thai Bev AR 2025 p. 32 it dropped four "Director" lines, moved a
"Chairman" below the company it belongs to and read "Univentures" as "Unventures".

[ingestion/text_layer.py](ingestion/text_layer.py) corrects each page with the
PDF's own text layer, which has the exact characters and every line but no
reliable whole-page order:

1. PaddleOCR's blocks are kept (layout, tables, charts, image descriptions).
2. Each text block's content is replaced by the text-layer text inside its box.
3. Text-layer lines no block covers are added back, unless the page already has
   them as often as the text layer does.
4. Blocks are re-sorted top to bottom within each column.

Pages are left as PaddleOCR read them when there's nothing to take or the result
would be worse: **scanned pages** (no text layer), **pages with a table** (rebuilt
row by row, a table's columns would mix), **pages with 10+ images** (product-brand
grids, whose labels have no true order), **pages whose text layer is garbled**
(from 2026-12-02; below), and any page whose image descriptions don't line up
with its image blocks. On Thai Bev AR 2025: 125 of 391 pages corrected, 236 left
alone for a table, 23 for images, 7 scanned.

**Garbled text layers.** Some PDFs' fonts map letters to other characters in the
text layer while the page itself reads fine. Food Empire AR 2025 has "7he 2rdinary
5eVolXtion" for "The Ordinary Resolution" and "VtatementV" for "statements" on 81
of its 165 pages. Until 2026-12-02 the correction took that text in, so V3
extracted those pages' concepts from garbled text (the evals' `code.input_garbled`
now flags such pages). A page is now left as PaddleOCR read it when 8% or more of
its text-layer words look mis-encoded (`GARBLED_MAX`: a digit glued to letters, a
capital inside a word, a non-Latin letter; the same rule as the evals'
`garbled_share`). The run prints how many pages it kept for this reason. The 17
other reports have 0-3 such pages each. Food Empire's existing bundle keeps its
garbled pages until it's rebuilt (`--force`, paid: Gemini re-extracts every page). An offline trial
(2026-11-11) fixed every error found by hand on the directors' pages (p. 32, 45,
46), with small regressions on 5 pages (a few repeated words, two line-order
judgement calls) and no content lost.

It runs when stage 2's pages are read, after the cache: `data/resolved_cache/`
keeps PaddleOCR's text, so cached reports get the correction with no new OCR or
image descriptions (about 7 s for a 394-page report), and turning it off
(`TEXT_LAYER_FIX=0`) restores the old text. **A bundle only changes when it's
rebuilt** (`--force`), which re-runs stage 3's Gemini extraction for every page.

## Footnotes

PaddleOCR-VL finds the numbered notes at the bottom of a page and labels them
`footnote`, but leaves them out of the page text (its default
`markdown_ignore_labels`). The text-layer correction above starts from those
blocks, so it skips them too. Turning the correction off wouldn't bring them
back. As a result, tables keep their superscripts ("FY25³") but lose the notes
they point to. On Frasers Centrepoint Trust AR 2025 p. 87, the lost notes
include "3 Affected by ongoing AEI works from April 2025", which explains
Hougang Mall's drop in occupancy and revenue. That report had 94 such blocks on
22 of 222 pages.

[ingestion/footnotes.py](ingestion/footnotes.py) adds each page's footnotes at
the end of its text, top to bottom, under a `Footnotes:` line, one note per line:

```
Footnotes:
1 Includes 1,465 sqm (15,767 sf) currently used as CSFS space.
2 Valuation done by Savills Valuation And Professional Services (S) Pte. Ltd. as at 30 September 2025.
3 Affected by ongoing AEI works from April 2025.
```

- **Where the text comes from.** Each note comes from the PDF's text layer
  inside the footnote's box. The text layer has the exact characters, and it
  keeps note numbers that PaddleOCR sometimes drops.
- **When PaddleOCR's reading is used instead:**
  - scanned pages;
  - pages whose text layer is garbled (from 2026-12-02; see above);
  - when the text layer has clearly less text than PaddleOCR read;
  - when the text layer has put a word in a different place. On Thai Bev AR
    2025 p. 122 it moved a quoted "ThaiBev".
- **Footer text stays out.** A running footer that sits inside a footnote's box
  ("Frasers Centrepoint Trust … Annual Report 2025") is left out.
- **No repeats.** A note that overlapping boxes give twice, or that the page
  text already has, appears once at most.
- **`vision_footnote` blocks are left alone.** These are notes PaddleOCR ties
  to a table or chart. They're already in the page text.
- **Notes labelled `footer` count too** (from 2026-11-20). PaddleOCR labels
  many notes `footer`, the label it gives the running footer, and those were
  dropped: FCT p. 30's "9 Excludes Hougang Mall due to ongoing AEI works.", or
  p. 52's "10 Retail Sales Index, (2017 = 100), At Current Prices, Monthly."
  A `footer` block is added like a footnote unless it is the running footer:
  - it contains "Annual Report", "integral part of" (the financial statements'
    "The accompanying notes form an integral part of …") or "intentionally
    left blank";
  - it's a bare page number (fewer than 2 words once digits are removed);
  - its words (digits aside) are on `footer` blocks on at least 3 pages and
    5% of the report ("CapitaLand Investment Limited", "Keppel REIT"). The 5%
    keeps a note that repeats on a few pages: FCT's Hougang Mall note is on 3
    of 222.

  Some page text that isn't a note comes in too: photo captions ("Northpoint
  City, Singapore"), form instructions ("Fold and glue all sides firmly"). It's
  really on the page, so it does no harm.

Trial on cached OCR (2026-11-13, no new calls): on Frasers Centrepoint Trust AR
2025, 22 pages gained their notes, all numbered and none repeated. On Thai Bev
AR 2025, 3 pages did. With `footer` notes (2026-11-20, the 18 cached
reports): 104 more pages gain 125 notes (FCT: 26 pages, 29 notes; Frasers
Logistics & Commercial Trust: 14 pages, 20 notes, mostly sources), and all 397
notes from `footnote` blocks are still there. Like the text-layer correction, it runs when stage 2's
pages are read, so cached reports get it with no new OCR or image
descriptions, and `KEEP_FOOTNOTES=0` turns it off. **Existing bundles only get
the footnotes when rebuilt** (`--force`, Gemini cost).

## Tables in the extraction

Stage 3 reads each page's tables as HTML cells and copies the relevant ones
into its concept fragments as markdown tables. A dropped column or row loses
figures without any warning, and the OCR checks can't see it: they compare the
page text with the PDF, not what the extraction kept. So both extraction
prompts (`smart` and `smart_watchlist_only`, from 2026-11-20) share one rule
(`_TABLE_RULE` in [ingestion/build_bundle.py](ingestion/build_bundle.py)):

- **every column**, with its header: both period columns (2025 and 2024, FY25
  and FY24), Group and Company columns, and the unit line (`$'000`). Never
  only some years;
- **every row it includes**, with its label, in order, keeping sub-headings
  and totals. Only some rows may be kept when only some are relevant, but
  each keeps all its columns;
- **each value in its own cell** under the right header: as many cells per
  row as there are columns, empty cells left empty, `-` kept, nothing merged,
  rounded, summed or re-ordered.

Stage 2's image prompt ([ingestion/pdf_parser.py](ingestion/pdf_parser.py))
says the same for a table that's an image: transcribe every row and column,
headers and units included. Like the other prompt changes, this reaches an
existing bundle only when it's rebuilt (`--force`, Gemini cost), and image
descriptions only when a report is described again (new reports, or a cleared
`resolved_cache`).

## Run

From `Research_Agent_V3/`, with the shared environment active (`..\..\.venv_invest\Scripts\Activate.ps1`; it lives in `Investment_Workflow\`):

```
python -m ingestion.fetch_and_ingest_batch                  # every company in companies.csv
python -m ingestion.fetch_and_ingest_batch --only QC7.SI    # one company
python -m ingestion.fetch_and_ingest_batch --only QC7.SI --force   # rebuild (e.g. after a new report)
python -m ingestion.fetch_and_ingest_batch --mode quick     # no LLM; see build_bundle.py
```

A company counts as already ingested once `data/bundles/<TICKER>/index.md`
exists. It's skipped unless you pass `--force`, which archives the old bundle
to `data/bundles/_archive/`. Settings are in `.env` (see `.env.example`); the
copied `.env` is V2's, and the keys V3 doesn't use are ignored.
`PADDLE_OCR_BASE_URL` (the PaddleOCR-VL service's address) must be set there: the
code has no default, so the address stays out of the repo, and PDF ingestion stops
with "PADDLE_OCR_BASE_URL is not set" if it's missing. Cached reports don't need it.

## Using V3 with summary_agent

summary_agent reads `RESEARCH_AGENT_DIR` (default `../Research_Agent_V3`). To
switch it to V3, set this in `summary_agent/.env`:

```
RESEARCH_AGENT_DIR=../Research_Agent_V3
```

It then reads V3's bundles, `questions_V2.yaml` (kept under that name so
either version works), the API key in V3's `.env`, and V3's copy of
`mcp_servers/yfinance_server.py` for the quantitative section.

## What was copied from V2

- **Code:** `ingestion/` and the `app/` modules it uses (config, companies,
  headers, questions, Gemini client, token and batch trackers, `okf/`), plus
  `companies.csv`, `questions_V2.yaml` and `.env`. Code changes:
  - `has_bundle()` moved from `app/retrieval/bundle.py` into
    `fetch_and_ingest_batch.py`.
  - `generate_text()` removed from `llm_client.py`; it was only used by the
    web-search fallback.
  - `COMPANIES_FILE` now resolves against this folder rather than the
    current directory.
- **Caches:** `data/ocr_cache/` and `data/resolved_cache/` (about 550 MB),
  keyed by file hash. Reports V2 already processed aren't OCR'd or described
  again.
- **Bundles:** the existing bundles in `data/bundles/` (QC7.SI, Q01.SI).
- **Not copied:** V2's token, batch and report logs. V3 starts its own.

## Tracing

When `LANGSMITH_API_KEY` is set (in `sgx_workflow_V2/.env` or Windows), every run
is traced to LangSmith (project `sgx-workflow-v2`): each Gemini call, and one
evaluation unit per item: `v3.page`, each page's concept extraction (the OCR text in, the fragments out), and `v3.image`, each image description (which image -- document hash, page, image id -- in, the description out; the eval loads the image itself from `data/ocr_cache/`). Run from the orchestrator, these runs nest
under the workflow's trace. The eval loop checks the OCR numbers against the PDF's own text layer (on pages the text-layer correction rewrote, those checks mostly confirm the correction rather than test PaddleOCR), judges whether the fragments are faithful to the page, and has GPT-5.6-luna look at each described image to check its description. Keep `data/ocr_cache/`: the image check needs the images in it. Page extraction and image descriptions run in threads that carry the trace context (`app.tracing.ThreadPool`). See [../evals/README.md](../evals/README.md).

Tracing is wired in `app/tracing.py`, the same file in every agent; with no key
it does nothing and the agent runs as before.
