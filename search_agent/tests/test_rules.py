"""Are the Right Valuation rules applied correctly? (evals: "Search -- rules
applied correctly"). Every quote is made up; thresholds come from
app/config.py, so a changed threshold changes what the boundary tests use.
"""

import os

import pytest
from langsmith import testing as t

from app import config, screener

# One LangSmith dataset for these tests, named like the eval datasets (dev and prod never mix).
SUITE = f"{os.environ.get('LANGSMITH_PROJECT', 'sgx-workflow-v2')}-search.rules"
langsmith = pytest.mark.langsmith(test_suite_name=SUITE)


def quote(**over) -> dict:
    """A quote meeting no criterion, with every field evaluate() reads.
    trailingPegRatio is present, so evaluate() never calls Yahoo for it."""
    q = {"symbol": "TEST.SI", "longName": "Test Ltd", "shortName": "TEST LTD", "quoteType": "EQUITY",
         "currency": "SGD", "regularMarketPrice": 1.0, "fiftyTwoWeekLow": 0.5, "fiftyTwoWeekHigh": 1.5,
         "trailingPE": 20.0, "trailingPegRatio": 2.0, "bookValue": 0.5, "book_fx": 1.0,
         "dividendYield": 2.0, "market_cap_sgd": 1e9, "traded_value_sgd": 1e6}
    q.update(over)
    return q


def _log(row: dict, **extra) -> None:
    """Record a screened row's ratios, criteria met and score (plus `extra`) as the test's
    outputs in LangSmith.
    """
    t.log_outputs({k: row.get(k) for k in ("pe", "peg", "pb", "range_52w", "div_yield", "criteria_met", "score")}
                  | extra)


@langsmith
def test_baseline_quote_meets_nothing():
    """The neutral test quote meets no criterion and scores 0."""
    row = screener.evaluate(quote())
    assert row["criteria_met"] == [] and row["score"] == 0


# --------------------------------------------------------------- each rule

@langsmith
@pytest.mark.parametrize("trailing_pe, expected_pe, met", [
    (15.0, 15.0, True),      # boundary: P/E <= 15 is desirable
    (14.99, 14.99, True),
    (15.01, 15.01, False),
    (0.0, None, False),      # P/E <= 0 excluded
    (-4.0, None, False),
    (None, None, False),     # missing
])
def test_pe_rule(trailing_pe, expected_pe, met):
    """P/E: met at or under 15; P/E <= 0 or missing never meets it."""
    row = screener.evaluate(quote(trailingPE=trailing_pe))
    _log(row)
    assert row["pe"] == expected_pe
    assert ("pe" in row["criteria_met"]) is met


@langsmith
@pytest.mark.parametrize("peg, met", [(1.0, True), (0.4, True), (1.01, False), (-0.5, False), (None, False)])
def test_peg_rule(peg, met):
    """PEG: met when positive and at or under 1."""
    row = screener.evaluate(quote(trailingPegRatio=peg))
    _log(row)
    assert ("peg" in row["criteria_met"]) is met


@langsmith
@pytest.mark.parametrize("price, book, book_fx, expected_pb, met", [
    (1.0, 1.0, 1.0, 1.0, True),        # boundary: P/B <= 1
    (1.0, 2.0, 1.0, 0.5, True),
    (1.0, 0.8, 1.0, 1.25, False),
    # book value in the reporting currency (e.g. IDR) converted to the trading currency first:
    # 1.0 / (10_000 x 0.0001) = 1.0, not Yahoo's 1.0 / 10_000
    (1.0, 10_000.0, 0.0001, 1.0, True),
    (1.0, 1.0, None, None, False),     # no FX rate: no reliable P/B
    (1.0, -2.0, 1.0, None, False),     # negative book value
])
def test_pb_rule(price, book, book_fx, expected_pb, met):
    """P/B: price / book value (book converted to the trading currency first), met at or
    under 1; no FX rate or a negative book value gives no P/B.
    """
    row = screener.evaluate(quote(regularMarketPrice=price, bookValue=book, book_fx=book_fx))
    _log(row)
    assert row["pb"] == pytest.approx(expected_pb) if expected_pb is not None else row["pb"] is None
    assert ("pb" in row["criteria_met"]) is met


