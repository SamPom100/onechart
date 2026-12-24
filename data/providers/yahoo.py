"""Daily closing prices from Yahoo Finance."""

from datetime import date, datetime, timedelta, timezone

from data.calls import send_yahoo
from data.model import Row

CHART_URL = "https://query2.finance.yahoo.com/v8/finance/chart/{}"


def fetch(ticker, calls):
    calls.get("chart", CHART_URL.format(ticker),
              {"range": "10y", "interval": "1d", "events": "div,splits"}, sender=send_yahoo)


def fetch_splits(ticker, calls):
    """All splits since the listing. The daily chart has only 10 years."""
    calls.get("splits", CHART_URL.format(ticker),
              {"range": "max", "interval": "3mo", "events": "splits"}, sender=send_yahoo)


def local_day(seconds, chart):
    """The calendar day at the exchange."""
    moment = datetime.fromtimestamp(seconds, timezone(timedelta(seconds=chart["meta"]["gmtoffset"])))
    return moment.date()


def parse_splits(reply):
    """Return [(ISO day, ratio)]."""
    chart = reply["chart"]["result"][0]
    splits = chart.get("events", {}).get("splits", {}).values()
    return sorted(
        (local_day(split["date"], chart).isoformat(), split["numerator"] / split["denominator"])
        for split in splits
    )


def parse(ticker, replies):
    chart = replies["chart"]["chart"]["result"][0]
    # "close" includes splits and leaves out dividends. "adjclose" includes both.
    closes: dict[date, float] = {
        local_day(seconds, chart): close
        for seconds, close in zip(chart["timestamp"], chart["indicators"]["quote"][0]["close"])
        if close is not None
    }
    unit = chart["meta"]["currency"]
    return [Row(ticker, "price", "day", day, day, close, unit, "yahoo") for day, close in closes.items()]
