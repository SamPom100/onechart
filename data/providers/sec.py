"""Revenue, free cash flow, and diluted EPS from SEC company filings.

Filings are not uniform. Companies change labels, report cash flow only as
year-to-date totals, and state old EPS before later splits. This module turns
them into quarter and 12-month values.
"""

import functools
import gzip
import itertools
import json
import os
import re
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import yfinance

from data.model import Row

USER_AGENT = os.environ.get("SEC_USER_AGENT", "onechart/0.1")
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
TICKERS_URL = (
    "https://raw.githubusercontent.com/jadchaar/sec-cik-mapper/main/"
    "mappings/stocks/ticker_to_cik.json"
)

# An earlier label wins when two labels cover the same period, except in CAPEX.
REVENUE = [
    "RevenuesNetOfInterestExpense",
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "SalesRevenueGoodsNet",
]
OPERATING_CASH = [
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
]
CAPEX = [
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "PaymentsToAcquireOtherPropertyPlantAndEquipment",
]
SOFTWARE = ["PaymentsToDevelopSoftware"]
EPS = ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"]
FORMS = ("10-", "20-F", "40-F")

# The SEC gives the smallest companies 90 days to file a 10-K.
LATEST_FILING = timedelta(days=90)

# Values that the SEC API lacks because a company uses its own label.
FIXES = json.loads((Path(__file__).parent / "sec_fixes.json").read_text())


# Download


