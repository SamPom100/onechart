"""Prices and fund details from Yahoo Finance, through the public yfinance functions."""

import json
import logging
from datetime import date, timedelta
from statistics import median_low

import yfinance

from data.model import Row

# Without this, yfinance hides a failed download and returns an empty table.
yfinance.config.debug.hide_exceptions = False

FUND_TYPES = {"ETF", "MUTUALFUND"}

log = logging.getLogger(__name__)


def fetch(ticker, calls):
    stock = yfinance.Ticker(ticker)
    history = stock.history(period="10y", auto_adjust=False)
    history.index = history.index.map(lambda day: day.isoformat())
    calls.keep(
        "history",
        f'yfinance.Ticker("{ticker}").history(period="10y", auto_adjust=False)',
        {
            "table": json.loads(history.to_json(orient="split", double_precision=15)),
            "metadata": dict(stock.get_history_metadata()),
        },
    )
    if stock.get_history_metadata().get("instrumentType") in FUND_TYPES:
        fetch_fund(ticker, stock, calls)


def fetch_fund(ticker, stock, calls):
    """The cost and the largest holdings. The page also works without them."""
    try:
        holdings = stock.get_funds_data().top_holdings["Holding Percent"]
        details = {"info": stock.get_info(), "top_holdings": {name: float(part) for name, part in holdings.items()}}
    except Exception as error:
        log.warning("%s: no fund details: %r", ticker, error)
        return
    calls.keep("fund", f'yfinance.Ticker("{ticker}").get_info() and .get_funds_data().top_holdings', details)


def fetch_splits(ticker, calls):
    """All splits since the listing. The daily history has only 10 years."""
    splits = yfinance.Ticker(ticker).get_splits()
    calls.keep(
        "splits",
        f'yfinance.Ticker("{ticker}").get_splits()',
        [[day.isoformat(), float(ratio)] for day, ratio in splits.items()],
    )


def fetch_filings(ticker, calls):
    """The list of recent SEC filings, or None if Yahoo has none for this ticker."""
    try:
        filings = yfinance.Ticker(ticker).get_sec_filings()
    except Exception as error:
        if getattr(getattr(error, "response", None), "status_code", None) != 404:
            raise
        filings = None
    return calls.keep("filings", f'yfinance.Ticker("{ticker}").get_sec_filings()', filings)


def parse_splits(reply):
    """Return [(ISO day, ratio)]."""
    return [(moment[:10], ratio) for moment, ratio in reply]


def is_fund(replies):
    return "history" in replies and replies["history"]["metadata"].get("instrumentType") in FUND_TYPES


def yearly_dividends(paid):
    """Return [(day, total of the last 12 months)] from [(day, amount)], at each payment.

    The pay day moves by some days each year. When the same payment of last year is still
    inside the 12 months, it is left out. Yahoo sometimes lacks a payment, so a year with
    fewer payments than usual has no total.
    """
    years = []
    for day, _ in paid:
        if day - paid[0][0] < timedelta(days=330):
            continue
        window = [amount for other, amount in paid if timedelta(0) <= day - other < timedelta(days=340)]
        years.append((day, window))
    usual = median_low([len(window) for _, window in years]) if years else 0
    return [(day, sum(window)) for day, window in years if len(window) >= usual]


def company_name(replies):
    metadata = replies["history"]["metadata"] if "history" in replies else {}
    return metadata.get("longName") or metadata.get("shortName")


def parse(ticker, replies):
    history = replies["history"]
    table, unit = history["table"], history["metadata"]["currency"]
    # "Close" includes splits and leaves out dividends. "Adj Close" includes both.
    column = table["columns"].index("Close")
    rows = []
    for moment, values in zip(table["index"], table["data"]):
        if values[column] is not None:
            day = date.fromisoformat(moment[:10])
            rows.append(Row(ticker, "price", "day", day, day, values[column], unit, "yahoo"))
    if not is_fund(replies) or not rows:
        return rows

    column = table["columns"].index("Dividends")
    paid = [(date.fromisoformat(moment[:10]), values[column])
            for moment, values in zip(table["index"], table["data"]) if values[column]]
    for day, total in yearly_dividends(paid):
        rows.append(Row(ticker, "dividends", "12m", day, day, round(total, 6), f"{unit}/share", "yahoo"))
    fund, today = replies.get("fund"), max(row.period_end for row in rows)
    if fund:
        fee = fund["info"].get("netExpenseRatio")
        if fee is not None:
            rows.append(Row(ticker, "fee", "day", today, today, round(fee / 100, 6), "ratio", "yahoo"))
        top = sum(fund["top_holdings"].values())
        rows.append(Row(ticker, "top_10", "day", today, today, round(top, 4), "ratio", "yahoo"))
    return rows
