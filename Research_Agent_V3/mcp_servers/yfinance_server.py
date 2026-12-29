"""MCP server exposing Yahoo Finance data via the `yfinance` package.

Run standalone for debugging:
    python mcp_servers/yfinance_server.py
"""

import json

import pandas as pd
import yfinance as yf
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("yfinance")


def _row(df: pd.DataFrame, *names: str) -> pd.Series:
    """First matching row from a yfinance statement DataFrame -- label
    conventions (e.g. "Net Income" vs "Net Income Common Stockholders") vary
    by ticker, so callers pass fallbacks in priority order."""
    for name in names:
        if name in df.index:
            return df.loc[name]
    return pd.Series(dtype=float)


def _growth_pct(levels: pd.Series) -> pd.Series:
    """Year-over-year growth %, given a most-recent-first level series."""
    chronological = levels.iloc[::-1]
    return (chronological.pct_change() * 100).iloc[::-1]


def _price_to_book(info: dict) -> float | None:
    """Price / book value per share, with book converted to the trading
    currency. Yahoo's own priceToBook skips that conversion, so it is wrong
    for SGX names that report in another currency (Bumitama: SGD price /
    IDR book = 0.0002 instead of 3.3). Matches search_agent's P/B; None when
    book value isn't positive or Yahoo has no exchange rate for the pair."""
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    book = info.get("bookValue")
    if not price or not isinstance(book, (int, float)) or book <= 0:
        return None
    trade_cur = info.get("currency")
    book_cur = info.get("financialCurrency") or trade_cur
    rate = 1.0
    if book_cur != trade_cur:
        try:
            rate = yf.Ticker(f"{book_cur}{trade_cur}=X").fast_info["last_price"]
        except Exception:
            return None
        if not isinstance(rate, (int, float)) or not rate > 0:  # rejects None and NaN too
            return None
    return price / (book * rate)


@mcp.tool()
def get_stock_info(ticker: str) -> str:
    """Get current price, valuation, and profile info for a ticker (sector,
    market cap, P/E, 52-week range, etc.)."""
    info = yf.Ticker(ticker.upper()).info
    if not info or info.get("regularMarketPrice") is None and info.get("currentPrice") is None:
        return f"No data found for ticker {ticker!r}"

    keys = [
        "shortName", "sector", "industry", "currency", "exchange",
        "currentPrice", "regularMarketPrice", "previousClose", "open",
        "dayLow", "dayHigh", "fiftyTwoWeekLow", "fiftyTwoWeekHigh",
        "marketCap", "trailingPE", "forwardPE", "dividendYield",
        "trailingEps", "forwardEps", "beta", "averageVolume",
        "bookValue", "financialCurrency",
    ]
    subset = {k: info.get(k) for k in keys if k in info}
    subset["priceToBook"] = _price_to_book(info)
    return json.dumps(subset, indent=2, default=str)


@mcp.tool()
def get_historical_prices(ticker: str, period: str = "1mo", interval: str = "1d") -> str:
    """Get historical OHLCV price data for a ticker.

    Args:
        ticker: Stock ticker, e.g. "AAPL".
        period: One of 1d,5d,1mo,3mo,6mo,1y,2y,5y,10y,ytd,max.
        interval: One of 1m,2m,5m,15m,30m,60m,90m,1h,1d,5d,1wk,1mo,3mo.
    """
    hist = yf.Ticker(ticker.upper()).history(period=period, interval=interval)
    if hist.empty:
        return f"No historical data found for ticker {ticker!r}"
    hist = hist.round(2)
    hist.index = hist.index.strftime("%Y-%m-%d %H:%M")
    return hist.to_markdown()


@mcp.tool()
def get_financial_statement(ticker: str, statement: str = "income", frequency: str = "annual") -> str:
    """Get a financial statement for a ticker, as reported to Yahoo Finance.

    Args:
        ticker: Stock ticker, e.g. "AAPL".
        statement: One of "income", "balance", "cashflow".
        frequency: "annual" or "quarterly".
    """
    t = yf.Ticker(ticker.upper())
    attr = {
        ("income", "annual"): "income_stmt",
        ("income", "quarterly"): "quarterly_income_stmt",
        ("balance", "annual"): "balance_sheet",
        ("balance", "quarterly"): "quarterly_balance_sheet",
        ("cashflow", "annual"): "cashflow",
        ("cashflow", "quarterly"): "quarterly_cashflow",
    }.get((statement, frequency))
    if attr is None:
        return "statement must be one of income/balance/cashflow; frequency must be annual/quarterly"

    df = getattr(t, attr)
    if df is None or df.empty:
        return f"No {frequency} {statement} statement found for ticker {ticker!r}"
    df.columns = [c.strftime("%Y-%m-%d") if hasattr(c, "strftime") else str(c) for c in df.columns]
    return df.to_markdown()


@mcp.tool()
def get_news(ticker: str, limit: int = 5) -> str:
    """Get recent news headlines for a ticker."""
    news = yf.Ticker(ticker.upper()).news or []
    if not news:
        return f"No recent news found for ticker {ticker!r}"

    lines = []
    for item in news[:limit]:
        content = item.get("content", item)
        title = content.get("title", "(no title)")
        url = (content.get("canonicalUrl") or {}).get("url") or content.get("link", "")
        pub_date = content.get("pubDate", "")
        lines.append(f"- {title} ({pub_date})\n  {url}")
    return "\n".join(lines)


