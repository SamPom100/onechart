"""Refresh the cache, pick the best source for each value, and calculate price multiples."""

import logging
from bisect import bisect_right
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from data.calls import Calls
from data.providers import ORDER, PROVIDERS, yahoo
from data.store import Store

MAX_AGE = timedelta(days=1)
# Sources date the same quarter up to two weeks apart.
SAME_PERIOD = timedelta(days=16)
# A filing older than this is not current. A quarter plus the longest filing time is 215 days.
STALE = timedelta(days=220)
# One flat rate, because real tax bills jump from year to year. It is the US federal rate.
TAX = 0.21

log = logging.getLogger(__name__)


def refresh(ticker, store, force=False):
    """Download what is old. If a provider fails, its last good rows stay.

    Return {provider: error message}.
    """
    refreshed = store.refreshed_at(ticker)
    now = datetime.now(timezone.utc)
    errors = {}
    for name, provider in PROVIDERS.items():
        if not force and name in refreshed and now - refreshed[name] < MAX_AGE:
            continue
        try:
            calls = Calls(ticker, store)
            provider.fetch(ticker, calls)
            store.save_replies(ticker, name, calls.replies)
            store.replace_rows(ticker, name, parse(ticker, name, store), now)
        except Exception as error:
            log.warning("%s: %s failed: %r", ticker, name, error)
            errors[name] = str(error)
    return errors


def saved_replies(ticker, name, store):
    return {reply.name: reply.json() for reply in store.load_replies(ticker, name)}


def parse(ticker, name, store):
    """Build rows from the saved replies of one provider."""
    return PROVIDERS[name].parse(ticker, saved_replies(ticker, name, store))


def reparse(store):
    """Build all rows again from the saved replies. Use it after a parser change."""
    for ticker, name in store.saved():
        if name in PROVIDERS:
            store.replace_rows(ticker, name, parse(ticker, name, store))


def agree(a, b):
    """True within 2 percent, or 3 cents for per-share values."""
    room = 0.03 if a.unit.endswith("/share") else 0
    return abs(a.value - b.value) <= max(0.02 * abs(a.value), room)


def pick(rows, order=ORDER):
    """Return [(row, check)] with one row for each period.

    The check is "agree", "disagree", or "single" when no other source has it.
    """
    groups = {}
    for row in rows:
        if row.source in order.get(row.metric, []):
            groups.setdefault((row.metric, row.span), {}).setdefault(row.source, []).append(row)

    result = []
    for (metric, _), by_source in groups.items():
        chosen = []
        for source in order[metric]:
            unmatched = []
            for row in by_source.get(source, []):
                near = [
                    entry for entry in chosen
                    if abs(entry[0].period_end - row.period_end) <= SAME_PERIOD
                ] if row.span != "day" else []
                if near:
                    entry = min(near, key=lambda e: abs(e[0].period_end - row.period_end))
                    entry[1].append(agree(entry[0], row))
                else:
                    unmatched.append((row, []))
            chosen += unmatched
        for row, checks in sorted(chosen, key=lambda entry: entry[0].period_end):
            result.append((row, "single" if not checks else "agree" if any(checks) else "disagree"))
    return result


def share_counts(shares, net_income=(), eps=()):
    """Return {period end: share count}.

    Net income divided by EPS gives the average count of the year. It fills the gaps, and it
    replaces a filed count in the wrong unit, such as millions.
    """
    # A quarter average is newer than a year average, so it wins.
    counts = {row.period_end: row.value for row, _ in sorted(shares, key=lambda e: e[0].span == "quarter")}
    per_share = {row.period_end: row.value for row, _ in eps}
    for row, _ in net_income:
        earned = per_share.get(row.period_end, 0)
        # A small EPS has too few digits to divide by.
        if abs(earned) < 0.5 or row.value / earned <= 0:
            continue
        implied = row.value / earned
        if not 0.1 < counts.get(row.period_end, 0) / implied < 10:
            counts[row.period_end] = implied
    return counts


def divide_by_shares(rows, counts):
    return [
        (replace(row, value=row.value / counts[row.period_end], unit=f"{row.unit}/share"), check)
        for row, check in rows
        if row.period_end in counts
    ]


def core_income(income, interest):
    """Operating income less interest and a flat tax.

    It leaves out gains and losses on investments, which can double the net income of a year.
    """
    paid = sorted((row.period_end, abs(row.value)) for row, _ in interest)
    result = []
    for row, check in income:
        recent = [value for end, value in paid if timedelta(0) <= row.period_end - end <= timedelta(days=380)]
        value = (row.value - (recent[-1] if recent else 0)) * (1 - TAX)
        result.append((replace(row, value=value), check))
    return result


def fund_earnings(prices, index_earnings):
    """The earnings behind one fund share, from the earnings for each dollar of its index."""
    months = {}
    for row, _ in prices:
        months.setdefault((row.period_end.year, row.period_end.month), []).append(row)
    result = []
    for row, check in index_earnings:
        days = months.get((row.period_end.year, row.period_end.month))
        if days:
            # The index level in the table is a monthly average, so the price is one too.
            value = row.value * sum(day.value for day in days) / len(days)
            result.append((replace(row, metric="eps", value=value, unit=f"{days[0].unit}/share"), check))
    return result


