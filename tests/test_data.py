import json
from datetime import date, datetime, timedelta, timezone

import pytest

from data import calls, service
from data.calls import Calls
from data.model import Row
from data.providers import sec, shiller, yahoo, yahoo_estimates, yahoo_reports
from data.store import Store


def make(metric="eps", end="2024-03-31", value=1.0, source="a", span="12m", known=None, unit="USD/share"):
    end = date.fromisoformat(end)
    known = date.fromisoformat(known) if known else end
    return Row("TEST", metric, span, end, known, value, unit, source)


def filed(start, end, val, day, form="10-Q"):
    return {"start": start, "end": end, "val": val, "filed": day, "form": form}


def label(name, rows, unit="USD"):
    return {name: {"units": {unit: rows}}}


YEAR_TO_DATE = [
    filed("2023-01-01", "2023-03-31", 10, "2023-05-01"),
    filed("2023-01-01", "2023-06-30", 30, "2023-08-01"),
    filed("2023-01-01", "2023-09-30", 60, "2023-11-01"),
    filed("2023-01-01", "2023-12-31", 100, "2024-02-01", "10-K"),
    filed("2024-01-01", "2024-03-31", 15, "2024-05-01"),
]
CASH = "NetCashProvidedByUsedInOperatingActivities"


def parse(facts, splits=(), ticker="TEST"):
    replies = {"splits": splits, "facts 1": {"facts": {"us-gaap": facts}}, "facts 2": None}
    rows = sec.parse(ticker, replies)
    return {(r.metric, r.span, r.period_end.isoformat()): r for r in rows}


# Format


def test_row_rejects_bad_values():
    with pytest.raises(ValueError):
        make(value=float("nan"))
    with pytest.raises(ValueError):
        make(metric="typo")
    with pytest.raises(ValueError):
        make(known="2024-01-01")


# SEC


def test_sec_splits_year_to_date_totals_into_quarters():
    rows = parse(label("Revenues", YEAR_TO_DATE))
    assert [rows["revenue", "quarter", f"2023-{end}"].value for end in ("03-31", "06-30", "09-30", "12-31")] == [10, 20, 30, 40]
    assert rows["revenue", "12m", "2023-12-31"].value == 100
    assert rows["revenue", "12m", "2024-03-31"].value == 105


def test_sec_bridges_a_missing_quarter_and_a_label_change():
    facts = label("Revenues", [r for r in YEAR_TO_DATE[:4] if r["end"] != "2023-06-30"])
    facts |= label("SalesRevenueNet", YEAR_TO_DATE[4:])
    assert parse(facts)["revenue", "12m", "2024-03-31"].value == 105


def test_sec_adjusts_only_eps_filed_before_the_split():
    rows = [
        filed("2022-01-01", "2022-12-31", 8.0, "2023-02-01", "10-K"),
        filed("2023-01-01", "2023-12-31", 3.0, "2024-02-01", "10-K"),
    ]
    found = parse(label("EarningsPerShareDiluted", rows, "USD/shares"), [["2023-06-01T00:00:00-04:00", 4.0]])
    assert [r.value for r in found.values()] == [2.0, 3.0]


def test_sec_uses_basic_eps_only_for_a_loss():
    rows = [
        filed("2022-01-01", "2022-12-31", -2.0, "2023-02-01", "10-K"),
        filed("2023-01-01", "2023-12-31", 3.0, "2024-02-01", "10-K"),
    ]
    found = parse(label("EarningsPerShareBasic", rows, "USD/shares"))
    assert [r.value for r in found.values()] == [-2.0]


def test_sec_uses_the_first_filing():
    again = filed("2023-01-01", "2023-03-31", 11, "2024-05-01")
    row = parse(label("Revenues", [YEAR_TO_DATE[0], again]))["revenue", "quarter", "2023-03-31"]
    assert (row.value, row.known_on) == (10, date(2023, 5, 1))


