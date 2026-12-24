"""The SQLite cache: raw provider replies, and the rows that come from them."""

import json
import sqlite3
import zlib
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from data.model import Row

PATH = Path(__file__).resolve().parent.parent / ".cache" / "data.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS raw (
    ticker TEXT, provider TEXT, fetched_at TEXT NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY (ticker, provider)
);
CREATE TABLE IF NOT EXISTS rows (
    ticker TEXT, metric TEXT, span TEXT, period_end TEXT, known_on TEXT NOT NULL,
    value REAL NOT NULL, unit TEXT NOT NULL, source TEXT,
    PRIMARY KEY (ticker, metric, span, period_end, source)
) WITHOUT ROWID;
"""


class Store:
    def __init__(self, path=PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def save_raw(self, ticker, provider, raw):
        body = zlib.compress(json.dumps(raw).encode())
        now = datetime.now(timezone.utc).isoformat()
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO raw VALUES (?, ?, ?, ?)", (ticker, provider, now, body))

    def load_raw(self, ticker, provider):
        with closing(self.connect()) as db:
            found = db.execute(
                "SELECT body FROM raw WHERE ticker = ? AND provider = ?", (ticker, provider)
            ).fetchone()
        return json.loads(zlib.decompress(found[0])) if found else None

    def fetched_at(self, ticker):
        """Return {provider: time of its last good reply}."""
        with closing(self.connect()) as db:
            found = db.execute("SELECT provider, fetched_at FROM raw WHERE ticker = ?", (ticker,))
            return {provider: datetime.fromisoformat(when) for provider, when in found}

    def tickers(self):
        with closing(self.connect()) as db:
            return [t for (t,) in db.execute("SELECT DISTINCT ticker FROM raw ORDER BY ticker")]

    def replace_rows(self, ticker, source, rows):
        """Swap all rows of one source in one transaction."""
        values = [
            (r.ticker, r.metric, r.span, r.period_end.isoformat(), r.known_on.isoformat(),
             r.value, r.unit, r.source)
            for r in rows
        ]
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM rows WHERE ticker = ? AND source = ?", (ticker, source))
            db.executemany("INSERT INTO rows VALUES (?, ?, ?, ?, ?, ?, ?, ?)", values)

    def load_rows(self, ticker):
        with closing(self.connect()) as db:
            found = db.execute(
                "SELECT * FROM rows WHERE ticker = ? ORDER BY metric, span, period_end", (ticker,)
            ).fetchall()
        return [
            Row(t, metric, span, date.fromisoformat(end), date.fromisoformat(known), value, unit, source)
            for t, metric, span, end, known, value, unit, source in found
        ]
