"""Hermetic tests for the home-screen today-count endpoints."""
import json
from datetime import datetime, time, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from database import get_db_connection, init_db
from main import app
from stats_routes import COUNTABLE_TYPES, count_today

client = TestClient(app)


def _insert(ttype: str, when: datetime, status: str = "synced") -> None:
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO pending_transactions "
                "(transaction_type, payload, employee_name, created_at, synced, status) "
                "VALUES (?,?,?,?,?,?)",
                (ttype, json.dumps({}), "Tester", when.isoformat(),
                 1 if status == "synced" else 0, status),
            )
    finally:
        conn.close()


def _local_now() -> datetime:
    """Middle of the current local day, as an aware instant."""
    return datetime.combine(datetime.now().date(), time(12, 0)).astimezone()


@pytest.fixture(autouse=True)
def _clean():
    init_db()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute("DELETE FROM pending_transactions")
    finally:
        conn.close()
    yield


def test_zero_when_nothing_submitted():
    assert client.get("/api/mto/today-count").json() == {"count": 0}


@pytest.mark.parametrize("ttype", COUNTABLE_TYPES)
def test_counts_today_per_type(ttype):
    _insert(ttype, _local_now())
    _insert(ttype, _local_now())
    assert client.get(f"/api/{ttype}/today-count").json() == {"count": 2}
    # and does not bleed into the other tiles
    for other in COUNTABLE_TYPES:
        if other != ttype:
            assert client.get(f"/api/{other}/today-count").json() == {"count": 0}


def test_yesterday_is_not_counted():
    _insert("mto", _local_now() - timedelta(days=1))
    assert count_today("mto") == 0


def test_tomorrow_is_not_counted():
    _insert("mto", _local_now() + timedelta(days=1))
    assert count_today("mto") == 0


def test_unsynced_work_still_counts():
    """A row that has not reached Access yet is still work done today."""
    _insert("mto", _local_now(), status="pending")
    _insert("mto", _local_now(), status="needs_review")
    assert count_today("mto") == 2


def test_discarded_is_excluded():
    _insert("mto", _local_now(), status="discarded")
    assert count_today("mto") == 0


def test_unknown_type_404s_rather_than_reporting_zero():
    """A typo must not look like 'no activity today'."""
    r = client.get("/api/nonsense/today-count")
    assert r.status_code == 404


# ── the timezone boundary this endpoint exists to get right ───────────────
def test_late_local_evening_counts_as_today_not_tomorrow():
    """
    A 7pm submission in a negative-offset zone is already 'tomorrow' in UTC.
    Counting on the UTC date would move it to the next day's tile.
    """
    local_evening = datetime.combine(datetime.now().date(), time(19, 0)).astimezone()
    _insert("mto", local_evening)
    assert count_today("mto", now=datetime.now()) == 1


def test_early_local_morning_counts_as_today():
    local_morning = datetime.combine(datetime.now().date(), time(0, 30)).astimezone()
    _insert("mto", local_morning)
    assert count_today("mto", now=datetime.now()) == 1


def test_just_before_local_midnight_yesterday_is_excluded():
    yesterday = datetime.now().date() - timedelta(days=1)
    just_before = datetime.combine(yesterday, time(23, 59)).astimezone()
    _insert("mto", just_before)
    assert count_today("mto", now=datetime.now()) == 0


def test_handles_sqlite_space_separated_timestamps():
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO pending_transactions "
                "(transaction_type, payload, employee_name, created_at, synced, status) "
                "VALUES ('mto','{}','T',?,1,'synced')",
                (_local_now().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),),
            )
    finally:
        conn.close()
    assert count_today("mto") == 1


def test_unparseable_timestamp_is_skipped_not_counted():
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO pending_transactions "
                "(transaction_type, payload, employee_name, created_at, synced, status) "
                "VALUES ('mto','{}','T','garbage',1,'synced')"
            )
    finally:
        conn.close()
    assert count_today("mto") == 0


def test_does_not_shadow_the_existing_inventory_routes():
    """/api/{type}/today-count must not swallow /api/inventory/dates.

    Asserted by dispatching real requests rather than by reading app.routes:
    since FastAPI 0.116 include_router keeps a nested `_IncludedRouter` instead
    of flattening every sub-route into app.routes, so the old path-set check
    passed vacuously on older versions and failed for the wrong reason on new
    ones. Both endpoints answering distinctly is the property that matters.
    """
    dates = client.get("/api/inventory/dates")
    assert dates.status_code == 200, "/api/inventory/dates was shadowed"
    assert isinstance(dates.json(), list)

    counted = client.get("/api/inventory/today-count")
    assert counted.status_code == 200 and "count" in counted.json()
