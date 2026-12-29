"""Pull the SGX universe from Yahoo's screener and test each stock against
the Right Valuation criteria."""

import yfinance as yf
from yfinance import EquityQuery as Q

from . import config
from .tracing import unit

CRITERIA = ("pe", "peg", "pb", "range_52w", "div_yield")
CRITERIA_LABELS = {
    "pe": f"P/E <= {config.PE_MAX:g}",
    "peg": f"PEG <= {config.PEG_MAX:g}",
    "pb": f"P/B <= {config.PB_MAX:g}",
    "range_52w": f"52w position < {config.RANGE_52W_MAX:g}%",
    "div_yield": f"Div yield >= {config.DIV_YIELD_MIN:g}%",
}


def _fx_to_sgd(currencies: set[str]) -> dict[str, float]:
    """Rate to SGD per currency; a currency Yahoo has no rate for is left out."""
    rates = {"SGD": 1.0}
    for cur in currencies - {"SGD", None}:
        try:
            rate = yf.Ticker(f"{cur}SGD=X").fast_info["last_price"]
        except Exception:
            continue
        if isinstance(rate, (int, float)) and rate > 0:  # rejects None and NaN too
            rates[cur] = rate
    return rates


def fetch_universe() -> list[dict]:
    """Every SGX equity above the market-cap floor, as Yahoo quote dicts.

    The screener's market cap is in each quote's own currency, so the floor
    is applied loosely here (USD quotes would otherwise slip under it) and
    exactly in `apply_liquidity_filter` after converting to SGD.
    """
    query = Q("and", [
        Q("eq", ["exchange", config.EXCHANGE]),
        Q("gt", ["intradaymarketcap", config.MIN_MARKET_CAP_SGD * 0.5]),
    ])
    quotes, offset = [], 0
    while True:
        page = yf.screen(query, offset=offset, size=250,
                         sortField="intradaymarketcap", sortAsc=False)
        quotes += page.get("quotes", [])
        offset += 250
        if offset >= page.get("total", 0):
            return quotes


def fetch_quotes(tickers: list[str]) -> tuple[list[dict], list[str]]:
    """Quote dicts for specific tickers via Ticker.info, which carries the
    same fields the screener returns. Used for watchlist stocks the screener
    didn't return (e.g. below its market-cap cut). Returns (quotes, tickers
    Yahoo had no price for)."""
    quotes, missing = [], []
    for t in tickers:
        try:
            info = yf.Ticker(t).info
        except Exception:
            info = {}
        if not (info.get("regularMarketPrice") or info.get("currentPrice")):
            missing.append(t)
            continue
        info["symbol"] = t
        info.setdefault("regularMarketPrice", info.get("currentPrice"))
        info.setdefault("trailingPegRatio", None)  # so evaluate() doesn't fetch it again
        quotes.append(info)
    return quotes, missing


def annotate(quotes: list[dict]) -> None:
    """Add SGD market cap, SGD traded value and the book-value FX factor."""
    rates = _fx_to_sgd({q.get(k) for q in quotes for k in ("currency", "financialCurrency")})
    for q in quotes:
        trade_rate = rates.get(q.get("currency"))
        book_rate = rates.get(q.get("financialCurrency") or q.get("currency"))
        # Size floors are approximate, so an unknown trading currency is left
        # unconverted rather than dropping the stock.
        fx = trade_rate or 1.0
        price = q.get("regularMarketPrice") or 0
        q["market_cap_sgd"] = (q.get("marketCap") or 0) * fx
        q["traded_value_sgd"] = (q.get("averageDailyVolume3Month") or 0) * price * fx
        # Book value is in the reporting currency; this converts it to the
        # trading currency so P/B compares like with like. Without both rates
        # there is no reliable P/B, so it stays blank.
        q["book_fx"] = book_rate / trade_rate if book_rate and trade_rate else None


def passes_floors(q: dict) -> bool:
    """Whether quote `q` is an equity (not a depository receipt or preference share, by name)
    with enough market cap and daily traded value.
    """
    name = (q.get("shortName") or q.get("longName") or "").upper()
    if q.get("quoteType") != "EQUITY" or any(m in name for m in config.EXCLUDE_NAME_MARKERS):
        return False
    return q["market_cap_sgd"] >= config.MIN_MARKET_CAP_SGD and q["traded_value_sgd"] >= config.MIN_TRADED_VALUE_SGD


