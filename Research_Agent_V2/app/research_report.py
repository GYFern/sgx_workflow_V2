"""Fixed-pipeline research-report generator (mirrors Investment_Workflow's
app/quant_report.py: plain code, no agent tool-selection reasoning). For
each ticker: run the quantitative indicators via yfinance, then every
qualitative question via the OKF QA pipeline (app/retrieval/qa_pipeline.py)
-- falling back to a SearXNG web search when yfinance data is missing or a
QA answer is judged poor -- and write one combined markdown report. The
Insider Transactions header additionally gets a live Alpha Vantage
insider-trades table alongside its RAG-answered questions (see
_insider_transactions_alphavantage_section) -- US-listed tickers only, see
mcp_servers/alphavantage_server.py.

Usage:
    python -m app.main
"""

import datetime
import json
import pathlib
import sys

from app.companies import Company, read_companies
from app.dashboard import build_dashboard
from app.quality_gate import is_quant_result_poor, is_rag_answer_poor, websearch_fallback_answer
from app.questions import load_questions
from app.report_tracker import log_report_run
from app.retrieval.qa_pipeline import answer_question
from mcp_servers.alphavantage_server import get_insider_transactions
from mcp_servers.yfinance_server import get_quantitative_indicators, get_stock_info

# The one header whose RAG answers get a live-data section alongside them
# (see _insider_transactions_alphavantage_section) -- must match
# questions.yaml's header text exactly.
_INSIDER_TRANSACTIONS_HEADER = "Insider Transactions"


def _stock_info(ticker: str) -> dict:
    """get_stock_info()'s parsed dict, or {} on failure -- reused for the
    dashboard's valuation columns (app/dashboard.py). Company display name
    comes from companies.csv now (see Company), not this call."""
    try:
        return json.loads(get_stock_info(ticker))
    except Exception:
        return {}


def _web_source_label(citations: list[dict]) -> str:
    """Renders a web-search fallback answer's source citations as markdown
    links, e.g. "web search: [OCBC Annual Report 2025](https://...)" --
    falls back to the bare label when no citation survived
    websearch_fallback_answer's URL validation. Shared by both sections
    below so a fallback answer's source shows up the same way in either."""
    if not citations:
        return "web search"
    return "web search: " + "; ".join(f"[{c['title']}]({c['url']})" for c in citations)


def _citation_label(citation: dict) -> str:
    """Renders one OKF-bundle citation as "Title p.N (Document.pdf)" --
    stating both the page and the actual source document, per concept's
    own `sources` frontmatter (see ingestion/build_bundle.py's
    _merge_fragments), since a bundle can now be built from several
    documents at once."""
    label = citation["concept_title"]
    if citation["page"]:
        label += f" p.{citation['page']}"
    if citation.get("document"):
        label += f" ({citation['document']})"
    return label


def _insider_transactions_alphavantage_section(ticker: str) -> list[str]:
    """Extra lines appended under the Insider Transactions header, alongside
    (not instead of) its RAG-answered questions above -- live insider-trade
    data straight from Alpha Vantage, per company's request, rather than
    only what the ingested documents happen to mention. Isolated in its own
    try/except: unlike the RAG questions above, a failure here (missing API
    key, network error, rate limit) must not take down the rest of the
    qualitative section the way an uncaught exception anywhere in this
    function's caller's loop would (see generate_reports' per-ticker
    try/except, which only wraps the whole section, not each header)."""
    try:
        table = get_insider_transactions(ticker)
    except Exception as e:
        table = f"Alpha Vantage lookup failed: {e}"
    return [
        "**Recent insider transactions (Alpha Vantage)**", table,
        "_(source: [Alpha Vantage](https://www.alphavantage.co/documentation/#insider-transactions))_", "",
    ]


def _quant_section(ticker: str, company: str, years: int) -> str:
    report = get_quantitative_indicators(ticker, years=years)
    if is_quant_result_poor(report):
        fallback = websearch_fallback_answer(
            ticker, company,
            "current valuation ratios (P/E, P/B, dividend yield) and recent financial performance",
        )
        note = f"yfinance data unavailable -- answered via {_web_source_label(fallback['citations'])}"
        return f"# Quantitative indicators for {ticker}\n\n_({note})_\n\n{fallback['answer']}"

    source_label = f"[Yahoo Finance](https://finance.yahoo.com/quote/{ticker})"
    return f"{report}\n\n_(source: {source_label})_"


