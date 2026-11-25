"""
Everything the Hub does to T_Contacts in Access: add, edit, deactivate, restore, delete (only when nothing refers to the contact), the
duplicate search and the ZIP lookup. The real backend talks ODBC; MemoryBackend is the same interface for tests.

Narrow on purpose: named columns only, never Password / ProfilePicture / Documents (employees_access.py owns the PIN). A write returns the
row re-read in the same connection, so the screen shows what Access really holds (ACE can hide a fresh commit from another connection for
a few seconds).
"""
from __future__ import annotations

import logging
import threading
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
    ("T_PartsVendor", "Vendor_ID"),
    ("T_PurchasingDocs", "Vendor_ID"), ("T_PurchasingDocs", "BillingAddrs_ID"), ("T_PurchasingDocs", "ShippingAddrs_ID"),
    ("T_PurchasingDocs", "CreatedBy_ID"), ("T_PurchasingDocs", "SubmittedBy_ID"), ("T_PurchasingDocs", "ApprovedBy_ID"),
    ("T_MTODocDetails", "RequestedBy_ID"), ("T_MTODocDetails", "PulledBy_ID"), ("T_Followup_Schedules", "Customer_ID"),
    ("T_Timeoff_Balances", "Employee_ID"), ("T_Timeoff_logs", "Employee_ID"), ("T_Timesheet_Weeks", "Employee_ID"),
    ("T_TimeSheetDetails", "Employee_ID"), ("T_TimeSheetDetails", "Project_ID"), ("T_TimeSheetList", "Employee_ID"),
    ("T_TimeSheetClocking", "Employee_ID"), ("T_EmployeeClocking", "Employee_ID"), ("T_YouTube", "Project_ID"),
] + [("T_ProjectManagement", f"[{c}]") for c in (
    "Fabricator", "Drawing Reviewer", "Cutlist Preparer", "Material Allocator", "Fabrication by", "Cutter", "Tester", "Glazer",
    "Packager", "Crater", "Loader")]


DOCS_TABLE = "T_ContactDocAttachments"       # created by the Database Changes tool, never by the Hub; may be absent on an un-upgraded database
_DOCS_FALSE_RECHECK = 60.0                   # seconds before an absent table is looked for again (an upgrade needs no restart)
_docs_table: dict = {"exists": None, "until": 0.0}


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
            r = cur.execute("SELECT @@IDENTITY").fetchone()          # this connection's own new id
            if r is None or not r[0]:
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

    # -- documents (T_ContactDocAttachments; the table is absent until the Database Changes tool has run) ---------------------

    def documents_available(self) -> bool:
        """Whether T_ContactDocAttachments exists. Looked up in the catalog (not by catching a failed query); a yes is remembered for the
        life of the process, a no for a minute."""
        import time
        now = time.monotonic()
        if _docs_table["exists"] or (_docs_table["exists"] is False and now < _docs_table["until"]):
            return bool(_docs_table["exists"])
        conn = self._conn()
        try:
            found = any(True for _ in conn.cursor().tables(table=DOCS_TABLE, tableType="TABLE"))
        finally:
            conn.close()
        _docs_table.update(exists=found, until=now + _DOCS_FALSE_RECHECK)
        return found

    def count_documents(self, cid: int) -> int:
        if not self.documents_available():
            return 0
        conn = self._conn()
        try:
            return int(conn.cursor().execute(f"SELECT COUNT(*) FROM {DOCS_TABLE} WHERE Contact_ID = ?", (int(cid),)).fetchone()[0])
        finally:
            conn.close()

    def list_documents(self, cid: int) -> list:
        if not self.documents_available():
            return []
        conn = self._conn()
        try:
            return [_doc_from_access(r) for r in
                    conn.cursor().execute(_DOC_SELECT + " WHERE Contact_ID = ? ORDER BY ID", (int(cid),)).fetchall()]
        finally:
            conn.close()

    def get_document(self, cid: int, doc_id: int) -> Optional[dict]:
        if not self.documents_available():
            return None
        conn = self._conn()
        try:
            r = conn.cursor().execute(_DOC_SELECT + " WHERE ID = ? AND Contact_ID = ?", (int(doc_id), int(cid))).fetchone()
            return _doc_from_access(r) if r else None
        finally:
            conn.close()

    def add_document(self, cid: int, name: str, path: str, user: str) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = _now()
            cur.execute(f"INSERT INTO {DOCS_TABLE} (Contact_ID, FileName, FilePath, DateAdded, AddedBy) VALUES (?, ?, ?, ?, ?)",
                        (int(cid), name, path, now, user))
            conn.commit()
            r = cur.execute(_DOC_SELECT + " WHERE ID = (SELECT MAX(ID) FROM " + DOCS_TABLE + " WHERE Contact_ID = ? AND FilePath = ?)",
                            (int(cid), path)).fetchone()
            if r is None:
                raise SavedNotReread(path)
            return _doc_from_access(r)
        finally:
            conn.close()

    def remove_document(self, cid: int, doc_id: int) -> None:
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM {DOCS_TABLE} WHERE ID = ? AND Contact_ID = ?", (int(doc_id), int(cid)))
            conn.commit()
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


