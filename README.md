# SGX Workflow V2: an agentic equity-research pipeline with production-style evals

An end-to-end **agentic AI system** that researches Singapore-listed (SGX) stocks the way a
value investor would. It screens the whole exchange weekly, finds each candidate's latest annual
report, turns it into a structured knowledge base, writes a cited research summary, and gives a
**Buy / Watchlist / Avoid** verdict against a written investment checklist. A person approves
the decisions that matter, and every agent run is traced, scored and fed back into an
**evaluation loop** that guards against regressions.

> **Status: in progress.** The project is under active development, and the evaluation is
> ongoing: each weekly run adds traces, human reviews and regression tests. The figures so far are
> early reads from small samples. As of 2026-12-23, calibration rests on 301 human reviews across 6
> researched companies (plus 2 screened stocks), kappa intervals are still wide (e.g. 0.36 to 1.00 for the analyst agent), and no metric
> yet meets the "ready to gate" rule. The unit tests are 12 rule tests for the search agent so far.
> Sample sizes, test coverage and the reliability of the statistics grow as the project continues.
> See [evals/README.md](evals/README.md#status-in-progress).

```
 search_agent ──> HUMAN: approve shortlist ──> extraction_data_agent (finds the annual report)
                                                        │
 Research_Agent_V3 (OCR + vision ──> OKF knowledge bundle) ──> summary_agent ──> analyst_agent
                                                        │
                       HUMAN: approve watchlist  <──  verdict          (LangGraph orchestrator)
                                                        │
          evals: LangSmith traces ──> code checks + LLM judges ──> human review ──> dev / regression sets
```

## What it demonstrates

| Area | What was built |
|---|---|
| **RAG: retrieval** | [Research_Agent_V2](Research_Agent_V2/README.md): hybrid retrieval combining **BM25** and **dense embeddings** (`all-MiniLM-L6-v2`), fused with **Reciprocal Rank Fusion (RRF)**, then **cross-encoder reranking** (`bge-reranker-base`), with cited answers, a quality gate and a web-search fallback |
| **RAG → compiled knowledge** | Research_Agent_V3 replaces query-time retrieval with an **Open Knowledge Format (OKF)** bundle, conceptually like **Karpathy's "LLM Wiki"**: an LLM reads each page once and compiles it into one readable, page-cited markdown file per topic. Cleaner chunks for the summariser, and no embedding or reranker models to host ([example bundle](Research_Agent_V3/examples/N2IU.SI/index.md)) |
| **Multimodal ingestion** | **PaddleOCR-VL** layout parsing; **Gemini vision** describes charts and tables; OCR corrected against the PDF's own text layer; footnotes restored |
| **Agentic AI** | Five specialised agents. Gemini with **Google Search grounding** and URL context finds reports online. LLM classification of evidence, compared against a local cross-encoder baseline. Design principle: **the LLM interprets, code decides** (thresholds and the verdict rule are deterministic) |
| **MCP** | **Model Context Protocol** servers built with FastMCP: yfinance (market data), Alpha Vantage, SearXNG web search and a RAG server, exposing tools to agents |
| **Orchestration** | **LangGraph** state graph with four **human-in-the-loop** `interrupt` checkpoints and a SQLite checkpointer, so a paused run resumes days later. Agents run as isolated subprocesses; per-stage timing and token-cost tracking |
| **Evaluation & LLMOps** | **LangSmith** tracing of every agent step and a six-phase improvement loop: code checks, then **LLM-as-a-judge** (**DeepEval** faithfulness and answer relevancy, **G-Eval** consistency, a custom citation-accuracy judge, a vision judge for chart descriptions), then human annotation queues |
| **Eval rigour** | Dev (capability) vs regression datasets, repeated experiments with flaky-test detection, failure clustering, **judge calibration** against human labels (weighted **Cohen's kappa**, precision and recall, **bootstrap 95% intervals**), and a "ready to gate" rule for promoting metrics to **CI gates** |

## The agents

| Folder | Role | Key techniques |
|---|---|---|
| [search_agent](search_agent/README.md) | Screens all SGX stocks on valuation and monitors the watchlist | Rule engine with pytest unit tests; no LLM cost |
| [extraction_data_agent](extraction_data_agent/README.md) | Finds and downloads each shortlisted company's latest annual report | Gemini + Google Search grounding; guards against hallucinated URLs |
| [Research_Agent_V3](Research_Agent_V3/README.md) | Turns reports into an OKF knowledge bundle | OCR, vision, per-page concept extraction, merge across pages and documents |
| [summary_agent](summary_agent/README.md) | Answers the due-diligence checklist with citations | Evidence classification (LLM vs cross-encoder), cited summaries, quant data via the yfinance MCP server |
| [analyst_agent](analyst_agent/README.md) | Scores four pillars (valuation, numbers, management, business) and gives a verdict | Code-computed criteria, LLM interpretation, deterministic verdict rule |
| [orchestrator](orchestrator/README.md) | Runs the weekly workflow end to end | LangGraph, interrupts, checkpoints, cost reports |
| [evals](evals/README.md) | Measures and improves every agent | LangSmith datasets and experiments, LLM judges, calibration, regression checks |

**Sample outputs** (Mapletree Pan Asia Commercial Trust, N2IU.SI):
[search screen](search_agent/output/2026-12-15_100227/report.md) →
[annual-report search](extraction_data_agent/examples/2026-12-18_154621/report.md)
([PDF](<Data_Reports_for Agents/Mapletree Pan Asia Commercial Trust/Mapletree Pan Asia Commercial Trust_2025_AR.pdf>)) →
[knowledge bundle](Research_Agent_V3/examples/N2IU.SI/index.md) →
[chunk classification](summary_agent/examples/N2IU.SI/classification/index.md) →
[summary report](summary_agent/examples/N2IU.SI/summary_report.md) →
[analyst report](analyst_agent/examples/N2IU.SI/analysis_report.md) (verdict: WATCHLIST) →
[eval report](evals/examples/research-N2IU.SI-2026-12-18_161436/report.md).
Cumulative eval results: [judge calibration](evals/examples/calibration.md),
[reviewed cases](evals/examples/calibration_cases.xlsx) and [metric scores](evals/examples/metric_scores.xlsx).

## How the project evolved

- **RAG pipeline ([Research_Agent_V2](Research_Agent_V2/README.md), kept in this repo for reference
  along with its yfinance, SearXNG and Alpha Vantage MCP servers; the workflow no longer runs it):** hybrid BM25 + embedding search, RRF fusion and cross-encoder reranking over
  LLM-extracted concepts.
- **Knowledge compilation (Research_Agent_V3):** the same ingestion, but the bundle itself became the
  product. Downstream agents read compiled, page-cited topic files instead of retrieving raw chunks.
- **Evals V1 → V2:** one regression suite of known failures (which read FAIL every week) was split
  into a **dev set** that should improve and a **regression set** that must always pass. Calibration
  was added to measure whether each judge can be trusted before it gates a change.

## Tech stack

Python · LangGraph · LangSmith · DeepEval (G-Eval) · MCP (FastMCP) · Google Gemini (3.5 Flash-Lite,
vision, Search grounding) · OpenAI GPT judge · PaddleOCR-VL · sentence-transformers (embeddings,
cross-encoder) · BM25 · yfinance · SQLite · pytest · openpyxl / python-docx reports

Each folder's README explains how to run it. Start with
[orchestrator/README.md](orchestrator/README.md) for the workflow and
[evals/README.md](evals/README.md) for the evaluation pipeline.
