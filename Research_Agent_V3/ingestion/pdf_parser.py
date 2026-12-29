"""Stage 1 (OCR via PaddleOCR-VL) and stage 2 (image/table description via
Gemini) of the ingestion pipeline. Ported from OKF Wiki Builder V3.0.8's
pdf_parser.py, adapted to read from app.config / app.llm_client.
"""
import base64
import json
import re
import time
import urllib.request
from concurrent.futures import as_completed
from dataclasses import dataclass, field
from pathlib import Path

from app.config import (
    IMAGE_DESCRIPTION_MAX_WORKERS,
    PADDLE_OCR_BASE_URL,
    PADDLE_OCR_TIMEOUT,
    VISION_MODEL,
)
from app.llm_client import generate_vision
from app.tracing import ThreadPool, unit  # ThreadPool carries the trace context into threads

_MAX_RETRIES = 3
_RETRY_DELAY = 8  # seconds; backs off 8s, 16s, 24s


@dataclass
class PageContent:
    page_number: int  # 1-indexed
    text: str
    has_tables: bool = False


@dataclass
class DocumentContent:
    source_uri: str
    title: str
    document_type: str
    publication_year: int | None
    pages: list[PageContent] = field(default_factory=list)


def infer_year(file_path: Path) -> int | None:
    """Extract the first 20xx year found in the filename."""
    matches = re.findall(r"(20\d{2})", file_path.name)
    return int(matches[0]) if matches else None


# --- Stage 1: OCR -- PaddleOCR-VL only, no LLM involved -------------------

def _run_layout_parsing(path: Path) -> list[dict]:
    """POST the whole PDF to PaddleOCR-VL's /layout-parsing endpoint and
    return its per-page results (result.layoutParsingResults).
    Raises RuntimeError before reading the PDF if PADDLE_OCR_BASE_URL is unset."""
    if not PADDLE_OCR_BASE_URL:
        raise RuntimeError(
            "PADDLE_OCR_BASE_URL is not set: add it to Research_Agent_V3/.env "
            "(see .env.example) to OCR PDF documents")
    payload = json.dumps({
        "file": base64.b64encode(path.read_bytes()).decode("ascii"),
        "fileType": 0,  # 0 = PDF, 1 = image
    }).encode("utf-8")

    for attempt in range(_MAX_RETRIES):
        try:
            req = urllib.request.Request(
                f"{PADDLE_OCR_BASE_URL}/layout-parsing",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=PADDLE_OCR_TIMEOUT) as resp:
                result = json.load(resp)
            break
        except OSError as e:
            if attempt < _MAX_RETRIES - 1:
                print(f"[PaddleOCR-VL] error, retrying: {e}")
                time.sleep(_RETRY_DELAY * (attempt + 1))
                continue
            raise

    if result.get("errorCode"):
        raise RuntimeError(f"PaddleOCR-VL returned errorCode={result.get('errorCode')}: {result.get('errorMsg')}")

    return (result.get("result") or {}).get("layoutParsingResults") or []


def run_ocr(file_path: str | Path) -> list[dict]:
    """Stage 1: OCR a whole PDF via PaddleOCR-VL in a single call. Returns
    the raw per-page results -- pass them to describe_images() to resolve
    images into a finished DocumentContent."""
    path = Path(file_path)
    print(f"[PaddleOCR-VL] Uploading '{path.name}'...")
    raw_pages = _run_layout_parsing(path)
    print(f"[PaddleOCR-VL] Done -- {len(raw_pages)} page(s) returned.")
    return raw_pages


# --- Stage 2: image/table description -- Gemini vision --------------------

def _image_unit_inputs(args: dict) -> dict:
    """The traced fields of one image description (evals/records.py reads
    these). Not the image: the eval loads it from the OCR cache by
    (pdf_hash, page_number, image_id), keeping each trace small."""
    return {"report": args.get("report_name", ""), "ticker": (args.get("report_name") or "").split(" - ", 1)[0],
            "source_uri": args.get("source_uri", ""), "pdf_hash": args.get("pdf_hash", ""),
            "page_number": args.get("page_number"), "image_id": args.get("image_id", ""),
            "image_b64_chars": len(args.get("image_b64") or "")}