def test_sec_free_cash_flow_needs_capex_and_subtracts_software():
    facts = label(CASH, YEAR_TO_DATE)
    assert parse(facts) == {}
    year = YEAR_TO_DATE[3]
    facts |= label("PaymentsToAcquirePropertyPlantAndEquipment", [year | {"val": 20}])
    facts |= label("PaymentsToDevelopSoftware", [year | {"val": 5}])
    assert parse(facts)["fcf", "12m", "2023-12-31"].value == 75


def test_sec_does_not_mix_original_and_restated_values():
    restated = [row | {"val": row["val"] * 9, "filed": "2025-02-01"} for row in YEAR_TO_DATE[3:]]
    rows = parse(label("Revenues", [*YEAR_TO_DATE, *restated]))
    assert rows["revenue", "12m", "2023-12-31"].value == 100
    assert rows["revenue", "12m", "2024-03-31"].value == 105


def test_sec_ignores_a_full_year_total_labeled_as_a_quarter():
    wrong = filed("2023-10-01", "2023-12-31", 100, "2024-02-01", "10-K")
    rows = parse(label("Revenues", [*YEAR_TO_DATE, wrong]))
    assert rows["revenue", "quarter", "2023-12-31"].value == 40


def test_sec_finds_a_mislabeled_full_year_under_another_label():
    wrong = filed("2023-10-01", "2023-12-31", 100, "2024-02-01", "10-K")
    facts = label("Revenues", [wrong]) | label("RevenueFromContractWithCustomerExcludingAssessedTax", YEAR_TO_DATE)
    assert parse(facts)["revenue", "quarter", "2023-12-31"].value == 40


def test_sec_growth_uses_the_two_quarters_of_one_filing():
    # The company spun off half of itself, so the new filing restates last year from 10 to 5.
    restated = filed("2023-01-01", "2023-03-31", 5, "2024-05-01")
    rows = parse(label("Revenues", [*YEAR_TO_DATE, restated]))
    assert rows["revenue_growth", "quarter", "2024-03-31"].value == 2
    assert rows["revenue", "quarter", "2023-03-31"].value == 10


def test_sec_does_not_mix_totals_from_before_and_after_a_spin_off():
    # The annual report covers the smaller company. The nine months still include the old one.
    year = [filed("2024-01-01", "2024-09-30", 90, "2024-11-01"), filed("2024-01-01", "2024-12-31", 100, "2025-02-01", "10-K"),
            filed("2023-01-01", "2023-12-31", 50, "2025-02-01", "10-K")]
    rows = parse(label("Revenues", [*YEAR_TO_DATE, *year]))
    assert rows["revenue", "12m", "2024-12-31"].value == 100
    assert ("revenue", "quarter", "2024-12-31") not in rows


def test_sec_growth_of_the_last_quarter_comes_from_totals():
    year = [filed("2024-01-01", "2024-09-30", 90, "2024-11-01"), filed("2024-01-01", "2024-12-31", 150, "2025-02-01", "10-K")]
    assert parse(label("Revenues", [*YEAR_TO_DATE, *year]))["revenue_growth", "quarter", "2024-12-31"].value == 0.5


@pytest.mark.parametrize("ratio, spin_off", [
    (2, False), (1.5, False), (4 / 3, False), (0.1, False), (1.05, False), (1.998, False),
    (1.281, True), (6.665, True), (0.9535, True), (1.046, True),
])
def test_a_split_with_an_odd_ratio_is_a_spin_off(ratio, spin_off):
    assert sec.is_spin_off(ratio) == spin_off


def test_sec_adjusts_a_report_from_before_a_spin_off_by_its_period():
    eps = label("EarningsPerShareDiluted", [YEAR_TO_DATE[3] | {"val": 10}], "USD/shares")
    after = [["2024-01-15", 1.281]]  # after the year, and before its report
    assert parse(eps, after)["eps", "12m", "2023-12-31"].value == round(10 / 1.281, 6)
    assert parse(eps, [["2024-01-15", 2]])["eps", "12m", "2023-12-31"].value == 10