def _doc_from_access(r) -> dict:
    return {"id": int(r[0]), "contact_id": int(r[1]), "name": (r[2] or "").strip(), "path": (r[3] or "").strip(),
            "added": _iso(r[4]), "added_by": (r[5] or "").strip() or None}


_DOC_SELECT = f"SELECT ID, Contact_ID, FileName, FilePath, DateAdded, AddedBy FROM {DOCS_TABLE}"


class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, rows: Optional[dict] = None):
        self.rows = {k: dict(v) for k, v in (rows or {}).items()}
        self.down = False
        self.zips: dict = {}
        self.refs: dict = {}
        self.refs_fail = False
        self.docs: dict = {}
        self.docs_table = True
        self._next_doc = 1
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

    # -- documents ------------------------------------------------------------------------------------------------------------

    def documents_available(self):
        self._check()
        return self.docs_table

    def count_documents(self, cid):
        self._check()
        return sum(1 for d in self.docs.values() if d["contact_id"] == int(cid)) if self.docs_table else 0

    def list_documents(self, cid):
        self._check()
        return [dict(d) for d in self.docs.values() if d["contact_id"] == int(cid)] if self.docs_table else []

    def get_document(self, cid, doc_id):
        self._check()
        d = self.docs.get(int(doc_id)) if self.docs_table else None
        return dict(d) if d and d["contact_id"] == int(cid) else None

    def add_document(self, cid, name, path, user):
        self._check()
        did, self._next_doc = self._next_doc, self._next_doc + 1
        self.docs[did] = {"id": did, "contact_id": int(cid), "name": name, "path": path, "added": self._stamp(), "added_by": user}
        return dict(self.docs[did])

    def remove_document(self, cid, doc_id):
        self._check()
        d = self.docs.get(int(doc_id))
        if d and d["contact_id"] == int(cid):
            del self.docs[int(doc_id)]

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

_WRITE_LOCK = threading.Lock()   # shortcut: this process only; a second Hub on the same Access is not covered


def create_contact(payload: dict, *, force: bool = False, backend: Any = None) -> dict:
    with _WRITE_LOCK:      # the duplicate check and the insert must not interleave with another create (double-click)
        return _create_contact(payload, force, backend)


def _create_contact(payload: dict, force: bool, backend: Any) -> dict:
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
    """Where this contact is used. Fails safe: if the check cannot finish, the contact counts as in use.
    Attached documents count too; a database without T_ContactDocAttachments simply has none."""
    be = _be(backend)
    row = _require(cid, be)
    try:
        refs = be.references(cid)
        n = be.count_documents(cid)
    except EmailConfigUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - any failing lookup means we cannot prove it is unused
        logger.warning("reference check for contact %s failed: %s", cid, e)
        return [{"where": "reference check could not finish", "count": 1}]
    if n:
        refs.append({"where": f"Has {n} document{'s' if n != 1 else ''}; remove them first or deactivate instead", "count": n})
    if rules.is_person_type(row.get("contact_type")):
        refs.append({"where": "Employee contact", "count": 1})
    return refs


# -- documents (service layer; the file itself is handled by contact_documents / contact_routes) ------------------

def require_contact(cid: int, *, backend: Any = None) -> dict:
    return _require(cid, _be(backend))


def documents_available(*, backend: Any = None) -> bool:
    return bool(_be(backend).documents_available())


def list_documents(cid: int, *, backend: Any = None) -> list:
    be = _be(backend)
    _require(cid, be)
    return be.list_documents(cid)


def get_document(cid: int, doc_id: int, *, backend: Any = None) -> dict:
    d = _be(backend).get_document(cid, doc_id)
    if d is None:
        raise NotFound(doc_id)
    return d


def add_document(cid: int, name: str, path: str, *, backend: Any = None) -> dict:
    return _be(backend).add_document(cid, name, path, USER)


def remove_document(cid: int, doc_id: int, *, backend: Any = None) -> None:
    _be(backend).remove_document(cid, doc_id)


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
