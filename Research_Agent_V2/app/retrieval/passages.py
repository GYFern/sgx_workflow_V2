"""Splits a shortlisted concept's body into one passage per
"## From [DocName, page N]" section -- the unit reranker.py scores,
finer-grained than a whole concept. ingestion/build_bundle.py wraps every
concept in this header uniformly (single-page concepts included), so
splitting needs no special case. The document name is what lets a citation
built from this passage (app/retrieval/answer_generator.py) state which of
a bundle's several source documents it actually came from.

Ported from OKF Wiki Builder V3.0.8's retrieval/passages.py.
"""

import re
from dataclasses import dataclass

from app.retrieval.bundle import IndexedConcept

# The "DocName, " prefix is optional so this still matches concept files
# built before per-document provenance existed.
_SECTION_RE = re.compile(r"^## From \[(?:(?P<doc>[^,\]]+), )?page (?P<page>\d+)\]\([^)]*\)\s*$", re.MULTILINE)


@dataclass
class Passage:
    concept_path: str
    concept_title: str
    concept_type: str
    page_number: int | None
    document: str | None
    text: str


def split_concept(concept: IndexedConcept) -> list[Passage]:
    matches = list(_SECTION_RE.finditer(concept.body))
    if not matches:
        page = concept.page_numbers[0] if concept.page_numbers else None
        doc = concept.sources[0]["document"] if concept.sources else None
        return [Passage(concept.path, concept.title, concept.type, page, doc, concept.body.strip())]

    passages = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(concept.body)
        text = concept.body[start:end].strip()
        if text:
            passages.append(Passage(
                concept.path, concept.title, concept.type,
                int(m.group("page")), m.group("doc"), text,
            ))
    return passages


def split_concepts(concepts: list[IndexedConcept]) -> list[Passage]:
    passages: list[Passage] = []
    for c in concepts:
        passages.extend(split_concept(c))
    return passages
