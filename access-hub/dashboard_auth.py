"""
Lightweight auth for the owner dashboard — an HMAC-signed session cookie, no
extra dependencies.

Rules (checked in order):
  1. request IP in DASHBOARD_IP_ALLOWLIST      -> allowed
  2. no DASHBOARD_PASSWORD configured          -> allowed from this PC only (loopback), flagged
                                                  'unprotected' (red banner); anyone else on the
                                                  network is denied until a password is set
  3. valid session cookie                      -> allowed
  4. otherwise                                 -> denied (redirect to login / 401)
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

from fastapi import HTTPException, Request

import config

COOKIE_NAME = "cbf_hub_dash"
# "testclient" is Starlette's TestClient host; a real socket always reports an IP.
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _mac(expiry_s: str) -> str:
    return hmac.new(
        config.DASHBOARD_SECRET.encode(), expiry_s.encode(), hashlib.sha256
    ).hexdigest()


def make_cookie_value() -> tuple[str, int]:
    """Returns (cookie_value, max_age_seconds)."""
    max_age = max(1, config.DASHBOARD_SESSION_HOURS) * 3600
    expiry = int(time.time()) + max_age
    stamp = f"{expiry}-{secrets.token_hex(4)}"      # the random part keeps two sign-ins in the same second apart (sign-out revokes one)
    return f"{stamp}.{_mac(stamp)}", max_age


_REVOKED: dict[str, int] = {}   # shortcut: kept in memory, so a Hub restart forgets it; a signed-out cookie lives at most DASHBOARD_SESSION_HOURS anyway


def revoke(raw: str | None) -> None:
    """Sign-out: this exact cookie stops working, even if someone copied it. Other sessions are not affected."""
    if raw and "." in raw:
        now = int(time.time())
        for k in [k for k, exp in _REVOKED.items() if exp < now]:
            del _REVOKED[k]
        try:
            _REVOKED[raw] = int(raw.split(".", 1)[0].split("-")[0])
        except ValueError:
            pass


def cookie_valid(raw: str | None) -> bool:
    if not raw or "." not in raw or raw in _REVOKED:
        return False
    expiry_s, mac = raw.split(".", 1)
    try:
        if int(expiry_s.split("-")[0]) < time.time():
            return False
    except ValueError:
        return False
    return hmac.compare_digest(mac, _mac(expiry_s))


def password_ok(candidate: str | None) -> bool:
    if not config.DASHBOARD_PASSWORD:
        return False
    return hmac.compare_digest(candidate or "", config.DASHBOARD_PASSWORD)


def _client_ip(request: Request) -> str:
    return (request.client.host if request.client else "") or ""


def auth_state(request: Request) -> dict:
    """{'allowed': bool, 'reason': str, 'unprotected': bool}"""
    if config.DASHBOARD_IP_ALLOWLIST and _client_ip(request) in config.DASHBOARD_IP_ALLOWLIST:
        return {"allowed": True, "reason": "ip-allowlist", "unprotected": False}
    if not config.DASHBOARD_PASSWORD:
        local = _client_ip(request) in _LOCAL_HOSTS
        return {"allowed": local, "reason": "no-password" if local else "no-password-remote", "unprotected": True}
    if cookie_valid(request.cookies.get(COOKIE_NAME)):
        return {"allowed": True, "reason": "session", "unprotected": False}
    return {"allowed": False, "reason": "unauthenticated", "unprotected": False}


def require_dashboard(request: Request) -> dict:
    """FastAPI dependency for JSON / action endpoints."""
    state = auth_state(request)
    if not state["allowed"]:
        raise HTTPException(status_code=401, detail="Dashboard login required.")
    return state
