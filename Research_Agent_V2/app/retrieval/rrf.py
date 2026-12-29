"""Reciprocal Rank Fusion -- merges two independently-ranked concept lists
(tag-BM25 keyword search, tag-embedding vector search) into one fused
ranking.

Ported from OKF Wiki Builder V3.0.8's retrieval/rrf.py.
"""

from app.retrieval.bundle import IndexedConcept


def reciprocal_rank_fusion(
    vector_results: list[IndexedConcept],
    bm25_results: list[IndexedConcept],
    rrf_k: int = 60,
    vector_weight: float = 1.0,
    bm25_weight: float = 1.0,
) -> list[tuple[IndexedConcept, float, str]]:
    """
    For each concept in union(vector_results, bm25_results):
        score = vector_weight / (rrf_k + rank_vector) + bm25_weight / (rrf_k + rank_bm25)
    A concept missing from one list contributes 0 from that list.

    Returns every fused concept sorted by score descending, as
    (concept, score, matched_by) triples. Callers apply their own
    threshold/top-k cutoff.
    """
    scores: dict[str, float] = {}
    matched_by: dict[str, set[str]] = {}
    by_path: dict[str, IndexedConcept] = {}

    for rank, c in enumerate(vector_results, start=1):
        scores[c.path] = scores.get(c.path, 0.0) + vector_weight / (rrf_k + rank)
        matched_by.setdefault(c.path, set()).add("vector")
        by_path[c.path] = c

    for rank, c in enumerate(bm25_results, start=1):
        scores[c.path] = scores.get(c.path, 0.0) + bm25_weight / (rrf_k + rank)
        matched_by.setdefault(c.path, set()).add("bm25")
        by_path[c.path] = c

    ranked_paths = sorted(scores.keys(), key=lambda p: scores[p], reverse=True)
    return [(by_path[p], scores[p], "+".join(sorted(matched_by[p]))) for p in ranked_paths]