def return_on_equity(net_income, equity):
    """12-month net income divided by the average equity of now and one year ago."""
    owned = {row.period_end: row.value for row, _ in equity}
    result = []
    for row, check in net_income:
        year_ago = row.period_end - timedelta(days=365)
        before = next((day for day in owned if abs(day - year_ago) <= SAME_PERIOD), None)
        if before is None or row.period_end not in owned or min(owned[before], owned[row.period_end]) <= 0:
            continue
        value = round(row.value * 2 / (owned[before] + owned[row.period_end]), 4)
        result.append((replace(row, metric="roe", value=value, unit="ratio"), check))
    return result


def price_multiple(metric, prices, per_share):
    """Daily price divided by the newest 12-month value per share that was public on that day.

    Both lists and the result are [(row, check)]. The check comes from the value per share.
    """
    starts, public = [], []
    for row, check in sorted(per_share, key=lambda entry: (entry[0].known_on, entry[0].period_end)):
        if not public or row.period_end > public[-1][0].period_end:
            starts.append(row.known_on)
            public.append((row, check))

    result = []
    for price, _ in prices:
        i = bisect_right(starts, price.period_end) - 1
        if i < 0:
            continue
        base, check = public[i]
        same_currency = base.unit == f"{price.unit}/share"
        fresh = price.period_end - base.period_end <= STALE
        if same_currency and fresh and base.value > 0:
            row = replace(price, metric=metric, value=round(price.value / base.value, 4),
                          unit="ratio", source=f"{price.source}+{base.source}")
            result.append((row, check))
    return result


def subtract(metric, left, right):
    """One value less another of the same day and currency."""
    others = {(row.period_end, row.unit): row for row, _ in right}
    return [
        (replace(row, metric=metric, value=row.value - others[row.period_end, row.unit].value), check)
        for row, check in left
        if (row.period_end, row.unit) in others
    ]


def return_on_capital(income, debt, cash, equity):
    """12-month operating income after tax, divided by the capital in the business.

    Capital is debt plus equity less cash, as the average of now and one year ago.
    A loss, or a company with no capital of its own, has no value.
    """
    owed, liquid, owned = ({row.period_end: row.value for row, _ in rows} for rows in (debt, cash, equity))
    capital = {day: owed[day] + owned[day] - liquid[day] for day in owed.keys() & liquid.keys() & owned.keys()}
    result = []
    for row, check in income:
        year_ago = row.period_end - timedelta(days=365)
        before = next((day for day in capital if abs(day - year_ago) <= SAME_PERIOD), None)
        if row.value <= 0 or before is None or row.period_end not in capital:
            continue
        average = (capital[row.period_end] + capital[before]) / 2
        if capital[row.period_end] > 0 and capital[before] > 0:
            value = round(row.value * (1 - TAX) / average, 4)
            result.append((replace(row, metric="roic", value=value, unit="ratio"), check))
    return result


def load(ticker, store=None):
    """Return everything the app needs for one ticker, as plain JSON data."""
    store = store or Store()
    ticker = ticker.strip().upper().replace(".", "-")
    errors = refresh(ticker, store)
    picked = pick(store.load_rows(ticker))
    prices, eps, sales, income, interest, net, fcf, stock_pay, debt, cash, equity, dividends, index = (
        [entry for entry in picked if (entry[0].metric, entry[0].span) == wanted]
        for wanted in [
            ("price", "day"), ("eps", "12m"), ("revenue", "12m"), ("operating_income", "12m"),
            ("interest", "12m"), ("net_income", "12m"), ("fcf", "12m"), ("stock_pay", "12m"),
            ("debt", "day"), ("cash", "day"), ("equity", "day"), ("dividends", "12m"),
            ("index_earnings", "12m"),
        ]
    )
    counts = share_counts([entry for entry in picked if entry[0].metric == "shares"], net, eps)
    replies = saved_replies(ticker, "yahoo", store)
    picked += subtract("fcf_after_stock_pay", fcf, stock_pay)
    picked += subtract("net_debt", debt, cash)
    picked += return_on_capital(income, debt, cash, equity)
    picked += return_on_equity(net, equity)
    if prices:
        start = prices[0][0].period_end
        picked = [entry for entry in picked if entry[0].period_end >= start]
    picked += price_multiple("pe", prices, eps or fund_earnings(prices, index))
    picked += price_multiple("operating_pe", prices, divide_by_shares(core_income(income, interest), counts))
    picked += price_multiple("ps", prices, divide_by_shares(sales, counts))
    picked += price_multiple("pb", prices, divide_by_shares(equity, counts))
    picked += price_multiple("pd", prices, dividends)
    return {
        "ticker": ticker,
        "name": yahoo.company_name(replies),
        "fund": yahoo.is_fund(replies),
        "refreshed_at": {name: when.isoformat() for name, when in store.refreshed_at(ticker).items()},
        "errors": errors,
        "rows": [row.to_json() | {"check": check} for row, check in picked],
    }
