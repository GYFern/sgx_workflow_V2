"""Multi-format front door to stages 1-2 of the ingestion pipeline.

A PDF goes through the existing OCR + Gemini-vision pipeline
(ocr_reports.py / describe_images.py) since annual reports are typically
scanned/layout-heavy and need PaddleOCR-VL's layout parsing plus a vision
description of embedded charts/tables. Every other supported format
(.docx, .pptx, .xlsx/.xls, .txt, .md) has real embedded text -- no OCR, no
vision calls -- so it's parsed directly here and cached the same way
(doc_cache.py, RESOLVED_CACHE_DIR, keyed by file content hash) so a
document is never re-parsed once cached.

"Page" is format-dependent: a PDF page, a PPTX slide, an XLSX worksheet
each map naturally to one PageContent. A DOCX is split into sections at
Heading-1 boundaries (one PageContent per section, or the whole document
as a single page if it has no Heading-1 styles); a plain .txt/.md file is
split the same way at "# " markdown headings.
"""
from pathlib import Path

from ingestion.describe_images import resolve_report
from ingestion.doc_cache import get_pdf_hash as get_file_hash
from ingestion.doc_cache import load_cache, save_cache
from ingestion.ocr_reports import ocr_report
from ingestion.pdf_parser import DocumentContent, PageContent, infer_year

SUPPORTED_SUFFIXES = {".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".txt", ".md"}

_DOCUMENT_TYPE_BY_SUFFIX = {
    ".pdf": "Report", ".docx": "Document", ".txt": "Document", ".md": "Document",
    ".pptx": "Presentation", ".xlsx": "Spreadsheet", ".xls": "Spreadsheet",
}


def _parse_docx_pages(path: Path) -> list[PageContent]:
    """A Word document as pages: its paragraphs and tables (as markdown) in order, split
    into pages at each Heading 1 (one empty page if it has no text). Returns the PageContent list.
    """
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(path)

    def iter_block_items():
        """The document body's paragraphs and tables, in order."""
        for child in doc.element.body.iterchildren():
            if isinstance(child, CT_P):
                yield Paragraph(child, doc)
            elif isinstance(child, CT_Tbl):
                yield Table(child, doc)

    def table_to_markdown(table: Table) -> str:
        """`table` as a markdown table (first row as header); "" if it has no rows."""
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        if not rows:
            return ""
        lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join("---" for _ in rows[0]) + " |"]
        lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        return "\n".join(lines)

    sections: list[list[str]] = [[]]
    for block in iter_block_items():
        if isinstance(block, Paragraph):
            style = (block.style.name or "") if block.style else ""
            if style.startswith("Heading 1") and any(s for s in sections[-1]):
                sections.append([])
            if block.text.strip():
                prefix = "# " if style.startswith("Heading 1") else ""
                sections[-1].append(f"{prefix}{block.text.strip()}")
        else:
            md_table = table_to_markdown(block)
            if md_table:
                sections[-1].append(md_table)

    pages = []
    for i, lines in enumerate(sections, start=1):
        text = "\n\n".join(lines).strip()
        if text:
            pages.append(PageContent(page_number=i, text=text))
    return pages or [PageContent(page_number=1, text="")]


def _parse_pptx_pages(path: Path) -> list[PageContent]:
    """A PowerPoint file as one page per slide: its text and tables (as markdown)."""
    from pptx import Presentation

    prs = Presentation(path)
    pages = []
    for i, slide in enumerate(prs.slides, start=1):
        lines = []
        for shape in slide.shapes:
            if shape.has_table:
                rows = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
                if rows:
                    lines.append("| " + " | ".join(rows[0]) + " |")
                    lines.append("| " + " | ".join("---" for _ in rows[0]) + " |")
                    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
            elif shape.has_text_frame and shape.text_frame.text.strip():
                lines.append(shape.text_frame.text.strip())
        pages.append(PageContent(page_number=i, text="\n\n".join(lines).strip()))
    return pages or [PageContent(page_number=1, text="")]


def _parse_xlsx_pages(path: Path) -> list[PageContent]:
    """An Excel workbook as one page per sheet: its cells as a markdown table."""
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=True)
    pages = []
    for i, sheet_name in enumerate(wb.sheetnames, start=1):
        ws = wb[sheet_name]
        rows = [
            ["" if c is None else str(c) for c in row]
            for row in ws.iter_rows(values_only=True)
            if any(c is not None for c in row)
        ]
        if not rows:
            pages.append(PageContent(page_number=i, text=f"# {sheet_name}\n\n(empty sheet)"))
            continue
        table_lines = ["| " + " | ".join(rows[0]) + " |", "| " + " | ".join("---" for _ in rows[0]) + " |"]
        table_lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        pages.append(PageContent(page_number=i, text=f"# {sheet_name}\n\n" + "\n".join(table_lines), has_tables=True))
    return pages or [PageContent(page_number=1, text="")]


def _split_text_sections(text: str) -> list[str]:
    """Split plain or markdown text into sections at each "# " heading; returns the non-empty
    sections.
    """
    lines = text.splitlines()
    sections: list[list[str]] = [[]]
    for line in lines:
        if line.startswith("# ") and any(s for s in sections[-1]):
            sections.append([])
        sections[-1].append(line)
    return ["\n".join(s).strip() for s in sections if any(s)]


def _parse_text_pages(path: Path) -> list[PageContent]:
    """A text or markdown file as one page per "# " section (one empty page if it has none)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    sections = _split_text_sections(text)
    if not sections:
        return [PageContent(page_number=1, text="")]
    return [PageContent(page_number=i, text=s) for i, s in enumerate(sections, start=1)]


_NON_PDF_PARSERS = {
    ".docx": _parse_docx_pages,
    ".pptx": _parse_pptx_pages,
    ".xlsx": _parse_xlsx_pages,
    ".xls": _parse_xlsx_pages,
    ".txt": _parse_text_pages,
    ".md": _parse_text_pages,
}


def parse_document(path: str | Path, use_cache: bool = True) -> DocumentContent:
    """Parse one document (any format in SUPPORTED_SUFFIXES) into a fully
    resolved DocumentContent, ready for ingestion/build_bundle.py. PDFs run
    through the existing OCR + vision pipeline; everything else is parsed
    directly. Cached by file content hash in RESOLVED_CACHE_DIR either way,
    so re-running ingestion over an unchanged file is a no-op."""
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        ocr_report(path, use_cache=use_cache)
        return resolve_report(path, use_cache=use_cache)

    if suffix not in _NON_PDF_PARSERS:
        raise ValueError(f"Unsupported document type: {path.name} (supported: {sorted(SUPPORTED_SUFFIXES)})")

    from app.config import RESOLVED_CACHE_DIR

    file_hash = get_file_hash(path)
    if use_cache:
        cached = load_cache(RESOLVED_CACHE_DIR, file_hash)
        if cached is not None:
            print(f"[doc_parser] cache hit: {path.name} ({file_hash[:12]}...)")
            return cached

    print(f"[doc_parser] parsing {path.name}...")
    pages = _NON_PDF_PARSERS[suffix](path)
    content = DocumentContent(
        source_uri=path.resolve().as_uri(),
        title=path.stem.replace("_", " "),
        document_type=_DOCUMENT_TYPE_BY_SUFFIX.get(suffix, "Document"),
        publication_year=infer_year(path),
        pages=pages,
    )
    save_cache(RESOLVED_CACHE_DIR, file_hash, content)
    print(f"[doc_parser] {len(pages)} page(s) parsed")
    return content
