"""Answers ONE due-diligence question against its reranked passage subset --
no batch, no whole-bundle or whole-concept context. Uses the same native
google.genai JSON-mode pattern as ingestion/build_bundle.py.

Adapted from OKF Wiki Builder V3.0.8's retrieval/answer_generator.py: the
ESG-specific Yes/No/Unclear + value schema is replaced with a free-text
answer + a deterministic INSUFFICIENT_CONTEXT marker (app/quality_gate.py's
web-search-fallback trigger), and skills.md framework guidance is injected
for the competitive-advantage question (question.skill_file, see
questions.yaml).
"""

from pydantic import BaseModel

from app.config import ANSWER_MODEL, QA_MAX_OUTPUT_TOKENS, REPO_ROOT
from app.llm_client import generate_structured
from app.questions import Question
from app.retrieval.context_builder import build_user_content
from app.retrieval.passages import Passage

INSUFFICIENT_CONTEXT_MARKER = "INSUFFICIENT_CONTEXT"

_SYSTEM_PROMPT = f"""
You are an investment research analyst answering ONE due-diligence question
about a company, using ONLY the passages retrieved below from that
company's annual report(s) (plus any framework guidance provided). Do not
use outside knowledge and do not infer beyond what the passages state.
These passages were retrieved by hybrid search and reranked for relevance,
and may still not all be relevant -- ignore any that don't actually bear on
the question.

If the passages clearly contain enough information to answer the question,
answer it directly and concisely, synthesizing across every relevant
passage (not just the first one) -- name concrete figures, names, dates,
and mechanisms rather than a vague restatement of the question.

If the passages do NOT contain enough information to answer, set "answer"
to exactly "{INSUFFICIENT_CONTEXT_MARKER}" and leave "citations" empty --
never fabricate an answer.

If ANSWER INSTRUCTIONS follow the question, apply them to the format and
scope of your answer. Where they ask for related information when specific
details are missing, and the passages do contain such related information,
answer with it (saying plainly that the specific details weren't found)
instead of returning "{INSUFFICIENT_CONTEXT_MARKER}" -- still citing only
what the passages actually state.

Every citation's "quote" must be a short (<40 word) verbatim substring of
the passage it cites -- never paraphrase inside a quote. Cite the
passage_index number of the passage(s) you quoted from. Cite only passages
that directly support the answer, not every passage retrieved.
""".strip()


class _Citation(BaseModel):
    passage_index: int
    quote: str


class _AnswerOut(BaseModel):
    answer: str
    citations: list[_Citation]


def generate_answer(ticker: str, company_name: str, passages: list[Passage], question: Question) -> dict:
    """Answer `question` against `passages` (its reranked subset). Returns
    {answer, citations: [{concept_path, concept_title, quote, page, document}, ...]}.

    If passages is empty, or the call fails, returns INSUFFICIENT_CONTEXT
    with no citations rather than raising -- app/quality_gate.py treats
    that as the trigger for the web-search fallback."""
    if not passages:
        return {"answer": INSUFFICIENT_CONTEXT_MARKER, "citations": []}

    extra_framing = ""
    if question.skill_file:
        extra_framing = (REPO_ROOT / question.skill_file).read_text(encoding="utf-8")
    system_prompt = _SYSTEM_PROMPT
    if extra_framing:
        system_prompt += f"\n\nFramework guidance for this question:\n{extra_framing}"

    user_content = build_user_content(ticker, company_name, passages, question)

    try:
        response = generate_structured(
            model=ANSWER_MODEL,
            system_prompt=system_prompt,
            user_content=user_content,
            schema=_AnswerOut,
            temperature=0,
            max_tokens=QA_MAX_OUTPUT_TOKENS,
            stage="Answering Question",
            report=f"{ticker} - {company_name}",
            question=question.text,
            method="RAG",
        )
        parsed = response.parsed
        if not isinstance(parsed, _AnswerOut):
            raise ValueError("response.parsed was not an _AnswerOut")
    except Exception as e:
        print(f"  [answer_generator] failed: {e}")
        return {"answer": INSUFFICIENT_CONTEXT_MARKER, "citations": []}

    citations = []
    for cit in parsed.citations:
        idx = cit.passage_index
        if isinstance(idx, int) and 1 <= idx <= len(passages):
            p = passages[idx - 1]
            citations.append({"concept_path": p.concept_path, "concept_title": p.concept_title,
                               "quote": cit.quote, "page": p.page_number, "document": p.document})

    return {"answer": parsed.answer, "citations": citations}
