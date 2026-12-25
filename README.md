# onechart

Plots a stock's price against its normal P/E range, with revenue, profit, and free cash flow underneath.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/aapl-dark.png">
  <img alt="AAPL" src="docs/aapl-light.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/msft-dark.png">
  <img alt="MSFT" src="docs/msft-light.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/meta-dark.png">
  <img alt="META" src="docs/meta-light.png">
</picture>

## Usage

```bash
./run.sh
```

Then open http://localhost:5090 and type a ticker. Needs [uv](https://docs.astral.sh/uv/).

The gray band is the middle half of the stock's P/E over the last 5 years, multiplied by its earnings per share. Below the band means it's cheap compared to its own history. Hover over the band to see the math.

Don't trade on it. In a backtest of 397 large companies from 2015 to 2025, the "cheap" ones beat the median stock 51% of the time.

Data comes from SEC filings and Yahoo Finance. No API keys.
