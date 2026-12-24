"""Refresh the cache, pick the best source for each value, and calculate P/E."""

import logging
from bisect import bisect_right
from datetime import datetime, timedelta, timezone

from data.calls import Calls
from data.model import Row
from data.providers import ORDER, PROVIDERS, yahoo
from data.store import Store

MAX_AGE = timedelta(days=1)
# Sources date the same quarter up to two weeks apart.
SAME_PERIOD = timedelta(days=16)
# EPS older than this is not current. A quarter plus the longest filing time is 215 days.
STALE_EPS = timedelta(days=220)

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


def price_to_earnings(prices, eps):
    """Daily price divided by the newest 12-month EPS that was public on that day.

    Both arguments and the result are [(row, check)]. The check comes from the EPS.
    """
    starts, public = [], []
    for row, check in sorted(eps, key=lambda entry: (entry[0].known_on, entry[0].period_end)):
        if not public or row.period_end > public[-1][0].period_end:
            starts.append(row.known_on)
            public.append((row, check))

    result = []
    for price, _ in prices:
        i = bisect_right(starts, price.period_end) - 1
        if i < 0:
            continue
        earnings, check = public[i]
        same_currency = earnings.unit == f"{price.unit}/share"
        fresh = price.period_end - earnings.period_end <= STALE_EPS
        if same_currency and fresh and earnings.value > 0:
            row = Row(price.ticker, "pe", "day", price.period_end, price.known_on,
                      round(price.value / earnings.value, 4), "ratio",
                      f"{price.source}+{earnings.source}")
            result.append((row, check))
    return result


def load(ticker, store=None):
    """Return everything the app needs for one ticker, as plain JSON data."""
    store = store or Store()
    ticker = ticker.strip().upper().replace(".", "-")
    errors = refresh(ticker, store)
    picked = pick(store.load_rows(ticker))
    prices = [entry for entry in picked if entry[0].metric == "price"]
    eps = [entry for entry in picked if (entry[0].metric, entry[0].span) == ("eps", "12m")]
    if prices:
        start = prices[0][0].period_end
        picked = [entry for entry in picked if entry[0].period_end >= start]
    picked += price_to_earnings(prices, eps)
    return {
        "ticker": ticker,
        "name": yahoo.company_name(saved_replies(ticker, "yahoo", store)),
        "refreshed_at": {name: when.isoformat() for name, when in store.refreshed_at(ticker).items()},
        "errors": errors,
        "rows": [row.to_json() | {"check": check} for row, check in picked],
    }
