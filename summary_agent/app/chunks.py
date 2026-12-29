"""Reads a Research_Agent_V3 OKF bundle's concept files and splits each
into chunks -- one per "## From [DocName, page N](link)" section, the same
unit Research_Agent_V2's reranker scored (its app/retrieval/passages.py).
"""

import dataclasses
import re
from datetime import datetime
from pathlib import Path

import yaml

from app.config import BUNDLE_DIR

_SECTION_RE = re.compile(
    r"^## From \[(?:(?P<doc>[^,\]]+), )?page (?P<page>\d+)\]\((?P<link>[^)]*)\)\s*$", re.MULTILINE
)


@dataclasses.dataclass
class Chunk:
    index: int  # 1-based, within its concept
    document: str | None
    page: int | None
    link: str
    text: str


@dataclasses.dataclass
class Concept:
    path: Path
    title: str
    type: str
    chunks: list[Chunk]


def _read_concept(path: Path) -> Concept:
    """Read one bundle concept file: its front matter (title, type) and its chunks, one per
    "document, page" section. Returns the Concept.
    """
    text = path.read_text(encoding="utf-8")
    fm, body = {}, text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            fm = yaml.safe_load(parts[1]) or {}
            body = parts[2]

    matches = list(_SECTION_RE.finditer(body))
    chunks = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        chunk_text = body[m.end():end].strip()
        if chunk_text:
            chunks.append(Chunk(
                index=len(chunks) + 1, document=m.group("doc"), page=int(m.group("page")),
                link=m.group("link"), text=chunk_text,
            ))
    return Concept(path=path, title=str(fm.get("title", path.stem)), type=str(fm.get("type", "")), chunks=chunks)


def load_concepts(bundle_dir: Path) -> list[Concept]:
    """Every concept file in the bundle (index.md/log.md and the root-level
    sources.md are bookkeeping, not concepts)."""
    return [
        _read_concept(p)
        for p in sorted(bundle_dir.rglob("*.md"))
        if p.name not in ("index.md", "log.md") and p.parent != bundle_dir
    ]


def bundle_built_at(bundle_dir: Path) -> datetime:
    """When Research_Agent_V3 built this bundle -- its index.md's mtime,
    the same stamp V3's ingestion/build_bundle.py names archived bundles by."""
    index = bundle_dir / "index.md"
    return datetime.fromtimestamp((index if index.exists() else bundle_dir).stat().st_mtime)


def list_tickers() -> list[str]:
    """Every live bundle -- skips V3's _archive/ of superseded builds."""
    return sorted(p.name for p in BUNDLE_DIR.iterdir() if p.is_dir() and not p.name.startswith("_"))
