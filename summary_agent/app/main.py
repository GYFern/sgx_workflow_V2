# activate the shared virtual environment (in Investment_Workflow, two levels up)
# ..\..\.venv_invest\Scripts\Activate.ps1

"""Single entrypoint for the Summary agent: sorts every chunk of each
Research_Agent_V3 concept file under the question (from questions_V2.yaml)
it best answers, or under "Others" -- and, with --summarise, writes a cited
prose summary per question from the llm labels (app/summarise.py).

Usage (from summary_agent/):
    python -m app.main --only QC7.SI                     # method llm (default)
    python -m app.main --only QC7.SI --summarise         # classify + summary report
    python -m app.main --only QC7.SI --method cross_encoder
    python -m app.main --only QC7.SI --method both       # both + comparison.md
    python -m app.main                                   # every bundle
"""

import argparse
from datetime import datetime
from pathlib import Path

from app.chunks import bundle_built_at, list_tickers, load_concepts
from app.classifiers import METHODS, Label, classify
from app.config import BUNDLE_DIR, OTHERS_ID, OUTPUT_DIR
from app.questions import load_header_questions
from app.summarise import write_report
from app import writer
from app.tracing import agent_run


def classify_ticker(ticker: str, methods: list[str]) -> Path | None:
    """Classify every chunk of `ticker`'s bundle under its questions with each of `methods`,
    writing the results (and comparison.md for both). Paid for "llm". Returns the run
    folder, or None if the ticker has no bundle.
    """
    bundle_dir = BUNDLE_DIR / ticker
    if not (bundle_dir / "index.md").exists():
        print(f"[{ticker}] no bundle at {bundle_dir} -- run Research_Agent_V3's ingestion first; skipping")
        return None

    header_questions = load_header_questions()
    concepts = load_concepts(bundle_dir)
    built = bundle_built_at(bundle_dir)
    started = datetime.now()
    run_dir = OUTPUT_DIR / ticker / started.strftime("%Y-%m-%d_%H%M%S")
    print(f"[{ticker}] {len(concepts)} concept(s), bundle built {built:%Y-%m-%d %H:%M:%S} -> {run_dir}")

    by_method = {}
    for method in methods:
        out_dir = run_dir / method
        out_dir.mkdir(parents=True, exist_ok=True)
        results = []
        for concept in concepts:
            # A concept whose title isn't a questions_V2.yaml header (e.g.
            # one from the research agent's open-ended "smart" BUILD_MODE) has no classes of its
            # own, so all of its chunks land in "others".
            questions = header_questions.get(concept.title, [])
            print(f"  [{method}] {concept.title}: {len(concept.chunks)} chunk(s), {len(questions)} question(s)")
            if questions:
                labels = classify(method, concept.title, questions, concept.chunks, report=ticker)
            else:
                labels = [Label(c.index, OTHERS_ID, reason="no questions for this concept") for c in concept.chunks]
            results.append((concept, questions, labels))
            writer.write_concept(out_dir, ticker, concept, questions, labels, method, started, built)
        writer.write_index(out_dir, ticker, results, method, started, built)
        writer.write_json(out_dir, results)
        by_method[method] = results
        print(f"  [{method}] -> {out_dir / 'index.md'}")

    if len(by_method) == 2:
        path = writer.write_comparison(run_dir, ticker, by_method["llm"], by_method["cross_encoder"])
        print(f"  comparison -> {path}")
    return run_dir


def main() -> None:
    """Command line: classify each ticker's bundle (--only, --method) and optionally write
    the summary report (--summarise).
    """
    parser = argparse.ArgumentParser(description="Sort Research_Agent_V3 concept chunks under the question each best answers")
    parser.add_argument("--only", type=str, default=None, help="Comma-separated tickers, e.g. QC7.SI (default: every bundle)")
    parser.add_argument("--method", choices=[*METHODS, "both"], default="llm",
                        help="llm: Gemini classifies chunks. cross_encoder: local bge-reranker scores + threshold. "
                             "both: run both and write comparison.md.")
    parser.add_argument("--summarise", action="store_true",
                        help="After classifying, write llm/summary_report.md (needs --method llm or both)")
    args = parser.parse_args()
    if args.summarise and args.method == "cross_encoder":
        parser.error("--summarise uses the llm labels -- use --method llm or both")

    tickers = sorted({t.strip().upper() for t in args.only.split(",") if t.strip()}) if args.only else list_tickers()
    methods = list(METHODS) if args.method == "both" else [args.method]
    for ticker in tickers:
        run_dir = classify_ticker(ticker, methods)
        if args.summarise and run_dir is not None:
            write_report(ticker, run_dir.name)


if __name__ == "__main__":
    with agent_run("summary_agent"):  # LangSmith root run (app/tracing.py)
        main()
