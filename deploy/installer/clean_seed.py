r"""
Make the bundled timesheet roster safe to ship.

Timesheet/timesheet.db is the developer's working copy. Dev runs leave things in it that must never reach a
client: test jobs, test change requests, lockout records, test punches and timesheet lines, and a signing
key shared by every install built from it. This cleans a COPY (the seed) in place; it never touches the
original, and it only removes what was created after the workbook import.

    python clean_seed.py --seed deploy/installer/seed/timesheet.db --backend <Hub-ready DBMS_be.accdb>

What it does
  * deletes timesheet lines and clock punches created/updated after the workbook import
  * deletes every change request and every login-attempt record
  * removes the signing key, so each install mints its own on first use
  * brings the job list in line with the backend's Access list (Q_JobList): missing jobs are added, jobs Access
    no longer lists are switched off, and a switched-off job with no hours booked is deleted, so test
    projects and stale names disappear entirely while old hours keep their job
"""
from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "access-hub"))


class _AlwaysConfirm:
    """job_sync holds a very large switch-off until a second read agrees; building a seed IS the second read."""
    def __init__(self):
        self.d: dict = {}

    def get_meta(self, key, default=None):
        return self.d.get(key, default)

    def set_meta(self, key, value):
        self.d[key] = value


def clean(seed: Path, backend: Path) -> dict:
    import pyodbc
    import job_sync

    report: dict = {}
    conn = sqlite3.connect(str(seed))
    conn.row_factory = sqlite3.Row
    try:
        imported = (conn.execute("SELECT value FROM settings WHERE key = 'imported_at'").fetchone() or [None])[0]
        with conn:
            if imported:
                report["entries_removed"] = conn.execute(
                    "DELETE FROM entries WHERE created_at > ? OR updated_at > ?", (imported, imported)).rowcount
                report["clock_removed"] = conn.execute(
                    "DELETE FROM clock_events WHERE updated_at > ?", (imported,)).rowcount
            report["change_requests_removed"] = conn.execute("DELETE FROM change_requests").rowcount
            report["login_attempts_removed"] = conn.execute("DELETE FROM login_attempts").rowcount
            report["signing_key_removed"] = conn.execute("DELETE FROM settings WHERE key = 'session_secret'").rowcount

        odbc = pyodbc.connect(r"Driver={Microsoft Access Driver (*.mdb, *.accdb)};Dbq=%s;ReadOnly=1" % backend)
        try:
            rows = odbc.cursor().execute(job_sync.JOBS_SQL).fetchall()
        finally:
            odbc.close()
        state = _AlwaysConfirm()
        first = job_sync.apply_access_jobs(rows, conn=conn, state=state)
        second = job_sync.apply_access_jobs(rows, conn=conn, state=state)
        report["jobs_first_pass"], report["jobs_second_pass"] = first, second
        with conn:
            report["unused_old_jobs_deleted"] = conn.execute(
                "DELETE FROM jobs WHERE active = 0 AND job_name NOT IN (SELECT DISTINCT job FROM entries)").rowcount
        report["active_jobs"] = [r[0] for r in conn.execute("SELECT job_name FROM jobs WHERE active = 1 ORDER BY job_name")]
        report["access_jobs"] = len({job_sync._tidy(r[2]).lower() for r in rows if job_sync._tidy(r[2])})
    finally:
        conn.close()
    conn = sqlite3.connect(str(seed))
    conn.execute("VACUUM")
    conn.close()
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", required=True)
    ap.add_argument("--backend", required=True)
    a = ap.parse_args(argv)
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="  [%(name)s] %(message)s")
    seed, backend = Path(a.seed), Path(a.backend)
    if not seed.exists() or not backend.exists():
        print("seed or backend not found", file=sys.stderr)
        return 2
    r = clean(seed, backend)
    for k, v in r.items():
        if k != "active_jobs":
            print(f"  {k}: {v}")
    print("  active jobs now:", r["active_jobs"])
    if len(r["active_jobs"]) != r["access_jobs"]:
        print("WARNING: the roster's active jobs do not match Access's list one-for-one", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