def _qualitative_section(ticker: str, company: str) -> tuple[str, dict[str, int]]:
    """Returns (markdown text, {"rag": n, "web_search": n}) -- the counts
    are a quick per-ticker data-quality signal for app/dashboard.py: how
    many of this ticker's qualitative answers came from the ingested
    bundle vs. needed the web-search fallback."""
    questions = load_questions()
    counts = {"rag": 0, "web_search": 0}

    lines = ["## Qualitative assessment", ""]
    for group in questions.groups:
        lines.append(f"### {group.header}")

        for q in group.questions:
            # Isolated per question: a RAG answer judged poor triggers the
            # SearXNG web-search fallback (websearch_fallback_answer), and
            # that fallback can itself fail (SearXNG unreachable, rate
            # limited, etc.) -- without this try/except, one such failure
            # anywhere in a ticker's ~20 questions used to wipe out every
            # other question's perfectly good answer too, since the
            # exception would propagate all the way up to generate_reports'
            # single per-ticker try/except and replace the WHOLE qualitative
            # section with one error line.
            try:
                result = answer_question(ticker, company, q)

                if is_rag_answer_poor(result.answer, result.citations):
                    fallback = websearch_fallback_answer(ticker, company, q.text, q.instructions)
                    answer_text = fallback["answer"]
                    source_label = _web_source_label(fallback["citations"])
                    counts["web_search"] += 1
                else:
                    answer_text = result.answer
                    cite_labels = [_citation_label(c) for c in result.citations]
                    source_label = "OKF bundle: " + "; ".join(cite_labels)
                    counts["rag"] += 1
            except Exception as e:
                answer_text = f"Error answering this question: {e}"
                source_label = "none -- see error above"

            lines += [f"**{q.text}**", answer_text, f"_(source: {source_label})_", ""]

        if group.header == _INSIDER_TRANSACTIONS_HEADER:
            lines += _insider_transactions_alphavantage_section(ticker)

    return "\n".join(lines), counts


def generate_reports(
    companies_file: pathlib.Path, years: int, out_dir: pathlib.Path,
    only: set[str] | None = None,
) -> None:
    """Runs the full quant + qualitative pipeline for every company in
    `companies_file` (companies.csv -- see app/companies.py) and writes one
    combined markdown report per ticker into `out_dir`. `only`, if given,
    restricts the run to that subset of tickers (e.g. the handful you've
    re-ingested since the last run), leaving `companies_file` itself
    untouched."""
    if not companies_file.exists():
        print(f"Companies file not found: {companies_file}")
        sys.exit(1)

    companies = read_companies(companies_file)
    if not companies:
        print(f"No companies found in {companies_file}")
        sys.exit(1)

    if only:
        unmatched = only - {c.ticker for c in companies}
        if unmatched:
            print(f"--only: no match in {companies_file.name} for: {', '.join(sorted(unmatched))}")
        companies = [c for c in companies if c.ticker in only]
        if not companies:
            print("No tickers left to process after applying --only.")
            sys.exit(1)

    out_dir.mkdir(parents=True, exist_ok=True)
    dashboard_rows = []
    batch_start = datetime.datetime.now()
    succeeded = failed = 0

    for company in companies:
        ticker, company_name = company.ticker, company.company_name
        print(f"Researching {ticker} ({company_name})...")
        info = _stock_info(ticker)
        ticker_ok = True

        try:
            quant = _quant_section(ticker, company_name, years)
        except Exception as e:
            quant = f"# Quantitative indicators for {ticker}\n\nError: {e}"
            ticker_ok = False

        try:
            qual, qual_counts = _qualitative_section(ticker, company_name)
        except Exception as e:
            qual, qual_counts = f"## Qualitative assessment\n\nError: {e}", {"rag": 0, "web_search": 0}
            ticker_ok = False

        if ticker_ok:
            succeeded += 1
        else:
            failed += 1

        # Captured now, after both sections are actually done, rather than
        # at the top of the loop -- reflects when this ticker's report was
        # really finished, not when its processing started (each ticker
        # can take a while given the number of Gemini calls involved).
        generated_at = datetime.datetime.now()
        # Time included so same-day reruns don't overwrite each other --
        # same stamp format as build_bundle.py's archived bundles.
        stamp = generated_at.strftime("%Y-%m-%d_%H%M%S")
        header = f"_Generated: {generated_at.strftime('%Y-%m-%d %H:%M:%S')}_"

        out_path = out_dir / f"{ticker}_{stamp}.md"
        out_path.write_text(f"{header}\n\n{quant}\n\n{qual}", encoding="utf-8")
        print(f"  -> {out_path}")

        dashboard_rows.append({
            "ticker": ticker, "company": company_name, "info": info,
            "rag_count": qual_counts["rag"], "web_search_count": qual_counts["web_search"],
            "report_path": out_path, "generated_at": generated_at,
        })

    dashboard_path = build_dashboard(dashboard_rows, out_dir / "dashboard.xlsx")
    print(f"Dashboard -> {dashboard_path}")

    log_report_run(
        batch_start, datetime.datetime.now(), str(companies_file), [c.ticker for c in companies],
        succeeded, failed,
    )
