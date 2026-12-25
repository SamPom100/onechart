"""Show or rebuild the data.

uv run python -m data AAPL          summary
uv run python -m data AAPL --json   the full reply
uv run python -m data --reparse     build all rows again, with no downloads
"""

import json
import sys

from data.service import load, reparse
from data.store import Store


def summarize(reply):
    print(reply["ticker"], *(f"{name} FAILED: {error}" for name, error in reply["errors"].items()))
    series = {}
    for row in reply["rows"]:
        series.setdefault((row["metric"], row["span"]), []).append(row)
    for (metric, span), rows in series.items():
        first, last = rows[0], rows[-1]
        print(f"  {metric:20}{span:8}{len(rows):5} rows  {first['period_end']} to {last['period_end']}"
              f"  latest {last['value']:,.2f} {last['unit']}  {last['source']}, {last['check']}")


arguments = sys.argv[1:]
if "--reparse" in arguments:
    reparse(Store())
elif not arguments:
    print(__doc__)
for name in [a for a in arguments if not a.startswith("--")]:
    answer = load(name)
    print(json.dumps(answer)) if "--json" in arguments else summarize(answer)