def test_sec_uses_the_day_of_a_late_report():
    late = filed("2024-01-01", "2024-03-31", 15, "2024-11-07")
    company = {"filings": {"recent": {"form": ["8-K", "10-Q"], "reportDate": ["2024-03-31"] * 2, "filingDate": ["2024-04-20", "2024-11-07"]}}}
    replies = {"splits": [], "company": company, "facts 1": {"facts": {"us-gaap": label("Revenues", [late])}}}
    [row] = [row for row in sec.parse("TEST", replies) if row.metric == "revenue"]
    assert row.known_on == date(2024, 11, 7)


def test_sec_uses_the_larger_equipment_label():
    year = YEAR_TO_DATE[3]
    facts = label(CASH, [year])
    facts |= label("PaymentsToAcquirePropertyPlantAndEquipment", [year | {"val": 4}])
    facts |= label("PaymentsToAcquireProductiveAssets", [year | {"val": 20}])
    assert parse(facts)["fcf", "12m", "2023-12-31"].value == 80


def test_sec_share_counts_are_filed_averages_on_todays_split_basis():
    rows = [
        filed("2023-07-01", "2023-09-30", 10, "2023-11-01"),
        filed("2023-01-01", "2023-09-30", 9, "2023-11-01"),
        filed("2023-01-01", "2023-12-31", 9.5, "2024-02-01", "10-K"),
    ]
    name = "WeightedAverageNumberOfDilutedSharesOutstanding"
    found = parse(label(name, rows, "shares"), [["2023-12-01T00:00:00-05:00", 2.0]])
    assert {key[1:]: row.value for key, row in found.items()} == {
        ("quarter", "2023-09-30"): 20, ("12m", "2023-12-31"): 9.5}


def test_sec_joins_only_the_same_company():
    old = label("NetIncomeLoss", YEAR_TO_DATE[:2])
    same = label("NetIncomeLoss", YEAR_TO_DATE[1:2])
    other = label("NetIncomeLoss", YEAR_TO_DATE[4:])
    assert len(sec.join_companies([same, old])["NetIncomeLoss"]["units"]["USD"]) == 3
    assert len(sec.join_companies([other, old])["NetIncomeLoss"]["units"]["USD"]) == 1


# Yahoo


def on(day, val, filed_on):
    return {"end": day, "val": val, "filed": filed_on, "form": "10-Q"}


def test_sec_adds_debt_labels_once():
    day, filed_on = "2024-03-31", "2024-05-01"

    def debt(**labels):
        facts = label("StockholdersEquity", [on(day, 50, filed_on)]) | label("Revenues", YEAR_TO_DATE)
        for name, value in labels.items():
            facts |= label(name, [on(day, value, filed_on)])
        row = parse(facts).get(("debt", "day", day))
        return row and row.value

    assert debt(LongTermDebtNoncurrent=100, LongTermDebtCurrent=10, ShortTermBorrowings=5) == 115
    assert debt(LongTermDebtNoncurrent=100, DebtCurrent=15, LongTermDebtCurrent=10) == 115
    assert debt(LongTermDebtNoncurrent=100, LongTermDebtCurrent=10, ShortTermBorrowings=10) == 110
    assert debt(LongTermDebt=20, ConvertibleDebtCurrent=20) == 20
    assert debt(ShortTermBorrowings=5) is None
    assert debt() is None


def test_sec_industry_code_marks_a_finance_company():
    codes = {"6021": True, "6211": True, "6331": True, "7372": False, "6798": False, "": False}
    assert {code: sec.is_finance({"sic": code}) for code in codes} == codes
    assert not sec.is_finance(None)


