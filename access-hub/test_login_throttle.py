"""Hermetic tests for the mobile-app login lockout."""
from datetime import datetime, timedelta, timezone

import pytest

import config
import login_throttle
from database import get_db_connection, init_db
from login_throttle import lock_state, record_failure, record_success

NOW = datetime(2026, 9, 5, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    init_db()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM login_attempts")
    finally:
        conn.close()
    monkeypatch.setattr(config, "LOGIN_MAX_ATTEMPTS", 3)
    monkeypatch.setattr(config, "LOGIN_LOCKOUT_MINUTES", 15)
    yield


def test_unknown_user_is_not_locked():
    assert lock_state("nobody") == {"locked": False, "seconds_remaining": 0, "failures": 0}


def test_locks_after_max_attempts():
    assert record_failure("Brian", now=NOW)["locked"] is False
    assert record_failure("Brian", now=NOW)["locked"] is False
    third = record_failure("Brian", now=NOW)
    assert third["locked"] is True and third["attempts_remaining"] == 0
    assert lock_state("Brian", now=NOW)["locked"] is True


def test_reports_remaining_attempts():
    assert record_failure("Brian", now=NOW)["attempts_remaining"] == 2
    assert record_failure("Brian", now=NOW)["attempts_remaining"] == 1


def test_success_clears_the_counter():
    record_failure("Brian", now=NOW)
    record_failure("Brian", now=NOW)
    record_success("Brian")
    assert lock_state("Brian", now=NOW)["failures"] == 0
    # and the next failure starts from scratch
    assert record_failure("Brian", now=NOW)["attempts_remaining"] == 2


def test_lockout_expires():
    for _ in range(3):
        record_failure("Brian", now=NOW)
    assert lock_state("Brian", now=NOW)["locked"] is True
    later = NOW + timedelta(minutes=16)
    assert lock_state("Brian", now=later)["locked"] is False


def test_lapsed_lockout_resets_the_count():
    """After a lockout expires the user gets a full budget, not one more try."""
    for _ in range(3):
        record_failure("Brian", now=NOW)
    later = NOW + timedelta(minutes=16)
    again = record_failure("Brian", now=later)
    assert again["locked"] is False
    assert again["failures"] == 1 and again["attempts_remaining"] == 2


def test_seconds_remaining_counts_down():
    for _ in range(3):
        record_failure("Brian", now=NOW)
    st = lock_state("Brian", now=NOW + timedelta(minutes=5))
    assert 590 <= st["seconds_remaining"] <= 600


# ── the bypass that matters ───────────────────────────────────────────────
@pytest.mark.parametrize("variant", ["brian", "BRIAN", "  Brian  "])
def test_case_and_whitespace_cannot_sidestep_the_lockout(variant):
    for _ in range(3):
        record_failure("Brian", now=NOW)
    assert lock_state(variant, now=NOW)["locked"] is True


def test_lockouts_are_per_user():
    for _ in range(3):
        record_failure("Brian", now=NOW)
    assert lock_state("Darshil", now=NOW)["locked"] is False


def test_counter_survives_a_new_connection():
    """Lockout state is in SQLite, not process memory -- must outlive a restart."""
    for _ in range(3):
        record_failure("Brian", now=NOW)
    import importlib
    importlib.reload(login_throttle)
    assert login_throttle.lock_state("Brian", now=NOW)["locked"] is True


def test_unparseable_locked_until_fails_open_not_stuck():
    record_failure("Brian", now=NOW)
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("UPDATE login_attempts SET locked_until='garbage'")
    finally:
        conn.close()
    # a corrupt timestamp must not permanently lock someone out
    assert lock_state("Brian", now=NOW)["locked"] is False
