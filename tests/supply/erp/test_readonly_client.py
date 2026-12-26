"""ACC-600 真实 HTTP 请求仅发至回环替身。绝不读取用户的凭据。"""
from datetime import date
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import ssl
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest

from apps.platform import erp_client as erp


@pytest.fixture
def stub(monkeypatch):
    calls, replies = [], []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append((self.command, self.path, self.headers.get("Authorization"), raw))
            status, data = replies.pop(0)
            self.send_response(status)
            if status in (301, 302, 307, 308):
                self.send_header("Location", "/do-not-follow")
            self.end_headers()
            self.wfile.write(data if isinstance(data, bytes) else json.dumps(data).encode())

        do_POST = do_GET

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()

        def connect(host, *, timeout, context):
            assert host == "47.107.76.124"
            assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
            return HTTPConnection(*server.server_address, timeout=timeout)

        monkeypatch.setattr(erp, "HTTPSConnection", connect)
        try:
            yield calls, replies
        finally:
            server.shutdown()
            thread.join()


def page(**overrides):
    params = dict(store="S1", warehouse="W1", start=date(2026, 11, 1), end=date(2026, 11, 30),
                  limit=200, offset=10)
    return erp.orders("test-token", **{**params, **overrides})


@pytest.mark.parametrize("status", [403, 401, 301, 302, 307, 308, 429, 500])
def test_rejection_stops_after_one_request(stub, status, caplog):
    calls, replies = stub
    replies.append((status, {"error": "sensitive-response"}))
    with pytest.raises(erp.Rejected) as caught:
        page()
    assert caught.value.status == status and len(calls) == 1
    method, path, auth, raw = calls[0]
    assert (method, auth, raw) == ("GET", "Bearer test-token", b"")
    assert "test-token" not in path and "access_token" not in path
    assert not any(s in str(caught.value) + caplog.text for s in ("sensitive-response", "test-token"))


def test_only_authentication_posts_and_page_is_scoped(stub):
    calls, replies = stub
    replies.extend([(200, {"data": {"access_token": "test-token"}}),
                    (200, {"total": 11, "items": [{"store_name": "S1", "shipping_warehouse": "W1",
                                                    "order_sn": "001", "buyer": "drop-me"}]})])
    assert erp.authenticate("sample", "synthetic-secret") == "test-token"
    result = page()
    assert result.total == 11 and result.items[0]["order_sn"] == "001"
    assert "drop-me" not in repr(result)
    assert calls[0][:3] == ("POST", "/lingxing-erp/api/auth-server/oauth/access-token", None)
    assert json.loads(calls[0][3]) == {"appId": "sample", "appSecret": "synthetic-secret"}
    url = urlsplit(calls[1][1])
    assert url.path == "/lingxing-erp/api/v1/sales-orders"
    assert parse_qs(url.query) == {k: [v] for k, v in dict(
        view="full", store_name="S1", shipping_warehouse="W1", limit="200", offset="10",
        date_from="2026-11-01", date_to="2026-11-30").items()}


@pytest.mark.parametrize("payload", [
    {"items": [{"store_name": "S1", "shipping_warehouse": "W2"}], "total": 1},
    {"items": [{"store_name": "S2", "shipping_warehouse": "W1"}], "total": 1},
    {"items": [{}], "total": 1}, {"items": [], "total": "unknown"},
])
def test_invalid_or_cross_scope_response_never_returns_counts(stub, payload):
    calls, replies = stub
    replies.append((200, payload))
    with pytest.raises(erp.Rejected):
        page()
    assert len(calls) == 1


@pytest.mark.parametrize("options", [{"store": ""}, {"warehouse": " "}, {"limit": 201},
                                     {"offset": -1}, {"end": date(2025, 1, 1)}])
def test_invalid_range_rejected_before_traffic(stub, options):
    with pytest.raises(erp.Rejected):
        page(**options)
    assert not stub[0]


def test_certificate_exception_stops_authentication(monkeypatch):
    attempts = []

    def failed(*a, **kw):
        attempts.append(1)
        raise ssl.SSLCertVerificationError("private-internal-name")

    monkeypatch.setattr(erp, "HTTPSConnection", failed)
    with pytest.raises(erp.Rejected) as caught:
        erp.authenticate("account", "temporary")
    assert attempts == [1] and "private" not in str(caught.value)
    assert caught.value.code == "certificate"


@pytest.mark.parametrize("body", [
    b'{"items":[],"total":1,"total":42}',
    b'{"items":[],"total":1,"field":1e99999999999999999999999}',
    b'{"items":[],"total":1,"field":NaN}',
])
def test_malformed_page_cannot_supply_an_ambiguous_total(stub, body):
    stub[1].append((200, body))
    with pytest.raises(erp.Rejected) as caught:
        page()
    assert caught.value.code == "format" and len(stub[0]) == 1


@pytest.mark.parametrize("stamp", ["2025-10-04", "2026-12-01 00:00:00", "not-a-date"])
def test_declared_order_time_must_be_within_selected_dates(stub, stamp):
    stub[1].append((200, {"items": [{"order_sn": "x", "store_name": "S1",
                                     "shipping_warehouse": "W1", "order_time": stamp}], "total": 11}))
    with pytest.raises(erp.Rejected):
        page()
