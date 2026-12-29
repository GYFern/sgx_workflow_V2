"""Phase 5: the target functions -- thin wrappers that re-run one unit on a
test's frozen inputs with the agent's CURRENT code, prompt and model.

Each wrapper only rebuilds the unit's arguments and calls the agent's own
function; anything more would be tested along with the agent. They import
the agent's `app` package, so each runs in its own process with that agent's
folder first on sys.path (regress.py arranges this) -- two agents' `app`
packages can't share a process.
"""


def summary_answer(inputs: dict) -> dict:
    """Re-answer one question with summary_agent's current summarise_question() on the
    test's frozen chunks. Gemini call. Returns {"answer", "sources"}.
    """
    from app.questions import Question
    from app.summarise import summarise_question
    q = Question(id=inputs.get("question_id", ""), text=inputs["question"], keywords=[],
                 instructions=inputs.get("instructions") or None)
    rows = [{"document": c.get("document", ""), "page": c.get("page"), "link": c.get("link", ""), "text": c.get("text", "")}
            for c in inputs.get("chunks") or []]
    text, sources = summarise_question(inputs["company"], inputs["ticker"], q, rows)
    return {"answer": text, "sources": sources}


def analyst_call(inputs: dict) -> dict:
    """Re-run one analyst call (quant / management / business / verdict) with the current
    prompt and model on the test's frozen user content. Gemini call. Returns the call's
    structured output as a dict.
    """
    from app import analyse
    from app.config import ANALYST_MODEL
    from app.llm import CALL_KINDS, generate_structured
    kind = inputs["kind"]
    prompt, schema = {
        "quant": (analyse._QUANT_PROMPT, analyse._QuantOut),
        "management": (analyse._QUAL_PROMPT, analyse._QualOut),
        "business": (analyse._QUAL_PROMPT, analyse._QualOut),
        "verdict": (analyse._VERDICT_PROMPT, analyse._VerdictOut),
    }[kind]
    label = {v: k for k, v in CALL_KINDS.items()}[kind]
    out = generate_structured(ANALYST_MODEL, prompt, inputs["user_content"], schema,
                              stage="Eval regression", report=inputs.get("ticker", ""), question=label)
    return out.model_dump()


def v3_page(inputs: dict) -> dict:
    """Re-extract one page with V3's current extract_page() on the test's frozen page text.
    Gemini call. Returns {"concepts": [{type, title, description, body}, ...]}.
    """
    from ingestion.build_bundle import extract_page
    from ingestion.pdf_parser import PageContent
    concepts = extract_page(PageContent(page_number=inputs["page_number"], text=inputs["text"]),
                            report_name=inputs.get("report", ""), mode=inputs.get("mode") or "smart_watchlist_only",
                            source_uri=inputs.get("source_uri", ""), stage="Eval regression")
    return {"concepts": [{"type": c.type, "title": c.title, "description": c.description, "body": c.body}
                         for c in concepts]}


def v3_image(inputs: dict) -> dict:
    """Re-describe the image frozen in the test (inputs["image_b64"]) with
    V3's current vision prompt and model."""
    from ingestion.pdf_parser import _describe_image
    description = _describe_image(inputs["image_b64"], inputs.get("image_id", ""), inputs.get("report", ""),
                                  inputs.get("page_number"), inputs.get("source_uri", ""), inputs.get("pdf_hash", ""),
                                  stage="Eval regression")
    return {"description": description}


TARGETS = {"summary.answer": summary_answer, "analyst.call": analyst_call, "v3.page": v3_page,
           "v3.image": v3_image}
