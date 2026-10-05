"""
User administration, for the owner console.

The Sheets backend exposed POST /api/auth/register with no authentication at
all -- anyone who could reach the server could append themselves to the
employee sheet and log in. That endpoint was not carried over. This is the
replacement: the same capability, behind the dashboard login that already
guards every other destructive action (retry / discard / edit / sync).

    GET  /api/admin/users              who exists, role, whether a PIN is set
    POST /api/admin/users              create a mobile-app user with a PIN
    PUT  /api/admin/users/{id}/pin     reset a user's PIN

Deliberately no delete. T_AppUsers.UserID is referenced by transaction history
in Access; removing a row would orphan it. Retiring someone is an Access-side
decision, not a one-click action from a browser.

Creating a user here does NOT create a desktop Access account -- the desktop
`Password` column is left untouched.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from typing import Optional

import app_users
import dashboard_auth
import hub_auth
import login_throttle

logger = logging.getLogger("hub.admin.users")

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(dashboard_auth.require_dashboard)],
)

# T_AppUsers.[Access] is a VARCHAR whose width the shop can widen. The exact
# limit is enforced at write time via app_users.access_column_width(); the
# Pydantic cap here is generous enough for any realistic role label, so the
# ODBC-side error surfaces as a clean 409 rather than a Pydantic 422 with a
# stale hard-coded number.
MAX_ROLE_LEN = 64


class NewUserRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    role: str = Field(min_length=1, max_length=MAX_ROLE_LEN)
    pin: str = Field(min_length=4, max_length=64)

    @field_validator("name", "role")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("pin")
    @classmethod
    def _digits(cls, v: str) -> str:
        # The app's keypad only produces digits; a PIN it cannot type in would
        # lock the user out of the very app this account is for.
        if not v.isdigit():
            raise ValueError("PIN must be digits only")
        return v


class ResetPinRequest(BaseModel):
    pin: str = Field(min_length=4, max_length=64)

    @field_validator("pin")
    @classmethod
    def _digits(cls, v: str) -> str:
        if not v.isdigit():
            raise ValueError("PIN must be digits only")
        return v


class UpdateUserRequest(BaseModel):
    # Both optional -- the client sends only what changed. At least one must be
    # present; enforced below at the route so we can 400 clearly.
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    role: Optional[str] = Field(default=None, min_length=1, max_length=MAX_ROLE_LEN)

    @field_validator("name", "role")
    @classmethod
    def _strip(cls, v):
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


def _find(user_id: int) -> dict | None:
    return next((u for u in app_users.list_users_admin() if u["user_id"] == user_id), None)


def _access_write_error() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="Could not write to Access (it may be locked, or the migration has not run).",
    )


@router.get("/users")
def list_users():
    return app_users.list_users_admin()


@router.get("/user-roles")
def list_roles():
    """
    The role dropdown source. Merges the canonical shop list with whatever
    distinct values are currently in T_AppUsers, so a role added Access-side
    appears here without a code change.
    """
    return {"roles": app_users.known_roles(),
            "max_length": app_users.access_column_width()}


@router.get("/users.csv")
def users_export():
    """The roster as CSV. Shows role, password/PIN, and status."""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["User ID", "Name", "Role", "Password/PIN", "PIN set", "PIN set at",
                "Disabled", "Must change PIN"])
    for u in app_users.list_users_admin():
        w.writerow([
            u["user_id"], u["name"], u["role"] or "",
            u.get("password") or "",
            "yes" if u.get("has_pin") else ("unknown" if u.get("has_pin") is None else "no"),
            u.get("pin_set_at") or "",
            "yes" if u.get("is_disabled") else "no",
            "yes" if u.get("must_change_pin") else "no",
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="app-users.csv"'},
    )


@router.post("/users", status_code=201)
def create_user(body: NewUserRequest):
    try:
        created = app_users.create_user(body.name, body.role, hub_auth.hash_pin(body.pin), pin=body.pin)
    except ValueError as e:
        # Duplicate name, oversized field, or the migration not yet run.
        raise HTTPException(status_code=409, detail=str(e))
    except Exception:
        logger.exception("Could not create app user '%s'", body.name)
        raise HTTPException(
            status_code=503,
            detail="Could not write to Access (it may be locked). Try again shortly.",
        )
    return created


@router.put("/users/{user_id}/pin")
def reset_pin(user_id: int, body: ResetPinRequest):
    """
    Set a user's PIN without knowing the old one -- the 'forgot my PIN' path.
    Clears any lockout, otherwise the user still cannot get in after a reset.
    """
    target = _find(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="No such user.")

    if not app_users.set_pin_hash(user_id, hub_auth.hash_pin(body.pin), pin=body.pin):
        raise _access_write_error()

    login_throttle.record_success(target["name"])
    logger.info("Admin reset the PIN for '%s' (UserID=%s)", target["name"], user_id)
    return {"success": True, "user_id": user_id, "name": target["name"], "pin": body.pin}


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: UpdateUserRequest):
    """Rename a user or change their role. Both fields optional; at least one required."""
    if body.name is None and body.role is None:
        raise HTTPException(status_code=400, detail="Provide a new name or role.")
    if _find(user_id) is None:
        raise HTTPException(status_code=404, detail="No such user.")
    try:
        updated = app_users.update_user(user_id, name=body.name, role=body.role)
    except ValueError as e:
        # Duplicate name / oversized field / missing user (race). Everything the
        # helper validates surfaces the same way to the client.
        raise HTTPException(status_code=409, detail=str(e))
    except Exception:
        logger.exception("Could not update UserID=%s", user_id)
        raise HTTPException(
            status_code=503,
            detail="Could not write to Access (it may be locked). Try again shortly.",
        )
    return updated


@router.post("/users/{user_id}/disable")
def disable_user(user_id: int):
    """Soft-disable a mobile-app login. The Access row is preserved so history stays intact."""
    target = _find(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="No such user.")
    if not app_users.set_disabled(user_id, True):
        raise _access_write_error()
    logger.info("Admin disabled UserID=%s (%s)", user_id, target["name"])
    return {"success": True, "user_id": user_id, "is_disabled": True}


@router.post("/users/{user_id}/enable")
def enable_user(user_id: int):
    target = _find(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="No such user.")
    if not app_users.set_disabled(user_id, False):
        raise _access_write_error()
    # Re-enable is worthless if the user is still locked out from their pre-disable failures.
    login_throttle.record_success(target["name"])
    logger.info("Admin re-enabled UserID=%s (%s)", user_id, target["name"])
    return {"success": True, "user_id": user_id, "is_disabled": False}


@router.post("/users/{user_id}/force-pin-reset")
def force_pin_reset(user_id: int):
    """
    Flag the user so their next login redirects them through change-PIN before
    a session token is issued. Cleared automatically once a new PIN is written.
    """
    target = _find(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="No such user.")
    if not app_users.set_must_change_pin(user_id, True):
        raise _access_write_error()
    logger.info("Admin required PIN change for UserID=%s (%s)", user_id, target["name"])
    return {"success": True, "user_id": user_id, "must_change_pin": True}


@router.post("/users/{user_id}/clear-pin-reset")
def clear_pin_reset(user_id: int):
    """
    Undo a forced PIN change.

    The flag could be set but never cleared: once "Force PIN" was clicked the
    only way out was the worker actually completing a PIN change, so clicking
    it on the wrong person left them stuck at the change-PIN screen with no
    way for an admin to take it back.
    """
    target = _find(user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="No such user.")
    if not app_users.set_must_change_pin(user_id, False):
        raise _access_write_error()
    logger.info("Admin cleared the forced PIN change for UserID=%s (%s)", user_id, target["name"])
    return {"success": True, "user_id": user_id, "must_change_pin": False}
