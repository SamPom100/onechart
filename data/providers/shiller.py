"""Earnings and the long P/E history of the S&P 500 index, from Robert Shiller's table.

The file is public domain: https://github.com/datasets/s-and-p-500
"""

import csv
import io
from datetime import date, timedelta

from data.model import Row

INDEX = "^GSPC"  # the S&P 500 on Yahoo
URL = "https://raw.githubusercontent.com/datasets/s-and-p-500/main/data/data.csv"
# Most companies report within this time after the quarter ends.
REPORTED = timedelta(days=60)
HISTORY = date(1950, 1, 1)


def fetch(ticker, calls):
    if ticker == INDEX:
        calls.get("table", URL, text=True)


def parse(ticker, replies):
    """12-month earnings in index points at the end of each quarter, and the P/E of each month.

    The table fills the months between two quarters by estimate, so they are left out. The
    P/E uses only earnings that were public in that month.
    """
    rows, public = [], []
    for row in csv.DictReader(io.StringIO(replies.get("table", ""))):
        month = date.fromisoformat(row["Date"])
        if month.month % 3 == 0 and float(row["Earnings"] or 0):
            end = (month + timedelta(days=31)).replace(day=1) - timedelta(days=1)
            rows.append(Row(ticker, "eps", "12m", end, end + REPORTED, float(row["Earnings"]), "USD/share", "shiller"))
            public.append((end + REPORTED, float(row["Earnings"])))
        earned = next((value for day, value in reversed(public) if day <= month), None)
        if month >= HISTORY and earned and float(row["SP500"] or 0):
            value = round(float(row["SP500"]) / earned, 4)
            rows.append(Row(ticker, "market_pe", "day", month, month, value, "ratio", "shiller"))
    return rows
