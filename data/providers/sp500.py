"""S&P 500 earnings from Robert Shiller's table, for the funds that hold that index.

The file is public domain: https://github.com/datasets/s-and-p-500
"""

import csv
import io
from datetime import date, timedelta

from data.model import Row

URL = "https://raw.githubusercontent.com/datasets/s-and-p-500/main/data/data.csv"
# VTI, ITOT, and SCHB hold the whole US market. The S&P 500 is most of it, so it stands in.
FUNDS = {"VOO", "SPY", "IVV", "SPYM", "VTI", "ITOT", "SCHB"}
FIRST = "2015-01-01"
# Most companies report within this time after the quarter ends.
REPORTED = timedelta(days=60)


def fetch(ticker, calls):
    if ticker not in FUNDS:
        return
    text = calls.get_shared("sp500", URL, "sp500", max_age=timedelta(days=7), text=True)
    table = csv.DictReader(io.StringIO(text))
    calls.keep("earnings", URL, [row for row in table if row["Date"] >= FIRST])


def parse(ticker, replies):
    """12-month earnings for each dollar of the index, at the end of each quarter.

    The table fills the months between two quarters by estimate, so they are left out.
    """
    rows = []
    for row in replies.get("earnings") or []:
        month = date.fromisoformat(row["Date"])
        if month.month % 3 or not float(row["Earnings"] or 0):
            continue
        end = (month + timedelta(days=31)).replace(day=1) - timedelta(days=1)
        value = round(float(row["Earnings"]) / float(row["SP500"]), 6)
        rows.append(Row(ticker, "index_earnings", "12m", end, end + REPORTED, value, "ratio", "sp500"))
    return rows
