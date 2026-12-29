"""Find candidate annual-report PDFs for a company.

Gemini (Google Search grounding + URL context) finds the pages that host the
report: the company's investor-relations page, its SGX announcement, a
listedcompany.com archive. The PDF URLs Gemini *writes* in its answer are
often invented (every one 404'd in testing), so they are never trusted on
their own. Instead this module follows the grounding sources -- real search
results -- and pulls the PDF links out of those pages itself.
"""

import html
import re
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests

from . import config
from .token_tracker import log_usage
from .tracing import wrap_gemini

# Two search rounds: the open web first, then SGX's own announcement
# archive, which every SGX-listed company files its annual report to.
PROMPTS = [
    "Search the web for the most recent annual report PDF published by {name} (SGX: {code}{site}). "
    "Open the company's annual reports / investor relations page or its SGX announcement and "
    "copy the exact href of the latest annual report PDF. Answer with the fiscal year and the "
    "exact PDF URL. Do not guess or construct URLs.",
    "Search SGX corporate announcements (links.sgx.com) for the latest 'Annual Report' filing by "
    "{name} (SGX: {code}{site}). Open the announcement and copy the exact href of the annual report PDF "
    "attachment. Answer with the fiscal year and the exact PDF URL. Do not guess or construct URLs.",
]

_GOOD = ("annual report", "annual-report", "annual_report", "annualreport")
_AR_TOKEN = re.compile(r"(?<![a-z])ar(?![a-z])|(?<![a-z])ar(?=20\d\d)|(?<![a-z])ar(?=fy)")
_BAD = ("sustainab", "circular", "letter", "lts", "notice", "proxy", "conduct", "policy", "terms",
        "presentation", "factsheet", "results", "summary", "agm minutes", "minutes", "addendum",
        "corrigendum", "errata", "proxy form", "esg")
_YEAR = re.compile(r"(?<!\d)(20[1-4]\d)(?!\d)")
_DATED = re.compile(r"(?<!\d)(20[1-4]\d)[01]\d[0-3]\d(?!\d)")  # 20260402_... publish dates
_ANCHOR = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)


@dataclass
class Candidate:
    url: str
    label: str      # anchor text / source title, for scoring and the manifest
    score: int
    year_hint: int  # fiscal year guessed from the URL or label; 0 if none


def _score(url: str, label: str) -> tuple[int, int]:
    """How likely `url` (with link text `label`) is an annual report PDF: (score, the latest
    year it mentions or 0). Higher is better; 0 or less means not a report.
    """
    text = f"{unquote(url)} {label}".lower()
    path = unquote(urlparse(url).path).lower()
    score = 0
    if any(g in text for g in _GOOD):
        score += 3
    if _AR_TOKEN.search(path.rsplit("/", 1)[-1]):
        score += 2
    if any(b in text for b in _BAD):
        score -= 5
    years = [int(y) for y in _YEAR.findall(text)]
    # A dated filename (20260402_...) is the publish date; the report it
    # carries covers the year before.
    years += [int(y) - 1 for y in _DATED.findall(text)]
    return score, max(years, default=0)


def _unwrap(href: str, base: str) -> str:
    """Absolute URL, unwrapping tracker links like ...?redirect=<real pdf>."""
    url = urljoin(base, html.unescape(href.strip()))
    redirect = parse_qs(urlparse(url).query).get("redirect")
    return unquote(redirect[0]) if redirect else url


def _looks_like_pdf(url: str) -> bool:
    """Whether `url` looks like a PDF link (.pdf, or a known file-serving pattern)."""
    u = url.lower()
    return ".pdf" in u or "fileopen" in u or ".ashx" in u


def _pdf_links(page_url: str, page_html: str) -> list[tuple[str, str]]:
    """The PDF-looking links on a page: (absolute URL, link text) for each."""
    links = []
    for href, inner in _ANCHOR.findall(page_html):
        url = _unwrap(href, page_url)
        if _looks_like_pdf(url):
            label = re.sub(r"<[^>]+>", " ", inner)
            links.append((url, " ".join(html.unescape(label).split())))
    return links


