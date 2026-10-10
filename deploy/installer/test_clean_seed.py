"""The roster that ships in the installer must carry no developer test data."""
import sqlite3
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import clean_seed  # noqa: E402


class _FakeOdbc:
    """pyodbc stand-in: returns the given Q_JobList rows (Priority, Customer, Job Name, Status)."""
    def __init__(self, rows):
        self.rows = rows

    def cursor(self):
        return self

    def execute(self, sql):
        return self

    def fetchall(self):
        return self.rows

    def close(self):
        pass


@pytest.fixture
def seed(tmp_path):
    p = tmp_path / "timesheet.db"
    c = sqlite3.connect(p)
    c.executescript("""
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE entries (id TEXT, employee TEXT, job TEXT, service_item TEXT, total REAL, week_start TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE clock_events (id INTEGER PRIMARY KEY, employee TEXT, work_date TEXT, updated_at TEXT);
        CREATE TABLE change_requests (id INTEGER PRIMARY KEY, kind TEXT);
        CREATE TABLE login_attempts (name TEXT);
        CREATE TABLE service_items (type TEXT, item TEXT, position INTEGER);
        CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, sq INTEGER, customer TEXT, job_name TEXT, customer_job TEXT, type TEXT, active INTEGER NOT NULL DEFAULT 1);
        INSERT INTO settings VALUES ('imported_at', '2026-09-22T00:55:54'), ('session_secret', 'shared-key'), ('admin_password_hash', 'keep-me');
        INSERT INTO entries VALUES
          ('old1', 'Chris', 'Kept Job',       'Work', 8, '2026-07-05', '2026-09-22T00:55:54', '2026-09-22T00:55:54'),
          ('old2', 'Chris', 'Finished Job',   'Work', 4, '2026-07-05', '2026-09-22T00:55:54', '2026-09-22T00:55:54'),
          ('dev1', 'Joyce', 'Kept Job',       'Work', 5, '2026-09-13', '2026-10-01T22:17:22', '2026-10-01T22:17:22');
        INSERT INTO clock_events (employee, work_date, updated_at) VALUES ('Chris', '2026-07-10', '2026-09-22T00:55:53'), ('Chris', '2026-10-01', '2026-10-01T22:03:13');
        INSERT INTO change_requests (kind) VALUES ('pin_reset'), ('timesheet_edit');
        INSERT INTO login_attempts VALUES ('Darshil');
        INSERT INTO service_items VALUES ('FAB', 'Work', 0), ('ADM', 'Work', 0), ('OVHD', 'Work', 0), ('PTO', 'Work', 0);
        INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES
          (1, 'A', 'Kept Job',     'A: Kept Job',     'FAB', 1),
          (2, 'A', 'Finished Job', 'A: Finished Job', 'FAB', 1),
          (3, 'Z', 'ZZ TEST Hub Project 1 (safe to delete)', 'Z: x', 'FAB', 1),
          (4, 'Z', 'Old Unused Dev Job', 'Z: y', 'FAB', 1);
    """)
    c.commit()
    c.close()
    return p


def _run(seed, monkeypatch, access_rows):
    import pyodbc
    monkeypatch.setattr(pyodbc, "connect", lambda *a, **k: _FakeOdbc(access_rows))
    return clean_seed.clean(seed, Path("unused.accdb"))


def test_dev_leftovers_are_removed_and_the_import_is_kept(seed, monkeypatch):
    r = _run(seed, monkeypatch, [(1, "A", "Kept Job", "x"), (2, "B", "Brand New", "x")])
    c = sqlite3.connect(seed)
    assert [x[0] for x in c.execute("SELECT id FROM entries ORDER BY id")] == ["old1", "old2"]     # the dev line is gone
    assert c.execute("SELECT COUNT(*) FROM clock_events").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM change_requests").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM login_attempts").fetchone()[0] == 0
    keys = {x[0] for x in c.execute("SELECT key FROM settings")}
    assert keys == {"imported_at", "admin_password_hash"}                                            # no shared signing key
    assert r["signing_key_removed"] == 1


def test_job_list_matches_access_and_history_keeps_its_job(seed, monkeypatch):
    r = _run(seed, monkeypatch, [(1, "A", "Kept Job", "x"), (2, "B", "Brand New", "x")])
    c = sqlite3.connect(seed)
    active = {x[0] for x in c.execute("SELECT job_name FROM jobs WHERE active = 1")}
    assert active == {"Kept Job", "Brand New"} and sorted(r["active_jobs"]) == sorted(active)
    names = {x[0] for x in c.execute("SELECT job_name FROM jobs")}
    assert "ZZ TEST Hub Project 1 (safe to delete)" not in names and "Old Unused Dev Job" not in names   # deleted: no hours on them
    assert "Finished Job" in names                                                                        # kept, switched off: hours exist
    assert c.execute("SELECT active FROM jobs WHERE job_name = 'Finished Job'").fetchone()[0] == 0


def test_a_large_switch_off_is_applied_here_because_building_the_seed_is_the_second_read(seed, monkeypatch):
    c = sqlite3.connect(seed)
    with c:
        for n in range(8):
            c.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (?, 'Z', ?, 'Z', 'FAB', 1)", (10 + n, f"Stale {n}"))
    c.close()
    r = _run(seed, monkeypatch, [(1, "A", "Kept Job", "x")])
    assert r["active_jobs"] == ["Kept Job"]
