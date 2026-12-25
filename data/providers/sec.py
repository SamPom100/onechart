"""Income, cash flow, debt, and share figures from SEC company filings.

Filings are not uniform. Companies change labels, report cash flow only as
year-to-date totals, and state old EPS before later splits. This module turns
them into quarter and 12-month values.
"""

import itertools
import json
import os
import re
from datetime import date, timedelta
from pathlib import Path

from data.calls import USER_AGENT as DEFAULT_USER_AGENT
from data.model import Row
from data.providers import yahoo

USER_AGENT = os.environ.get("SEC_USER_AGENT", DEFAULT_USER_AGENT)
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
SHARES = [
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "WeightedAverageNumberOfSharesOutstandingBasicAndDiluted",
    "WeightedAverageNumberOfShareOutstandingBasicAndDiluted",
    "WeightedAverageNumberOfSharesOutstandingBasic",
]
OPERATING_INCOME = ["OperatingIncomeLoss"]
STOCK_PAY = ["ShareBasedCompensation"]
NET_INCOME = ["NetIncomeLoss"]

# Balance sheet. The first label that has a value on a day wins.
DEBT_LATER = [
    "LongTermDebtNoncurrent",
    "LongTermNotesAndLoans",
    "LongTermDebtAndCapitalLeaseObligations",
    "SeniorLongTermNotes",
    "LongTermNotesPayable",
    "ConvertibleDebtNoncurrent",
    "ConvertibleLongTermNotesPayable",
    "UnsecuredLongTermDebt",
    "OtherLongTermDebtNoncurrent",
    "LongTermDebt",
]
DEBT_ALL = ["DebtLongtermAndShorttermCombinedAmount"]
DEBT_SOON = ["DebtCurrent"]
# The two parts of DEBT_SOON, for a company that lists them apart.
DEBT_SOON_LONG_TERM = [
    "LongTermDebtCurrent",
    "LongTermDebtAndCapitalLeaseObligationsCurrent",
    "ConvertibleDebtCurrent",
    "ConvertibleNotesPayableCurrent",
    "NotesPayableCurrent",
    "SeniorNotesCurrent",
]
DEBT_SOON_SHORT_TERM = ["ShortTermBorrowings", "CommercialPaper", "OtherShortTermBorrowings"]
INTEREST = [
    "InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestPaidNet",
]
CASH = ["CashAndCashEquivalentsAtCarryingValue"]
INVESTMENTS = [
    "ShortTermInvestments",
    "MarketableSecuritiesCurrent",
    "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
    "AvailableForSaleSecuritiesCurrent",
    "DebtSecuritiesAvailableForSaleExcludingAccruedInterestCurrent",
    "DebtSecuritiesCurrent",
    "OtherShortTermInvestments",
    "HeldToMaturitySecuritiesCurrent",
]
EQUITY = [
    "StockholdersEquity",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
]
# A bank or broker has one of these. Customer money moves through its debt, cash, and cash flow.
BANK = [
    "Deposits", "RevenuesNetOfInterestExpense", "IncreaseDecreaseInSecuritiesLoanedTransactions",
]

FORMS = ("10-", "20-F", "40-F")

# The SEC gives the smallest companies 90 days to file a 10-K.
LATEST_FILING = timedelta(days=90)

# Values that the SEC API lacks because a company uses its own label.
FIXES = json.loads((Path(__file__).parent / "sec_fixes.json").read_text())


# Download


def newest_cik(filings):
    """Find the SEC company number in the filing list from Yahoo."""
    for filing in filings or []:
        match = re.search(r"_(\d+)$", filing.get("edgarUrl", ""))
        if match:
            return int(match.group(1))
    return None


def fetch(ticker, calls):
    yahoo.fetch_splits(ticker, calls)
    filings = yahoo.fetch_filings(ticker, calls)
    known = calls.get_shared("tickers", TICKERS_URL, "sec").get(ticker)
    # A company that reorganized has two numbers. The newest one goes first.
    for cik in dict.fromkeys(filter(None, [newest_cik(filings), known and int(known)])):
        calls.get(f"facts {cik}", FACTS_URL.format(cik), headers={"User-Agent": USER_AGENT},
                  missing_ok=True)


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
    # Some reports label a full-year total as if it were one quarter.
    full_years = {(end, value) for _, start, end, value in values if is_year((end - start).days)}
    values = [
        (filed, start, end, value) for filed, start, end, value in values
        if not (value and is_quarter((end - start).days) and (end, value) in full_years)
    ]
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


def measure_shares(facts, splits):
    """Return (quarter averages, year averages) of the diluted share count.

    These are averages, so a fourth quarter cannot be calculated from totals.
    """
    more_shares = [(day, 1 / ratio) for day, ratio in splits]
    quarters, years = {}, {}
    for label in SHARES:
        rows = facts.get(label, {}).get("units", {}).get("shares", [])
        for _, start, end, value in filed_values(rows, more_shares):
            days = (end - start).days
            if is_quarter(days):
                quarters.setdefault(end, value)
            elif is_year(days):
                years.setdefault(end, value)
    return quarters, years


