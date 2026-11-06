"""Alert rules and follow-up templates live in Access (T_Email_AlertRules / T_Email_Templates); the Hub keeps a copy."""
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
import database
import email_access
from main import app
from mailer import email_store, reminder_store

client = TestClient(app)


@pytest.fixture(autouse=True)
def hub(tmp_path, monkeypatch):
    db = str(tmp_path / "q.db")
    monkeypatch.setattr(config, "QUEUE_DB_PATH", db)
    monkeypatch.setattr(config, "EMAIL_ENABLED", False)
    monkeypatch.setattr(database, "DB_PATH", db)
    database.init_db()
    email_store.init_email_db()
    reminder_store.init_reminder_db()
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    yield
    app.dependency_overrides.clear()
    email_access.set_backend(None)


@pytest.fixture
def access():
    b = email_access.MemoryBackend()
    email_access.set_backend(b)
    return b


def test_first_sync_copies_what_the_hub_uses_up_to_access(access):
    email_store.set_rule("customer_quote_response", True, "sunil@example.com", view_only_recipients="partner@example.com")
    r = email_access.sync_cache()
    assert r["copied_to_access"] > 0
    rules = {x["event"]: x for x in access.rules}
    assert rules["customer_quote_response"]["recipients"] == "sunil@example.com"        # today's setting, not a default
    assert rules["customer_quote_response"]["view_only_recipients"] == "partner@example.com"
    assert len(access.templates) == 1 and access.templates[0]["kind"] == "quote_followup"
    assert email_access.sync_cache()["copied_to_access"] == 0                              # once only


def test_an_edit_on_the_email_page_is_written_to_access():
    b = email_access.MemoryBackend()
    email_access.set_backend(b)
    r = client.put("/api/email/rules/hub_degraded", json={"enabled": False, "recipients": "ops@example.com", "mode": "instant"})
    assert r.status_code == 200
    row = [x for x in b.rules if x["event"] == "hub_degraded"][0]
    assert row["enabled"] == 0 and row["recipients"] == "ops@example.com"


def test_a_change_made_in_access_shows_in_the_hub(access):
    email_access.sync_cache()
    for r in access.rules:
        if r["event"] == "queue_needs_review":
            r.update(recipients="cfo@example.com", enabled=0)
    access.templates[0]["subject"] = "Edited in Access"
    email_access.sync_cache()
    rule = email_store.get_rule("queue_needs_review")
    assert rule["recipients"] == "cfo@example.com" and rule["enabled"] == 0
    assert reminder_store.get_templates()[0]["subject"] == "Edited in Access"


def test_a_template_added_in_access_appears_and_one_removed_there_disappears(access):
    email_access.sync_cache()
    access.templates.append({"id": 7, "kind": "quote_followup", "name": "Made in Access", "subject": "Hi", "body_text": "Body",
                             "body_html": None, "is_default": 0})
    email_access.sync_cache()
    assert {t["id"] for t in reminder_store.get_templates()} == {access.templates[0]["id"], 7}
    access.templates = [t for t in access.templates if t["id"] == 7]
    access.templates[0]["is_default"] = 1
    email_access.sync_cache()
    assert [t["id"] for t in reminder_store.get_templates()] == [7]
    assert reminder_store.get_default_template()["id"] == 7


def test_saving_and_deleting_templates_goes_to_access(access):
    email_access.sync_cache()
    tid = reminder_store.save_template({"kind": "quote_followup", "name": "Second", "subject": "Hello", "body_text": "Hi",
                                        "is_default": True})
    ids = {t["id"]: t for t in access.templates}
    assert tid in ids and ids[tid]["is_default"] == 1 and sum(t["is_default"] for t in access.templates) == 1
    reminder_store.save_template({"id": tid, "kind": "quote_followup", "name": "Second", "subject": "Changed", "body_text": "Hi"})
    assert {t["id"]: t for t in access.templates}[tid]["subject"] == "Changed"
    assert reminder_store.delete_template(tid) is True
    assert tid not in {t["id"] for t in access.templates}


def test_new_alerts_the_hub_adds_later_are_added_to_access(access):
    email_access.sync_cache()
    access.rules = [r for r in access.rules if r["event"] != "time_off_pending_reminder"]
    email_access.sync_cache()
    assert "time_off_pending_reminder" in {r["event"] for r in access.rules}


def test_without_access_the_hubs_own_copy_is_used(monkeypatch):
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "")
    assert email_access.sync_cache() is None
    email_store.set_rule("hub_recovered", False, "")
    assert email_store.get_rule("hub_recovered")["enabled"] == 0


def test_a_failed_write_to_access_is_reported_and_the_hub_goes_back_to_access():
    class Down(email_access.MemoryBackend):
        def upsert_rule(self, rule):
            raise email_access.EmailConfigUnavailable("Access is not reachable")
    good = email_access.MemoryBackend()
    email_access.set_backend(good)
    email_access.sync_cache()
    email_access.set_backend(Down(good.rules, good.templates))
    r = client.put("/api/email/rules/hub_degraded", json={"enabled": False, "recipients": "x@example.com", "mode": "instant"})
    assert r.status_code == 503 and "not saved" in r.json()["detail"]
    assert email_store.get_rule("hub_degraded")["recipients"] == ""                  # Access's value is back


