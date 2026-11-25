# access-hub/test_mailer_security_keys.py
"""The dashboard cookie key and the mailbox-password fallback key: neither may come from the password or from a key printed in the source."""
import pytest

import config
import dashboard_auth
from mailer import action_token, security


def test_the_session_key_is_random_kept_in_a_file_and_not_derived_from_the_password(tmp_path):
    first = config._persistent_secret(tmp_path)
    assert len(first) == 64 and first == config._persistent_secret(tmp_path)           # same after a restart
    assert (tmp_path / "hub_session.key").read_text(encoding="utf-8").strip() == first
    assert "demo-pass" not in first and config._persistent_secret(tmp_path / "missing-folder") == ""


def test_a_cookie_is_not_signed_with_a_key_made_from_the_password(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "demo-pass")
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "x" * 64)
    value, _ = dashboard_auth.make_cookie_value()
    import hashlib, hmac
    expiry, mac = value.split(".", 1)
    guessed = hmac.new(b"cbf-hub::demo-pass", expiry.encode(), hashlib.sha256).hexdigest()
    assert mac != guessed and dashboard_auth.cookie_valid(value)


def test_action_links_mailed_under_the_old_password_derived_key_still_verify(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "new" * 20)
    monkeypatch.setattr(config, "DASHBOARD_SECRET_LEGACY", "cbf-hub::demo-pass")
    old = action_token.generate_action_token(7, secret="cbf-hub::demo-pass")
    monkeypatch.setattr(action_token, "_LEGACY_LAST_EXPIRY", 2 ** 40)          # the real cutoff is a fixed date; make "now" count as before it
    assert action_token.verify_action_token(old) == 7
    monkeypatch.setattr(action_token, "_LEGACY_LAST_EXPIRY", 0)                # a link signed the old way but expiring after the cutoff
    assert action_token.verify_action_token(old) is None                       # cannot be one that was mailed: refused
    monkeypatch.setattr(action_token, "_LEGACY_LAST_EXPIRY", 2 ** 40)
    assert action_token.verify_action_token(old[:-1] + ("0" if old[-1] != "0" else "1")) is None
    monkeypatch.setattr(config, "DASHBOARD_SECRET_LEGACY", "")
    assert action_token.verify_action_token(old) is None


def _no_dpapi(monkeypatch):
    monkeypatch.setattr(security, "_dpapi_encrypt", lambda p: None)
    monkeypatch.delenv("DASHBOARD_SECRET", raising=False)


def test_a_password_is_not_stored_with_the_key_printed_in_the_source(monkeypatch):
    _no_dpapi(monkeypatch)
    monkeypatch.setattr(config, "DASHBOARD_SECRET_STABLE", False)
    with pytest.raises(security.SecretStoreUnavailable):
        security.encrypt_secret("smtp-pass")


def test_a_private_key_lets_the_fallback_work_and_old_built_in_key_values_still_read(monkeypatch):
    _no_dpapi(monkeypatch)
    monkeypatch.setattr(config, "DASHBOARD_SECRET_STABLE", True)
    monkeypatch.setattr(config, "DASHBOARD_SECRET", "k" * 64)
    enc = security.encrypt_secret("smtp-pass")
    assert enc.startswith("enc:") and security.decrypt_secret(enc) == "smtp-pass"
    # a value an older version saved with the built-in key is still readable (so it can be re-saved properly)
    import base64, hashlib, hmac
    key = hashlib.sha256(security._BUILTIN_KEY.encode()).digest()
    xored = bytes(b ^ key[i % len(key)] for i, b in enumerate(b"old-pass"))
    legacy = f"enc:{hmac.new(key, xored, hashlib.sha256).hexdigest()[:16]}:{base64.b64encode(xored).decode()}"
    assert security.decrypt_secret(legacy) == "old-pass"


def test_the_app_answers_503_with_a_plain_message_when_a_password_cannot_be_locked():
    import main
    assert security.SecretStoreUnavailable in main.app.exception_handlers
