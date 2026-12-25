"""Data providers.

A provider is a module with two functions:

    fetch(ticker, calls)      get each answer with calls.get(name, url), or save
                              the answer of a client library with calls.keep
    parse(ticker, replies)    turn {name: decoded reply} into a list of Row

The cache saves each full reply between the two steps. parse makes no calls.

To add one, write the module, add it to PROVIDERS, and put its name in ORDER.
"""

from data.providers import sec, sp500, yahoo

PROVIDERS = {"yahoo": yahoo, "sec": sec, "sp500": sp500}

# The first provider that has a value wins. The others check it.
ORDER = {
    "price": ["yahoo"],
    "revenue": ["sec"],
    "operating_income": ["sec"],
    "interest": ["sec"],
    "net_income": ["sec"],
    "fcf": ["sec"],
    "stock_pay": ["sec"],
    "eps": ["sec"],
    "shares": ["sec"],
    "debt": ["sec"],
    "cash": ["sec"],
    "equity": ["sec"],
    "dividends": ["yahoo"],
    "fee": ["yahoo"],
    "top_10": ["yahoo"],
    "index_earnings": ["sp500"],
}
