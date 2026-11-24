"""
Pytest session setup for the Access Hub.

Runs before any test module (and therefore before `config` is first imported),
so the mirror background loop stays off and the mirror never points at a real
file or the live Access DB during tests.
"""
import os
from pathlib import Path
import tempfile

# Disable the periodic mirror-refresh daemon during tests.
os.environ.setdefault("MIRROR_REFRESH_SECONDS", "0")
# No log files from the test run.
os.environ.setdefault("LOG_TO_FILE", "0")
# Auto-sync daemon is opt-in already (default off); be explicit for tests.
os.environ.setdefault("AUTO_SYNC_ENABLED", "0")

# Timesheet/clock write-through pushes every save to Access in a background
# thread. The suite's ACCESS_DB_PATH points at the developer's real dev .accdb
# (see below), so with write-through on, ordinary tests wrote test punches and
# test weeks (contacts 101/102/4242, job "TestJob") into that database - found
# when two tests started failing intermittently on a stray thread. Forced OFF
# (assigned, not setdefault, so a developer .env cannot switch it back on); the
# tests that exercise the push do so explicitly with a fake connection.
os.environ["TS_WRITE_THROUGH"] = "0"

# The rule "logged hours cannot exceed clocked hours" refuses a save on a day with no punch. Many suites save hours to check
# something else, so it is off for the run; Timesheet/tests/test_logged_vs_clocked.py switches it on for the cases that test it.
os.environ["TS_LIMIT_LOGGED_TO_CLOCKED"] = "0"

# The suite assumes an UNPROTECTED dashboard: test_dashboard_template fetches
# /dashboard directly, and test_dashboard_auth monkeypatches the password in
# for the cases that need it ("default config in tests has no
# DASHBOARD_PASSWORD"). A developer .env that sets one — as access-hub/.env
# does for local previews — otherwise turns every one of those fetches into a
# 303 to the login page and fails ~70 tests for a reason that looks nothing
# like the cause. Cleared here so the suite never depends on ambient env.
#
# Set to empty rather than deleted: config calls load_dotenv(override=False),
# which would happily re-read the value from .env if the key were simply
# absent. An existing (even empty) key is left alone, and empty reads as
# falsy — i.e. no password configured.
os.environ["DASHBOARD_PASSWORD"] = ""

# Worker-session enforcement is pinned OFF for the functional suite, for the
# same reason DASHBOARD_PASSWORD is pinned empty above: those tests exercise
# what the endpoints DO, and a developer .env that turns enforcement on would
# fail ~16 of them with 401s that look nothing like the cause.
#
# The guards themselves are tested deliberately in test_worker_auth.py, which
# turns enforcement on for the cases that need it.
os.environ["REQUIRE_WORKER_AUTH"] = "0"

# Clear ambient HUB_RESOURCES_DIR so tests use repo templates rather than
# whatever older templates exist in C:\Program Files\...
os.environ["HUB_RESOURCES_DIR"] = ""

# Isolated pending-queue DB for the test session (a test may still override
# DB_PATH before importing `database`, e.g. test_main.py).
_queue_db = os.path.join(tempfile.gettempdir(), "hub_test_queue.db")
for _sfx in ("", "-wal", "-shm"):
    try:
        os.remove(_queue_db + _sfx)
    except OSError:
        pass
os.environ.setdefault("DB_PATH", _queue_db)

# Isolated timesheet DB for the test session. Several timesheet suites
# (test_console_admin, test_console_timesheet_range, test_timesheet_writer, …)
# seed their own fixtures with `DELETE FROM entries`/`clock_events` on setup.
# Without this, `Timesheet.db.DB_PATH` defaults to the repo's real
# Timesheet/timesheet.db -- so a single test run would WIPE the imported
# workbook history (927 entries, 6.5k punches) it took the importer to build.
# Assigned (not setdefault) so a developer .env pointing TIMESHEET_DB_PATH at
# the live file can never leak into the suite, exactly as ACCESS_DB_PATH is
# force-cleared below.
_ts_db = os.path.join(tempfile.gettempdir(), "hub_test_timesheet.db")
for _sfx in ("", "-wal", "-shm"):
    try:
        os.remove(_ts_db + _sfx)
    except OSError:
        pass
os.environ["TIMESHEET_DB_PATH"] = _ts_db
_real_ts_db = Path(__file__).resolve().parent.parent / "Timesheet" / "timesheet.db"
if _real_ts_db.exists():
    import shutil
    shutil.copy2(_real_ts_db, _ts_db)