@langsmith
@pytest.mark.parametrize("price, low, high, expected_pos, met", [
    (1.0, 0.0, 2.0, 50.0, False),      # boundary: position < 50% is reasonable (strict)
    (0.99, 0.0, 2.0, 49.5, True),
    (1.0, 1.0, 2.0, 0.0, True),        # at the 52-week low
    (2.0, 1.0, 2.0, 100.0, False),     # at the 52-week high
    (1.0, 1.0, 1.0, None, False),      # high == low: no range
])
def test_range_52w_rule(price, low, high, expected_pos, met):
    """52-week range: the price's position from the low (0%) to the high (100%), met only
    under 50%; no position when high == low.
    """
    row = screener.evaluate(quote(regularMarketPrice=price, fiftyTwoWeekLow=low, fiftyTwoWeekHigh=high))
    _log(row)
    assert row["range_52w"] == pytest.approx(expected_pos) if expected_pos is not None else row["range_52w"] is None
    assert ("range_52w" in row["criteria_met"]) is met


@langsmith
@pytest.mark.parametrize("forward, trailing, expected, met", [
    (4.0, None, 4.0, True),            # boundary: yield >= 4% is good
    (3.99, None, 3.99, False),
    (None, 0.05, 5.0, True),           # no forward yield: trailing (a fraction) x 100
    (2.0, 0.05, 2.0, False),           # forward yield wins when both exist
    (None, None, None, False),
])
def test_div_yield_rule(forward, trailing, expected, met):
    """Dividend yield: the forward yield (else the trailing fraction x 100), met at or above 4%."""
    q = quote(dividendYield=forward)
    if trailing is not None:
        q["trailingAnnualDividendYield"] = trailing
    row = screener.evaluate(q)
    _log(row)
    assert row["div_yield"] == pytest.approx(expected) if expected is not None else row["div_yield"] is None
    assert ("div_yield" in row["criteria_met"]) is met


@langsmith
@pytest.mark.parametrize("currency, financial, trailing, book_fx, expected, met", [
    # Real quotes traced on 2026-10-26. Thai Bev (Y92.SI): Yahoo's trailing yield 142.53% is a THB
    # dividend over an SGD price; x the THB->SGD factor gives 5.35% (forward yield that day 5.74%).
    ("SGD", "THB", 1.4252874, 0.03756, 5.353, True),
    # NS8U.SI: an HKD dividend over a USD price, 54.76% -> 6.98% (forward 6.95%)
    ("USD", "HKD", 0.5476191, 0.127467, 6.98, True),
    ("SGD", "THB", 1.4253, None, None, False),   # no FX factor: no reliable trailing yield
    ("SGD", "SGD", 0.05, None, 5.0, True),       # same currency: used as is, no factor needed
])
def test_trailing_yield_converted_to_trading_currency(currency, financial, trailing, book_fx, expected, met):
    """The trailing-yield fallback is converted from the reporting to the trading currency
    (as P/B is), so a THB or HKD dividend over an SGD or USD price can't pass as a 50-140% yield."""
    q = quote(dividendYield=None, currency=currency, financialCurrency=financial, book_fx=book_fx,
              trailingAnnualDividendYield=trailing)
    row = screener.evaluate(q)
    _log(row, trailing_yield_from_yahoo=trailing * 100)
    assert row["div_yield"] == pytest.approx(expected, rel=0.01) if expected is not None else row["div_yield"] is None
    assert ("div_yield" in row["criteria_met"]) is met


# ------------------------------------------------------- score, flag, rank

@langsmith
def test_score_counts_criteria_in_order():
    """A quote meeting all five criteria lists them in order and scores 5."""
    row = screener.evaluate(quote(trailingPE=10.0, trailingPegRatio=0.8, bookValue=2.0, dividendYield=5.0,
                                  regularMarketPrice=1.0, fiftyTwoWeekLow=0.9, fiftyTwoWeekHigh=2.0))
    _log(row)
    assert row["criteria_met"] == ["pe", "peg", "pb", "range_52w", "div_yield"]
    assert row["score"] == 5


