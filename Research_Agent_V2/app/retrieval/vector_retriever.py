"""Semantic half of SUPPLEMENTARY concept search -- a local bi-encoder
embedding search over a ticker's OKF bundle's concepts, scored against each
concept's TAGS ONLY (same corpus definition as bm25_retriever.py). Runs
locally via sentence_transformers, no API calls.

Ported from OKF Wiki Builder V3.0.8's retrieval/vector_retriever.py.
"""

from sentence_transformers import SentenceTransformer

from app.config import EMBEDDING_MODEL
from app.questions import Question
from app.retrieval.bundle import IndexedConcept

_model: SentenceTransformer | None = None


def _get_model() -> SentenceTransformer:
    global _model
    if _model is None:
        print(f"[vector_retriever] loading embedding model: {EMBEDDING_MODEL}")
        try:
            _model = SentenceTransformer(EMBEDDING_MODEL)
        except (RuntimeError, OSError) as e:
            print(f"[vector_retriever] falling back to CPU: {e}")
            _model = SentenceTransformer(EMBEDDING_MODEL, device="cpu")
    return _model


class VectorRetriever:
    """Embeds every concept's tags once; rank() embeds a question and
    returns concepts sorted by cosine similarity, highest first."""

    def __init__(self, concepts: list[IndexedConcept]):
        self.concepts = concepts
        self._embeddings = None
        if concepts:
            model = _get_model()
            tag_texts = [" ".join(c.tags) for c in concepts]
            self._embeddings = model.encode(tag_texts, normalize_embeddings=True)

    def build_query(self, question: Question) -> str:
        return question.text + " " + " ".join(question.keywords)

    def rank(self, question: Question, top_k: int, exclude_paths: set[str] | None = None) -> list[IndexedConcept]:
        if self._embeddings is None:
            return []
        model = _get_model()
        query_vec = model.encode([self.build_query(question)], normalize_embeddings=True)[0]
        sims = self._embeddings @ query_vec

        exclude_paths = exclude_paths or set()
        indices = [i for i in range(len(self.concepts)) if self.concepts[i].path not in exclude_paths]
        ranked = sorted(indices, key=lambda i: sims[i], reverse=True)
        return [self.concepts[i] for i in ranked[:top_k]]
