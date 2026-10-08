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

from fastapi import Depends, APIRouter, HTTPException
from pydantic import BaseModel, Field

import app_users
import config
import hub_auth
import dashboard_auth
import worker_auth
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

    # PIN was valid -- clear throttle before any post-auth gate so a disabled
    # user who supplies the right PIN does not stay artificially locked out
    # once an admin re-enables them.
    login_throttle.record_success(name)

    # Only refuse AFTER verifying the PIN so a wrong-PIN attempt against a
    # disabled account cannot be used to enumerate disabled names.
    if user.get("is_disabled"):
        logger.info("Rejected login for disabled account %s", user["username"])
        raise HTTPException(
            status_code=403,
            detail="This account has been disabled. Contact your administrator.",
        )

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
        # The mobile app checks this and, when true, routes the user into the
        # change-PIN screen before letting them do anything else. Absent on
        # pre-migration schemas -- defaults to False in get_user().
        "must_change_pin": bool(user.get("must_change_pin")),
        "offline": _offline_block(body.pin),
        # A signed session the app sends back as "Authorization: Bearer ...".
        # Additive: older builds that ignore it keep working exactly as before,
        # and the Hub starts refusing unauthenticated writes only once
        # REQUIRE_WORKER_AUTH is turned on.
        "token": worker_auth.make_token(user["username"], user["role"] or "worker"),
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

    # A disabled account cannot change its PIN either: otherwise a compromised
    # PIN on a disabled account could still be rotated by the attacker.
    if user.get("is_disabled"):
        raise HTTPException(
            status_code=403,
            detail="This account has been disabled. Contact your administrator.",
        )

    if body.new_pin == body.current_pin:
        raise HTTPException(status_code=400, detail="New PIN must be different from the current one.")

    if not user["modern_column"]:
        # Nowhere safe to put it: Password is 16 chars and belongs to the
        # desktop app. Fail loudly rather than silently writing a plaintext PIN.
        raise HTTPException(
            status_code=503,
            detail="PIN changes are unavailable until the Hub database migration has been run.",
        )

    # `clear_must_change=True` so a forced reset does not fire again next login.
    if not app_users.set_pin_hash(
        user["user_id"], hub_auth.hash_pin(body.new_pin), pin=body.new_pin, clear_must_change=True
    ):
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
def list_employees(
    _auth: dict = Depends(dashboard_auth.require_dashboard),):
    """Employee picker on the login screen. Names and roles only -- no credentials."""
    return app_users.list_usernames()


# ── "I forgot my PIN" ────────────────────────────────────────────────────────

class PinResetRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    note: str | None = Field(default=None, max_length=280)


@router.post("/auth/pin-reset-request", status_code=202)
def request_pin_reset(body: PinResetRequest):
    """
    A worker tapped "Forgot PIN" on the app's sign-in screen.

    Files a pending request that shows up in the console's Notifications tab
    and drives the same pending badge as a timesheet change request — the
    admin approves it there and reads the new temporary PIN back to the
    worker. Before this, the app's Forgot-PIN link only displayed the words
    "ask your supervisor", which meant the supervisor learned about it only if
    the worker physically went and found them.

    Unauthenticated by necessity: the whole point is that the person cannot
    get in. Two things keep it from being an open channel into the admin's
    inbox:

      * a request is only recorded for a name that actually exists, and
      * a second request from the same person while one is still pending
        updates the existing row instead of adding another.

    The response is identical either way, so this cannot be used to work out
    who has an account — the same reason POST /auth/login answers 401 for an
    unknown name rather than 404.
    """
    from datetime import datetime as _dt

    from Timesheet import db as tdb

    name = body.name.strip()
    accepted = {"success": True,
                "message": "Your supervisor has been notified. They will set a new PIN for you."}

    user = app_users.get_user(name)
    if user is None:
        logger.info("PIN reset requested for unknown name %r — not recorded.", name)
        return accepted

    username = user["username"]
    reason = (body.note or "").strip() or "Forgot PIN — requested from the app sign-in screen."
    now = _dt.now().isoformat(timespec="seconds")

    conn = tdb.get_connection()
    try:
        with conn:
            existing = conn.execute(
                "SELECT id FROM change_requests "
                "WHERE kind = 'pin_reset' AND status = 'pending' AND requester = ? "
                "ORDER BY id DESC LIMIT 1",
                (username,),
            ).fetchone()

            if existing is not None:
                # Tapping the link again is a nudge, not a new job for the
                # admin: refresh the timestamp so it rises up the list rather
                # than stacking duplicates against one person.
                conn.execute(
                    "UPDATE change_requests SET created_at = ?, reason = ? WHERE id = ?",
                    (now, reason, existing["id"]),
                )
                req_id = existing["id"]
                logger.info("PIN reset request refreshed for %s (id=%s)", username, req_id)
            else:
                cur = conn.execute(
                    "INSERT INTO change_requests "
                    "(kind, requester, employee, entry_id, week_start, reason, changes, "
                    " status, created_at) "
                    "VALUES ('pin_reset', ?, ?, '', '', ?, '{}', 'pending', ?)",
                    (username, username, reason, now),
                )
                req_id = cur.lastrowid
                logger.info("PIN reset requested by %s (id=%s)", username, req_id)
    finally:
        conn.close()

    try:
        from mailer import notify
        notify(
            "pin_reset_requested",
            {"req_id": req_id, "name": username, "note": reason},
            dedupe_key=f"pin_reset:{username}",
            dedupe_window_seconds=900,
        )
    except Exception:
        pass

    return accepted

