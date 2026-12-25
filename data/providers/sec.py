"""Income, cash flow, debt, and share figures from SEC company filings.

Filings are not uniform. Companies change labels, report cash flow only as
year-to-date totals, and state old EPS before later splits. This module turns
them into quarter and 12-month values.
"""

import itertools
import os
import re
from datetime import date, timedelta

from data.calls import USER_AGENT as DEFAULT_USER_AGENT
from data.model import Row
from data.providers import yahoo

USER_AGENT = os.environ.get("SEC_USER_AGENT", DEFAULT_USER_AGENT)
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
COMPANY_URL = "https://data.sec.gov/submissions/CIK{:010d}.json"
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
# The two parts of the revenue of a bank. Its other labels can hold only the fees.
BANK_REVENUE = ["InterestIncomeExpenseNet"], ["NoninterestIncome"]
OPERATING_CASH = [
    "NetCashProvidedByUsedInOperatingActivities",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
]
CAPEX = [
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
    "PaymentsToAcquireOtherPropertyPlantAndEquipment",
]
# Some companies put their software under intangible assets.
SOFTWARE = ["PaymentsToDevelopSoftware", "PaymentsToAcquireIntangibleAssets"]
EPS = ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"]
SHARES = [
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "WeightedAverageNumberOfSharesOutstandingBasicAndDiluted",
    "WeightedAverageNumberOfShareOutstandingBasicAndDiluted",
    "WeightedAverageNumberOfSharesOutstandingBasic",
]
OPERATING_INCOME = ["OperatingIncomeLoss"]
STOCK_PAY = ["ShareBasedCompensation"]
NET_INCOME = ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"]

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
# SEC industry codes of banks, lenders, brokers, and insurers.
FINANCE = range(6000, 6500)

FORMS = ("10-", "20-F", "40-F")

# The SEC gives the smallest companies 90 days to file a 10-K.
LATEST_FILING = timedelta(days=90)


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
    numbers = list(dict.fromkeys(filter(None, [newest_cik(filings), known and int(known)])))
    if numbers:
        calls.get("company", COMPANY_URL.format(numbers[0]), headers={"User-Agent": USER_AGENT}, missing_ok=True)
    for cik in numbers:
        calls.get(f"facts {cik}", FACTS_URL.format(cik), headers={"User-Agent": USER_AGENT},
                  missing_ok=True)


# Normalize


def is_quarter(days):
    return 75 <= days <= 125


def is_year(days):
    return 345 <= days <= 385


def filed_values(rows, splits):
    """Return [(filed, start, end, value)], oldest filing first, on today's share basis.

    A report that comes after a split already counts the new shares. A spin-off changes no
    share, so a report for a time before it never does.
    """
    values = []
    for row in rows:
        if "start" not in row or not row["form"].startswith(FORMS):
            continue
        value = row["val"]
        for day, ratio in splits:
            if day > (row["end"] if is_spin_off(ratio) else row["filed"]):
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


def learn(known, group):
    """Add the values of one filing to what is known.

    A filing that changes an old full year by over 5% describes another company, such as one
    that spun off a business. Its totals cannot be combined with the totals from before.
    """
    new = {(start, end): value for _, start, end, value in group}
    if any(
        is_year((end - start).days) and abs(value - known.get((start, end), value)) > 0.05 * abs(value)
        for (start, end), value in new.items()
    ):
        known.clear()
    known |= new


def filed_quarter(known, end):
    return next((value for (start, day), value in known.items() if day == end and is_quarter((end - start).days)), None)


def quarter_from_totals(known, end):
    """This year to date, less the year-to-date total one quarter before."""
    for (start, this_end), value in known.items():
        if this_end != end or not 125 < (end - start).days <= 385:
            continue
        for (prior_start, prior_end), prior_value in known.items():
            if prior_start == start and is_quarter((end - prior_end).days):
                return value - prior_value
    return None


def full_years(values):
    return {(end, value) for _, start, end, value in values if is_year((end - start).days)}


def without_mislabeled(values, years):
    """Some reports label a full-year total as if it were one quarter. Leave those out."""
    return [
        (filed, start, end, value) for filed, start, end, value in values
        if not (value and is_quarter((end - start).days) and (end, value) in years)
    ]


def quarters_and_years(values, years=frozenset()):
    """Return ({period end: quarter value}, {period end: 12-month value}).

    Each value is what the company first reported for that period, not a later
    restatement. That is what a buyer knew, and it never mixes the two versions.
    `years` has the full-year totals of other labels.
    """
    values = without_mislabeled(values, full_years(values) | years)
    quarters, trailing, known = {}, {}, {}
    for filed, group in itertools.groupby(values, key=lambda value: value[0]):
        group = list(group)
        learn(known, group)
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
    years = {year for rows in by_label for year in full_years(filed_values(rows, splits))}
    quarters, trailing = {}, {}
    # The joined rows go first, so they only fill gaps where a label changed.
    for rows in [join_labels(by_label, lambda new, old: True), *by_label]:
        found = quarters_and_years(filed_values(rows, splits), years)
        quarters.update(found[0])
        trailing.update(found[1])
    return quarters, trailing