@langsmith
def test_shortlist_flags_min_criteria_and_ranks():
    """shortlist() keeps stocks with at least MIN_CRITERIA, ranked by score, then larger
    market cap.
    """
    rows = [{"ticker": "A", "score": config.MIN_CRITERIA - 1, "market_cap_sgd_b": 50.0},
            {"ticker": "B", "score": config.MIN_CRITERIA, "market_cap_sgd_b": 1.0},
            {"ticker": "C", "score": config.MIN_CRITERIA, "market_cap_sgd_b": 9.0},
            {"ticker": "D", "score": config.MIN_CRITERIA + 1, "market_cap_sgd_b": 0.5}]
    out = [r["ticker"] for r in screener.shortlist(rows)]
    t.log_outputs({"shortlist": out, "min_criteria": config.MIN_CRITERIA})
    # A is one criterion short; D has the most; B and C tie, so larger market cap first
    assert out == ["D", "C", "B"]


# ------------------------------------------------------------- the floors

@langsmith
@pytest.mark.parametrize("over, passes", [
    ({}, True),
    ({"market_cap_sgd": config.MIN_MARKET_CAP_SGD}, True),           # boundary: >= floor
    ({"market_cap_sgd": config.MIN_MARKET_CAP_SGD - 1}, False),
    ({"traded_value_sgd": config.MIN_TRADED_VALUE_SGD - 1}, False),
    ({"quoteType": "ETF"}, False),
    ({"shortName": "HKEX SDR"}, False),                              # excluded name markers
    ({"shortName": "XYZ 4.5% NCCPS"}, False),
])
def test_floors(over, passes):
    """The floors: equities only, market cap and traded value at or over the minimums,
    excluded name markers (SDR, preference shares) rejected.
    """
    result = screener.passes_floors(quote(**over))
    t.log_outputs({"passes_floors": result})
    assert result is passes


@langsmith
def test_annotate_converts_to_sgd(monkeypatch):
    """annotate() converts market cap and traded value to SGD, and book value from the
    financial currency to the trading currency.
    """
    monkeypatch.setattr(screener, "_fx_to_sgd", lambda currencies: {"SGD": 1.0, "USD": 1.35, "IDR": 0.0001})
    q = {"currency": "USD", "financialCurrency": "IDR", "regularMarketPrice": 2.0,
         "marketCap": 1_000_000_000, "averageDailyVolume3Month": 500_000}
    screener.annotate([q])
    t.log_outputs({k: q[k] for k in ("market_cap_sgd", "traded_value_sgd", "book_fx")})
    assert q["market_cap_sgd"] == pytest.approx(1.35e9)
    assert q["traded_value_sgd"] == pytest.approx(500_000 * 2.0 * 1.35)
    assert q["book_fx"] == pytest.approx(0.0001 / 1.35)     # IDR book value -> USD, the trading currency


# ------------------------------------------- when PEG is fetched from Yahoo

@langsmith
@pytest.mark.parametrize("other_hits, should_fetch", [
    (config.MIN_CRITERIA - 2, False),  # even with PEG it can't reach MIN_CRITERIA: skip the slow call
    (config.MIN_CRITERIA - 1, True),   # PEG could tip it over: fetch
])
def test_peg_fetched_only_when_it_can_matter(monkeypatch, other_hits, should_fetch):
    """PEG (a slow Yahoo call) is fetched only when it could lift the stock to MIN_CRITERIA."""
    calls = []

    class FakeTicker:
        def __init__(self, symbol):
            """A fake yfinance Ticker: records the call and returns a PEG of 0.5."""
            calls.append(symbol)
            self.info = {"trailingPegRatio": 0.5}
    monkeypatch.setattr(screener.yf, "Ticker", FakeTicker)
    meets = [dict(trailingPE=10.0), dict(bookValue=2.0), dict(dividendYield=5.0),
             dict(fiftyTwoWeekLow=0.9, fiftyTwoWeekHigh=2.0)]
    q = quote()
    for m in meets[:other_hits]:
        q.update(m)
    del q["trailingPegRatio"]   # as from the screener, which doesn't carry PEG
    row = screener.evaluate(q)
    t.log_outputs({"yahoo_called": bool(calls), "score": row["score"]})
    assert bool(calls) is should_fetch
