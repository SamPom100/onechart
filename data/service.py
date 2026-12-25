"""Refresh the cache, pick the best source for each value, and calculate price multiples."""

import logging
import statistics
from bisect import bisect_right
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from data.calls import Calls
from data.providers import ORDER, PROVIDERS, sec, shiller, yahoo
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
    store.keep_only(PROVIDERS)
    for ticker, name in store.saved():
        store.replace_rows(ticker, name, parse(ticker, name, store))


def agree(a, b):
    """True within 2 percent, or 3 cents for per-share values."""
    room = 0.03 if a.unit.endswith("/share") else 0
    return abs(a.value - b.value) <= max(0.02 * abs(a.value), room)


def align(rows, exact="sec", other="yahoo_reports"):
    """Move the period ends of one source to those of the other, so that values can be combined.

    Yahoo uses the last day of the month, and a company can end its quarter some days before.
    """
    ends = sorted({row.period_end for row in rows if row.source == exact})
    result = []
    for row in rows:
        if row.source == other and ends:
            i = bisect_right(ends, row.period_end)
            near = min(ends[max(0, i - 1):i + 1], key=lambda end: abs(end - row.period_end))
            if abs(near - row.period_end) <= SAME_PERIOD:
                row = replace(row, period_end=near, known_on=max(near, row.known_on))
        result.append(row)
    return result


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
        alone = len(by_source) == 1
        for source in order[metric]:
            unmatched = []
            for row in by_source.get(source, []):
                near = [] if alone else [
                    entry for entry in chosen
                    if abs(entry[0].period_end - row.period_end) <= SAME_PERIOD
                ]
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


def follows(prices, index_prices):
    """True when the daily moves of a fund are the moves of the index, one for one."""
    index = {row.period_end: row.value for row, _ in index_prices}
    pairs = [(row.value, index[row.period_end]) for row, _ in prices if row.period_end in index]
    moves = [(a[0] / b[0] - 1, a[1] / b[1] - 1) for b, a in zip(pairs, pairs[1:])]
    if len(moves) < 250:
        return False
    fund, market = zip(*moves)
    slope = statistics.linear_regression(market, fund).slope
    return statistics.correlation(fund, market) >= 0.99 and 0.95 <= slope <= 1.05


def index_multiples(ticker, prices, fund, store):
    """The P/E of the S&P 500 today. A fund that follows it also gets each day and the long history."""
    refresh(shiller.INDEX, store)
    index = pick(store.load_rows(shiller.INDEX))
    index_prices, eps, history = (
        [entry for entry in index if entry[0].metric == metric] for metric in ("price", "eps", "market_pe")
    )
    daily = price_multiple("pe", index_prices, eps)
    found = [(replace(row, metric="market_pe"), check) for row, check in daily[-1:]]
    if fund and follows(prices, index_prices):
        days = {row.period_end for row, _ in prices}
        found = history + found + [entry for entry in daily if entry[0].period_end in days]
    return [(replace(row, ticker=ticker), check) for row, check in found]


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


def worse(*checks):
    return next(check for check in ("disagree", "single", "agree") if check in checks)


def subtract(metric, left, right):
    """One value less another of the same day and currency."""
    others = {(row.period_end, row.unit): (row, check) for row, check in right}
    result = []
    for row, check in left:
        if (row.period_end, row.unit) in others:
            other, other_check = others[row.period_end, row.unit]
            result.append((replace(row, metric=metric, value=row.value - other.value), worse(check, other_check)))
    return result


def growth(revenue):
    """Revenue of each quarter over the same quarter one year ago, less 1.

    It fills the quarters for which no filing gives both values.
    """
    totals = {row.period_end: row for row, _ in revenue}
    result = []
    for row, check in revenue:
        year_ago = row.period_end - timedelta(days=365)
        before = next((totals[day] for day in totals if abs(day - year_ago) <= SAME_PERIOD), None)
        if before and before.unit == row.unit and before.value > 0:
            value = round(row.value / before.value - 1, 4)
            result.append((replace(row, metric="revenue_growth", value=value, unit="ratio"), check))
    return result


