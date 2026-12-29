"""Download a candidate PDF and check it really is the company's annual
report, reading the fiscal year from the document rather than trusting the
link or Gemini's answer."""

import io
import logging
import re
from collections import Counter
from dataclasses import dataclass

import requests
from pypdf import PdfReader

from . import config

# pypdf warns about every font it can't fully decode; first-page text is
# still good enough for the checks below.
logging.getLogger("pypdf").setLevel(logging.ERROR)

_FY_PATTERNS = [
    re.compile(r"annual\s+report\s*(?:fy\s*)?(20[1-4]\d)", re.I),
    re.compile(r"(?<![a-z])fy\s*(20[1-4]\d)(?!\d)", re.I),
    re.compile(r"(?:financial\s+)?year\s+ended\s+\d{1,2}\s+[a-z]+\s+(20[1-4]\d)", re.I),
    re.compile(r"(?<![a-z])ar\s?(20[1-4]\d)(?!\d)", re.I),  # "AR 2025", e.g. a printer's label
]
# "AR 2025" in the text: an annual report whose cover title is an image.
_AR_YEAR = _FY_PATTERNS[-1]
# Words too generic to show a report belongs to a particular company.
_GENERIC = {"limited", "ltd", "holdings", "group", "trust", "real", "estate", "investment",
            "corporation", "international", "company", "public", "singapore", "commercial",
            "industrial", "development", "developments", "reit", "the", "and"}


@dataclass
class Checked:
    ok: bool
    reason: str
    pages: int = 0
    fiscal_year: int = 0
    data: bytes = b""


def download(url: str, pdf_cache: dict[str, bytes]) -> bytes | None:
    """Download the PDF at `url` (cached in `pdf_cache` by URL); None if the request fails or it's over
    MAX_PDF_BYTES.
    """
    if url in pdf_cache:
        return pdf_cache[url]
    try:
        resp = requests.get(url, headers=config.HTTP_HEADERS, timeout=120, stream=True)
        if resp.status_code != 200:
            return None
        data = b""
        for chunk in resp.iter_content(1 << 16):
            data += chunk
            if len(data) > config.MAX_PDF_BYTES:
                return None
    except requests.RequestException:
        return None
    return data if data[:5] == b"%PDF-" else None


def check(data: bytes, company_name: str, year_hint: int, link_says_report: bool = False) -> Checked:
    """Check PDF bytes `data` are `company_name`'s annual report: enough pages, the company's name
    on its first pages, and "annual report" (or "AR 2025") there too, unless `link_says_report`
    (the link's filename or text says "annual report"). Trusted when there's no text layer.
    Returns Checked(ok, reason, pages, fiscal year, data).
    """
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = len(reader.pages)
        text = " ".join((reader.pages[i].extract_text() or "") for i in range(min(6, pages)))
    except Exception as e:
        return Checked(False, f"unreadable PDF ({e.__class__.__name__})")
    if pages < config.MIN_PAGES:
        return Checked(False, f"only {pages} pages", pages)

    low = text.lower()
    titled = "annual report" in low or bool(_AR_YEAR.search(low))
    if low.strip():  # image-only PDFs have no text; fall back to the link's hints
        # A cover whose title is an image (Thai Bev's) has no "annual report"
        # in its text; the link's name stands in, but the company check
        # below still applies.
        if not titled and not link_says_report:
            return Checked(False, "'annual report' not on its first pages", pages)
        words = {w for w in re.findall(r"[a-z]{3,}", company_name.lower()) if w not in _GENERIC}
        if words and not any(w in low for w in words):
            return Checked(False, f"none of {sorted(words)} on its first pages", pages)

    # Patterns are in order of trust: the report's own title first. Within
    # one pattern the most-mentioned year wins, so a "2030 targets" aside
    # can't outvote the cover.
    fiscal_year = year_hint
    for pattern in _FY_PATTERNS:
        years = Counter(int(y) for y in pattern.findall(text))
        if years:
            fiscal_year = years.most_common(1)[0][0]
            break
    if not low.strip():
        reason = "ok (no text layer; trusted the link)"
    elif not titled:
        reason = "ok ('annual report' not in its text; trusted the link)"
    else:
        reason = "ok"
    return Checked(True, reason, pages, fiscal_year, data)
