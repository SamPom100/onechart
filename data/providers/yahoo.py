"""Daily closing prices from Yahoo Finance."""

from datetime import date, timedelta

import yfinance

from data.model import Row

YEARS = 10


def fetch(ticker):
    start = date.today() - timedelta(days=round(YEARS * 365.25))
    stock = yfinance.Ticker(ticker)
    # auto_adjust=False keeps dividends out of the price. Splits are always applied.
    history = stock.history(start=start.isoformat(), auto_adjust=False, raise_errors=True)
    history = history[history["Close"].notna()]
    return {
        "currency": stock.history_metadata["currency"],
        "closes": [[day.date().isoformat(), float(close)] for day, close in history["Close"].items()],
    }


def parse(ticker, raw):
    return [
        Row(ticker, "price", "day", date.fromisoformat(day), date.fromisoformat(day), close,
            raw["currency"], "yahoo")
        for day, close in raw["closes"]
    ]
