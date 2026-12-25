"""Data providers.

A provider is a module with two functions:

    fetch(ticker, calls)      get each answer with calls.get(name, url), or save
                              the answer of a client library with calls.keep
    parse(ticker, replies)    turn {name: decoded reply} into a list of Row

The cache saves each full reply between the two steps. parse makes no calls.

To add one, write the module, add it to PROVIDERS, and put its name in ORDER.
"""

from data.providers import sec, shiller, yahoo, yahoo_estimates, yahoo_reports

PROVIDERS = {
    "yahoo": yahoo,
    "sec": sec,
    "yahoo_reports": yahoo_reports,
    "yahoo_estimates": yahoo_estimates,
    "shiller": shiller,
}

# The first provider that has a value wins. The others check it.
REPORTS = ["sec", "yahoo_reports"]
ORDER = {
    "price": ["yahoo"],
    "revenue": REPORTS,
    "revenue_growth": ["sec"],
    "operating_income": REPORTS,
    "interest": REPORTS,
    "net_income": REPORTS,
    "fcf": REPORTS,
    "stock_pay": REPORTS,
    "eps": [*REPORTS, "shiller"],
    "shares": ["sec"],
    "spin_off": ["sec"],
    "debt": REPORTS,
    "cash": REPORTS,
    "equity": REPORTS,
    "dividends": ["yahoo"],
    "fee": ["yahoo"],
    "top_10": ["yahoo"],
    "expected_growth": ["yahoo_estimates"],
    "market_pe": ["shiller"],
}
