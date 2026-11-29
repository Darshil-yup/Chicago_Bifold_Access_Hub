"""
Managers' view of everyone's paid time off, for the dashboard's Timesheets > PTO tab.

Everything shown comes from Access (through the Hub's cache): balances from T_Timeoff_Balances, the log from
T_Timeoff_logs, the rules from T_Timeoff_Policy. Requests are approved or declined here, from the email, or on the
Notifications page; the decision is written back to Access.
"""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

import dashboard_auth
import timeoff_requests
from Timesheet import db as tdb, pto

router = APIRouter(
    prefix="/api/dashboard/pto",
    tags=["pto"],
    dependencies=[Depends(dashboard_auth.require_dashboard)],
)


class Decision(BaseModel):
    note: Optional[str] = Field(default=None, max_length=1000)
    model_config = ConfigDict(extra="forbid")


def _first_day(g: dict) -> str | None:
    return g.get("first_day")


@router.get("/worker")
def pto_for_worker(name: str = Query(min_length=1)):
    """One worker's PTO page, exactly as the worker sees it, plus that worker's time-off requests."""
    conn = tdb.get_connection()
    try:
        data = pto.balances(name, conn=conn)
        if data is None:
            return {"employee": name, "tracked": False}
        s = pto.resolve_staff(conn, name)
        data["pto"]["pending"] = round(sum(
            r["total"] for r in pto.requests(conn, status="pending", contact_id=s["contact_id"]) if r["kind"] == "pto"), 2)
        reqs = [{"id": g["request_id"], "date": g["first_day"], "type": g["item"], "hours": g["total"], "status": g["status"],
                 "note": pto.decision_note(g), "reason": g["reason"]}
                for g in reversed(pto.requests(conn, contact_id=s["contact_id"]))]
        return {"tracked": True, **data, "requests": reqs}
    finally:
        conn.close()


@router.get("")
def pto_overview():
    """Every person in the PTO tracker with their balances, plus time-off requests still waiting."""
    conn = tdb.get_connection()
    try:
        workers = []
        for s in conn.execute("SELECT name FROM pto_staff ORDER BY name COLLATE NOCASE").fetchall():
            b = pto.balances(s["name"], conn=conn)
            if b is None:
                continue
            workers.append({
                "employee": b["employee"], "status": b["status"], "joining_date": b["joining_date"],
                "years_of_service": b["years_of_service"],
                "carry_over": b["pto"]["carry_over"], "yearly_entitlement": b["pto"]["yearly_entitlement"],
                "hours_worked": b["pto"]["hours_worked"], "earned": b["pto"]["accrued"],
                "used": b["pto"]["used"], "available": b["pto"]["remaining"],
                "sick_left": b["sick"]["remaining"], "sick_allowed": b["sick"]["allowed"],
                "auth_used": b["authorized_absence"]["used"], "unpaid_used": b["unpaid"]["used"],
                "pto_eligible": b["eligibility"]["pto"]["eligible"], "pto_from": b["eligibility"]["pto"]["from"],
                "sick_eligible": b["eligibility"]["sick"]["eligible"],
            })
        waiting = [{"id": g["request_id"], "employee": g["employee"], "week_start": g["first_day"], "date": g["first_day"],
                    "type": g["item"], "hours": g["total"], "reason": g["reason"], "created_at": g["created_at"]}
                   for g in timeoff_requests.waiting(conn)]
        by_name = {w["employee"].lower(): w for w in workers}
        for w in waiting:                                         # PTO already asked for and waiting
            hit = pto.resolve_staff(conn, w["employee"])
            if hit and hit["name"].lower() in by_name and w["type"] == "P.T.O.":
                by_name[hit["name"].lower()]["waiting"] = round(by_name[hit["name"].lower()].get("waiting", 0) + w["hours"], 2)
        for w in workers:
            w.setdefault("waiting", 0)
        row = conn.execute("SELECT MIN(counted_from) AS d FROM pto_balances").fetchone()
        return {"as_of": row["d"] if row else None, "workers": workers, "waiting": waiting}
    finally:
        conn.close()


@router.get("/requests-history")
def pto_requests_history(status: Literal["all", "pending", "approved", "declined", "revoked"] = "all",
                         employee: Optional[str] = Query(default=None, max_length=100),
                         employee_exact: Optional[str] = Query(default=None, max_length=100),
                         date_from: Optional[date] = None, date_to: Optional[date] = None,
                         year: Optional[int] = Query(default=None, ge=2000, le=2100),
                         page: int = Query(default=1, ge=1), page_size: int = Query(default=50, ge=1, le=200)):
    """
    Every time-off request the Hub holds (waiting and past), newest first, for the dashboard's History table.
    Read from the Hub's cache of Access T_Timeoff_logs (pto_absences) through pto.requests(); dates apply to the first day.
    Newest FIRST DAY first (then the higher request id): ids are not chronological once historical rows are imported
    after newer requests. `employee` is a substring search; `employee_exact` matches one person's full name (the
    Time-off requests view's Worker select).
    """
    lo = date_from.isoformat() if date_from else None
    hi = date_to.isoformat() if date_to else None
    if year is not None and lo is None and hi is None:
        lo, hi = f"{year}-01-01", f"{year}-12-31"
    needle = (employee or "").strip().lower()
    exact = (employee_exact or "").strip().lower()
    conn = tdb.get_connection()
    try:
        names = {r["contact_id"]: r["name"] for r in conn.execute("SELECT contact_id, name FROM pto_staff")}
        rows = []
        for g in pto.requests(conn, status=None if status == "all" else status):
            who = g["requested_by"] or names.get(g["contact_id"], "?")
            first = g["first_day"]
            if needle and needle not in who.lower() and needle not in (names.get(g["contact_id"]) or "").lower():
                continue
            if exact and exact not in (who.lower(), (names.get(g["contact_id"]) or "").lower()):
                continue
            if (lo or hi) and (not first or (lo and first < lo) or (hi and first > hi)):
                continue
            days = sorted(g["days"].items())
            revoked = round(sum(g["revoked_days"].values()), 2) if g["status"] != "revoked" else g["total"]
            rows.append({"id": g["request_id"], "employee": who, "type": g["item"], "first_day": first,
                         "last_day": days[-1][0] if days else first, "days": [{"date": d, "hours": h} for d, h in days],
                         "hours": g["total"], "status": g["status"], "reason": g["reason"], "note": pto.decision_note(g),
                         "decided_by": g["approved_by"], "decided_at": (g["approval_date"] or "")[:10],
                         "created_at": g["created_at"], "revoked_hours": revoked})
        rows.sort(key=lambda r: (r["first_day"] or "", r["id"]), reverse=True)
        start = (page - 1) * page_size
        return {"items": rows[start:start + page_size], "total": len(rows), "page": page, "page_size": page_size}
    finally:
        conn.close()


@router.post("/requests/{request_id}/approve")
def approve_request(request_id: int, body: Decision | None = None):
    return _decide(request_id, "approved", body)


@router.post("/requests/{request_id}/decline")
def decline_request(request_id: int, body: Decision | None = None):
    return _decide(request_id, "declined", body)


def _decide(request_id: int, status: str, body: Decision | None):
    try:
        return timeoff_requests.decide(request_id, status, note=body.note if body else None)
    except timeoff_requests.RequestError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
