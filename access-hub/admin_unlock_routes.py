"""
Dashboard: the lock-out rules of the worker timesheet, the shared "Unlock as admin" password, and who is locked out right now.

  * How many wrong PINs lock a worker (or the admin unlock box), and for how many minutes, are Hub settings (kept in Access like the other
    Hub settings), so the owner can tighten or relax them without a developer.
  * The admin unlock password is one shared password (the Excel workbook's ADMIN-LK padlock). It is stored only as a hash and cannot be
    read back; this page sets a new one. The hash is also kept in Access (T_Hub_Settings), never the password itself.
  * A locked worker can be released here at once instead of waiting out the lock.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

import dashboard_auth
from database import get_setting, set_setting
from Timesheet import auth as ts_auth
from Timesheet import db as tdb

logger = logging.getLogger("hub.admin_unlock")

router = APIRouter(prefix="/api/dashboard/admin-unlock", tags=["timesheet"], dependencies=[Depends(dashboard_auth.require_dashboard)])

HASH_KEY = "ts_admin_password_hash"           # the Hub setting (kept in Access) that holds the hash of the shared admin password


def admin_hash() -> str | None:
    """The hash the admin unlock box checks: the Hub setting (which Access also keeps) first, then the timesheet file's own copy."""
    try:
        v = (get_setting(HASH_KEY) or "").strip()
        if v:
            return v
    except Exception:  # noqa: BLE001
        pass
    return tdb.get_setting("admin_password_hash")


class LimitsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_failures: int = Field(ge=1, le=50)
    lock_minutes: int = Field(ge=1, le=1440)


class PasswordBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=6, max_length=100)


class UnlockBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None            # one lock to release (as listed); omitted with all=true
    all: bool = False


def _locks() -> list[dict]:
    conn = tdb.get_connection()
    try:
        ts_auth._ensure_table(conn)
        now = datetime.now(timezone.utc)
        out = []
        for r in conn.execute("SELECT name, failures, locked_until, last_failure_at FROM login_attempts ORDER BY last_failure_at DESC"):
            remaining = 0
            if r["locked_until"]:
                try:
                    remaining = max(0, int((datetime.fromisoformat(r["locked_until"]) - now).total_seconds()))
                except ValueError:
                    remaining = 0
            name = r["name"]
            admin_box = name.startswith("admin:")
            out.append({"key": name, "who": name[6:] if admin_box else name, "kind": "the admin unlock box" if admin_box else "sign-in",
                        "failures": r["failures"], "locked": remaining > 0, "seconds_remaining": remaining, "last_failure_at": r["last_failure_at"]})
        return out
    finally:
        conn.close()


def _state() -> dict:
    max_f, minutes = ts_auth.limits()
    locks = _locks()
    return {"max_failures": max_f, "lock_minutes": minutes, "password_set": bool(admin_hash()),
            "locked": [x for x in locks if x["locked"]], "recent_failures": [x for x in locks if not x["locked"] and x["failures"] > 0]}


@router.get("")
def read_state():
    return _state()


@router.put("/limits")
def set_limits(body: LimitsBody):
    set_setting("ts_lock_max_failures", str(body.max_failures))
    set_setting("ts_lock_minutes", str(body.lock_minutes))
    logger.info("timesheet lock-out set to %d wrong tries, %d minutes", body.max_failures, body.lock_minutes)
    return _state()


@router.put("/password")
def set_password(body: PasswordBody):
    """A new shared admin unlock password. It is stored as a hash in the timesheet file and in Access, and takes effect at once."""
    hashed = ts_auth.hash_secret(body.password)
    tdb.set_setting("admin_password_hash", hashed)
    try:
        set_setting(HASH_KEY, hashed)
    except Exception as e:  # noqa: BLE001 - Access busy or read-only: the Hub's own copy is already changed
        logger.warning("admin password hash saved in the Hub but not in Access: %s", e)
    logger.info("the shared admin unlock password was changed from the dashboard")
    return _state()


@router.post("/release")
def release(body: UnlockBody):
    """Let a locked-out worker (or the admin unlock box for that worker) try again now. `all` releases every lock and clears the counters."""
    conn = tdb.get_connection()
    try:
        ts_auth._ensure_table(conn)
        with conn:
            if body.all:
                n = conn.execute("DELETE FROM login_attempts").rowcount
            elif body.name:
                n = conn.execute("DELETE FROM login_attempts WHERE name = ?", (body.name,)).rowcount
            else:
                raise HTTPException(status_code=422, detail="Say which lock to release, or release all.")
    finally:
        conn.close()
    return {**_state(), "released": n}
