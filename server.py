# /// script
# requires-python = ">=3.11"
# dependencies = ["yfinance>=1.9"]
# ///
"""One chart: price with revenue, free cash flow, and P/E."""

import gzip
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yfinance as yf

import sharadar
from fundamentals import build_periods, daily_pe, join_companies

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / ".cache"
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "5090"))
SHARADAR_KEY = os.environ.get("SHARADAR_API_KEY")
SOURCE = "Sharadar" if SHARADAR_KEY else "SEC"
USER_AGENT = os.environ.get("SEC_USER_AGENT", "onechart/0.1")
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json"
TICKERS_URL = (
    "https://raw.githubusercontent.com/jadchaar/sec-cik-mapper/main/"
    "mappings/stocks/ticker_to_cik.json"
)
HOUR = 3600
FIRST_DAY = "2009-01-01"

locks = {}
locks_guard = threading.Lock()


class NotFound(Exception):
    pass


def cached(name, max_age, load):
    """Return the saved copy, or load it again when it is too old."""
    path = CACHE / f"{name}.json"
    if path.exists() and time.time() - path.stat().st_mtime < max_age:
        return json.loads(path.read_text())
    data = load()
    CACHE.mkdir(exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data))
    temporary.replace(path)
    return data


def fetch_json(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


def find_ciks(ticker, stock):
    """Return the company number, then an older one if the company has two."""
    ciks = []
    try:
        for filing in stock.sec_filings or []:
            match = re.search(r"_(\d+)$", filing.get("edgarUrl", ""))
            if match:
                ciks.append(int(match.group(1)))
                break
    except Exception as error:
        print(f"{ticker}: no Yahoo filing list ({error})")
    known = cached("tickers", 30 * 24 * HOUR, lambda: fetch_json(TICKERS_URL))
    if ticker in known and int(known[ticker]) not in ciks:
        ciks.append(int(known[ticker]))
    return ciks


def load_facts(cik):
    try:
        return fetch_json(FACTS_URL.format(cik))["facts"].get("us-gaap", {})
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return {}
        raise


def load_chart(ticker):
    stock = yf.Ticker(ticker)
    history = stock.history(start=FIRST_DAY, auto_adjust=False)
    history = history[history["Close"].notna()] if not history.empty else history
    if history.empty:
        raise NotFound(f"No price data for {ticker}")
    days = [stamp.date() for stamp in history.index]
    closes = [round(float(close), 4) for close in history["Close"]]
    splits = [
        (stamp.date(), float(ratio))
        for stamp, ratio in history["Stock Splits"].items()
        if ratio
    ]

    if SHARADAR_KEY:
        periods = sharadar.load_periods(ticker, SHARADAR_KEY)
    else:
        facts = join_companies([load_facts(cik) for cik in find_ciks(ticker, stock)])
        periods = build_periods(facts, splits)
    meta = stock.history_metadata or {}
    return {
        "ticker": ticker,
        "name": meta.get("longName") or meta.get("shortName") or ticker,
        "source": SOURCE,
        "currency": meta.get("currency") or "USD",
        "days": [day.isoformat() for day in days],
        "price": closes,
        "pe": daily_pe(days, closes, periods),
        "periods": [
            {key: val.isoformat() if isinstance(val, date) else val for key, val in p.items()}
            for p in periods
        ],
    }


def get_chart(ticker):
    with locks_guard:
        lock = locks.setdefault(ticker, threading.Lock())
    with lock:
        return cached(f"{SOURCE}-{ticker}", HOUR, lambda: load_chart(ticker))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self.reply(200, "text/html; charset=utf-8", (ROOT / "web/index.html").read_bytes())
        elif path.startswith("/api/"):
            self.chart(path.removeprefix("/api/").upper().replace(".", "-"))
        else:
            self.reply(404, "text/plain", b"Not found")

    def chart(self, ticker):
        if not re.fullmatch(r"[A-Z0-9-]{1,10}", ticker):
            return self.reply_json(400, {"error": "That is not a valid ticker."})
        try:
            self.reply_json(200, get_chart(ticker))
        except NotFound as error:
            self.reply_json(404, {"error": str(error)})
        except Exception as error:
            print(f"{ticker}: {error!r}")
            self.reply_json(502, {"error": f"Could not load {ticker}. Try again."})

    def reply_json(self, status, data):
        self.reply(status, "application/json", json.dumps(data).encode())

    def reply(self, status, kind, body):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
