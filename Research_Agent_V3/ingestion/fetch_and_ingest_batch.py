"""Batch driver: for every company in companies.csv, reads every supported
document under its folder in DOCS_ROOT_DIR (Data_Reports_for Agents/<folder>/
-- see app/config.py, app/companies.py) and runs the 3-stage ingestion
pipeline (parse/OCR -> resolve -> concept extraction) to build one OKF
bundle per company, citing every document it was built from. No SearXNG
lookup: unlike V1, nothing is searched or downloaded here -- every document
a bundle is built from must already be sitting in that folder, placed there
by hand. Skips tickers already ingested (unless --force), and logs +
continues past per-company failures.

Usage:
    python -m ingestion.fetch_and_ingest_batch
    python -m ingestion.fetch_and_ingest_batch --force
    python -m ingestion.fetch_and_ingest_batch --mode quick
    python -m ingestion.fetch_and_ingest_batch --mode smart
    python -m ingestion.fetch_and_ingest_batch --only QC7.SI
"""

import argparse
import datetime
import pathlib

from app.batch_tracker import log_batch_run
from app.companies import Company, read_companies
from app.config import BUILD_MODE, BUNDLE_DIR, COMPANIES_FILE, DOCS_ROOT_DIR
from app.tracing import agent_run
from ingestion.build_bundle import build_ticker_bundle
from ingestion.doc_parser import SUPPORTED_SUFFIXES, parse_document


def has_bundle(ticker: str, bundle_root_dir: pathlib.Path) -> bool:
    """A ticker counts as ingested once its bundle's index.md exists (moved
    here from V2's app/retrieval/bundle.py, which V3 doesn't have)."""
    return (bundle_root_dir / ticker.upper() / "index.md").exists()


def ingest_one(company: Company, mode: str = BUILD_MODE) -> None:
    """Runs the parse + concept-extraction pipeline for one company, over
    every supported document (SUPPORTED_SUFFIXES) sitting directly under
    DOCS_ROOT_DIR/<company.folder>/ -- all of them feed into the same
    bundle (see build_ticker_bundle's module docstring for how same-header
    content across documents gets merged rather than overwritten)."""
    folder = DOCS_ROOT_DIR / company.folder
    if not folder.exists():
        print(f"  no folder found at {folder} -- skipping")
        return

    files = sorted(p for p in folder.iterdir() if p.is_file())
    doc_paths = [p for p in files if p.suffix.lower() in SUPPORTED_SUFFIXES]
    for p in files:
        if p.suffix.lower() not in SUPPORTED_SUFFIXES:
            print(f"  skipping unsupported file type: {p.name}")

    if not doc_paths:
        print(f"  no supported documents found under {folder} -- skipping")
        return

    contents = []
    for doc_path in doc_paths:
        print(f"  [parse] {doc_path.name}")
        contents.append(parse_document(doc_path))

    print(f"  [build_bundle] {company.folder} -> {company.ticker} "
          f"({len(contents)} document(s), mode={mode})")
    build_ticker_bundle(company.ticker, contents, company_name=company.company_name, mode=mode)


def run_batch(
    companies_file: pathlib.Path, force: bool, mode: str = BUILD_MODE, only: set[str] | None = None,
) -> None:
    """Ingest every company in `companies_file` (or only the tickers in `only`) and build its
    bundle in `mode`, skipping companies already ingested unless `force`. Paid (OCR and
    Gemini). Logs the batch (counts, duration) to data/batch_log.xlsx.
    """
    companies = read_companies(companies_file)

    if only:
        matched = {c.ticker for c in companies if c.ticker in only}
        unmatched = only - matched
        if unmatched:
            print(f"--only: no match in {companies_file.name} for: {', '.join(sorted(unmatched))}")
        companies = [c for c in companies if c.ticker in only]

    print(f"{len(companies)} compan{'y' if len(companies) == 1 else 'ies'} to process (mode={mode}).")

    start = datetime.datetime.now()
    succeeded = skipped = failed = 0

    for company in companies:
        if not force and has_bundle(company.ticker, BUNDLE_DIR):
            print(f"[skip] {company.ticker}: already ingested")
            skipped += 1
            continue

        print(f"[ingest] {company.ticker} ({company.company_name}) <- {company.folder}/...")
        try:
            ingest_one(company, mode=mode)
        except Exception as e:
            print(f"  failed: {e}")

        # Success is judged by the bundle now existing, rather than
        # ingest_one returning a status -- has_bundle is already the
        # established check this module uses (see the skip branch above),
        # and it also correctly counts the "no documents found" early-return
        # path as a failure without ingest_one needing its own return
        # contract.
        if has_bundle(company.ticker, BUNDLE_DIR):
            succeeded += 1
        else:
            failed += 1

    end = datetime.datetime.now()
    print(f"Batch done in {end - start} -- {succeeded} succeeded, {skipped} skipped, {failed} failed.")
    log_batch_run(
        start, end, companies_file.name,
        reports=[c.ticker for c in companies],
        succeeded=succeeded, skipped=skipped, failed=failed,
    )


def main() -> None:
    """Command line: ingest the companies file (--only, --force, --mode)."""
    parser = argparse.ArgumentParser(
        description="Ingest every company's documents from Data_Reports_for Agents/ and build OKF bundles"
    )
    parser.add_argument(
        "companies_file", type=pathlib.Path, nargs="?", default=COMPANIES_FILE,
        help=f"companies.csv-style file (default: {COMPANIES_FILE})",
    )
    parser.add_argument("--force", action="store_true", help="Re-ingest even if already indexed")
    parser.add_argument(
        "--mode", choices=["quick", "smart", "smart_watchlist_only"], default=BUILD_MODE,
        help="quick: no LLM, split by markdown headings. smart: LLM, open-ended concepts + checklist "
             "headers. smart_watchlist_only (default): LLM, checklist headers only. "
             "See ingestion/build_bundle.py's module docstring.",
    )
    parser.add_argument(
        "--only", type=str, default=None,
        help="Comma-separated tickers to process, e.g. QC7.SI -- restricts to this subset of "
             "companies_file instead of running all of it.",
    )
    args = parser.parse_args()
    only = {t.strip().upper() for t in args.only.split(",") if t.strip()} if args.only else None
    run_batch(args.companies_file, args.force, mode=args.mode, only=only)


if __name__ == "__main__":
    with agent_run("Research_Agent_V3"):  # LangSmith root run (app/tracing.py)
        main()
