"""Turn SEC company facts into trailing 12 month (TTM) figures."""

from bisect import bisect_right
from datetime import date, timedelta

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
EPS = ["EarningsPerShareDiluted", "EarningsPerShareBasicAndDiluted"]

# The SEC gives the smallest companies 90 days to file a 10-K.
LATEST_FILING = timedelta(days=90)


def is_quarter(days):
    return 75 <= days <= 125


def is_year(days):
    return 345 <= days <= 385


def split_factor(splits, filed):
    """Product of the splits that happened after a filing."""
    factor = 1.0
    for day, ratio in splits:
        if day > filed:
            factor *= ratio
    return factor


def ttm_for_rows(rows, splits=()):
    """Return {period end: TTM value} for the filed values of one measure."""
    latest = {}
    for row in rows:
        if "start" not in row or not row["form"].startswith("10-"):
            continue
        key = (date.fromisoformat(row["start"]), date.fromisoformat(row["end"]))
        if key not in latest or row["filed"] >= latest[key][0]:
            latest[key] = (row["filed"], row["val"])

    values = {
        key: val / split_factor(splits, date.fromisoformat(filed))
        for key, (filed, val) in latest.items()
    }

    quarters, years, by_start = {}, {}, {}
    for (start, end), val in values.items():
        days = (end - start).days
        if is_year(days):
            years[end] = (start, val)
        if days <= 385:
            by_start.setdefault(start, []).append((end, val))

    # Most companies report cash flow, and Q4, only as year-to-date totals.
    for start, points in by_start.items():
        points.sort()
        previous_end, previous_val = start, 0
        for end, val in points:
            if is_quarter((end - previous_end).days):
                quarters[end] = val - previous_val
            previous_end, previous_val = end, val
    for (start, end), val in values.items():
        if is_quarter((end - start).days):
            quarters[end] = val

    result = {end: val for end, (_, val) in years.items()}
    for (start, end), val in values.items():
        if end in result or (end - start).days > 300:
            continue
        for year_end, (year_start, year_val) in years.items():
            if abs((start - year_end).days) > 7:
                continue
            for prior_end, prior_val in by_start.get(year_start, []):
                if is_year((end - prior_end).days):
                    result[end] = year_val + val - prior_val

    ends = sorted(quarters)
    for i in range(3, len(ends)):
        window = ends[i - 3 : i + 1]
        steady = all(is_quarter((b - a).days) for a, b in zip(window, window[1:]))
        if steady and window[-1] not in result:
            result[window[-1]] = sum(quarters[end] for end in window)
    return result


def ttm(facts, tags, unit, splits=()):
    """Merge tags. An earlier tag wins when two tags cover the same period.

    Companies change tags between filings, so the joined rows fill the gaps.
    """
    by_tag = [facts.get(tag, {}).get("units", {}).get(unit, []) for tag in tags]
    joined = {}
    for rows in reversed(by_tag):
        joined.update({(r.get("start"), r["end"], r["filed"]): r for r in rows})
    merged = ttm_for_rows(joined.values(), splits)
    for rows in reversed(by_tag):
        merged.update(ttm_for_rows(rows, splits))
    return merged


def income_rows(facts):
    rows = facts.get("NetIncomeLoss", {}).get("units", {}).get("USD", [])
    return {(row.get("start"), row["end"], row["val"]) for row in rows}


def join_companies(companies):
    """Add the filings of an older company number to the newest one.

    A shared net income figure proves that both numbers are the same business.
    """
    if not companies:
        return {}
    newest, *older = companies
    for facts in older:
        if newest and not income_rows(newest) & income_rows(facts):
            continue
        for tag, body in facts.items():
            units = newest.setdefault(tag, {"units": {}})["units"]
            for unit, rows in body["units"].items():
                units[unit] = rows + units.get(unit, [])
    return newest


def first_filed(facts):
    """Return {period end: date of the first filing that covers it}."""
    filed = {}
    for tag in REVENUE + OPERATING_CASH + EPS:
        for rows in facts.get(tag, {}).get("units", {}).values():
            for row in rows:
                if row["form"].startswith("10-"):
                    end = date.fromisoformat(row["end"])
                    day = date.fromisoformat(row["filed"])
                    filed[end] = min(filed.get(end, day), day)
    return filed


def build_periods(facts, splits):
    """One row for each quarter end, oldest first."""
    revenue = ttm(facts, REVENUE, "USD")
    cash = ttm(facts, OPERATING_CASH, "USD")
    capex = ttm(facts, CAPEX, "USD")
    eps = ttm(facts, EPS, "USD/shares", splits)
    filed = first_filed(facts)

    periods = []
    for end in sorted(set(revenue) | set(cash) | set(eps)):
        has_fcf = end in cash and end in capex
        periods.append(
            {
                "end": end,
                "known": min(filed.get(end, end + LATEST_FILING), end + LATEST_FILING),
                "revenue": revenue.get(end),
                "fcf": cash[end] - abs(capex[end]) if has_fcf else None,
                "eps": eps.get(end),
            }
        )
    return periods


def daily_pe(days, closes, periods):
    """Price divided by the TTM EPS that was public on each day."""
    known = [(p["known"], p["end"], p["eps"]) for p in periods if p["eps"] is not None]
    known.sort()
    starts = [k[0] for k in known]
    best, newest = [], None
    for item in known:
        if newest is None or item[1] > newest[1]:
            newest = item
        best.append(newest)

    result = []
    for day, close in zip(days, closes):
        i = bisect_right(starts, day) - 1
        if i < 0:
            result.append(None)
            continue
        _, end, eps = best[i]
        fresh = (day - end).days <= 220
        result.append(round(close / eps, 2) if fresh and eps > 0 else None)
    return result
