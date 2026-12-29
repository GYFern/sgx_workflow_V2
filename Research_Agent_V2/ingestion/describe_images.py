"""Stage 2 of 3 in the ingestion pipeline: reads a PDF's raw OCR result
(stage 1's ocr_cache/) and describes every embedded image/chart via Gemini
vision, caching the fully-resolved DocumentContent -- what stage 3
(build_bundle.py) reads from.

Run standalone for debugging:
    python -m ingestion.describe_images data/raw_reports/D05.SI/some_report.pdf
"""
import sys
import time
from pathlib import Path

from app.config import OCR_CACHE_DIR, RESOLVED_CACHE_DIR
from ingestion.doc_cache import get_pdf_hash, load_cache, save_cache
from ingestion.ocr_cache import load_ocr_cache
from ingestion.pdf_parser import DocumentContent, describe_images


def resolve_report(file_path: str | Path, use_cache: bool = True) -> DocumentContent:
    """Stage 2: resolve one PDF's OCR'd pages (must already be OCR'd via
    ingestion.ocr_reports) into a fully-resolved DocumentContent."""
    path = Path(file_path)
    pdf_hash = get_pdf_hash(path)

    if use_cache:
        cached = load_cache(RESOLVED_CACHE_DIR, pdf_hash)
        if cached is not None:
            print(f"[describe] cache hit: {path.name} ({pdf_hash[:12]}...)")
            return cached

    ocr_data = load_ocr_cache(OCR_CACHE_DIR, pdf_hash)
    if ocr_data is None:
        raise FileNotFoundError(
            f"No OCR cache found for {path.name} ({pdf_hash[:12]}...). "
            f"Run `python -m ingestion.ocr_reports {path}` first."
        )

    print(f"[describe] resolving images for {path.name}...")
    start = time.perf_counter()
    report_name = f"{path.parent.name} - {path.name}"
    pages = describe_images(ocr_data["raw_pages"], report_name=report_name)
    elapsed = time.perf_counter() - start

    content = DocumentContent(
        source_uri=ocr_data["source_uri"],
        title=ocr_data["title"],
        document_type=ocr_data["document_type"],
        publication_year=ocr_data["publication_year"],
        pages=pages,
    )
    save_cache(RESOLVED_CACHE_DIR, pdf_hash, content)
    print(f"[describe] {len(pages)} page(s) resolved in {elapsed:.1f}s")
    return content


if __name__ == "__main__":
    doc = resolve_report(sys.argv[1])
    print(f"{doc.title}: {len(doc.pages)} page(s)")
