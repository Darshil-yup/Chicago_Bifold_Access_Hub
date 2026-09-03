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

# Isolated on-disk mirror per test session (WAL needs a real file, not :memory:
# across connections). Cleaned up by the OS temp dir.
_mirror_file = os.path.join(tempfile.gettempdir(), "hub_test_mirror.db")
for _suffix in ("", "-wal", "-shm"):
    try:
        os.remove(_mirror_file + _suffix)
    except OSError:
        pass
os.environ.setdefault("MIRROR_DB_URL", f"sqlite:///{_mirror_file}")