def test_with_write_through_off_the_hubs_own_copy_is_the_record(monkeypatch):
    monkeypatch.setattr(config, "ACCESS_DB_PATH", "x.accdb")
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", False)
    assert email_access.get_backend() is None and email_access.sync_cache() is None
    monkeypatch.setattr(config, "TS_WRITE_THROUGH", True)
    assert isinstance(email_access.get_backend(), email_access.AccessBackend)


def test_a_database_without_the_email_tables_leaves_the_hub_as_it_was():
    class NoTables:
        def read(self):
            raise email_access.EmailConfigUnavailable("no tables")
    email_access.set_backend(NoTables())
    assert email_access.sync_cache() is None
    assert email_store.get_rule("hub_degraded") is not None


# ── mailboxes and mail-server settings ───────────────────────────────────────

def _mailbox(**kw):
    return reminder_store.save_sender_profile({"label": "Quotes", "from_address": "quotes@x.com", "smtp_host": "smtp.x.com",
                                               "smtp_username": "quotes@x.com", "daily_cap": 100, **kw}, password="s3cret")


def test_the_first_sync_copies_mailboxes_and_mail_settings_up_without_any_password(access):
    mid = _mailbox()
    email_store.set_setting("smtp_host", "mail.example.com")
    r = email_access.sync_cache()
    assert r["copied_to_access"] > 0
    box = [m for m in access.mailboxes if m["id"] == mid][0]
    assert box["from_address"] == "quotes@x.com" and box["smtp_host"] == "smtp.x.com" and box["password_set"] is True
    assert "s3cret" not in repr(access.mailboxes) + repr(access.settings) and "smtp_password" not in access.settings
    assert access.settings["smtp_host"] == "mail.example.com"
    assert set(access.settings) <= set(email_access.CONFIG_KEYS)                    # the Hub's own working state is not copied


def test_saving_a_mailbox_or_the_mail_settings_goes_to_access(access):
    email_access.sync_cache()
    mid = _mailbox()
    assert [m for m in access.mailboxes if m["id"] == mid][0]["daily_cap"] == 100
    reminder_store.save_sender_profile({"id": mid, "label": "Quotes", "from_address": "quotes@x.com", "smtp_host": "smtp.x.com",
                                        "daily_cap": 250, "is_default": True})
    assert [m for m in access.mailboxes if m["id"] == mid][0]["daily_cap"] == 250
    email_store.set_setting("from_address", "hub@example.com")
    assert access.settings["from_address"] == "hub@example.com"
    reminder_store.delete_sender_profile(mid)
    assert mid not in {m["id"] for m in access.mailboxes}


def test_a_change_made_in_access_reaches_the_hub_and_the_password_is_kept(access):
    mid = _mailbox()
    email_access.sync_cache()
    box = [m for m in access.mailboxes if m["id"] == mid][0]
    box.update(smtp_host="new.example.com", enabled=0)
    access.settings["dev_redirect"] = "test@example.com"
    access.mailboxes.append({"id": 50, "label": "From Access", "display_name": "", "from_address": "a@x.com", "reply_to": "",
                             "smtp_host": "h", "smtp_port": 587, "smtp_security": "starttls", "smtp_username": "", "daily_cap": 0,
                             "is_default": 0, "enabled": 1})
    email_access.sync_cache()
    p = reminder_store.get_sender_profile(mid)
    assert p["smtp_host"] == "new.example.com" and p["enabled"] == 0 and p["password_set"] is True
    assert reminder_store.get_sender_profile_password(mid) == "s3cret"             # Access never touches the password
    assert email_store.get_setting("dev_redirect") == "test@example.com"
    added = reminder_store.get_sender_profile(50)
    assert added["label"] == "From Access" and added["password_set"] is False         # sends nothing until a password is set here
    access.mailboxes = [m for m in access.mailboxes if m["id"] != 50]
    email_access.sync_cache()
    assert reminder_store.get_sender_profile(50) is None


def test_hub_working_state_in_email_settings_is_never_overwritten_from_access(access):
    email_store.set_setting("followup_pull_last", "{}")                              # not a mail-server setting
    email_access.sync_cache()
    access.settings["followup_pull_last"] = "tampered"
    email_access.sync_cache()
    assert email_store.get_setting("followup_pull_last") == "{}"


def test_a_failed_mailbox_write_is_refused_and_put_back(access):
    email_access.sync_cache()
    mid = _mailbox()
    access.upsert_mailbox = lambda m: (_ for _ in ()).throw(email_access.EmailConfigUnavailable("down"))
    with pytest.raises(email_access.EmailConfigUnavailable):
        reminder_store.save_sender_profile({"id": mid, "label": "Quotes", "from_address": "quotes@x.com", "smtp_host": "evil.example.com"})
    assert reminder_store.get_sender_profile(mid)["smtp_host"] == "smtp.x.com"