@mcp.tool()
def get_recommendations(ticker: str) -> str:
    """Get analyst recommendation trends for a ticker."""
    df = yf.Ticker(ticker.upper()).recommendations
    if df is None or df.empty:
        return f"No analyst recommendations found for ticker {ticker!r}"
    return df.to_markdown(index=False)


@mcp.tool()
def get_quantitative_indicators(ticker: str, years: int = 5) -> str:
    """Get the standard fundamental screening indicators for a ticker:
    valuation ratios (current/TTM) plus profitability, cash-flow, and
    balance-sheet indicators trended over the last N fiscal years.

    Args:
        ticker: Stock ticker, e.g. "AAPL".
        years: Most recent fiscal years to trend (default 5; Yahoo usually has ~4).

    Valuation (current/TTM): trailing & forward P/E, PEG ratio, P/B ratio,
    position in 52-week range, dividend yield.

    Per-year trend: revenue growth, net profit margin, net profit growth,
    diluted EPS, dividend payout ratio, return on assets, return on equity,
    operating cash flow / net income, CAPEX ratio, free cash flow, free cash
    flow growth, current ratio, cash ratio, total debt/EBITDA, debt/equity,
    NAV (book value) per share.

    Note: "Total debt/EBITDA" is reported here as a proxy for "total
    debt/EBITA" -- Yahoo Finance does not report EBITA (EBIT + amortization,
    excluding depreciation) as a distinct line item, only EBITDA and EBIT.
    """
    t = yf.Ticker(ticker.upper())
    info = t.info
    income, balance, cash = t.income_stmt, t.balance_sheet, t.cashflow

    if income.empty or balance.empty or cash.empty:
        return f"No financial statement data found for ticker {ticker!r}"

    # Yahoo often lists an extra, oldest fiscal year whose income statement
    # is empty (balance sheet only) -- every ratio below would be NaN for
    # it, so only years with real income-statement data are kept. In
    # practice Yahoo's free data gives ~4 usable years.
    usable = [c for c in income.columns if income[c].notna().sum() > 5]
    cols = usable[:years]

    lines = [f"# Quantitative indicators for {ticker.upper()}", ""]

    price = info.get("currentPrice") or info.get("regularMarketPrice")
    low, high = info.get("fiftyTwoWeekLow"), info.get("fiftyTwoWeekHigh")
    week52_pos = None
    if price is not None and low is not None and high is not None and high != low:
        week52_pos = (price - low) / (high - low) * 100

    lines += [
        "## Valuation (current / trailing twelve months)",
        f"- P/E (trailing): {info.get('trailingPE')}",
        f"- P/E (forward): {info.get('forwardPE')}",
        f"- PEG ratio (Yahoo's, based on analyst growth estimates -- not a "
        f"strict historical-CAGR PEG): {info.get('trailingPegRatio')}",
        f"- P/B ratio: {_price_to_book(info)}",
        "- Position in 52-week range: "
        + (f"{week52_pos:.1f}% (0%=52wk low, 100%=52wk high)" if week52_pos is not None else "n/a"),
        f"- Dividend yield: {info.get('dividendYield')}%",
        "",
    ]

    revenue = _row(income, "Total Revenue", "Operating Revenue").reindex(cols)
    net_income = _row(income, "Net Income", "Net Income Common Stockholders").reindex(cols)
    eps = _row(income, "Diluted EPS", "Basic EPS").reindex(cols)
    ebitda = _row(income, "EBITDA", "Normalized EBITDA").reindex(cols)

    total_assets = _row(balance, "Total Assets").reindex(cols)
    equity = _row(balance, "Stockholders Equity", "Common Stock Equity").reindex(cols)
    current_assets = _row(balance, "Current Assets").reindex(cols)
    current_liab = _row(balance, "Current Liabilities").reindex(cols)
    cash_equiv = _row(balance, "Cash And Cash Equivalents", "Cash Financial").reindex(cols)
    total_debt = _row(balance, "Total Debt").reindex(cols)
    shares_out = _row(balance, "Ordinary Shares Number").reindex(cols)

    op_cf = _row(cash, "Operating Cash Flow").reindex(cols)
    capex = _row(cash, "Capital Expenditure").reindex(cols).abs()
    div_paid = _row(cash, "Cash Dividends Paid", "Common Stock Dividend Paid").reindex(cols).abs()
    fcf = _row(cash, "Free Cash Flow").reindex(cols)
    if fcf.isna().all():
        fcf = op_cf - capex

    table = pd.DataFrame({
        "Revenue": revenue,
        "Revenue growth %": _growth_pct(revenue),
        "Net income": net_income,
        "Net profit margin %": net_income / revenue * 100,
        "Net profit growth %": _growth_pct(net_income),
        "Diluted EPS": eps,
        "Dividend payout ratio %": div_paid / net_income * 100,
        "Return on assets %": net_income / total_assets * 100,
        "Return on equity %": net_income / equity * 100,
        "Operating CF / Net income": op_cf / net_income,
        "CAPEX ratio (CapEx / Net income)": capex / net_income,
        "Free cash flow": fcf,
        "Free cash flow growth %": _growth_pct(fcf),
        "Current ratio": current_assets / current_liab,
        "Cash ratio": cash_equiv / current_liab,
        "Total debt / EBITDA": total_debt / ebitda,
        "Total debt / Shareholder equity": total_debt / equity,
        "NAV (book value) per share": equity / shares_out,
    }).transpose()

    table.columns = [c.strftime("%Y-%m-%d") for c in table.columns]
    # Titled with the years actually shown, which can be fewer than asked for.
    lines.append(f"## {len(cols)}-year trend (fiscal year-end)")
    lines.append(table.round(3).to_markdown())

    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run()
