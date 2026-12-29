"""Single source of truth for the checklist-header watchlist -- this
project's equivalent of OKF Wiki Builder's strategies.py (which held the
CDP-reduction-strategy watchlist). Every checklist header from
questions.yaml becomes a "watchlist" OKF concept type/title pair: every
ingested annual report is checked against it, one concept file per header
is guaranteed to exist per ticker (see ingestion/build_bundle.py), and
every question under that header deterministically looks it up as its
"guaranteed" concept (see app/retrieval/qa_pipeline.py).

Derived from questions.yaml rather than hardcoded here, so extraction and
retrieval can never drift apart the way strategies.py's docstring warns
about.
"""

from app.questions import load_questions

WATCHLIST_TYPE = "Checklist Topic"

_QUESTIONS = load_questions()

HEADER_TITLES: list[str] = _QUESTIONS.headers()

PRIORITY_CONCEPTS: list[tuple[str, str]] = [(WATCHLIST_TYPE, title) for title in HEADER_TITLES]

# Each header's questions and (deduplicated) keywords -- shown to the
# ingestion LLM alongside the bare title (ingestion/build_bundle.py) so it
# knows what a header is meant to cover. A title alone is ambiguous: e.g. a
# financial-risk note isn't obviously "Understanding the business
# fundamentals" unless the extractor can see that header's key-risks question.
HEADER_SCOPES: dict[str, tuple[list[str], list[str]]] = {
    g.header: (
        [q.text for q in g.questions],
        list(dict.fromkeys(k for q in g.questions for k in q.keywords)),
    )
    for g in _QUESTIONS.groups
}