def restatements(revenue, filed_growth):
    """How much a filing changed the revenue of the same quarter one year ago, when that is over 10%.

    A change of this size means that the company sold or spun off a business.
    """
    totals = {row.period_end: row.value for row, _ in revenue}
    result = []
    for row, check in filed_growth:
        year_ago = row.period_end - timedelta(days=365)
        before = next((totals[day] for day in totals if abs(day - year_ago) <= SAME_PERIOD), 0)
        if before <= 0 or row.period_end not in totals or row.value <= -1:
            continue
        change = totals[row.period_end] / (1 + row.value) / before - 1
        if abs(change) > 0.1:
            result.append((replace(row, metric="restated", value=round(change, 4)), check))
    return result


def margin(profit, revenue):
    """The part of each dollar of revenue that stays as profit."""
    totals = {(row.period_end, row.unit): (row.value, check) for row, check in revenue if row.value > 0}
    result = []
    for row, check in profit:
        if (row.period_end, row.unit) in totals:
            total, other_check = totals[row.period_end, row.unit]
            value = round(row.value / total, 4)
            result.append((replace(row, metric="margin", value=value, unit="ratio"), worse(check, other_check)))
    return result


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


def is_finance(company, rows):
    """True for a finance company by its SEC industry code, unless it now reports operating income.

    Customer money moves through the cash, debt, and cash flow of a finance company. One
    that reports an operating income runs like any other business.
    """
    filed = [row for row in rows if row.source == "sec"]
    operating = [row.period_end for row in filed if row.metric == "operating_income"]
    if not filed or not sec.is_finance(company):
        return False
    return not operating or max(row.period_end for row in filed) - max(operating) > timedelta(days=400)


def load(ticker, store=None):
    """Return everything the app needs for one ticker, as plain JSON data."""
    store = store or Store()
    ticker = ticker.strip().upper().replace(".", "-")
    errors = refresh(ticker, store)
    rows = store.load_rows(ticker)
    finance = is_finance(store.load_reply(ticker, "sec", "company"), rows)
    if finance:
        rows = [row for row in rows if row.metric not in ("operating_income", "debt", "cash", "fcf")]
    picked = pick(align(rows))
    prices, eps, quarters, sales, income, interest, net, fcf, stock_pay, debt, cash, equity, dividends = (
        [entry for entry in picked if (entry[0].metric, entry[0].span) == wanted]
        for wanted in [
            ("price", "day"), ("eps", "12m"), ("revenue", "quarter"), ("revenue", "12m"), ("operating_income", "12m"),
            ("interest", "12m"), ("net_income", "12m"), ("fcf", "12m"), ("stock_pay", "12m"),
            ("debt", "day"), ("cash", "day"), ("equity", "day"), ("dividends", "12m"),
        ]
    )
    counts = share_counts([entry for entry in picked if entry[0].metric == "shares"], net, eps)
    replies = saved_replies(ticker, "yahoo", store)
    picked += subtract("fcf_after_stock_pay", fcf, stock_pay)
    picked += subtract("net_debt", debt, cash)
    picked += return_on_capital(income, debt, cash, equity)
    picked += return_on_equity(net, equity)
    filed_growth = [entry for entry in picked if entry[0].metric == "revenue_growth"]
    known = {row.period_end for row, _ in filed_growth}
    picked += [entry for entry in growth(quarters) if entry[0].period_end not in known]
    picked += restatements(quarters, filed_growth)
    picked.sort(key=lambda entry: (entry[0].metric, entry[0].span, entry[0].period_end))
    picked += margin(income or net, sales)
    if prices:
        start = prices[0][0].period_end
        picked = [entry for entry in picked if entry[0].period_end >= start]
    picked += price_multiple("pe", prices, eps)
    picked += index_multiples(ticker, prices, yahoo.is_fund(replies), store)
    picked += price_multiple("operating_pe", prices, divide_by_shares(core_income(income, interest), counts))
    picked += price_multiple("ps", prices, divide_by_shares(sales, counts))
    picked += price_multiple("pb", prices, divide_by_shares(equity, counts))
    picked += price_multiple("pd", prices, dividends)
    return {
        "ticker": ticker,
        "name": yahoo.company_name(replies),
        "kind": "fund" if yahoo.is_fund(replies) else "finance" if finance else "company",
        "refreshed_at": {name: when.isoformat() for name, when in store.refreshed_at(ticker).items()},
        "errors": errors,
        "rows": [row.to_json() | {"check": check} for row, check in picked],
    }
