"""Stage 1 of 3 in the ingestion pipeline: OCR a PDF via PaddleOCR-VL and
cache the raw per-page result, keyed by content hash so a report is never
re-OCR'd once cached.

Run standalone for debugging:
    python -m ingestion.ocr_reports data/raw_reports/D05.SI/some_report.pdf
"""
import sys
import time
from pathlib import Path

from app.config import OCR_CACHE_DIR
from ingestion.doc_cache import get_pdf_hash
from ingestion.ocr_cache import load_ocr_cache, save_ocr_cache
from ingestion.pdf_parser import infer_year, run_ocr


def ocr_report(
    file_path: str | Path,
    document_type: str = "Report",
    title: str | None = None,
    use_cache: bool = True,
) -> Path:
    """OCR one PDF via PaddleOCR-VL and cache the raw result. Returns the
    cache file path (stage 2 reads from it via its hash)."""
    path = Path(file_path)
    pdf_hash = get_pdf_hash(path)

    if use_cache and load_ocr_cache(OCR_CACHE_DIR, pdf_hash) is not None:
        print(f"[ocr] cache hit: {path.name} ({pdf_hash[:12]}...)")
        return OCR_CACHE_DIR / f"{pdf_hash}.json"

    print(f"[ocr] OCR'ing {path.name}...")
    start = time.perf_counter()
    raw_pages = run_ocr(path)
    elapsed = time.perf_counter() - start

    cache_path = save_ocr_cache(
        OCR_CACHE_DIR, pdf_hash,
        source_uri=path.resolve().as_uri(),
        title=title or path.stem.replace("_", " "),
        document_type=document_type,
        publication_year=infer_year(path),
        raw_pages=raw_pages,
    )
    print(f"[ocr] {len(raw_pages)} page(s) in {elapsed:.1f}s -> {cache_path}")
    return cache_path


if __name__ == "__main__":
    print(ocr_report(sys.argv[1]))
