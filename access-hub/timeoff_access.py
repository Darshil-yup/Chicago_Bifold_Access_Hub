"""
Time off lives in Access, not in the Hub.

Access holds the log (T_Timeoff_logs: one row per day, grouped by Request_ID, with the approval status, date and
approver), each worker's yearly balances (T_Timeoff_Balances) and the rules (T_Timeoff_Policy). The Hub only reads
them into a small cache for speed (Timesheet/pto.py) and writes requests, decisions, confirmations and year-end
rows straight back to Access. This module is that Access layer; `MemoryBackend` is the same interface for tests.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Optional

import config

logger = logging.getLogger("hub.timeoff_access")

# timesheet service item -> T_Timeoff_Type.TimeoffType
TYPE_NAME = {"p.t.o.": "PTO", "sick": "Sick", "auth. t.o.": "Autho. Absence", "unpaid": "Unpaid"}
KIND_FROM_TYPE = {"pto": "pto", "sick": "sick", "autho. absence": "auth", "unpaid": "unpaid"}
STATUS_ID = {"pending": 1, "approved": 2, "declined": 3, "revoked": 4}      # T_Timeoff_ApprovalStatus
STATUS_NAME = {v: k for k, v in STATUS_ID.items()}
FULL_DAY_HOURS = 8.0


class TimeOffUnavailable(RuntimeError):
    """Access cannot be reached or does not have the time-off tables yet."""


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.isoformat(timespec="seconds")
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


def _day(v: Any) -> Optional[str]:
    return _iso(v)[:10] if v is not None else None


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise TimeOffUnavailable(f"Access is not reachable: {e}") from e

    @staticmethod
    def _lookup(cur, table: str, col: str, name: str) -> Optional[int]:
        row = cur.execute(f"SELECT ID FROM [{table}] WHERE [{col}] = ?", (name,)).fetchone()
        return int(row[0]) if row else None

    def read_snapshot(self) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            try:
                staff = [
                    {"contact_id": int(r[0]), "name": " ".join(x for x in ((r[1] or "").strip(), (r[2] or "").strip()) if x),
                     "hire_date": _day(r[3]), "prior_years": float(r[4] or 0), "status": "Active" if r[5] in (None, True, 1) else "Inactive"}
                    for r in cur.execute(
                        "SELECT ID, [First Name], [Last Name], [Joining Date], [Previous Service Years], Active FROM T_Contacts "
                        "WHERE ID IN (SELECT Employee_ID FROM T_Timeoff_Balances) OR ID IN (SELECT Employee_ID FROM T_Timeoff_logs)"
                    ).fetchall()]
                balances = [
                    {"contact_id": int(r[0]), "year": int(r[1]), "beginning": float(r[2] or 0), "worked_before": float(r[3] or 0),
                     "counted_from": _day(r[4]), "ending": None if r[5] is None else float(r[5]), "confirmed_date": _iso(r[6])}
                    for r in cur.execute(
                        "SELECT Employee_ID, BalanceYear, Beginning_Balance, Hours_Worked_Before, Counted_From, Ending_Balance, "
                        "Confirmed_Date FROM T_Timeoff_Balances").fetchall()]
                logs = [
                    {"access_id": int(r[0]), "contact_id": int(r[1]), "absence": r[2], "type": r[3], "day": _day(r[4]),
                     "hours": float(r[5] or 0), "notes": r[6] or "", "status": (r[7] or "Approved").strip().lower(),
                     "approval_date": _iso(r[8]), "approved_by": r[9] or "", "request_id": None if r[10] is None else int(r[10]),
                     "requested_by": r[11] or "", "created_at": _iso(r[12])}
                    for r in cur.execute(
                        "SELECT l.ID, l.Employee_ID, a.AbsenceType, t.TimeoffType, l.Timeoff_Date, l.[Hours], l.Notes, "
                        "s.ApprovalStatus, l.ApprovalDate, l.Approved_by, l.Request_ID, l.CreatedBy, l.DateCreated "
                        "FROM ((T_Timeoff_logs AS l LEFT JOIN T_Timeoff_AbsenceType AS a ON l.AbsenceType_ID = a.ID) "
                        "LEFT JOIN T_Timeoff_Type AS t ON l.TimeoffType_ID = t.ID) "
                        "LEFT JOIN T_Timeoff_ApprovalStatus AS s ON l.ApprovalStatus_ID = s.ID").fetchall()]
                policy = {str(r[0]): {"value": None if r[1] is None else float(r[1]), "text": r[2]}
                          for r in cur.execute("SELECT PolicyName, PolicyValue, PolicyText FROM T_Timeoff_Policy").fetchall()}
            except Exception as e:  # noqa: BLE001 - the time-off upgrade has not been applied to this database
                raise TimeOffUnavailable(f"The time-off tables are not in this Access database yet: {e}") from e
            return {"staff": staff, "balances": balances, "logs": logs, "policy": policy}
        finally:
            conn.close()

    def create_request(self, contact_id: int, item: str, days: list[tuple[str, float]], reason: str, requested_by: str) -> int:
        conn = self._conn()
        try:
            cur = conn.cursor()
            type_id = self._lookup(cur, "T_Timeoff_Type", "TimeoffType", TYPE_NAME.get(item.strip().lower(), ""))
            top = cur.execute("SELECT MAX(Request_ID) FROM T_Timeoff_logs").fetchone()[0]
            request_id = int(top or 0) + 1
            now = datetime.now().replace(microsecond=0)
            for d, hours in days:
                cur.execute(
                    "INSERT INTO T_Timeoff_logs (Employee_ID, TimeoffType_ID, Timeoff_Date, [Hours], Notes, ApprovalStatus_ID, "
                    "Request_ID, DateCreated, CreatedBy) VALUES (?,?,?,?,?,?,?,?,?)",
                    (int(contact_id), type_id, datetime.fromisoformat(d), float(hours), (reason or "")[:255], STATUS_ID["pending"],
                     request_id, now, (requested_by or "")[:60]))
            conn.commit()
            return request_id
        finally:
            conn.close()

    def _ensure_revoked_status(self, cur) -> None:
        if cur.execute("SELECT COUNT(*) FROM T_Timeoff_ApprovalStatus WHERE ID = ?", (STATUS_ID["revoked"],)).fetchone()[0] == 0:
            cur.execute("INSERT INTO T_Timeoff_ApprovalStatus (ID, ApprovalStatus) VALUES (?, ?)", (STATUS_ID["revoked"], "Revoked"))

    def contact_email(self, contact_id: int) -> str:
        """The e-mail address on a person's contact in Access ('' when there is none)."""
        conn = self._conn()
        try:
            row = conn.cursor().execute("SELECT [E-mail Address] FROM T_Contacts WHERE ID = ?", (int(contact_id),)).fetchone()
            return (row[0] or "").strip() if row else ""
        finally:
            conn.close()

    def revoke_days(self, request_id: int, days: list, by: str, when: datetime, reason: str = "",
                    statuses: tuple = ("approved",)) -> int:
        """
        Give back days of a request. The rows stay in the log with status Revoked (so there is a record and the balance simply
        no longer counts them). By default only approved days are revoked; `statuses` also allows waiting and declined ones. The
        Revoked status row is added to the lookup if the database was upgraded before it existed.
        """
        conn = self._conn()
        try:
            cur = conn.cursor()
            self._ensure_revoked_status(cur)
            wanted = set(days)
            n = 0
            ids = [STATUS_ID[x] for x in statuses]
            for rid, day, notes in cur.execute("SELECT ID, Timeoff_Date, Notes FROM T_Timeoff_logs WHERE Request_ID = ? AND ApprovalStatus_ID IN (%s)"
                                               % ",".join("?" * len(ids)), (int(request_id), *ids)).fetchall():
                if _day(day) not in wanted:
                    continue
                note = ((notes or "") + " [revoked by " + by + (": " + reason if reason else "") + "]")[:255]
                cur.execute("UPDATE T_Timeoff_logs SET ApprovalStatus_ID = ?, Notes = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                            (STATUS_ID["revoked"], note, when, by[:60], int(rid)))
                n += 1
            conn.commit()
            return n
        finally:
            conn.close()

    def edit_request(self, request_id: int, item: str, days: list, reason: str, by: str, when: datetime) -> int:
        """
        A manager changes a request in place: same Request_ID and the same decision, new type, days and hours. A day that stays is updated,
        a day that goes is kept as Revoked (a record of what it was), a new day is added with the request's own status. Returns the number
        of rows touched (0 = nothing to edit).
        """
        conn = self._conn()
        try:
            cur = conn.cursor()
            live = [STATUS_ID[x] for x in ("pending", "approved", "declined")]
            rows = cur.execute("SELECT ID, Employee_ID, Timeoff_Date, Notes, ApprovalStatus_ID, ApprovalDate, Approved_by, CreatedBy, DateCreated "
                               "FROM T_Timeoff_logs WHERE Request_ID = ? AND ApprovalStatus_ID IN (?,?,?)", (int(request_id), *live)).fetchall()
            if not rows:
                return 0
            self._ensure_revoked_status(cur)
            type_id = self._lookup(cur, "T_Timeoff_Type", "TimeoffType", TYPE_NAME.get(item.strip().lower(), ""))
            status_id, employee_id = int(rows[0][4]), int(rows[0][1])
            approval_date, approved_by, created_by, created_at = rows[0][5], rows[0][6], rows[0][7], rows[0][8]
            wanted = {d: float(h) for d, h in days}
            note_in = (reason or "").strip()
            n = 0

            def absence(h: float) -> Optional[int]:
                if status_id != STATUS_ID["approved"]:
                    return None
                return self._lookup(cur, "T_Timeoff_AbsenceType", "AbsenceType", "Partial Day" if h < FULL_DAY_HOURS else "Approved")

            seen = set()
            for rid, _emp, day, notes, _st, _ad, _ab, _cb, _dc in rows:
                key = _day(day)
                if key in wanted:
                    seen.add(key)
                    cur.execute("UPDATE T_Timeoff_logs SET TimeoffType_ID = ?, [Hours] = ?, Notes = ?, AbsenceType_ID = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                                (type_id, wanted[key], (note_in or notes or "")[:255], absence(wanted[key]), when, by[:60], int(rid)))
                else:
                    cur.execute("UPDATE T_Timeoff_logs SET ApprovalStatus_ID = ?, Notes = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                                (STATUS_ID["revoked"], ((notes or "") + " [day removed by " + by + "]")[:255], when, by[:60], int(rid)))
                n += 1
            for day, hours in wanted.items():
                if day in seen:
                    continue
                cur.execute("INSERT INTO T_Timeoff_logs (Employee_ID, TimeoffType_ID, AbsenceType_ID, Timeoff_Date, [Hours], Notes, ApprovalStatus_ID, "
                            "ApprovalDate, Approved_by, Request_ID, DateCreated, CreatedBy) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (employee_id, type_id, absence(hours), datetime.fromisoformat(day), hours, note_in[:255], status_id,
                             approval_date, approved_by, int(request_id), created_at or when, (created_by or by)[:60]))
                n += 1
            conn.commit()
            return n
        finally:
            conn.close()

    def delete_request(self, request_id: int) -> int:
        """Remove a request nobody has decided yet (the worker changed or cancelled it). Decided requests are never touched."""
        conn = self._conn()
        try:
            cur = conn.cursor()
            n = cur.execute("DELETE FROM T_Timeoff_logs WHERE Request_ID = ? AND ApprovalStatus_ID = ?",
                            (int(request_id), STATUS_ID["pending"])).rowcount
            conn.commit()
            return int(n or 0)
        finally:
            conn.close()

    def set_request_status(self, request_id: int, status: str, by: str, when: datetime) -> int:
        conn = self._conn()
        try:
            cur = conn.cursor()
            rows = cur.execute("SELECT ID, [Hours] FROM T_Timeoff_logs WHERE Request_ID = ? AND ApprovalStatus_ID = ?",
                               (int(request_id), STATUS_ID["pending"])).fetchall()
            for rid, hours in rows:
                absence = None
                if status == "approved":
                    absence = self._lookup(cur, "T_Timeoff_AbsenceType", "AbsenceType",
                                           "Partial Day" if float(hours or 0) < FULL_DAY_HOURS else "Approved")
                cur.execute("UPDATE T_Timeoff_logs SET ApprovalStatus_ID = ?, ApprovalDate = ?, Approved_by = ?, AbsenceType_ID = ?, "
                            "DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                            (STATUS_ID[status], when, by[:60], absence, when, by[:60], int(rid)))
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    def upsert_balance(self, contact_id: int, year: int, **fields) -> None:
        cols = {"beginning": "Beginning_Balance", "worked_before": "Hours_Worked_Before", "counted_from": "Counted_From",
                "ending": "Ending_Balance", "confirmed_date": "Confirmed_Date"}
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = datetime.now().replace(microsecond=0)
            row = cur.execute("SELECT ID FROM T_Timeoff_Balances WHERE Employee_ID = ? AND BalanceYear = ?",
                              (int(contact_id), int(year))).fetchone()
            vals = {cols[k]: (datetime.fromisoformat(v) if k in ("counted_from", "confirmed_date") and isinstance(v, str) else v)
                    for k, v in fields.items() if k in cols}
            if row:
                if vals:
                    sets = ", ".join(f"[{c}] = ?" for c in vals)
                    cur.execute(f"UPDATE T_Timeoff_Balances SET {sets}, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                                (*vals.values(), now, "Hub", int(row[0])))
            else:
                names = ["Employee_ID", "BalanceYear", *vals.keys(), "DateCreated", "CreatedBy"]
                cur.execute(f"INSERT INTO T_Timeoff_Balances ({', '.join('[' + n + ']' for n in names)}) "
                            f"VALUES ({', '.join('?' * len(names))})",
                            (int(contact_id), int(year), *vals.values(), now, "Hub"))
            conn.commit()
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory: for tests, and for running the Hub with no Access at hand."""

    def __init__(self, snapshot: Optional[dict] = None):
        s = snapshot or {}
        self.staff = list(s.get("staff", []))
        self.balances = [dict(b) for b in s.get("balances", [])]
        self.logs = [dict(l) for l in s.get("logs", [])]
        self.policy = dict(s.get("policy", {}))
        self.emails = dict(s.get("emails", {}))                # contact id -> e-mail address
        self._next_log = max([l.get("access_id", 0) for l in self.logs] + [0]) + 1

    def contact_email(self, contact_id) -> str:
        return (self.emails.get(contact_id) or "").strip()

    def read_snapshot(self) -> dict:
        return {"staff": [dict(x) for x in self.staff], "balances": [dict(b) for b in self.balances],
                "logs": [dict(l) for l in self.logs], "policy": dict(self.policy)}

    def create_request(self, contact_id, item, days, reason, requested_by) -> int:
        rid = max([l.get("request_id") or 0 for l in self.logs] + [0]) + 1
        for d, hours in days:
            self.logs.append({"access_id": self._next_log, "contact_id": contact_id, "absence": None,
                              "type": TYPE_NAME.get(item.strip().lower(), item), "day": d, "hours": float(hours), "notes": reason,
                              "status": "pending", "approval_date": None, "approved_by": "", "request_id": rid,
                              "requested_by": requested_by, "created_at": datetime.now().isoformat(timespec="seconds")})
            self._next_log += 1
        return rid

    def revoke_days(self, request_id, days, by, when, reason="", statuses=("approved",)) -> int:
        n = 0
        for l in self.logs:
            if l.get("request_id") == request_id and l["status"] in statuses and l["day"] in set(days):
                l.update(status="revoked", notes=((l.get("notes") or "") + " [revoked by " + by + (": " + reason if reason else "") + "]")[:255])
                n += 1
        return n

    def edit_request(self, request_id, item, days, reason, by, when) -> int:
        live = [l for l in self.logs if l.get("request_id") == request_id and l["status"] in ("pending", "approved", "declined")]
        if not live:
            return 0
        head = live[0]
        wanted = {d: float(h) for d, h in days}
        note_in = (reason or "").strip()
        n, seen = 0, set()
        for l in live:
            if l["day"] in wanted:
                seen.add(l["day"])
                l.update(type=TYPE_NAME.get(item.strip().lower(), item), hours=wanted[l["day"]], notes=(note_in or l.get("notes") or "")[:255],
                         absence=(("Partial Day" if wanted[l["day"]] < FULL_DAY_HOURS else "Approved") if l["status"] == "approved" else None))
            else:
                l.update(status="revoked", notes=((l.get("notes") or "") + " [day removed by " + by + "]")[:255])
            n += 1
        for day, hours in wanted.items():
            if day in seen:
                continue
            self.logs.append({"access_id": self._next_log, "contact_id": head["contact_id"], "type": TYPE_NAME.get(item.strip().lower(), item),
                              "day": day, "hours": hours, "notes": note_in[:255], "status": head["status"], "approval_date": head.get("approval_date"),
                              "approved_by": head.get("approved_by", ""), "request_id": request_id, "requested_by": head.get("requested_by", ""),
                              "created_at": head.get("created_at"),
                              "absence": (("Partial Day" if hours < FULL_DAY_HOURS else "Approved") if head["status"] == "approved" else None)})
            self._next_log += 1
            n += 1
        return n

    def delete_request(self, request_id) -> int:
        before = len(self.logs)
        self.logs = [l for l in self.logs if not (l.get("request_id") == request_id and l["status"] == "pending")]
        return before - len(self.logs)

    def set_request_status(self, request_id, status, by, when) -> int:
        n = 0
        for l in self.logs:
            if l.get("request_id") == request_id and l["status"] == "pending":
                l.update(status=status, approved_by=by, approval_date=_iso(when),
                         absence=("Partial Day" if l["hours"] < FULL_DAY_HOURS else "Approved") if status == "approved" else None)
                n += 1
        return n

    def upsert_balance(self, contact_id, year, **fields) -> None:
        for b in self.balances:
            if b["contact_id"] == contact_id and b["year"] == year:
                b.update({k: v for k, v in fields.items()})
                return
        row = {"contact_id": contact_id, "year": year, "beginning": 0.0, "worked_before": 0.0, "counted_from": None,
               "ending": None, "confirmed_date": None}
        row.update(fields)
        self.balances.append(row)


_override = None


def set_backend(backend) -> None:
    """Tests (and nothing else) swap the Access layer."""
    global _override
    _override = backend


def get_backend(for_write: bool = False):
    """The Access layer, or None when this Hub has no Access database configured."""
    if _override is not None:
        return _override
    if not config.ACCESS_DB_PATH:
        return None
    if for_write and not config.TS_WRITE_THROUGH:
        return None
    return AccessBackend()


def approver_name() -> str:
    """Who is named in Approved_by: T_Timeoff_Policy.Approver_Name (set in Access), else a generic label."""
    try:
        from Timesheet import db as tdb
        c = tdb.get_connection()
        try:
            row = c.execute("SELECT text FROM pto_policy WHERE name = 'Approver_Name'").fetchone()
        finally:
            c.close()
        if row and (row["text"] or "").strip():
            return row["text"].strip()[:60]
    except Exception:  # noqa: BLE001
        pass
    return "Hub manager"


def sync_cache(today: Optional[date] = None) -> Optional[dict]:
    """
    Read the time-off tables from Access into the Hub's cache, then make sure each worker has a row for the
    current year (writing the year-end rollover back to Access if it does not). Returns a summary, or None when
    there is no Access (or no time-off tables yet), in which case the cache is left as it is.
    """
    backend = get_backend()
    if backend is None:
        return None
    from Timesheet import pto
    try:
        snapshot = backend.read_snapshot()
    except TimeOffUnavailable as e:
        logger.info("time-off sync skipped: %s", e)
        return None
    pto.load_snapshot(snapshot)
    wrote = pto.ensure_rollover(get_backend(for_write=True), today)
    if wrote:
        pto.load_snapshot(backend.read_snapshot())
    return {"staff": len(snapshot["staff"]), "log_rows": len(snapshot["logs"]), "rollover_rows": wrote}
