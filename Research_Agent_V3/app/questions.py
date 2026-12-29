"""Loads the fixed question set from questions_V2.yaml."""

import dataclasses

import yaml

from app.config import QUESTIONS_PATH


@dataclasses.dataclass
class Question:
    id: str
    text: str
    header: str
    keywords: list[str] = dataclasses.field(default_factory=list)
    # Used by V2's answering step; V3 has none, but the fields are kept so
    # questions_V2.yaml stays loadable unchanged by both versions.
    skill_file: str | None = None
    # How to answer (format, what to fall back to) -- V2 showed this only to
    # its answering LLM; ingestion never reads it.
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
        """Every qualitative question, across all header groups."""
        return [q for g in self.groups for q in g.questions]

    def headers(self) -> list[str]:
        """The header group names, in order."""
        return [g.header for g in self.groups]


def load_questions() -> QuestionSet:
    """Read questions.yaml into a QuestionSet: the qualitative header groups and their
    questions (with keywords, instructions and skill files).
    """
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
