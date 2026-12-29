"""Cross-encoder reranking of the page-level passages split from the
guaranteed + supplementary concept candidates. Runs locally (CPU/GPU), so
unlike an LLM-based reranker this costs no API calls.

Ported from OKF Wiki Builder V3.0.8's retrieval/reranker.py.
"""

from sentence_transformers import CrossEncoder

from app.config import CROSS_ENCODER_MODEL, RERANK_TOP_K
from app.retrieval.passages import Passage

_cross_encoder: CrossEncoder | None = None


def _get_cross_encoder() -> CrossEncoder:
    global _cross_encoder
    if _cross_encoder is None:
        print(f"[reranker] loading cross-encoder model: {CROSS_ENCODER_MODEL}")
        try:
            _cross_encoder = CrossEncoder(CROSS_ENCODER_MODEL)
        except (RuntimeError, OSError) as e:
            print(f"[reranker] falling back to CPU: {e}")
            _cross_encoder = CrossEncoder(CROSS_ENCODER_MODEL, device="cpu")
    return _cross_encoder


def rerank(question: str, passages: list[Passage]) -> list[tuple[Passage, float]]:
    """Score every passage's relevance to `question` and return them sorted
    by score descending, as (Passage, score) pairs -- the FULL sorted list;
    callers slice the top RERANK_TOP_K themselves."""
    if not passages:
        return []

    cross_encoder = _get_cross_encoder()
    pairs = [[question, p.text] for p in passages]
    scores = cross_encoder.predict(pairs)

    scored = sorted(zip(passages, scores), key=lambda pair: pair[1], reverse=True)
    print(f"[reranker] reranked {len(passages)} passage(s) -> top {min(RERANK_TOP_K, len(passages))}")
    return [(p, float(s)) for p, s in scored]
