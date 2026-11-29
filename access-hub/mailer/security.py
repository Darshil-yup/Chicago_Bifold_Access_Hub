"""
Security, encryption, and sanitization utilities for the Access Hub mailer.

- Windows DPAPI encryption for SMTP secrets, with a portable fallback for dev/tests.
- Strict header sanitization against CRLF injection attacks.
- Robust recipient parsing and address validation.
"""
from __future__ import annotations

import base64
import os
import re
import sys
from typing import List, Optional

EMAIL_REGEX = re.compile(
    r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
)


def sanitize_header(value: str) -> str:
    """
    Strip carriage returns and newlines from email header fields (Subject, To, From, Reply-To)
    to prevent SMTP header injection attacks.
    """
    if not value:
        return ""
    return re.sub(r"[\r\n]+", " ", str(value)).strip()


def is_valid_email(address: str) -> bool:
    """Validate that an email address has a plausible structure."""
    if not address or len(address) > 254:
        return False
    return bool(EMAIL_REGEX.match(address.strip()))


def normalize_recipients(raw: str | list[str]) -> str:
    """'A@x.com; b@x.com,,A@x.com' -> 'a@x.com, b@x.com' (valid addresses only, no repeats). '' when none is valid."""
    return ", ".join(parse_recipients(raw))


def parse_recipients(raw: str | list[str]) -> list[str]:
    """
    Parse a comma- or semicolon-delimited string (or list) into a list of valid,
    sanitized, deduplicated email addresses.
    """
    if isinstance(raw, list):
        items = raw
    else:
        if not raw:
            return []
        items = re.split(r"[,;]", str(raw))

    results: list[str] = []
    seen: set[str] = set()

    for item in items:
        cleaned = sanitize_header(item).strip().lower()
        if cleaned and is_valid_email(cleaned) and cleaned not in seen:
            seen.add(cleaned)
            results.append(cleaned)

    return results


# ─────────────────────────────────────────────────────────────
# Secrets encryption (DPAPI with fallback)
# ─────────────────────────────────────────────────────────────

def _dpapi_encrypt(plaintext: str) -> Optional[str]:
    """Encrypt using Windows DPAPI CryptProtectData."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import ctypes.wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", ctypes.wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_byte)),
            ]

        data = plaintext.encode("utf-8")
        blob_in = DATA_BLOB(
            len(data),
            ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_byte)),
        )
        blob_out = DATA_BLOB()

        # Flags: 0x01 = CRYPTPROTECT_UI_FORBIDDEN
        if ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in), "hub_secret", None, None, None, 0x01, ctypes.byref(blob_out)
        ):
            res = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
            return "dpapi:" + base64.b64encode(res).decode("ascii")
    except Exception:
        pass
    return None


def _dpapi_decrypt(blob_str: str) -> Optional[str]:
    """Decrypt using Windows DPAPI CryptUnprotectData."""
    if sys.platform != "win32" or not blob_str.startswith("dpapi:"):
        return None
    try:
        import ctypes
        import ctypes.wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", ctypes.wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_byte)),
            ]

        raw = base64.b64decode(blob_str[6:].encode("ascii"))
        blob_in = DATA_BLOB(
            len(raw),
            ctypes.cast(ctypes.create_string_buffer(raw), ctypes.POINTER(ctypes.c_byte)),
        )
        blob_out = DATA_BLOB()

        # Flags: 0x01 = CRYPTPROTECT_UI_FORBIDDEN
        if ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0x01, ctypes.byref(blob_out)
        ):
            res = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
            return res.decode("utf-8")
    except Exception:
        pass
    return None


_BUILTIN_KEY = "cbf-dev-fallback-secret-key"      # printed in the source: only ever used to READ values saved by older versions


class SecretStoreUnavailable(RuntimeError):
    """A password cannot be stored safely on this PC: Windows DPAPI is not available and no private key is configured."""


def _key(text: str) -> bytes:
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).digest()


def _fallback_key() -> bytes:
    """The key new fallback values are written with: DASHBOARD_SECRET, or the Hub's key file. Never the built-in one."""
    import config
    text = os.getenv("DASHBOARD_SECRET") or (config.DASHBOARD_SECRET if getattr(config, "DASHBOARD_SECRET_STABLE", False) else "")
    if not text:
        raise SecretStoreUnavailable(
            "This PC cannot lock a password safely (Windows encryption is not available and no DASHBOARD_SECRET is set). "
            "Set DASHBOARD_SECRET, or a dashboard password, and try again.")
    return _key(text)


def _fallback_read_keys() -> list:
    """Every key a stored fallback value may have been written with, newest first."""
    import config
    texts = [os.getenv("DASHBOARD_SECRET") or "", config.DASHBOARD_SECRET if getattr(config, "DASHBOARD_SECRET_STABLE", False) else "",
             _BUILTIN_KEY]
    return [_key(t) for i, t in enumerate(texts) if t and t not in texts[:i]]


def _fallback_encrypt(plaintext: str) -> str:
    """XOR-based obfuscation with HMAC check for non-DPAPI or dev fallback."""
    import hmac
    import hashlib

    data = plaintext.encode("utf-8")
    key = _fallback_key()
    xored = bytes(b ^ key[i % len(key)] for i, b in enumerate(data))
    sig = hmac.new(key, xored, hashlib.sha256).hexdigest()[:16]
    return f"enc:{sig}:{base64.b64encode(xored).decode('ascii')}"


def _fallback_decrypt(cipher_str: str) -> Optional[str]:
    """Decrypt fallback ciphertext."""
    import hmac
    import hashlib

    if not cipher_str.startswith("enc:"):
        return None
    parts = cipher_str.split(":", 2)
    if len(parts) != 3:
        return None
    _, sig, b64 = parts
    try:
        xored = base64.b64decode(b64.encode("ascii"))
        for key in _fallback_read_keys():
            expected = hmac.new(key, xored, hashlib.sha256).hexdigest()[:16]
            if hmac.compare_digest(sig, expected):
                return bytes(b ^ key[i % len(key)] for i, b in enumerate(xored)).decode("utf-8")
        return None
    except Exception:
        return None


def encrypt_secret(plaintext: str) -> str:
    """
    Encrypt a secret string. Prefers Windows DPAPI when running on Windows; otherwise obfuscates it with the Hub's private key.
    Raises SecretStoreUnavailable when neither exists (it never uses a key printed in the source).
    """
    if not plaintext:
        return ""
    encrypted = _dpapi_encrypt(plaintext)
    if encrypted:
        return encrypted
    return _fallback_encrypt(plaintext)


class SecretDecryptError(Exception):
    """A stored secret is encrypted but cannot be decrypted by this process."""


def decrypt_secret(ciphertext: str) -> str:
    """
    Decrypt a stored secret ciphertext. Raises SecretDecryptError for an
    encrypted value this process cannot read (e.g. the Windows account running
    the Hub changed after the secret was saved); never returns the ciphertext.
    """
    if not ciphertext:
        return ""
    if ciphertext.startswith("dpapi:"):
        res = _dpapi_decrypt(ciphertext)
        if res is None:
            raise SecretDecryptError("DPAPI could not decrypt the stored secret")
        return res
    if ciphertext.startswith("enc:"):
        res = _fallback_decrypt(ciphertext)
        if res is None:
            raise SecretDecryptError("stored secret failed its integrity check")
        return res
    # If unencrypted legacy value, return as-is
    return ciphertext
