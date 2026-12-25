"""What analysts expect, from Yahoo Finance through the public yfinance functions."""

import json
from datetime import date, datetime, timezone

import yfinance

from data.model import Row

# With fewer analysts than this, one opinion moves the average too much.
MIN_ANALYSTS = 5


def fetch(ticker, calls):
    stock = yfinance.Ticker(ticker)
    info = stock.get_info()
    if info.get("quoteType") != "EQUITY":
        return
    frame = stock.get_revenue_estimate()
    calls.keep("revenue", f'yfinance.Ticker("{ticker}").get_info() and .get_revenue_estimate()', {
        "day": date.today().isoformat(),
        "year_end": info.get("nextFiscalYearEnd"),
        "years": json.loads(frame.to_json(orient="index", double_precision=6)),
    })


def next_12_months(this_year, next_year, left):
    """Revenue growth in the next 12 months over the 12 months before them.

    A company year can end in any month. So both totals mix two company years, by the part
    of the current one that is left.
    """
    ahead = left * this_year["avg"] + (1 - left) * next_year["avg"]
    behind = left * this_year["yearAgoRevenue"] + (1 - left) * this_year["avg"]
    return ahead / behind - 1


def parse(ticker, replies):
    saved = replies.get("revenue")
    if not saved or not saved["year_end"]:
        return []
    years = [saved["years"].get(name, {}) for name in ("0y", "+1y")]
    if any((year.get("numberOfAnalysts") or 0) < MIN_ANALYSTS or not year.get("avg") for year in years):
        return []
    if (years[0].get("yearAgoRevenue") or 0) <= 0:
        return []
    day = date.fromisoformat(saved["day"])
    year_end = datetime.fromtimestamp(saved["year_end"], timezone.utc).date()
    left = min(1, max(0, (year_end - day).days / 365))
    growth = round(next_12_months(*years, left), 4)
    return [Row(ticker, "expected_growth", "day", day, day, growth, "ratio", "yahoo_estimates")]
