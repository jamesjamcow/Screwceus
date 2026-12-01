import json
import urllib.error
import urllib.request

import pytest
from ScrewceusBridge.bridge import ADDIN_VERSION
from ScrewceusBridge.bridge.dispatcher import MainThreadDispatcher
from ScrewceusBridge.bridge.errors import MainThreadBusy, external, no_design, not_found
from ScrewceusBridge.bridge.server import BridgeApp, BridgeServer

KEY = "0123456789abcdef0123456789abcdef"
ANCHOR = "6f1c1e3e-2a8b-4d0e-9a51-5b0f3f7d2c11"
AUTH = {"x-bridge-key": KEY}


class FakeDispatcher:
    def __init__(self, result=None, error=None):
        self.result = result if result is not None else {"ok": True}
        self.error = error
        self.calls = []

    def call(self, op, payload=None):
        self.calls.append((op, payload))
        if self.error is not None:
            raise self.error
        return self.result


def test_health_needs_no_key():
    app = BridgeApp(KEY, FakeDispatcher())
    assert app.handle("GET", "/v1/health", {}, None) == (200, {"ok": True, "addin_version": ADDIN_VERSION})


@pytest.mark.parametrize("path", ["/v1/selection", "/v1/scan", "/v1/nope"])
@pytest.mark.parametrize("headers", [{}, {"x-bridge-key": "wrong"}, {"x-bridge-key": ""}])
def test_missing_or_bad_key_is_401(path, headers):
    dispatcher = FakeDispatcher()
    status, body = BridgeApp(KEY, dispatcher).handle("GET", path, headers, None)
    assert (status, body) == (401, {"error": "unauthorized"})
    assert dispatcher.calls == []


def test_selection_and_scan_go_through_the_dispatcher():
    dispatcher = FakeDispatcher(result={"document": None, "selected": []})
    app = BridgeApp(KEY, dispatcher)
    assert app.handle("GET", "/v1/selection?x=1", AUTH, None) == (200, {"document": None, "selected": []})
    app.handle("GET", "/v1/scan", AUTH, None)
    assert [c[0] for c in dispatcher.calls] == ["selection", "scan"]


def test_unknown_route_and_wrong_method():
    app = BridgeApp(KEY, FakeDispatcher())
    assert app.handle("GET", "/v1/nope", AUTH, None)[0] == 404
    assert app.handle("POST", "/v1/scan", AUTH, b"{}")[0] == 405
    assert app.handle("GET", "/v1/tag", AUTH, None)[0] == 405


def test_busy_main_thread_is_503():
    app = BridgeApp(KEY, FakeDispatcher(error=MainThreadBusy()))
    assert app.handle("GET", "/v1/selection", AUTH, None) == (503, {"error": "main_thread_busy"})


def test_real_dispatcher_timeout_is_503():
    dispatcher = MainThreadDispatcher(lambda _rid: True, {"scan": lambda p: {}}, timeout=0.05)
    app = BridgeApp(KEY, dispatcher)
    assert app.handle("GET", "/v1/scan", AUTH, None) == (503, {"error": "main_thread_busy"})


def _tag(app, body):
    return app.handle("POST", "/v1/tag", AUTH, json.dumps(body).encode())


def test_tag_passes_validated_payload():
    dispatcher = FakeDispatcher(result={"ok": True, "body": {"token": "t"}})
    status, body = _tag(BridgeApp(KEY, dispatcher), {"token": "t", "anchor": ANCHOR})
    assert status == 200 and body["ok"] is True
    assert dispatcher.calls == [("tag", {"token": "t", "anchor": ANCHOR})]


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [(not_found(), 404, "not_found"), (external(), 409, "external"), (no_design(), 409, "no_design")],
)
def test_tag_error_mapping(error, status, code):
    app = BridgeApp(KEY, FakeDispatcher(error=error))
    assert _tag(app, {"token": "t", "anchor": ANCHOR}) == (status, {"error": code})


@pytest.mark.parametrize(
    "body",
    [None, [], {"anchor": ANCHOR}, {"token": "", "anchor": ANCHOR}, {"token": "t"}, {"token": "t", "anchor": 5},
     {"token": "t", "anchor": "not-a-uuid"}],
)
def test_tag_bad_request(body):
    dispatcher = FakeDispatcher()
    status, payload = _tag(BridgeApp(KEY, dispatcher), body)
    assert status == 400 and payload["error"] == "bad_request"
    assert dispatcher.calls == []


def test_tag_invalid_json():
    status, payload = BridgeApp(KEY, FakeDispatcher()).handle("POST", "/v1/tag", AUTH, b"{nope")
    assert (status, payload["error"]) == (400, "bad_request")


def test_unexpected_exception_is_500_json():
    app = BridgeApp(KEY, FakeDispatcher(error=RuntimeError("boom")))
    assert app.handle("GET", "/v1/scan", AUTH, None) == (500, {"error": "internal"})


# Real HTTP round trip --------------------------------------------------------------------------


@pytest.fixture
def server():
    dispatcher = FakeDispatcher(result={"document": None, "selected": []})
    srv = BridgeServer(BridgeApp(KEY, dispatcher), "127.0.0.1", 0)
    srv.start()
    yield srv, dispatcher
    srv.stop()


def _request(srv, path, method="GET", headers=None, data=None):
    host, port = srv.address
    req = urllib.request.Request(f"http://{host}:{port}{path}", method=method, headers=headers or {}, data=data)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers), json.loads(err.read())


def test_http_round_trip(server):
    srv, dispatcher = server
    assert srv.address[0] == "127.0.0.1"
    status, headers, body = _request(srv, "/v1/health")
    assert status == 200 and body["ok"] is True
    assert headers["Content-Type"] == "application/json"
    assert not any(h.lower().startswith("access-control-") for h in headers)

    assert _request(srv, "/v1/selection")[0] == 401
    status, _headers, body = _request(srv, "/v1/selection", headers={"X-Bridge-Key": KEY})
    assert (status, body) == (200, {"document": None, "selected": []})

    data = json.dumps({"token": "t", "anchor": ANCHOR}).encode()
    status, _h, _b = _request(srv, "/v1/tag", "POST", {"X-Bridge-Key": KEY, "Content-Type": "application/json"},
                              data)
    assert status == 200
    assert dispatcher.calls[-1] == ("tag", {"token": "t", "anchor": ANCHOR})

    status, _h, body = _request(srv, "/v1/health", "OPTIONS")
    assert status == 405


def test_stop_is_clean():
    srv = BridgeServer(BridgeApp(KEY, FakeDispatcher()), "127.0.0.1", 0)
    srv.start()
    srv.stop()
    assert not srv._thread.is_alive()