def test_a_finance_company_with_a_current_operating_income_is_a_normal_company():
    old = make("operating_income", "2015-12-31", 1, "sec", unit="USD")
    new = make("operating_income", "2024-03-31", 1, "sec", unit="USD")
    revenue = make("revenue", "2024-03-31", 1, "sec", unit="USD")
    assert service.is_finance({"sic": "6211"}, [revenue, old])
    assert not service.is_finance({"sic": "6211"}, [revenue, new])
    assert not service.is_finance({"sic": "7372"}, [revenue])
    assert not service.is_finance({"sic": "6211"}, [])


def test_sec_adds_the_two_parts_of_bank_revenue():
    parts = label("InterestIncomeExpenseNet", YEAR_TO_DATE) | label("NoninterestIncome", YEAR_TO_DATE)
    assert parse(parts)["revenue", "12m", "2023-12-31"].value == 200
    # The other label holds only the fees.
    assert parse(parts | label("Revenues", YEAR_TO_DATE))["revenue", "12m", "2023-12-31"].value == 200


def reports(currency="USD"):
    quarters = {"2023-06-30": 1, "2023-09-30": 2, "2023-12-31": 3, "2024-03-31": 4}
    empty = {f"{table} {span}": {} for table in yahoo_reports.TABLES for span in ("yearly", "quarterly")}
    return empty | {
        "about": {"info": {"financialCurrency": currency, "currency": "USD"}, "day": "2024-05-10"},
        "income quarterly": {end: {"TotalRevenue": value, "DilutedEPS": None} for end, value in quarters.items()},
        "balance quarterly": {"2024-03-31": {"TotalAssets": 9, "LongTermDebt": 5, "StockholdersEquity": 4}},
    }


def test_yahoo_reports_add_four_quarters_and_read_the_balance():
    rows = {(r.metric, r.span, r.period_end.isoformat()): r for r in yahoo_reports.parse("TEST", reports())}
    assert rows["revenue", "12m", "2024-03-31"].value == 10
    assert rows["revenue", "12m", "2024-03-31"].known_on == date(2024, 5, 10)
    assert (rows["debt", "day", "2024-03-31"].value, rows["equity", "day", "2024-03-31"].value) == (5, 4)
    assert not [key for key in rows if key[0] in ("eps", "cash")]


def test_yahoo_reports_skip_a_foreign_currency_and_a_fund():
    assert yahoo_reports.parse("TEST", reports("TWD")) == []
    assert yahoo_reports.parse("TEST", {}) == []


def test_second_source_fills_a_gap_and_checks_the_rest():
    order = {"debt": ["a", "b"]}
    rows = [make("debt", "2024-03-29", 100, "a", "day", unit="USD"),
            make("debt", "2024-03-31", 150, "b", "day", unit="USD"),
            make("debt", "2024-06-30", 160, "b", "day", unit="USD")]
    assert [(row.value, check) for row, check in service.pick(rows, order)] == [(100, "disagree"), (160, "single")]


def test_sources_with_other_period_ends_line_up():
    rows = [make("debt", "2024-03-29", 100, "sec", "day", unit="USD"),
            make("cash", "2024-03-31", 30, "yahoo_reports", "day", unit="USD"),
            make("cash", "2024-06-30", 40, "yahoo_reports", "day", unit="USD")]
    assert [row.period_end.isoformat() for row in service.align(rows)] == ["2024-03-29", "2024-03-29", "2024-06-30"]


def test_a_fund_follows_the_index_only_one_for_one():
    def prices(moves):
        level, rows = 100.0, []
        for i, move in enumerate(moves):
            level *= 1 + move
            rows.append((make("price", (date(2023, 1, 1) + timedelta(days=i)).isoformat(), level, span="day", unit="USD"), "single"))
        return rows

    market = [0.01 * ((i * 7) % 5 - 2) for i in range(400)]
    other = [0.01 * ((i * 3) % 7 - 3) for i in range(400)]
    assert service.follows(prices([move + 0.0001 for move in market]), prices(market))
    assert not service.follows(prices([2 * move for move in market]), prices(market))
    assert not service.follows(prices(other), prices(market))
    assert not service.follows(prices(market[:100]), prices(market[:100]))


