"""Test helpers: Access's time-off tables held in memory, seeded with the PTO Tracker figures."""
import json
from pathlib import Path

import timeoff_access
from Timesheet import db as tdb, pto

SEED = Path(tdb.MODULE_DIR) / "pto_seed.json"
# contact ids that pto.seed_to_snapshot gives the six tracker people, in workbook order
FRANK, JOYCE, JAMES, EMANUEL, JORDAN, CHRIS = 1000, 1001, 1002, 1003, 1004, 1005


def tracker_snapshot() -> dict:
    return pto.seed_to_snapshot(json.loads(SEED.read_text(encoding="utf-8")))


def use_tracker_backend(link_logins: bool = False) -> "timeoff_access.MemoryBackend":
    """Install an in-memory Access holding the tracker figures, and read it into the Hub's cache."""
    clear_cache()
    backend = timeoff_access.MemoryBackend(tracker_snapshot())
    timeoff_access.set_backend(backend)
    timeoff_access.sync_cache()
    return backend


def clear_cache() -> None:
    tdb.init_db()
    c = tdb.get_connection()
    with c:
        for t in ("pto_staff", "pto_balances", "pto_absences", "pto_policy", "entries", "change_requests"):
            c.execute(f"DELETE FROM {t}")
    c.close()


def release() -> None:
    timeoff_access.set_backend(None)
    clear_cache()


def add_login(name: str, contact_id=None, role: str = "employee", emp_id: str = None) -> None:
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE name = ?", (name,))
        c.execute("INSERT INTO employees (emp_id, name, role, active, contact_id) VALUES (?,?,?,1,?)",
                  (emp_id or name[:2].upper() + "9", name, role, contact_id))
    c.close()
