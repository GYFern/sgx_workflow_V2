"""Writes a summary report from an llm classification run: for every
question, one coherent prose summary built from the chunks the llm sorted
under it, with footnote numbers after each claim and the matching sources
listed once, under the answer.

The model cites chunks by number ([3]); here, in code, those become
footnotes [1], [2]... (numbered in order of first use) pointing at a real
"Doc, p. N" link in the list below the answer -- so a footnote can never
point at a page the model invented; an unknown number is dropped.

Usage (from summary_agent/):
    python -m app.summarise --only QC7.SI                       # latest run with llm labels
    python -m app.summarise --only QC7.SI --run 2026-10-06_174430
"""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from app.chunks import bundle_built_at, list_tickers, load_concepts
from app.config import BUNDLE_DIR, OTHERS_ID, OUTPUT_DIR, SUMMARY_MODEL
from app.docx_report import write_docx_beside
from app.llm import generate_structured
from app.quant import quant_section
from app.questions import Question, load_header_questions
from app.tracing import agent_run, unit

NO_EVIDENCE_MARKER = "NO_EVIDENCE"

_SYSTEM_PROMPT = f"""
You are an investment research analyst writing one section of a
due-diligence report on a company. Answer the question using ONLY the
numbered source chunks provided -- no outside knowledge, and no inference
beyond what the chunks state.

Write coherent, flowing prose (one to three paragraphs) that synthesises
across the chunks rather than summarising them one by one. Preserve
concrete figures, names, dates and percentages exactly as given.

STAY CLOSE TO THE CHUNKS' OWN WORDS. As a rule of thumb, use the words and
phrases the chunks use, and keep their nuance:
- Don't overgeneralise. Keep every qualifier the source gives a statement:
  "mainly", "most", "some", "about", "expected to", "as at <date>",
  "excluding X", the period, segment or property a figure applies to. Never
  widen a statement: "mainly from the North Region" must not become
  "exclusively", "all" or "entirely"; a plan or forecast must not become a
  fact; one segment's, property's or year's figure must not read as the
  whole company's.
- Don't misrepresent through word choice. Don't swap the source's word for a
  stronger, weaker or differently loaded one: "declined" not "collapsed",
  "stable" not "strong", "plans to" not "will", "strategically located in
  suburban regions" not "located only in the suburbs".
- When you're unsure how to put something, quote or closely paraphrase the
  chunk rather than summarise it in your own terms.

CITE AS YOU GO: put the chunk number in square brackets immediately after
the sentence or clause it supports, e.g. "Revenue rose 8% [2]." or
"...across Singapore and Malaysia [1][4]." Every sentence that states a
fact must carry at least one citation. NEVER collect citations, a source
list, or a references section at the end -- citations belong only inline.

If the chunks answer the question only partly, write what they do show and
say plainly what they don't cover. If they don't help answer it at all,
set "summary" to exactly "{NO_EVIDENCE_MARKER}".

No headings and no bullet lists. A markdown table is allowed only if the
answer instructions ask for one, and each row must still carry its
citation.
""".strip()


class _SummaryOut(BaseModel):
    summary: str


# --------------------------------------------------------------- inputs

def find_run(ticker: str, run: str | None) -> Path:
    """The named run, or the newest run for `ticker` that has llm labels."""
    ticker_dir = OUTPUT_DIR / ticker
    if run:
        path = ticker_dir / run
        if not (path / "llm" / "classifications.json").exists():
            raise FileNotFoundError(f"{path} has no llm/classifications.json -- run it with --method llm or both")
        return path
    runs = sorted(p for p in ticker_dir.glob("*") if (p / "llm" / "classifications.json").exists()) if ticker_dir.exists() else []
    if not runs:
        raise FileNotFoundError(f"No llm classification run for {ticker} under {ticker_dir} -- "
                                f"run `python -m app.main --only {ticker}` first")
    return runs[-1]


def _recorded_bundle_built(run_dir: Path) -> str | None:
    """The bundle build time recorded in a classification run's llm/index.md (None if absent)."""
    index = run_dir / "llm" / "index.md"
    m = re.search(r"Source bundle built: ([\d-]+ [\d:]+)", index.read_text(encoding="utf-8")) if index.exists() else None
    return m.group(1) if m else None


