"""Download the latest annual report for search_agent's top-ranked companies.

    python -m app.main                  # top TOP_N from the newest search_agent run
    python -m app.main --only C09.SI    # just these tickers (comma-separated; need not be flagged)
"""

import argparse
import csv
import datetime
import pathlib
import re

from . import config
from .finder import PROMPTS, ask_gemini, find_candidates
from .tracing import agent_run, unit
from .verify import check, download

_MANIFEST_COLUMNS = ["rank", "ticker", "company", "folder", "status", "fiscal_year", "pages", "saved_to",
                     "source_url", "gemini_tokens", "notes"]


def _read_csv(path: pathlib.Path) -> list[dict]:
    """The rows of the CSV at `path` as dicts keyed by its header."""
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def folder_name(company: str) -> str:
    """Short folder name in the style of the existing ones ("Q&M", "QAF")."""
    name = re.sub(r"Real Estate Investment Trust", "REIT", company, flags=re.I)
    name = re.sub(r"\((?:Holdings|Singapore)\)", "", name)
    name = re.sub(r"\b(Limited|Ltd\.?|Holdings|Corporation|Public Company|Group)\b", "", name, flags=re.I)
    name = re.sub(r'[\\/:*?"<>|.,]', "", name)
    return " ".join(name.split())


def pick_companies(only: set[str] | None) -> tuple[pathlib.Path, list[dict]]:
    """The companies to fetch reports for, from search_agent's newest flagged.csv: all of
    them by rank, or just the tickers in `only` (unflagged ones named from Yahoo).
    Returns (that flagged.csv's path, the rows). Exits if there's no search run.
    """
    runs = sorted(config.SEARCH_AGENT_OUTPUT_DIR.glob("*/flagged.csv"))
    if not runs:
        raise SystemExit(f"No search_agent run found in {config.SEARCH_AGENT_OUTPUT_DIR}")
    rows = sorted(_read_csv(runs[-1]), key=lambda r: int(r["rank"]))
    if only:
        picked = [r for r in rows if r["ticker"] in only]
        # Tickers a person added that the screen didn't flag: name from Yahoo.
        for ticker in sorted(only - {r["ticker"] for r in picked}):
            name = _yahoo_name(ticker)
            if name:
                picked.append({"rank": "-", "ticker": ticker, "name": name})
            else:
                print(f"  {ticker}: not in the screen and Yahoo has no name for it; skipped")
        return runs[-1], picked
    tracked = {r["ticker"] for r in _read_csv(config.TRACKED_CSV)} if config.TRACKED_CSV.exists() else set()
    return runs[-1], [r for r in rows if r["ticker"] not in tracked][:config.TOP_N]


def _yahoo_name(ticker: str) -> str:
    """The company's name on Yahoo Finance ("" if unavailable)."""
    try:
        import yfinance as yf
        info = yf.Ticker(ticker).info
        return info.get("longName") or info.get("shortName") or ""
    except Exception:
        return ""


def _website(ticker: str) -> str:
    """The company's website on Yahoo Finance ("" if unavailable)."""
    try:
        import yfinance as yf
        return yf.Ticker(ticker).info.get("website") or ""
    except Exception:
        return ""


def _unit_outputs(result: dict) -> dict:
    """The traced output of one company's fetch (the extraction.company unit)."""
    return {k: result.get(k, "") for k in ("status", "fiscal_year", "pages", "folder", "saved_to", "source_url",
                                           "notes", "gemini_tokens")}


@unit("extraction.company", inputs=lambda a: {"ticker": a["row"]["ticker"], "company": a["row"]["name"],
                                              "rank": a["row"].get("rank", "")},
      outputs=_unit_outputs)
