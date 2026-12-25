import gzip
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import server


@pytest.fixture
def address(monkeypatch):
    monkeypatch.setattr(server.data, "load", lambda ticker: {"ticker": ticker, "rows": []})
    web = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{web.server_port}"
    web.shutdown()
    web.server_close()


def test_reply_is_compressed_on_request(address):
    request = urllib.request.Request(address + "/api/NET", headers={"Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request) as reply:
        assert reply.headers["Content-Encoding"] == "gzip"
        assert json.loads(gzip.decompress(reply.read()))["ticker"] == "NET"


def test_page_and_data(address):
    assert b"onechart" in urllib.request.urlopen(address + "/").read()
    assert json.load(urllib.request.urlopen(address + "/api/BRK.B"))["ticker"] == "BRK.B"


@pytest.mark.parametrize("path", ["/api/", "/api/TOO-LONG-NAME", "/api/A%20B", "/data/store.py"])
def test_other_addresses_are_not_found(address, path):
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(address + path)
    assert error.value.code == 404