def test_a_typing_error_in_net_income_does_not_replace_a_filed_share_count():
    ends = ["2021-12-31", "2022-12-31", "2023-12-31"]
    shares = [(make("shares", end, 60e6, unit="shares"), "single") for end in ends]
    eps = [(make("eps", end, -2), "single") for end in ends]
    net = [(make("net_income", end, value, unit="USD"), "single") for end, value in zip(ends, [-120e6, -118e6, -120])]
    assert service.share_counts(shares, net, eps)[date(2023, 12, 31)] == 60e6


def test_share_history_takes_a_spin_off_out_of_the_count():
    counts = {date(2023, 12, 31): 1281, date(2024, 12, 31): 990}
    sources = [(make("shares", day.isoformat(), 1, unit="shares"), "single") for day in counts]
    prices = [(make("price", day, 10, span="day", unit="USD"), "single") for day in ("2014-06-02", "2024-12-31")]
    spin_off = [(make("spin_off", "2024-04-02", 1.281, span="day", unit="ratio"), "single")]
    assert [row.value for row, _ in service.share_history(counts, sources, prices, spin_off)] == [1000, 990]


def test_operating_income_with_a_short_history_gives_way_to_net_income():
    short = [(make("operating_income", f"{year}-12-31", unit="USD"), "single") for year in (2022, 2023, 2024)]
    long = [(make("net_income", f"{year}-12-31", unit="USD"), "single") for year in range(2015, 2025)]
    assert not service.full_history(short, long)
    assert service.full_history(long, short) and service.full_history(short, short)


def test_index_earnings_that_collapse_give_no_label():
    eps = [(make("eps", f"{year}-12-31", value), "single") for year, value in [(2006, 80), (2007, 66), (2008, 15)]]
    assert service.has_collapsed(eps) and not service.has_collapsed(eps[:2])


def test_net_debt_is_debt_less_cash_on_the_same_day():
    def day(metric, end, value):
        return make(metric, end, value, span="day", unit="USD"), "single"

    debt = [day("debt", "2024-03-31", 100), day("debt", "2024-06-30", 90)]
    [(row, _)] = service.subtract("net_debt", debt, [day("cash", "2024-03-31", 20)])
    assert (row.metric, row.value) == ("net_debt", 80)


@pytest.mark.parametrize("listed, ends", [
    ("2014-06-02", ["2021-09-30", "2022-03-31", "2023-03-31"]),  # an old company keeps all
    ("2021-07-29", ["2023-03-31"]),                              # a new one starts a year later
])
def test_share_history_skips_the_year_after_an_ipo(listed, ends):
    counts = {date(2021, 9, 30): 600, date(2022, 3, 31): 860, date(2023, 3, 31): 880, date(2023, 6, 30): 0.0009}
    sources = [(make("shares", day.isoformat(), 1, unit="shares"), "single") for day in counts]
    prices = [(make("price", day, 10, span="day", unit="USD"), "single") for day in (listed, "2024-06-30")]
    rows = [row for row, _ in service.share_history(counts, sources, prices)]
    assert [row.period_end.isoformat() for row in rows] == ends
    assert (rows[-1].metric, rows[-1].value, rows[-1].unit) == ("share_count", 880, "shares")


def test_yahoo_parse():
    days = ["2024-01-02T00:00:00-05:00", "2024-01-03T00:00:00-05:00"]
    table = {"columns": ["Open", "Close"], "index": days, "data": [[5.0, 5.5], [6.0, None]]}
    rows = yahoo.parse("TEST", {"history": {"table": table, "metadata": {"currency": "USD"}}})
    assert yahoo.company_name({"history": {"metadata": {"shortName": "Test"}}}) == "Test"
    assert yahoo.company_name({}) is None
    assert rows == [make("price", "2024-01-02", 5.5, "yahoo", "day", unit="USD")]