def fetch_report(row: dict) -> dict:
    """Find and download one company's latest annual report: ask Gemini (with Google Search)
    for candidate links, check each PDF, and save the best to its folder under
    Data_Reports_for Agents/. Paid (Gemini + grounding). Returns the manifest row (status
    "downloaded", "already had it" or "not found", fiscal year, pages, notes, tokens).
    """
    name, ticker = row["name"], row["ticker"]
    website = _website(ticker)
    code = ticker.removesuffix(".SI")
    # The folder is recorded even when nothing is found, so a person (or the
    # orchestrator) knows where to put a report uploaded by hand.
    result = {"rank": row["rank"], "ticker": ticker, "company": name, "folder": folder_name(name),
              "status": "not found", "gemini_tokens": 0, "notes": ""}
    pdf_cache: dict[str, bytes] = {}
    best, rejected = None, []

    for round_no in range(len(PROMPTS)):
        _, sources, tokens = ask_gemini(name, code, round_no, website)
        result["gemini_tokens"] += tokens
        candidates = find_candidates(sources, pdf_cache)
        print(f"  round {round_no + 1}: {len(sources)} sources -> {len(candidates)} candidate PDFs")
        for cand in candidates[:config.MAX_DOWNLOADS_PER_COMPANY]:
            data = download(cand.url, pdf_cache)
            if data is None:
                rejected.append("download failed")
                continue
            # Score 3+ means the link's filename or text says "annual report".
            checked = check(data, name, cand.year_hint, link_says_report=cand.score >= 3)
            if not checked.ok:
                rejected.append(checked.reason)
                continue
            # Same year: keep the longer file. SGX filings are sometimes split
            # into parts (CapitaLand Investment's SGX copy is 102 pages, its
            # website copy 202).
            if best is None or (checked.fiscal_year, checked.pages) > (best[1].fiscal_year, best[1].pages):
                best = (cand, checked)
        # Candidates are newest-first, so a verified report for last year or
        # later is the latest one; only search SGX if that wasn't reached.
        if best and best[1].fiscal_year >= datetime.date.today().year - 1:
            break

    if best is None:
        result["notes"] = "; ".join(sorted(set(rejected))) or "no candidate PDFs in the search results"
        return result

    cand, checked = best
    folder = result["folder"]
    dest = config.DOCS_ROOT_DIR / folder / f"{folder}_{checked.fiscal_year or 'latest'}_AR.pdf"
    if dest.exists():
        result["status"] = "already had it"
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(checked.data)
        result["status"] = "downloaded"
    result.update(fiscal_year=checked.fiscal_year or "", pages=checked.pages, saved_to=str(dest),
                  source_url=cand.url, notes=checked.reason if checked.reason != "ok" else "")
    return result


def write_outputs(run_dir: pathlib.Path, source_run: pathlib.Path, results: list[dict]) -> None:
    """Write the run's manifest.csv, companies_to_add.csv (companies with a report) and
    report.md to `run_dir`. `source_run` is the flagged.csv the companies came from.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    with open(run_dir / "manifest.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=_MANIFEST_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(results)

    # Rows in Research_Agent_V3/companies.csv's format, ready to paste in
    # when you decide to research these companies.
    with open(run_dir / "companies_to_add.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["folder", "ticker", "company_name"])
        for r in results:
            if r.get("saved_to"):  # only companies with a report to ingest
                w.writerow([r["folder"], r["ticker"], r["company"]])

    lines = [f"# Annual report downloads — {run_dir.name}", "",
             f"Companies from search_agent run `{source_run.parent.name}`.", "",
             "| # | Ticker | Company | Status | FY | Pages | Saved to |", "|---|---|---|---|---|---|---|"]
    for r in results:
        saved = pathlib.Path(r["saved_to"]).relative_to(config.DOCS_ROOT_DIR.parent).as_posix() if r.get("saved_to") else ""
        status = r["status"] + (f" ({r['notes']})" if r.get("notes") else "")
        lines.append(f"| {r['rank']} | {r['ticker']} | {r['company']} | {status} | "
                     f"{r.get('fiscal_year', '')} | {r.get('pages', '')} | {saved} |")
    total = sum(r["gemini_tokens"] for r in results)
    lines += ["", f"Gemini tokens used: {total:,} ({config.EXTRACTION_MODEL}, with Google Search grounding).", ""]
    (run_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    """Command line: fetch the annual report of each flagged company (--only to limit)."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="comma-separated tickers, e.g. C09.SI,5E2.SI")
    args = parser.parse_args()
    if not config.GOOGLE_API_KEY:
        raise SystemExit("GOOGLE_API_KEY is not set (looked in extraction_data_agent/.env and Research_Agent_V3/.env)")

    only = {t.strip().upper() for t in args.only.split(",")} if args.only else None
    source_run, companies = pick_companies(only)
    print(f"{len(companies)} companies from {source_run}")

    results = []
    for row in companies:
        print(f"[{row['rank']}] {row['ticker']} {row['name']}")
        try:
            result = fetch_report(row)
        except Exception as e:  # one company's failure shouldn't stop the rest
            result = {"rank": row["rank"], "ticker": row["ticker"], "company": row["name"],
                      "status": "error", "gemini_tokens": 0, "notes": f"{e.__class__.__name__}: {e}"}
        print(f"  -> {result['status']} {result.get('fiscal_year', '')} {result.get('notes', '')}")
        results.append(result)

    run_dir = config.OUTPUT_DIR / datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    write_outputs(run_dir, source_run, results)
    print(f"-> {run_dir}")


if __name__ == "__main__":
    with agent_run("extraction_data_agent"):  # LangSmith root run (app/tracing.py)
        main()
