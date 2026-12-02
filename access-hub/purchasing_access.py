# access-hub/purchasing_access.py
"""
Everything the Hub does to purchase documents in Access: T_PurchasingDocs (header), T_PurchaseDocDetails (lines) and
T_PurchaseDocAttachments (attachment rows), plus the readers the mirror refresh uses. AccessBackend talks ODBC; MemoryBackend is the same
interface for tests.

Narrow on purpose: named, bracketed columns only and every value a parameter; the attachment column T_PurchasingDocs.[Documents] is never
named. A write returns the rows re-read in the same connection (ACE can hide a fresh commit from another connection for a few seconds).
Receiving records written by the inventory phone app (type 6, RCV-...) are never changed here.

DateModified is empty on every row Access itself wrote (its form never stamps it), so the conflict check only catches another Hub save.
T_PurchasingDocs.ModifiedBy is a Number column, so the Hub leaves it alone and writes CreatedBy (text) on a new document only.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime
from typing import Any, Callable, Optional

import purchasing_rules as rules
from contacts_access import ConflictError, NotFound, ReferencedError, SavedNotReread  # noqa: F401  (shared error types)
from email_access import EmailConfigUnavailable  # noqa: F401
from purchasing_rules import PurchaseError  # noqa: F401  (re-exported for callers)

logger = logging.getLogger("hub.purchasing_access")

USER = "Hub (owner)"
DOCS, LINES, FILES = "T_PurchasingDocs", "T_PurchaseDocDetails", "T_PurchaseDocAttachments"

SELECT_SQL = ("SELECT " + ", ".join(f"[{c}]" for c in [rules.COLUMN_OF[k] for k in rules.KEYS]
                                    + ["ID", "DateCreated", "DateModified", "CreatedBy", "ModifiedBy"]) + f" FROM {DOCS}")
LINE_SELECT_SQL = ("SELECT " + ", ".join(f"[{c}]" for c in ["ID", "PurchDoc_ID", "Item_No", "Ext_Price", "DateCreated", "DateModified"]
                                         + [rules.LINE_COLUMN_OF[k] for k in rules.LINE_KEYS]) + f" FROM {LINES}")
_LINE_COL = {**rules.LINE_COLUMN_OF, "item_no": "Item_No", "ext_price": "Ext_Price"}
TOTALS_SQL = f"SELECT [PurchDoc_ID], COUNT(*), SUM([Unit_Price] * [Qty]) FROM {LINES} GROUP BY [PurchDoc_ID]"
ATTACH_COUNTS_SQL = f"SELECT [Doc_ID], COUNT(*) FROM {FILES} GROUP BY [Doc_ID]"
FILE_SELECT_SQL = f"SELECT [ID], [Doc_ID], [FileName], [FilePath] FROM {FILES}"
CONTACT_NAMES_SQL = "SELECT [ID], [Company] FROM T_Contacts"

# Q_Job_List, inline (the back end holds no queries): T_PurchasingDocs.Project_ID stores T_Inquiry.Inquiry_ID and the job name is the
# inquiry's project contact's Company.
JOBS_SQL = ("SELECT [i].[Inquiry_ID], [p].[Company], [c].[Company], [i].[Inquiry_Number] FROM (T_Inquiry AS i "
            "LEFT JOIN T_Contacts AS c ON [i].[Customer_ID] = [c].[ID]) LEFT JOIN T_Contacts AS p ON [i].[Project_ID] = [p].[ID] "
            "WHERE [p].[Company] <> '' ORDER BY [p].[Company], [c].[Company], [i].[Inquiry_Number]")
_COMPANY_SQL = ("SELECT [ID], [Company], [First Name], [Last Name] FROM T_Contacts WHERE [Contact Type] LIKE ? "
                "ORDER BY [Company], [First Name], [Last Name]")


class ReadOnlyDoc(Exception):
    """A receiving record from the inventory phone app: the Hub shows it but never changes it."""


class DuplicateNumber(Exception):
    def __init__(self, matches: list):
        super().__init__("document number already used")
        self.matches = matches


def _s(v) -> str:
    return (str(v) if v is not None else "").strip()


def person(first, last) -> str:
    """Access's name format: [First Name] & IIf(Nz([Last Name],"NA")="NA","",", " & [Last Name])."""
    first, last = _s(first), _s(last)
    return first + (", " + last if last else "")


