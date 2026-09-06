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
from pydantic import BaseModel, Field, field_validator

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

# T_AppUsers.Access is a 10-character column, so a role has to fit.
MAX_ROLE_LEN = 10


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


@router.get("/users")
def list_users():
    return app_users.list_users_admin()


@router.post("/users", status_code=201)
def create_user(body: NewUserRequest):
    try:
        created = app_users.create_user(body.name, body.role, hub_auth.hash_pin(body.pin))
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
    target = next((u for u in app_users.list_users_admin() if u["user_id"] == user_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="No such user.")

    if not app_users.set_pin_hash(user_id, hub_auth.hash_pin(body.pin)):
        raise HTTPException(
            status_code=503,
            detail="Could not write to Access (it may be locked, or the migration has not run).",
        )

    login_throttle.record_success(target["name"])
    logger.info("Admin reset the PIN for '%s' (UserID=%s)", target["name"], user_id)
    return {"success": True, "user_id": user_id, "name": target["name"]}
