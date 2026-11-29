"""
The timesheet job list follows Access's Q_JobList; nothing in the Hub adds jobs by hand.
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

import dashboard_auth
import job_sync
from main import app
from mirror import refresh
from mirror.store import MirrorStore
from Timesheet import db as tdb

client = TestClient(app)


def _row(customer, job, priority=1, status="Relased for Fabrication"):
    return (priority, customer, job, status)


@pytest.fixture(autouse=True)
def _jobs():
    tdb.init_db()
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM entries")
            conn.execute("DELETE FROM jobs")
            conn.execute("DELETE FROM service_items")
            for typ in ("FAB", "ADM", "OVHD", "PTO"):
                conn.execute("INSERT INTO service_items (type, item, position) VALUES (?, 'Work', 0)", (typ,))
            for sq, (cust, name, typ) in enumerate([
                ("Jim N Nicks Bar B Q", "Fayetville-NC", "FAB"),
                ("Strong Group Inc", "Velocity Sim Racing Lounge", "FAB"),
                ("Steel City Glass", "High Point NC", "FAB"),                # dropped from Access
                ("D&M Fabrications, Inc.", "Overhead", "OVHD"),
            ], start=1):
                conn.execute(
                    "INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (?,?,?,?,?,1)",
                    (sq, cust, name, f"{cust}: {name}", typ))
    finally:
        conn.close()


def _jobs_now():
    conn = tdb.get_connection()
    try:
        return {r["job_name"]: dict(r) for r in conn.execute("SELECT * FROM jobs")}
    finally:
        conn.close()


def _workers_see():
    return {j["job_name"] for j in client.get("/api/timesheet/reference").json()["jobs"]}


def test_a_new_project_in_access_reaches_the_workers():
    assert "The Rustic Grandscape" not in _workers_see()

    result = job_sync.apply_access_jobs([
        _row("Jim N Nicks Bar B Q", "Fayetville-NC"),
        _row("Strong Group Inc", "Velocity Sim Racing Lounge"),
        _row("D&M Fabrications, Inc.", "Overhead", status="Relased for Documentation"),
        _row("Super M Glass and Aluminum", "The Rustic Grandscape"),
    ])

    assert result["added"] == 1
    assert "The Rustic Grandscape" in _workers_see()
    new = _jobs_now()["The Rustic Grandscape"]
    assert (new["customer"], new["type"], new["active"]) == ("Super M Glass and Aluminum", "FAB", 1)
    assert new["customer_job"] == "Super M Glass and Aluminum: The Rustic Grandscape"


def test_a_job_access_has_dropped_is_switched_off_but_its_hours_stay():
    conn = tdb.get_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO entries (id, employee, job, service_item, week_start, week_no, year, created_at, updated_at) "
                "VALUES ('T1', 'Nobody', 'High Point NC', 'Work', '2026-10-04', 41, 2026, 'x', 'x')")
    finally:
        conn.close()

    result = job_sync.apply_access_jobs([_row("Strong Group Inc", "Velocity Sim Racing Lounge")])

    assert result["retired"] == 3  # Fayetville-NC, High Point NC, Overhead are no longer in Access
    assert _jobs_now()["High Point NC"]["active"] == 0
    assert "High Point NC" not in _workers_see()
    check = tdb.get_connection()
    try:
        assert check.execute("SELECT COUNT(*) FROM entries WHERE job = 'High Point NC'").fetchone()[0] == 1
    finally:
        check.close()


def test_a_job_that_comes_back_is_switched_on_again():
    job_sync.apply_access_jobs([_row("Strong Group Inc", "Velocity Sim Racing Lounge")])
    assert "Fayetville-NC" not in _workers_see()

    result = job_sync.apply_access_jobs([_row("Strong Group Inc", "Velocity Sim Racing Lounge"),
                                         _row("Jim N Nicks Bar B Q", "Fayetville-NC")])

    assert result["reactivated"] == 1 and result["added"] == 0
    assert "Fayetville-NC" in _workers_see()


def test_an_empty_answer_from_access_never_wipes_the_list():
    before = _workers_see()
    result = job_sync.apply_access_jobs([])
    assert result["skipped"]
    assert _workers_see() == before


def test_shop_buckets_get_the_right_job_type_and_existing_types_are_kept():
    job_sync.apply_access_jobs([
        _row("D&M Fabrications, Inc.", "Administrative", status="Relased for Documentation"),
        _row("D&M Fabrications, Inc.", "Time Off", status="Relased for Documentation"),
        _row("D&M Fabrications, Inc.", "Overhead", status="Relased for Documentation"),
        _row("Strong Group Inc", "Velocity Sim Racing Lounge"),
    ])
    jobs = _jobs_now()
    assert jobs["Administrative"]["type"] == "ADM"
    assert jobs["Time Off"]["type"] == "PTO"
    assert jobs["Overhead"]["type"] == "OVHD"
    assert jobs["Velocity Sim Racing Lounge"]["type"] == "FAB"


def test_the_same_job_listed_twice_is_one_job_and_a_second_sync_changes_nothing():
    rows = [_row("Jim N Nicks Bar B Q", "Holly Springs NC", 8), _row("Jim N Nicks Bar B Q", "Holly Springs NC", 12)]
    first = job_sync.apply_access_jobs(rows)
    again = job_sync.apply_access_jobs(rows)
    assert first["added"] == 1
    assert (again["added"], again["reactivated"]) == (0, 0)
    assert sum(1 for n in _jobs_now() if n == "Holly Springs NC") == 1


def test_the_customer_shown_follows_access():
    job_sync.apply_access_jobs([_row("Strong Group", "Velocity Sim Racing Lounge")])
    assert _jobs_now()["Velocity Sim Racing Lounge"]["customer_job"] == "Strong Group: Velocity Sim Racing Lounge"


def test_hours_can_be_saved_to_a_new_job_straight_after_the_sync():
    from datetime import date
    from Timesheet import timesheets

    row = {"id": "NEW1", "job": "The Rustic Grandscape", "service_item": "Work"}
    conn = tdb.get_connection()
    try:
        assert "Unknown job" in timesheets._catalogue_problems(conn, [row], "Nobody", date(2026, 10, 4))[0]
    finally:
        conn.close()

    job_sync.apply_access_jobs([_row("Super M Glass and Aluminum", "The Rustic Grandscape")])

    conn = tdb.get_connection()
    try:
        assert timesheets._catalogue_problems(conn, [row], "Nobody", date(2026, 10, 4)) == {}
    finally:
        conn.close()


# ── the mirror refresh pulls Q_JobList from Access ──────────────────────────

class _FakeAccess:
    def __init__(self, job_rows=None, fail=False):
        self._c = sqlite3.connect(":memory:")
        self._c.execute("CREATE TABLE Q_JobList (Priority INT, Customer TEXT, \"Job Name\" TEXT, Status TEXT)")
        for r in job_rows or []:
            self._c.execute("INSERT INTO Q_JobList VALUES (?,?,?,?)", r)
        if fail:
            self._c.execute("DROP TABLE Q_JobList")

    def cursor(self):
        return self._c.cursor()

    def close(self):
        pass


def test_refresh_jobs_reads_q_joblist_from_access(tmp_path):
    store = MirrorStore(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    fake = _FakeAccess([_row("Super M Glass and Aluminum", "The Rustic Grandscape"),
                        _row("Strong Group Inc", "Velocity Sim Racing Lounge")])

    out = refresh.refresh_jobs(store, conn_factory=lambda: fake)

    assert out["added"] == 1
    assert "The Rustic Grandscape" in _workers_see()
    assert store.get_meta("jobs_synced_at")


def test_refresh_jobs_leaves_the_list_alone_when_access_has_no_job_query(tmp_path):
    store = MirrorStore(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    before = _workers_see()

    out = refresh.refresh_jobs(store, conn_factory=lambda: _FakeAccess(fail=True))

    assert out is None
    assert _workers_see() == before


# ── the dashboard only shows the list; it cannot change it ──────────────────

def test_the_jobs_view_is_read_only_and_shows_what_access_dropped(monkeypatch, tmp_path):
    import mirror.store
    store = MirrorStore(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    monkeypatch.setattr(mirror.store, "_singleton", store)
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    try:
        job_sync.apply_access_jobs([_row("Strong Group Inc", "Velocity Sim Racing Lounge")])
        store.set_meta("jobs_synced_at", "2026-10-08T14:00:00+00:00")

        data = client.get("/api/dashboard/jobs").json()
        assert data["synced_at"] == "2026-10-08T14:00:00+00:00"
        by_name = {j["job_name"]: j for j in data["jobs"]}
        assert by_name["Velocity Sim Racing Lounge"]["active"] is True
        assert by_name["High Point NC"]["active"] is False

        assert client.post("/api/dashboard/jobs", json={"customer": "A", "job_name": "B"}).status_code == 405
        assert client.patch("/api/dashboard/jobs/1", json={"active": True}).status_code == 405
    finally:
        app.dependency_overrides.clear()


def test_one_bad_read_cannot_switch_off_most_of_the_list():
    """A half-built query or wrong file must not empty the worker list: new jobs still arrive, the
    mass switch-off is skipped, and a later healthy read changes nothing it should not."""
    conn = tdb.get_connection()
    try:
        with conn:
            for n in range(8):
                conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (?,?,?,?,?,1)",
                             (50 + n, "Cust", f"Extra {n}", f"Cust: Extra {n}", "FAB"))
    finally:
        conn.close()
    active_before = sum(j["active"] for j in _jobs_now().values())     # 12 live jobs

    result = job_sync.apply_access_jobs([_row("Strong Group Inc", "Velocity Sim Racing Lounge"),
                                         _row("New Co", "A Brand New Project")])

    assert result["added"] == 1 and result["retired"] == 0 and result["retire_skipped"] == 11
    assert "A Brand New Project" in _workers_see()
    assert sum(j["active"] for j in _jobs_now().values()) == active_before + 1


class _State:
    """Stand-in for the mirror store's meta table."""
    def __init__(self):
        self.d = {}
    def get_meta(self, key, default=None):
        return self.d.get(key, default)
    def set_meta(self, key, value):
        self.d[key] = value


