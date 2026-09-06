"""
The background daemons must survive anything Access throws at them.

Regression cover for a production-down bug found by pulling the database file
out from under a running Hub: access_bridge_test.get_connection() called
sys.exit(1) when the .accdb was unreachable. sys.exit raises SystemExit, a
BaseException, so `except Exception` in the auto-sync and mirror-refresh loops
did not catch it and the threads died outright.

Observed consequence: one blip of the Z: share stopped all syncing permanently,
the queue grew with nothing draining it, a manual POST /api/sync-all still
worked (proving the database was fine), and /health kept reporting
`auto_sync.enabled: true` because that came from the settings row rather than
from the thread.
"""
import threading
import time

import pytest
from fastapi.testclient import TestClient

import access_bridge_test
import main
from access_bridge_test import AccessUnavailable
from main import app

client = TestClient(app)


# ── the root cause ────────────────────────────────────────────────────────
def test_missing_database_raises_instead_of_exiting(monkeypatch, tmp_path):
    monkeypatch.setenv("ACCESS_DB_PATH", str(tmp_path / "nope.accdb"))
    with pytest.raises(AccessUnavailable):
        access_bridge_test.get_connection()


def test_unset_path_raises_instead_of_exiting(monkeypatch):
    monkeypatch.delenv("ACCESS_DB_PATH", raising=False)
    with pytest.raises(AccessUnavailable):
        access_bridge_test.get_connection()


def test_access_unavailable_is_a_normal_exception():
    """`except Exception` must catch it — that is the whole point of the fix."""
    assert issubclass(AccessUnavailable, Exception)
    try:
        raise AccessUnavailable("share down")
    except Exception:
        pass
    else:
        pytest.fail("AccessUnavailable escaped `except Exception`")


def test_no_sys_exit_left_in_the_connection_path():
    """
    A sys.exit anywhere reachable from a request or a daemon tick reintroduces
    the bug. The CLI entrypoint at the bottom of the module may still use one.
    """
    import inspect
    for fn in (access_bridge_test.get_connection, access_bridge_test.check_environment):
        assert "sys.exit" not in inspect.getsource(fn), f"{fn.__name__} still calls sys.exit"


# ── defence in depth: the loops themselves ────────────────────────────────
@pytest.mark.parametrize("loop_name", ["_auto_sync_loop", "_mirror_refresh_loop"])
def test_loops_catch_baseexception(loop_name):
    import inspect
    src = inspect.getsource(getattr(main, loop_name))
    assert "except BaseException" in src, (
        f"{loop_name} catches only Exception; a SystemExit from any helper would "
        "kill the thread silently"
    )


def test_auto_sync_loop_survives_a_systemexit_from_the_sync_call(monkeypatch):
    """
    Drive the real loop: make the first tick raise SystemExit exactly the way
    the old get_connection() did, and prove the thread keeps ticking.
    """
    calls = []

    def exploding_sync(trigger=None):
        calls.append(trigger)
        if len(calls) == 1:
            raise SystemExit(1)          # what sys.exit(1) actually raises
        return {"total_processed": 0, "succeeded": 0, "failed": 0}

    monkeypatch.setattr(main, "sync_all_pending", exploding_sync)
    monkeypatch.setattr(main, "get_auto_sync_settings", lambda: (True, 1))

    t = threading.Thread(target=main._auto_sync_loop, daemon=True)
    t.start()

    deadline = time.time() + 12
    while time.time() < deadline and len(calls) < 2:
        time.sleep(0.2)

    assert len(calls) >= 2, (
        f"loop stopped after {len(calls)} tick(s) — SystemExit killed the thread"
    )
    assert t.is_alive()


# ── observability: a dead worker must be visible ──────────────────────────
def test_health_reports_worker_liveness():
    body = client.get("/health").json()
    assert "workers" in body
    assert set(body["workers"]) == {"auto_sync", "mirror_refresh"}
    assert "worker_alive" in body["auto_sync"]


def test_health_is_degraded_when_sync_is_on_but_the_worker_is_dead(monkeypatch):
    """The exact state the outage produced: enabled, but nothing running."""
    monkeypatch.setattr(main, "get_auto_sync_settings", lambda: (True, 15))
    monkeypatch.setattr(main, "_autosync_thread", None)  # never started / died

    body = client.get("/health").json()
    assert body["auto_sync"]["enabled"] is True
    assert body["auto_sync"]["worker_alive"] is False
    assert body["status"] == "degraded", "a dead sync worker must not report healthy"


def test_health_is_not_degraded_when_auto_sync_is_deliberately_off(monkeypatch):
    """Turning it off on purpose is not a fault."""
    monkeypatch.setattr(main, "get_auto_sync_settings", lambda: (False, 15))
    monkeypatch.setattr(main, "_autosync_thread", None)
    assert client.get("/health").json()["status"] != "degraded"
