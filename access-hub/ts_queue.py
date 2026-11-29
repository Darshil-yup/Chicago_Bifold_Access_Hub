"""
Queue helpers that put timesheet and clock changes on their way to Access.

Every code path that changes hours or a punch in timesheet.db ends here, so
"Access is the record" holds no matter who made the change: a worker at the
clock terminal, a worker saving their week, an admin correcting a punch, a
bank recall, an approved change request.

Each helper reads the CURRENT state back out of timesheet.db rather than
trusting what the caller passed, queues it (durable), and kicks the background
write-through. None of them raises: the change is already saved locally, and a
queue hiccup must never turn a good save into an error on the worker's screen.
"""
from __future__ import annotations

import logging
from datetime import date

log = logging.getLogger("hub.tsqueue")


def _actor_fields(tconn, actor: str | None) -> dict:
    """Who made this change, for Access's CreatedBy / ModifiedBy: the person's Access contact id, or their name when they have none."""
    if not actor:
        return {}
    row = tconn.execute("SELECT contact_id FROM employees WHERE name = ? COLLATE NOCASE", (actor,)).fetchone()
    return {"actor": actor, "actor_contact_id": row["contact_id"] if row else None}


def queue_clock_day(employee: str, work_date: str | date, tconn=None, actor: str | None = None) -> bool:
    """Queue one employee-day of clock data (upserted in Access). True if queued."""
    from Timesheet import db as tdb
    from database import enqueue_transaction
    from sync_runner import flush_async

    day = work_date.isoformat() if isinstance(work_date, date) else str(work_date)[:10]
    own = tconn is None
    tconn = tconn or tdb.get_connection()
    try:
        row = tconn.execute(
            "SELECT clock_in, clock_out, no_lunch, duration FROM clock_events "
            "WHERE employee = ? AND work_date = ?", (employee, day)
        ).fetchone()
        if row is None:
            return False
        emp = tconn.execute(
            "SELECT contact_id FROM employees WHERE name = ?", (employee,)
        ).fetchone()
        payload = {
            "employee": employee,
            "employee_contact_id": emp["contact_id"] if emp else None,
            "work_date": day,
            "clock_in": row["clock_in"],
            "clock_out": row["clock_out"],
            "no_lunch": bool(row["no_lunch"]),
            "duration": row["duration"],
            **_actor_fields(tconn, actor),
        }
    except Exception:
        log.exception("could not read clock day for %s %s", employee, day)
        return False
    finally:
        if own:
            tconn.close()

    try:
        enqueue_transaction("clock", payload, employee_name=employee,
                            supersede_week=day, supersede_field="work_date")
    except Exception:
        log.exception("clock saved locally but could not be queued for Access "
                      "(employee=%s day=%s)", employee, day)
        return False
    flush_async()
    return True


def queue_week(employee: str, week_start: str | date, tconn=None, actor: str | None = None) -> bool:
    """Queue one employee-week (replaced wholesale in Access). True if queued. `actor` is who saved it (it can be a manager)."""
    from Timesheet import db as tdb
    from database import enqueue_transaction
    from sync_runner import flush_async

    ws = week_start.isoformat() if isinstance(week_start, date) else str(week_start)[:10]
    own = tconn is None
    tconn = tconn or tdb.get_connection()
    try:
        rows = tconn.execute(
            "SELECT job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, status "
            "FROM entries WHERE employee = ? AND week_start = ? ORDER BY job",
            (employee, ws),
        ).fetchall()
        emp = tconn.execute(
            "SELECT contact_id FROM employees WHERE name = ?", (employee,)
        ).fetchone()
        payload = {
            "employee": employee,
            "employee_contact_id": emp["contact_id"] if emp else None,
            "week_start": ws,
            "entries": [
                {
                    "job": r["job"], "service_item": r["service_item"], "notes": r["notes"] or "",
                    "sun": r["sun"], "mon": r["mon"], "tue": r["tue"], "wed": r["wed"],
                    "thu": r["thu"], "fri": r["fri"], "sat": r["sat"], "status": r["status"] or "",
                }
                for r in rows
            ],
            **_actor_fields(tconn, actor),
        }
    except Exception:
        log.exception("could not read week for %s %s", employee, ws)
        return False
    finally:
        if own:
            tconn.close()

    if not payload["entries"]:
        # The worker cleared every line: tell the writer that is deliberate so
        # it empties the week in Access instead of rejecting an empty list.
        payload["clear_week"] = True
    try:
        enqueue_transaction("timesheet", payload, employee_name=employee, supersede_week=ws)
    except Exception:
        log.exception("week saved locally but could not be queued for Access "
                      "(employee=%s week=%s)", employee, ws)
        return False
    flush_async()
    return True


def queue_clock_delete(employee: str, work_date: str | date) -> bool:
    """A punch left this day (moved by an admin): remove the day from Access."""
    from Timesheet import db as tdb
    from database import enqueue_transaction
    from sync_runner import flush_async

    day = work_date.isoformat() if isinstance(work_date, date) else str(work_date)[:10]
    try:
        tconn = tdb.get_connection()
        try:
            emp = tconn.execute("SELECT contact_id FROM employees WHERE name = ?", (employee,)).fetchone()
        finally:
            tconn.close()
        enqueue_transaction(
            "clock",
            {"employee": employee, "employee_contact_id": emp["contact_id"] if emp else None,
             "work_date": day, "delete": True},
            employee_name=employee, supersede_week=day, supersede_field="work_date",
        )
    except Exception:
        log.exception("could not queue clock delete for %s %s", employee, day)
        return False
    flush_async()
    return True