# Pick and P/E


ORDER = {"eps": ["a", "b", "c"], "price": ["a"]}


def test_first_source_wins_and_others_check_it():
    def result(*rows):
        return [(row.value, row.source, check) for row, check in service.pick(rows, ORDER)]

    near = dict(end="2024-03-25", source="b")
    assert result(make()) == [(1.0, "a", "single")]
    assert result(make(value=1.02, **near), make()) == [(1.0, "a", "agree")]
    assert result(make(), make(value=2, **near)) == [(1.0, "a", "disagree")]
    assert result(make(), make(value=2, **near), make(source="c")) == [(1.0, "a", "agree")]
    assert result(make(), make(end="2023-12-31", source="b")) == [(1.0, "b", "single"), (1.0, "a", "single")]
    assert result(make(source="not in the order")) == []


def test_pe_uses_only_public_positive_current_eps():
    eps = [
        (make(end="2023-12-31", known="2024-02-01", value=2.0), "agree"),
        (make(end="2024-03-31", known="2024-05-01", value=4.0), "single"),
        (make(end="2024-06-30", known="2024-08-01", value=-1.0), "single"),
    ]
    days = ["2024-01-15", "2024-04-15", "2024-05-01", "2024-08-01", "2026-01-01"]
    prices = [(make("price", day, 40, span="day", unit="USD"), "single") for day in days]
    found = service.price_multiple("pe", prices, eps)
    assert [(r.period_end.isoformat(), r.value, check) for r, check in found] == [
        ("2024-04-15", 20, "agree"), ("2024-05-01", 10, "single")]


def test_share_count_prefers_the_quarter_average_and_fixes_a_bad_one():
    sales = [(make("revenue", value=100, unit="USD"), "agree"), (make("revenue", "2023-12-31", 90, unit="USD"), "agree")]
    shares = [
        (make("shares", value=10, span="quarter", unit="shares"), "single"),
        (make("shares", value=20, unit="shares"), "single"),
    ]
    counts = service.share_counts(shares)
    assert service.divide_by_shares(sales, counts) == [(make("revenue", value=10), "agree")]
    net, eps = [(make("net_income", value=30, unit="USD"), "single")], [(make(value=3.0), "single")]
    assert service.share_counts(shares, net, eps) == counts
    in_millions = [(make("shares", value=0.00001, unit="shares"), "single")]
    assert list(service.share_counts(in_millions, net, eps).values()) == [10]
    assert list(service.share_counts([], net, eps).values()) == [10]


def test_core_income_leaves_out_gains_and_pays_interest():
    income = [(make("operating_income", value=110, unit="USD"), "single")]
    interest = [(make("interest", "2023-12-31", 10, unit="USD"), "single")]
    [(row, _)] = service.core_income(income, interest)
    assert row.value == 79


def test_share_history_starts_again_after_a_reverse_split():
    counts = {date(2023, 12, 31): 646, date(2024, 3, 31): 609, date(2024, 6, 30): 319}
    sources = [(make("shares", day.isoformat(), 1, unit="shares"), "single") for day in counts]
    prices = [(make("price", day, 10, span="day", unit="USD"), "single") for day in ("2014-06-02", "2024-06-30")]
    assert [row.value for row, _ in service.share_history(counts, sources, prices)] == [319]


def test_growth_compares_the_same_quarter_of_last_year():
    revenue = [(make("revenue", end, value, span="quarter", unit="USD"), "agree") for end, value in [
        ("2023-04-02", 100), ("2023-06-30", 50), ("2024-03-31", 120), ("2024-06-30", 40)]]
    assert [(row.metric, row.span, row.value) for row, _ in service.growth(revenue)] == [
        ("revenue_growth", "quarter", 0.2), ("revenue_growth", "quarter", -0.2)]


