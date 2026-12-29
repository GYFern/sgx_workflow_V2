"""MCP server exposing the OKF QA pipeline (app/retrieval/qa_pipeline.py)
over a ticker's ingested annual report bundle (see ingestion/ for how that
bundle is built: OCR -> image description -> LLM concept extraction).

This is a thin wrapper -- the fixed batch pipeline (app/research_report.py)
calls app/retrieval/qa_pipeline.py directly, same as Investment_Workflow's
yfinance_server/quant_report.py relationship. This MCP wrapper exists for
future reuse by an interactive/agentic mode, per the architecture sketched
in Investment_Workflow/README.md.

Run standalone for debugging:
    python mcp_servers/rag_server.py
"""

from mcp.server.fastmcp import FastMCP

from app.questions import Question
from app.retrieval.qa_pipeline import answer_question

mcp = FastMCP("rag")


@mcp.tool()
def answer_from_bundle(ticker: str, company_name: str, question: str, checklist_header: str) -> str:
    """Answer a qualitative due-diligence question about a company from its
    ingested annual report bundle, via the OKF QA pipeline (guaranteed
    checklist-header concept + hybrid-search supplementary concepts, split
    into passages, cross-encoder reranked, then answered with citations).

    Args:
        ticker: Stock ticker, e.g. "D05.SI".
        company_name: Company name, used in the answer-generation prompt.
        question: The literal question to answer.
        checklist_header: The checklist heading this question belongs to
            (e.g. "Management Record & Profile", "Competitive Advantage")
            -- must match one of app.headers.HEADER_TITLES, since that's
            what deterministically looks up the "guaranteed" concept.

    Returns "INSUFFICIENT_CONTEXT" if the ingested bundle doesn't contain
    enough information to answer -- callers should fall back to a web
    search in that case, same as the batch pipeline does.
    """
    q = Question(id="adhoc", text=question, header=checklist_header)
    result = answer_question(ticker, company_name, q)
    return result.answer


if __name__ == "__main__":
    mcp.run()