def load_rows(ticker: str, run_dir: Path) -> list[dict]:
    """The run's llm labels, each with its chunk's text and link. Runs made
    before classifications.json stored chunk text fall back to the live
    bundle -- with a warning if that bundle has been rebuilt since."""
    rows = json.loads((run_dir / "llm" / "classifications.json").read_text(encoding="utf-8"))
    if all("text" in r for r in rows):
        return rows

    bundle_dir = BUNDLE_DIR / ticker
    recorded, current = _recorded_bundle_built(run_dir), f"{bundle_built_at(bundle_dir):%Y-%m-%d %H:%M:%S}"
    if recorded != current:
        print(f"  WARNING: this run classified a bundle built {recorded}, but the live bundle was built "
              f"{current} -- chunk numbers may not line up; re-run the classification")
    chunks = {(c.path.name, ch.index): ch for c in load_concepts(bundle_dir) for ch in c.chunks}
    for r in rows:
        ch = chunks.get((r["concept_file"], r["chunk_index"]))
        r["text"], r["link"] = (ch.text, ch.link) if ch else ("", "")
    return [r for r in rows if r["text"]]


def company_name(ticker: str) -> str:
    """Research_Agent_V3 titles each bundle's root index.md with the company name."""
    index = BUNDLE_DIR / ticker / "index.md"
    if index.exists():
        for line in index.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                return line[2:].strip()
    return ticker


# -------------------------------------------------------------- writing

_CITE_RE = re.compile(r"(?:\s*\[\d+(?:\s*[,;]\s*\d+)*\])+")
# Only a bare "Sources:"/"References" heading line and what follows it --
# never a sentence that merely starts with "Sources of revenue...".
_TRAILING_SOURCES_RE = re.compile(
    r"\n+[ \t]*(?:#+[ \t]*)?(?:\*\*)?(?:sources?|references?)(?:\*\*)?[ \t]*:?(?:\*\*)?[ \t]*\n.*\Z",
    re.IGNORECASE | re.DOTALL,
)


def _cite_label(r: dict) -> str:
    """A chunk row's citation label, e.g. "AR 2025.pdf, p. 12"."""
    return f"{r['document'] + ', ' if r['document'] else ''}p. {r['page']}"


def render_citations(summary: str, chunks: list[dict]) -> tuple[str, list[str]]:
    """Swap the model's chunk-number markers for footnote numbers, and build
    the matching source list. Returns (text with superscript
    "<sup>[1]</sup>", "<sup>[1, 3]</sup>"... markers,
    ["[Doc, p. N](link)", ...] where entry i is footnote i+1).

    Footnotes are numbered per answer in order of first use, one per
    distinct (document, page) -- two chunks from the same page share a
    footnote. Out-of-range chunk numbers are dropped, so a footnote can only
    ever point at a real page."""
    footnote_of: dict[tuple, int] = {}
    sources: list[str] = []

    def repl(m: re.Match) -> str:
        """Replace one group of chunk numbers like "[1, 3]" with footnote markers, adding new
        sources to the list.
        """
        nums: list[int] = []
        for n in (int(x) for x in re.findall(r"\d+", m.group(0))):
            if not 1 <= n <= len(chunks):
                continue
            r = chunks[n - 1]
            key = (r["document"], r["page"])
            if key not in footnote_of:
                sources.append(f"[{_cite_label(r)}]({r['link']})" if r["link"] else _cite_label(r))
                footnote_of[key] = len(sources)
            if footnote_of[key] not in nums:
                nums.append(footnote_of[key])
        # Superscript, attached to the word before it: "...the Company<sup>[1, 2]</sup>."
        return f"<sup>[{', '.join(map(str, sorted(nums)))}]</sup>" if nums else ""

    text = _TRAILING_SOURCES_RE.sub("", summary.strip())  # the model's own list, if any -- ours replaces it
    return _CITE_RE.sub(repl, text), sources


def format_sources(sources: list[str]) -> list[str]:
    """The footnote list printed under an answer."""
    return ["**Sources**", ""] + [f"{i}. {s}" for i, s in enumerate(sources, start=1)]


def _unit_inputs(args: dict) -> dict:
    """The traced fields of one summary answer (evals/records.py reads
    these): the question and every chunk it was written from."""
    q = args["question"]
    return {"ticker": args["ticker"], "company": args["company"], "question_id": q.id, "question": q.text,
            "instructions": q.instructions or "",
            "chunks": [{"n": i, "document": r.get("document", ""), "page": r.get("page"), "link": r.get("link", ""),
                        "text": r.get("text", "")} for i, r in enumerate(args["chunks"], start=1)]}


def _unit_outputs(result: tuple[str, list[str]]) -> dict:
    """The traced output of one summary (the summary.answer unit): its answer and sources."""
    text, sources = result
    return {"answer": text, "sources": sources}


