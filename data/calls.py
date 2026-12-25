"""Every answer from a provider goes through here, so the cache keeps all of it."""

import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

USER_AGENT = "onechart/0.1"
SECRETS = {"api_key", "api_token", "apikey", "token"}
SHARED = "*"  # the ticker name for a reply that all tickers use


@dataclass(frozen=True)
class Reply:
    """One full answer from a web API or a client library."""

    name: str
    url: str  # or the library call, such as yfinance.Ticker("NET").get_splits()
    status: int
    body: bytes
    fetched_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def json(self):
        """The decoded body, or None if the provider said that it has no data."""
        return None if self.status == 404 else json.loads(self.body)


def send(url, params, headers):
    """Download from an ordinary web address."""
    request = urllib.request.Request(
        with_query(url, params),
        headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"} | headers,
    )
    try:
        response = urllib.request.urlopen(request, timeout=30)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return response.status, body


def with_query(url, params):
    return f"{url}?{urllib.parse.urlencode(params)}" if params else url


class Calls:
    """The API calls that one provider makes for one ticker."""

    def __init__(self, ticker, store):
        self.ticker = ticker
        self.store = store
        self.replies = []

    def get(self, name, url, params=None, headers=None, missing_ok=False, text=False):
        """Make a call and keep its reply under `name`. Return the decoded JSON.

        A 404 raises an error unless `missing_ok` is set. Then it gives None.
        Set `text` for an answer that is not JSON. It is saved as one JSON string.
        """
        params = params or {}
        status, body = send(url, params, headers or {})
        if status != 200 and not (status == 404 and missing_ok):
            raise OSError(f"{name}: the provider answered {status}")
        if text:
            body = json.dumps(body.decode()).encode()
        public = {key: "HIDDEN" if key in SECRETS else value for key, value in params.items()}
        self.replies.append(Reply(name, with_query(url, public), status, body))
        return self.replies[-1].json()

    def keep(self, name, call, answer):
        """Save the answer of a client library under `name`. Return it as JSON data."""
        body = json.dumps(answer, default=str).encode()
        self.replies.append(Reply(name, call, 200, body))
        return self.replies[-1].json()

    def get_shared(self, name, url, provider, max_age=timedelta(days=30), text=False):
        """Like `get`, for a file that covers all tickers. It is downloaded once."""
        for reply in self.store.load_replies(SHARED, provider):
            if reply.name == name and datetime.now(timezone.utc) - reply.fetched_at < max_age:
                return reply.json()
        calls = Calls(SHARED, self.store)
        data = calls.get(name, url, text=text)
        self.store.save_replies(SHARED, provider, calls.replies)
        return data
