"""OAuth-style device authorization: the daemon gets a code, the user approves it in a browser
signed in with Clerk, and the daemon trades the code for a personal access token exactly once."""

from __future__ import annotations

import base64
import binascii
import html
import re
import secrets
from datetime import timedelta
from typing import Literal

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from .auth import Context, hash_token, issue_token
from .config import Settings
from .models import DeviceCode, as_utc, utcnow
from .schemas import DeviceCodeOut

EXPIRES_IN_S = 600
POLL_INTERVAL_S = 2
# Consonants only: no vowels (no accidental words) and nothing that reads as a digit (I, O, ...).
USER_CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"

TokenError = Literal["authorization_pending", "expired_token", "invalid_grant"]


class DeviceError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _user_code() -> str:
    chars = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(8))
    return f"{chars[:4]}-{chars[4:]}"


def normalize_user_code(raw: str) -> str:
    chars = re.sub(r"[^A-Z]", "", raw.upper())
    return f"{chars[:4]}-{chars[4:]}" if len(chars) == 8 else raw.strip().upper()


def start(session: Session, settings: Settings, client_name: str) -> DeviceCodeOut:
    for attempt in range(5):
        device_code = secrets.token_urlsafe(32)
        row = DeviceCode(device_code_hash=hash_token(device_code), user_code=_user_code(), client_name=client_name,
                         expires_at=utcnow() + timedelta(seconds=EXPIRES_IN_S))
        session.add(row)
        try:
            session.commit()
            break
        except IntegrityError:  # user_code collision
            session.rollback()
            if attempt == 4:
                raise
    uri = f"{settings.public_base_url}/connect"
    return DeviceCodeOut(device_code=device_code, user_code=row.user_code, verification_uri=uri,
                         verification_uri_complete=f"{uri}?code={row.user_code}", expires_in=EXPIRES_IN_S,
                         interval=POLL_INTERVAL_S)


def approve(session: Session, ctx: Context, user_code: str) -> dict[str, object]:
    row = session.exec(select(DeviceCode).where(DeviceCode.user_code == normalize_user_code(user_code))).first()
    if row is None:
        raise DeviceError(404, "unknown code")
    if row.consumed_at is not None:
        raise DeviceError(400, "this code was already used")
    if as_utc(row.expires_at) <= utcnow():  # type: ignore[operator]
        raise DeviceError(400, "this code has expired")
    if row.approved_at is not None:
        if (row.approved_user_id, row.approved_org_id) != (ctx.user_id, ctx.organization_id):
            raise DeviceError(409, "this code was already approved by someone else")
        return {"ok": True, "client_name": row.client_name}
    # Claim atomically: of two concurrent approvals only one may win, and the loser must see who did.
    claimed = session.execute(
        update(DeviceCode)
        .where(DeviceCode.id == row.id, DeviceCode.approved_at.is_(None))  # type: ignore[union-attr]
        .values(approved_user_id=ctx.user_id, approved_org_id=ctx.organization_id, approved_at=utcnow())
    )
    session.commit()
    if claimed.rowcount == 0:
        session.refresh(row)
        if (row.approved_user_id, row.approved_org_id) != (ctx.user_id, ctx.organization_id):
            raise DeviceError(409, "this code was already approved by someone else")
    return {"ok": True, "client_name": row.client_name}


def exchange(session: Session, device_code: str) -> str | TokenError:
    """The PAT for an approved code, issued once; otherwise the RFC 8628 error string."""
    row = session.exec(select(DeviceCode).where(DeviceCode.device_code_hash == hash_token(device_code))).first()
    if row is None or row.consumed_at is not None:
        return "invalid_grant"
    if as_utc(row.expires_at) <= utcnow():  # type: ignore[operator]
        return "expired_token"
    if row.approved_at is None or not row.approved_user_id or not row.approved_org_id:
        return "authorization_pending"
    claimed = session.execute(
        update(DeviceCode)
        .where(col(DeviceCode.id) == row.id, col(DeviceCode.consumed_at).is_(None))
        .values(consumed_at=utcnow())
    )
    if claimed.rowcount != 1:  # type: ignore[attr-defined]
        session.rollback()
        return "invalid_grant"
    _, raw = issue_token(session, row.approved_user_id, row.approved_org_id, row.client_name)
    session.commit()
    return raw


# --- /connect page -------------------------------------------------------------------------------


def clerk_frontend_api(publishable_key: str) -> str | None:
    """Frontend API host encoded in a Clerk publishable key: pk_test_/pk_live_ + base64("<host>$")."""
    match = re.fullmatch(r"pk_(?:test|live)_([A-Za-z0-9+/=_-]+)", publishable_key.strip())
    if not match:
        return None
    encoded = match.group(1)
    try:
        decoded = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_").decode()
    except (binascii.Error, UnicodeDecodeError):
        return None
    host = decoded.rstrip("$")
    return host if decoded.endswith("$") and re.fullmatch(r"[A-Za-z0-9.-]+(:\d+)?", host) else None