def _named(r) -> dict:
    return {"id": int(r[0]), "name": _s(r[1]), "description": _s(r[2])}


def _company(r) -> dict:
    return {"id": int(r[0]), "name": _s(r[1]), "contact": person(r[2], r[3])}


# (key, SQL, parameters, row maker). Through ODBC, LIKE takes % (the Access front end's queries use *).
LOOKUPS = (
    ("types", "SELECT [ID], [DocType], [DocTypShortCode], [DocOwner], [FolderName] FROM T_PurchaseDocType ORDER BY [ID]", (),
     lambda r: {"id": int(r[0]), "name": _s(r[1]), "code": _s(r[2]), "owner": _s(r[3]), "folder": _s(r[4])}),
    ("vendors", "SELECT [ID], [Company], [First Name], [Last Name], [E-mail Address] FROM T_Contacts WHERE [Contact Type] = ? "
                "ORDER BY [Company]", ("Vendor",),                                                         # Q_Vendor_List
     lambda r: {"id": int(r[0]), "name": _s(r[1]), "contact": person(r[2], r[3]), "email": _s(r[4])}),
    ("jobs", JOBS_SQL, (), lambda r: {"id": int(r[0]), "name": _s(r[1]), "customer": _s(r[2]), "inquiry_no": _s(r[3])}),
    ("billing", _COMPANY_SQL, ("%Company-Billing%",), _company),                                           # Q_Company_Billing
    ("shipping", _COMPANY_SQL, ("%Company-Shipping%",), _company),                                         # Q_Company_Shipping
    ("employees", "SELECT [ID], [First Name], [Last Name] FROM T_Contacts WHERE [Contact Type] LIKE ? AND [Company] = ? "
                  "AND [Active] = True ORDER BY [First Name], [Last Name]", ("%Employee%", "Chicago BiFold"),  # Q_Employee, never its Password
     lambda r: {"id": int(r[0]), "name": person(r[1], r[2])}),
    ("uoms", "SELECT [ID], [UOM], [Description] FROM T_UOM ORDER BY [UOM]", (), _named),
    ("freight", "SELECT [ID], [IncoTerms], [Description] FROM T_Freight_Terms ORDER BY [IncoTerms]", (), _named),
    ("payment_terms", "SELECT [ID], [Payment Term], [Description] FROM T_PaymentTerms ORDER BY [Payment Term]", (), _named),
)


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    return str(v)


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _conv(kind: str, v):
    if v is None:
        return None
    if kind == "lookup":
        return int(v) or None                   # Access stores 0 for "none" on many old rows
    if kind == "qty":
        return int(v)
    if kind == "price":
        return float(v)
    if kind == "date":
        return _iso(v)
    if isinstance(v, str):
        return v.strip() or None
    return v


def row_from_access(r) -> dict:
    """One selected header row (SELECT_SQL order) as an api-shaped dict."""
    n = len(rules.KEYS)
    out = {k: _conv(rules.KIND[k], v) for k, v in zip(rules.KEYS, r[:n])}
    i, created, modified, created_by, modified_by = r[n:n + 5]
    out.update(id=int(i), date_created=_iso(created), date_modified=_iso(modified), created_by=_s(created_by) or None,
               modified_by=None if modified_by is None else str(modified_by))
    return out


def line_from_access(r) -> dict:
    out = {"id": int(r[0]), "doc_id": None if r[1] is None else int(r[1]), "item_no": None if r[2] is None else int(r[2]),
           "ext_price": None if r[3] is None else float(r[3]), "date_created": _iso(r[4]), "date_modified": _iso(r[5])}
    out.update({k: _conv(rules.LINE_KIND[k], v) for k, v in zip(rules.LINE_KEYS, r[6:])})
    return out


