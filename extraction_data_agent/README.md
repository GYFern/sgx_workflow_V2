# Extraction Data Agent

Takes the top-ranked companies from search_agent's newest
`output/<run>/flagged.csv`, finds each one's latest annual report online, and
saves it where Research_Agent_V3's ingestion reads documents:

```
Data_Reports_for Agents/<folder>/<folder>_<FY>_AR.pdf
```

Companies already in `Research_Agent_V3/companies.csv` are skipped, so the
top 5 are the top 5 *new* names.

## Run

From `extraction_data_agent/`, with the shared environment active (`..\..\.venv_invest\Scripts\Activate.ps1`; it lives in `Investment_Workflow\`):

```
python -m app.main                       # top 5 from the newest search_agent run
python -m app.main --only C09.SI,5E2.SI  # just these tickers (they need not be flagged; names come from Yahoo)
```

`GOOGLE_API_KEY` is read from `../Research_Agent_V3/.env`. Copy `.env.example`
to `.env` to change the model, `TOP_N`, or the paths.

Each run writes `output/<YYYY-MM-DD_HHMMSS>/`:

- `report.md`: one row per company, with its status, fiscal year, page count and where the report was saved
- `manifest.csv`: the same, plus the source URL and Gemini tokens used
- `companies_to_add.csv`: rows in `companies.csv` format. Paste them into
  `Research_Agent_V3/companies.csv` when you want V3 to build their bundles.
  This agent never edits that file itself.

**Example:** [examples/2026-12-18_154621/report.md](examples/2026-12-18_154621/report.md)
(with its [manifest.csv](examples/2026-12-18_154621/manifest.csv)), the run that found
Mapletree Pan Asia Commercial Trust's FY2025 annual report on SGX, plus the
[downloaded PDF](<../Data_Reports_for Agents/Mapletree Pan Asia Commercial Trust/Mapletree Pan Asia Commercial Trust_2025_AR.pdf>)
(200 pages). The run folder is a snapshot of `output/2026-12-18_154621/`, with the
manifest's `saved_to` shortened to the repo-relative path in place of the local one. That
PDF is the only annual report in git; the rest of `Data_Reports_for Agents/` stays ignored.

## How it finds a report

Gemini (`gemini-3.5-flash-lite`) runs with two built-in tools: **Google
Search grounding** and **URL context**, which lets it open the pages it finds.
Gemini can't download files, and in testing every PDF URL it *wrote* was
invented and returned 404. So the agent only uses the URLs Google actually
returned:

1. **Search.** Gemini searches for the company's latest annual report.
   The prompt includes the company's website from Yahoo, so the search stays on
   the right company.
2. **Follow the sources.** The agent opens each source Google returned (an
   investor-relations page, an SGX announcement, a listedcompany.com archive).
   A source that is itself a PDF becomes a candidate. For HTML pages, the PDF
   links on the page become candidates.
3. **Rank.** Candidates are scored by their link text and filename: "Annual
   Report" and `_AR` count for, while sustainability reports, circulars,
   letters and notices count against. They are then ordered by the year in the
   link.
4. **Download and verify** up to 4 candidates. A file is kept only if:
   - it is a real PDF of at least 40 pages;
   - a distinctive word from the company name appears on its first pages;
   - "annual report" (or "AR 2025") appears there too, **or** the link's
     filename or text says "annual report". Some covers carry the title only
     as an image: Thai Bev's and Suntec REIT's 2025 reports have no
     "annual report" in their text and were wrongly rejected before. A file
     accepted on the link's name is noted in the manifest ("trusted the
     link").

   The fiscal year comes from the document ("Annual Report 2025", "FY2025",
   "year ended 31 December 2025", "AR 2025"), or else from the link, not from
   Gemini's answer. When two files
   cover the same year, the longer one wins.
5. **SGX fallback.** If round 1 doesn't find last year's report, a second
   round searches SGX's announcement archive (links.sgx.com), where every
   SGX-listed company files its annual report.

## Known gaps

- **Sites that load their links with JavaScript.** The agent reads a page's
  raw HTML, so it misses links added by JavaScript. Jardine Matheson Southeast
  Asia (C07) failed for this reason, and also because the search kept landing
  on its parent, Jardine Matheson. Download such reports by hand.
- **Image-only PDFs** have no text to check. They are accepted on the
  strength of the link's name, and the manifest notes this. Likewise, a PDF
  whose text never says "annual report" passes only on its link's name, so a
  mislabelled link to another document from the same company would get
  through.
- **Cost.** A company uses about 300–20,000 Gemini tokens. URL context counts
  the pages Gemini reads as input. Google Search grounding is billed per
  grounded request once you're past the free tier's daily allowance, so
  check Google's current Gemini API pricing.

## Tracing

When `LANGSMITH_API_KEY` is set (in `sgx_workflow_V2/.env` or Windows), every run
is traced to LangSmith (project `sgx-workflow-v2`): each Gemini call, and one
evaluation unit per item, `extraction.company`: each company's report search (status, fiscal year, source URL), with the Google-Search-grounded Gemini calls inside it. Run from the orchestrator, these runs nest
under the workflow's trace. The eval loop checks that a report was found and that its fiscal year is the latest. See [../evals/README.md](../evals/README.md).

Tracing is wired in `app/tracing.py`, the same file in every agent; with no key
it does nothing and the agent runs as before.
