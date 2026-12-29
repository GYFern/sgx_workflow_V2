# Research Agent

> **In sgx_workflow_V2 this folder is kept for reference.** The workflow runs
> [Research_Agent_V3](../Research_Agent_V3/README.md), which kept V2's ingestion
> and dropped query-time retrieval. Nothing in the workflow imports or runs this
> copy. Its OCR caches and bundles aren't included (they're rebuilt by
> ingestion), and `.env` isn't either: copy `.env.example` to `.env` to run it.

The Research agent from a larger investment workflow (Search → **Research** →
Investment → Trader agents). Given a ticker, it answers a **fixed** set of
quantitative and qualitative due-diligence questions -- it doesn't reason
about which tool to call for a given question (each question is hardcoded to
a source); the only autonomy it exercises is deciding when an answer is poor
enough to fall back to a web search.

Sibling project to [`Investment_Workflow`](../../Investment_Workflow) (kept
separate, no cross-repo dependency) -- the `yfinance` and `searxng` MCP
servers here are copied from there. The qualitative/RAG side is modeled on
[`OKF Wiki Builder V3.0.8`](../../GraphRAG/OKF%20Wiki%20Builder%20V3.0.8)'s
pipeline: LLM-extracted "concepts" from an annual report, retrieved via
hybrid (BM25 + embedding) search and answered with citations, rather than
naive fixed-size chunking.

## How a question gets answered