def _file(r) -> dict:
    return {"id": int(r[0]), "doc_id": int(r[1]), "name": _s(r[2]), "path": _s(r[3])}


def _refs(lines: int, files: int, others: int) -> list:
    out = []
    if lines:
        out.append({"where": f"{lines} line{'s' if lines != 1 else ''}; remove them first", "count": lines})
    if files:
        out.append({"where": f"{files} attachment{'s' if files != 1 else ''}; remove them first", "count": files})
    if others:
        out.append({"where": f"Named as the reference PO by {others} other document{'s' if others != 1 else ''}", "count": others})
    return out


def _as_api(values: dict) -> dict:
    return {k: _iso(v) if isinstance(v, datetime) else v for k, v in values.items()}


# ── readers used by the mirror refresh (take an open cursor) ──────────────────────────────────────────────────────

def read_all_docs(cur) -> list:
    cur.execute(SELECT_SQL + " ORDER BY [ID]")
    return [row_from_access(r) for r in cur.fetchall()]


def read_totals(cur) -> dict:
    """{document id: (line count, sum of Unit_Price x Qty)}: the Access form's total (TB_Total)."""
    cur.execute(TOTALS_SQL)
    return {int(d): (int(n), round(float(t or 0), 2)) for d, n, t in cur.fetchall() if d is not None}


def read_all_lines(cur) -> list:
    """Every purchase line (T_PurchaseDocDetails), for the Item list."""
    cur.execute(LINE_SELECT_SQL + " ORDER BY [PurchDoc_ID], [Item_No], [ID]")
    return [line_from_access(r) for r in cur.fetchall()]


def read_attachment_counts(cur) -> dict:
    """{document id: number of attachment rows}; a document with none is absent."""
    cur.execute(ATTACH_COUNTS_SQL)
    return {int(d): int(n) for d, n in cur.fetchall() if d is not None}


def read_lookups(cur, prev: Optional[dict]) -> dict:
    """Every list the card offers. A list that cannot be read keeps its last good copy from `prev`."""
    out = {}
    for key, sql, params, make in LOOKUPS:
        try:
            if params:
                cur.execute(sql, params)
            else:
                cur.execute(sql)
            out[key] = [make(r) for r in cur.fetchall()]
        except Exception as e:  # noqa: BLE001 - keep the last good list
            out[key] = list((prev or {}).get(key) or [])
            logger.info("purchasing lookup %s skipped (%s)", key, e)
    return out


# ── backends ──────────────────────────────────────────────────────────────────────────────────────────────────────

