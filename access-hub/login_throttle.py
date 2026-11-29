"""
Failed-login lockout for mobile-app users.

A shop-floor PIN is 4 digits. PBKDF2 makes each *offline* guess expensive, but
against a live endpoint an attacker just asks the Hub 10,000 times, so the
real control is here: N failures locks the account for M minutes.

Counters live in the Hub's SQLite queue DB, not in Access:
  - a lockout must survive a Hub restart, so it cannot be in-process state;
  - it is operational noise, not a business record, so it has no place in the
    system of record.

Usernames are matched case-insensitively -- otherwise "brian" and "Brian" get
separate counters and the lockout is trivially sidestepped.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import config
from database import get_db_connection


def _key(username: str) -> str:
    return (username or "").strip().lower()


def _parse(raw) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace(" ", "T"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def lock_state(username: str, now: datetime | None = None) -> dict:
    """
    {"locked": bool, "seconds_remaining": int, "failures": int}

    A lockout whose window has passed reports unlocked; the row is cleared
    lazily on the next failure or success rather than by a sweeper.
    """
    now = now or datetime.now(timezone.utc)
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT failures, locked_until FROM login_attempts WHERE username = ?",
            (_key(username),),
        ).fetchone()
    finally:
        conn.close()

    if row is None:
        return {"locked": False, "seconds_remaining": 0, "failures": 0}

    until = _parse(row["locked_until"])
    if until and until > now:
        return {
            "locked": True,
            "seconds_remaining": int((until - now).total_seconds()),
            "failures": row["failures"],
        }
    return {"locked": False, "seconds_remaining": 0, "failures": row["failures"]}


def record_failure(username: str, now: datetime | None = None) -> dict:
    """Count a bad PIN. Locks the account once it reaches LOGIN_MAX_ATTEMPTS."""
    now = now or datetime.now(timezone.utc)
    key = _key(username)
    conn = get_db_connection()
    try:
        with conn:
            row = conn.execute(
                "SELECT failures, locked_until FROM login_attempts WHERE username = ?", (key,)
            ).fetchone()

            previous = row["failures"] if row else 0
            expired = row and (lambda u: u is None or u <= now)(_parse(row["locked_until"]))
            # a lapsed lockout starts the count again rather than leaving the
            # user one failure away from an immediate re-lock
            if row and expired and previous >= config.LOGIN_MAX_ATTEMPTS:
                previous = 0

            failures = previous + 1
            locked_until = (
                now + timedelta(minutes=config.LOGIN_LOCKOUT_MINUTES)
                if failures >= config.LOGIN_MAX_ATTEMPTS
                else None
            )
            conn.execute(
                "INSERT INTO login_attempts (username, failures, locked_until, last_failure_at) "
                "VALUES (?,?,?,?) ON CONFLICT(username) DO UPDATE SET "
                "failures=excluded.failures, locked_until=excluded.locked_until, "
                "last_failure_at=excluded.last_failure_at",
                (key, failures, locked_until.isoformat() if locked_until else None, now.isoformat()),
            )
    finally:
        conn.close()

    return {
        "locked": locked_until is not None,
        "failures": failures,
        "attempts_remaining": max(0, config.LOGIN_MAX_ATTEMPTS - failures),
    }


def record_success(username: str) -> None:
    """Clear the counter after a good PIN."""
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM login_attempts WHERE username = ?", (_key(username),))
    finally:
        conn.close()
