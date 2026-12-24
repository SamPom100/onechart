"""Every download goes through here, so the cache gets each full reply."""

import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from yfinance.data import YfData

USER_AGENT = "onechart/0.1"
SECRETS = {"api_key", "api_token", "apikey", "crumb", "token"}
SHARED = "*"  # the ticker name for a reply that all tickers use


@dataclass(frozen=True)
class Reply:
    """One API reply, exactly as the provider sent it."""

    name: str
    url: str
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


def send_yahoo(url, params, headers):
    """Download from Yahoo. yfinance supplies the cookie and token that Yahoo wants."""
    response = YfData().get(url, params=params)
    return response.status_code, response.content


def with_query(url, params):
    return f"{url}?{urllib.parse.urlencode(params)}" if params else url


class Calls:
    """The API calls that one provider makes for one ticker."""

    def __init__(self, ticker, store):
        self.ticker = ticker
        self.store = store
        self.replies = []

    def get(self, name, url, params=None, headers=None, sender=None, missing_ok=False):
        """Make a call and keep its reply under `name`. Return the decoded JSON.

        A 404 raises an error unless `missing_ok` is set. Then it gives None.
        """
        params = params or {}
        status, body = (sender or send)(url, params, headers or {})
        if status != 200 and not (status == 404 and missing_ok):
            raise OSError(f"{name}: the provider answered {status}")
        public = {key: "HIDDEN" if key in SECRETS else value for key, value in params.items()}
        self.replies.append(Reply(name, with_query(url, public), status, body))
        return self.replies[-1].json()

    def get_shared(self, name, url, provider, max_age=timedelta(days=30)):
        """Like `get`, for a file that covers all tickers. It is downloaded once."""
        for reply in self.store.load_replies(SHARED, provider):
            if reply.name == name and datetime.now(timezone.utc) - reply.fetched_at < max_age:
                return reply.json()
        calls = Calls(SHARED, self.store)
        data = calls.get(name, url)
        self.store.save_replies(SHARED, provider, calls.replies)
        return data
