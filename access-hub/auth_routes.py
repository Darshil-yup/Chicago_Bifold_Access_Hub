"""
Mobile-app authentication, served by the Hub.

Replaces the Render/Sheets server's /api/auth/* and /api/employees. Same
request and response shapes as the old endpoints so the frontend change is a
base-URL swap, with two additions:

  - `offline` on a successful login: a salted PBKDF2 verifier the device caches
    so a worker can still sign in while the Hub or the LAN is unreachable. The
    whole point of the outbox is that a device keeps working through an outage;
    an online-only front door defeats it. Bounded by OFFLINE_LOGIN_DAYS, and
    the device is expected to re-verify against the Hub whenever it can.
  - lockout metadata on failure (see login_throttle).

T_AppUsers is the single directory. The Hub already resolves every queued
submission through resolvers.resolve_user_id -> T_AppUsers, so authenticating
anywhere else is what allowed a user to log in and then have every submission
land in needs_review.

Registration is deliberately NOT exposed. The old server let anyone POST
/api/auth/register and append themselves to the employee sheet. Creating a
user is now an Access-side action.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import app_users
import config
import hub_auth
import login_throttle

logger = logging.getLogger("hub.auth")
router = APIRouter(prefix="/api", tags=["auth"])


class LoginRequest(BaseModel):
    name: str = Field(min_length=1)
    pin: str = Field(min_length=1)


class PinChangeRequest(BaseModel):
    name: str = Field(min_length=1)
    current_pin: str = Field(min_length=1)
    new_pin: str = Field(min_length=4, max_length=64)


def _offline_block(pin: str) -> dict | None:
    """Verifier the device caches for offline sign-in; None when disabled."""
    if config.OFFLINE_LOGIN_DAYS <= 0:
        return None
    expires = datetime.now(timezone.utc) + timedelta(days=config.OFFLINE_LOGIN_DAYS)
    return {
        "verifier": hub_auth.hash_pin(pin),
        "expires_at": expires.isoformat(),
        "days": config.OFFLINE_LOGIN_DAYS,
    }


def _too_many(state: dict) -> HTTPException:
    minutes = max(1, round(state["seconds_remaining"] / 60))
    return HTTPException(
        status_code=429,
        detail=f"Too many incorrect PINs. Try again in about {minutes} minute(s).",
        headers={"Retry-After": str(state["seconds_remaining"])},
    )


@router.post("/auth/login")
def login(body: LoginRequest):
    name = body.name.strip()

    state = login_throttle.lock_state(name)
    if state["locked"]:
        raise _too_many(state)

    user = app_users.get_user(name)

    # Same response for "no such user" and "wrong PIN": the old server returned
    # 404 vs 401, which let anyone enumerate the employee list.
    if user is None:
        login_throttle.record_failure(name)
        raise HTTPException(status_code=401, detail="Incorrect name or PIN.")

    ok, upgraded = hub_auth.verify_pin(body.pin, user["stored_pin"])
    if not ok:
        result = login_throttle.record_failure(name)
        if result["locked"]:
            raise _too_many(login_throttle.lock_state(name))
        raise HTTPException(status_code=401, detail="Incorrect name or PIN.")

    login_throttle.record_success(name)

    # Migrate the stored credential off the legacy format in place. Best
    # effort: if Access is locked or the columns are not there yet, the user is
    # still logged in and we retry on their next sign-in.
    if upgraded and user["modern_column"]:
        if app_users.set_pin_hash(user["user_id"], upgraded):
            logger.info("Upgraded stored PIN for %s to %s", user["username"], hub_auth.ALGO)

    return {
        "success": True,
        "name": user["username"],
        "role": user["role"],
        "offline": _offline_block(body.pin),
    }


@router.put("/auth/change-pin")
def change_pin(body: PinChangeRequest):
    name = body.name.strip()

    state = login_throttle.lock_state(name)
    if state["locked"]:
        raise _too_many(state)

    user = app_users.get_user(name)
    if user is None:
        login_throttle.record_failure(name)
        raise HTTPException(status_code=401, detail="Incorrect name or PIN.")

    ok, _ = hub_auth.verify_pin(body.current_pin, user["stored_pin"])
    if not ok:
        result = login_throttle.record_failure(name)
        if result["locked"]:
            raise _too_many(login_throttle.lock_state(name))
        raise HTTPException(status_code=401, detail="Current PIN is incorrect.")

    if body.new_pin == body.current_pin:
        raise HTTPException(status_code=400, detail="New PIN must be different from the current one.")

    if not user["modern_column"]:
        # Nowhere safe to put it: Password is 16 chars and belongs to the
        # desktop app. Fail loudly rather than silently writing a plaintext PIN.
        raise HTTPException(
            status_code=503,
            detail="PIN changes are unavailable until the Hub database migration has been run.",
        )

    if not app_users.set_pin_hash(user["user_id"], hub_auth.hash_pin(body.new_pin)):
        raise HTTPException(
            status_code=503,
            detail="Could not save the new PIN (the database may be locked). Try again shortly.",
        )

    login_throttle.record_success(name)
    return {
        "success": True,
        "message": "PIN updated successfully",
        "offline": _offline_block(body.new_pin),
    }


@router.get("/employees")
def list_employees():
    """Employee picker on the login screen. Names and roles only -- no credentials."""
    return app_users.list_usernames()
