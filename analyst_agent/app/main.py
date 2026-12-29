# activate the shared virtual environment (in Investment_Workflow, two levels up)
# ..\..\.venv_invest\Scripts\Activate.ps1

"""Single entrypoint for the Analyst agent: analyses a summary_agent
summary report against Investment_Guidelines.docx (the right valuation,
numbers, management and business) and gives a holistic verdict.

Usage (from analyst_agent/):
    python -m app.main --only QC7.SI                 # newest summary report for the ticker
    python -m app.main --report <path/to/summary_report.md>
    python -m app.main                               # every ticker with a summary report
"""

import argparse
from datetime import datetime
from pathlib import Path

from app.analyse import analyse
from app.config import OUTPUT_DIR, SUMMARY_AGENT_DIR
from app.tracing import agent_run
from app.guidelines import load_guidelines
from app.report_parser import parse_summary_report
from app import writer


def latest_summary_report(ticker: str) -> Path | None:
    """The newest summary_report.md the summary agent wrote for `ticker`, or None."""
    reports = sorted((SUMMARY_AGENT_DIR / "output" / ticker).glob("*/llm/summary_report.md"))
    return reports[-1] if reports else None


def all_tickers() -> list[str]:
    """Every ticker with at least one summary report, sorted."""
    root = SUMMARY_AGENT_DIR / "output"
    return sorted(p.name for p in root.iterdir() if p.is_dir() and latest_summary_report(p.name)) if root.exists() else []


def run(report_path: Path) -> Path:
    """Analyse one summary report and write the analysis (paid: Gemini). Returns the
    analysis_report.md path.
    """
    report = parse_summary_report(report_path)
    started = datetime.now()
    print(f"[{report.ticker}] analysing {report_path}")
    analysis = analyse(report, load_guidelines())
    out = writer.write(analysis, OUTPUT_DIR / report.ticker / started.strftime("%Y-%m-%d_%H%M%S"), started)
    print(f"  verdict: {analysis.verdict_label} ({analysis.pillars_met} of 4 pillars met) -> {out}")
    return out


def main() -> None:
    """Command line: analyse --report <path>, or the latest report of each ticker (--only to limit)."""
    parser = argparse.ArgumentParser(description="Analyse summary reports against Investment_Guidelines.docx")
    parser.add_argument("--only", type=str, default=None, help="Comma-separated tickers (default: all with a summary report)")
    parser.add_argument("--report", type=Path, default=None, help="A specific summary_report.md to analyse")
    args = parser.parse_args()

    if args.report:
        run(args.report)
        return
    tickers = sorted({t.strip().upper() for t in args.only.split(",") if t.strip()}) if args.only else all_tickers()
    for ticker in tickers:
        path = latest_summary_report(ticker)
        if path is None:
            print(f"[{ticker}] no summary report under {SUMMARY_AGENT_DIR / 'output' / ticker} -- "
                  f"run summary_agent with --summarise first")
            continue
        run(path)


if __name__ == "__main__":
    with agent_run("analyst_agent"):  # LangSmith root run (app/tracing.py)
        main()
