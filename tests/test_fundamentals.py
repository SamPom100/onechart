from datetime import date

import pytest

from fundamentals import build_periods, daily_pe, join_companies, ttm
from sharadar import build_periods as sharadar_periods


def row(start, end, val, filed, form="10-Q"):
    return {"start": start, "end": end, "val": val, "filed": filed, "form": form}


def facts(tag, rows, unit="USD"):
    return {tag: {"units": {unit: rows}}}


YEAR_TO_DATE = [
    row("2023-01-01", "2023-03-31", 10, "2023-05-01"),
    row("2023-01-01", "2023-06-30", 30, "2023-08-01"),
    row("2023-01-01", "2023-09-30", 60, "2023-11-01"),
    row("2023-01-01", "2023-12-31", 100, "2024-02-01", "10-K"),
    row("2024-01-01", "2024-03-31", 15, "2024-05-01"),
]


def test_ttm_from_year_to_date_totals():
    result = ttm(facts("Revenues", YEAR_TO_DATE), ["Revenues"], "USD")
    assert result == {date(2023, 12, 31): 100, date(2024, 3, 31): 105}


def test_ttm_bridges_a_quarter_that_nobody_filed():
    rows = [r for r in YEAR_TO_DATE if r["end"] != "2023-06-30"]
    assert ttm(facts("Revenues", rows), ["Revenues"], "USD")[date(2024, 3, 31)] == 105


def test_ttm_joins_a_tag_change():
    data = facts("Revenues", YEAR_TO_DATE[:4])
    data |= facts("SalesRevenueNet", YEAR_TO_DATE[4:])
    assert ttm(data, ["Revenues", "SalesRevenueNet"], "USD")[date(2024, 3, 31)] == 105


def test_eps_split_applies_only_to_filings_before_the_split():
    rows = [
        row("2022-01-01", "2022-12-31", 8.0, "2023-02-01", "10-K"),
        row("2023-01-01", "2023-12-31", 3.0, "2024-02-01", "10-K"),
    ]
    data = facts("EarningsPerShareDiluted", rows, "USD/shares")
    periods = build_periods(data, [(date(2023, 6, 1), 4.0)])
    assert [p["eps"] for p in periods] == [2.0, 3.0]


def test_missing_capex_gives_no_free_cash_flow():
    data = facts("NetCashProvidedByUsedInOperatingActivities", YEAR_TO_DATE)
    assert all(p["fcf"] is None for p in build_periods(data, []))


def test_pe_uses_only_public_earnings():
    periods = [
        {"end": date(2023, 12, 31), "known": date(2024, 2, 1), "eps": 2.0},
        {"end": date(2024, 3, 31), "known": date(2024, 5, 1), "eps": 4.0},
        {"end": date(2024, 6, 30), "known": date(2024, 8, 1), "eps": -1.0},
    ]
    days = [date(2024, 1, 15), date(2024, 4, 15), date(2024, 5, 1), date(2024, 8, 1)]
    assert daily_pe(days, [40, 40, 40, 40], periods) == [None, 20, 10, None]


def test_join_needs_a_shared_figure():
    old = facts("NetIncomeLoss", [YEAR_TO_DATE[0], YEAR_TO_DATE[1]])
    same = facts("NetIncomeLoss", [YEAR_TO_DATE[1]])
    other = facts("NetIncomeLoss", [YEAR_TO_DATE[4]])
    assert len(join_companies([same, old])["NetIncomeLoss"]["units"]["USD"]) == 3
    assert len(join_companies([other, old])["NetIncomeLoss"]["units"]["USD"]) == 1


def test_sharadar_rows():
    restated = [{"reportperiod": "2024-03-31", "revenueusd": "5", "fcf": "", "epsdil": "1.5"}]
    original = [{"reportperiod": "2024-03-31", "date": "2024-05-01"}]
    assert sharadar_periods(restated, original) == [
        {
            "end": date(2024, 3, 31),
            "known": date(2024, 5, 1),
            "revenue": pytest.approx(5),
            "fcf": None,
            "eps": pytest.approx(1.5),
        }
    ]
