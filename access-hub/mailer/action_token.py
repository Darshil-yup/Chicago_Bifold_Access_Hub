"""
Signed action tokens for email notification Accept/Decline links.
Uses HMAC-SHA256 with server secrets to create tamper-proof, time-limited
tokens that allow admins to approve or decline worker requests directly from email.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Optional
import config


def _secret() -> bytes:
    raw = (
        getattr(config, "DASHBOARD_SECRET", None)
        or getattr(config, "HUB_SECRET", None)
        or getattr(config, "SECRET_KEY", None)
        or getattr(config, "DASHBOARD_PASSWORD", None)
        or "chicago-bifold-hub-actions"
    )
    return str(raw).encode("utf-8")


def generate_action_token(req_id: int, hours: float = 168.0, purpose: str = "",
                          secret: Optional[str] = None) -> str:
    """
    Generate an HMAC-SHA256 signed action token valid for `hours` (default 7 days).
    Payload format: {req_id}.{expiry}.{mac}

    `purpose` binds the token to one use (e.g. "quote") so a token minted for one kind of link
    cannot be replayed against another that happens to use the same numeric id.
    """
    expiry = int(time.time() + hours * 3600)
    payload = f"{req_id}.{expiry}"
    key = secret.encode("utf-8") if secret else _secret()
    mac = hmac.new(key, (purpose + payload).encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{payload}.{mac}"


# Every link made with the old password-derived key lived 7 days from before 2026-11-24, so none expires after this moment.
_LEGACY_LAST_EXPIRY = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())


def verify_action_token(token: str, purpose: str = "", secret: Optional[str] = None) -> Optional[int]:
    """
    Verifies the action token. Returns req_id if valid and unexpired, else None.
    """
    if not token or not isinstance(token, str):
        return None
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None
    req_id_str, expiry_str, mac = parts
    try:
        req_id = int(req_id_str)
        expiry = int(expiry_str)
    except ValueError:
        return None

    if expiry < int(time.time()):
        return None

    payload = f"{req_id}.{expiry}"
    keys = [secret.encode("utf-8")] if secret else [_secret()]
    legacy = getattr(config, "DASHBOARD_SECRET_LEGACY", "")
    if not secret and legacy and expiry <= _LEGACY_LAST_EXPIRY:   # links mailed before the key stopped being derived from the password
        keys.append(legacy.encode("utf-8"))      # (a link signed that way and expiring later cannot be one of those: refused)
    for key in keys:
        expected_mac = hmac.new(key, (purpose + payload).encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        if hmac.compare_digest(mac, expected_mac):
            return req_id
    return None
