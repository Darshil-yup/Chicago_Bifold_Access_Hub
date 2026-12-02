# access-hub/parts_access.py
"""
Everything the Hub does to T_Parts in Access: add, edit, discontinue, restore, delete (only when nothing refers to the part), the
documents rows in T_PartDocAttachments, and the readers the mirror refresh uses. The real backend talks ODBC; MemoryBackend is the same
interface for tests.

Narrow on purpose: named columns only, never the attachment columns PartPicture (read only) or Documents. A write returns the row
re-read in the same connection, so the screen shows what Access really holds (ACE can hide a fresh commit from another connection
for a few seconds).
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

import parts_rules as rules
from contacts_access import ConflictError, NotFound, ReferencedError, SavedNotReread  # noqa: F401  (shared error types)
from email_access import EmailConfigUnavailable  # noqa: F401
from parts_rules import PartError  # noqa: F401  (re-exported for callers)

logger = logging.getLogger("hub.parts_access")

USER = "Hub (owner)"
_META = ("id", "discontinued", "part_picture", "date_created", "date_modified", "created_by", "modified_by")
_META_COL = {"id": "ID", "discontinued": "Discontinued", "part_picture": "PartPicture", "date_created": "DateCreated",
             "date_modified": "DateModified", "created_by": "CreatedBy", "modified_by": "ModifiedBy"}
SELECT_COLUMNS = [rules.COLUMN_OF[k] for k in rules.KEYS] + [_META_COL[k] for k in _META]
SELECT_SQL = "SELECT " + ", ".join(f"[{c}]" for c in SELECT_COLUMNS) + " FROM T_Parts"

# Every place in Access that stores a T_Parts.ID. A part named here cannot be hard-deleted.
REFERENCE_COLUMNS = [("T_PurchaseDocDetails", "Part_ID"), ("T_MTODocDetails", "Part_ID"), ("T_InventoryLog", "Part_ID")]
DOCS_TABLE = "T_PartDocAttachments"


class DuplicateNumber(Exception):
    def __init__(self, matches: list):
        super().__init__("part number already used")
        self.matches = matches


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    return str(v)


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def row_from_access(r) -> dict:
    """One selected row (SELECT_COLUMNS order) as an api-shaped dict."""
    out = {}
    for key, val in zip(rules.KEYS + list(_META), r):
        kind = rules._KIND.get(key)
        if key == "id":
            val = int(val)
        elif key == "discontinued":
            val = str(val or "").strip().lower() == "yes"
        elif key in ("date_created", "date_modified"):
            val = _iso(val)
        elif kind == "lookup":
            val = rules.decode_lookup(val)
        elif kind == "money":
            val = float(val) if val is not None else None
        elif kind == "int":
            val = int(val) if val is not None else None
        elif isinstance(val, str):
            val = val.strip() or None
        out[key] = val
    return out


# ── readers used by the mirror refresh (take an open cursor) ──────────────────────────────────────────────────────

def read_all_rows(cur) -> list:
    cur.execute(SELECT_SQL + " ORDER BY [ID]")
    return [row_from_access(r) for r in cur.fetchall()]


def invoice_prices(cur, today: Optional[date] = None) -> dict:
    """{part id: Max(Round(Unit_Price))} over vendor-invoice lines of the last PRICE_WINDOW_DAYS days."""
    today = today or date.today()
    cur.execute(
        "SELECT [d].[Part_ID], [d].[Unit_Price] FROM T_PurchaseDocDetails AS d INNER JOIN T_PurchasingDocs AS p ON [p].[ID] = [d].[PurchDoc_ID] "
        "WHERE [p].[DocType_ID] = ? AND [p].[Created_Date] >= ? AND [p].[Created_Date] <= ?",
        (rules.VENDOR_INVOICE_DOCTYPE_ID, datetime.combine(today - timedelta(days=rules.PRICE_WINDOW_DAYS), datetime.min.time()),
         datetime.combine(today, datetime.max.time().replace(microsecond=0))))
    by: dict = {}
    for pid, price in cur.fetchall():
        if pid is not None and price is not None:
            by.setdefault(int(pid), []).append(float(price))
    return {pid: rules.invoice_unit_price(v) for pid, v in by.items()}


FINISH_SQL = ("SELECT [ID], [FINISH], [COLOR], [DESCRIPTION], [MULTIPLIER], [WARRANTY], [STD_WARRANTY], [EXTENDED_WARRANTY], [TUBELITE_SETUP_COST] "
              "FROM Tbl_Metal_Finish ORDER BY [ID]")


def read_finishes(path: str) -> list:
    """The finish list from DnM DB.accdb, opened read-only. Raises when the file cannot be opened."""
    import pyodbc
    conn = pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={path};ReadOnly=1;")
    try:
        cur = conn.cursor()
        cur.execute(FINISH_SQL)
        out = []
        for r in cur.fetchall():
            out.append({"id": int(r[0]), "code": (r[1] or "").strip(), "color": (r[2] or "").strip(), "description": (r[3] or "").strip(),
                        "multiplier": float(r[4]) if r[4] is not None else None, "warranty": (r[5] or "").strip(),
                        "std_warranty": (r[6] or "").strip(),
                        "extended_warranty": float(r[7]) if isinstance(r[7], (int, float)) else None,
                        "tubelite_setup_cost": float(r[8]) if r[8] is not None else None})
        return out
    finally:
        conn.close()


# ── backends ──────────────────────────────────────────────────────────────────────────────────────────────────────

class MemoryBackend:
    """The same interface held in memory, for tests."""

    def __init__(self, rows: Optional[dict] = None):
        self.rows = {k: dict(v) for k, v in (rows or {}).items()}
        self.down = False
        self.refs: dict = {}
        self.refs_fail = False
        self.price_rows: dict = {}
        self.docs: dict = {}
        self._next_doc = 1
        self._next = max(self.rows, default=0) + 1
        self._tick = 0

    def _check(self):
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")

    def _stamp(self) -> str:
        self._tick += 1
        return f"2026-11-21T09:{self._tick // 60:02d}:{self._tick % 60:02d}"

    def read_row(self, pid):
        self._check()
        r = self.rows.get(int(pid))
        return dict(r) if r else None

    def numbers(self):
        self._check()
        return [{"id": r["id"], "cbf_part_no": r.get("cbf_part_no")} for r in self.rows.values()]

    def insert(self, values, user):
        self._check()
        pid, self._next = self._next, self._next + 1
        row = {k: None for k in rules.KEYS}
        row.update(values)
        stamp = self._stamp()
        row.update(id=pid, discontinued=False, part_picture=None, date_created=stamp, date_modified=stamp, created_by=user, modified_by=user)
        self.rows[pid] = row
        return dict(row)

    def update(self, pid, values, user):
        self._check()
        self.rows[int(pid)].update(values, date_modified=self._stamp(), modified_by=user)
        return dict(self.rows[int(pid)])

    def set_discontinued(self, pid, flag, user):
        self._check()
        self.rows[int(pid)].update(discontinued=bool(flag), date_modified=self._stamp(), modified_by=user)
        return dict(self.rows[int(pid)])

    def delete(self, pid):
        self._check()
        self.rows.pop(int(pid), None)

    def references(self, pid):
        self._check()
        if self.refs_fail:
            raise RuntimeError("lookup failed")
        return list(self.refs.get(int(pid), []))

    def price_history(self, pid):
        self._check()
        return [dict(r) for r in self.price_rows.get(int(pid), [])]

    # documents (T_PartDocAttachments is keyed by the CBF part number)
    def count_documents(self, cbf):
        self._check()
        return sum(1 for d in self.docs.values() if d["part_no"] == cbf)

    def list_documents(self, cbf):
        self._check()
        return [dict(d) for d in self.docs.values() if d["part_no"] == cbf]

    def get_document(self, cbf, doc_id):
        self._check()
        d = self.docs.get(int(doc_id))
        return dict(d) if d and d["part_no"] == cbf else None

    def add_document(self, cbf, name, path):
        self._check()
        did, self._next_doc = self._next_doc, self._next_doc + 1
        self.docs[did] = {"id": did, "part_no": cbf, "name": name, "path": path}
        return dict(self.docs[did])

    def remove_document(self, cbf, doc_id):
        self._check()
        d = self.docs.get(int(doc_id))
        if d and d["part_no"] == cbf:
            del self.docs[int(doc_id)]

    def rename_documents(self, old, new):
        self._check()
        for d in self.docs.values():
            if d["part_no"] == old:
                d["part_no"] = new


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

    def _read(self, cur, pid: int) -> Optional[dict]:
        r = cur.execute(SELECT_SQL + " WHERE [ID] = ?", (int(pid),)).fetchone()
        return row_from_access(r) if r else None

    def read_row(self, pid):
        conn = self._conn()
        try:
            return self._read(conn.cursor(), pid)
        finally:
            conn.close()

    def numbers(self):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute("SELECT [ID], [CBFPartNumber] FROM T_Parts WHERE [CBFPartNumber] IS NOT NULL")
            return [{"id": int(i), "cbf_part_no": n} for i, n in cur.fetchall()]
        finally:
            conn.close()

    def insert(self, values, user):
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = _now()
            cols = [rules.COLUMN_OF[k] for k, v in values.items() if v is not None]
            args = [v for v in values.values() if v is not None]
            cols += ["Discontinued", "DateCreated", "DateModified", "CreatedBy", "ModifiedBy"]
            args += ["No", now, now, user, user]
            cur.execute(f"INSERT INTO T_Parts ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})", args)
            conn.commit()
            r = cur.execute("SELECT MAX([ID]) FROM T_Parts WHERE [CreatedBy] = ? AND [DateCreated] = ?", (user, now)).fetchone()
            if r is None or r[0] is None:
                raise SavedNotReread(user)
            row = self._read(cur, int(r[0]))
            if row is None:
                raise SavedNotReread(r[0])
            return row
        finally:
            conn.close()

    def update(self, pid, values, user):
        conn = self._conn()
        try:
            cur = conn.cursor()
            sets = [f"[{rules.COLUMN_OF[k]}] = ?" for k in values] + ["[DateModified] = ?", "[ModifiedBy] = ?"]
            cur.execute(f"UPDATE T_Parts SET {', '.join(sets)} WHERE [ID] = ?", (*values.values(), _now(), user, int(pid)))
            conn.commit()
            row = self._read(cur, pid)
            if row is None:
                raise NotFound(pid)
            return row
        finally:
            conn.close()

    def set_discontinued(self, pid, flag, user):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute("UPDATE T_Parts SET [Discontinued] = ?, [DateModified] = ?, [ModifiedBy] = ? WHERE [ID] = ?",
                        ("Yes" if flag else "No", _now(), user, int(pid)))
            conn.commit()
            row = self._read(cur, pid)
            if row is None:
                raise NotFound(pid)
            return row
        finally:
            conn.close()

    def delete(self, pid):
        conn = self._conn()
        try:
            conn.cursor().execute("DELETE FROM T_Parts WHERE [ID] = ?", (int(pid),))
            conn.commit()
        finally:
            conn.close()

    def references(self, pid):
        """Rows elsewhere that hold this ID. ANY failing lookup raises, so the caller treats the part as in use."""
        conn = self._conn()
        try:
            cur = conn.cursor()
            refs = []
            for table, col in REFERENCE_COLUMNS:
                n = cur.execute(f"SELECT COUNT(*) FROM {table} WHERE [{col}] = ?", (int(pid),)).fetchone()[0]
                if n:
                    refs.append({"where": f"{table}.{col}", "count": int(n)})
            return refs
        finally:
            conn.close()

    def price_history(self, pid):
        """Every purchase line for this part with its document, newest first. Read only; Unit_Price is 0 on unpriced documents (PO, packing list)."""
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute("SELECT h.[ID], h.[DocType_ID], t.[DocTypShortCode], t.[DocType], h.[Doc_No], h.[Created_Date], h.[DocStatus], "
                        "d.[Qty], d.[Unit_Price], h.[Vendor_ID] "
                        "FROM (T_PurchaseDocDetails AS d INNER JOIN T_PurchasingDocs AS h ON h.[ID] = d.[PurchDoc_ID]) "
                        "INNER JOIN T_PurchaseDocType AS t ON t.[ID] = h.[DocType_ID] WHERE d.[Part_ID] = ? "
                        "ORDER BY h.[Created_Date] DESC, h.[ID] DESC", (int(pid),))
            out = []
            for r in cur.fetchall():
                out.append({"doc_id": r[0], "doc_type_id": r[1], "doc_code": r[2], "doc_type": r[3], "doc_no": r[4],
                            "doc_date": r[5].date().isoformat() if hasattr(r[5], "date") else (str(r[5])[:10] if r[5] else ""),
                            "status": r[6] or "", "qty": float(r[7] or 0), "unit_price": float(r[8] or 0), "vendor_id": r[9]})
            return out
        finally:
            conn.close()

    # documents
    def count_documents(self, cbf):
        conn = self._conn()
        try:
            return int(conn.cursor().execute(f"SELECT COUNT(*) FROM {DOCS_TABLE} WHERE [CBFPartNumber] = ?", (cbf,)).fetchone()[0])
        finally:
            conn.close()

    @staticmethod
    def _doc(r) -> dict:
        return {"id": int(r[0]), "part_no": (r[1] or "").strip(), "name": (r[2] or "").strip(), "path": (r[3] or "").strip()}

    def list_documents(self, cbf):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT [ID], [CBFPartNumber], [FileName], [FilePath] FROM {DOCS_TABLE} WHERE [CBFPartNumber] = ? ORDER BY [ID]", (cbf,))
            return [self._doc(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def get_document(self, cbf, doc_id):
        conn = self._conn()
        try:
            r = conn.cursor().execute(f"SELECT [ID], [CBFPartNumber], [FileName], [FilePath] FROM {DOCS_TABLE} WHERE [ID] = ? AND [CBFPartNumber] = ?",
                                      (int(doc_id), cbf)).fetchone()
            return self._doc(r) if r else None
        finally:
            conn.close()

    def add_document(self, cbf, name, path):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(f"INSERT INTO {DOCS_TABLE} ([CBFPartNumber], [FileName], [FilePath]) VALUES (?, ?, ?)", (cbf, name, path))
            conn.commit()
            r = cur.execute(f"SELECT [ID], [CBFPartNumber], [FileName], [FilePath] FROM {DOCS_TABLE} WHERE [ID] = "
                            f"(SELECT MAX([ID]) FROM {DOCS_TABLE} WHERE [CBFPartNumber] = ? AND [FilePath] = ?)", (cbf, path)).fetchone()
            if r is None:
                raise SavedNotReread(path)
            return self._doc(r)
        finally:
            conn.close()

    def remove_document(self, cbf, doc_id):
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM {DOCS_TABLE} WHERE [ID] = ? AND [CBFPartNumber] = ?", (int(doc_id), cbf))
            conn.commit()
        finally:
            conn.close()

    def rename_documents(self, old, new):
        conn = self._conn()
        try:
            conn.cursor().execute(f"UPDATE {DOCS_TABLE} SET [CBFPartNumber] = ? WHERE [CBFPartNumber] = ?", (new, old))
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

def require_part(pid: int, *, backend: Any = None) -> dict:
    row = _be(backend).read_row(pid)
    if row is None:
        raise NotFound(pid)
    return row


def price_history(pid: int, *, backend: Any = None) -> list:
    be = _be(backend)
    require_part(pid, backend=be)
    return be.price_history(pid)


def numbers(*, backend: Any = None) -> list:
    return _be(backend).numbers()


def _all_numbers(be: Any) -> list:
    """Access's numbers plus the mirror's: ACE can hide a fresh commit for a few seconds, so back-to-back adds must still see it."""
    rows = list(be.numbers())
    try:
        from mirror.store import mirror_store
        seen = {int(r["id"]) for r in rows}
        rows += [r for r in mirror_store().part_numbers() if int(r["id"]) not in seen]
    except Exception:  # noqa: BLE001 - no mirror yet: Access alone
        pass
    return rows


_WRITE_LOCK = threading.Lock()   # shortcut: this process only; a second Hub on the same Access is not covered


def create_part(payload: dict, *, force: bool = False, backend: Any = None) -> dict:
    with _WRITE_LOCK:      # the duplicate check and the insert must not interleave with another create (double-click)
        return _create_part(payload, force, backend)


def _create_part(payload: dict, force: bool, backend: Any) -> dict:
    be = _be(backend)
    values = rules.clean(payload)
    missing = rules.check_required(values)
    if missing:
        raise PartError(missing)
    if not force:
        dupes = rules.find_duplicates(values.get("cbf_part_no"), _all_numbers(be))
        if dupes:
            raise DuplicateNumber(dupes)
    return be.insert({k: v for k, v in values.items() if v is not None}, USER)


def _changed_only(payload: dict, current: dict) -> dict:
    """The payload keys whose value differs from what Access holds. Unchanged legacy values are never re-validated or re-written."""
    out = {}
    for k, v in payload.items():
        if k not in rules.COLUMN_OF:
            continue
        a = v.strip() or None if isinstance(v, str) else v
        b = current.get(k)
        try:
            if a is None or b is None:
                same = a is None and b is None
            elif rules._KIND[k] == "text":
                same = str(a) == str(b)
            else:
                same = float(a) == float(b)
        except (TypeError, ValueError):
            same = False
        if not same:
            out[k] = v
    return out


def update_part(pid: int, payload: dict, *, expected_modified: Optional[str], force: bool = False, backend: Any = None) -> dict:
    with _WRITE_LOCK:      # the "someone else saved first" check and the write must not interleave with another save
        return _update_part(pid, payload, expected_modified, force, backend)


def _update_part(pid: int, payload: dict, expected_modified: Optional[str], force: bool, backend: Any) -> dict:
    be = _be(backend)
    current = be.read_row(pid)
    if current is None:
        raise NotFound(pid)
    if (current.get("date_modified") or None) != (expected_modified or None):
        raise ConflictError(current.get("modified_by"), current.get("date_modified"), current)
    changed = _changed_only(payload, current)
    if not changed:
        return current
    values = rules.clean(changed)
    missing = rules.check_required({**current, **values})
    if missing:
        raise PartError(missing)
    new_no = values.get("cbf_part_no")
    if new_no and new_no.lower() != (current.get("cbf_part_no") or "").lower() and not force:
        dupes = rules.find_duplicates(new_no, _all_numbers(be), exclude_id=int(pid))
        if dupes:
            raise DuplicateNumber(dupes)
    row = be.update(pid, values, USER)
    old_no = current.get("cbf_part_no")
    # another part still on the old number keeps its documents: moving them would steal that part's files
    if new_no and new_no != old_no and old_no and not rules.find_duplicates(old_no, be.numbers(), exclude_id=int(pid)):
        try:
            be.rename_documents(current["cbf_part_no"], new_no)
        except Exception:
            # never leave the part on the new number while its document rows keep the old one
            try:
                be.update(pid, {"cbf_part_no": current["cbf_part_no"]}, USER)
            except Exception as e2:  # noqa: BLE001
                logger.error("could not revert part %s number after a failed document rename: %s", pid, e2)
            raise
    return row


def discontinue(pid: int, *, backend: Any = None) -> dict:
    be = _be(backend)
    require_part(pid, backend=be)
    return be.set_discontinued(pid, True, USER)


def restore(pid: int, *, backend: Any = None) -> dict:
    be = _be(backend)
    require_part(pid, backend=be)
    return be.set_discontinued(pid, False, USER)


def list_references(pid: int, *, backend: Any = None) -> list:
    """Where this part is used. Fails safe: if the check cannot finish, the part counts as in use."""
    be = _be(backend)
    row = require_part(pid, backend=be)
    try:
        refs = be.references(pid)
        n = be.count_documents(row.get("cbf_part_no") or "") if row.get("cbf_part_no") else 0
    except EmailConfigUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - any failing lookup means we cannot prove it is unused
        logger.warning("reference check for part %s failed: %s", pid, e)
        return [{"where": "reference check could not finish", "count": 1}]
    if n:
        refs.append({"where": f"Has {n} document{'s' if n != 1 else ''}; remove them first or discontinue instead", "count": n})
    return refs


def delete_part(pid: int, *, backend: Any = None) -> None:
    be = _be(backend)
    refs = list_references(pid, backend=be)
    if refs:
        raise ReferencedError(refs)
    be.delete(pid)


def generate_number(part_type_id: int, *, part_type_name: str, vendor_name: str = "", vendor_part_no: str = "",
                    finish_code: str = "", backend: Any = None) -> str:
    existing = [n["cbf_part_no"] for n in _all_numbers(_be(backend))]
    return rules.next_part_number(part_type_name, existing, vendor=vendor_name, vendor_part_no=vendor_part_no, finish_code=finish_code)


def list_documents(cbf: str, *, backend: Any = None) -> list:
    return _be(backend).list_documents(cbf)


def count_documents(cbf: str, *, backend: Any = None) -> int:
    return _be(backend).count_documents(cbf)


def get_document(cbf: str, doc_id: int, *, backend: Any = None) -> dict:
    d = _be(backend).get_document(cbf, doc_id)
    if d is None:
        raise NotFound(doc_id)
    return d


def add_document(cbf: str, name: str, path: str, *, backend: Any = None) -> dict:
    return _be(backend).add_document(cbf, name, path)


def remove_document(cbf: str, doc_id: int, *, backend: Any = None) -> None:
    _be(backend).remove_document(cbf, doc_id)
