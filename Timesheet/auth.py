"""
PIN/password hashing and login throttling for the timesheet module.

Hashing delegates to the Hub's `hub_auth` when it is importable — the stored
format is identical either way (`pbkdf2_sha256$<iters>$<salt>$<digest>`), so a
hash written by the standalone importer verifies inside the Hub and vice
versa. The fallback exists so `import_workbook` can run without the Hub's
package on sys.path.

Throttling is deliberately *not* the Hub's `login_throttle`. That table is
keyed on a bare username and shared with the mobile app's T_AppUsers
directory; a timesheet employee named the same as an app user would otherwise
share a lockout counter with them. This one lives in timesheet.db and is keyed
the same way but in its own namespace.

A 4-digit PIN is 10,000 possibilities. PBKDF2 raises the cost per guess but
cannot make four digits strong — the lockout below is what actually bounds an
online attack, and it is the control to keep tight.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

from . import db as tdb

MAX_FAILURES = 5          # the defaults; the owner can change both on the dashboard (Users > Worker timesheet lock-out)
LOCKOUT_MINUTES = 10


def limits() -> tuple[int, int]:
    """(wrong tries that lock someone, minutes the lock lasts): the owner's setting if there is one, else the defaults."""
    try:
        import database                                # the Hub's settings (kept in Access); absent when the importer runs on its own
        tries = int(database.get_setting("ts_lock_max_failures") or MAX_FAILURES)
        minutes = int(database.get_setting("ts_lock_minutes") or LOCKOUT_MINUTES)
        return max(1, min(tries, 50)), max(1, min(minutes, 1440))
    except Exception:  # noqa: BLE001
        return MAX_FAILURES, LOCKOUT_MINUTES

try:  # pragma: no cover - depends on how the process was started
    import hub_auth as _hub_auth
except ImportError:  # pragma: no cover
    _hub_auth = None

_ALGO = "pbkdf2_sha256"
_ITERATIONS = 200_000
_SALT_BYTES = 16
_DIGEST_BYTES = 32


