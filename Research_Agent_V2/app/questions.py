"""Loads the fixed question set from questions.yaml."""

import dataclasses

import yaml

from app.config import QUESTIONS_PATH


@dataclasses.dataclass
class Question:
    id: str
    text: str
    header: str
    keywords: list[str] = dataclasses.field(default_factory=list)
    skill_file: str | None = None  # extra framework guidance injected at answer-generation time (see app/retrieval/answer_generator.py)
    # How to answer (format, what to fall back to) -- shown ONLY to the
    # answering LLM, never to retrieval/ingestion, so `text` stays a clean
    # search query.
    instructions: str | None = None


@dataclasses.dataclass
class HeaderGroup:
    header: str
    questions: list[Question]
    skill_file: str | None = None


@dataclasses.dataclass
class QuestionSet:
    quantitative_indicators: list[str]
    groups: list[HeaderGroup]

    @property
    def qualitative(self) -> list[Question]:
        return [q for g in self.groups for q in g.questions]

    def headers(self) -> list[str]:
        return [g.header for g in self.groups]


def load_questions() -> QuestionSet:
    raw = yaml.safe_load(QUESTIONS_PATH.read_text(encoding="utf-8"))

    groups: list[HeaderGroup] = []
    for group in raw["qualitative"]:
        header = group["header"]
        skill_file = group.get("skill_file")
        questions = [
            Question(
                id=q["id"],
                text=q["text"].strip(),
                header=header,
                keywords=list(q.get("keywords", [])),
                skill_file=skill_file,
                instructions=(q.get("instructions") or "").strip() or None,
            )
            for q in group["questions"]
        ]
        groups.append(HeaderGroup(header=header, questions=questions, skill_file=skill_file))

    return QuestionSet(
        quantitative_indicators=raw["quantitative"]["indicators"],
        groups=groups,
    )
