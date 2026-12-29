"""Lexical half of SUPPLEMENTARY concept search for a question -- evidence
beyond the one concept qa_pipeline.py already guarantees via the question's
own checklist header. BM25 search over a ticker's OKF bundle's concepts,
scored against each concept's TAGS ONLY (not full body text -- tags are
concise/high-signal, whole-body scoring lets incidental word overlap
inflate an otherwise-irrelevant concept's score).

Ported from OKF Wiki Builder V3.0.8's retrieval/bm25_retriever.py.
"""

import re

from rank_bm25 import BM25Okapi

from app.questions import Question
from app.retrieval.bundle import IndexedConcept

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _concept_document(c: IndexedConcept) -> str:
    return " ".join(c.tags)


class BM25Retriever:
    """Builds one BM25 index over a bundle's concepts' tags; rank() scores a
    question against it and returns the top-k concepts, highest first."""

    def __init__(self, concepts: list[IndexedConcept]):
        self.concepts = concepts
        tokenized_docs = [_tokenize(_concept_document(c)) for c in concepts]
        self._bm25 = BM25Okapi(tokenized_docs) if tokenized_docs else None

    def build_query(self, question: Question) -> str:
        return question.text + " " + " ".join(question.keywords)

    def rank(self, question: Question, top_k: int, exclude_paths: set[str] | None = None) -> list[IndexedConcept]:
        if self._bm25 is None:
            return []
        query_tokens = _tokenize(self.build_query(question))
        if not query_tokens:
            return []
        scores = self._bm25.get_scores(query_tokens)
        exclude_paths = exclude_paths or set()
        indices = [i for i in range(len(self.concepts)) if self.concepts[i].path not in exclude_paths]
        ranked = sorted(indices, key=lambda i: scores[i], reverse=True)
        return [self.concepts[i] for i in ranked[:top_k] if scores[i] > 0]
