"""Data providers.

A provider is a module with two functions:

    fetch(ticker) -> JSON data, exactly what the cache keeps
    parse(ticker, raw) -> list of Row, with no network calls

To add one, write the module, add it to PROVIDERS, and put its name in ORDER.
"""

from data.providers import sec, yahoo

PROVIDERS = {"yahoo": yahoo, "sec": sec}

# The first provider that has a value wins. The others check it.
ORDER = {
    "price": ["yahoo"],
    "revenue": ["sec"],
    "fcf": ["sec"],
    "eps": ["sec"],
}