def _positive(x):
    """`x` if it's a positive number, else None."""
    return x if isinstance(x, (int, float)) and x > 0 else None


# Yahoo fields a stock's metrics come from -- traced with each evaluation so
# the data checks in evals/ can see what Yahoo actually returned.
_TRACED_QUOTE_FIELDS = ("symbol", "longName", "currency", "financialCurrency", "regularMarketPrice", "trailingPE",
                        "trailingEps", "trailingPegRatio", "bookValue", "book_fx", "dividendYield",
                        "trailingAnnualDividendYield", "dividendRate", "fiftyTwoWeekLow", "fiftyTwoWeekHigh",
                        "marketCap", "market_cap_sgd", "traded_value_sgd")


@unit("search.stock", inputs=lambda a: {"ticker": a["q"].get("symbol"),
                                        "quote": {k: a["q"].get(k) for k in _TRACED_QUOTE_FIELDS}},
      outputs=lambda row: row)
def evaluate(q: dict, always_peg: bool = False) -> dict:
    """One row of metrics plus which criteria the stock meets.

    `always_peg` fetches PEG even when it can't change whether the stock is
    flagged -- watchlist stocks are reported in full regardless."""
    price, lo, hi = q.get("regularMarketPrice"), q.get("fiftyTwoWeekLow"), q.get("fiftyTwoWeekHigh")
    range_pos = (price - lo) / (hi - lo) * 100 if price and lo is not None and hi and hi > lo else None

    div = q.get("dividendYield")  # forward, already in %
    trailing = q.get("trailingAnnualDividendYield")
    if div is None and trailing is not None:
        # Yahoo divides the trailing dividend, in the reporting currency, by the price in the
        # trading currency (Thai Bev: THB dividend / SGD price = 142%), so convert it like book
        # value. Without the FX factor there is no reliable trailing yield, so it stays blank.
        same = (q.get("financialCurrency") or q.get("currency")) == q.get("currency")
        fx = 1.0 if same else q.get("book_fx")
        div = trailing * 100 * fx if fx else None

    row = {
        "ticker": q["symbol"],
        "name": q.get("longName") or q.get("shortName"),
        "currency": q.get("currency"),
        "price": price,
        "market_cap_sgd_b": round(q["market_cap_sgd"] / 1e9, 2),
        "traded_value_sgd_m": round(q["traded_value_sgd"] / 1e6, 2),
        "pe": _positive(q.get("trailingPE")),
        "peg": None,
        # Yahoo's priceToBook divides the price by book value in the reporting
        # currency (Bumitama: SGD price / IDR book = 0.0002), so recompute it.
        "pb": _positive(price / (q["bookValue"] * q["book_fx"]))
              if price and q["book_fx"] and _positive(q.get("bookValue")) else None,
        "range_52w": range_pos,
        "div_yield": div,
    }
    hits = {
        "pe": row["pe"] is not None and row["pe"] <= config.PE_MAX,
        "pb": row["pb"] is not None and row["pb"] <= config.PB_MAX,
        "range_52w": row["range_52w"] is not None and row["range_52w"] < config.RANGE_52W_MAX,
        "div_yield": row["div_yield"] is not None and row["div_yield"] >= config.DIV_YIELD_MIN,
    }
    # The guide specifies Yahoo's trailingPegRatio, which only Ticker.info
    # carries -- one slow request per stock, so skip it when PEG alone
    # couldn't lift the stock to MIN_CRITERIA. A quote that came from
    # Ticker.info (see fetch_quotes) already has it.
    if "trailingPegRatio" in q:
        row["peg"] = _positive(q["trailingPegRatio"])
    elif always_peg or sum(hits.values()) + 1 >= config.MIN_CRITERIA:
        try:
            row["peg"] = _positive(yf.Ticker(q["symbol"]).info.get("trailingPegRatio"))
        except Exception:
            pass
    hits["peg"] = row["peg"] is not None and row["peg"] <= config.PEG_MAX
    row["criteria_met"] = [c for c in CRITERIA if hits[c]]
    row["score"] = len(row["criteria_met"])
    return row


def shortlist(rows: list[dict]) -> list[dict]:
    """The flagged stocks: at least MIN_CRITERIA criteria met, ranked by
    criteria met, then by market cap (largest first)."""
    flagged = [r for r in rows if r["score"] >= config.MIN_CRITERIA]
    return sorted(flagged, key=lambda r: (-r["score"], -r["market_cap_sgd_b"]))
