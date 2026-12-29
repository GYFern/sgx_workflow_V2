"""Loads the classes for classification from Research_Agent_V3's
questions_V2.yaml: each checklist header's questions are the categories
its concept file's chunks are sorted into (plus "others")."""

import dataclasses

import yaml

from app.config import QUESTIONS_PATH


@dataclasses.dataclass
class Question:
    id: str
    text: str
    keywords: list[str]
    # Answer-scope guidance (e.g. "if no specific details, give related
    # information"). Used only when writing summaries -- classification
    # judges a chunk by `text`/`keywords` alone, since instructions describe
    # how to answer, not what the question is about.
    instructions: str | None = None


def load_header_questions(path=QUESTIONS_PATH) -> dict[str, list[Question]]:
    """{header title: [Question, ...]} in questions_V2.yaml order."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {
        group["header"]: [
            Question(
                id=q["id"], text=q["text"].strip(), keywords=list(q.get("keywords", [])),
                instructions=(q.get("instructions") or "").strip() or None,
            )
            for q in group["questions"]
        ]
        for group in raw["qualitative"]
    }