def measure_growth(facts, labels, quarters):
    """Return {quarter end: growth over the same quarter one year before}.

    Both quarters come from one filing. After a company sells or spins off a business, it
    restates last year, so the value that it filed one year ago is not comparable.
    """
    by_label = [facts.get(label, {}).get("units", {}).get("USD", []) for label in labels]
    joined = join_labels(reversed(by_label), lambda new, old: True)
    lists = [filed_values(rows, ()) for rows in [*by_label, joined]]
    years = {year for values in lists for year in full_years(values)}
    growth = {}
    for values in lists:
        known = {}
        for _, group in itertools.groupby(without_mislabeled(values, years), key=lambda value: value[0]):
            group = list(group)
            learn(known, group)
            for end in {end for _, _, end, _ in group} - growth.keys():
                year_ago = next((day for _, day in known if abs((end - day).days - 365) <= 16), None)
                # Compare two filed quarters, or two that are both the difference of totals.
                for find in (filed_quarter, quarter_from_totals):
                    now, before = find(known, end), year_ago and find(known, year_ago)
                    if now is not None and now == quarters.get(end) and before and before > 0:
                        growth[end] = now / before - 1
                        break
    return growth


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


def is_spin_off(ratio):
    """Yahoo lists a spin-off as a split, with the price ratio of that day, such as 1.281.

    A real split is a ratio of small whole numbers. Yahoo has some of these slightly off, as 1.998.
    """
    def near(parts, room):
        return abs(ratio * parts - round(ratio * parts)) <= room * ratio * parts

    return not (any(near(parts, 1e-5) for parts in range(1, 21)) or near(1, 0.0015) or near(2, 0.0015))


def report_dates(company):
    """Return {period end: day of its first report} from the SEC list of filings."""
    recent = (company or {}).get("filings", {}).get("recent", {})
    dates = {}
    for form, end, filed in zip(*(recent.get(name, []) for name in ("form", "reportDate", "filingDate"))):
        if form.startswith(FORMS) and end:
            end, filed = date.fromisoformat(end), date.fromisoformat(filed)
            dates[end] = min(dates.get(end, filed), filed)
    return dates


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


def total_debt(facts):
    """Debt without leases, as {day: value}.

    A day without a long-term label has no value. The company can have no debt, or it can
    use a label of its own, and the filing does not say which.
    """
    everything, later, soon, long_term, short_term = (
        balance(facts, labels)
        for labels in (DEBT_ALL, DEBT_LATER, DEBT_SOON, DEBT_SOON_LONG_TERM, DEBT_SOON_SHORT_TERM)
    )
    debt = dict(everything)
    for day, amount in later.items():
        due = soon.get(day)
        if due is None:
            parts = long_term.get(day, 0), short_term.get(day, 0)
            # Almost the same amount under two labels is one debt.
            same = abs(parts[0] - parts[1]) <= 0.02 * abs(parts[0])
            due = max(parts) if same else sum(parts)
        debt[day] = amount if amount == due else amount + due
    return debt


def balances(facts):
    """Return debt, cash with short-term investments, and equity, each as {day: value}."""
    investments = balance(facts, INVESTMENTS)
    cash = {day: value + investments.get(day, 0) for day, value in balance(facts, CASH).items()}
    return {"debt": total_debt(facts), "cash": cash, "equity": balance(facts, EQUITY)}


def is_finance(company):
    """True for a bank, lender, broker, or insurer, from the SEC company record."""
    code = (company or {}).get("sic") or ""
    return code.isdigit() and int(code) in FINANCE


def parse(ticker, replies):
    facts = join_companies(
        [reply["facts"].get("us-gaap", {}) for name, reply in replies.items()
         if name.startswith("facts ") and reply]
    )
    splits = yahoo.parse_splits(replies["splits"])
    cash = measure(facts, OPERATING_CASH)
    capex = measure_capex(facts)
    software = measure(facts, SOFTWARE)

    lending, fees = (measure(facts, labels) for labels in BANK_REVENUE)
    revenue = [
        found | {end: lending[i][end] + fees[i][end] for end in lending[i].keys() & fees[i].keys()}
        for i, found in enumerate(measure(facts, REVENUE))
    ]
    eps = measure_eps(facts, splits)
    shares = measure_shares(facts, splits)
    filed, reported = filing_dates(facts), report_dates(replies.get("company"))
    operating_income, stock_pay, net_income, interest = (
        measure(facts, labels) for labels in (OPERATING_INCOME, STOCK_PAY, NET_INCOME, INTEREST)
    )

    def make(metric, span, end, value, unit):
        known = max(end, reported.get(end) or min(filed.get(end, date.max), end + LATEST_FILING))
        return Row(ticker, metric, span, end, known, round(value, 6), unit, "sec")

    growth = measure_growth(facts, REVENUE, revenue[0])
    rows = [make("revenue_growth", "quarter", end, value, "ratio") for end, value in growth.items()]
    for day, ratio in splits:
        if is_spin_off(ratio):
            day = date.fromisoformat(day)
            rows.append(Row(ticker, "spin_off", "day", day, day, ratio, "ratio", "sec"))
    rows += [
        make(metric, "day", day, value, "USD")
        for metric, values in balances(facts).items()
        for day, value in values.items()
    ]
    for i, span in enumerate(["quarter", "12m"]):
        found = {
            ("revenue", "USD"): revenue[i],
            ("operating_income", "USD"): operating_income[i],
            ("interest", "USD"): interest[i],
            ("net_income", "USD"): net_income[i],
            ("fcf", "USD"): free_cash_flow(cash[i], capex[i], software[i]),
            ("stock_pay", "USD"): stock_pay[i],
            ("eps", "USD/share"): eps[i],
            ("shares", "shares"): shares[i],
        }
        for (metric, unit), values in found.items():
            rows += [make(metric, span, end, value, unit) for end, value in values.items()]
    return rows
