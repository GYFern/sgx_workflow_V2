"""Fetches a search result's actual page and extracts its readable text --
used by app/quality_gate.py's web-search fallback so Gemini synthesizes from
real page content instead of just SearXNG's short result snippet (which is
often truncated mid-sentence and can be missing the actual figure/detail a
question needs).

Handles both HTML pages and PDFs, since a meaningful share of the financial
search results this project cares about (annual reports, SGX filings) are
PDFs, not web pages.
"""

import io

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader

_TIMEOUT = 10.0
_MAX_CHARS = 4000  # per-source cap so one page can't dominate the fallback prompt
_MAX_PDF_PAGES = 20  # a quick fallback read, not a full document ingest

_BOILERPLATE_TAGS = ("script", "style", "nav", "header", "footer", "aside", "form", "noscript")

# Some sites block requests with no browser-like User-Agent outright.
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; ResearchAgent/1.0)"}


def _extract_html_text(html: bytes) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup.find_all(_BOILERPLATE_TAGS):
        tag.decompose()
    lines = [line.strip() for line in soup.get_text(separator="\n").splitlines() if line.strip()]
    return "\n".join(lines)


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join(page.extract_text() or "" for page in reader.pages[:_MAX_PDF_PAGES])


def fetch_page_text(url: str) -> str | None:
    """Fetches `url` and extracts its readable text. Returns None on any
    failure -- timeout, non-2xx, unsupported content type, password/JS-gated
    page, or empty extraction -- so callers can fall back to the search
    snippet for that source instead."""
    try:
        with httpx.Client(timeout=_TIMEOUT, follow_redirects=True) as client:
            resp = client.get(url, headers=_HEADERS)
            resp.raise_for_status()
    except httpx.HTTPError:
        return None

    content_type = resp.headers.get("content-type", "").lower()
    try:
        if "pdf" in content_type or url.lower().endswith(".pdf"):
            text = _extract_pdf_text(resp.content)
        elif "html" in content_type:
            text = _extract_html_text(resp.content)
        else:
            return None
    except Exception:
        return None

    text = text.strip()
    return text[:_MAX_CHARS] if text else None
