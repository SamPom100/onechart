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


def sales_per_share(sales, shares):
    """12-month sales divided by the newest share count of the same period."""
    # A quarter average is newer than a year average, so it wins.
    counts = {row.period_end: row for row, _ in sorted(shares, key=lambda e: e[0].span == "quarter")}
    return [
        (replace(row, value=row.value / counts[row.period_end].value, unit=f"{row.unit}/share"), check)
        for row, check in sales
        if row.period_end in counts
    ]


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
    prices, eps, sales, income, fcf, stock_pay, debt, cash, equity = (
        [entry for entry in picked if (entry[0].metric, entry[0].span) == wanted]
        for wanted in [
            ("price", "day"), ("eps", "12m"), ("revenue", "12m"), ("operating_income", "12m"),
            ("fcf", "12m"), ("stock_pay", "12m"), ("debt", "day"), ("cash", "day"), ("equity", "day"),
        ]
    )
    shares = [entry for entry in picked if entry[0].metric == "shares"]
    picked += subtract("fcf_after_stock_pay", fcf, stock_pay)
    picked += subtract("net_debt", debt, cash)
    picked += return_on_capital(income, debt, cash, equity)
    if prices:
        start = prices[0][0].period_end
        picked = [entry for entry in picked if entry[0].period_end >= start]
    picked += price_multiple("pe", prices, eps)
    picked += price_multiple("ps", prices, sales_per_share(sales, shares))
    return {
        "ticker": ticker,
        "name": yahoo.company_name(saved_replies(ticker, "yahoo", store)),
        "refreshed_at": {name: when.isoformat() for name, when in store.refreshed_at(ticker).items()},
        "errors": errors,
        "rows": [row.to_json() | {"check": check} for row, check in picked],
    }
