# onechart

Two charts for one stock, for the last 5 years:

- **Price.** The gray band is the usual price range: the middle half of the P/E values from these 5 years, multiplied by the earnings per share at each date. The color shows the P/E: green when it is low for this company, red when it is high. A company with little or no profit uses price to revenue.
- **Revenue, operating profit, and cash kept** in dollars, for each 12 months. Cash kept is free cash flow less the stock that the company paid its staff. Red means that the company burned cash.

Two numbers with their 5-year trends are below the charts:

- **Net debt** is debt less cash and short-term investments, without leases. It is red above 3 years of operating profit.
- **Return on capital** is operating profit after a flat 21% tax, divided by debt plus equity less cash. It is red below 10%.

The band compares a company only with its own past. It does not show what the stock is worth.

```bash
./run.sh
```

Open http://localhost:5090 and type a ticker. You need [uv](https://docs.astral.sh/uv/).

The line has one point for each week. Move the pointer over it to read a week. The arrow keys also work, and Shift moves 13 weeks.

## Data layer

The `data/` package gives every value in one format. The page reads the same rows from `/api/<ticker>`.

```bash
uv run python -m data AAPL          # summary
uv run python -m data AAPL --json   # the full reply
uv run python -m data --reparse     # build all rows again, with no downloads
```

One row looks like this (`data/model.py`):

| Field | Meaning |
|---|---|
| `metric` | From a provider: `price`, `revenue`, `operating_income`, `fcf`, `stock_pay`, `eps`, `shares`, `debt`, `cash`, `equity`. Calculated: `pe`, `ps`, `fcf_after_stock_pay`, `net_debt`, `roic` |
| `span` | `day`, `quarter`, or `12m` |
| `period_end` | Last day of the period |
| `known_on` | Day that the value became public |
| `value`, `unit` | Full dollars, dollars per share, shares, or a ratio |
| `source` | Provider name |
| `check` | `agree`, `disagree`, or `single` when no other provider has it |

- Each value is what the company first reported, not a later restatement.
- Per-share values use today's share count, so splits do not show as jumps.
- Free cash flow is operating cash less equipment and capitalized software.
- `pe` is the price divided by the 12-month diluted EPS that was public on that day.
- `ps` is the price divided by the 12-month sales per share that were public on that day.
- `shares` is the average diluted count that the company filed. It is never calculated for a missing quarter.
- `debt`, `cash`, and `equity` have the span `day`. `cash` includes short-term investments. `debt` leaves out leases.
- Banks and brokers have no `debt`, `cash`, or `equity`. A company that pays interest but has no usable debt label has no `debt`.
- `debt` is 0 when a company has no debt label and its interest is below 0.1% of revenue.
- A missing value has no row.

### Add a provider

1. Write `data/providers/<name>.py` with two functions. `fetch(ticker, calls)` gets each answer with `calls.get(name, url)`, or saves the answer of a client library such as `yfinance` with `calls.keep`. `parse(ticker, replies)` turns the saved replies into rows.
2. Add it to `PROVIDERS` in `data/providers/__init__.py`.
3. Put its name in `ORDER` for each metric that it has. The first provider with a value wins, and the others check it.

### Cache

`.cache/data.db` is a SQLite file:

| Table | Contents |
|---|---|
| `replies` | The full answer of each API or client call, with its URL or call, status, and time. Only the newest good reply stays. |
| `rows` | The format above, built from the replies. |
| `refreshes` | When each provider last finished for a ticker. |

Data refreshes after one day. If a provider fails, the last good replies and rows stay. API keys and tokens are removed from the saved URL.

### Fixes

`data/providers/sec_fixes.json` holds the few values that the SEC API lacks. Nvidia and Amazon used their own label for equipment spending in some periods. Those totals come from Alpha Vantage and from later filings.

## Settings

| Variable | Default |
|---|---|
| `PORT` | `5090` |
| `HOST` | `127.0.0.1` |
| `SEC_USER_AGENT` | `onechart/0.1` |

## Tests

```bash
uv run pytest
```
