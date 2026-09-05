"""
PIN hashing for mobile-app users, owned by the Hub.

Replaces the Sheets backend's `hash_pin` / `verify_pin`, which were an
*unsalted* HMAC-SHA256 over a shared server secret, with a plaintext fallback
for rows that had never been migrated. Two problems with that: one leaked
digest plus the secret breaks every account at once (no per-user salt), and a
4-digit PIN has a 10,000-entry keyspace, so a single unsalted SHA256 is
enumerated instantly.

Stored format is self-describing so the cost can be raised later without a
flag day:

    pbkdf2_sha256$<iterations>$<salt_b64>$<digest_b64>

`verify_pin` still accepts both legacy shapes and hands back a modern
replacement hash when one matches, so users migrate silently on their next
successful login rather than being locked out on cutover day. Callers are
expected to persist that replacement -- see auth_routes.

A PIN is inherently low-entropy; PBKDF2 raises the cost per guess but cannot
make 4 digits strong. Online guessing is bounded by the lockout in
`login_throttle`, which matters more than the iteration count.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re

import config

ALGO = "pbkdf2_sha256"
PBKDF2_ITERATIONS = 200_000
SALT_BYTES = 16
DIGEST_BYTES = 32

_HEX64 = re.compile(r"\A[0-9a-f]{64}\Z", re.IGNORECASE)


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def _pbkdf2(pin: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, iterations, DIGEST_BYTES)


def hash_pin(pin: str, *, iterations: int | None = None) -> str:
    """Hash a PIN for storage. Fresh random salt every call."""
    if not pin:
        raise ValueError("Refusing to hash an empty PIN.")
    iterations = iterations or PBKDF2_ITERATIONS
    salt = os.urandom(SALT_BYTES)
    digest = _pbkdf2(pin, salt, iterations)
    return f"{ALGO}${iterations}${_b64e(salt)}${_b64e(digest)}"


def is_modern_hash(stored: str | None) -> bool:
    return bool(stored) and str(stored).startswith(f"{ALGO}$")


def _verify_modern(pin: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, digest_b64 = stored.split("$")
        if algo != ALGO:
            return False
        iterations = int(iters)
        salt = _b64d(salt_b64)
        expected = _b64d(digest_b64)
    except (ValueError, TypeError, base64.binascii.Error):
        return False  # fail closed on anything malformed
    if iterations < 1 or not salt or not expected:
        return False
    return hmac.compare_digest(_pbkdf2(pin, salt, iterations), expected)


def _legacy_hmac(pin: str) -> str:
    """The Sheets backend's format: unsalted HMAC-SHA256 hex over a shared secret."""
    return hmac.new(
        config.LEGACY_PIN_SECRET.encode(), pin.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def verify_pin(pin: str | None, stored: str | None) -> tuple[bool, str | None]:
    """
    Check `pin` against a stored value in any supported format.

    Returns (ok, replacement_hash). `replacement_hash` is non-None only when
    the PIN was correct AND the stored value was a legacy format -- the caller
    should write it back so the account is upgraded in place.

    Fails closed: an empty PIN or an empty/absent stored value never matches,
    so a user row with no PIN cannot be logged into.
    """
    if not pin or not stored:
        return False, None
    stored = str(stored).strip()
    if not stored:
        return False, None

    if is_modern_hash(stored):
        return (_verify_modern(pin, stored), None)

    # Legacy 1: HMAC-SHA256 hex. A 64-char hex string is *only* ever compared
    # as an HMAC -- never falls through to the plaintext branch below, or a
    # stored digest could be replayed as if it were the PIN itself.
    if _HEX64.match(stored):
        if hmac.compare_digest(_legacy_hmac(pin), stored.lower()):
            return True, hash_pin(pin)
        return False, None

    # Legacy 2: plaintext, as some Sheet rows were left.
    if hmac.compare_digest(pin, stored):
        return True, hash_pin(pin)
    return False, None


def needs_rehash(stored: str | None) -> bool:
    """True when the stored value should be replaced on next successful login."""
    if not is_modern_hash(stored):
        return True
    try:
        iterations = int(str(stored).split("$")[1])
    except (ValueError, IndexError):
        return True
    return iterations < PBKDF2_ITERATIONS