| Question type | Source | Fallback |
|---|---|---|
| Quantitative (P/E, ROE, FCF growth, etc.) | `mcp_servers/yfinance_server.py` (`get_quantitative_indicators`) | SearXNG web search if yfinance data is missing |
| Qualitative (Remuneration, Management Record & Profile, Company's Growth, Competitive Landscape, Competitive Advantage) | The OKF QA pipeline (`app/retrieval/qa_pipeline.py`) against that ticker's ingested annual-report bundle | SearXNG web search if the answer comes back `INSUFFICIENT_CONTEXT` or with no citations |

The full fixed question set lives in [`questions.yaml`](questions.yaml), grouped by
checklist header. The Competitive Advantage question additionally gets
[`skills.md`](skills.md) injected as framework guidance when its answer is generated.

## Architecture

### Ingestion (offline, per company -- builds the bundle a question is answered against)

No SearXNG lookup: every document a bundle is built from must already be
sitting under `Data_Reports_for Agents/<folder>/` (a sibling of this repo --
see `companies.csv`'s `folder` column), placed there by hand. A company's
folder can hold as many documents as you like, any mix of formats -- an
annual report AND a broker research note both feed the same bundle.

```
Data_Reports_for Agents/<folder>/*     Every document in the company's folder
        │                              (.pdf, .docx, .pptx, .xlsx/.xls, .txt, .md)
        ▼
ingestion/doc_parser.py                Dispatches by format:
        │                                .pdf   -> ocr_reports.py (Stage 1: PaddleOCR-VL
        │                                          layout-parsing, data/ocr_cache/<hash>.json)
        │                                          -> describe_images.py (Stage 2: Gemini vision
        │                                          describes embedded charts/tables)
        │                                other  -> parsed directly, no OCR/vision needed
        │                              -> data/resolved_cache/<file_hash>.json (any format)
        ▼
ingestion/build_bundle.py              Stage 3: one Gemini call per page (or slide/sheet/section)
        │                              checks it against the checklist headers (app/headers.py,
        │                              currently 7 -- see questions.yaml)
        │                              and extracts a concept fragment for any it substantively
        │                              covers -- run across EVERY document in the folder, then
        │                              merged per header across BOTH pages and documents (backfilled
        │                              so all 5 headers always exist), so a header discussed in two
        │                              different documents becomes one concept citing both
        ▼
data/bundles/<TICKER>/                 OKF bundle: one markdown+YAML-frontmatter concept file per
                                        checklist header, each stating exactly which source
                                        document(s) and page(s) it came from (`sources` in its
                                        frontmatter, and a "## From [DocName, page N]" body header
                                        per fragment); plus a bundle-root `sources.md` listing every
                                        document the bundle was built from
```

`ingestion/fetch_and_ingest_batch.py` drives all of this over `companies.csv`,
skipping already-ingested tickers and logging past per-company failures.

### Answering (per question, at report-generation time)

```
app/retrieval/qa_pipeline.py, for one (ticker, question):
        │
   guaranteed: that question's checklist-header concept, looked up by title
        │      (always included, no ranking)
        │
   supplementary: hybrid search over the ticker's OTHER concepts' tags
        │      - app/retrieval/bm25_retriever.py  (lexical)
        │      - app/retrieval/vector_retriever.py (local sentence-transformers
        │        bi-encoder, semantic)
        │      fused via app/retrieval/rrf.py (Reciprocal Rank Fusion),
        │      kept above RRF_THRESHOLD
        ▼
   guaranteed + supplementary concepts -> app/retrieval/passages.py splits
   into page-level passages -> app/retrieval/reranker.py (local
   bge-reranker-base cross-encoder) reranks the pool -> top RERANK_TOP_K
        ▼
   app/retrieval/answer_generator.py: Gemini answers from those passages
   only, with citations, or the literal INSUFFICIENT_CONTEXT marker
        ▼
   app/quality_gate.py: INSUFFICIENT_CONTEXT or no citations?
        │
   yes ─┴─ no
    │        │
    ▼        ▼
SearXNG web    use as-is
search + Gemini
(mcp_servers/searxng_server.py)
```

`app/research_report.py` runs this for every qualitative question (plus the
quantitative indicators, straight from yfinance) and writes one combined
`reports/<TICKER>.md` per ticker -- mirroring `Investment_Workflow/app/quant_report.py`'s
plain-code, no-agent-reasoning batch pipeline.

## Setup

### 1. Python environment

```bash
python -m venv .venv_invest
.venv_invest\Scripts\activate        # Windows
pip install -r requirements.txt

copy .env.example .env
```

### 2. API keys / services

- **Gemini**: get a key at https://aistudio.google.com/apikey, set `GOOGLE_API_KEY` in `.env`.
- **PaddleOCR-VL**: set `PADDLE_OCR_BASE_URL` in `.env` to your PaddleOCR-VL service's address (`.env.example` has a placeholder; there's no default in code, so PDF ingestion stops with a message if it's missing). Only needed for PDF documents.
- **SearXNG**: only used by `app/quality_gate.py`'s web-search fallback (poor yfinance/QA answers) now, not for document ingestion. Reuse `Investment_Workflow`'s `docker compose up -d` (same `SEARXNG_URL=http://localhost:8080` default), or run your own instance with the JSON output format enabled.

### 3. Company documents

Put each company's source documents in their own subfolder under
`Data_Reports_for Agents/` (a sibling of this repo), then add a row to
`companies.csv`:

```
folder,ticker,company_name
Q&M,QC7.SI,Q&M Dental Group (Singapore) Limited
```

`folder` is the subfolder name under `Data_Reports_for Agents/`; `ticker`
must be a real Yahoo Finance symbol (used for the quantitative section and
as the bundle's key).

`app/retrieval/vector_retriever.py` and `app/retrieval/reranker.py` download
their models (`sentence-transformers/all-MiniLM-L6-v2`,
`BAAI/bge-reranker-base`) from Hugging Face automatically on first use --
no separate setup step, but the first run will be slower.

## Run

### 1. Ingest company documents

```bash
# Every company in companies.csv (safe to re-run -- already-ingested
# tickers are skipped):
python -m ingestion.fetch_and_ingest_batch

# Just one company, or force a re-ingest:
python -m ingestion.fetch_and_ingest_batch --only QC7.SI
python -m ingestion.fetch_and_ingest_batch --force
```

### 2. Generate research reports

```bash
python -m app.main
```

Reads companies from `COMPANIES_FILE` (default `companies.csv`), writes one
combined quantitative + qualitative markdown report per ticker to
`REPORT_OUT_DIR` (default `reports/<TICKER>.md`).

## Notes / limitations

- Supported document formats: `.pdf` (via PaddleOCR-VL + Gemini vision --
  handles scanned/layout-heavy reports), `.docx`, `.pptx`, `.xlsx`/`.xls`,
  `.txt`, `.md` (parsed directly, no OCR). Anything else in a company's
  folder is skipped with a printed warning, not an error.
- "Page" is format-dependent: a real page for PDF, a slide for PPTX, a
  worksheet for XLSX. A `.docx`/`.txt`/`.md` file is split into sections at
  its `Heading 1` / `# ` boundaries (the whole file is one "page" if it has
  none) -- see `ingestion/doc_parser.py`.
- `RRF_THRESHOLD` (`.env.example`, default `0.02`) is much lower than OKF
  Wiki Builder's own `0.85` -- that project fuses over ~50+ concepts per
  bundle, this one only has one guaranteed concept per checklist header
  (see `questions.yaml` for the current count), so the RRF score
  distribution is very different. Worth re-tuning once you've inspected a
  few real supplementary-search results.
- `app/retrieval/qa_pipeline.py` caches each ticker's loaded bundle + hybrid
  retrievers in-process (`functools.lru_cache`) -- fine across one
  `python -m app.main` run; a long-lived server process would want an
  eviction policy instead.
- Every document in a company's folder is folded into the same checklist-header
  bundle -- a header's fragments from every ingested document get merged
  together (not kept separate per document), but each fragment still
  states exactly which document and page it came from, both in the
  concept's own frontmatter (`sources`) and the bundle-root `sources.md`.
