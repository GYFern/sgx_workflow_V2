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

from app.config import KEEP_FOOTNOTES, OCR_CACHE_DIR, RESOLVED_CACHE_DIR, TEXT_LAYER_FIX
from ingestion.doc_cache import get_pdf_hash, load_cache, save_cache
from ingestion.footnotes import add_footnotes
from ingestion.ocr_cache import load_ocr_cache
from ingestion.pdf_parser import DocumentContent, describe_images
from ingestion.text_layer import apply_text_layer


def _with_text_layer(content: DocumentContent, path: Path, raw_pages: list[dict] | None) -> DocumentContent:
    """`content` with its page text corrected from the PDF's text layer (ingestion/text_layer.py,
    unless TEXT_LAYER_FIX is off) and each page's footnotes added back (ingestion/footnotes.py,
    unless KEEP_FOOTNOTES is off); unchanged when there's no OCR result to work from. Not cached:
    the resolved cache keeps PaddleOCR's text, so either can be changed or turned off without
    new OCR or image descriptions."""
    if not raw_pages:
        return content
    if TEXT_LAYER_FIX:
        content.pages, n = apply_text_layer(content.pages, raw_pages, path)
        print(f"[text layer] {n} of {len(content.pages)} page(s) corrected from the PDF's text layer")
    if KEEP_FOOTNOTES:
        content.pages, n = add_footnotes(content.pages, raw_pages, path)
        print(f"[footnotes] {n} of {len(content.pages)} page(s) had footnotes added back")
    return content


def resolve_report(file_path: str | Path, use_cache: bool = True) -> DocumentContent:
    """Stage 2: resolve one PDF's OCR'd pages (must already be OCR'd via
    ingestion.ocr_reports) into a fully-resolved DocumentContent, its page
    text then corrected from the PDF's text layer (TEXT_LAYER_FIX) and its footnotes added
    back (KEEP_FOOTNOTES)."""
    path = Path(file_path)
    pdf_hash = get_pdf_hash(path)

    if use_cache:
        cached = load_cache(RESOLVED_CACHE_DIR, pdf_hash)
        if cached is not None:
            print(f"[describe] cache hit: {path.name} ({pdf_hash[:12]}...)")
            ocr = load_ocr_cache(OCR_CACHE_DIR, pdf_hash) if TEXT_LAYER_FIX or KEEP_FOOTNOTES else None
            return _with_text_layer(cached, path, (ocr or {}).get("raw_pages"))

    ocr_data = load_ocr_cache(OCR_CACHE_DIR, pdf_hash)
    if ocr_data is None:
        raise FileNotFoundError(
            f"No OCR cache found for {path.name} ({pdf_hash[:12]}...). "
            f"Run `python -m ingestion.ocr_reports {path}` first."
        )

    print(f"[describe] resolving images for {path.name}...")
    start = time.perf_counter()
    report_name = f"{path.parent.name} - {path.name}"
    pages = describe_images(ocr_data["raw_pages"], report_name=report_name,
                            source_uri=ocr_data["source_uri"], pdf_hash=pdf_hash)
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
    return _with_text_layer(content, path, ocr_data["raw_pages"])


if __name__ == "__main__":
    doc = resolve_report(sys.argv[1])
    print(f"{doc.title}: {len(doc.pages)} page(s)")
