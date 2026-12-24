# onechart

One chart for one stock: price with revenue, free cash flow, and P/E.

```bash
./run.sh
```

Open http://localhost:5090 and type a ticker. You need [uv](https://docs.astral.sh/uv/).

Click a series to hide it. Move the pointer over the chart to read a day.

## Data

Prices come from Yahoo Finance through `yfinance`. Financials come from one of two sources:

| Source | Cost | Notes |
|---|---|---|
| SEC (default) | Free, no key | Raw company filings. Some companies have gaps, and spin-offs can give wrong totals. |
| [Sharadar](https://sharadar.com/pricing) | Paid | Normalized and split-adjusted. Set `SHARADAR_API_KEY`. |

`SHARADAR_API_KEY=test-api-key ./run.sh` tries Sharadar for the Dow 30, with 5 years of data.

- Revenue and free cash flow are totals for the last 12 months.
- P/E uses the diluted earnings that were public on that day, adjusted for later splits.
- A missing value stays empty. The chart never estimates one.

## Settings

| Variable | Default |
|---|---|
| `PORT` | `5090` |
| `HOST` | `127.0.0.1` |
| `SEC_USER_AGENT` | `onechart/0.1` |

## Tests

```bash
uv run --with pytest --with yfinance python -m pytest
```