@unit("v3.image", inputs=_image_unit_inputs, outputs=lambda description: {"description": description})
def _describe_image(image_b64: str, image_id: str, report_name: str = "", page_number: int | None = None,
                    source_uri: str = "", pdf_hash: str = "", stage: str = "Describing Images") -> str:
    """`page_number`, `source_uri` and `pdf_hash` are only recorded in the
    trace, so the eval can find this image again. `stage` is the token
    tracker's label: the eval regression check passes "Eval regression"."""
    prompt = (
        "You are analysing an image extracted from a corporate annual report page. "
        "First, decide whether it carries any DATA or INFORMATIONAL CONTENT worth recording -- "
        "a chart, graph, table, metric, diagram, or figure with real facts -- or whether it is "
        "purely DECORATIVE: a section divider, chapter/pillar number graphic, icon, logo, stock "
        "photo, background texture, or stylised shape used for visual layout rather than to "
        "convey information. A decorative image can still contain a short label, word, or digit "
        "-- the presence of text or a number alone does NOT make it informative. Judge by "
        "whether removing the image would lose any actual data or findings.\n\n"
        "If it is DECORATIVE, respond with EXACTLY: 'Decorative graphic -- no data.' and nothing "
        "else -- do not describe its colors, shapes, layout, or any text/numbers it contains.\n\n"
        "If the image is too blurry, low-resolution, cropped, garbled, or otherwise illegible to "
        "make out its actual content with confidence, respond with EXACTLY: 'Image unclear -- "
        "cannot reliably describe.' and nothing else. Do not guess.\n\n"
        "Otherwise, describe all visible data, charts, graphs, metrics, figures, and key "
        "information in detail. If the image is a chart or graph, extract the exact values shown. "
        "If the image is a table, read it carefully cell by cell and transcribe it as a markdown "
        "table with EVERY row and EVERY column: each column header (including period columns such "
        "as 2025 and 2024, and the unit, e.g. $'000), each row label and every value under its right "
        "column, in the table's order. Don't skip, merge or summarise rows or columns. "
        "If the segments being represented are unclear, do not guess -- simply describe the visual "
        "elements and their relationships."
    )

    for attempt in range(_MAX_RETRIES):
        try:
            print(f"  [Gemini Vision] -> sending {image_id!r}...")
            description, elapsed, _ = generate_vision(
                VISION_MODEL, prompt, image_b64, stage=stage, report=report_name
            )
            print(f"  [Gemini Vision] <- done {image_id!r} ({elapsed:.1f}s)")
            return description
        except OSError as e:
            if attempt < _MAX_RETRIES - 1:
                print(f"  [Gemini Vision] error on {image_id!r}, retrying: {e}")
                time.sleep(_RETRY_DELAY * (attempt + 1))
                continue
            raise


@dataclass
class _PendingPage:
    page_number: int
    markdown: str
    descriptions: dict[str, str] = field(default_factory=dict)
    remaining: int = 0
    has_tables: bool = False


_IMG_TAG_RE = re.compile(r'<img\s+[^>]*?src="([^"]+)"[^>]*/?>')


def _finalize_page(pending: _PendingPage) -> PageContent | None:
    """The page's text with each image tag replaced by its description as "[Figure: ...]"
    (dropped if it has none); None if the page ends up empty.
    """
    def replace_image(m: re.Match) -> str:
        """One image tag's replacement: its "[Figure: description]", or "" if not described."""
        description = pending.descriptions.get(m.group(1), "")
        return f"[Figure: {description}]" if description else ""

    text = _IMG_TAG_RE.sub(replace_image, pending.markdown).strip()
    if not text:
        return None
    return PageContent(page_number=pending.page_number, text=text, has_tables=pending.has_tables)


def _page_has_table(raw_page: dict) -> bool:
    """Whether the OCR found a table block on the raw page."""
    pruned = raw_page.get("prunedResult") or {}
    blocks = pruned.get("parsing_res_list") or []
    return any(b.get("block_label") == "table" for b in blocks)


def describe_images(raw_pages: list[dict], max_workers: int | None = None, report_name: str = "",
                    source_uri: str = "", pdf_hash: str = "") -> list[PageContent]:
    """Stage 2: resolve every page's image placeholders into text
    descriptions via Gemini vision. (Tables need no separate resolution --
    PaddleOCR-VL's markdown already has them inline.) `report_name` is
    logged against each call in the token-usage tracker (app/token_tracker.py);
    `source_uri` and `pdf_hash` are recorded in each `v3.image` trace."""
    max_workers = max_workers or IMAGE_DESCRIPTION_MAX_WORKERS
    pending: dict[int, _PendingPage] = {}
    finalized: list[PageContent] = []
    tasks: list[tuple[int, str, str]] = []  # (page_number, image_id, image_b64)

    for i, raw_page in enumerate(raw_pages):
        markdown = ((raw_page.get("markdown") or {}).get("text") or "").strip()
        if not markdown:
            continue

        image_map = (raw_page.get("markdown") or {}).get("images") or {}
        image_ids = [img_id for img_id in _IMG_TAG_RE.findall(markdown) if img_id in image_map]

        page_number = i + 1
        p = _PendingPage(
            page_number=page_number,
            markdown=markdown,
            remaining=len(image_ids),
            has_tables=_page_has_table(raw_page),
        )

        if not image_ids:
            result = _finalize_page(p)
            if result is not None:
                finalized.append(result)
            continue

        pending[page_number] = p
        tasks.extend((page_number, img_id, image_map[img_id]) for img_id in image_ids)

    if not tasks:
        finalized.sort(key=lambda pg: pg.page_number)
        return finalized

    print(f"[Gemini Vision] describing {len(tasks)} image(s) across {len(pending)} page(s), "
          f"{min(max_workers, len(tasks))} at a time...")

    done_count = 0
    with ThreadPool(max_workers=min(max_workers, len(tasks))) as ex:
        futures = {
            ex.submit(_describe_image, image_b64, img_id, report_name, page_number, source_uri, pdf_hash):
                (page_number, img_id)
            for page_number, img_id, image_b64 in tasks
        }
        for fut in as_completed(futures):
            page_number, img_id = futures[fut]
            p = pending[page_number]
            done_count += 1
            try:
                p.descriptions[img_id] = fut.result(timeout=180)
                print(f"[Gemini Vision] progress: {done_count}/{len(tasks)} image(s) described "
                      f"(page {page_number}, {img_id!r})")
            except Exception as e:
                print(f"  [Gemini Vision] WARNING: skipping {img_id!r} (page {page_number}): {e}")
                p.descriptions[img_id] = ""
            p.remaining -= 1
            if p.remaining == 0:
                result = _finalize_page(p)
                if result is not None:
                    finalized.append(result)

    print("[Gemini Vision] done.")
    finalized.sort(key=lambda pg: pg.page_number)
    return finalized
