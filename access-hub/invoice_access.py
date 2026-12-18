# access-hub/invoice_access.py
"""
Everything the Hub does to invoices in Access: T_Invoices (header), T_InvoiceLines (lines) and T_InvoicePayments (payments received),
plus the readers the mirror refresh uses (the job and contact lists, T_TaxExemptionStatus and the invoice settings in T_Hub_Settings).
AccessBackend talks ODBC; MemoryBackend is the same interface for tests.

Named, bracketed columns only and every value a parameter. A save writes the header and its lines in ONE transaction: lines are
deleted only when their id is in `removed`, so a line added in Access meanwhile is never lost. Every write is re-read in the same
connection (ACE can hide a fresh commit from another connection for a few seconds). The four amounts on the header (Subtotal,
FreightBilled, CCCharge, TotalDue) are worked out here from the lines at every save (invoice_rules), never taken from the browser.
Until tools/add_invoice_tables_to_access.py has been run on the back end, every call raises TablesMissing.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from decimal import Decimal
from typing import Any, Callable, Optional

import invoice_rules as rules
from contacts_access import ConflictError, NotFound, ReferencedError, SavedNotReread  # noqa: F401  (shared error types)
from email_access import EmailConfigUnavailable  # noqa: F401
from invoice_rules import InvoiceError  # noqa: F401  (re-exported for callers)

logger = logging.getLogger("hub.invoice_access")

USER = "Hub (owner)"
INV, LINES, PAYS = "T_Invoices", "T_InvoiceLines", "T_InvoicePayments"
TABLES = (INV, LINES, PAYS)
_AUDIT = ["DateCreated", "DateModified", "CreatedBy", "ModifiedBy"]
_HEAD_KEYS = rules.KEYS + [k for k, _ in rules.COMPUTED]
SELECT_SQL = "SELECT " + ", ".join(f"[{c}]" for c in ["ID"] + [rules.COLUMN_OF[k] for k in _HEAD_KEYS] + _AUDIT) + f" FROM [{INV}]"
LINE_SELECT_SQL = ("SELECT " + ", ".join(f"[{c}]" for c in ["ID", "Invoice_ID", "Item_No", "Amount"] + [rules.LINE_COLUMN_OF[k] for k in rules.LINE_KEYS])
                   + f" FROM [{LINES}]")
PAY_SELECT_SQL = ("SELECT " + ", ".join(f"[{c}]" for c in ["ID"] + [rules.PAYMENT_COLUMN_OF[k] for k in rules.PAYMENT_KEYS] + _AUDIT)
                  + f" FROM [{PAYS}]")
PAID_SQL = f"SELECT [Inquiry_ID], SUM([Amount]) FROM [{PAYS}] GROUP BY [Inquiry_ID]"
SETTINGS_SQL = "SELECT [SettingName], [SettingValue] FROM [T_Hub_Settings] WHERE [SettingName] LIKE ?"

# Q_Job_List, inline (as in Purchasing): an invoice's Inquiry_ID is T_Inquiry.Inquiry_ID; the job name is the inquiry's project
# contact's Company and the proposed bill-to is the inquiry's customer.
JOBS_SQL = ("SELECT [i].[Inquiry_ID], [p].[Company], [c].[Company], [i].[Customer_ID], [i].[Inquiry_Number] FROM ([T_Inquiry] AS [i] "
            "LEFT JOIN [T_Contacts] AS [c] ON [i].[Customer_ID] = [c].[ID]) LEFT JOIN [T_Contacts] AS [p] ON [i].[Project_ID] = [p].[ID] "
            "WHERE [p].[Company] <> '' ORDER BY [p].[Company], [c].[Company], [i].[Inquiry_Number]")
# Who can be billed or shipped to: customers, company billing / shipping addresses and job sites (never the Password column)
CONTACTS_SQL = ("SELECT [ID], [Company], [First Name], [Last Name], [City], [State] FROM [T_Contacts] WHERE [Contact Type] LIKE ? "
                "OR [Contact Type] LIKE ? OR [Contact Type] LIKE ? ORDER BY [Company], [First Name], [Last Name]")
TAX_SQL = "SELECT [ID], [Excemption_Status] FROM [T_TaxExemptionStatus] ORDER BY [ID]"   # sic: the client's spelling


class TablesMissing(Exception):
    """The back end has not had tools/add_invoice_tables_to_access.py run on it yet."""

    def __init__(self, missing: list):
        super().__init__("The invoice tables are not in the Access database yet: " + ", ".join(missing))
        self.missing = list(missing)


class DuplicateNumber(Exception):
    def __init__(self, matches: list):
        super().__init__("invoice number already used")
        self.matches = matches


def _s(v) -> str:
    return (str(v) if v is not None else "").strip()


def person(first, last) -> str:
    first, last = _s(first), _s(last)
    return first + (", " + last if last else "")


def _iso(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    return str(v)


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _conv(kind: str, v):
    """An Access value as the API shows it: ids int, money float (Currency arrives as Decimal), dates ISO, text stripped."""
    if v is None:
        return None
    if kind == "lookup":
        return int(v) or None
    if kind in rules.MONEY_KINDS:
        return float(v)
    if kind == "date":
        return _iso(v)
    if isinstance(v, str):
        return v.strip() or None
    return v


def _as_api(values: dict) -> dict:
    return {k: (_iso(v) if isinstance(v, datetime) else float(v) if isinstance(v, Decimal) else v) for k, v in values.items()}


def row_from_access(r) -> dict:
    n = len(_HEAD_KEYS)
    out = {"id": int(r[0])}
    out.update({k: _conv(rules.KIND[k], v) for k, v in zip(_HEAD_KEYS, r[1:n + 1])})
    out["status"] = rules.norm_status(out.get("status"))      # an invoice saved with the older words reads as the workbook's
    created, modified, created_by, modified_by = r[n + 1:n + 5]
    out.update(date_created=_iso(created), date_modified=_iso(modified), created_by=_s(created_by) or None, modified_by=_s(modified_by) or None)
    return out


def line_from_access(r) -> dict:
    out = {"id": int(r[0]), "invoice_id": int(r[1]), "item_no": None if r[2] is None else int(r[2]), "amount": None if r[3] is None else float(r[3])}
    out.update({k: _conv(rules.LINE_KIND[k], v) for k, v in zip(rules.LINE_KEYS, r[4:])})
    return out


def payment_from_access(r) -> dict:
    n = len(rules.PAYMENT_KEYS)
    out = {"id": int(r[0])}
    out.update({k: _conv(rules.PAYMENT_KIND[k], v) for k, v in zip(rules.PAYMENT_KEYS, r[1:n + 1])})
    out.update(date_created=_iso(r[n + 1]), created_by=_s(r[n + 3]) or None)
    return out


def missing_tables(conn) -> list:
    """The tables that are not there, and the columns of T_Invoices / T_InvoicePayments the 1.6.30 database upgrade adds (as 'Table.Column')."""
    out = [t for t in TABLES if not any(True for _ in conn.cursor().tables(table=t, tableType="TABLE"))]
    for table, cols in ((INV, rules.NEW_COLUMNS), (PAYS, rules.NEW_PAYMENT_COLUMNS)):
        if table not in out:
            have = {r.column_name.lower() for r in conn.cursor().columns(table=table)}
            out += [f"{table}.{c}" for c in cols if c.lower() not in have]
    return out


# ── readers used by the mirror refresh (take an open cursor) ──────────────────────────────────────────────────────

def read_all_invoices(cur) -> list:
    cur.execute(SELECT_SQL + " ORDER BY [ID]")
    return [row_from_access(r) for r in cur.fetchall()]


def read_payment_totals(cur) -> dict:
    """{job (Inquiry_ID): Decimal sum of its payments}."""
    cur.execute(PAID_SQL)
    return {int(j): Decimal(str(t or 0)) for j, t in cur.fetchall() if j is not None}


def read_settings_rows(cur) -> dict:
    """The invoice rows of T_Hub_Settings ({SettingName: SettingValue}); {} when the table cannot be read."""
    try:
        cur.execute(SETTINGS_SQL, ("invoice%",))
        return {_s(n): _s(v) for n, v in cur.fetchall()}
    except Exception as e:  # noqa: BLE001 - no T_Hub_Settings yet: the defaults apply
        logger.info("invoice settings not read (%s)", e)
        return {}


LOOKUPS = (
    ("jobs", JOBS_SQL, (), lambda r: {"id": int(r[0]), "name": _s(r[1]), "customer": _s(r[2]),
                                      "customer_id": None if r[3] is None else int(r[3]), "inquiry_no": _s(r[4])}),
    ("contacts", CONTACTS_SQL, ("Customer%", "Company-%", "Job-%"),
     lambda r: {"id": int(r[0]), "name": _s(r[1]), "contact": person(r[2], r[3]), "place": ", ".join(p for p in (_s(r[4]), _s(r[5])) if p)}),
    ("tax_statuses", TAX_SQL, (), lambda r: {"id": int(r[0]), "name": _s(r[1])}),
    ("ship_vias", "SELECT [ID], [Name] FROM [T_Invoice_ShipVia] ORDER BY [ID]", (), lambda r: {"id": int(r[0]), "name": _s(r[1])}),
    ("ship_terms", "SELECT [ID], [Name] FROM [T_Invoice_ShipTerms] ORDER BY [ID]", (), lambda r: {"id": int(r[0]), "name": _s(r[1])}),
    # the company's own freight terms (FOBO - Free On Board Origin ...) are offered beside the short list above
    ("freight_terms", "SELECT [ID], [IncoTerms], [Description] FROM [T_Freight_Terms] ORDER BY [IncoTerms]", (),
     lambda r: {"id": int(r[0]), "name": " - ".join(p for p in (_s(r[1]), _s(r[2])) if p)}),
    # T_PaymentTerms is the table the workbook names (PIA, Net 7 ... Contra); purchasing reads it too
    ("payment_terms", "SELECT [ID], [Payment Term], [Description] FROM [T_PaymentTerms] ORDER BY [Payment Term]", (),
     lambda r: {"id": int(r[0]), "name": " - ".join(p for p in (_s(r[1]), _s(r[2])) if p)}),
    ("product_types", "SELECT [ID], [Name] FROM [T_Invoice_ProductType] ORDER BY [ID]", (), lambda r: {"id": int(r[0]), "name": _s(r[1])}),
    ("payment_methods", "SELECT [ID], [Name] FROM [T_Invoice_PaymentMethod] ORDER BY [ID]", (), lambda r: {"id": int(r[0]), "name": _s(r[1])}),
    ("package_types", "SELECT [ID], [Name] FROM [T_Shipping_PackageType] ORDER BY [ID]", (), lambda r: {"id": int(r[0]), "name": _s(r[1])}),
    # the rules the client edits in Access (seeded once by the upgrade tool from invoice_defaults); a missing or empty table leaves the built-in rules
    ("types", "SELECT [ID], [Name], [Behaves_As], [Pdf_Title] FROM [T_Invoice_Types] ORDER BY [Sort_Order], [ID]", (),
     lambda r: {"id": int(r[0]), "name": _s(r[1]), "behaves_as": _s(r[2]), "title": _s(r[3])}),
    ("statuses", "SELECT [ID], [Name], [Role] FROM [T_Invoice_Statuses] ORDER BY [Sort_Order], [ID]", (), lambda r: {"id": int(r[0]), "name": _s(r[1]), "role": _s(r[2])}),
    ("status_flow", "SELECT [ID], [From_Status], [To_Status] FROM [T_Invoice_StatusFlow] ORDER BY [ID]", (), lambda r: {"id": int(r[0]), "from": _s(r[1]), "to": _s(r[2])}),
    ("freight_generic", "SELECT [ID], [From_Density], [Freight_Class] FROM [T_Freight_Generic] ORDER BY [From_Density]", (),
     lambda r: {"id": int(r[0]), "from": float(r[1]), "class": float(r[2])}),
    ("freight_rows", "SELECT [ID], [Density], [Door_Class], [Frame_Class], [Glass_Over_Class], [Glass_Under_Class], [Door_Sub], [Frame_Sub], [Glass_Over_Sub], "
                     "[Glass_Under_Sub] FROM [T_Freight_Class_Rows] ORDER BY [Density]", (),
     lambda r: {"id": int(r[0]), "density": int(r[1]), "door": float(r[2]), "frame": float(r[3]), "glass_over": float(r[4]), "glass_under": float(r[5]),
                "door_sub": float(r[6]), "frame_sub": float(r[7]), "glass_over_sub": float(r[8]), "glass_under_sub": float(r[9])}),
    ("nmfc_items", "SELECT [ID], [Package_Type], [NMFC], [Description], [Class_Rule] FROM [T_NMFC_Items] ORDER BY [ID]", (),
     lambda r: {"id": int(r[0]), "type": _s(r[1]), "nmfc": _s(r[2]), "text": _s(r[3]), "rule": _s(r[4])}),
    ("help", "SELECT [ID], [Field_Key], [Help_Text] FROM [T_Invoice_FieldHelp] ORDER BY [ID]", (), lambda r: {"id": int(r[0]), "key": _s(r[1]), "text": _s(r[2])}),
)


_SKIPPED: set = set()      # lookups already reported as unreadable, so a missing table is logged once, not every refresh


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
            _SKIPPED.discard(key)
        except Exception as e:  # noqa: BLE001 - keep the last good list
            out[key] = list((prev or {}).get(key) or [])
            (logger.debug if key in _SKIPPED else logger.info)("invoice lookup %s skipped (%s)", key, e)
            _SKIPPED.add(key)
    return out


# ── backends ──────────────────────────────────────────────────────────────────────────────────────────────────────

class MemoryBackend:
    """The same interface held in memory, for tests. A save is all-or-nothing, like the Access transaction."""

    def __init__(self):
        self.invoices: dict = {}
        self.lines: dict = {}
        self.payments: dict = {}
        self.settings: dict = {}
        self.down = False
        self.missing: list = []
        self.fail_save = False
        self._next = {"inv": 1, "line": 1, "pay": 1}
        self._tick = 0

    def _check(self):
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        if self.missing:
            raise TablesMissing(self.missing)

    def _id(self, kind: str) -> int:
        n = self._next[kind]
        self._next[kind] = n + 1
        return n

    def _stamp(self) -> str:
        self._tick += 1
        return f"2026-11-23T09:{self._tick // 60:02d}:{self._tick % 60:02d}"

    def read_invoice(self, invoice_id):
        self._check()
        r = self.invoices.get(int(invoice_id))
        return dict(r) if r else None

    def numbers(self):
        self._check()
        return [{"id": r["id"], "invoice_no": r.get("invoice_no")} for r in self.invoices.values() if r.get("invoice_no")]

    def list_lines(self, invoice_id):
        self._check()
        rows = [dict(ln) for ln in self.lines.values() if ln["invoice_id"] == int(invoice_id)]
        return sorted(rows, key=lambda ln: (ln.get("item_no") or 0, ln["id"]))

    def list_lines_many(self, invoice_ids):
        return [ln for i in invoice_ids for ln in self.list_lines(i)]

    def list_payments_many(self, inquiry_ids):
        return [p for j in inquiry_ids for p in self.list_payments(j)]

    def _put_line(self, invoice_id, vals):
        lid = self._id("line")
        row = dict.fromkeys(rules.LINE_KEYS)
        row.update(item_no=None, amount=None)
        row.update(_as_api(vals))
        row.update(id=lid, invoice_id=int(invoice_id))
        self.lines[lid] = row

    def insert_invoice(self, values, lines, user):
        self._check()
        if self.fail_save:
            raise RuntimeError("save failed")
        iid, stamp = self._id("inv"), self._stamp()
        row = dict.fromkeys(_HEAD_KEYS)
        row.update(_as_api(values))
        row.update(id=iid, date_created=stamp, date_modified=stamp, created_by=user, modified_by=user)
        self.invoices[iid] = row
        for vals in lines:
            self._put_line(iid, vals)
        return dict(row), self.list_lines(iid)

    def save_invoice(self, invoice_id, values, deletes, updates, inserts, user):
        self._check()
        if self.fail_save:
            raise RuntimeError("save failed")
        iid = int(invoice_id)
        for lid in deletes:
            self.lines.pop(int(lid), None)
        for lid, vals in updates.items():
            self.lines[int(lid)].update(_as_api(vals))
        for vals in inserts:
            self._put_line(iid, vals)
        self.invoices[iid].update(_as_api(values), date_modified=self._stamp(), modified_by=user)
        return dict(self.invoices[iid]), self.list_lines(iid)

    def delete_invoice(self, invoice_id):
        self._check()
        iid = int(invoice_id)
        if self.count_payments(iid):
            raise ReferencedError([{"where": "payments recorded against it", "count": self.count_payments(iid)}])
        for lid in [k for k, ln in self.lines.items() if ln["invoice_id"] == iid]:
            del self.lines[lid]
        self.invoices.pop(iid, None)

    def count_payments(self, invoice_id):
        self._check()
        return sum(1 for p in self.payments.values() if p.get("invoice_id") == int(invoice_id))

    def list_payments(self, inquiry_id):
        self._check()
        return sorted((dict(p) for p in self.payments.values() if p["inquiry_id"] == int(inquiry_id)), key=lambda p: (str(p.get("pay_date")), p["id"]))

    def read_payment(self, payment_id):
        self._check()
        p = self.payments.get(int(payment_id))
        return dict(p) if p else None

    def add_payment(self, values, user):
        self._check()
        pid = self._id("pay")
        row = dict.fromkeys(rules.PAYMENT_KEYS)
        row.update(_as_api(values))
        row.update(id=pid, date_created=self._stamp(), created_by=user)
        self.payments[pid] = row
        return dict(row)

    def delete_payment(self, payment_id):
        self._check()
        self.payments.pop(int(payment_id), None)

    def read_settings(self):
        if self.down:
            raise EmailConfigUnavailable("Access is not reachable")
        return dict(self.settings)


class AccessBackend:
    """The real thing: pyodbc against the company database. `conn_factory` lets a test point it at a scratch copy."""

    def __init__(self, conn_factory: Optional[Callable] = None):
        self._factory = conn_factory
        self._tables_ok = False

    def _conn(self, tx: bool = False):
        if self._factory:
            conn = self._factory()
        else:
            from access_bridge_test import get_connection
            try:
                conn = get_connection()
            except Exception as e:  # noqa: BLE001
                raise EmailConfigUnavailable(f"Access is not reachable: {e}") from e
        try:
            if tx:
                conn.autocommit = False     # the Hub's connection is autocommit; a rollback needs a real transaction (set before any query)
            if not self._tables_ok:
                missing = missing_tables(conn)
                if missing:
                    raise TablesMissing(missing)
                self._tables_ok = True
        except Exception:
            conn.close()
            raise
        return conn

    def _read(self, cur, invoice_id) -> Optional[dict]:
        r = cur.execute(SELECT_SQL + " WHERE [ID] = ?", (int(invoice_id),)).fetchone()
        return row_from_access(r) if r else None

    def _lines(self, cur, invoice_id) -> list:
        cur.execute(LINE_SELECT_SQL + " WHERE [Invoice_ID] = ? ORDER BY [Item_No], [ID]", (int(invoice_id),))
        return [line_from_access(r) for r in cur.fetchall()]

    def read_invoice(self, invoice_id):
        conn = self._conn()
        try:
            return self._read(conn.cursor(), invoice_id)
        finally:
            conn.close()

    def numbers(self):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT [ID], [Invoice_No] FROM [{INV}] WHERE [Invoice_No] IS NOT NULL")
            return [{"id": int(i), "invoice_no": _s(n)} for i, n in cur.fetchall()]
        finally:
            conn.close()

    def list_lines(self, invoice_id):
        conn = self._conn()
        try:
            return self._lines(conn.cursor(), invoice_id)
        finally:
            conn.close()

    def _many(self, sql: str, order: str, ids, make) -> list:
        """One connection, a query per 200 ids: the reports read hundreds of invoices and must not open a connection for each."""
        ids, out, conn = [int(i) for i in ids], [], self._conn()
        try:
            cur = conn.cursor()
            for n in range(0, len(ids), 200):
                part = ids[n:n + 200]
                cur.execute(f"{sql} IN ({', '.join('?' for _ in part)}) {order}", part)
                out += [make(r) for r in cur.fetchall()]
            return out
        finally:
            conn.close()

    def list_lines_many(self, invoice_ids):
        return self._many(LINE_SELECT_SQL + " WHERE [Invoice_ID]", "ORDER BY [Invoice_ID], [Item_No], [ID]", invoice_ids, line_from_access)

    def list_payments_many(self, inquiry_ids):
        return self._many(PAY_SELECT_SQL + " WHERE [Inquiry_ID]", "ORDER BY [Inquiry_ID], [Pay_Date], [ID]", inquiry_ids, payment_from_access)

    @staticmethod
    def _insert_line(cur, invoice_id: int, vals: dict) -> None:
        cols = ["Invoice_ID"] + [rules.LINE_COLUMN_OF[k] for k in vals]
        cur.execute(f"INSERT INTO [{LINES}] ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
                    (invoice_id, *vals.values()))

    def insert_invoice(self, values, lines, user):
        """One transaction: the header, its new id (@@IDENTITY, this connection only), then the lines."""
        conn = self._conn(tx=True)
        try:
            cur = conn.cursor()
            now = _now()
            try:
                cols = [rules.COLUMN_OF[k] for k in values] + _AUDIT
                cur.execute(f"INSERT INTO [{INV}] ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
                            (*values.values(), now, now, user, user))
                iid = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])
                for vals in lines:
                    self._insert_line(cur, iid, vals)
                conn.commit()
            except Exception as e:
                conn.rollback()
                if type(e).__name__ == "IntegrityError":      # the unique index on Invoice_No: another save took the number first
                    raise DuplicateNumber([]) from e
                raise
            row = self._read(cur, iid)
            if row is None:
                raise SavedNotReread(iid)
            return row, self._lines(cur, iid)
        finally:
            conn.close()

    def save_invoice(self, invoice_id, values, deletes, updates, inserts, user):
        """One transaction: delete the removed lines, update the changed ones, insert the new ones, write and stamp the header.
        Any failure rolls every step back."""
        conn = self._conn(tx=True)
        try:
            cur = conn.cursor()
            now, iid = _now(), int(invoice_id)
            try:
                for lid in deletes:
                    cur.execute(f"DELETE FROM [{LINES}] WHERE [ID] = ? AND [Invoice_ID] = ?", (int(lid), iid))
                for lid, vals in updates.items():
                    sets = [f"[{rules.LINE_COLUMN_OF[k]}] = ?" for k in vals]
                    cur.execute(f"UPDATE [{LINES}] SET {', '.join(sets)} WHERE [ID] = ? AND [Invoice_ID] = ?", (*vals.values(), int(lid), iid))
                for vals in inserts:
                    self._insert_line(cur, iid, vals)
                sets = [f"[{rules.COLUMN_OF[k]}] = ?" for k in values] + ["[DateModified] = ?", "[ModifiedBy] = ?"]
                cur.execute(f"UPDATE [{INV}] SET {', '.join(sets)} WHERE [ID] = ?", (*values.values(), now, user, iid))
                conn.commit()
            except Exception as e:
                conn.rollback()
                if type(e).__name__ == "IntegrityError":      # the unique index on Invoice_No: another save took the number first
                    raise DuplicateNumber([]) from e
                raise
            row = self._read(cur, iid)
            if row is None:
                raise NotFound(invoice_id)
            return row, self._lines(cur, iid)
        finally:
            conn.close()

    def delete_invoice(self, invoice_id):
        conn = self._conn(tx=True)
        try:
            cur = conn.cursor()
            try:
                n = int(cur.execute(f"SELECT COUNT(*) FROM [{PAYS}] WHERE [Invoice_ID] = ?", (int(invoice_id),)).fetchone()[0])
                if n:
                    raise ReferencedError([{"where": f"{n} payment{'s' if n != 1 else ''} recorded against it", "count": n}])
                cur.execute(f"DELETE FROM [{LINES}] WHERE [Invoice_ID] = ?", (int(invoice_id),))
                cur.execute(f"DELETE FROM [{INV}] WHERE [ID] = ?", (int(invoice_id),))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        finally:
            conn.close()

    def count_payments(self, invoice_id):
        conn = self._conn()
        try:
            return int(conn.cursor().execute(f"SELECT COUNT(*) FROM [{PAYS}] WHERE [Invoice_ID] = ?", (int(invoice_id),)).fetchone()[0])
        finally:
            conn.close()

    def list_payments(self, inquiry_id):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(PAY_SELECT_SQL + " WHERE [Inquiry_ID] = ? ORDER BY [Pay_Date], [ID]", (int(inquiry_id),))
            return [payment_from_access(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def read_payment(self, payment_id):
        conn = self._conn()
        try:
            r = conn.cursor().execute(PAY_SELECT_SQL + " WHERE [ID] = ?", (int(payment_id),)).fetchone()
            return payment_from_access(r) if r else None
        finally:
            conn.close()

    def add_payment(self, values, user):
        conn = self._conn()
        try:
            cur = conn.cursor()
            now = _now()
            cols = [rules.PAYMENT_COLUMN_OF[k] for k in values] + _AUDIT
            cur.execute(f"INSERT INTO [{PAYS}] ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
                        (*values.values(), now, now, user, user))
            pid = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])
            conn.commit()
            r = cur.execute(PAY_SELECT_SQL + " WHERE [ID] = ?", (pid,)).fetchone()
            if r is None:
                raise SavedNotReread(pid)
            return payment_from_access(r)
        finally:
            conn.close()

    def delete_payment(self, payment_id):
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM [{PAYS}] WHERE [ID] = ?", (int(payment_id),))
            conn.commit()
        finally:
            conn.close()

    def read_settings(self):
        conn = self._conn()
        try:
            return read_settings_rows(conn.cursor())
        finally:
            conn.close()


_backend: Any = None


def set_backend(b: Any) -> None:
    global _backend
    _backend = b


def _be(backend: Any = None):
    return backend or _backend or AccessBackend()


# ── service ───────────────────────────────────────────────────────────────────────────────────────────────────────

_WRITE_LOCK = threading.Lock()   # shortcut: per-process only; a second Hub process on the same Access is not covered


def require_invoice(invoice_id: int, *, backend: Any = None) -> dict:
    row = _be(backend).read_invoice(invoice_id)
    if row is None:
        raise NotFound(invoice_id)
    return row


def list_lines(invoice_id: int, *, backend: Any = None) -> list:
    return _be(backend).list_lines(invoice_id)


_RECENT: dict = {}        # invoice id -> (number, saved at): what this process wrote lately
_RECENT_SECONDS = 30      # ACE hides a fresh commit for about 5 seconds; 30 is a wide margin and keeps a number changed on another PC from sticking


def _remember(row: dict) -> None:
    now = time.monotonic()
    for k in [k for k, (_, t) in _RECENT.items() if now - t > _RECENT_SECONDS]:
        del _RECENT[k]
    _RECENT[int(row["id"])] = (row.get("invoice_no"), now)


def _all_numbers(be: Any) -> list:
    """Access's numbers plus the mirror's, with what this process just saved on top: ACE can hide a fresh commit for a few seconds
    (and the mirror is only filled after the save returns), so back-to-back or simultaneous saves must still see it."""
    rows = list(be.numbers())
    try:
        from mirror.store import mirror_store
        seen = {int(r["id"]) for r in rows}
        rows += [r for r in mirror_store().invoice_numbers() if int(r["id"]) not in seen]
    except Exception:  # noqa: BLE001 - no mirror yet: Access alone
        pass
    now = time.monotonic()
    fresh = {k: n for k, (n, t) in list(_RECENT.items()) if now - t <= _RECENT_SECONDS}
    return [r for r in rows if int(r["id"]) not in fresh] + [{"id": k, "invoice_no": n} for k, n in fresh.items() if n]


def next_number(*, enabled: bool = True, backend: Any = None) -> str:
    if not enabled:
        return ""
    return rules.suggest_invoice_no([r["invoice_no"] for r in _all_numbers(_be(backend))])


def _check_number(be: Any, no: Optional[str], exclude_id: Optional[int]) -> None:
    dupes = rules.find_duplicates(no, _all_numbers(be), exclude_id)
    if dupes:
        raise DuplicateNumber(dupes)


def _same(kind: str, a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        if kind == "date":
            return str(rules.parse_date(a) or a)[:10] == str(rules.parse_date(b) or b)[:10]
        if kind in rules.MONEY_KINDS:
            return rules.dec(a) == rules.dec(b)
        if kind == "lookup":
            return int(a) == int(b)
        return str(a) == str(b)
    except (TypeError, ValueError):
        return False


def _changed_only(payload: dict, current: dict, kinds: dict) -> dict:
    """The payload keys whose value differs from what Access holds. Unchanged values are never re-validated or re-written."""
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


def _line_errors(errors: dict, i: int, fields: dict) -> None:
    errors.update({f"lines.{i}.{k}": m for k, m in fields.items()})


def _new_line(raw: dict, i: int, errors: dict) -> Optional[dict]:
    item = {k: v for k, v in (raw or {}).items() if k != "id"}
    try:
        vals = rules.clean_line(item)
    except InvoiceError as e:
        _line_errors(errors, i, e.fields)
        return None
    missing = rules.check_line(vals, new=True)
    if missing:
        _line_errors(errors, i, missing)
        return None
    return {k: v for k, v in vals.items() if v is not None}


def create_invoice(payload: dict, lines: Optional[list] = None, *, cfg: Optional[dict] = None, backend: Any = None) -> tuple:
    """A new invoice and its lines in one transaction; returns (header, lines). Missing settings-driven values (freight mark-up; the
    card fee on a card invoice) are filled from `cfg` (invoice_rules.settings) so the invoice keeps the rate it was made with."""
    with _WRITE_LOCK:
        return _create_invoice(payload, lines or [], cfg or rules.settings({}), backend)


def _create_invoice(payload, lines, cfg, backend) -> tuple:
    be = _be(backend)
    errors = {}
    try:
        values = rules.clean(payload)
    except InvoiceError as e:
        values, errors = None, dict(e.fields)
    new = [_new_line(raw, i, errors) for i, raw in enumerate(lines)]
    if values is not None:
        values["status"] = values.get("status") or rules.status_name(rules.PENDING)
        if values.get("freight_markup") is None:
            values["freight_markup"] = cfg["freight_markup"]
        if rules.is_card(values):
            for k in ("cc_percent", "cc_fixed"):
                if values.get(k) is None:
                    values[k] = cfg[k]
        errors.update(rules.check_required(values))       # what is missing, reported with the line errors in one go
    if errors:
        raise InvoiceError(errors)
    rules.check_status(rules.status_name(rules.PENDING), values["status"])
    _check_number(be, values["invoice_no"], None)
    for n, vals in enumerate(new, 1):
        vals.update(item_no=n, amount=rules.line_amount(vals.get("qty"), vals.get("unit_price")))
    values.update(rules.computed(values["invoice_type"], values, new))
    row, saved = be.insert_invoice({k: v for k, v in values.items() if v is not None}, new, USER)
    _remember(row)
    return row, saved


def save_invoice(invoice_id: int, payload: dict, lines: Optional[list], *, expected_modified: Optional[str], removed: Optional[list] = None,
                 cfg: Optional[dict] = None, backend: Any = None, revise: bool = False) -> tuple:
    """Apply the browser's header and line changes in one Access transaction and return (header, all lines). `lines` is what the
    browser holds: an item with an `id` is an existing line (only its changed keys need be sent), one without is new. Only ids in
    `removed` are deleted (unknown ids ignored); lines in Access that were neither sent nor removed (added there meanwhile) are left
    alone. New lines go after the highest Item_No; sent lines keep their Item_No slots (reordering swaps them). The stored amounts are
    worked out again from the full line set. An invoice that is not Pending takes a status change and notes only."""
    with _WRITE_LOCK:
        return _save_invoice(invoice_id, payload or {}, lines or [], expected_modified, removed, cfg, backend, revise)


def _save_invoice(invoice_id, payload, lines, expected_modified, removed, cfg, backend, revise=False) -> tuple:
    be = _be(backend)
    current = require_invoice(invoice_id, backend=be)
    _check_stamp(current, expected_modified)
    have = {ln["id"]: ln for ln in be.list_lines(invoice_id)}
    deletes = sorted({int(x) for x in (removed or [])} & set(have))
    errors = {}
    try:
        values = rules.clean(_changed_only(payload, current, rules.KIND))
    except InvoiceError as e:
        values, errors = {}, dict(e.fields)
    next_no = max([int(ln.get("item_no") or 0) for ln in have.values()] + [0])
    sent = [int(x["id"]) for x in lines if x and x.get("id") is not None and int(x["id"]) in have and int(x["id"]) not in deletes]
    slots = dict(zip(sent, sorted(int(have[i].get("item_no") or 0) for i in sent)))
    updates, inserts, seen = {}, [], set()
    for i, raw in enumerate(lines):
        item = dict(raw or {})
        lid = item.pop("id", None)
        if lid is None:
            vals = _new_line(item, i, errors)
            if vals is not None:
                next_no += 1
                vals.update(item_no=next_no, amount=rules.line_amount(vals.get("qty"), vals.get("unit_price")))
                inserts.append(vals)
            continue
        lid = int(lid)
        old = have.get(lid)
        if old is None or lid in seen or lid in deletes:     # deleted meanwhile, sent twice, or sent and removed: the screen is out of date
            raise ConflictError(current.get("modified_by"), current.get("date_modified"), current)
        seen.add(lid)
        try:
            vals = rules.clean_line(_changed_only(item, old, rules.LINE_KIND))
        except InvoiceError as e:
            _line_errors(errors, i, e.fields)
            continue
        missing = rules.check_line(vals, new=False)
        if missing:
            _line_errors(errors, i, missing)
            continue
        if "qty" in vals or "unit_price" in vals:
            vals["amount"] = rules.line_amount(vals.get("qty", old.get("qty")), vals.get("unit_price", old.get("unit_price")))
        if slots.get(lid) and old.get("item_no") != slots[lid]:
            vals["item_no"] = slots[lid]
        if vals:
            updates[lid] = vals
    if errors:
        raise InvoiceError(errors)
    lines_changed = bool(deletes or updates or inserts)
    rules.check_locked(current, values, lines_changed, revise)
    bump = revise and not rules.is_editable(current) and rules.changes_locked(values, lines_changed)     # the owner changed a locked invoice: Revision 2, 3 ...
    if bump:
        values["revision"] = int(current.get("revision") or 1) + 1
    if "status" in values:
        rules.check_status(current.get("status"), values["status"] or "")
    missing = rules.check_required(values, partial=True)
    if missing:
        raise InvoiceError(missing)
    if values.get("invoice_no"):
        _check_number(be, values["invoice_no"], int(invoice_id))
    merged = {**current, **values}
    if bump and "tax_amount" not in values:
        merged["tax_amount"] = None       # the rates may have changed: work the tax out again, then freeze it as printing does
    if rules.is_editable(current) or bump:     # a printed, paid or void invoice keeps the amounts it had when it was locked, unless it is revised
        if rules.is_card(merged):     # a pending invoice switched to card keeps the rate of today's settings
            cfg = cfg or load_settings(backend=be)
            for k in ("cc_percent", "cc_fixed"):
                if merged.get(k) is None:
                    values[k] = merged[k] = cfg[k]
        final = [{**ln, **updates.get(lid, {})} for lid, ln in have.items() if lid not in deletes] + inserts
        for k, v in rules.computed(merged.get("invoice_type"), merged, final).items():
            if not _same("money", v, current.get(k)):
                values[k] = v
    if not (values or deletes or updates or inserts):
        return current, list(have.values())
    row, saved = be.save_invoice(invoice_id, values, deletes, updates, inserts, USER)
    _remember(row)
    return row, saved


def list_references(invoice_id: int, *, backend: Any = None) -> list:
    """What stops a delete: payments recorded against the invoice. Fails safe: if the check cannot finish, the invoice counts as in use."""
    be = _be(backend)
    require_invoice(invoice_id, backend=be)
    try:
        n = be.count_payments(invoice_id)
    except (EmailConfigUnavailable, TablesMissing):
        raise
    except Exception as e:  # noqa: BLE001 - any failing lookup means we cannot prove it is unused
        logger.warning("payment check for invoice %s failed: %s", invoice_id, e)
        return [{"where": "payment check could not finish", "count": 1}]
    return [{"where": f"{n} payment{'s' if n != 1 else ''} recorded against it", "count": n}] if n else []


def delete_invoice(invoice_id: int, *, backend: Any = None) -> None:
    """Only a Pending invoice with no payments can be deleted (its lines go with it); anything else is voided instead."""
    be = _be(backend)
    with _WRITE_LOCK:
        row = require_invoice(invoice_id, backend=be)
        if not rules.is_editable(row):
            raise InvoiceError({"status": "Only a pending invoice that was not printed can be deleted. Void it instead."})
        refs = list_references(invoice_id, backend=be)
        if refs:
            raise ReferencedError(refs)
        be.delete_invoice(invoice_id)
        _RECENT.pop(int(invoice_id), None)


def list_lines_many(invoice_ids, *, backend: Any = None) -> list:
    """Every line of these invoices in one read (each line carries its invoice_id)."""
    return _be(backend).list_lines_many(list(invoice_ids)) if invoice_ids else []


def list_payments_many(inquiry_ids, *, backend: Any = None) -> list:
    """Every payment of these jobs in one read (each payment carries its inquiry_id)."""
    return _be(backend).list_payments_many(list(inquiry_ids)) if inquiry_ids else []


def list_payments(inquiry_id: int, *, backend: Any = None) -> list:
    return _be(backend).list_payments(inquiry_id)


def add_payment(payload: dict, *, backend: Any = None) -> dict:
    """A payment received for a job (optionally tied to one invoice). Never any card or bank details: date, amount, reference only."""
    be = _be(backend)
    values = rules.clean_payment(payload or {})
    missing = rules.check_payment(values)
    if missing:
        raise InvoiceError(missing)
    with _WRITE_LOCK:
        if values.get("invoice_id"):
            inv = require_invoice(values["invoice_id"], backend=be)
            if inv.get("inquiry_id") != values["inquiry_id"]:
                raise InvoiceError({"invoice_id": "That invoice belongs to another job"})
        return be.add_payment({k: v for k, v in values.items() if v is not None}, USER)


def delete_payment(payment_id: int, *, backend: Any = None) -> dict:
    """Removes the payment and returns it (the caller re-works the job's balance)."""
    be = _be(backend)
    with _WRITE_LOCK:
        p = be.read_payment(payment_id)
        if p is None:
            raise NotFound(payment_id)
        be.delete_payment(payment_id)
    return p


def received_for(inquiry_id: int, *, backend: Any = None) -> Decimal:
    return sum((rules.dec(p.get("amount")) or Decimal(0) for p in list_payments(inquiry_id, backend=backend)), Decimal(0))


def load_settings(*, backend: Any = None) -> dict:
    return rules.settings(_be(backend).read_settings())
