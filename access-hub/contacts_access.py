"""
Everything the Hub does to T_Contacts in Access: add, edit, deactivate, restore, delete (only when nothing refers to the contact), the
duplicate search and the ZIP lookup. The real backend talks ODBC; MemoryBackend is the same interface for tests.

Narrow on purpose: named columns only, never Password / ProfilePicture / Documents (employees_access.py owns the PIN). A write returns the
row re-read in the same connection, so the screen shows what Access really holds (ACE can hide a fresh commit from another connection for
a few seconds).
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

import contacts_rules as rules
from contacts_rules import ContactError  # noqa: F401  (re-exported for callers)
from email_access import EmailConfigUnavailable  # noqa: F401

logger = logging.getLogger("hub.contacts_access")

USER = "Hub (owner)"

_META = {"id": "ID", "active": "Active", "date_created": "DateCreated", "date_modified": "DateModified",
         "created_by": "CreatedBy", "modified_by": "ModifiedBy"}

# Every place in Access that stores a T_Contacts.ID. A contact named here cannot be hard-deleted.
REFERENCE_COLUMNS = [
    ("T_Inquiry", "Customer_ID"), ("T_Inquiry", "Project_ID"), ("T_Inquiry", "Shipping_ID"),
    ("T_MTODocs", "Project_ID"), ("T_MTODocs", "RequestedBy_ID"), ("T_MTODocs", "PulledBy_ID"),
    ("T_PartsVendor", "Vendor_ID"), ("T_PurchasingDocs", "Project_ID"),
    ("T_PurchasingDocs", "Vendor_ID"), ("T_PurchasingDocs", "BillingAddrs_ID"), ("T_PurchasingDocs", "ShippingAddrs_ID"),
    ("T_PurchasingDocs", "CreatedBy_ID"), ("T_PurchasingDocs", "SubmittedBy_ID"), ("T_PurchasingDocs", "ApprovedBy_ID"),
    ("T_MTODocDetails", "RequestedBy_ID"), ("T_MTODocDetails", "PulledBy_ID"), ("T_Followup_Schedules", "Customer_ID"),
    ("T_Timeoff_Balances", "Employee_ID"), ("T_Timeoff_logs", "Employee_ID"), ("T_Timesheet_Weeks", "Employee_ID"),
    ("T_TimeSheetDetails", "Employee_ID"), ("T_TimeSheetDetails", "Project_ID"), ("T_TimeSheetList", "Employee_ID"),
    ("T_TimeSheetClocking", "Employee_ID"), ("T_EmployeeClocking", "Employee_ID"), ("T_YouTube", "Project_ID"),
] + [("T_ProjectManagement", f"[{c}]") for c in (
    "Fabricator", "Drawing Reviewer", "Cutlist Preparer", "Material Allocator", "Fabrication by", "Cutter", "Tester", "Glazer",
    "Packager", "Crater", "Loader")]


class NotFound(Exception):
    pass


class DuplicateError(Exception):
    def __init__(self, matches: list):
        super().__init__("possible duplicate")
        self.matches = matches


class SavedNotReread(Exception):
    """The write went through but the row could not be read back (ACE can hide a fresh commit for a few seconds)."""


class ConflictError(Exception):
    def __init__(self, modified_by: Optional[str], date_modified: Optional[str], current: Optional[dict] = None):
        super().__init__("changed by someone else")
        self.modified_by, self.date_modified, self.current = modified_by, date_modified, current


class ReferencedError(Exception):
    def __init__(self, refs: list):
        super().__init__("contact is in use")
        self.refs = refs


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    return str(v)


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


_SELECT_COLUMNS = [rules.COLUMN_OF[k] for k in rules.KEYS] + [_META[k] for k in _META]
_SELECT_SQL = "SELECT " + ", ".join(f"[{c}]" for c in _SELECT_COLUMNS) + " FROM T_Contacts"
_ID_AT = len(rules.KEYS)          # position of ID in a selected row


def _row_from_access(r) -> dict:
    out = {}
    for key, val in zip(rules.KEYS + list(_META), r):
        if key == "id":
            val = int(val)
        elif key == "active":
            val = bool(val) if val is not None else True
        elif key in ("date_created", "date_modified"):
            val = _iso(val)
        elif key == "credit_limit":
            val = float(val) if val is not None else None
        elif key == "payment_terms":
            val = int(val) if val is not None else None
        elif isinstance(val, str):
            val = val.strip() or None
        out[key] = val
    return out


class AccessBackend:
    """The real thing: pyodbc against the company database."""

    def _conn(self):
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    def _read(self, cur, cid: int) -> Optional[dict]:
        r = cur.execute(_SELECT_SQL + " WHERE ID = ?", (int(cid),)).fetchone()
        return _row_from_access(r) if r else None

    def read_row(self, cid: int) -> Optional[dict]:
        conn = self._conn()
        try:
            return self._read(conn.cursor(), cid)
        finally:
            conn.close()

    def insert(self, values: dict, user: str) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = _now()
            cols = [rules.COLUMN_OF[k] for k, v in values.items() if v is not None]
            args = [v for v in values.values() if v is not None]
            cols += ["Active", "DateCreated", "DateModified", "CreatedBy", "ModifiedBy"]
            args += [True, now, now, user, user]
            cur.execute(f"INSERT INTO T_Contacts ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})", args)
            conn.commit()
            # The ODBC driver does not return the new AutoNumber reliably, so find the row we just made (same pattern as resolvers.py).
            r = cur.execute("SELECT MAX(ID) FROM T_Contacts WHERE CreatedBy = ? AND DateCreated = ?", (user, now)).fetchone()
            if r is None or r[0] is None:
                raise SavedNotReread(user)
            row = self._read(cur, int(r[0]))
            if row is None:
                raise SavedNotReread(r[0])
            return row
        finally:
            conn.close()

    def update(self, cid: int, values: dict, user: str) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            sets = [f"[{rules.COLUMN_OF[k]}] = ?" for k in values] + ["[DateModified] = ?", "[ModifiedBy] = ?"]
            args = list(values.values()) + [_now(), user]
            cur.execute(f"UPDATE T_Contacts SET {', '.join(sets)} WHERE ID = ?", (*args, int(cid)))
            conn.commit()
            row = self._read(cur, cid)
            if row is None:
                raise NotFound(cid)
            return row
        finally:
            conn.close()

    def set_active(self, cid: int, active: bool, user: str) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute("UPDATE T_Contacts SET Active = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                        (bool(active), _now(), user, int(cid)))
            conn.commit()
            row = self._read(cur, cid)
            if row is None:
                raise NotFound(cid)
            return row
        finally:
            conn.close()

    def delete(self, cid: int) -> None:
        conn = self._conn()
        try:
            conn.cursor().execute("DELETE FROM T_Contacts WHERE ID = ?", (int(cid),))
            conn.commit()
        finally:
            conn.close()

    def references(self, cid: int) -> list:
        """Rows elsewhere that hold this ID. ANY failing lookup raises, so the caller treats the contact as in use."""
        conn = self._conn()
        try:
            cur = conn.cursor()
            refs = []
            for table, col in REFERENCE_COLUMNS:
                n = cur.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (int(cid),)).fetchone()[0]
                if n:
                    refs.append({"where": f"{table}.{col.strip('[]')}", "count": int(n)})
            return refs
        finally:
            conn.close()

    def similar(self, company: Optional[str], email: Optional[str]) -> list:
        conn = self._conn()
        try:
            cur = conn.cursor()
            out = {}
            if company:
                for r in cur.execute(_SELECT_SQL + " WHERE Company = ?", (company,)).fetchall():
                    out[int(r[_ID_AT])] = _row_from_access(r)
            if email:
                for r in cur.execute(_SELECT_SQL + " WHERE [E-mail Address] = ?", (email,)).fetchall():
                    out[int(r[_ID_AT])] = _row_from_access(r)
            return list(out.values())
        finally:
            conn.close()

    def zip_lookup(self, zip5: str) -> Optional[dict]:
        conn = self._conn()
        try:
            r = conn.cursor().execute("SELECT TOP 1 Primary_City, State FROM T_Zip WHERE Zip = ?", (float(zip5),)).fetchone()
            return {"city": (r[0] or "").strip(), "state": (r[1] or "").strip()} if r else None
        finally:
            conn.close()


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, rows: Optional[dict] = None):
        self.rows = {k: dict(v) for k, v in (rows or {}).items()}
        self.down = False
        self.zips: dict = {}
        self.refs: dict = {}
        self.refs_fail = False
        self._next = max(self.rows, default=0) + 1
        self._tick = 0

    def _check(self):
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")

    def _stamp(self) -> str:
        self._tick += 1
        return f"2026-11-05T09:{self._tick // 60:02d}:{self._tick % 60:02d}"

    def read_row(self, cid):
        self._check()
        r = self.rows.get(int(cid))
        return dict(r) if r else None

    def insert(self, values, user):
        self._check()
        cid, self._next = self._next, self._next + 1
        row = {k: None for k in rules.KEYS}
        row.update(values)
        stamp = self._stamp()
        row.update(id=cid, active=True, date_created=stamp, date_modified=stamp, created_by=user, modified_by=user)
        self.rows[cid] = row
        return dict(row)

    def update(self, cid, values, user):
        self._check()
        self.rows[int(cid)].update(values, date_modified=self._stamp(), modified_by=user)
        return dict(self.rows[int(cid)])

    def set_active(self, cid, active, user):
        self._check()
        self.rows[int(cid)].update(active=bool(active), date_modified=self._stamp(), modified_by=user)
        return dict(self.rows[int(cid)])

    def delete(self, cid):
        self._check()
        self.rows.pop(int(cid), None)

    def references(self, cid):
        self._check()
        if self.refs_fail:
            raise RuntimeError("lookup failed")
        return list(self.refs.get(int(cid), []))

    def similar(self, company, email):
        self._check()
        e = (email or "").lower()
        return [dict(r) for r in self.rows.values()
                if (company and (r.get("company") or "").lower() == company.lower()) or (e and (r.get("email") or "").lower() == e)]

    def zip_lookup(self, zip5):
        self._check()
        return self.zips.get(zip5)


_backend: Any = None


def set_backend(b: Any) -> None:
    global _backend
    _backend = b


def _be(backend: Any = None):
    return backend or _backend or AccessBackend()


# ── service ────────────────────────────────────────────────────────────────

def create_contact(payload: dict, *, force: bool = False, backend: Any = None) -> dict:
    be = _be(backend)
    values = rules.clean(payload)
    missing = rules.check_required(values, creating=True)
    if missing:
        raise ContactError(missing)
    if not force:
        dupes = rules.find_duplicates(values, be.similar(values.get("company"), values.get("email")))
        if dupes:
            raise DuplicateError(dupes)
    return be.insert({k: v for k, v in values.items() if v is not None}, USER)


def _norm_in(key: str, v: Any) -> Any:
    """A payload or stored value in comparable form: strings stripped, blank -> None, numbers typed when they parse."""
    if isinstance(v, str):
        v = v.strip() or None
    if v is None:
        return None
    try:
        if key == "payment_terms":
            return int(v)
        if key == "credit_limit":
            return float(v)
    except (TypeError, ValueError):
        return v
    return v


def _changed_only(payload: dict, current: dict) -> dict:
    """The payload keys whose value differs from what Access holds. Unchanged legacy values are never re-validated or re-written."""
    return {k: v for k, v in payload.items()
            if k in rules.COLUMN_OF and k not in rules.READ_ONLY_KEYS and _norm_in(k, v) != _norm_in(k, current.get(k))}


def update_contact(cid: int, payload: dict, *, expected_modified: Optional[str], force: bool = False, backend: Any = None) -> dict:
    be = _be(backend)
    current = be.read_row(cid)
    if current is None:
        raise NotFound(cid)
    if (current.get("date_modified") or None) != (expected_modified or None):
        raise ConflictError(current.get("modified_by"), current.get("date_modified"), current)
    changed = _changed_only(payload, current)
    if not changed:
        return current
    values = rules.clean(changed)
    merged = {**current, **values}
    missing = rules.check_required(merged, creating=False)
    if missing:
        raise ContactError(missing)
    if not force and any(k in values for k in ("company", "contact_type", "email")):
        dupes = rules.find_duplicates(merged, be.similar(merged.get("company"), merged.get("email")), exclude_id=int(cid))
        if dupes:
            raise DuplicateError(dupes)
    return be.update(cid, values, USER) if values else current


def _require(cid: int, be) -> dict:
    row = be.read_row(cid)
    if row is None:
        raise NotFound(cid)
    return row


def deactivate(cid: int, *, backend: Any = None) -> dict:
    be = _be(backend)
    _require(cid, be)
    return be.set_active(cid, False, USER)


def restore(cid: int, *, backend: Any = None) -> dict:
    be = _be(backend)
    _require(cid, be)
    return be.set_active(cid, True, USER)


def list_references(cid: int, *, backend: Any = None) -> list:
    """Where this contact is used. Fails safe: if the check cannot finish, the contact counts as in use."""
    be = _be(backend)
    row = _require(cid, be)
    try:
        refs = be.references(cid)
    except EmailConfigUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - any failing lookup means we cannot prove it is unused
        logger.warning("reference check for contact %s failed: %s", cid, e)
        return [{"where": "reference check could not finish", "count": 1}]
    if rules.is_person_type(row.get("contact_type")):
        refs.append({"where": "Employee contact", "count": 1})
    return refs


def delete_contact(cid: int, *, backend: Any = None) -> None:
    be = _be(backend)
    refs = list_references(cid, backend=be)
    if refs:
        raise ReferencedError(refs)
    be.delete(cid)


def lookup_zip(zip5: str, *, backend: Any = None) -> Optional[dict]:
    z = (zip5 or "").strip()
    if not (len(z) == 5 and z.isdigit()):
        return None
    return _be(backend).zip_lookup(z)
