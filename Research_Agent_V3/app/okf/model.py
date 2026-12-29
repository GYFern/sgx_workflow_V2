"""One OKF concept document -- a single markdown file with YAML frontmatter.

Ported verbatim from OKF Wiki Builder V3.0.8's okf/model.py.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import yaml


def slugify(text: str) -> str:
    """Convert arbitrary text into a filesystem/URL-safe slug."""
    text = text.strip().lower()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    return text.strip("-") or "untitled"


@dataclass
class Concept:
    """
    `path` is the concept's location within the bundle (no leading slash, no
    `.md` suffix) and is assigned by the caller before writing, e.g.
    "checklist-topic/remuneration".
    """
    type: str
    title: str
    body: str
    description: str = ""
    resource: str = ""
    tags: list[str] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    extra: dict = field(default_factory=dict)
    path: str = ""

    def frontmatter(self) -> dict:
        """The concept's YAML front matter as a dict (type, plus title, description, resource,
        tags and extra fields when set).
        """
        fm: dict = {"type": self.type}
        if self.title:
            fm["title"] = self.title
        if self.description:
            fm["description"] = self.description
        if self.resource:
            fm["resource"] = self.resource
        if self.tags:
            fm["tags"] = self.tags
        if self.timestamp:
            fm["timestamp"] = self.timestamp
        fm.update(self.extra)
        return fm

    def render(self) -> str:
        """The concept as a markdown file: front matter, then its body."""
        fm_yaml = yaml.safe_dump(self.frontmatter(), sort_keys=False, allow_unicode=True).strip()
        return f"---\n{fm_yaml}\n---\n\n{self.body.strip()}\n"