class MemoryBackend:
    """The same interface held in memory, for tests. A line write is all-or-nothing, like the Access transaction."""

    def __init__(self, docs: Optional[dict] = None):
        self.docs = {k: dict(v) for k, v in (docs or {}).items()}
        self.lines: dict = {}
        self.files: dict = {}
        self.down = False
        self.refs_fail = False
        self.fail_lines = False
        self._next = max(self.docs, default=0) + 1
        self._next_line = 1
        self._next_file = 1
        self._tick = 0

    def _check(self):
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")

    def _stamp(self) -> str:
        self._tick += 1
        return f"2026-11-22T09:{self._tick // 60:02d}:{self._tick % 60:02d}"

    def read_doc(self, doc_id):
        self._check()
        r = self.docs.get(int(doc_id))
        return dict(r) if r else None

    def numbers(self):
        self._check()
        return [{"id": r["id"], "doc_type_id": r.get("doc_type_id"), "doc_no": r.get("doc_no")} for r in self.docs.values() if r.get("doc_no")]

    def insert_doc(self, values, user):
        self._check()
        did, self._next = self._next, self._next + 1
        row = {k: None for k in rules.KEYS}
        row.update(_as_api(values))
        stamp = self._stamp()
        row.update(id=did, date_created=stamp, date_modified=stamp, created_by=user, modified_by=None)
        self.docs[did] = row
        return dict(row)

    def update_doc(self, doc_id, values, user):
        self._check()
        self.docs[int(doc_id)].update(_as_api(values), date_modified=self._stamp())
        return dict(self.docs[int(doc_id)])

    def delete_doc(self, doc_id):
        self._check()
        self.docs.pop(int(doc_id), None)

    def references(self, doc_id):
        self._check()
        if self.refs_fail:
            raise RuntimeError("lookup failed")
        did = int(doc_id)
        no = _s((self.docs.get(did) or {}).get("doc_no")).lower()
        others = sum(1 for d in self.docs.values() if no and d["id"] != did and _s(d.get("ref_po")).lower() == no)
        return _refs(sum(1 for ln in self.lines.values() if ln["doc_id"] == did), sum(1 for f in self.files.values() if f["doc_id"] == did), others)

    def list_lines(self, doc_id):
        self._check()
        rows = [dict(ln) for ln in self.lines.values() if ln["doc_id"] == int(doc_id)]
        return sorted(rows, key=lambda ln: (ln.get("item_no") or 0, ln["id"]))

    def save_lines(self, doc_id, deletes, updates, inserts, user):
        self._check()
        if self.fail_lines:
            raise RuntimeError("line write failed")
        stamp = self._stamp()
        for lid in deletes:
            self.lines.pop(int(lid), None)
        for lid, vals in updates.items():
            self.lines[int(lid)].update(_as_api(vals), date_modified=stamp)
        for vals in inserts:
            lid, self._next_line = self._next_line, self._next_line + 1
            row = {k: None for k in rules.LINE_KEYS}
            row.update(item_no=None, ext_price=None)
            row.update(_as_api(vals))
            row.update(id=lid, doc_id=int(doc_id), date_created=stamp, date_modified=stamp)
            self.lines[lid] = row
        self.docs[int(doc_id)]["date_modified"] = stamp
        return dict(self.docs[int(doc_id)]), self.list_lines(doc_id)

    def count_files(self, doc_id):
        self._check()
        return sum(1 for f in self.files.values() if f["doc_id"] == int(doc_id))

    def list_files(self, doc_id):
        self._check()
        return [dict(f) for f in self.files.values() if f["doc_id"] == int(doc_id)]

    def get_file(self, doc_id, file_id):
        self._check()
        f = self.files.get(int(file_id))
        return dict(f) if f and f["doc_id"] == int(doc_id) else None

    def add_file(self, doc_id, name, path):
        self._check()
        fid, self._next_file = self._next_file, self._next_file + 1
        self.files[fid] = {"id": fid, "doc_id": int(doc_id), "name": name, "path": path}
        return dict(self.files[fid])

    def remove_file(self, doc_id, file_id):
        self._check()
        f = self.files.get(int(file_id))
        if f and f["doc_id"] == int(doc_id):
            del self.files[int(file_id)]


