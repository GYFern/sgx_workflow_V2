"""Decides whether a yfinance or RAG answer is poor enough to trigger the
SearXNG web-search fallback -- the one place this agent exercises autonomy
(per the user's spec: questions are otherwise hardcoded to a fixed source).
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel

from app.config import ANSWER_MODEL
from app.llm_client import generate_structured
from app.retrieval.answer_generator import INSUFFICIENT_CONTEXT_MARKER
from app.web_extract import fetch_page_text
from mcp_servers.searxng_server import parse_results, web_search

# How many of the top search results to actually fetch and read in full --
# capped since each one is a real HTTP request (and a slow/blocked one), not
# free, and question answering shouldn't hang on the search engine's whole
# result page. Results beyond this still contribute their search snippet.
_MAX_SOURCES_TO_FETCH = 3


def is_quant_result_poor(report_text: str) -> bool:
    """True if get_quantitative_indicators() came back empty/erroring --
    see mcp_servers/yfinance_server.py, which returns a "No ... found"
    string instead of the "# Quantitative indicators for ..." markdown on
    failure."""
    return not report_text.startswith("# Quantitative indicators for")


def is_rag_answer_poor(answer_text: str, citations: list[dict]) -> bool:
    """True if the QA pipeline's answer was the deterministic
    INSUFFICIENT_CONTEXT marker, or came back with no supporting citations
    (an answer with nothing to point at isn't trustworthy either)."""
    return answer_text == INSUFFICIENT_CONTEXT_MARKER or not citations


_FALLBACK_SYSTEM_PROMPT = """\
You are an investment research assistant. Answer the given question using \
only the web search results below. If the results don't answer the \
question either, set "answer" to state that plainly -- never fabricate an \
answer.

For every source a figure or claim in your answer actually came from, add \
a citation with that source's exact "title" and "url" as given below -- \
copy them verbatim, never invent or guess a URL. Cite only sources you \
actually used, not every source given to you.
"""


class _WebCitation(BaseModel):
    title: str
    url: str


class _WebAnswerOut(BaseModel):
    answer: str
    citations: list[_WebCitation]


def _build_context(results_text: str) -> tuple[str, set[str]]:
    """Builds the fallback prompt's source context: for the top few search
    results, the actual page's extracted text where it could be fetched,
    falling back to SearXNG's own snippet for the rest (or where fetching
    failed -- blocked, timed out, not HTML/PDF). Also returns every URL
    actually offered, so a returned citation can be checked against it
    rather than trusted blindly -- see websearch_fallback_answer."""
    results = parse_results(results_text)
    to_fetch, rest = results[:_MAX_SOURCES_TO_FETCH], results[_MAX_SOURCES_TO_FETCH:]

    with ThreadPoolExecutor(max_workers=max(1, len(to_fetch))) as ex:
        fetched = list(ex.map(lambda r: fetch_page_text(r[1]), to_fetch))

    blocks, urls = [], set()
    for (title, url, snippet), page_text in zip(to_fetch, fetched):
        blocks.append(f"Source: {title}\nURL: {url}\n{page_text or snippet}")
        urls.add(url)
    for title, url, snippet in rest:
        blocks.append(f"Source: {title}\nURL: {url}\n{snippet}")
        urls.add(url)

    return "\n\n---\n\n".join(blocks), urls


def websearch_fallback_answer(ticker: str, company_name: str, question_text: str, instructions: str | None = None) -> dict:
    """Runs a SearXNG web search for the question, fetches the top few
    results' actual pages (falling back to the search snippet for the rest
    or on a failed fetch), and has Gemini answer from that with real source
    citations. Used for both quant gaps and poor RAG answers.

    Returns {answer, citations: [{title, url}, ...]} -- mirrors
    answer_generator.generate_answer's shape so both answer paths render
    the same way in app/research_report.py. A citation is dropped if its
    URL doesn't match one of the sources actually given to the model,
    guarding against a hallucinated link; on any failure, falls back to
    INSUFFICIENT_CONTEXT with no citations rather than raising.

    `instructions` (a question's answer-format guidance, see app/questions.py)
    goes to the answering prompt only, never into the search query."""
    query = f"{company_name} ({ticker}) {question_text}"
    results_text = asyncio.run(web_search(query))
    context, offered_urls = _build_context(results_text)

    try:
        response = generate_structured(
            model=ANSWER_MODEL,
            system_prompt=_FALLBACK_SYSTEM_PROMPT,
            user_content=(
                f"Question: {question_text}\n\n"
                + (f"Answer instructions: {instructions}\n\n" if instructions else "")
                + f"Web search results:\n{context}"
            ),
            schema=_WebAnswerOut,
            temperature=0,
            stage="Answering Question",
            report=f"{ticker} - {company_name}",
            question=question_text,
            method="Web Search",
        )
        parsed = response.parsed
        if not isinstance(parsed, _WebAnswerOut):
            raise ValueError("response.parsed was not a _WebAnswerOut")
    except Exception as e:
        print(f"  [quality_gate] web-search fallback failed: {e}")
        return {"answer": INSUFFICIENT_CONTEXT_MARKER, "citations": []}

    citations = [{"title": c.title, "url": c.url} for c in parsed.citations if c.url in offered_urls]
    return {"answer": parsed.answer, "citations": citations}
