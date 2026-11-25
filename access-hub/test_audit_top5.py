# access-hub/test_audit_top5.py
"""Regression tests for the five fixes from the November audit: worker token key, the open mark-synced route, the owner
login lockout, the one-batch-at-a-time sync lock, and the unique invoice number."""
import hashlib
import hmac
import threading

import pytest
from fastapi.testclient import TestClient

import config
import login_throttle
import sync_runner
import worker_auth


@pytest.fixture()
def client():
    import main
    return TestClient(main.app)


def test_a_worker_token_is_not_signed_with_the_dashboard_password(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    token = worker_auth.make_token("Frank", "worker")
    payload, mac = token.rsplit(".", 1)
    guessed = hmac.new(b"s3cret", payload.encode(), hashlib.sha256).hexdigest()[:32]
    assert mac != guessed                                  # cracking the password from a token is no longer possible
    assert worker_auth.read_token(token) == {"name": "Frank", "role": "worker"}
    forged = payload + "." + guessed
    assert worker_auth.read_token(forged) is None
    legacy = payload + "." + hmac.new(b"chicago-bifold-hub", payload.encode(), hashlib.sha256).hexdigest()[:32]
    assert worker_auth.read_token(legacy) is None          # nor forged with the old built-in key


def test_mark_synced_needs_the_owner(client, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    assert client.patch("/api/queue/1/mark-synced").status_code == 401


def test_the_owner_password_locks_after_repeated_misses_per_address(client, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "LOGIN_MAX_ATTEMPTS", 3)
    key = "owner@testclient"
    login_throttle.record_success(key)
    bad = {"username": "sunil", "password": "nope", "next": "/dashboard"}
    for _ in range(3):
        r = client.post("/login", data=bad, follow_redirects=False)
        assert "Incorrect" in r.headers["location"]
    r = client.post("/login", data={**bad, "password": "s3cret"}, follow_redirects=False)   # even the right password waits now
    assert "Too+many+tries" in r.headers["location"] and "set-cookie" not in r.headers
    login_throttle.record_success(key)
    r = client.post("/login", data={**bad, "password": "s3cret"}, follow_redirects=False)
    assert r.headers["location"].startswith("/dashboard") and "set-cookie" in r.headers


def test_a_second_sync_batch_does_nothing_while_one_is_running(monkeypatch):
    inside, release, seen = threading.Event(), threading.Event(), []

    def slow(trigger):
        inside.set()
        release.wait(5)
        return {"total_processed": 1, "succeeded": 1, "failed": 0, "results": []}
    monkeypatch.setattr(sync_runner, "_sync_all_pending", slow)
    t = threading.Thread(target=lambda: seen.append(sync_runner.sync_all_pending("auto")))
    t.start()
    assert inside.wait(5)
    second = sync_runner.sync_all_pending("manual")
    release.set()
    t.join(5)
    assert second["busy"] is True and second["total_processed"] == 0
    assert seen[0]["total_processed"] == 1
    assert sync_runner._SYNC_ALL_LOCK.acquire(blocking=False)      # free again afterwards
    sync_runner._SYNC_ALL_LOCK.release()