def _twelve_live_jobs():
    conn = tdb.get_connection()
    try:
        with conn:
            for n in range(8):
                conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (?,?,?,?,?,1)",
                             (50 + n, "Cust", f"Extra {n}", f"Cust: Extra {n}", "FAB"))
    finally:
        conn.close()


def test_a_real_big_drop_in_released_projects_goes_through_on_the_second_matching_read():
    _twelve_live_jobs()
    state = _State()
    answer = [_row("Strong Group Inc", "Velocity Sim Racing Lounge"), _row("New Co", "A Brand New Project")]

    first = job_sync.apply_access_jobs(answer, state=state)
    assert first["retired"] == 0 and first["retire_skipped"] == 11          # held back once

    second = job_sync.apply_access_jobs(answer, state=state)                  # same answer a minute later
    assert second["retired"] == 11 and "retire_skipped" not in second
    assert _workers_see() == {"Velocity Sim Racing Lounge", "A Brand New Project"}

    third = job_sync.apply_access_jobs(answer, state=state)                   # and it stays settled
    assert third["retired"] == 0 and "retire_skipped" not in third


def test_a_one_off_odd_read_never_repeats_so_it_never_switches_anything_off():
    _twelve_live_jobs()
    state = _State()
    odd = [_row("Strong Group Inc", "Velocity Sim Racing Lounge")]
    healthy = [_row("Strong Group Inc", "Velocity Sim Racing Lounge"), _row("Jim N Nicks Bar B Q", "Fayetville-NC"),
               _row("Steel City Glass", "High Point NC"), _row("D&M Fabrications, Inc.", "Overhead")] + \
              [_row("Cust", f"Extra {n}") for n in range(8)]

    assert job_sync.apply_access_jobs(odd, state=state)["retired"] == 0       # bad read: held
    assert job_sync.apply_access_jobs(healthy, state=state)["retired"] == 0   # next read is healthy: nothing to switch off
    assert job_sync.apply_access_jobs(odd, state=state)["retired"] == 0       # the odd read again is a FIRST read again
    assert len(_workers_see()) == 12


