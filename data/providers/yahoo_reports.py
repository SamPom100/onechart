"""Company reports from Yahoo Finance, through the public yfinance functions.

Yahoo has only about 5 quarters and 4 years, and it uses restated values. So it fills what
the SEC filings do not label in a standard way, and it checks the rest.
"""

import json
from datetime import date, timedelta

import yfinance

from data.model import Row

# Yahoo does not say when a value became public. The SEC gives companies up to 90 days.
LATEST_FILING = timedelta(days=90)

TABLES = {
    "income": ("get_income_stmt", ["yearly", "quarterly"]),
    "cash_flow": ("get_cash_flow", ["yearly", "quarterly"]),
    "balance": ("get_balance_sheet", ["yearly", "quarterly"]),
}
# The first field that has a value wins.
FLOWS = {
    "income": {
        "revenue": ["TotalRevenue"],
        "operating_income": ["TotalOperatingIncomeAsReported", "OperatingIncome"],
        "interest": ["InterestExpense"],
        "net_income": ["NetIncome"],
        "eps": ["DilutedEPS"],
    },
    "cash_flow": {
        "fcf": ["FreeCashFlow"],
        "stock_pay": ["StockBasedCompensation"],
    },
}


def fetch(ticker, calls):
    stock = yfinance.Ticker(ticker)
    info = stock.get_info()
    if info.get("quoteType") != "EQUITY":
        return
    calls.keep("about", f'yfinance.Ticker("{ticker}").get_info()',
               {"info": info, "day": date.today().isoformat()})
    for table, (function, spans) in TABLES.items():
        for span in spans:
            frame = getattr(stock, function)(freq=span)
            frame.columns = [str(column)[:10] for column in frame.columns]
            calls.keep(f"{table} {span}", f'yfinance.Ticker("{ticker}").{function}(freq="{span}")',
                       json.loads(frame.to_json(double_precision=6)))


def first(column, fields):
    return next((column[field] for field in fields if column.get(field) is not None), None)


def balance_values(column):
    """Debt without leases, cash with short-term investments, and equity on one day."""
    if column.get("TotalAssets") is None:
        return {}
    return {
        "debt": (column.get("LongTermDebt") or 0) + (column.get("CurrentDebt") or 0),
        "cash": first(column, ["CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents"]),
        "equity": first(column, ["StockholdersEquity"]),
    }


def years_from_quarters(quarters):
    """Return {quarter end: total of 4 quarters in a row}."""
    ends = sorted(quarters)
    return {
        window[-1]: sum(quarters[end] for end in window)
        for window in zip(ends, ends[1:], ends[2:], ends[3:])
        if (window[-1] - window[0]).days <= 290
    }


def parse(ticker, replies):
    if "about" not in replies:
        return []
    info, day = replies["about"]["info"], date.fromisoformat(replies["about"]["day"])
    unit = info.get("financialCurrency")
    # Amounts in one currency cannot be compared with a price in another.
    if unit is None or unit != info.get("currency"):
        return []

    def make(metric, span, end, value):
        known = max(end, min(end + LATEST_FILING, day))
        name = f"{unit}/share" if metric == "eps" else unit
        return Row(ticker, metric, span, end, known, round(value, 6), name, "yahoo_reports")

    rows = []
    for table, metrics in FLOWS.items():
        for metric, fields in metrics.items():
            years, quarters = (
                {date.fromisoformat(end): value for end, column in replies[f"{table} {span}"].items()
                 if (value := first(column, fields)) is not None}
                for span in ("yearly", "quarterly")
            )
            years = years_from_quarters(quarters) | years
            for span, values in [("quarter", quarters), ("12m", years)]:
                rows += [make(metric, span, end, value) for end, value in values.items()]
    days = replies["balance yearly"] | replies["balance quarterly"]
    for end, column in days.items():
        for metric, value in balance_values(column).items():
            if value is not None:
                rows.append(make(metric, "day", date.fromisoformat(end), value))
    return rows