def free_cash_flow(cash, capex, software):
    """Operating cash less equipment and capitalized software."""
    return {
        end: cash[end] - abs(capex[end]) - abs(software.get(end, 0))
        for end in cash.keys() & capex.keys()
    }


def balance(facts, labels):
    """Return {day: value} from the balance sheet, as first reported."""
    found = {}
    for label in reversed(labels):
        rows = facts.get(label, {}).get("units", {}).get("USD", [])
        by_day = {}
        for row in sorted(rows, key=lambda row: row["filed"]):
            if "start" not in row and row["form"].startswith(FORMS):
                by_day.setdefault(date.fromisoformat(row["end"]), row["val"])
        found |= by_day
    return found


def total_debt(facts, days, revenue):
    """Debt without leases, on each day.

    With no long-term label, a company that pays almost no interest has no long-term
    debt. If it does pay interest, that debt is under a label of its own, so the total
    is unknown. Then the company gets no debt values at all.
    """
    everything, later, soon, long_term, short_term = (
        balance(facts, labels)
        for labels in (DEBT_ALL, DEBT_LATER, DEBT_SOON, DEBT_SOON_LONG_TERM, DEBT_SOON_SHORT_TERM)
    )
    interest = [measure(facts, [label])[1] for label in INTEREST]
    debt = {}
    for day in days:
        due = soon.get(day)
        if due is None:
            parts = long_term.get(day, 0), short_term.get(day, 0)
            # Almost the same amount under two labels is one debt.
            same = abs(parts[0] - parts[1]) <= 0.02 * abs(parts[0])
            due = max(parts) if same else sum(parts)
        recent = [
            [value for end, value in sorted(values.items()) if 0 <= (day - end).days <= 380]
            for values in interest
        ]
        paid = max((abs(values[-1]) for values in recent if values), default=0)
        if day in later:
            debt[day] = later[day] if later[day] == due else later[day] + due
        elif day in everything:
            debt[day] = everything[day]
        elif day in revenue and paid < 0.001 * revenue[day]:
            debt[day] = due
    return debt if days and max(days) in debt else {}


def is_bank(facts):
    return any(facts.get(label) for label in BANK)


def balances(facts, revenue):
    """Return (debt, cash with short-term investments, equity), each as {day: value}."""
    equity = balance(facts, EQUITY)
    if is_bank(facts):
        return {}, {}, equity
    investments = balance(facts, INVESTMENTS)
    cash = {day: value + investments.get(day, 0) for day, value in balance(facts, CASH).items()}
    return total_debt(facts, equity, revenue), cash, equity


def parse(ticker, replies):
    facts = join_companies(
        [reply["facts"].get("us-gaap", {}) for name, reply in replies.items()
         if name.startswith("facts ") and reply]
    )
    splits = yahoo.parse_splits(replies["splits"])
    fixes = FIXES.get(ticker, {})
    cash = measure(facts, OPERATING_CASH)
    capex = measure_capex(facts)
    software = measure(facts, fixes.get("software_labels", SOFTWARE))
    for end, value in fixes.get("capex_12m", {}).items():
        capex[1].setdefault(date.fromisoformat(end), value)

    revenue = measure(facts, REVENUE)
    eps = measure_eps(facts, splits)
    shares = measure_shares(facts, splits)
    filed = filing_dates(facts)
    operating_income, stock_pay, net_income, interest = (
        measure(facts, labels) for labels in (OPERATING_INCOME, STOCK_PAY, NET_INCOME, INTEREST)
    )
    debt, liquid, equity = balances(facts, revenue[1])

    def make(metric, span, end, value, unit):
        known = min(filed.get(end, date.max), end + LATEST_FILING)
        return Row(ticker, metric, span, end, known, round(value, 6), unit, "sec")

    rows = [
        make(metric, "day", day, value, "USD")
        for metric, values in [("debt", debt), ("cash", liquid), ("equity", equity)]
        for day, value in values.items()
    ]
    for i, span in enumerate(["quarter", "12m"]):
        found = {
            ("revenue", "USD"): revenue[i],
            ("operating_income", "USD"): operating_income[i],
            ("interest", "USD"): interest[i],
            ("net_income", "USD"): net_income[i],
            ("fcf", "USD"): {} if is_bank(facts) else free_cash_flow(cash[i], capex[i], software[i]),
            ("stock_pay", "USD"): stock_pay[i],
            ("eps", "USD/share"): eps[i],
            ("shares", "shares"): shares[i],
        }
        for (metric, unit), values in found.items():
            rows += [make(metric, span, end, value, unit) for end, value in values.items()]
    return rows
