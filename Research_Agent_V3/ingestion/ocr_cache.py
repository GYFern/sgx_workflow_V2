"""Stage 1's cache: PaddleOCR-VL's raw per-page result plus the document
metadata needed to assemble a DocumentContent later, once stage 2
(describe_images.py) resolves the images. Kept separate from cache.py
(which caches the fully-resolved DocumentContent, stage 2's output) so a
PDF can be OCR'd once and re-described multiple times without re-running OCR.

Ported verbatim from OKF Wiki Builder V3.0.8's okf/ocr_cache.py.
"""
import json
from pathlib import Path


def load_ocr_cache(cache_dir: str | Path, pdf_hash: str) -> dict | None:
    """The OCR result cached for PDF hash `pdf_hash` in `cache_dir` (raw pages and images),
    or None if not cached.
    """
    path = Path(cache_dir) / f"{pdf_hash}.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save_ocr_cache(
    cache_dir: str | Path,
    pdf_hash: str,
    *,
    source_uri: str,
    title: str,
    document_type: str,
    publication_year: int | None,
    raw_pages: list[dict],
) -> Path:
    """Cache a PDF's OCR result (document details and raw pages) as <cache_dir>/<pdf_hash>.json;
    returns its path.
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f"{pdf_hash}.json"
    payload = {
        "source_uri": source_uri,
        "title": title,
        "document_type": document_type,
        "publication_year": publication_year,
        "raw_pages": raw_pages,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
