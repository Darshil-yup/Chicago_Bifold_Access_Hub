"""The links in admin emails have an office (Wi-Fi) address and a Tailscale (away) address, and one switch between them.
The worker app address is separate and does not change: workers use the app in the office."""
import pytest
from fastapi.testclient import TestClient

import database
import email_access
import main

client = TestClient(main.app)
LOCAL, TAIL = "http://192.168.1.12:8000", "http://100.91.176.66:8000"
KEYS = ("admin_url_local", "admin_url_tailscale", "admin_url_mode", "admin_link_url", "public_app_url")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(email_access, "push_hub_setting", lambda *a, **k: None)         # no Access in this test
    saved = {k: database.get_setting(k) for k in KEYS}
    for k in KEYS:
        database._write_setting(k, "")
    yield
    for k, v in saved.items():
        database._write_setting(k, v or "")


def test_the_two_addresses_are_kept_and_the_switch_picks_the_one_emails_use():
    r = client.put("/api/settings/admin-urls", json={"local": LOCAL, "tailscale": TAIL, "mode": "local"})
    assert r.status_code == 200 and r.json() == {"local": LOCAL, "tailscale": TAIL, "mode": "local", "active": LOCAL}
    assert database.get_setting("admin_link_url") == LOCAL                      # what the links in emails use
    r = client.put("/api/settings/admin-urls", json={"mode": "tailscale"})
    assert r.json()["active"] == TAIL and database.get_setting("admin_link_url") == TAIL
    again = client.put("/api/settings/admin-urls", json={"mode": "local"})
    assert again.json()["active"] == LOCAL and again.json()["tailscale"] == TAIL            # the other address is not lost


def test_the_worker_app_address_is_not_touched_by_the_switch():
    database._write_setting("public_app_url", LOCAL)
    client.put("/api/settings/admin-urls", json={"local": LOCAL, "tailscale": TAIL, "mode": "tailscale"})
    assert database.get_setting("public_app_url") == LOCAL


def test_email_links_follow_the_switch():
    from mailer.notify import email_base_url
    database._write_setting("public_app_url", LOCAL)
    client.put("/api/settings/admin-urls", json={"local": "", "tailscale": TAIL, "mode": "tailscale"})
    assert email_base_url() == TAIL
    client.put("/api/settings/admin-urls", json={"mode": "local"})                 # no office address: the worker app address is used
    assert email_base_url() == LOCAL


def test_switching_to_tailscale_without_an_address_is_refused():
    client.put("/api/settings/admin-urls", json={"local": LOCAL})
    r = client.put("/api/settings/admin-urls", json={"mode": "tailscale"})
    assert r.status_code == 422 and "Tailscale" in r.json()["detail"]


def test_localhost_and_junk_are_refused():
    assert client.put("/api/settings/admin-urls", json={"local": "http://localhost:8000"}).status_code == 422
    assert client.put("/api/settings/admin-urls", json={"tailscale": "100.1.2.3"}).status_code == 422
    assert client.put("/api/settings/admin-urls", json={"mode": "satellite"}).status_code == 422


def test_an_existing_admin_link_address_becomes_the_tailscale_one():
    database._write_setting("admin_link_url", TAIL)
    got = client.get("/api/settings/admin-urls").json()
    assert got == {"local": "", "tailscale": TAIL, "mode": "tailscale", "active": TAIL}


def test_with_nothing_set_the_links_use_the_worker_app_address():
    got = client.get("/api/settings/admin-urls").json()
    assert got == {"local": "", "tailscale": "", "mode": "local", "active": ""}


def test_a_trailing_slash_is_dropped():
    r = client.put("/api/settings/admin-urls", json={"local": LOCAL + "/", "tailscale": TAIL + "/", "mode": "tailscale"})
    assert r.json()["local"] == LOCAL and r.json()["tailscale"] == TAIL


def test_the_new_settings_are_kept_in_access_like_the_other_link_addresses():
    assert {"admin_url_local", "admin_url_tailscale", "admin_url_mode"} <= set(email_access.HUB_KEYS)
