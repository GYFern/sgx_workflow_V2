"""Reads companies.csv -- V2's company registry, replacing tickers.txt /
tickers_sti.csv as the single driver for both ingestion
(ingestion/fetch_and_ingest_batch.py) and report generation (app/main.py).

Three columns:
- folder: the company's subfolder name under DOCS_ROOT_DIR
  (Data_Reports_for Agents/<folder>/) -- ingestion reads every document in
  there to build that company's bundle.
- ticker: the Yahoo Finance symbol (e.g. "QC7.SI") -- used for the
  quantitative section (mcp_servers/yfinance_server.py) and as the bundle's
  key (data/bundles/<TICKER>/), unchanged from V1.
- company_name: display name, used directly rather than resolved via
  yfinance at run time.
"""

import csv
import pathlib
from dataclasses import dataclass


@dataclass
class Company:
    folder: str
    ticker: str
    company_name: str


def read_companies(path: pathlib.Path) -> list[Company]:
    with open(path, encoding="utf-8", newline="") as f:
        return [
            Company(
                folder=row["folder"].strip(),
                ticker=row["ticker"].strip().upper(),
                company_name=row["company_name"].strip(),
            )
            for row in csv.DictReader(f)
            if row["folder"].strip()
        ]