# ─────────────────────────────────────────────────────────────────────────────
# Never let the test suite touch the production Access database.
#
# Several suites (test_sync_writer, test_sync_runner, test_lock, test_sync_status,
# test_worker_resilience, test_project_routes) open a real ODBC connection and
# INSERT into T_MTODocs / T_PurchasingDocs / T_InventoryLog. They clean up after
# themselves in a finally block -- but a Ctrl+C, a killed CI job or a crashed
# run skips that, leaving orphan documents behind. With ACCESS_DB_PATH taken
# from the repo .env that meant orphan rows in the CLIENT'S LIVE DATABASE, and
# it has already happened once (7 stray T_MTODocs rows, IDs 5856-5863).
#
# So the resolved path is overridden here, before `config` is first imported:
#
#   1. HUB_TEST_ACCESS_DB, if set, wins - CI points this at its own copy.
#   2. Otherwise a local dev copy (HubDev/DBMS_be.dev.accdb) is used if present.
#   3. Otherwise ACCESS_DB_PATH is blanked, so Access-backed tests fail loudly
#      with a clear message instead of quietly writing to production.
#
# Setting HUB_ALLOW_PROD_ACCESS_TESTS=1 opts out, deliberately and visibly.
#
# To refresh the dev copy, close Access and copy the live file over it. Schema
# migrations (migrations/00*.py) should be applied to the copy first and only
# then, in a maintenance window, to production.
# ─────────────────────────────────────────────────────────────────────────────
_ALLOW_PROD = os.environ.get("HUB_ALLOW_PROD_ACCESS_TESTS", "").strip().lower() in {"1", "true", "yes"}

_DEV_DB_DEFAULT = os.path.join("D:" + os.sep, "HubDev", "DBMS_be.dev.accdb")


def _resolve_test_access_db() -> str:
    """The .accdb the suite is allowed to write to. '' means 'none available'."""
    explicit = os.environ.get("HUB_TEST_ACCESS_DB", "").strip()
    if explicit:
        return explicit
    dev = os.environ.get("HUB_DEV_ACCESS_DB", _DEV_DB_DEFAULT).strip()
    if dev and os.path.exists(dev):
        return dev
    return ""


if not _ALLOW_PROD:
    # What production actually is, per the repo .env - read before config runs.
    _prod = ""
    # abspath first: __file__ can be relative ('conftest.py') depending on how
    # the module is imported, and dirname() then yields '' -- which silently
    # looked for .env in the cwd and never found the repo one, disabling this
    # guard exactly when it mattered.
    _here = os.path.dirname(os.path.abspath(__file__))
    for _env_file in (
        os.path.join(_here, ".env"),
        os.path.join(os.path.dirname(_here), ".env"),
    ):
        try:
            with open(_env_file, "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.strip().startswith("ACCESS_DB_PATH="):
                        _prod = line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass

    _test_db = _resolve_test_access_db()

    def _same_file(a: str, b: str) -> bool:
        if not a or not b:
            return False
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))

    if _same_file(_test_db, _prod):
        raise RuntimeError(
            f"Refusing to run tests against the production Access database:\n"
            f"  {_test_db}\n"
            f"Point HUB_TEST_ACCESS_DB at a copy, or set "
            f"HUB_ALLOW_PROD_ACCESS_TESTS=1 if you really mean it."
        )

    # Override whatever the .env would have supplied. Empty is deliberate: an
    # Access-backed test then fails on connect instead of writing to production.
    os.environ["ACCESS_DB_PATH"] = _test_db
    if not _test_db:
        # Built outside the f-string: Python 3.10 rejects a backslash inside
        # an f-string expression, and these are Windows paths.
        _example_src = _prod or ("Z:" + os.sep + "Database" + os.sep + "DBMS_be.accdb")
        print(
            "\n[conftest] No test Access database available, so ACCESS_DB_PATH is unset.\n"
            "           Access-backed tests will fail rather than touch production.\n"
            "           Create one by copying " + _example_src
            + " to " + _DEV_DB_DEFAULT + "\n"
            "           or set HUB_TEST_ACCESS_DB to your own copy.\n"
        )

import database  # noqa: E402  (must follow the env setup above)
database.init_db()

# NOTE: test_integration_stress.py and test_load_concurrency.py are script-style
# suites (run via their own main() with STRESS_TEST_/LOAD_TEST_ markers and a
# --cleanup pass). They are marked `access`+`slow` and are NOT hermetic under
# pytest — they accumulate marker rows in the Access dev DB across runs. Making
# them pytest-native is a separate cleanup task.

# Isolated on-disk mirror per test session (WAL needs a real file, not :memory:
# across connections). Cleaned up by the OS temp dir.
_mirror_file = os.path.join(tempfile.gettempdir(), "hub_test_mirror.db")
for _suffix in ("", "-wal", "-shm"):
    try:
        os.remove(_mirror_file + _suffix)
    except OSError:
        pass
os.environ.setdefault("MIRROR_DB_URL", f"sqlite:///{_mirror_file}")


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _forget_recent_invoice_numbers():
    """Invoice ids repeat from 1 in every test's scratch backend; the 30-second memory of saved numbers must not carry over."""
    import invoice_access
    invoice_access._RECENT.clear()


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
