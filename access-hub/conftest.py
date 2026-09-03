"""
Pytest session setup for the Access Hub.

Runs before any test module (and therefore before `config` is first imported),
so the mirror background loop stays off and the mirror never points at a real
file or the live Access DB during tests.
"""
import os
import tempfile

# Disable the periodic mirror-refresh daemon during tests.
os.environ.setdefault("MIRROR_REFRESH_SECONDS", "0")
# No log files from the test run.
os.environ.setdefault("LOG_TO_FILE", "0")
# Auto-sync daemon is opt-in already (default off); be explicit for tests.
os.environ.setdefault("AUTO_SYNC_ENABLED", "0")

# Isolated pending-queue DB for the test session (a test may still override
# DB_PATH before importing `database`, e.g. test_main.py).
_queue_db = os.path.join(tempfile.gettempdir(), "hub_test_queue.db")
for _sfx in ("", "-wal", "-shm"):
    try:
        os.remove(_queue_db + _sfx)
    except OSError:
        pass
os.environ.setdefault("DB_PATH", _queue_db)

# Create the queue schema once for the session so tests that insert rows without
# calling init_db() themselves (older integration suites) still find the table.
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
