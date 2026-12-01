import contextlib
import json

import httpx
import httpx2
import pytest
from daemon_fakes import FakeBackend, FakeBridge, facts, line, tracked
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from screwceus_local import paths
from screwceus_local.backend import BackendClient, BackendError, BackendOffline, BackendUnauthenticated
from screwceus_local.bridge import BridgeClient, BridgeError, FusionUnavailable
from screwceus_local.server import create_app
from screwceus_local.tools import CoreOps, build_mcp

KEY = "0123456789abcdef0123456789abcdef"
BASE = "http://127.0.0.1:47820"
M3X12 = "screw:M3:L12:-"


@pytest.fixture
def core(make_core):
    bridge = FakeBridge([facts("t1", "a1")])
    bridge.selected = ["t1"]
    return make_core(bridge, FakeBackend([tracked("a1", [line(M3X12, 4)])]))


@contextlib.asynccontextmanager
async def serve(core):
    # Lifespan enter and exit must run in one task (anyio cancel scopes), so this is not a yield fixture.
    app = create_app(core, KEY)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=transport, base_url=BASE) as c:
        yield c


async def test_key_required_except_healthz(core):
    async with serve(core) as client:
        assert (await client.get("/healthz")).json() == {"ok": True}
        assert (await client.get("/overlay/context")).status_code == 401
        bad = await client.get("/overlay/context", headers={"X-Daemon-Key": "nope"})
        assert bad.status_code == 401 and bad.json() == {"detail": "unauthorized"}
        assert (await client.post("/mcp", json={})).status_code == 401
        ok = await client.get("/overlay/context", headers={"X-Daemon-Key": KEY})
        assert ok.status_code == 200 and "access-control-allow-origin" not in ok.headers


async def test_overlay_routes(core):
    async with serve(core) as client:
        h = {"X-Daemon-Key": KEY}
        ctx = (await client.get("/overlay/context", headers=h)).json()
        assert ctx["selection"]["body"]["lines"][0]["total"] == 4
        cached = (await client.get("/overlay/context?cached=1", headers=h)).json()
        assert cached == ctx
        preview = (await client.post("/overlay/preview", json={"text": "add m3x12"}, headers=h)).json()
        assert preview["ok"] and preview["intent"]["items"][0]["quantity"] == 4
        commit = (await client.post("/overlay/commit", json={"text": "add m3x12", "intent": preview["intent"]},
                                    headers=h)).json()
        assert commit["ok"] and commit["pending"] is False
        assert (await client.post("/internal/hint", json={"event": "saved"}, headers=h)).status_code == 204
        bom = (await client.get("/overlay/bom", headers=h)).json()
        assert bom["project"]["id"] == 1
        login = (await client.post("/overlay/login", headers=h)).json()
        assert login == {"verification_uri_complete": "http://x/connect?code=ABCD-EFGH", "user_code": "ABCD-EFGH"}


async def test_mcp_through_mounted_app(core):
    app = create_app(core, KEY)
    async with app.router.lifespan_context(app):
        http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers={"X-Daemon-Key": KEY})
        async with http, Client(streamable_http_client(f"{BASE}/mcp", http_client=http)) as mcp_client:
            tools = {t.name for t in (await mcp_client.list_tools()).tools}
            assert tools == {"get_context", "preview_command", "apply_command", "undo", "get_bom", "list_issues",
                             "resolve_issue"}
            result = await mcp_client.call_tool("preview_command", {"text": "add 3 m3x12 screws"})
            assert not result.is_error
            assert result.structured_content["summary"] == "+3 M3×12 screw"
            bad = await mcp_client.call_tool("apply_command", {"text": "add fancy screws"})
            assert bad.structured_content["ok"] is False and "Rephrase" in bad.structured_content["hint"]


async def test_mcp_tools_in_process(core):
    async with Client(build_mcp(CoreOps(core))) as mcp_client:
        result = await mcp_client.call_tool("apply_command", {"text": "add 2 m3 nuts"})
        assert result.structured_content["ok"] is True
        issues = await mcp_client.call_tool("list_issues", {})
        assert issues.structured_content == {"issues": []}
    assert core.backend.commands[0]["intent"]["items"][0]["spec"]["kind"] == "nut"


# ---- real httpx clients against MockTransport ----


async def test_bridge_client_maps_errors(screwceus_home):
    paths.write_private(paths.home() / "bridge.key", "k" * 32)
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers.get("x-bridge-key")
        if request.url.path == "/v1/selection":
            return httpx.Response(503, json={"error": "main_thread_busy"})
        if request.url.path == "/v1/tag":
            return httpx.Response(409, json={"error": "external"})
        body = {"document": None, "bodies": [], "complete": False}
        return httpx.Response(200, json=body)

    bridge = BridgeClient(transport=httpx.MockTransport(handler))
    with pytest.raises(FusionUnavailable) as busy:
        await bridge.selection()
    assert busy.value.status == "busy" and seen["key"] == "k" * 32
    with pytest.raises(BridgeError) as ext:
        await bridge.tag("t", "a")
    assert ext.value.error == "external"
    assert (await bridge.scan()).complete is False

    def refuse(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(FusionUnavailable) as down:
        await BridgeClient(transport=httpx.MockTransport(refuse)).selection()
    assert down.value.status == "unavailable"


async def test_backend_client_maps_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer scw_pat_x"
        if request.url.path == "/v1/commands":
            return httpx.Response(502)
        if request.url.path == "/v1/me":
            return httpx.Response(401, json={"detail": "bad token"})
        if request.url.path.startswith("/v1/documents/fusion/"):
            assert request.url.raw_path.endswith(b"urn%3Aadsk%3Ax/bodies")
            return httpx.Response(200, json={"project": None, "bodies": []})
        return httpx.Response(409, json={"detail": "anchor tracked elsewhere"})

    backend = BackendClient("http://api", lambda: "scw_pat_x", transport=httpx.MockTransport(handler))
    with pytest.raises(BackendOffline):
        await backend.command({})
    with pytest.raises(BackendUnauthenticated):
        await backend.me()
    with pytest.raises(BackendError) as conflict:
        await backend.reconcile({})
    assert conflict.value.status_code == 409 and conflict.value.detail == "anchor tracked elsewhere"
    assert await backend.document_bodies("fusion", "urn:adsk:x") == (None, [])
    with pytest.raises(BackendUnauthenticated):
        await BackendClient("http://api", lambda: None, transport=httpx.MockTransport(handler)).me()


def test_local_files_are_private(screwceus_home):
    key = paths.ensure_daemon_key()
    assert len(key) == 32 and paths.ensure_daemon_key() == key
    assert oct(screwceus_home.stat().st_mode & 0o777) == "0o700"
    assert oct((screwceus_home / "daemon.key").stat().st_mode & 0o777) == "0o600"
    assert paths.api_base_url() == "http://localhost:8000"
    assert json.loads((screwceus_home / "config.json").read_text()) == {"api_base_url": "http://localhost:8000"}
    assert oct((screwceus_home / "config.json").stat().st_mode & 0o777) == "0o600"


def test_token_store_file_fallback(screwceus_home):
    from screwceus_local.auth import TokenStore

    store = TokenStore(use_keychain=False)
    assert store.get() is None
    store.set("scw_pat_abc")
    assert TokenStore(use_keychain=False).get() == "scw_pat_abc"
    assert oct((screwceus_home / "token").stat().st_mode & 0o777) == "0o600"
