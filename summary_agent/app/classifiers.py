"""The two interchangeable chunk classifiers. Both take one concept's chunks
plus its header's questions and return one Label per chunk: the id of the
question the chunk best helps answer, or OTHERS_ID.

- "llm": Gemini reads a batch of chunks alongside the questions and picks a
  label (with a one-line reason) for each. Best at recognising "none of
  these", costs a few cheap API calls per ticker.
- "cross_encoder": local bge-reranker scores every (question, chunk) pair;
  the top-scoring question wins unless even that score is below
  CROSS_ENCODER_THRESHOLD, in which case the chunk goes to "others". Free
  and deterministic, but the threshold is a guess until tuned.
"""

import dataclasses

from pydantic import BaseModel

from app.chunks import Chunk
from app.config import (
    CLASSIFIER_MODEL, CROSS_ENCODER_MODEL, CROSS_ENCODER_THRESHOLD, LLM_BATCH_SIZE, OTHERS_ID,
)
from app.llm import generate_structured
from app.questions import Question

METHODS = ("llm", "cross_encoder")


@dataclasses.dataclass
class Label:
    chunk_index: int
    question_id: str
    score: float | None = None  # cross_encoder: best question's relevance (0..1)
    reason: str = ""            # llm: why this question
    # cross_encoder: the top-scoring question even when the threshold sent
    # the chunk to "others" -- lets comparison.md replay other thresholds.
    best_question_id: str | None = None


# ---------------------------------------------------------------- llm

_SYSTEM_PROMPT = f"""
You are organising evidence from a company's annual report for a
due-diligence checklist. You are given ONE checklist header, the questions
under it (each with an id), and a numbered list of text chunks that were
filed under that header.

For EACH chunk, choose the ONE question id whose answer the chunk most
directly helps provide -- i.e. a reader answering that question would want
this chunk in front of them. Judge by the chunk's actual content, not by
shared words. If the chunk would not help answer ANY of the listed
questions, label it "{OTHERS_ID}".

Return exactly one label per chunk, using the chunk's number as
chunk_index and only the ids shown (or "{OTHERS_ID}"). Give a short reason
(under 20 words) for each.
""".strip()


class _LabelOut(BaseModel):
    chunk_index: int
    question_id: str
    reason: str


class _LabelsOut(BaseModel):
    labels: list[_LabelOut]


def _call_gemini(user_content: str, report: str, batch_label: str) -> _LabelsOut:
    """One Gemini classification call for a batch (`batch_label` names it in the token log).
    Paid. Returns the model's labels.
    """
    return generate_structured(
        CLASSIFIER_MODEL, _SYSTEM_PROMPT, user_content, _LabelsOut,
        stage="Classifying Chunks", report=report, question=batch_label,
    )


def _questions_block(questions: list[Question]) -> str:
    """The questions (with keyword hints) and the Others option as a list for the prompt."""
    lines = []
    for q in questions:
        hint = f"  (keywords: {', '.join(q.keywords)})" if q.keywords else ""
        lines.append(f"- {q.id}: {q.text}{hint}")
    lines.append(f"- {OTHERS_ID}: none of the above")
    return "\n".join(lines)


def _chunks_block(chunks: list[Chunk]) -> str:
    """The chunks as numbered text blocks with document and page, for the prompt."""
    return "\n\n".join(
        f"[{c.index}] ({c.document or 'unknown document'}, page {c.page})\n{c.text}" for c in chunks
    )


def classify_llm(header: str, questions: list[Question], chunks: list[Chunk], report: str = "") -> list[Label]:
    """Label each chunk with the question it best answers (or Others) using Gemini, in
    batches of LLM_BATCH_SIZE. Paid. Returns one Label per chunk; invalid or missing labels
    become Others.
    """
    valid_ids = {q.id for q in questions} | {OTHERS_ID}
    by_index: dict[int, Label] = {}

    for start in range(0, len(chunks), LLM_BATCH_SIZE):
        batch = chunks[start:start + LLM_BATCH_SIZE]
        wanted = {c.index for c in batch}
        user_content = (
            f"--- HEADER ---\n{header}\n\n"
            f"--- QUESTIONS ---\n{_questions_block(questions)}\n\n"
            f"--- CHUNKS ({len(batch)}) ---\n\n{_chunks_block(batch)}"
        )
        batch_label = f"{header} (chunks {batch[0].index}-{batch[-1].index})"
        print(f"    [llm] classifying chunks {batch[0].index}-{batch[-1].index}...")
        for out in _call_gemini(user_content, report, batch_label).labels:
            if out.chunk_index not in wanted or out.chunk_index in by_index:
                continue  # out-of-batch or duplicate index -- ignore
            qid = out.question_id if out.question_id in valid_ids else OTHERS_ID
            reason = out.reason if qid == out.question_id else f"(model gave unknown id {out.question_id!r}) {out.reason}"
            by_index[out.chunk_index] = Label(out.chunk_index, qid, reason=reason)

    # A chunk the model skipped is never silently dropped.
    for c in chunks:
        by_index.setdefault(c.index, Label(c.index, OTHERS_ID, reason="(model returned no label for this chunk)"))
    return [by_index[c.index] for c in chunks]


# ------------------------------------------------------- cross_encoder

_cross_encoder = None


def _get_cross_encoder():
    """The local cross-encoder model, loaded on first use (on CPU if the GPU fails)."""
    global _cross_encoder
    if _cross_encoder is None:
        from sentence_transformers import CrossEncoder
        print(f"    [cross_encoder] loading {CROSS_ENCODER_MODEL}")
        try:
            _cross_encoder = CrossEncoder(CROSS_ENCODER_MODEL)
        except (RuntimeError, OSError) as e:
            print(f"    [cross_encoder] falling back to CPU: {e}")
            _cross_encoder = CrossEncoder(CROSS_ENCODER_MODEL, device="cpu")
    return _cross_encoder


def classify_cross_encoder(header: str, questions: list[Question], chunks: list[Chunk]) -> list[Label]:
    """Label each chunk with its highest-scoring question from the local cross-encoder, or
    Others if no score reaches CROSS_ENCODER_THRESHOLD. Free. Returns one Label per chunk.
    """
    if not chunks or not questions:
        return [Label(c.index, OTHERS_ID) for c in chunks]

    pairs = [[q.text, c.text] for c in chunks for q in questions]
    scores = _get_cross_encoder().predict(pairs)

    labels = []
    n = len(questions)
    for i, c in enumerate(chunks):
        row = scores[i * n:(i + 1) * n]
        best = max(range(n), key=lambda j: row[j])
        best_score = float(row[best])
        qid = questions[best].id if best_score >= CROSS_ENCODER_THRESHOLD else OTHERS_ID
        labels.append(Label(c.index, qid, score=best_score, best_question_id=questions[best].id))
    return labels


def classify(method: str, header: str, questions: list[Question], chunks: list[Chunk], report: str = "") -> list[Label]:
    """Classify `chunks` with `method` ("llm" or "cross_encoder"); returns one Label per chunk."""
    if method == "llm":
        return classify_llm(header, questions, chunks, report)
    if method == "cross_encoder":
        return classify_cross_encoder(header, questions, chunks)
    raise ValueError(f"Unknown method {method!r} (expected one of {METHODS})")
