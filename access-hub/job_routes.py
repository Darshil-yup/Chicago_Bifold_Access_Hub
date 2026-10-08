"""
Read-only view of the job list workers can book timesheet hours to.

The list is NOT edited in the Hub. It follows Access's Q_JobList query (see job_sync.py), so adding
a project is done in Access. This endpoint only shows what the workers currently see and when it
was last synced.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

import dashboard_auth
from mirror.store import mirror_store
from Timesheet import db as tdb

router = APIRouter(
    prefix="/api/dashboard/jobs",
    tags=["jobs"],
    dependencies=[Depends(dashboard_auth.require_dashboard)],
)


@router.get("")
def list_jobs():
    """Every job the Hub knows, with whether Access still lists it and how many timesheet lines use it."""
    conn = tdb.get_connection()
    try:
        rows = conn.execute(
            "SELECT j.id, j.customer, j.job_name, j.customer_job, j.type, j.active, "
            "(SELECT COUNT(*) FROM entries e WHERE e.job = j.job_name) AS entries "
            "FROM jobs j ORDER BY j.active DESC, j.job_name COLLATE NOCASE"
        ).fetchall()
        jobs = [dict(r, active=bool(r["active"])) for r in rows]
    finally:
        conn.close()
    return {"synced_at": mirror_store().get_meta("jobs_synced_at"), "jobs": jobs}
