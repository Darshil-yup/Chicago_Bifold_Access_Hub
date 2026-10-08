"""
Keep the timesheet job list in step with Access.

Access is the source of truth for which jobs exist: its saved query Q_JobList (the same list the
Access timesheet form offers) holds every released project plus the shop buckets
(Administrative, Overhead, Time Off). The Hub keeps a local copy in `jobs` only because the
worker app reads it on every page load and must keep working when Access is busy or locked.

So this module makes the local copy match Access, and nothing else writes it:

  * a job in Access that is not here yet is added,
  * a job that Access has dropped is switched off (hours already booked to it are untouched),
  * a job that comes back is switched on again,
  * the customer shown for a job follows Access,
  * an empty answer from Access changes nothing, so a bad read can never wipe the list.

Jobs are matched by NAME, because that is all a timesheet line stores.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any, Iterable, Optional

from Timesheet import db as tdb

log = logging.getLogger("hub.job_sync")

JOBS_SQL = "SELECT Priority, Customer, [Job Name], Status FROM Q_JobList"

# The shop buckets live in Access as ordinary job rows under D&M Fabrications. Their job TYPE
# decides which service items the worker is offered, and Access does not store it, so it is
# recognised by name. Everything else is a fabrication job.
_BUCKET_TYPES = {"administrative": "ADM", "overhead": "OVHD", "time off": "PTO"}


def _tidy(value: Any) -> str:
    return " ".join(str(value or "").split())


def _wanted(rows: Iterable[Any]) -> dict[str, tuple[str, str]]:
    """{job name lowercase: (customer, job name)} from Q_JobList rows, one entry per job."""
    out: dict[str, tuple[str, str]] = {}
    for r in rows:
        name = _tidy(r[2])
        if name:
            out.setdefault(name.lower(), (_tidy(r[1]) or "(no customer)", name))
    return out


def apply_access_jobs(rows: Iterable[Any], conn: Optional[sqlite3.Connection] = None) -> dict:
    """Make the local `jobs` table match `rows` (Q_JobList). Returns what changed."""
    wanted = _wanted(rows)
    if not wanted:
        return {"added": 0, "reactivated": 0, "retired": 0, "skipped": "Access returned no jobs"}

    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        valid_types = {r[0] for r in conn.execute("SELECT DISTINCT type FROM service_items")}
        existing: dict[str, list[sqlite3.Row]] = {}
        for r in conn.execute("SELECT id, customer, job_name, active FROM jobs ORDER BY id"):
            existing.setdefault(r["job_name"].strip().lower(), []).append(r)

        added = reactivated = retired = 0
        with conn:
            for key, (customer, name) in wanted.items():
                group = existing.get(key)
                if group:
                    for r in group:
                        if not r["active"]:
                            reactivated += 1
                        conn.execute(
                            "UPDATE jobs SET active = 1, customer = ?, customer_job = ? WHERE id = ?",
                            (customer, f"{customer}: {r['job_name']}", r["id"]),
                        )
                    continue
                job_type = _BUCKET_TYPES.get(key, "FAB")
                if job_type not in valid_types:
                    job_type = "FAB"
                next_sq = conn.execute("SELECT COALESCE(MAX(sq), 0) + 1 FROM jobs").fetchone()[0]
                conn.execute(
                    "INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES (?, ?, ?, ?, ?, 1)",
                    (next_sq, customer, name, f"{customer}: {name}", job_type),
                )
                added += 1

            for key, group in existing.items():
                if key in wanted:
                    continue
                for r in group:
                    if r["active"]:
                        conn.execute("UPDATE jobs SET active = 0 WHERE id = ?", (r["id"],))
                        retired += 1

        if added or reactivated or retired:
            log.info("timesheet jobs synced from Access: %d added, %d switched back on, %d switched off",
                     added, reactivated, retired)
        return {"added": added, "reactivated": reactivated, "retired": retired}
    finally:
        if own:
            conn.close()
