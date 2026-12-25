# onechart

Type a stock ticker and see on one page how the company is doing, and if its price is high compared with its own past.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/aapl-dark.png">
  <img alt="The page for Apple, more expensive than its own past" src="docs/aapl-light.png">
</picture>

Microsoft on the same day was cheaper than its own past, and Meta was in line with it:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/msft-dark.png">
  <img alt="The page for Microsoft, cheaper than its own past" src="docs/msft-light.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/meta-dark.png">
  <img alt="The page for Meta, in line with its own past" src="docs/meta-light.png">
</picture>

## Run it

You need [uv](https://docs.astral.sh/uv/).

```bash
./run.sh
```

Open http://localhost:5090. Set `HOST` or `PORT` to change the address. The tests run with `uv run pytest`.

## Read it

The gray band is what the stock would cost at its usual P/E, which is the middle half of its last 5 years. The price line gets stronger in color as the P/E goes up. Each week is compared only with the 5 years before it, so the past looks the way it did then.

The lower chart shows revenue, operating profit, and the cash that is left after equipment and stock pay to staff. Point at any week to see its numbers. Point at a title to see what it means.

"Cheaper than its own past" is not advice to buy. An earlier version was tested on 397 large companies from 2015 to 2025, and the cheaper stocks beat the typical company 51% of the time.

Banks and index funds show different numbers because debt or profit means something else for them. Most foreign companies show only a price.

## Where the data comes from

Everything is free. Company figures come from SEC filings, as first reported. Yahoo Finance has the prices and analyst estimates, and it fills gaps in the filings. The S&P 500 history is Robert Shiller's table. Answers stay in `.cache/data.db` for a day.

To see the numbers behind a page:

```bash
uv run python -m data AAPL
```

To add a source, copy one of the modules in `data/providers/` and register it in `data/providers/__init__.py`. The row format is in `data/model.py`, and the rules for each number are next to the code that calculates it.
