"""Renders one question's reranked passage subset into the prompt text for
answer_generator.py -- only the top-ranked passages for that question, not
the whole bundle and not even the whole text of their source concepts.

Adapted from OKF Wiki Builder V3.0.8's retrieval/context_builder.py
(dropped tiktoken token-counting and the GRI field, neither used here).
"""

from app.questions import Question
from app.retrieval.passages import Passage


def build_passages_block(passages: list[Passage]) -> str:
    """Render the reranked passages as a numbered list:
    [n] type: title (path, DocName, page N)\n\ntext -- the source document
    name is included alongside the page so the model can (and the system
    prompt requires it to) ground each citation in a real source."""
    lines = []
    for i, p in enumerate(passages, start=1):
        loc_bits = [b for b in (p.document, f"page {p.page_number}" if p.page_number is not None else None) if b]
        loc_label = f", {', '.join(loc_bits)}" if loc_bits else ""
        lines.append(f"[{i}] {p.concept_type or 'Concept'}: {p.concept_title}  (path: {p.concept_path}{loc_label})")
        lines.append("")
        lines.append(p.text)
        lines.append("")
    return "\n".join(lines)


def build_user_content(ticker: str, company_name: str, passages: list[Passage], question: Question) -> str:
    suffix = f"  (keywords: {', '.join(question.keywords)})" if question.keywords else ""
    instructions = f"\n--- ANSWER INSTRUCTIONS ---\n\n{question.instructions}\n" if question.instructions else ""
    return (
        f"COMPANY: {company_name} ({ticker})\n\n"
        f"--- RETRIEVED PASSAGES ({len(passages)}) ---\n\n"
        f"{build_passages_block(passages)}\n"
        f"--- QUESTION ---\n\n{question.text}{suffix}\n"
        f"{instructions}"
    )