def ask_gemini(name: str, code: str, round_no: int, website: str = "") -> tuple[str, list[tuple[str, str]], int]:
    """Gemini's answer text, the grounding sources [(uri, title)], and tokens used.

    `website` (Yahoo's, when known) keeps the search on the right company:
    without it, Jardine Matheson Southeast Asia's search landed on its
    parent, Jardine Matheson."""
    from google import genai
    from google.genai import types
    from google.genai.errors import APIError

    client = wrap_gemini(genai.Client(api_key=config.GOOGLE_API_KEY), "extraction_data_agent")
    tools = [types.Tool(google_search=types.GoogleSearch()), types.Tool(url_context=types.UrlContext())]
    prompt = PROMPTS[round_no].format(name=name, code=code, site=f"; official website: {website}" if website else "")
    for attempt in range(3):
        try:
            r = client.models.generate_content(
                model=config.EXTRACTION_MODEL, contents=prompt,
                config=types.GenerateContentConfig(tools=tools, temperature=0))
            break
        except APIError as e:
            if attempt == 2:
                raise
            print(f"    [gemini] retrying after error: {e}")
            time.sleep(8 * (attempt + 1))

    cand = r.candidates[0] if r.candidates else None
    sources = []
    gm = getattr(cand, "grounding_metadata", None)
    for ch in (gm.grounding_chunks or []) if gm else []:
        if ch.web and ch.web.uri:
            sources.append((ch.web.uri, ch.web.title or ""))
    um = getattr(cand, "url_context_metadata", None)
    for m in (um.url_metadata or []) if um else []:
        if m.retrieved_url and "SUCCESS" in str(m.url_retrieval_status):
            sources.append((m.retrieved_url, ""))
    # URLs Gemini wrote itself go last: usually invented, but harmless to try.
    sources += [(u.rstrip(").,"), "gemini answer") for u in re.findall(r"https?://\S+", r.text or "")]

    # Billed tokens: URL context pages and search results count as input
    # (tool_use_prompt_token_count), thinking as output.
    usage = r.usage_metadata
    n = lambda field: (getattr(usage, field, 0) or 0) if usage else 0
    tokens_in = n("prompt_token_count") + n("tool_use_prompt_token_count")
    tokens_out = n("candidates_token_count") + n("thoughts_token_count")
    searched = bool(gm and gm.web_search_queries)  # a grounded prompt, billed beyond the free allowance
    log_usage("Finding Annual Report", config.EXTRACTION_MODEL, tokens_in, tokens_out,
              report=f"{code} {name}", question=f"search round {round_no + 1}",
              method="google_search" if searched else "no_search")
    return r.text or "", sources, tokens_in + tokens_out


def find_candidates(sources: list[tuple[str, str]], pdf_cache: dict[str, bytes]) -> list[Candidate]:
    """Follow each source; a PDF is a candidate itself, an HTML page
    contributes the PDF links on it. Ranked newest-year, best-score first."""
    seen, found = set(), []

    def add(url, label):
        """Score link `url` (text `label`) and keep it as a candidate if it scores above 0;
        each URL is considered once.
        """
        if url in seen:
            return
        seen.add(url)
        score, year = _score(url, label)
        if score > 0:
            found.append(Candidate(url, label, score, year))

    for uri, title in sources:
        try:
            resp = requests.get(uri, headers=config.HTTP_HEADERS, timeout=45)
        except requests.RequestException:
            continue
        if resp.status_code != 200:
            continue
        ctype = resp.headers.get("content-type", "").lower()
        if "pdf" in ctype or resp.content[:5] == b"%PDF-":
            pdf_cache[resp.url] = resp.content
            add(resp.url, title)
        elif "html" in ctype:
            for url, label in _pdf_links(resp.url, resp.text):
                add(url, label)
    found.sort(key=lambda c: (c.year_hint, c.score), reverse=True)
    return found