class AccessBackend:
    """The real thing: pyodbc against the company database. `conn_factory` lets a test point it at a scratch copy."""

    def __init__(self, conn_factory: Optional[Callable] = None):
        self._factory = conn_factory

    def _conn(self):
        if self._factory:
            return self._factory()
        from access_bridge_test import get_connection
        try:
            return get_connection()
        except Exception as e:  # noqa: BLE001
            raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e

    def _read(self, cur, doc_id) -> Optional[dict]:
        r = cur.execute(SELECT_SQL + " WHERE [ID] = ?", (int(doc_id),)).fetchone()
        return row_from_access(r) if r else None

    def _lines(self, cur, doc_id) -> list:
        cur.execute(LINE_SELECT_SQL + " WHERE [PurchDoc_ID] = ? ORDER BY [Item_No], [ID]", (int(doc_id),))
        return [line_from_access(r) for r in cur.fetchall()]

    def read_doc(self, doc_id):
        conn = self._conn()
        try:
            return self._read(conn.cursor(), doc_id)
        finally:
            conn.close()

    def numbers(self):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT [ID], [DocType_ID], [Doc_No] FROM {DOCS} WHERE [Doc_No] IS NOT NULL")
            return [{"id": int(i), "doc_type_id": t, "doc_no": n} for i, t, n in cur.fetchall()]
        finally:
            conn.close()

    def insert_doc(self, values, user):
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = _now()
            cols = [rules.COLUMN_OF[k] for k in values] + ["DateCreated", "DateModified", "CreatedBy"]
            args = list(values.values()) + [now, now, user]
            cur.execute(f"INSERT INTO {DOCS} ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})", args)
            conn.commit()
            r = cur.execute(f"SELECT MAX([ID]) FROM {DOCS} WHERE [CreatedBy] = ? AND [DateCreated] = ?", (user, now)).fetchone()
            if r is None or r[0] is None:
                raise SavedNotReread(user)
            row = self._read(cur, int(r[0]))
            if row is None:
                raise SavedNotReread(r[0])
            return row
        finally:
            conn.close()

    def update_doc(self, doc_id, values, user):
        """`user` is not written: T_PurchasingDocs.ModifiedBy is a Number column."""
        conn = self._conn()
        try:
            cur = conn.cursor()
            sets = [f"[{rules.COLUMN_OF[k]}] = ?" for k in values] + ["[DateModified] = ?"]
            cur.execute(f"UPDATE {DOCS} SET {', '.join(sets)} WHERE [ID] = ?", (*values.values(), _now(), int(doc_id)))
            conn.commit()
            row = self._read(cur, doc_id)
            if row is None:
                raise NotFound(doc_id)
            return row
        finally:
            conn.close()

    def delete_doc(self, doc_id):
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM {DOCS} WHERE [ID] = ?", (int(doc_id),))
            conn.commit()
        finally:
            conn.close()

    def references(self, doc_id):
        """Lines, attachment rows and other documents naming this one as their RefPO. ANY failing lookup raises (the caller then treats
        the document as in use)."""
        conn = self._conn()
        try:
            cur = conn.cursor()
            did = int(doc_id)
            lines = cur.execute(f"SELECT COUNT(*) FROM {LINES} WHERE [PurchDoc_ID] = ?", (did,)).fetchone()[0]
            files = cur.execute(f"SELECT COUNT(*) FROM {FILES} WHERE [Doc_ID] = ?", (did,)).fetchone()[0]
            r = cur.execute(f"SELECT [Doc_No] FROM {DOCS} WHERE [ID] = ?", (did,)).fetchone()
            no = _s(r[0]) if r else ""
            others = cur.execute(f"SELECT COUNT(*) FROM {DOCS} WHERE [RefPO] = ? AND [ID] <> ?", (no, did)).fetchone()[0] if no else 0
            return _refs(int(lines), int(files), int(others))
        finally:
            conn.close()

    def list_lines(self, doc_id):
        conn = self._conn()
        try:
            return self._lines(conn.cursor(), doc_id)
        finally:
            conn.close()

    def save_lines(self, doc_id, deletes, updates, inserts, user):
        """One transaction: delete, update, insert, stamp the header. Any failure rolls every step back."""
        conn = self._conn()
        try:
            conn.autocommit = False            # the Hub's connection is autocommit; a rollback needs a real transaction
            cur = conn.cursor()
            now, did = _now(), int(doc_id)
            try:
                for lid in deletes:
                    cur.execute(f"DELETE FROM {LINES} WHERE [ID] = ? AND [PurchDoc_ID] = ?", (int(lid), did))
                for lid, vals in updates.items():
                    sets = [f"[{_LINE_COL[k]}] = ?" for k in vals] + ["[DateModified] = ?", "[ModifiedBy] = ?"]
                    cur.execute(f"UPDATE {LINES} SET {', '.join(sets)} WHERE [ID] = ? AND [PurchDoc_ID] = ?",
                                (*vals.values(), now, user, int(lid), did))
                for vals in inserts:
                    cols = ["PurchDoc_ID"] + [_LINE_COL[k] for k in vals] + ["DateCreated", "DateModified", "CreatedBy", "ModifiedBy"]
                    cur.execute(f"INSERT INTO {LINES} ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
                                (did, *vals.values(), now, now, user, user))
                cur.execute(f"UPDATE {DOCS} SET [DateModified] = ? WHERE [ID] = ?", (now, did))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            doc = self._read(cur, did)
            if doc is None:
                raise NotFound(doc_id)
            return doc, self._lines(cur, did)
        finally:
            conn.close()

    def count_files(self, doc_id):
        conn = self._conn()
        try:
            return int(conn.cursor().execute(f"SELECT COUNT(*) FROM {FILES} WHERE [Doc_ID] = ?", (int(doc_id),)).fetchone()[0])
        finally:
            conn.close()

    def list_files(self, doc_id):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(FILE_SELECT_SQL + " WHERE [Doc_ID] = ? ORDER BY [ID]", (int(doc_id),))
            return [_file(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def get_file(self, doc_id, file_id):
        conn = self._conn()
        try:
            r = conn.cursor().execute(FILE_SELECT_SQL + " WHERE [ID] = ? AND [Doc_ID] = ?", (int(file_id), int(doc_id))).fetchone()
            return _file(r) if r else None
        finally:
            conn.close()

    def add_file(self, doc_id, name, path):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(f"INSERT INTO {FILES} ([Doc_ID], [FileName], [FilePath]) VALUES (?, ?, ?)", (int(doc_id), name, path))
            conn.commit()
            r = cur.execute(FILE_SELECT_SQL + f" WHERE [ID] = (SELECT MAX([ID]) FROM {FILES} WHERE [Doc_ID] = ? AND [FilePath] = ?)",
                            (int(doc_id), path)).fetchone()
            if r is None:
                raise SavedNotReread(path)
            return _file(r)
        finally:
            conn.close()

    def remove_file(self, doc_id, file_id):
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM {FILES} WHERE [ID] = ? AND [Doc_ID] = ?", (int(file_id), int(doc_id)))
            conn.commit()
        finally:
            conn.close()


_backend: Any = None


def set_backend(b: Any) -> None:
    global _backend
    _backend = b


def _be(backend: Any = None):
    return backend or _backend or AccessBackend()


# ── service ───────────────────────────────────────────────────────────────────────────────────────────────────────

def require_doc(doc_id: int, *, backend: Any = None) -> dict:
    row = _be(backend).read_doc(doc_id)
    if row is None:
        raise NotFound(doc_id)
    return row


def require_writable(doc_id: int, *, backend: Any = None) -> dict:
    row = require_doc(doc_id, backend=backend)
    if rules.is_receiving(row):
        raise ReadOnlyDoc(doc_id)
    return row


def _all_numbers(be: Any) -> list:
    """Access's numbers plus the mirror's: ACE can hide a fresh commit for a few seconds, so back-to-back saves must still see it."""
    rows = list(be.numbers())
    try:
        from mirror.store import mirror_store
        seen = {int(r["id"]) for r in rows}
        rows += [r for r in mirror_store().purchase_doc_numbers() if int(r["id"]) not in seen]
    except Exception:  # noqa: BLE001 - no mirror yet: Access alone
        pass
    return rows


def next_number(type_id: int, *, today: Optional[date] = None, backend: Any = None) -> str:
    code = rules.NUMBERED_TYPE_IDS.get(int(type_id), "")
    if not code:
        raise PurchaseError({"doc_type_id": "Only purchase orders and quote requests get an automatic number"})
    return rules.next_doc_number(code, [r["doc_no"] for r in _all_numbers(_be(backend))], today)


def _check_number(be: Any, values: dict, current: Optional[dict], force: bool, exclude_id: Optional[int]) -> None:
    """A PO or QR number must be new (vendor documents carry the vendor's own numbers, which may repeat)."""
    type_id = values.get("doc_type_id", (current or {}).get("doc_type_id"))
    no = values.get("doc_no")
    if force or not no or type_id not in rules.NUMBERED_TYPE_IDS:
        return
    if current and _s(current.get("doc_no")).lower() == no.lower():
        return
    dupes = rules.find_duplicates(no, _all_numbers(be), exclude_id)
    if dupes:
        raise DuplicateNumber(dupes)


def _receiving_number(values: dict) -> None:
    if rules.is_receiving(values):
        raise PurchaseError({"doc_no": "RCV- numbers belong to the inventory app's receiving records"})


_WRITE_LOCK = threading.Lock()   # shortcut: per-process only; a second Hub process on the same Access is not covered


def create_doc(payload: dict, *, force: bool = False, backend: Any = None) -> dict:
    with _WRITE_LOCK:
        return _create_doc(payload, force, backend)


def _create_doc(payload: dict, force: bool, backend: Any) -> dict:
    be = _be(backend)
    values = rules.clean(payload)
    if not values.get("status"):
        values["status"] = "Open"
    rules.apply_ref_po(values, {})
    missing = rules.check_required(values)
    if missing:
        raise PurchaseError(missing)
    _receiving_number(values)
    _check_number(be, values, None, force, None)
    return be.insert_doc({k: v for k, v in values.items() if v is not None}, USER)


def _same(kind: str, a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        if kind == "date":
            return str(a)[:10] == str(b)[:10]
        if kind in ("lookup", "qty", "price"):
            return float(a) == float(b)
        return str(a) == str(b)
    except (TypeError, ValueError):
        return False


def _changed_only(payload: dict, current: dict, kinds: dict) -> dict:
    """The payload keys whose value differs from what Access holds. Unchanged legacy values are never re-validated or re-written."""
    out = {}
    for k, v in payload.items():
        if k not in kinds:
            continue
        a = (v.strip() or None) if isinstance(v, str) else v
        if not _same(kinds[k], a, current.get(k)):
            out[k] = v
    return out


def _check_stamp(current: dict, expected_modified: Optional[str]) -> None:
    if (current.get("date_modified") or None) != (expected_modified or None):
        raise ConflictError(current.get("modified_by"), current.get("date_modified"), current)


def update_doc(doc_id: int, payload: dict, *, expected_modified: Optional[str], force: bool = False, backend: Any = None) -> dict:
    be = _be(backend)
    current = require_writable(doc_id, backend=be)
    _check_stamp(current, expected_modified)
    changed = _changed_only(payload, current, rules.KIND)
    if not changed:
        return current
    values = rules.clean(changed)
    rules.apply_ref_po(values, current)
    missing = rules.check_required(values, partial=True)
    if missing:
        raise PurchaseError(missing)
    _receiving_number({**current, **values})
    _check_number(be, values, current, force, int(doc_id))
    return be.update_doc(doc_id, values, USER)


def list_lines(doc_id: int, *, backend: Any = None) -> list:
    return _be(backend).list_lines(doc_id)


def save_lines(doc_id: int, lines: list, *, expected_modified: Optional[str], removed: Optional[list] = None, backend: Any = None) -> tuple:
    """Apply the browser's line changes in one Access transaction and return (header, all lines). `lines` is what the browser holds:
    an item with an `id` is an existing line (only its changed keys need be sent), one without is new. Only ids in `removed` are
    deleted (unknown ids ignored); lines in Access that were neither sent nor removed (added there meanwhile) are left alone. New
    lines get Item_No after the highest existing one; existing lines keep their Item_No slots (reordering swaps them). A failure leaves every old line as it was."""
    with _WRITE_LOCK:
        return _save_lines(doc_id, lines, expected_modified, removed, backend)


def _save_lines(doc_id, lines, expected_modified, removed, backend) -> tuple:
    be = _be(backend)
    current = require_writable(doc_id, backend=be)
    _check_stamp(current, expected_modified)
    have = {ln["id"]: ln for ln in be.list_lines(doc_id)}
    deletes = sorted({int(x) for x in (removed or [])} & set(have))
    next_no = max([int(ln.get("item_no") or 0) for ln in have.values()] + [0])
    # reordering reuses the Item_No slots of the lines that were sent, so it can never collide with lines that were not
    sent = [int(x["id"]) for x in (lines or []) if x and x.get("id") is not None and int(x["id"]) in have and int(x["id"]) not in deletes]
    slots = dict(zip(sent, sorted(int(have[i].get("item_no") or 0) for i in sent)))
    errors, updates, inserts, seen = {}, {}, [], set()
    for i, raw in enumerate(lines or []):
        item = dict(raw or {})
        lid = item.pop("id", None)
        if lid is not None:
            lid = int(lid)
            old = have.get(lid)
            if old is None or lid in seen or lid in deletes:     # deleted meanwhile, sent twice, or sent and removed: screen is out of date
                raise ConflictError(current.get("modified_by"), current.get("date_modified"), current)
            seen.add(lid)
            item = _changed_only(item, old, rules.LINE_KIND)
        try:
            vals = rules.clean_line(item)
        except PurchaseError as e:
            errors.update({f"lines.{i}.{k}": m for k, m in e.fields.items()})
            continue
        missing = rules.check_line(vals, new=lid is None)
        if missing:
            errors.update({f"lines.{i}.{k}": m for k, m in missing.items()})
            continue
        if lid is None:
            vals = {k: v for k, v in vals.items() if v is not None}
            vals.setdefault("part_status", "Open")
            next_no += 1
            vals.update(item_no=next_no, ext_price=rules.ext_price(vals.get("unit_price"), vals.get("qty")))
            inserts.append(vals)
            continue
        if vals and old.get("part_status") not in (None, *rules.STATUSES) and "part_status" not in vals:
            vals["part_status"] = None         # '#N/A' and other odd values are blanked when the line is saved
        if "qty" in vals or "unit_price" in vals:
            vals["ext_price"] = rules.ext_price(vals.get("unit_price", old.get("unit_price")), vals.get("qty", old.get("qty")))
        if slots.get(lid) and old.get("item_no") != slots[lid]:
            vals["item_no"] = slots[lid]
        if vals:
            updates[lid] = vals
    if errors:
        raise PurchaseError(errors)
    if not (deletes or updates or inserts):
        return current, list(have.values())
    return be.save_lines(doc_id, deletes, updates, inserts, USER)


def list_references(doc_id: int, *, backend: Any = None) -> list:
    """What still uses this document. Fails safe: if the check cannot finish, the document counts as in use."""
    be = _be(backend)
    require_doc(doc_id, backend=be)
    try:
        return be.references(doc_id)
    except EmailConfigUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - any failing lookup means we cannot prove it is unused
        logger.warning("reference check for purchase document %s failed: %s", doc_id, e)
        return [{"where": "reference check could not finish", "count": 1}]


def delete_doc(doc_id: int, *, backend: Any = None) -> None:
    be = _be(backend)
    require_writable(doc_id, backend=be)
    refs = list_references(doc_id, backend=be)
    if refs:
        raise ReferencedError(refs)
    be.delete_doc(doc_id)


def count_files(doc_id: int, *, backend: Any = None) -> int:
    return _be(backend).count_files(doc_id)


def list_files(doc_id: int, *, backend: Any = None) -> list:
    return _be(backend).list_files(doc_id)


def get_file(doc_id: int, file_id: int, *, backend: Any = None) -> dict:
    f = _be(backend).get_file(doc_id, file_id)
    if f is None:
        raise NotFound(file_id)
    return f


def add_file(doc_id: int, name: str, path: str, *, backend: Any = None) -> dict:
    be = _be(backend)
    require_writable(doc_id, backend=be)
    return be.add_file(doc_id, name, path)


def remove_file(doc_id: int, file_id: int, *, backend: Any = None) -> None:
    be = _be(backend)
    require_writable(doc_id, backend=be)
    be.remove_file(doc_id, file_id)
