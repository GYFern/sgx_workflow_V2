"""Stage 2's cache: the fully-resolved DocumentContent (images already
turned into text descriptions), keyed by PDF content hash -- what stage 3
(build_bundle.py) reads from.

Ported from OKF Wiki Builder V3.0.8's okf/cache.py (renamed from "cache" to
"doc_cache" here to avoid confusion with ocr_cache.py, stage 1's cache).
"""
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from ingestion.pdf_parser import DocumentContent, PageContent


def get_pdf_hash(file_path: str | Path) -> str:
    """SHA-256 hex digest of the PDF file content."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def load_cache(cache_dir: str | Path, pdf_hash: str) -> DocumentContent | None:
    """The parsed document cached for PDF hash `pdf_hash` in `cache_dir`, or None if not cached."""
    path = Path(cache_dir) / f"{pdf_hash}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return DocumentContent(
        source_uri=data["source_uri"],
        title=data["title"],
        document_type=data["document_type"],
        publication_year=data["publication_year"],
        pages=[PageContent(**p) for p in data["pages"]],
    )


def save_cache(cache_dir: str | Path, pdf_hash: str, content: DocumentContent) -> Path:
    """Cache parsed document `content` as <cache_dir>/<pdf_hash>.json; returns its path."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{pdf_hash}.json"
    path.write_text(json.dumps(asdict(content), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
