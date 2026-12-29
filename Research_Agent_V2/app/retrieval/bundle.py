"""Loads a ticker's OKF bundle (as written by ingestion/build_bundle.py's
BundleWriter) back off disk into memory: every concept .md file, skipping
the directory-listing index.md files and the root log.md.

Ported from OKF Wiki Builder V3.0.8's retrieval/bundle.py.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_TITLE_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
# The "DocName, " prefix is optional so this still matches concept files
# built before per-document provenance existed.
_PAGE_HEADER_RE = re.compile(r"^## From \[(?:(?P<doc>[^,\]]+), )?page (?P<page>\d+)\]", re.MULTILINE)


@dataclass
class IndexedConcept:
    path: str
    type: str
    title: str
    body: str
    description: str = ""
    resource: str = ""
    tags: list[str] = field(default_factory=list)
    page_numbers: list[int] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)  # [{document, page, resource}, ...] -- see ingestion/build_bundle.py's _merge_fragments

    def page_for_quote(self, quote: str) -> int | None:
        doc, page = self.source_for_quote(quote)
        return page

    def source_for_quote(self, quote: str) -> tuple[str | None, int | None]:
        """Like page_for_quote but also returns which source document the
        matched page came from, when known -- the provenance a citation
        built from this concept (app/retrieval/answer_generator.py) states
        alongside its page number."""
        if not self.page_numbers:
            return None, None
        matches = list(_PAGE_HEADER_RE.finditer(self.body))
        if len(matches) <= 1:
            doc = matches[0].group("doc") if matches else None
            return doc, self.page_numbers[0]
        idx = self.body.find(quote.strip()) if quote and quote.strip() else -1
        best = matches[0]
        for m in matches:
            if idx != -1 and m.start() > idx:
                break
            best = m
        return best.group("doc"), int(best.group("page"))


@dataclass
class BundleContent:
    title: str
    root: Path
    concepts: list[IndexedConcept]


def _parse_concept_file(path: Path, bundle_root: Path) -> IndexedConcept:
    text = path.read_text(encoding="utf-8")
    fm: dict = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            fm = yaml.safe_load(parts[1]) or {}
            body = parts[2]

    page_numbers = [int(p) for p in (fm.get("source_pages") or [])]

    rel = path.relative_to(bundle_root).with_suffix("").as_posix()
    return IndexedConcept(
        path=rel,
        type=str(fm.get("type", "")),
        title=str(fm.get("title", rel)),
        body=body.strip(),
        description=str(fm.get("description", "")),
        resource=str(fm.get("resource", "")),
        tags=list(fm.get("tags", []) or []),
        page_numbers=page_numbers,
        sources=list(fm.get("sources", []) or []),
    )


def _bundle_title(bundle_root: Path) -> str:
    root_index = bundle_root / "index.md"
    if root_index.exists():
        match = _TITLE_RE.search(root_index.read_text(encoding="utf-8"))
        if match:
            return match.group(1).strip()
    return bundle_root.name


def load_bundle(bundle_dir: str | Path) -> BundleContent:
    root = Path(bundle_dir)
    concepts = [
        _parse_concept_file(p, root)
        for p in sorted(root.rglob("*.md"))
        if p.name not in ("index.md", "log.md")
    ]
    return BundleContent(title=_bundle_title(root), root=root, concepts=concepts)


def has_bundle(ticker: str, bundle_root_dir: Path) -> bool:
    return (bundle_root_dir / ticker.upper() / "index.md").exists()