def test_a_restated_quarter_marks_a_changed_company():
    revenue = [(make("revenue", end, value, span="quarter", unit="USD"), "agree") for end, value in [
        ("2023-03-31", 100), ("2023-06-30", 100), ("2024-03-31", 60), ("2024-06-30", 105)]]
    # The first filing says that last year was 50, not 100. The second one says 100.
    growth = [(make("revenue_growth", end, value, span="quarter", unit="ratio"), "single")
              for end, value in [("2024-03-31", 0.2), ("2024-06-30", 0.05)]]
    [(row, _)] = service.restatements(revenue, growth)
    assert (row.metric, row.period_end, row.value) == ("restated", date(2024, 3, 31), -0.5)


def test_margin_is_profit_on_each_dollar_and_can_be_negative():
    revenue = [(make("revenue", end, 200, unit="USD"), "agree") for end in ("2023-12-31", "2024-12-31")]
    profit = [(make("operating_income", end, value, unit="USD"), "single")
              for end, value in [("2023-12-31", -20), ("2024-12-31", 60), ("2025-12-31", 80)]]
    assert [(row.value, check) for row, check in service.margin(profit, revenue)] == [(-0.1, "single"), (0.3, "single")]


def estimates(day="2026-07-02", analysts=20):
    years = {"0y": {"avg": 120, "yearAgoRevenue": 100, "numberOfAnalysts": 20},
             "+1y": {"avg": 180, "yearAgoRevenue": 120, "numberOfAnalysts": analysts}}
    year_end = int(datetime(2026, 12, 31, tzinfo=timezone.utc).timestamp())
    return {"revenue": {"day": day, "year_end": year_end, "years": years}}


@pytest.mark.parametrize("day, growth", [
    ("2025-12-31", 0.2),   # all of the current company year is left
    ("2027-01-20", 0.5),   # the year is over, but its report is not out
    ("2026-07-02", 0.364),  # half of each
])
def test_expected_growth_covers_the_next_12_months(day, growth):
    [row] = yahoo_estimates.parse("TEST", estimates(day))
    assert (row.metric, row.value) == ("expected_growth", growth)


def test_expected_growth_needs_enough_analysts():
    assert yahoo_estimates.parse("TEST", estimates(analysts=2)) == []
    assert yahoo_estimates.parse("TEST", {}) == []
    assert yahoo_estimates.parse("TEST", {"revenue": {"day": "2026-07-02", "year_end": 1, "years": {}}}) == []


def test_fund_dividends_count_each_payment_once():
    paid = [(date(2023, 12, 20), 4), (date(2024, 6, 20), 1), (date(2024, 12, 18), 5), (date(2025, 6, 24), 2)]
    assert yahoo.yearly_dividends(paid) == [(date(2024, 12, 18), 6), (date(2025, 6, 24), 7)]


def test_fund_dividends_skip_a_year_with_a_missing_payment():
    paid = [(date(year, month, 20), 1) for year in (2023, 2024, 2025) for month in (3, 6, 9, 12)]
    paid.remove((date(2025, 9, 20), 1))
    days = [day.isoformat() for day, _ in yahoo.yearly_dividends(paid)]
    assert days == ["2024-03-20", "2024-06-20", "2024-09-20", "2024-12-20", "2025-03-20", "2025-06-20"]


def test_shiller_keeps_only_quarter_ends():
    table = "Date,SP500,Earnings\n2024-03-01,5000,200\n2024-04-01,5000,210\n2024-06-01,6000,\n"
    [row, market] = shiller.parse(shiller.INDEX, {"table": table})
    assert (row.metric, row.value, row.period_end) == ("eps", 200, date(2024, 3, 31))
    # The earnings of March are public on May 30, so only June has a P/E.
    assert (market.metric, market.value, market.period_end) == ("market_pe", 30, date(2024, 6, 1))
    assert shiller.parse("TEST", {}) == []



