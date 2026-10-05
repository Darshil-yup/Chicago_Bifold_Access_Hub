"""
Worker-app sessions.

The problem this exists to solve
-------------------------------
`POST /api/auth/login` verified a worker's PIN and then returned
`{"success": True, "name": ..., "role": ...}` and nothing else. No token, no
cookie, no session. The app simply remembered the answer locally, so every
later call — enqueueing a transaction, editing an inventory count — arrived
with no credential at all, and the server had no way to ask for one.

That is why the worker-facing API was open to anyone who could reach port
8000. An unauthenticated POST to /api/inventory/update_row rewrote a physical
inventory count in Access; an unauthenticated POST to /api/queue enqueued a
requisition that auto-sync then wrote for real.

The token
---------
Same shape as the dashboard cookie and the timesheet token: HMAC over the
Hub's secret, carrying who it is for and when it expires. Stateless, so a Hub
restart does not sign everyone out mid-shift, and cheap to verify on a box
that is also talking to Access over SMB.

    <name>.<role>.<expiry>.<mac>

Rollout
-------
`REQUIRE_WORKER_AUTH` decides whether a missing or bad token is fatal. It
defaults to FALSE because the shop floor runs a BUILT Expo bundle
(deploy/webroot) whose source is not in this repo — turning enforcement on
before that bundle is rebuilt to send the token would lock every worker out
of requisition, receiving, MTO and inventory mid-shift.

So: the Hub issues tokens now, accepts them when sent, and logs each
unauthenticated write. Once the app sends the token, set
REQUIRE_WORKER_AUTH=1 and the hole closes. Until then the Hub must not be
reachable beyond the shop LAN.
"""
from __future__ import annotations

import hmac
import logging
import time
from hashlib import sha256
from typing import Optional

from fastapi import Depends, HTTPException, Request, status

import config

log = logging.getLogger("hub.worker_auth")

_SEP = "."


def _secret() -> bytes:
    """
    Reuses the Hub's configured secret. Falls back to the dashboard password so
    a deployment that has not set a dedicated secret still gets signed tokens
    rather than unsigned ones.
    """
    raw = (
        getattr(config, "HUB_SECRET", None)
        or getattr(config, "SECRET_KEY", None)
        or getattr(config, "DASHBOARD_PASSWORD", None)
        or "chicago-bifold-hub"
    )
    return str(raw).encode("utf-8")


def _mac(payload: str) -> str:
    return hmac.new(_secret(), payload.encode("utf-8"), sha256).hexdigest()[:32]


def make_token(name: str, role: str = "worker", *, hours: int = 12) -> str:
    """A signed session token for `name`. Default 12h ~= one shift."""
    expiry = int(time.time()) + max(1, hours) * 3600
    payload = f"{name}{_SEP}{role}{_SEP}{expiry}"
    return f"{payload}{_SEP}{_mac(payload)}"


def read_token(token: str | None) -> Optional[dict]:
    """-> {"name", "role"} for a valid unexpired token, else None."""
    if not token:
        return None
    # Split from the RIGHT, not the left: the name is the first field and may
    # itself contain the separator (a worker called "Frank T." has a dot in it).
    # role / expiry / mac never do, so rsplit(maxsplit=3) keeps any internal
    # dots inside the name instead of shattering the token into 5+ parts and
    # rejecting a perfectly valid session.
    parts = token.rsplit(_SEP, 3)
    if len(parts) != 4:
        return None
    name, role, expiry, mac = parts
    payload = f"{name}{_SEP}{role}{_SEP}{expiry}"
    # compare_digest: constant time, so a bad token cannot be brute-forced by
    # timing the response.
    if not hmac.compare_digest(mac, _mac(payload)):
        return None
    try:
        if int(expiry) < int(time.time()):
            return None
    except ValueError:
        return None
    return {"name": name, "role": role}


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    # The app may find a header awkward in some offline-replay paths; a query
    # parameter is accepted as a fallback but never logged.
    return request.query_params.get("token")


def current_worker(request: Request) -> dict:
    """
    The signed-in worker.

    With REQUIRE_WORKER_AUTH off this never refuses — it returns an
    "anonymous" identity and records that an unauthenticated call reached a
    write endpoint, so the gap is visible in the log before it is closed.
    """
    user = read_token(_bearer(request))
    if user:
        return user

    if config.REQUIRE_WORKER_AUTH:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sign in again — this action needs a current worker session.",
        )

    log.warning(
        "UNAUTHENTICATED worker request: %s %s from %s. Set REQUIRE_WORKER_AUTH=1 "
        "once the worker app sends its token.",
        request.method,
        request.url.path,
        request.client.host if request.client else "?",
    )
    return {"name": None, "role": "anonymous", "authenticated": False}


def require_worker(user: dict = Depends(current_worker)) -> dict:
    """Alias that reads clearly at the call site."""
    return user
