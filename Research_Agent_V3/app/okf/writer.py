"""Writes Concepts to disk as an OKF-conformant bundle: one file per
concept, an index.md per directory that has entries, and a root log.md.

Ported verbatim from OKF Wiki Builder V3.0.8's okf/writer.py.
"""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.okf.model import Concept

_ROOT = Path(".")


@dataclass
class _IndexEntry:
    href: str
    title: str
    description: str = ""


class BundleWriter:
    def __init__(self, root: str | Path):
        """A bundle writer rooted at folder `root` (created if missing)."""
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._index_entries: dict[Path, list[_IndexEntry]] = {}
        self._log_entries: list[str] = []

    def write_concept(self, concept: Concept) -> Path:
        """Write `concept` as a markdown file under the bundle root (at its path) and list it in
        its folder's index. Returns the file's path.
        """
        rel = Path(concept.path.lstrip("/") + ".md")
        full = self.root / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(concept.render(), encoding="utf-8")
        self._register(rel.parent, _IndexEntry(
            href=rel.name,
            title=concept.title or rel.stem,
            description=concept.description,
        ))
        return full

    def register_subdirectory(self, parent_dir: str, dirname: str, title: str, description: str = "") -> None:
        """List subfolder `dirname` (with `title`, `description`) in `parent_dir`'s index."""
        parent = Path(parent_dir) if parent_dir not in ("", ".") else _ROOT
        self._register(parent, _IndexEntry(href=f"{dirname}/", title=title, description=description))

    def log(self, message: str) -> None:
        """Add `message` to the bundle's log.md (written by finalize())."""
        self._log_entries.append(message)

    def _register(self, dir_path: Path, entry: _IndexEntry) -> None:
        """Queue `entry` for the index.md of `dir_path`."""
        self._index_entries.setdefault(dir_path, []).append(entry)

    def finalize(self, bundle_title: str = "") -> None:
        """Write every folder's index.md (the root's titled `bundle_title`) and log.md, if any entries."""
        for dir_path, entries in self._index_entries.items():
            self._write_index(dir_path, entries, bundle_title if dir_path == _ROOT else "")
        if self._log_entries:
            self._write_log()

    def _write_index(self, dir_path: Path, entries: list[_IndexEntry], root_title: str) -> None:
        """Write `dir_path`/index.md listing `entries`; the root's also gets the OKF version
        header and `root_title`.
        """
        full = self.root / dir_path / "index.md"
        full.parent.mkdir(parents=True, exist_ok=True)

        blocks = []
        if dir_path == _ROOT:
            blocks.append('---\nokf_version: "0.1"\n---')
            if root_title:
                blocks.append(f"# {root_title}")

        list_lines = ["# Contents", ""]
        for e in entries:
            suffix = f" - {e.description}" if e.description else ""
            list_lines.append(f"* [{e.title}]({e.href}){suffix}")
        blocks.append("\n".join(list_lines))

        full.write_text("\n\n".join(blocks).strip() + "\n", encoding="utf-8")

    def _write_log(self) -> None:
        """Write log.md: today's date and every logged message."""
        full = self.root / "log.md"
        lines = ["# Directory Update Log", "", f"## {date.today().isoformat()}"]
        for msg in self._log_entries:
            lines.append(f"* **Creation**: {msg}")
        full.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