def _local_hash(secret: str) -> str:
    salt = os.urandom(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac("sha256", secret.encode(), salt, _ITERATIONS, _DIGEST_BYTES)
    return (
        f"{_ALGO}${_ITERATIONS}$"
        f"{base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"
    )


def _local_verify(secret: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, digest_b64 = stored.split("$")
        if algo != _ALGO:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        iterations = int(iters)
    except (ValueError, TypeError, base64.binascii.Error):
        return False  # fail closed on anything malformed
    if iterations < 1 or not salt or not expected:
        return False
    got = hashlib.pbkdf2_hmac("sha256", secret.encode(), salt, iterations, _DIGEST_BYTES)
    return hmac.compare_digest(got, expected)


def hash_secret(secret: str) -> str:
    """Hash a PIN or password for storage. Fresh random salt every call."""
    if not secret:
        raise ValueError("Refusing to hash an empty secret.")
    if _hub_auth is not None:
        return _hub_auth.hash_pin(secret)
    return _local_hash(secret)


def verify_secret(secret: str | None, stored: str | None) -> bool:
    """
    Constant-time check of `secret` against a stored hash.

    Fails closed: an empty secret or an absent hash never matches, so an
    employee row with no PIN cannot be logged into at all.
    """
    if not secret or not stored:
        return False
    stored = str(stored).strip()
    if not stored.startswith(f"{_ALGO}$"):
        return False
    if _hub_auth is not None:
        ok, _ = _hub_auth.verify_pin(secret, stored)
        return bool(ok)
    return _local_verify(secret, stored)


# ── lockout ─────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS login_attempts (
            name            TEXT PRIMARY KEY,
            failures        INTEGER NOT NULL DEFAULT 0,
            locked_until    TEXT NULL,
            last_failure_at TEXT NULL
        )
        """
    )


def lock_state(name: str, *, conn=None) -> dict:
    """{'locked': bool, 'seconds_remaining': int} for `name`."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        _ensure_table(conn)
        row = conn.execute(
            "SELECT locked_until FROM login_attempts WHERE name = ?", (name,)
        ).fetchone()
        if not row or not row["locked_until"]:
            return {"locked": False, "seconds_remaining": 0}
        until = datetime.fromisoformat(row["locked_until"])
        remaining = (until - _now()).total_seconds()
        if remaining <= 0:
            return {"locked": False, "seconds_remaining": 0}
        return {"locked": True, "seconds_remaining": int(remaining) + 1}
    finally:
        if own:
            conn.close()


def record_failure(name: str, *, conn=None) -> dict:
    """Count a bad PIN; lock the account once MAX_FAILURES is reached."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        with conn:
            _ensure_table(conn)
            row = conn.execute(
                "SELECT failures FROM login_attempts WHERE name = ?", (name,)
            ).fetchone()
            failures = (row["failures"] if row else 0) + 1
            max_tries, minutes = limits()
            locked_until = (
                (_now() + timedelta(minutes=minutes)).isoformat()
                if failures >= max_tries
                else None
            )
            conn.execute(
                "INSERT INTO login_attempts (name, failures, locked_until, last_failure_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET failures=excluded.failures, "
                "locked_until=excluded.locked_until, last_failure_at=excluded.last_failure_at",
                (name, failures, locked_until, _now().isoformat()),
            )
        return {"failures": failures, "locked": locked_until is not None}
    finally:
        if own:
            conn.close()


def record_success(name: str, *, conn=None) -> None:
    """Clear the counter after a good PIN."""
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        with conn:
            _ensure_table(conn)
            conn.execute("DELETE FROM login_attempts WHERE name = ?", (name,))
    finally:
        if own:
            conn.close()


# ── sessions ────────────────────────────────────────────────────────────────
# An HMAC-signed bearer token rather than a server-side session table: the Hub
# runs single-process on a shop PC and there is nothing to invalidate early
# except a PIN change, which rotates the employee's hash anyway. Same shape as
# the Hub's `dashboard_auth` cookie so the two read alike.
#
# The token names the employee and whether admin was unlocked. It is signed,
# not encrypted — treat it as public. Nothing sensitive goes in it.

OWNER_NAME = "Sunil (owner)"      # the name on the token the dashboard hands the owner for the embedded Timesheet; not a worker
SESSION_HOURS = 12
SESSION_MAX_HOURS = 7 * 24      # a refresh (/auth/me) never carries a sign-in past this
_SECRET_KEY = "session_secret"


def _secret() -> bytes:
    """
    Per-install signing key, minted on first use and kept in settings.

    Minting is INSERT-OR-IGNORE then re-read, not read-then-write: on a cold
    database the first few requests arrive together (the page fires /week and
    /clock side by side), and a plain upsert let each of them mint its own key.
    The last writer won, and every token signed with an earlier key stopped
    verifying — a fresh sign-in that 401'd on its very next call. First writer
    wins now, and everyone converges on that one value.
    """
    value = tdb.get_setting(_SECRET_KEY)
    if value:
        return value.encode()

    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (_SECRET_KEY, base64.b64encode(os.urandom(32)).decode()),
            )
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (_SECRET_KEY,)
        ).fetchone()
        return row["value"].encode()
    finally:
        conn.close()


def _sign(payload: str) -> str:
    return hmac.new(_secret(), payload.encode(), hashlib.sha256).hexdigest()


def make_token(name: str, role: str = "employee", *, hours: int = SESSION_HOURS, born: int | None = None) -> str:
    """A signed token for `name`. `role` is 'admin' only after the admin unlock.
    `born` is when the sign-in first happened; a refresh passes the old value on so the session cannot be renewed forever."""
    now = _now()
    expiry = int((now + timedelta(hours=hours)).timestamp())
    payload = f"{name}|{role}|{expiry}|{int(born if born is not None else now.timestamp())}"
    return f"{base64.urlsafe_b64encode(payload.encode()).decode().rstrip('=')}.{_sign(payload)}"


def _parse(token: str | None) -> tuple[str, str, int | None] | None:
    """(name, role, born) for a signed, unexpired token that is not older than SESSION_MAX_HOURS; else None. Fails closed."""
    if not token or "." not in token:
        return None
    encoded, mac = token.rsplit(".", 1)
    try:
        padding = "=" * (-len(encoded) % 4)
        payload = base64.urlsafe_b64decode(encoded + padding).decode()
        parts = payload.split("|")
        name, role, expiry = parts[:3]
        born = int(parts[3]) if len(parts) == 4 else None     # a token from before this field: one more refresh is allowed
        if len(parts) not in (3, 4):
            return None
    except (ValueError, UnicodeDecodeError, base64.binascii.Error):
        return None
    if not hmac.compare_digest(mac, _sign(payload)):
        return None
    try:
        if int(expiry) < _now().timestamp():
            return None
    except ValueError:
        return None
    if born is not None and _now().timestamp() - born > SESSION_MAX_HOURS * 3600:
        return None
    return name, role, born


def read_token(token: str | None) -> dict | None:
    """{'name','role'} for a valid unexpired token, else None. Fails closed."""
    got = _parse(token)
    return None if got is None else {"name": got[0], "role": got[1]}


def token_born(token: str | None) -> int | None:
    """When the sign-in behind this token first happened (None for an older token without it)."""
    got = _parse(token)
    return None if got is None else got[2]
