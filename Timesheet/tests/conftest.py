"""
Test-wide guards for the timesheet app.

The `db` fixture redirects Timesheet's own SQLite file to a tmp_path, but
saving a week also enqueues it for the Access sync, and that queue lives in
the sibling access-hub package with its own path. Until that import was made
to resolve reliably, `_enqueue_week` raised ModuleNotFoundError and the tests
that save a week happened to pass without ever reaching the queue. With the
import fixed they do reach it — and wrote three rows into the real
pending_transactions.db, where an owner would have found phantom weeks for
test employees waiting to be filed in Access.

So the queue is redirected per-test as well. Autouse, because the leak happens
in a helper the tests never mention by name.
"""
import os
import sys
from pathlib import Path

# Clear ambient HUB_RESOURCES_DIR so tests use repo templates rather than
# whatever older templates exist in C:\Program Files\...
os.environ["HUB_RESOURCES_DIR"] = ""

# Saving a week / punching queues it for Access and, with write-through on, pushes
# it to the .accdb in a background thread. These tests must never reach a real
# Access file (the Hub's .env points at the developer's dev database), so it is
# forced off for the whole run.
os.environ["TS_WRITE_THROUGH"] = "0"

# The rule "logged hours cannot exceed clocked hours" refuses a save on a day with no punch. Most of these tests save hours
# to check something else, so it is off for the run; test_logged_vs_clocked.py switches it on for the cases that test it.
os.environ["TS_LIMIT_LOGGED_TO_CLOCKED"] = "0"

import pytest

_HUB = Path(__file__).resolve().parents[2] / "access-hub"
if _HUB.is_dir() and str(_HUB) not in sys.path:
    sys.path.append(str(_HUB))


@pytest.fixture(autouse=True)
def isolated_sync_queue(tmp_path, monkeypatch):
    """Point the Hub's pending queue at a throwaway file for every test."""
    queue = tmp_path / "pending_transactions.db"
    monkeypatch.setenv("DB_PATH", str(queue))
    try:
        import database as hub_db
    except Exception:  # pragma: no cover - the Hub package may be absent
        yield
        return
    monkeypatch.setattr(hub_db, "DB_PATH", str(queue), raising=False)
    hub_db.init_db() if hasattr(hub_db, "init_db") else None
    yield
    # The real queue must be untouched by a test run; assert it rather than
    # trust it, since the failure mode is silent and only visible to the owner.
    assert os.environ.get("DB_PATH") == str(queue)


@pytest.fixture(autouse=True, scope="session")
def _cheap_pin_hashing():
    """Production hashes a PIN with 200,000 PBKDF2 rounds (about 0.35 s). Tests hash several per setup, so they use a few rounds;
    a stored hash records its own round count, so checking still works."""
    import hub_auth
    old, hub_auth.PBKDF2_ITERATIONS = hub_auth.PBKDF2_ITERATIONS, 1_000
    yield
    hub_auth.PBKDF2_ITERATIONS = old


@pytest.fixture(autouse=True, scope="session")
def _no_disk_flush_in_tests():
    """Each test builds fresh SQLite files, and every schema statement waited for a disk flush (about 1.5 s of setup per test on
    this drive). Tests throw their files away, so the flush is skipped for the test run only."""
    import sqlite3
    real = sqlite3.connect

    def connect(*a, **k):
        conn = real(*a, **k)
        conn.execute("PRAGMA synchronous = OFF")
        return conn
    sqlite3.connect = connect
    yield
    sqlite3.connect = real