@unit("summary.answer", inputs=_unit_inputs, outputs=_unit_outputs)
def summarise_question(company: str, ticker: str, question: Question, chunks: list[dict]) -> tuple[str, list[str]]:
    """Write a cited answer to `question` from the `chunks` classified under it (rows with
    document, page, link, text). One Gemini call. Returns (answer markdown with footnote
    markers, source labels); a no-evidence note and [] if the chunks don't answer it.
    """
    blocks = "\n\n".join(f"[{i}] ({_cite_label(r)})\n{r['text']}" for i, r in enumerate(chunks, start=1))
    user_content = (
        f"COMPANY: {company} ({ticker})\n\n"
        f"--- QUESTION ---\n{question.text}\n\n"
        + (f"--- ANSWER INSTRUCTIONS ---\n{question.instructions}\n\n" if question.instructions else "")
        + f"--- SOURCE CHUNKS ({len(chunks)}) ---\n\n{blocks}"
    )
    out = generate_structured(
        SUMMARY_MODEL, _SYSTEM_PROMPT, user_content, _SummaryOut,
        stage="Writing Summary", report=ticker, question=question.text,
    )
    if out.summary.strip() == NO_EVIDENCE_MARKER:
        return "_The classified chunks don't answer this question._", []
    return render_citations(out.summary, chunks)


def write_report(ticker: str, run: str | None = None) -> Path:
    """Write llm/summary_report.md (and .docx) for `ticker` from its classification `run`
    (default: the newest with llm labels): one cited answer per question, plus quantitative
    indicators from yfinance. Paid (one Gemini call per question). Returns the .md path.
    """
    run_dir = find_run(ticker, run)
    rows = load_rows(ticker, run_dir)
    header_questions = load_header_questions()
    company = company_name(ticker)
    started = datetime.now()
    print(f"[{ticker}] summarising {run_dir.name}/llm ({len(rows)} labelled chunk(s))")

    lines = [
        f"# {company} ({ticker}) — summary report",
        "",
        f"_Generated: {started:%Y-%m-%d %H:%M:%S} · Model: {SUMMARY_MODEL} · "
        f"From classification run {run_dir.name} (llm) · "
        f"Source bundle built: {_recorded_bundle_built(run_dir) or 'unknown'}_",
        "",
    ]
    print("  fetching quantitative indicators (yfinance)...")
    lines += quant_section(ticker) + ["---", ""]
    for header, questions in header_questions.items():
        lines += [f"## {header}", ""]
        for q in questions:
            members = [r for r in rows if r["question_id"] == q.id]
            lines += [f"### {q.text}", ""]
            if not members:
                lines += ["_No chunks were classified under this question._", ""]
                continue
            # Every chunk the llm classified under this question -- the
            # classification already did the relevance filtering.
            print(f"  {q.id}: {len(members)} chunk(s)")
            try:
                text, sources = summarise_question(company, ticker, q, members)
            except Exception as e:
                text, sources = f"_Error summarising this question: {e}_", []
            lines += [text, ""]
            if sources:
                lines += format_sources(sources) + [""]
            note = f"_Based on all {len(members)} chunk(s) classified under this question."
            if not sources and not text.startswith("_"):
                note += " ⚠ The summary came back without citations — verify before relying on it."
            lines += [note + "_", ""]

    others = sum(r["question_id"] == OTHERS_ID for r in rows)
    lines += [f"_{others} chunk(s) were classified as Others and aren't summarised._", ""]

    path = run_dir / "llm" / "summary_report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    docx_path = write_docx_beside(path)  # same report as a Word document, for reading
    print(f"  -> {path}" + (f"\n  -> {docx_path}" if docx_path else ""))
    return path


def main() -> None:
    """Command line: write the summary report for each ticker (--only, --run)."""
    parser = argparse.ArgumentParser(description="Write a cited summary per question from an llm classification run")
    parser.add_argument("--only", type=str, default=None, help="Comma-separated tickers (default: every bundle)")
    parser.add_argument("--run", type=str, default=None,
                        help="Classification run folder name, e.g. 2026-10-06_174430 (default: newest with llm labels)")
    args = parser.parse_args()
    tickers = sorted({t.strip().upper() for t in args.only.split(",") if t.strip()}) if args.only else list_tickers()
    for ticker in tickers:
        try:
            write_report(ticker, args.run)
        except FileNotFoundError as e:
            print(f"[{ticker}] {e}")


if __name__ == "__main__":
    with agent_run("summary_agent"):  # LangSmith root run (app/tracing.py)
        main()
