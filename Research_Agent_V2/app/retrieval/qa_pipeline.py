"""Per-question retrieval + answer generation against one ticker's OKF
bundle: the question's own checklist header is always included
(deterministic lookup by title -- "guaranteed"), hybrid BM25+embedding
search over the ticker's OTHER concepts supplies any supplementary
context, then everything shortlisted is split into page-level passages and
reranked together before answer generation.

Adapted from OKF Wiki Builder V3.0.8's retrieval/qa_pipeline.py -- the
canonical-concept lookup is by title directly here (via a bundle's
concepts_by_title) rather than recomputing a slugified path, since every
header is unique and this avoids the two projects' path-slugging logic
needing to stay in lockstep.
"""

import dataclasses
import functools

from app.config import BM25_TOP_K, BUNDLE_DIR, RERANK_TOP_K, RRF_K, RRF_THRESHOLD, VECTOR_TOP_K
from app.questions import Question
from app.retrieval.answer_generator import generate_answer
from app.retrieval.bm25_retriever import BM25Retriever
from app.retrieval.bundle import BundleContent, has_bundle, load_bundle
from app.retrieval.passages import split_concepts
from app.retrieval.reranker import rerank
from app.retrieval.rrf import reciprocal_rank_fusion
from app.retrieval.vector_retriever import VectorRetriever


@dataclasses.dataclass
class QaResult:
    answer: str
    citations: list[dict]
    guaranteed_concept_path: str | None
    supplementary_paths: list[str]


class TickerIndex:
    """Loaded bundle + hybrid retrievers for one ticker, built once and
    reused across all of that ticker's questions."""

    def __init__(self, ticker: str):
        self.ticker = ticker.upper()
        self.bundle: BundleContent = load_bundle(BUNDLE_DIR / self.ticker)
        self.concepts_by_path = {c.path: c for c in self.bundle.concepts}
        self.concepts_by_title = {c.title: c for c in self.bundle.concepts}
        self.bm25 = BM25Retriever(self.bundle.concepts)
        self.vector = VectorRetriever(self.bundle.concepts)

    def answer(self, company_name: str, question: Question) -> QaResult:
        canonical = self.concepts_by_title.get(question.header)
        guaranteed = [canonical] if canonical else []
        exclude = {canonical.path} if canonical else set()

        bm25_ranked = self.bm25.rank(question, BM25_TOP_K, exclude_paths=exclude)
        vector_ranked = self.vector.rank(question, VECTOR_TOP_K, exclude_paths=exclude)
        fused = reciprocal_rank_fusion(vector_ranked, bm25_ranked, rrf_k=RRF_K)
        supplementary = [c for c, score, _ in fused if score >= RRF_THRESHOLD]

        candidates = guaranteed + supplementary
        passages = split_concepts(candidates)
        scored = rerank(question.text, passages)
        top = [p for p, _ in scored[:RERANK_TOP_K]]

        result = generate_answer(self.ticker, company_name, top, question)
        return QaResult(
            answer=result["answer"],
            citations=result["citations"],
            guaranteed_concept_path=canonical.path if canonical else None,
            supplementary_paths=[c.path for c in supplementary],
        )


@functools.lru_cache(maxsize=8)
def _get_index(ticker: str) -> TickerIndex:
    return TickerIndex(ticker)


def answer_question(ticker: str, company_name: str, question: Question) -> QaResult:
    """Answer one question against `ticker`'s ingested bundle. Raises
    FileNotFoundError if the ticker hasn't been ingested yet."""
    if not has_bundle(ticker, BUNDLE_DIR):
        raise FileNotFoundError(
            f"No OKF bundle found for {ticker} under {BUNDLE_DIR} -- run the ingestion "
            f"pipeline first (see ingestion/fetch_and_ingest_batch.py)."
        )
    return _get_index(ticker.upper()).answer(company_name, question)
