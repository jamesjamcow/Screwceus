"""Auth (PAT and Clerk JWT), the device flow, token management and the /connect page."""

from __future__ import annotations

from datetime import timedelta

import pytest
from screwceus_api import auth, device
from screwceus_api.admin import main as admin_main
from screwceus_api.models import ApiToken, DeviceCode, utcnow
from sqlmodel import Session, select


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_healthz_needs_no_auth(client):
    assert client.get("/healthz").json() == {"ok": True}


def test_missing_or_garbage_token(client):
    assert client.get("/v1/me").status_code == 401
    assert client.get("/v1/me", headers=bearer("scw_pat_NOPE")).status_code == 401
    assert client.get("/v1/me", headers=bearer("not-a-jwt")).status_code == 401


# --- PAT -----------------------------------------------------------------------------------------


def test_pat_auth_and_revocation(client, engine, headers):
    response = client.get("/v1/me", headers=headers)
    assert response.json() == {"user_id": "user_a", "organization_id": "org_a", "auth": "pat"}
    with Session(engine) as session:
        token = session.exec(select(ApiToken)).one()
        assert token.last_used_at is not None
        assert token.prefix.startswith("scw_pat_")

    listed = client.get("/v1/tokens", headers=headers).json()
    assert [t["id"] for t in listed] == [token.id]
    assert "token_hash" not in listed[0]
    assert client.delete(f"/v1/tokens/{token.id}", headers=headers).status_code == 204
    assert client.get("/v1/me", headers=headers).status_code == 401


def test_tokens_are_scoped_to_their_owner(client, make_pat, headers):
    other = make_pat("user_b", "org_a")
    other_id = client.get("/v1/tokens", headers=other).json()[0]["id"]
    assert len(client.get("/v1/tokens", headers=headers).json()) == 1
    assert client.delete(f"/v1/tokens/{other_id}", headers=headers).status_code == 404
    assert client.get("/v1/me", headers=other).status_code == 200


def test_admin_cli_issue_list_revoke(client, engine, monkeypatch, capsys):
    monkeypatch.setattr("screwceus_api.admin.get_engine", lambda: engine)
    assert admin_main(["issue-token", "--user-id", "user_cli", "--org-id", "org_cli"]) == 0
    raw = capsys.readouterr().out.strip()
    assert raw.startswith("scw_pat_") and len(raw) == len("scw_pat_") + 52
    assert client.get("/v1/me", headers=bearer(raw)).json()["user_id"] == "user_cli"

    assert admin_main(["list-tokens"]) == 0
    out = capsys.readouterr().out
    assert "user_cli" in out and raw not in out
    token_id = int(out.splitlines()[1].split("\t")[0])
    assert admin_main(["revoke-token", str(token_id)]) == 0
    assert client.get("/v1/me", headers=bearer(raw)).status_code == 401
    assert admin_main(["revoke-token", "999999"]) == 1


# --- Clerk JWT -----------------------------------------------------------------------------------


@pytest.mark.parametrize("version", [1, 2])
def test_clerk_jwt_org_claims(client, clerk_jwt, version):
    response = client.get("/v1/me", headers=bearer(clerk_jwt("user_x", "org_x", version=version)))
    assert response.status_code == 200, response.text
    assert response.json() == {"user_id": "user_x", "organization_id": "org_x", "auth": "clerk"}


def test_clerk_jwt_without_org_is_forbidden(client, clerk_jwt):
    response = client.get("/v1/me", headers=bearer(clerk_jwt(org=None)))
    assert response.status_code == 403
    assert response.json() == {"detail": "select an organization"}


def test_clerk_jwt_rejections(client, clerk_jwt, jwks_calls):
    assert client.get("/v1/me", headers=bearer(clerk_jwt(issuer="https://evil.test"))).status_code == 401
    assert client.get("/v1/me", headers=bearer(clerk_jwt(exp=1))).status_code == 401
    assert client.get("/v1/me", headers=bearer(clerk_jwt(kid="unknown"))).status_code == 401
    assert len(jwks_calls) == 1  # unknown kid inside the refetch interval does not hit Clerk again


def test_unknown_kid_refetches_jwks_once(client, clerk_jwt, monkeypatch):
    real_fetch = auth.fetch_jwks
    served: list[int] = []

    def rotating_fetch(url):
        served.append(1)
        return {"keys": []} if len(served) == 1 else real_fetch(url)

    monkeypatch.setattr(auth, "fetch_jwks", rotating_fetch)
    monkeypatch.setattr(auth, "JWKS_REFETCH_INTERVAL_S", 0.0)
    assert client.get("/v1/me", headers=bearer(clerk_jwt())).status_code == 401  # stale key set
    assert client.get("/v1/me", headers=bearer(clerk_jwt())).status_code == 200  # refetched after rotation
    assert client.get("/v1/me", headers=bearer(clerk_jwt())).status_code == 200  # served from cache
    assert len(served) == 2


def test_jwks_is_cached(client, clerk_jwt, jwks_calls):
    for _ in range(3):
        assert client.get("/v1/me", headers=bearer(clerk_jwt())).status_code == 200
    assert len(jwks_calls) == 1


