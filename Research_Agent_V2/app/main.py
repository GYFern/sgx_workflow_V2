# activate virtual environment (shared with Research_Agent, not duplicated here)
# ..\.venv_invest\Scripts\Activate.ps1

"""Single entrypoint for the Research agent.

Usage:
    python -m app.main
    python -m app.main --only QC7.SI
"""

import argparse

from app.config import COMPANIES_FILE, REPORT_OUT_DIR, REPORT_YEARS
from app.research_report import generate_reports


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate research reports for companies in companies.csv")
    parser.add_argument(
        "--only", type=str, default=None,
        help="Comma-separated tickers to process, e.g. QC7.SI -- restricts to this subset of "
             "COMPANIES_FILE instead of generating a report for every company in it.",
    )
    args = parser.parse_args()
    only = {t.strip().upper() for t in args.only.split(",") if t.strip()} if args.only else None
    generate_reports(COMPANIES_FILE, REPORT_YEARS, REPORT_OUT_DIR, only=only)


if __name__ == "__main__":
    main()
