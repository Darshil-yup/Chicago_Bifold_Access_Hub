"""
Keep the Project Release Status board (the `projects` table the dashboard and the worker app show) in step with Access.

The board used to be a copy of the Excel workbook's list and never changed. Now it follows Access:

  * every project the Access job list (Q_JobList) offers, with its priority, customer, status and panel count;
  * every other row of T_ProjectManagement, so "Show all projects" really shows all of them. A project row that belongs to no
    inquiry (Inquiry_ID empty or 0) is listed too, as "(No inquiry) project #<id>", so nothing in Access is hidden;
  * an inquiry that has several project rows is listed once (the row that has a status, then the lowest ID).

The "active only" view of the board keeps only the jobs that are switched on in the job list, so the extra rows appear only with
"Show all projects". An empty answer from Access changes nothing.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Optional

from Timesheet import db as tdb

log = logging.getLogger("hub.board_sync")

PM_SQL = "SELECT ID, Priority, Inquiry_ID, Project_Status FROM T_ProjectManagement"
INQUIRY_SQL = "SELECT Inquiry_ID, Project_Info, Customer_ID FROM T_Inquiry"
STATUS_SQL = "SELECT ID, Status FROM T_ProjectStatus"
CUSTOMER_SQL = "SELECT ID, Company FROM T_Contacts"
JOBLIST_SQL = "SELECT Priority, Customer, [Job Name], Status, Panels FROM Q_JobList"
NO_INQUIRY = "(No inquiry) project #"


def _tidy(v: Any) -> str:
    return " ".join(str(v or "").split())


def _int(v: Any) -> Optional[int]:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _panels(v: Any) -> Optional[int]:
    m = re.search(r"\d+", re.sub(r"<[^>]*>", " ", str(v or "")))
    return int(m.group()) if m else None


def build_rows(pm: Iterable[Any], inquiries: Iterable[Any], statuses: Iterable[Any], customers: Iterable[Any], joblist: Iterable[Any]) -> list[dict]:
    """The board, from the raw Access rows. Pure, so it can be tested without Access."""
    status_name = {_int(r[0]): _tidy(r[1]) for r in statuses}
    cust_name = {_int(r[0]): _tidy(r[1]) for r in customers}
    inq = {_int(r[0]): (_tidy(r[1]), _int(r[2])) for r in inquiries}

    rows: dict[str, dict] = {}                                     # job name lowercase -> row

    def put(row: dict, *, over: bool = False) -> None:
        k = row["job_name"].lower()
        if over or k not in rows:
            rows[k] = row

    # One project row per inquiry: the one that has a status, then the lowest ID.
    best: dict[int, Any] = {}
    loose: list[Any] = []
    for r in pm:
        pid, inq_id = _int(r[0]), _int(r[2])
        if pid is None:
            continue
        if not inq_id:
            loose.append(r)
            continue
        cur = best.get(inq_id)
        if cur is None or (not _int(cur[3]) and _int(r[3])) or (bool(_int(cur[3])) == bool(_int(r[3])) and pid < _int(cur[0])):
            best[inq_id] = r
    for inq_id, r in sorted(best.items()):
        info, cust_id = inq.get(inq_id, ("", None))
        put({"sq": _int(r[0]), "priority": _int(r[1]) or None, "customer": cust_name.get(cust_id) or "(no customer)",
             "job_name": info or f"Inquiry {inq_id}", "status": status_name.get(_int(r[3])) or None, "panel_count": None})
    for r in loose:
        put({"sq": _int(r[0]), "priority": _int(r[1]) or None, "customer": "(no customer)", "job_name": f"{NO_INQUIRY}{_int(r[0])}",
             "status": status_name.get(_int(r[3])) or None, "panel_count": None})

    # The Access job list is the authority for what is released: its values win, and jobs only it has are added.
    n = 0
    for r in joblist:
        name = _tidy(r[2])
        if not name:
            continue
        n += 1
        old = rows.get(name.lower())
        put({"sq": old["sq"] if old else 1_000_000 + n, "priority": _int(r[0]) or None, "customer": _tidy(r[1]) or "(no customer)",
             "job_name": name, "status": _tidy(r[3]) or (old or {}).get("status"), "panel_count": _panels(r[4])}, over=True)
    return list(rows.values())


def apply_board(rows: list[dict], conn=None) -> dict:
    """Replace the local board with `rows`. An empty list changes nothing."""
    if not rows:
        return {"skipped": "Access returned no projects", "rows": 0}
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        with conn:
            conn.execute("DELETE FROM projects")
            seen = set()
            for r in rows:
                sq = r["sq"]
                while sq in seen:
                    sq += 2_000_000
                seen.add(sq)
                conn.execute("INSERT INTO projects (sq, priority, customer, job_name, status, panel_count) VALUES (?,?,?,?,?,?)",
                             (sq, r["priority"], r["customer"], r["job_name"], r["status"], r["panel_count"]))
        return {"rows": len(rows)}
    finally:
        if own:
            conn.close()


def sync(conn_factory=None) -> Optional[dict]:
    """Read the board out of Access and apply it. None = this database has no T_ProjectManagement."""
    from mirror.refresh import _default_conn_factory
    cn = (conn_factory or _default_conn_factory)()
    try:
        cur = cn.cursor()

        def q(sql: str):
            cur.execute(sql)
            return cur.fetchall()

        try:
            pm = q(PM_SQL)
        except Exception as e:  # noqa: BLE001 - driver error types vary
            log.info("board: no T_ProjectManagement (%s); board left as it is", e)
            return None
        try:
            inquiries = q(INQUIRY_SQL)
        except Exception:  # noqa: BLE001
            inquiries = []
        try:
            statuses = q(STATUS_SQL)
        except Exception:  # noqa: BLE001
            statuses = []
        try:
            customers = q(CUSTOMER_SQL)
        except Exception:  # noqa: BLE001
            customers = []
        try:
            joblist = q(JOBLIST_SQL)
        except Exception:  # noqa: BLE001
            joblist = []
    finally:
        cn.close()
    return apply_board(build_rows(pm, inquiries, statuses, customers, joblist))
