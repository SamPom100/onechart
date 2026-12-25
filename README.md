# onechart

Two charts for one stock, for the last 5 years:

- **Price.** The gray band is the usual price range: the middle half of the P/E values from these 5 years, multiplied by the earnings per share at each date. The color shows the P/E: pale when it is low for this company, strong when it is high. Each week uses only the 5 years before it, so the past shows what the page said at that time.
- **Revenue, operating profit, and cash kept** in dollars, for each 12 months. Cash kept is free cash flow less the stock that the company paid its staff. Red means that the company burned cash.

The title says if the price is high or low **against the past of the same company**. It does not say what the stock is worth or which stocks do better. In a test of an earlier version on 397 large companies from 2015 to 2025, "cheaper" stocks beat the typical company in 51% of the cases. These rules keep it honest:

- **Multiple:** P/E on operating profit. If that has gaps or swings too much, the filed P/E. If that does too, price to revenue.
- **Edge:** a label starts 5% outside the usual range and ends at the edge of the range, so it does not change each week.
- **Profit check:** when today's profit per $1 changes the P/E by 15% or more against its 5-year middle, the title of the chart gives the P/E at that middle when you hold the pointer over it. "If its profit lasts" means that the label is different there, or that the label uses price to revenue, which does not show profit.
- **Market:** the P/E of the S&P 500 is next to the P/E of the company. The index uses filed earnings, and the company uses operating profit, so a small difference means nothing.
- **Loss:** a cheap label says "but it loses money" when there is no profit.
- **No label** when the data covers less than 95% of the weeks or less than a year, for 4 quarters after a spin-off or a restatement of last year's revenue by more than 10%, or while the profit of the S&P 500 is under half of its 5-year high. An acquisition does not show.

Four numbers are below the charts, each with up to 9 years of history and its value 3, 6, and 9 years ago:

- **Revenue growth** compares the newest quarter with the same quarter one year ago. The open dot is what analysts expect for the next 12 months. It needs at least 5 analysts.
- **Kept from each $1** is the part of each dollar of revenue that stays as operating profit in 12 months. The dotted line is its middle of the last 5 years.
- **Debt minus cash** is debt less cash and short-term investments, without leases.
- **Shares since** a year is the change in the number of shares, with the shares promised to staff. Fewer shares mean that each one is a larger part of the company. The count starts one year after an IPO, and again after a reverse split that Yahoo does not list.

Hold the pointer over a title or a number to read what it means.

Some tickers show other figures:

- **Finance companies:** net profit, and the owners' money in place of debt. Customer money moves through their cash and debt, so those figures mean little.
- **Funds that follow the S&P 500:** the P/E of the index against its range since 1990, dividends for one share, dividend yield, largest holdings, and cost.
- **Other funds:** the same, but with no usual range, because there is no free P/E history. Dividends are not used as a price test: they gave a different answer from the P/E for the S&P 500.

No ticker has a rule of its own. The data decides:

- A finance company has an SEC industry code from 6000 to 6499 and files no current operating income.
- A fund follows the S&P 500 when its daily moves have a correlation of at least 0.99 with the index and a slope from 0.95 to 1.05.

```bash
./run.sh
```

Open http://localhost:5090 and type a ticker. You need [uv](https://docs.astral.sh/uv/).

The line has one point for each week. Move the pointer over it to read a week. The numbers below the charts follow it. The arrow keys also work, and Shift moves 13 weeks.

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
| `metric` | From a provider: `price`, `revenue`, `revenue_growth`, `operating_income`, `fcf`, `stock_pay`, `interest`, `net_income`, `eps`, `shares`, `debt`, `cash`, `equity`, `dividends`, `fee`, `top_10`, `expected_growth`, `market_pe`, `spin_off`. Calculated: `pe`, `operating_pe`, `ps`, `pd`, `fcf_after_stock_pay`, `net_debt`, `margin`, `restated`, `share_count` |
| `span` | `day`, `quarter`, or `12m` |
| `period_end` | Last day of the period |
| `known_on` | Day that the value became public |
| `value`, `unit` | Full dollars, dollars per share, shares, or a ratio |
| `source` | Provider name |
| `check` | `agree`, `disagree`, or `single` when no other provider has it |

- Each value is what the company first reported, not a later restatement.
- Per-share values use today's share count, so splits do not show as jumps.
- The SEC filings come first. Yahoo's reports fill a value that a company does not label in a standard way, and they check the rest. Yahoo has only 5 quarters and 4 years, and it uses restated values.
- Free cash flow is operating cash less equipment and capitalized software. A company with no software label uses its purchases of intangible assets.
- `pe` is the price divided by the 12-month diluted EPS that was public on that day.
- `operating_pe` uses operating income less interest and a flat 21% tax. It leaves out gains on investments, which doubled the 2026 profit of Alphabet. The page shows this one as the P/E.
- `ps` and `pd` are the price divided by 12-month sales and 12-month dividends per share.
- `shares` is the average diluted count that the company filed. For a multiple, net income divided by EPS fills a missing count.
- `dividends` has no value for a year with a missing payment.
- `debt`, `cash`, and `equity` have the span `day`. `cash` includes short-term investments. `debt` leaves out leases.
- Finance companies have no `debt`, `cash`, or `fcf`.
- `revenue_growth` compares two quarters from the same filing. After a spin-off, the company restates last year, so its older filings are not comparable.
- `restated` is how much a filing changed the revenue of the same quarter one year ago. It has a row only above 10%.
- `market_pe` is the P/E of the S&P 500. A fund that follows the index has a row for each month since 1950. Others have only the newest one.
- `spin_off` is the price ratio of a spin-off. Yahoo lists it as a split, but a real split is a ratio of small whole numbers.
- The revenue of a bank is its net interest income plus its other income.
- A company with less than 5 years of operating income, and more of net profit, shows net profit.
- `expected_growth` mixes the estimates for this company year and the next one, by the part of this year that is left. Only the newest one is saved.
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