_STYLE = """
  body { font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; padding: 48px 16px;
         background: #f6f6f4; color: #1d1d1b; }
  main { max-width: 440px; margin: 0 auto; }
  h1 { font-size: 22px; margin: 0 0 8px; }
  .code { font: 600 24px ui-monospace, Menlo, monospace; letter-spacing: 2px; margin: 16px 0; }
  button { font: inherit; padding: 10px 18px; border-radius: 8px; border: 0; background: #1d1d1b; color: #fff;
           cursor: pointer; margin: 4px 4px 4px 0; }
  button.secondary { background: #e4e4e0; color: #1d1d1b; }
  .muted { color: #6b6b66; }
  .error { color: #b3261e; }
  @media (prefers-color-scheme: dark) {
    body { background: #161615; color: #ececea; }
    button { background: #ececea; color: #161615; }
    button.secondary { background: #2c2c2a; color: #ececea; }
    .muted { color: #a0a09a; }
  }
"""

_SCRIPT = """
const params = new URLSearchParams(location.search);
const userCode = (params.get("code") || "").toUpperCase();
const $ = (id) => document.getElementById(id);
let mounted = null;

function show(id) {
  for (const el of document.querySelectorAll("section")) el.hidden = el.id !== id;
}
function unmount() {
  if (mounted === "signin") Clerk.unmountSignIn($("signin"));
  if (mounted === "switcher") Clerk.unmountOrganizationSwitcher($("switcher"));
  mounted = null;
}
function mount(kind, el, fn) {
  if (mounted === kind) return;
  unmount();
  fn(el);
  mounted = kind;
}

function render() {
  if (!userCode) { show("nocode"); return; }
  $("code").textContent = userCode;
  if (!Clerk.user) {
    show("signin-step");
    mount("signin", $("signin"), (el) => Clerk.mountSignIn(el, {forceRedirectUrl: location.href}));
    return;
  }
  if (!Clerk.organization) {
    unmount();
    show("org-step");
    const list = $("orgs");
    list.replaceChildren();
    const memberships = Clerk.user.organizationMemberships || [];
    $("no-orgs").hidden = memberships.length > 0;
    for (const m of memberships) {
      const button = document.createElement("button");
      button.className = "secondary";
      button.textContent = m.organization.name;
      button.onclick = () => Clerk.setActive({organization: m.organization.id});
      list.append(button);
    }
    return;
  }
  show("approve-step");
  $("who").textContent = (Clerk.user.primaryEmailAddress || {}).emailAddress || Clerk.user.id;
  mount("switcher", $("switcher"), (el) => Clerk.mountOrganizationSwitcher(el, {hidePersonal: true}));
}

async function approve() {
  const button = $("approve");
  button.disabled = true;
  $("approve-error").textContent = "";
  try {
    const token = await Clerk.session.getToken();
    const response = await fetch("/v1/device/approve", {
      method: "POST",
      headers: {"Content-Type": "application/json", "Authorization": "Bearer " + token},
      body: JSON.stringify({user_code: userCode}),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || ("HTTP " + response.status));
    }
    unmount();
    show("done");
  } catch (error) {
    $("approve-error").textContent = "Could not approve: " + error.message;
    button.disabled = false;
  }
}

window.addEventListener("load", async () => {
  try {
    await Clerk.load();
  } catch (error) {
    $("load-error").textContent = "Could not load sign-in: " + error.message;
    show("failed");
    return;
  }
  $("approve").onclick = approve;
  Clerk.addListener(render);
  render();
});
"""


def connect_page(settings: Settings) -> tuple[int, str]:
    """(status, html) for GET /connect."""
    host = clerk_frontend_api(settings.clerk_publishable_key or "")
    if host is None:
        body = """<h1>Sign-in is not configured</h1>
<p class="muted">This Screwceus server has no valid <code>CLERK_PUBLISHABLE_KEY</code>, so it cannot show the
Clerk sign-in page. For local development, issue a token with <code>screwceus-admin issue-token</code>
instead.</p>"""
        return 503, _page(body, head="")
    key = html.escape(settings.clerk_publishable_key or "", quote=True)
    head = (f'<script async crossorigin="anonymous" data-clerk-publishable-key="{key}" '
            f'src="https://{host}/npm/@clerk/clerk-js@5/dist/clerk.browser.js" type="text/javascript"></script>')
    body = """<h1>Connect Screwceus</h1>
<section id="loading"><p class="muted">Loading…</p></section>
<section id="nocode" hidden><p class="error">This link has no device code. Start sign-in again from the
Screwceus overlay.</p></section>
<section id="failed" hidden><p class="error" id="load-error"></p></section>
<div class="code" id="code"></div>
<section id="signin-step" hidden><p>Sign in to approve this code.</p><div id="signin"></div></section>
<section id="org-step" hidden><p>Choose the organization this device will work in.</p><div id="orgs"></div>
  <p class="muted" id="no-orgs" hidden>You are not in any organization yet. Ask an admin to invite you, or
  create one in your account settings, then reload this page.</p></section>
<section id="approve-step" hidden>
  <p>Signed in as <strong id="who"></strong>. Approve this device to log fasteners for:</p>
  <div id="switcher"></div>
  <p><button id="approve">Approve</button></p>
  <p class="error" id="approve-error"></p></section>
<section id="done" hidden><p><strong>Connected, you can close this tab.</strong></p></section>
"""
    return 200, _page(body, head=head, script=_SCRIPT)


def _page(body: str, head: str, script: str = "") -> str:
    script_tag = f"<script>{script}</script>" if script else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connect Screwceus</title><style>{_STYLE}</style>{head}</head>
<body><main>{body}</main>{script_tag}</body></html>
"""