# Cache


class Provider:
    def __init__(self):
        self.count, self.value, self.broken = 0, 1.0, False

    def fetch(self, ticker, calls):
        calls.get("quote", "https://example.com/quote", {"symbol": ticker, "api_key": "secret"})

    def send(self, url, params, headers):
        self.count += 1
        body = {"value": self.value, "extra": "a field that parse does not use"}
        return 500 if self.broken else 200, json.dumps(body).encode()

    def parse(self, ticker, replies):
        return [make(value=replies["quote"]["value"], source="a")]


@pytest.fixture
def provider(monkeypatch):
    provider = Provider()
    monkeypatch.setattr(service, "PROVIDERS", {"a": provider})
    monkeypatch.setattr(calls, "send", provider.send)
    return provider


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data.db")


def test_cache_keeps_the_full_reply_without_secrets(store, provider):
    service.refresh("TEST", store)
    [reply] = store.load_replies("TEST", "a")
    assert reply.json()["extra"]
    assert (reply.name, reply.status) == ("quote", 200)
    assert reply.url == "https://example.com/quote?symbol=TEST&api_key=HIDDEN"


def test_cache_lasts_a_day_and_survives_an_outage(store, provider, monkeypatch):
    assert service.refresh("TEST", store) == {}
    service.refresh("TEST", store)
    assert provider.count == 1

    monkeypatch.setattr(service, "MAX_AGE", timedelta(0))
    provider.broken = True
    assert service.refresh("TEST", store) == {"a": "quote: the provider answered 500"}
    assert store.load_rows("TEST") == [make(value=1.0)]
    assert store.load_replies("TEST", "a")[0].json()["value"] == 1.0

    provider.broken, provider.value = False, 2.0
    service.refresh("TEST", store)
    assert store.load_rows("TEST") == [make(value=2.0)]
    assert len(store.load_replies("TEST", "a")) == 1


def test_a_reply_that_does_not_parse_is_saved_and_tried_again(store, provider, monkeypatch):
    def fail(ticker, replies):
        raise KeyError("new format")

    monkeypatch.setattr(provider, "parse", fail)
    assert "a" in service.refresh("TEST", store)
    assert "a" in service.refresh("TEST", store)
    assert len(store.load_replies("TEST", "a")) == 1


def test_reparse_uses_the_saved_reply(store, provider):
    service.refresh("TEST", store)
    provider.parse = lambda ticker, replies: [make(value=replies["quote"]["value"] * 10, source="a")]
    service.reparse(store)
    assert store.load_rows("TEST") == [make(value=10.0)]
    assert provider.count == 1


def test_keep_saves_a_client_answer(store):
    one = Calls("TEST", store)
    answer = {"day": date(2024, 1, 2), "volume": 7}
    assert one.keep("history", "client.history()", answer) == {"day": "2024-01-02", "volume": 7}
    assert one.keep("filings", "client.filings()", None) is None
    store.save_replies("TEST", "a", one.replies)
    assert store.load_replies("TEST", "a") == one.replies


def test_missing_and_shared_replies(store, monkeypatch):
    sent = []

    def answer(url, params, headers):
        sent.append(url)
        return (404, b"<html>") if "missing" in url else (200, b"{}")

    monkeypatch.setattr(calls, "send", answer)
    one = Calls("TEST", store)
    assert one.get("m", "https://example.com/missing", missing_ok=True) is None
    with pytest.raises(OSError):
        one.get("m", "https://example.com/missing")
    assert one.get_shared("map", "https://example.com/map", "a") == {}
    assert Calls("OTHER", store).get_shared("map", "https://example.com/map", "a") == {}
    assert sent.count("https://example.com/map") == 1
    assert store.saved() == []