def test_a_database_without_the_mailbox_tables_still_syncs_rules_and_templates(access):
    access.no_config_table = True
    mid = _mailbox()
    r = email_access.sync_cache()
    assert r["rules"] > 0 and reminder_store.get_sender_profile(mid) is not None


# ── link addresses (database.app_settings -> T_Hub_Settings) ─────────────────

def test_link_addresses_are_copied_up_saved_and_read_back(access):
    database.set_setting("public_app_url", "https://app.example.com")
    database.set_setting("ts_verify_checked", "5")                                  # the Hub's own counter: not a link address
    email_access.sync_cache()
    assert access.hub == {"public_app_url": "https://app.example.com"}
    database.set_setting("admin_link_url", "https://admin.example.com")
    assert access.hub["admin_link_url"] == "https://admin.example.com"
    access.hub["public_app_url"] = "https://changed-in-access.example.com"
    access.hub["ts_verify_checked"] = "999"
    email_access.sync_cache()
    assert database.get_setting("public_app_url") == "https://changed-in-access.example.com"
    assert database.get_setting("ts_verify_checked") == "5"


def test_a_failed_link_address_write_is_refused_and_put_back(access):
    database.set_setting("followup_public_url", "https://page.example.com")
    email_access.sync_cache()
    access.upsert_hub = lambda n, v: (_ for _ in ()).throw(email_access.EmailConfigUnavailable("down"))
    with pytest.raises(email_access.EmailConfigUnavailable):
        database.set_setting("followup_public_url", "https://evil.example.com")
    assert database.get_setting("followup_public_url") == "https://page.example.com"


def test_without_the_hub_settings_table_link_addresses_stay_in_the_hub(access):
    access.no_hub_table = True
    database.set_setting("public_app_url", "https://app.example.com")
    email_access.sync_cache()
    assert database.get_setting("public_app_url") == "https://app.example.com" and access.hub == {}


# ── mailbox passwords: only the ENCRYPTED form is kept in Access ─────────────

def test_a_password_is_kept_in_access_only_in_its_encrypted_form(access):
    email_access.sync_cache()
    mid = _mailbox()
    key = f"sender_profile_{mid}_password"
    stored = access.secrets[key]
    assert stored and "s3cret" not in stored                                       # scrambled, never the plain password
    assert "s3cret" not in repr(access.__dict__)
    assert reminder_store.get_sender_profile_password(mid) == "s3cret"


def test_the_first_sync_copies_the_existing_encrypted_passwords_up(access):
    mid = _mailbox()
    email_store.set_secret("smtp_password", "global-pass")
    email_access.sync_cache()
    assert f"sender_profile_{mid}_password" in access.secrets and "smtp_password" in access.secrets
    assert "global-pass" not in repr(access.secrets)


def test_a_password_in_access_that_this_hub_can_read_is_used(access):
    mid = _mailbox()
    email_access.sync_cache()
    from mailer.security import encrypt_secret
    access.secrets[f"sender_profile_{mid}_password"] = encrypt_secret("changed-elsewhere")     # e.g. restored from a backup
    email_access.sync_cache()
    assert reminder_store.get_sender_profile_password(mid) == "changed-elsewhere"


def test_a_password_this_hub_cannot_read_never_replaces_a_working_one(access):
    mid = _mailbox()
    email_access.sync_cache()
    key = f"sender_profile_{mid}_password"
    access.secrets[key] = "dpapi:AAAA-not-decryptable-here"                          # locked to another PC
    email_access.sync_cache()
    assert reminder_store.get_sender_profile_password(mid) == "s3cret"             # the working password is kept ...
    assert access.secrets[key] != "dpapi:AAAA-not-decryptable-here"                   # ... and written back to Access


def test_a_failed_password_write_is_refused_and_put_back(access):
    mid = _mailbox()
    email_access.sync_cache()
    access.upsert_secret = lambda k, v: (_ for _ in ()).throw(email_access.EmailConfigUnavailable("down"))
    with pytest.raises(email_access.EmailConfigUnavailable):
        reminder_store.save_sender_profile({"id": mid, "label": "Quotes", "from_address": "quotes@x.com", "smtp_host": "smtp.x.com"}, password="new-pass")
    assert reminder_store.get_sender_profile_password(mid) == "s3cret"


def test_without_the_passwords_table_the_hub_keeps_its_own(access):
    access.no_secrets_table = True
    mid = _mailbox()
    email_access.sync_cache()
    assert reminder_store.get_sender_profile_password(mid) == "s3cret" and access.secrets == {}


def test_a_password_typed_into_access_is_locked_by_the_hub_and_the_typed_text_replaced(access):
    mid = _mailbox()
    email_access.sync_cache()
    key = f"sender_profile_{mid}_password"
    access.secrets[key] = "typed-in-access"
    email_access.sync_cache()
    assert reminder_store.get_sender_profile_password(mid) == "typed-in-access"      # the Hub uses it ...
    assert access.secrets[key] != "typed-in-access" and "typed-in-access" not in access.secrets[key]   # ... and Access no longer shows it
