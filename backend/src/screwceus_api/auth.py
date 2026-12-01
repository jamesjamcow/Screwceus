"""Caller identity: a Clerk session JWT or a Screwceus personal access token, resolved to one
`Context(user_id, organization_id, auth)`. Also owns PAT minting, listing and revocation."""

from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any, Literal

import httpx
import jwt
from fastapi import Depends, HTTPException, Request
from sqlmodel import Session, select

from .config import Settings, get_settings
from .db import get_session
from .models import ApiToken, as_utc, utcnow

PAT_PREFIX = "scw_pat_"
LAST_USED_RESOLUTION = timedelta(seconds=60)


@dataclass(frozen=True)
class Context:
    user_id: str
    organization_id: str
    auth: Literal["clerk", "pat"]


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def generate_pat() -> str:
    return PAT_PREFIX + base64.b32encode(secrets.token_bytes(32)).decode().rstrip("=")


def issue_token(session: Session, user_id: str, organization_id: str, name: str = "") -> tuple[ApiToken, str]:
    """Mint a PAT. The raw token is returned once and never stored. Caller commits."""
    raw = generate_pat()
    row = ApiToken(token_hash=hash_token(raw), prefix=raw[: len(PAT_PREFIX) + 4], user_id=user_id,
                   organization_id=organization_id, name=name)
    session.add(row)
    return row, raw


def list_tokens(session: Session, user_id: str | None = None, organization_id: str | None = None) -> list[ApiToken]:
    query = select(ApiToken).order_by(ApiToken.id)
    if user_id is not None:
        query = query.where(ApiToken.user_id == user_id)
    if organization_id is not None:
        query = query.where(ApiToken.organization_id == organization_id)
    return list(session.exec(query))


def revoke_token(session: Session, token_id: int, ctx: Context | None = None) -> bool:
    """Revoke a token (one of `ctx`'s own when given). Returns False when there is no such token."""
    row = session.get(ApiToken, token_id)
    if row is None or (ctx and (row.user_id != ctx.user_id or row.organization_id != ctx.organization_id)):
        return False
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        session.add(row)
        session.commit()
    return True


# --- Clerk JWKS ----------------------------------------------------------------------------------


def fetch_jwks(url: str) -> dict[str, Any]:
    response = httpx.get(url, timeout=10)
    response.raise_for_status()
    return response.json()


_jwks_lock = threading.Lock()
_jwks_keys: dict[str, dict[str, Any]] = {}  # url -> {kid: key}
_jwks_fetched_at: dict[str, float] = {}  # url -> monotonic time of the last fetch
JWKS_REFETCH_INTERVAL_S = 30.0


def reset_jwks_cache() -> None:
    with _jwks_lock:
        _jwks_keys.clear()
        _jwks_fetched_at.clear()


def _signing_key(url: str, kid: str | None) -> Any:
    """Key for `kid` from the cached JWKS. An unknown kid triggers one refetch (key rotation),
    at most once per JWKS_REFETCH_INTERVAL_S so junk tokens cannot hammer Clerk."""
    with _jwks_lock:
        keys = _jwks_keys.get(url)
        if keys is not None:
            if kid in keys:
                return keys[kid]
            if time.monotonic() - _jwks_fetched_at.get(url, 0.0) < JWKS_REFETCH_INTERVAL_S:
                raise _unauthorized("unknown signing key")
    try:
        document = fetch_jwks(url)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "could not fetch Clerk JWKS") from exc
    fresh = {}
    for jwk in document.get("keys", []):
        if jwk.get("kty") == "RSA" and jwk.get("kid"):
            fresh[jwk["kid"]] = jwt.PyJWK(jwk, algorithm="RS256").key
    with _jwks_lock:
        _jwks_keys[url] = fresh
        _jwks_fetched_at[url] = time.monotonic()
    if kid not in fresh:
        raise _unauthorized("unknown signing key")
    return fresh[kid]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(401, detail, headers={"WWW-Authenticate": "Bearer"})


def verify_clerk_jwt(token: str, settings: Settings) -> Context:
    url = settings.jwks_url
    if not url:
        raise _unauthorized("Clerk is not configured on this server")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise _unauthorized("malformed token") from exc
    if header.get("alg") != "RS256":
        raise _unauthorized("unsupported token algorithm")
    key = _signing_key(url, header.get("kid"))
    options = {"require": ["exp", "sub"], "verify_aud": bool(settings.clerk_audience)}
    try:
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=settings.clerk_issuer,
                            audience=settings.clerk_audience, options=options, leeway=10)
    except jwt.PyJWTError as exc:
        raise _unauthorized("invalid token") from exc
    org = claims.get("o", {}).get("id") if isinstance(claims.get("o"), dict) else None
    org = org or claims.get("org_id")
    if not org:
        raise HTTPException(403, "select an organization")
    return Context(user_id=claims["sub"], organization_id=org, auth="clerk")


def verify_pat(token: str, session: Session) -> Context:
    row = session.exec(select(ApiToken).where(ApiToken.token_hash == hash_token(token))).first()
    if row is None or row.revoked_at is not None:
        raise _unauthorized("invalid or revoked token")
    now = utcnow()
    last = as_utc(row.last_used_at)
    if last is None or now - last >= LAST_USED_RESOLUTION:
        row.last_used_at = now
        session.add(row)
        session.commit()
    return Context(user_id=row.user_id, organization_id=row.organization_id, auth="pat")


def get_context(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Context:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized("missing bearer token")
    if token.startswith(PAT_PREFIX):
        return verify_pat(token, session)
    return verify_clerk_jwt(token, settings)


def require_clerk(ctx: Annotated[Context, Depends(get_context)]) -> Context:
    if ctx.auth != "clerk":
        raise HTTPException(403, "this route needs a Clerk session")
    return ctx


CurrentContext = Annotated[Context, Depends(get_context)]
ClerkContext = Annotated[Context, Depends(require_clerk)]
