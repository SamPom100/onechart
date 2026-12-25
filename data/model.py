"""The one format that providers, the cache, the backend, and the frontend share."""

import math
from dataclasses import asdict, dataclass
from datetime import date

METRICS = {
    "price", "revenue", "revenue_growth", "operating_income", "interest", "net_income", "fcf", "stock_pay",
    "eps", "shares", "spin_off", "debt", "cash", "equity",
    "dividends", "fee", "top_10", "expected_growth", "market_pe",
    "pe", "operating_pe", "ps", "pd", "fcf_after_stock_pay", "net_debt", "share_count",
    "margin", "restated",
}
SPANS = {"day", "quarter", "12m"}


@dataclass(frozen=True, slots=True)
class Row:
    """One value, as the company first reported it. A missing value has no row.

    Money is in full units of the currency. Per-share values use today's share
    count, so a later split changes old rows.
    """

    ticker: str
    metric: str
    span: str
    period_end: date
    known_on: date  # the day that the value became public
    value: float
    unit: str
    source: str

    def __post_init__(self):
        if self.metric not in METRICS or self.span not in SPANS:
            raise ValueError(f"Unknown metric or span: {self}")
        if not math.isfinite(self.value):
            raise ValueError(f"Not a number: {self}")
        if self.known_on < self.period_end:
            raise ValueError(f"Public before the period ended: {self}")

    def to_json(self):
        return asdict(self) | {
            "period_end": self.period_end.isoformat(),
            "known_on": self.known_on.isoformat(),
        }
