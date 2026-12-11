# access-hub/mto_routes.py
"""
MTO (material take-off) pages of the owner dashboard, read-only: the list of MTO documents and one document's lines and files.
Read live from Access (T_MTODocs, T_MTODocDetails, T_MTODocAttachments) because the shop writes them there and the mirror does not carry them.
Owner session only, like Inventory. Writing MTOs stays with the inventory app's queue (sync_writer).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

import dashboard_auth

router = APIRouter(prefix="/api/dashboard/mto", tags=["mto"], dependencies=[Depends(dashboard_auth.require_dashboard)])

STATUS = Query("", pattern="^(|Open|Close)$")


def _conn():
    from access_bridge_test import get_connection
    return get_connection()


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _day(v) -> str:
    return v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else ""


def _people(cur) -> dict[int, str]:
    return {int(r[0]): " ".join(x for x in (_s(r[1]), _s(r[2])) if x) for r in cur.execute("SELECT [ID], [First Name], [Last Name] FROM T_Contacts")}


def _jobs(cur) -> dict[int, dict]:
    """T_MTODocs.Project_ID stores T_Inquiry.Inquiry_ID; the job name is the inquiry's project contact's Company (as in purchasing)."""
    sql = ("SELECT [i].[Inquiry_ID], [i].[Inquiry_Number], [p].[Company], [c].[Company] FROM (T_Inquiry AS i "
           "LEFT JOIN T_Contacts AS c ON [i].[Customer_ID] = [c].[ID]) LEFT JOIN T_Contacts AS p ON [i].[Project_ID] = [p].[ID]")
    return {int(r[0]): {"inquiry_no": _s(r[1]), "job": _s(r[2]), "customer": _s(r[3])} for r in cur.execute(sql)}


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(503, {"code": "access_unreachable", "message": f"Access is unreachable: {exc}"})


@router.get("")
def mto_list(status: str = STATUS, q: str = Query("", max_length=80), limit: int = Query(500, ge=1, le=5000)):
    """The newest `limit` MTO documents that match (newest first), with its job, who asked, who pulled, and how many lines and files it has."""
    try:
        conn = _conn()
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc)
    try:
        cur = conn.cursor()
        people, jobs = _people(cur), _jobs(cur)
        lines = {int(r[0]): (int(r[1]), int(r[2] or 0), int(r[3] or 0)) for r in cur.execute(
            "SELECT [MTODoc_ID], COUNT(*), SUM([Requested_Qty]), SUM([Pulled_Qty]) FROM T_MTODocDetails GROUP BY [MTODoc_ID]") if r[0] is not None}
        files = {int(r[0]): int(r[1]) for r in cur.execute("SELECT [Doc_ID], COUNT(*) FROM T_MTODocAttachments GROUP BY [Doc_ID]") if r[0] is not None}
        rows = []
        for r in cur.execute("SELECT [ID], [Project_ID], [RequestedBy_ID], [PulledBy_ID], [Request_Date], [Pulled_Date], [Doc_Status], [Notes] "
                             "FROM T_MTODocs ORDER BY [ID] DESC").fetchall():
            n, req, pulled = lines.get(int(r[0]), (0, 0, 0))
            job = jobs.get(int(r[1]) if r[1] is not None else -1, {})
            rows.append({"id": int(r[0]), "project_id": r[1], "inquiry_no": job.get("inquiry_no", ""), "job": job.get("job", ""),
                         "customer": job.get("customer", ""), "requested_by": people.get(r[2], ""), "pulled_by": people.get(r[3], ""),
                         "request_date": _day(r[4]), "pulled_date": _day(r[5]), "status": _s(r[6]) or "Open", "notes": _s(r[7]),
                         "lines": n, "requested_qty": req, "pulled_qty": pulled, "files": files.get(int(r[0]), 0)})
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc)
    finally:
        conn.close()
    if status:
        rows = [r for r in rows if r["status"] == status]
    needle = q.strip().lower()
    if needle:
        rows = [r for r in rows if needle in " ".join(str(r[k]) for k in ("id", "inquiry_no", "job", "customer", "requested_by", "pulled_by", "notes")).lower()]
    return {"available": True, "total": len(rows), "truncated": len(rows) > limit, "rows": rows[:limit]}


@router.get("/{doc_id}")
def mto_card(doc_id: int):
    """One MTO document: its lines (part, size, asked and pulled quantity) and the files filed with it."""
    try:
        conn = _conn()
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc)
    try:
        cur = conn.cursor()
        head = cur.execute("SELECT [ID], [Project_ID], [RequestedBy_ID], [PulledBy_ID], [Request_Date], [Pulled_Date], [Doc_Status], [Notes] "
                           "FROM T_MTODocs WHERE [ID] = ?", (doc_id,)).fetchone()
        if not head:
            raise HTTPException(404, "No such MTO document.")
        people, jobs = _people(cur), _jobs(cur)
        uoms = {int(r[0]): _s(r[1]) for r in cur.execute("SELECT [ID], [UOM] FROM T_UOM")} if _has(cur, "T_UOM", "UOM") else {}
        lines = []
        for r in cur.execute(
                "SELECT d.[Item_No], p.[CBFPartNumber], p.[PartDescription], d.[Size], d.[Requested_Qty], d.[Pulled_Qty], d.[UOM_ID], "
                "d.[Request_Date], d.[Pulled_Date], d.[RequestedBy_ID], d.[PulledBy_ID], d.[Notes] "
                "FROM T_MTODocDetails AS d LEFT JOIN T_Parts AS p ON d.[Part_ID] = p.[ID] WHERE d.[MTODoc_ID] = ? ORDER BY d.[Item_No], d.[ID]", (doc_id,)).fetchall():
            lines.append({"item": r[0], "part": _s(r[1]), "description": _s(r[2]), "size": _s(r[3]), "requested": r[4], "pulled": r[5],
                          "uom": uoms.get(r[6], ""), "request_date": _day(r[7]), "pulled_date": _day(r[8]),
                          "requested_by": people.get(r[9], ""), "pulled_by": people.get(r[10], ""), "notes": _s(r[11])})
        files = [{"name": _s(r[0]), "path": _s(r[1])} for r in cur.execute("SELECT [FileName], [FilePath] FROM T_MTODocAttachments WHERE [Doc_ID] = ? ORDER BY [ID]", (doc_id,))]
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(exc)
    finally:
        conn.close()
    job = jobs.get(int(head[1]) if head[1] is not None else -1, {})
    return {"id": int(head[0]), "project_id": head[1], "inquiry_no": job.get("inquiry_no", ""), "job": job.get("job", ""), "customer": job.get("customer", ""),
            "requested_by": people.get(head[2], ""), "pulled_by": people.get(head[3], ""), "request_date": _day(head[4]), "pulled_date": _day(head[5]),
            "status": _s(head[6]) or "Open", "notes": _s(head[7]), "lines": lines, "files": files}


def _has(cur, table: str, column: str) -> bool:
    return any(r.column_name == column for r in cur.columns(table=table))
