"""
Hermetic tests for hub_auth — PIN hashing, verification, and the transparent
upgrade path off the legacy Sheets-era formats.
"""
import hashlib
import hmac as _hmac

import pytest

import config
import hub_auth
from hub_auth import (
    ALGO,
    hash_pin,
    is_modern_hash,
    needs_rehash,
    verify_pin,
)


# ── format ────────────────────────────────────────────────────────────────
def test_the_shipped_round_count_keeps_the_brute_force_floor():
    import re
    from pathlib import Path
    shipped = int(re.search(r"^PBKDF2_ITERATIONS = ([\d_]+)", Path(hub_auth.__file__).read_text(encoding="utf-8"), re.M).group(1).replace("_", ""))
    assert shipped >= 100_000  # brute-force cost floor for a 4-digit PIN


def test_hash_is_self_describing_and_salted():
    h = hash_pin("1234")
    algo, iters, salt, digest = h.split("$")
    assert algo == ALGO
    assert int(iters) == hub_auth.PBKDF2_ITERATIONS   # the test run uses a cheap count (conftest); the real floor is checked below
    assert salt and digest
    assert is_modern_hash(h)


def test_same_pin_hashes_differently_each_time():
    """Per-user salt: two people with PIN 1234 must not share a digest."""
    assert hash_pin("1234") != hash_pin("1234")


def test_roundtrip():
    h = hash_pin("4821")
    assert verify_pin("4821", h) == (True, None)


def test_wrong_pin_rejected():
    h = hash_pin("4821")
    ok, upgraded = verify_pin("4822", h)
    assert ok is False and upgraded is None


@pytest.mark.parametrize("bad", [None, "", "   "])
def test_empty_stored_hash_never_authenticates(bad):
    """A user row with no PIN set must not be loginable with anything."""
    assert verify_pin("1234", bad) == (False, None)
    assert verify_pin("", bad) == (False, None)


def test_empty_pin_never_authenticates():
    h = hash_pin("1234")
    assert verify_pin("", h)[0] is False
    assert verify_pin(None, h)[0] is False


# ── legacy: HMAC-SHA256 hex, as written by the Sheets backend ─────────────
def _legacy_hmac(pin: str) -> str:
    return _hmac.new(config.LEGACY_PIN_SECRET.encode(), pin.encode(), hashlib.sha256).hexdigest()


def test_legacy_hmac_hash_still_verifies():
    ok, upgraded = verify_pin("1234", _legacy_hmac("1234"))
    assert ok is True
    assert upgraded is not None, "a legacy hash must hand back a modern replacement"
    assert is_modern_hash(upgraded)


def test_legacy_hmac_upgrade_is_usable():
    _, upgraded = verify_pin("1234", _legacy_hmac("1234"))
    assert verify_pin("1234", upgraded) == (True, None)
    assert verify_pin("9999", upgraded)[0] is False


def test_legacy_hmac_wrong_pin_rejected():
    assert verify_pin("9999", _legacy_hmac("1234")) == (False, None)


# ── legacy: plaintext, which the Sheet also contained ─────────────────────
def test_legacy_plaintext_verifies_and_upgrades():
    ok, upgraded = verify_pin("1234", "1234")
    assert ok is True and is_modern_hash(upgraded)


def test_legacy_plaintext_wrong_pin_rejected():
    assert verify_pin("0000", "1234") == (False, None)


def test_plaintext_path_cannot_be_used_against_a_modern_hash():
    """Feeding the stored hash itself as the PIN must not authenticate."""
    h = hash_pin("1234")
    assert verify_pin(h, h)[0] is False


def test_hex64_that_is_not_a_valid_hmac_is_not_treated_as_plaintext():
    """
    A 64-char hex string is treated as a legacy HMAC. If it does not match,
    it must fail -- not fall through to a plaintext comparison.
    """
    stored = "a" * 64
    assert verify_pin("a" * 64, stored) == (False, None)


# ── rehash policy ─────────────────────────────────────────────────────────
def test_needs_rehash_for_legacy_formats():
    assert needs_rehash(_legacy_hmac("1")) is True
    assert needs_rehash("1234") is True
    assert needs_rehash(None) is True


def test_needs_rehash_when_iterations_fall_behind(monkeypatch):
    old = hash_pin("1234")
    monkeypatch.setattr(hub_auth, "PBKDF2_ITERATIONS", hub_auth.PBKDF2_ITERATIONS * 2)
    assert needs_rehash(old) is True


def test_no_rehash_needed_for_current_hash():
    assert needs_rehash(hash_pin("1234")) is False


# ── robustness ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("junk", [
    "pbkdf2_sha256$notanint$abc$def",
    "pbkdf2_sha256$1000$onlythreeparts",
    "pbkdf2_sha256$$$",
    "$$$$",
])
def test_malformed_modern_hash_fails_closed(junk):
    ok, upgraded = verify_pin("1234", junk)
    assert ok is False and upgraded is None


def test_verify_is_constant_time_shaped():
    """Uses compare_digest rather than ==; guard against a naive refactor."""
    import inspect
    src = inspect.getsource(hub_auth)
    assert "compare_digest" in src
    assert "PBKDF2_ITERATIONS" in src


def test_unicode_and_long_pins_do_not_crash():
    for pin in ("é" * 10, "x" * 4096, "12 34"):
        assert verify_pin(pin, hash_pin(pin)) == (True, None)
