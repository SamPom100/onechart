"""The SQLite cache: full API replies, and the rows that come from them."""

import sqlite3
import zlib
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from data.calls import SHARED, Reply
from data.model import Row

PATH = Path(__file__).resolve().parent.parent / ".cache" / "data.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS replies (
    ticker TEXT, provider TEXT, name TEXT, url TEXT NOT NULL, status INTEGER NOT NULL,
    fetched_at TEXT NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY (ticker, provider, name)
);
CREATE TABLE IF NOT EXISTS rows (
    ticker TEXT, metric TEXT, span TEXT, period_end TEXT, known_on TEXT NOT NULL,
    value REAL NOT NULL, unit TEXT NOT NULL, source TEXT,
    PRIMARY KEY (ticker, metric, span, period_end, source)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS refreshes (
    ticker TEXT, provider TEXT, finished_at TEXT NOT NULL, PRIMARY KEY (ticker, provider)
);
"""


class Store:
    def __init__(self, path=PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def save_replies(self, ticker, provider, replies):
        """Keep only the newest set of replies from one provider."""
        values = [
            (ticker, provider, r.name, r.url, r.status, r.fetched_at.isoformat(), zlib.compress(r.body))
            for r in replies
        ]
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM replies WHERE ticker = ? AND provider = ?", (ticker, provider))
            db.executemany("INSERT INTO replies VALUES (?, ?, ?, ?, ?, ?, ?)", values)

    def load_replies(self, ticker, provider):
        """Return the replies in the order of the calls."""
        with closing(self.connect()) as db:
            found = db.execute(
                "SELECT name, url, status, body, fetched_at FROM replies"
                " WHERE ticker = ? AND provider = ? ORDER BY fetched_at", (ticker, provider)
            ).fetchall()
        return [
            Reply(name, url, status, zlib.decompress(body), datetime.fromisoformat(when))
            for name, url, status, body, when in found
        ]

    def load_reply(self, ticker, provider, name):
        """Return the decoded body of one reply, or None. It does not read the others."""
        with closing(self.connect()) as db:
            found = db.execute(
                "SELECT url, status, body FROM replies WHERE ticker = ? AND provider = ? AND name = ?",
                (ticker, provider, name),
            ).fetchone()
        return Reply(name, found[0], found[1], zlib.decompress(found[2])).json() if found else None

    def saved(self):
        """Return each (ticker, provider) that has replies."""
        with closing(self.connect()) as db:
            return db.execute(
                "SELECT DISTINCT ticker, provider FROM replies WHERE ticker <> ?", (SHARED,)
            ).fetchall()

    def keep_only(self, providers):
        """Delete everything from a provider that is no longer in use."""
        marks = ", ".join("?" * len(providers))
        with closing(self.connect()) as db, db:
            for table, column in [("replies", "provider"), ("refreshes", "provider"), ("rows", "source")]:
                db.execute(f"DELETE FROM {table} WHERE {column} NOT IN ({marks})", list(providers))

    def refreshed_at(self, ticker):
        """Return {provider: time that its rows were last brought up to date}."""
        with closing(self.connect()) as db:
            found = db.execute("SELECT provider, finished_at FROM refreshes WHERE ticker = ?", (ticker,))
            return {provider: datetime.fromisoformat(when) for provider, when in found}

    def replace_rows(self, ticker, provider, rows, finished_at=None):
        """Swap all rows of one provider in one transaction."""
        values = [
            (r.ticker, r.metric, r.span, r.period_end.isoformat(), r.known_on.isoformat(),
             r.value, r.unit, r.source)
            for r in rows
        ]
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM rows WHERE ticker = ? AND source = ?", (ticker, provider))
            db.executemany("INSERT INTO rows VALUES (?, ?, ?, ?, ?, ?, ?, ?)", values)
            if finished_at:
                db.execute(
                    "INSERT OR REPLACE INTO refreshes VALUES (?, ?, ?)",
                    (ticker, provider, finished_at.isoformat()),
                )

    def load_rows(self, ticker):
        with closing(self.connect()) as db:
            found = db.execute(
                "SELECT * FROM rows WHERE ticker = ? ORDER BY metric, span, period_end", (ticker,)
            ).fetchall()
        return [
            Row(t, metric, span, date.fromisoformat(end), date.fromisoformat(known), value, unit, source)
            for t, metric, span, end, known, value, unit, source in found
        ]
