"""Read normalized, split-adjusted TTM figures from Sharadar."""

import csv
import io
import urllib.parse
import urllib.request
from datetime import date

URL = "https://api.sharadar.com/v1.0/data/fundamentals?"
COLUMNS = {"revenue": "revenueusd", "fcf": "fcf", "eps": "epsdil"}


def fetch_rows(ticker, dimension, key):
    query = urllib.parse.urlencode(
        {
            "api_key": key,
            "format": "csv",
            "ticker": ticker.replace("-", "."),
            "dimension": dimension,
        }
    )
    request = urllib.request.Request(URL + query, headers={"User-Agent": "onechart/0.1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return list(csv.DictReader(io.StringIO(response.read().decode())))


def build_periods(restated, as_reported):
    """Values come from the restated rows. Filing dates come from the original rows."""
    filed = {}
    for row in as_reported:
        day = date.fromisoformat(row["date"])
        end = row["reportperiod"]
        filed[end] = min(filed.get(end, day), day)

    periods = []
    for row in sorted(restated, key=lambda r: r["reportperiod"]):
        end = row["reportperiod"]
        if end not in filed:
            continue
        values = {name: float(row[col]) if row[col] else None for name, col in COLUMNS.items()}
        periods.append({"end": date.fromisoformat(end), "known": filed[end], **values})
    return periods


def load_periods(ticker, key):
    return build_periods(fetch_rows(ticker, "MRT", key), fetch_rows(ticker, "ART", key))
