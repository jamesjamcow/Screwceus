"""Fixtures. Tests run on in-memory SQLite by default; set TEST_DATABASE_URL to run them against a
throwaway Postgres instead (the schema is then built by `alembic upgrade head`, and every Screwceus
table is emptied before each test, so never point it at a database you care about)."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from screwceus_api import auth
from screwceus_api.auth import issue_token
from screwceus_api.config import Settings, get_settings, normalize_database_url
from screwceus_api.db import get_session, make_engine
from screwceus_api.main import app
from sqlalchemy import Engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

BACKEND = Path(__file__).resolve().parents[1]
ISSUER = "https://clerk.screwceus.test"
JWKS_URL = f"{ISSUER}/.well-known/jwks.json"
KID = "test-key-1"
# pk_test_ + base64("clerk.screwceus.test$")
PUBLISHABLE_KEY = "pk_test_Y2xlcmsuc2NyZXdjZXVzLnRlc3Qk"


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        url = normalize_database_url(url)
        config = Config(str(BACKEND / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
        command.upgrade(config, "head")
        eng = make_engine(url)
    else:
        eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        SQLModel.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean(engine: Engine) -> None:
    with engine.begin() as conn:
        for table in reversed(SQLModel.metadata.sorted_tables):
            conn.execute(table.delete())


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, database_url="sqlite://", clerk_issuer=ISSUER, clerk_jwks_url=JWKS_URL,
                    clerk_audience=None, clerk_publishable_key=PUBLISHABLE_KEY, public_base_url="http://testserver")


@pytest.fixture(scope="session")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def jwks_calls(monkeypatch: pytest.MonkeyPatch, rsa_key: rsa.RSAPrivateKey) -> list[str]:
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(rsa_key.public_key(), as_dict=True)
    jwk.update(kid=KID, use="sig", alg="RS256")
    calls: list[str] = []

    def fake_fetch(url: str) -> dict[str, Any]:
        calls.append(url)
        return {"keys": [jwk]}

    auth.reset_jwks_cache()
    monkeypatch.setattr(auth, "fetch_jwks", fake_fetch)
    return calls


@pytest.fixture
def client(engine: Engine, settings: Settings, jwks_calls: list[str]) -> Iterator[TestClient]:
    def session_override() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def make_pat(engine: Engine):
    def _make(user_id: str = "user_a", org_id: str = "org_a") -> dict[str, str]:
        with Session(engine) as session:
            _, raw = issue_token(session, user_id, org_id, "test")
            session.commit()
        return {"Authorization": f"Bearer {raw}"}

    return _make


@pytest.fixture
def headers(make_pat) -> dict[str, str]:
    return make_pat("user_a", "org_a")


@pytest.fixture
def clerk_jwt(rsa_key: rsa.RSAPrivateKey):
    def _make(sub: str = "user_a", org: str | None = "org_a", version: int = 2, kid: str = KID,
              issuer: str = ISSUER, **extra: Any) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {"sub": sub, "iss": issuer, "iat": now, "nbf": now - 5, "exp": now + 60,
                                  "sid": "sess_1", **extra}
        if org and version == 2:
            claims.update(v=2, o={"id": org, "rol": "admin", "slg": "acme"})
        elif org:
            claims.update(org_id=org, org_role="org:admin")
        return jwt.encode(claims, rsa_key, algorithm="RS256", headers={"kid": kid})

    return _make