def fetch_json(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


@functools.cache
def ticker_map():
    return fetch_json(TICKERS_URL)


def find_ciks(ticker, stock):
    """Return the SEC company number, then an older one if the company has two."""
    ciks = []
    for filing in stock.sec_filings or []:
        match = re.search(r"_(\d+)$", filing.get("edgarUrl", ""))
        if match:
            ciks.append(int(match.group(1)))
            break
    known = ticker_map().get(ticker)
    if known and int(known) not in ciks:
        ciks.append(int(known))
    return ciks


def fetch_company(cik):
    try:
        return fetch_json(FACTS_URL.format(cik))["facts"].get("us-gaap", {})
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return {}
        raise


def fetch(ticker):
    stock = yfinance.Ticker(ticker)
    return {
        "companies": [fetch_company(cik) for cik in find_ciks(ticker, stock)],
        "splits": [[day.date().isoformat(), float(ratio)] for day, ratio in stock.splits.items()],
    }


# Normalize


def is_quarter(days):
    return 75 <= days <= 125


def is_year(days):
    return 345 <= days <= 385


def filed_values(rows, splits):
    """Return [(filed, start, end, value)], oldest filing first, on today's share basis."""
    values = []
    for row in rows:
        if "start" not in row or not row["form"].startswith(FORMS):
            continue
        value = row["val"]
        for day, ratio in splits:
            if day > row["filed"]:
                value /= ratio
        values.append(
            (row["filed"], date.fromisoformat(row["start"]), date.fromisoformat(row["end"]), value)
        )
    return sorted(values)


def trailing_year(known, end):
    """Last full year, plus this year to date, less the same part of last year."""
    for (start, this_end), value in known.items():
        if this_end != end or (end - start).days > 300:
            continue
        for (year_start, year_end), year_value in known.items():
            if not is_year((year_end - year_start).days) or abs((start - year_end).days) > 7:
                continue
            for (prior_start, prior_end), prior_value in known.items():
                if prior_start == year_start and is_year((end - prior_end).days):
                    return year_value + value - prior_value
    return None


def quarter_from_totals(known, end):
    """This year to date, less the year-to-date total one quarter before."""
    for (start, this_end), value in known.items():
        if this_end != end or not 125 < (end - start).days <= 385:
            continue
        for (prior_start, prior_end), prior_value in known.items():
            if prior_start == start and is_quarter((end - prior_end).days):
                return value - prior_value
    return None


def quarters_and_years(values):
    """Return ({period end: quarter value}, {period end: 12-month value}).

    Each value is what the company first reported for that period, not a later
    restatement. That is what a buyer knew, and it never mixes the two versions.
    """
    quarters, trailing, known = {}, {}, {}
    for filed, group in itertools.groupby(values, key=lambda value: value[0]):
        group = list(group)
        known |= {(start, end): value for _, start, end, value in group}
        for _, start, end, value in group:
            days = (end - start).days
            if is_quarter(days):
                quarters.setdefault(end, value)
            elif is_year(days):
                trailing.setdefault(end, value)
        for end in {end for _, _, end, _ in group}:
            if end not in quarters and (value := quarter_from_totals(known, end)) is not None:
                quarters[end] = value
            if end not in trailing and (value := trailing_year(known, end)) is not None:
                trailing[end] = value

    ends = sorted(quarters)
    for window in zip(ends, ends[1:], ends[2:], ends[3:]):
        steady = all(is_quarter((b - a).days) for a, b in zip(window, window[1:]))
        if steady and window[-1] not in trailing:
            trailing[window[-1]] = sum(quarters[end] for end in window)
    return quarters, trailing


def join_labels(by_label, better):
    """Merge labels into one list. `better(new, old)` settles a clash in one filing."""
    joined = {}
    for rows in by_label:
        for row in rows:
            key = (row.get("start"), row["end"], row["filed"])
            if key not in joined or better(row, joined[key]):
                joined[key] = row
    return joined.values()


def measure(facts, labels, unit="USD", splits=()):
    """Return (quarters, 12-month values) for one measure across its labels."""
    by_label = [facts.get(label, {}).get("units", {}).get(unit, []) for label in reversed(labels)]
    quarters, trailing = {}, {}
    # The joined rows go first, so they only fill gaps where a label changed.
    for rows in [join_labels(by_label, lambda new, old: True), *by_label]:
        found = quarters_and_years(filed_values(rows, splits))
        quarters.update(found[0])
        trailing.update(found[1])
    return quarters, trailing


def measure_capex(facts):
    """When one filing has two equipment labels, the larger one is the total."""
    by_label = [facts.get(label, {}).get("units", {}).get("USD", []) for label in CAPEX]
    rows = join_labels(by_label, lambda new, old: abs(new["val"]) > abs(old["val"]))
    return quarters_and_years(filed_values(rows, ()))


def net_incomes(facts):
    rows = facts.get("NetIncomeLoss", {}).get("units", {}).get("USD", [])
    return {(row.get("start"), row["end"], row["val"]) for row in rows}


def join_companies(companies):
    """Add the filings of an older company number to the newest one.

    A shared net income value proves that both numbers are the same business.
    """
    if not companies:
        return {}
    newest, *older = companies
    for facts in older:
        if newest and not net_incomes(newest) & net_incomes(facts):
            continue
        for label, body in facts.items():
            units = newest.setdefault(label, {"units": {}})["units"]
            for unit, rows in body["units"].items():
                units[unit] = rows + units.get(unit, [])
    return newest


def filing_dates(facts):
    """Return {period end: date of the first filing that covers it}."""
    dates = {}
    for label in REVENUE + OPERATING_CASH + EPS:
        for rows in facts.get(label, {}).get("units", {}).values():
            for row in rows:
                if row["form"].startswith(FORMS):
                    end, filed = date.fromisoformat(row["end"]), date.fromisoformat(row["filed"])
                    dates[end] = min(dates.get(end, filed), filed)
    return dates


def measure_eps(facts, splits):
    """Diluted EPS. In a loss, basic EPS is the same number, and some label only that."""
    basic = facts.get("EarningsPerShareBasic", {}).get("units", {}).get("USD/shares", [])
    losses = {"units": {"USD/shares": [row for row in basic if row["val"] < 0]}}
    return measure(facts | {"BasicLoss": losses}, [*EPS, "BasicLoss"], "USD/shares", splits)


def free_cash_flow(cash, capex, software):
    """Operating cash less equipment and capitalized software."""
    return {
        end: cash[end] - abs(capex[end]) - abs(software.get(end, 0))
        for end in cash.keys() & capex.keys()
    }


def parse(ticker, raw):
    facts = join_companies(raw["companies"])
    fixes = FIXES.get(ticker, {})
    cash = measure(facts, OPERATING_CASH)
    capex = measure_capex(facts)
    software = measure(facts, fixes.get("software_labels", SOFTWARE))
    for end, value in fixes.get("capex_12m", {}).items():
        capex[1].setdefault(date.fromisoformat(end), value)

    revenue = measure(facts, REVENUE)
    eps = measure_eps(facts, raw["splits"])
    filed = filing_dates(facts)

    rows = []
    for i, span in enumerate(["quarter", "12m"]):
        found = {
            ("revenue", "USD"): revenue[i],
            ("fcf", "USD"): free_cash_flow(cash[i], capex[i], software[i]),
            ("eps", "USD/share"): eps[i],
        }
        for (metric, unit), values in found.items():
            for end, value in values.items():
                known = min(filed.get(end, date.max), end + LATEST_FILING)
                rows.append(Row(ticker, metric, span, end, known, round(value, 6), unit, "sec"))
    return rows