def _count_rows(name):
    conn = tdb.get_connection()
    try:
        return conn.execute("SELECT COUNT(*) FROM jobs WHERE job_name = ? AND active = 1", (name,)).fetchone()[0]
    finally:
        conn.close()


def test_a_job_listed_twice_is_listed_once_and_the_sync_switches_the_repeat_off():
    conn = tdb.get_connection()
    try:
        with conn:      # what an old workbook import left: the same job name under two rows
            conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (90, 'Jim N Nicks Bar B Q', 'Holly Springs NC', 'x', 'FAB', 1)")
            conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (91, 'Jim N Nicks Bar B Q', ' holly springs nc ', 'x', 'FAB', 1)")
    finally:
        conn.close()
    names = [j["job_name"] for j in client.get("/api/timesheet/reference").json()["jobs"]]
    assert sum(1 for n in names if n.strip().lower() == "holly springs nc") == 1          # workers see it once straight away
    result = job_sync.apply_access_jobs([_row("Jim N Nicks Bar B Q", "Holly Springs NC"), _row("Strong Group Inc", "Velocity Sim Racing Lounge"),
                                         _row("Jim N Nicks Bar B Q", "Fayetville-NC"), _row("D&M Fabrications, Inc.", "Overhead")])
    conn = tdb.get_connection()
    try:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE lower(trim(job_name)) = 'holly springs nc' AND active = 1").fetchone()[0] == 1
    finally:
        conn.close()
    assert result["retired"] >= 1