def test_clerk_audience_checked_only_when_configured(client, clerk_jwt, settings):
    settings.clerk_audience = "screwceus"
    assert client.get("/v1/me", headers=bearer(clerk_jwt())).status_code == 401
    assert client.get("/v1/me", headers=bearer(clerk_jwt(aud="screwceus"))).status_code == 200


def test_clerk_and_pat_share_org_data(client, clerk_jwt, headers):
    client.post("/v1/documents/resolve", headers=headers,
                json={"cad_system": "fusion", "document_id": "d1", "name": "Doc"})
    projects = client.get("/v1/projects", headers=bearer(clerk_jwt("user_z", "org_a"))).json()
    assert [p["name"] for p in projects] == ["Doc"]


# --- device flow ---------------------------------------------------------------------------------


def test_device_flow(client, clerk_jwt, headers):
    started = client.post("/v1/device/code", json={"client_name": "screwceus-local on mac"})
    assert started.status_code == 200
    code = started.json()
    assert code["expires_in"] == 600 and code["interval"] == 2
    assert code["verification_uri"] == "http://testserver/connect"
    assert code["verification_uri_complete"] == f"http://testserver/connect?code={code['user_code']}"
    user_code = code["user_code"]
    assert len(user_code) == 9 and user_code[4] == "-"
    assert set(user_code.replace("-", "")) <= set(device.USER_CODE_ALPHABET)

    poll = {"device_code": code["device_code"]}
    pending = client.post("/v1/device/token", json=poll)
    assert pending.status_code == 400 and pending.json() == {"error": "authorization_pending"}

    # Approval needs a Clerk session; a PAT cannot approve.
    assert client.post("/v1/device/approve", json={"user_code": user_code}, headers=headers).status_code == 403
    assert client.post("/v1/device/approve", json={"user_code": "BBBB-BBBB"},
                       headers=bearer(clerk_jwt())).status_code == 404
    approved = client.post("/v1/device/approve", json={"user_code": user_code.lower().replace("-", "")},
                           headers=bearer(clerk_jwt("user_d", "org_d")))
    assert approved.status_code == 200, approved.text
    assert client.post("/v1/device/approve", json={"user_code": user_code},
                       headers=bearer(clerk_jwt("user_e", "org_d"))).status_code == 409

    issued = client.post("/v1/device/token", json=poll)
    assert issued.status_code == 200
    token = issued.json()
    assert token["token_type"] == "bearer" and token["access_token"].startswith("scw_pat_")
    me = client.get("/v1/me", headers=bearer(token["access_token"])).json()
    assert me == {"user_id": "user_d", "organization_id": "org_d", "auth": "pat"}
    assert client.get("/v1/tokens", headers=bearer(token["access_token"])).json()[0]["name"] == \
        "screwceus-local on mac"

    again = client.post("/v1/device/token", json=poll)
    assert again.status_code == 400 and again.json() == {"error": "invalid_grant"}
    unknown = client.post("/v1/device/token", json={"device_code": "nope"})
    assert unknown.json() == {"error": "invalid_grant"}


def test_device_code_expiry(client, engine, clerk_jwt):
    code = client.post("/v1/device/code", json={"client_name": "x"}).json()
    with Session(engine) as session:
        row = session.exec(select(DeviceCode)).one()
        row.expires_at = utcnow() - timedelta(seconds=1)
        session.add(row)
        session.commit()
    expired = client.post("/v1/device/token", json={"device_code": code["device_code"]})
    assert expired.status_code == 400 and expired.json() == {"error": "expired_token"}
    assert client.post("/v1/device/approve", json={"user_code": code["user_code"]},
                       headers=bearer(clerk_jwt())).status_code == 400


# --- /connect ------------------------------------------------------------------------------------


def test_connect_page_loads_clerk_from_frontend_api(client):
    response = client.get("/connect?code=BCDF-GHJK")
    assert response.status_code == 200
    page = response.text
    assert 'src="https://clerk.screwceus.test/npm/@clerk/clerk-js@5/dist/clerk.browser.js"' in page
    assert 'data-clerk-publishable-key="pk_test_Y2xlcmsuc2NyZXdjZXVzLnRlc3Qk"' in page
    assert "/v1/device/approve" in page and "Connected, you can close this tab" in page


def test_connect_page_without_publishable_key(client, settings):
    settings.clerk_publishable_key = None
    response = client.get("/connect?code=BCDF-GHJK")
    assert response.status_code == 503
    assert "CLERK_PUBLISHABLE_KEY" in response.text and "clerk-js" not in response.text


def test_clerk_frontend_api_parsing():
    assert device.clerk_frontend_api("pk_live_Y2xlcmsuZXhhbXBsZS5jb20k") == "clerk.example.com"
    assert device.clerk_frontend_api("pk_test_bm90LWRvbGxhci10ZXJtaW5hdGVk") is None  # no trailing $
    assert device.clerk_frontend_api("sk_test_abc") is None
    assert device.clerk_frontend_api("") is None
