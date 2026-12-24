"""Daily closing prices from Yahoo Finance, through the public yfinance functions."""

import json
from datetime import date

import yfinance

from data.model import Row

# Without this, yfinance hides a failed download and returns an empty table.
yfinance.config.debug.hide_exceptions = False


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
    return rows
