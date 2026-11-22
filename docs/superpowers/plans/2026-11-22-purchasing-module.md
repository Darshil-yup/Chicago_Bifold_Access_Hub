# Purchasing Module (v1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An owner-only **Purchasing** page on the Hub dashboard: find, create, edit, close and delete purchase documents (all eight types) with their part lines, attachments and a printable PDF filed in the vendor folder, reading and writing the existing Access tables `T_PurchasingDocs`, `T_PurchaseDocDetails` and `T_PurchaseDocAttachments`.

**Architecture:** Same shape as Parts and Contacts. Access is the record. Pure rules live in `purchasing_rules.py`; `purchasing_access.py` is the gateway (`AccessBackend` over ODBC, `MemoryBackend` for tests) and re-reads every write in the same connection. A refreshed SQLite table `purchase_docs` (headers only, with names, line count and total) serves the list; lines are read live from Access when a card opens. The line set is replaced in one Access transaction (delete removed, update changed, insert new). Routes under `/api/dashboard/purchasing`; the page is `static/purchasing.js` plus a section and a modal in `dashboard.html`.

**Tech Stack:** Python 3.10, FastAPI, pyodbc (Access ODBC driver), SQLite mirror, reportlab 5 (already a dependency), pytest, vanilla ES5-style JavaScript (no build step).

**Spec:** `docs/superpowers/specs/2026-11-22-purchasing-module-design.md` (read it first; sections 2, 3 and 7 were re-checked against the scratch copy on 2026-11-22). Template module: `docs/superpowers/plans/2026-11-21-parts-module.md` and its code (`parts_access.py`, `part_routes.py`, `static/parts.js`).

## Global Constraints

- Repo root `D:\project\CHICAGO BIFOLD WEB`; Hub code in `access-hub/` (flat modules, flat `test_*.py`). Every test command runs **from `access-hub/`** as `..\.venv\Scripts\python.exe -m pytest <files> -q -p no:cacheprovider`.
- **Never write to `Z:`, the live share or any real database.** Unit tests use `MemoryBackend`, `tmp_path` folders and temp SQLite. The integration test copies `D:\HubDev\e2e\DBMS_be.e2e.accdb` into `tmp_path` and works only on the copy. The browser check uses its own scratch copy (Task 9). Read-only checks of the scratch file use `ReadOnly=1`.
- Owner rule: all data comes from Access; no Hub-only lists or stores. The lookups are the Access queries' filters run inline (spec 7.6).
- Every SQL identifier is bracketed (`[Payment Term]`, `[Contact Type]`, `[E-mail Address]`) and every value is a `?` parameter. Never name the attachment column `T_PurchasingDocs.[Documents]`; never read `T_Contacts.[Password]`.
- Optimistic concurrency by `DateModified` (`ConflictError`); `DateModified` is empty on rows Access wrote, so `expected_modified: null` matches them. The line set uses the header's `DateModified` as its version and stamps it on every line save.
- ACE read lag: the mirror keeps a newer local save, keeps a row created in the last 60 s, hides a deleted row for 60 s (tombstone); on a 409 conflict the cache is refreshed only when Access's copy is not older than the cached one.
- Untouched fields are never sent: the browser compares each field with its own starting value (`dataset.start`); the server compares again (`_changed_only`) and writes only differences. A stored lookup id that is in no list round-trips through an extra "(unknown)" option.
- Receiving records (`DocType_ID = 6` **and** `Doc_No` starting `RCV-`) are hidden from the list by default (`received=1` shows them) and are read-only: no edit, line change, attachment change or delete.
- Numbering: PO and QR only, `<code><yy><NNNN>` = max(highest PO/QR suffix this year, Access's count of numbers ending `<yy>NNNN`) + 1, over Access's numbers unioned with the mirror's, with a final duplicate check at save (409 `duplicate_doc_number`, `force: true` to override).
- Audit: header `CreatedBy` = `Hub (owner)` on insert; header `ModifiedBy` is a Number column and is never written; line `CreatedBy`/`ModifiedBy` (text) = `Hub (owner)`.
- The card's modal markup sits **outside** every page section (next to the Parts card). `test_modal_layout.py` exempts `pu-modal-bg` like `pt-modal-bg`.
- Files under `deploy/installer/module-src/resources/` must stay byte-identical to their sources (`templates/dashboard.html`, `templates/_hubnav.html`, `static/hub.css`, `static/purchasing.js`).
- Edit existing files with an editor that keeps their line endings (several are CRLF); do not rewrite them through a script.
- **No git commits anywhere in this plan** (owner rule: commit only when asked). Leave changes uncommitted and report the file list.
- No placeholders, no `TODO` left in code.

## File Structure

| File | Responsibility |
|---|---|
| Create `access-hub/purchasing_rules.py` | Fields, cleaning, required checks, PO/QR number, totals, receiving detection, names, PDF filing path. Pure. |
| Create `access-hub/purchasing_access.py` | Gateway: row decode, readers and lookup SQL for the refresh, `AccessBackend`, `MemoryBackend`, service functions (header, lines transaction, references, attachment rows). |
| Modify `access-hub/mirror/store.py` | Table `purchase_docs`; replace (keep-newer, grace, tombstone), upsert, remove, get, numbers, list, type counts. |
| Modify `access-hub/mirror/refresh.py` | `refresh_purchase_docs`; registered in `refresh_all` after `part_cards`. |
| Create `access-hub/purchasing_documents.py` | Attachment folder and vendor folder (T_Directory, env overrides), Access's `<id> - <name>` naming. |
| Create `access-hub/purchase_pdf.py` | The printable document (reportlab). |
| Create `access-hub/purchasing_routes.py` | REST under `/api/dashboard/purchasing`. |
| Modify `access-hub/main.py` | Include the router; add `purchasing.js` to the `hub_css_v` cache-buster. |
| Modify `access-hub/templates/_hubnav.html`, `templates/dashboard.html`, `static/hub.css`, `test_modal_layout.py` | Nav entry, section, modal, router and page title, styles, modal exemption. |
| Create `access-hub/static/purchasing.js` | The page script. |
| Create `.claude/dev-hub-purchasing.bat`; modify `.claude/launch.json` | Scratch Hub for the browser check (port 8192). |
| Tests | `test_purchasing_rules.py`, `test_purchasing_access.py`, `test_purchasing_access_db.py`, `test_purchasing_mirror.py`, `test_purchasing_refresh.py`, `test_purchasing_documents.py`, `test_purchase_pdf.py`, `test_purchasing_routes.py`, `test_purchasing_export.py`, `test_purchasing_page.py` |
| Docs | `docs/operations/CONFIGURATION-REFERENCE.md`, `docs/api/API-REFERENCE.md` (regenerated), `CHANGELOG.md`, `docs/ROADMAP.md` |

Facts the code relies on (checked read-only on the scratch copy, 2026-11-22): `T_PurchaseDocType` ids 1 QR, 2 QT, 3 PO, 4 AK, 5 SO, 6 PL, 7 IN, 8 CM with `FolderName` such as `C - Purchase Order`; `T_Directory` rows `Vendor Documents` = `Z:\Database\Vendor` and `Purchase Doc Attachements` = `Z:\Database\Documnts\Purchase`; `Qty` is a NOT NULL whole number, `Unit_Price`/`Ext_Price` are Currency; `T_PurchasingDocs.Project_ID` stores `T_Inquiry.Inquiry_ID`; the Hub's real connection (`access_bridge_test.get_connection`) is `autocommit=True`; ODBC `LIKE` uses `%`.

---

### Task 1: `purchasing_rules.py` (pure rules)

**Files:**
- Create: `access-hub/purchasing_rules.py`
- Test: `access-hub/test_purchasing_rules.py`

**Interfaces:**
- Consumes: `contact_documents.sanitize_name(raw) -> str`, `contact_documents.BadName`.
- Produces: `FIELDS`, `KEYS`, `COLUMN_OF`, `KIND`, `LINE_FIELDS`, `LINE_KEYS`, `LINE_COLUMN_OF`, `LINE_KIND`, `STATUSES = ("Open", "Close")`, `PO_TYPE_ID = 3`, `RECEIVING_TYPE_ID = 6`, `NUMBERED_TYPE_IDS = {1: "QR", 3: "PO"}`, `REQUIRED` (dict key -> message), `PurchaseError(fields)`, `parse_date(v) -> datetime | None`, `clean(payload) -> dict`, `clean_line(payload) -> dict`, `check_required(values, *, partial=False) -> dict`, `check_line(values, *, new) -> dict`, `apply_ref_po(values, current) -> None`, `is_receiving(row) -> bool`, `next_doc_number(code, existing, today=None) -> str`, `find_duplicates(doc_no, rows, exclude_id=None) -> list`, `ext_price(unit_price, qty) -> float | None`, `doc_total(lines) -> float`, `name_maps(look, contact_names) -> dict`, `with_names(row, maps) -> dict` (adds `doc_type`, `doc_code`, `vendor`, `job`, `billing`, `shipping`, `received`), `pdf_path(vendor_root, vendor, folder, doc_date, doc_no, job) -> Path`.
- API keys (header): `doc_type_id doc_no ref_po ref_doc1_type_id ref_doc1_no ref_doc2_type_id ref_doc2_no ref_doc3_type_id ref_doc3_no vendor_id project_id billing_id shipping_id created_by_id submitted_by_id approved_by_id doc_date submitted_date approved_date required_date freight_terms_id payment_terms_id notes notes_admin status`. Lines: `part_id size qty uom_id unit_price expected_date notes_part part_status notes_admin`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_purchasing_rules.py
from datetime import date, datetime

import pytest

import purchasing_rules as rules


def test_clean_types_every_kind_and_blanks_become_none():
    out = rules.clean({"doc_type_id": "3", "doc_no": "  PO260001 ", "vendor_id": 93, "doc_date": "2026-11-22", "status": "open",
                       "notes": "   ", "required_date": "2026-12-01T00:00:00", "unknown_key": "x"})
    assert out == {"doc_type_id": 3, "doc_no": "PO260001", "vendor_id": 93, "doc_date": datetime(2026, 11, 22), "status": "Open",
                   "notes": None, "required_date": datetime(2026, 12, 1)}


def test_clean_reports_every_bad_field():
    with pytest.raises(rules.PurchaseError) as e:
        rules.clean({"doc_type_id": "x", "vendor_id": 0, "doc_date": "22/11/2026", "status": "Pending", "doc_no": "P" * 256})
    assert set(e.value.fields) == {"doc_type_id", "vendor_id", "doc_date", "status", "doc_no"}


def test_clean_line_allows_negative_quantity_and_price_for_credit_memos():
    assert rules.clean_line({"qty": "-2", "unit_price": "-4.5", "part_id": 7, "part_status": "close"}) == \
        {"qty": -2, "unit_price": -4.5, "part_id": 7, "part_status": "Close"}
    with pytest.raises(rules.PurchaseError) as e:
        rules.clean_line({"qty": "1.5", "unit_price": "abc", "expected_date": "soon"})
    assert set(e.value.fields) == {"qty", "unit_price", "expected_date"}


def test_required_on_create_and_only_cleared_fields_on_edit():
    assert set(rules.check_required({})) == {"doc_type_id", "doc_no", "doc_date", "project_id", "billing_id", "shipping_id",
                                             "vendor_id", "status"}
    assert rules.check_required({"notes": "x"}, partial=True) == {}
    assert set(rules.check_required({"billing_id": None, "notes": "x"}, partial=True)) == {"billing_id"}


def test_line_requirements():
    assert set(rules.check_line({}, new=True)) == {"part_id", "qty"}
    assert rules.check_line({"size": "36x80"}, new=False) == {}
    assert set(rules.check_line({"qty": None}, new=False)) == {"qty"}


def test_next_number_takes_the_highest_po_or_qr_of_the_year():
    existing = ["PO260007", "QR260009", "po260003", "PO250120", "IN-77", None, "PO 260500"]
    assert rules.next_doc_number("PO", existing, date(2026, 11, 22)) == "PO260010"
    assert rules.next_doc_number("qr", existing, date(2026, 11, 22)) == "QR260010"
    assert rules.next_doc_number("PO", [], date(2027, 1, 2)) == "PO270001"


def test_next_number_never_falls_behind_the_access_counter():
    # Access numbers by counting every document whose number ends in <yy>NNNN; the Hub must not hand out a number below that
    existing = ["V26" + f"{i:04d}" for i in range(1, 13)]
    assert rules.next_doc_number("PO", existing, date(2026, 3, 1)) == "PO260013"


def test_only_po_and_qr_are_numbered():
    with pytest.raises(rules.PurchaseError) as e:
        rules.next_doc_number("IN", [], date(2026, 1, 1))
    assert set(e.value.fields) == {"doc_type_id"}


def test_duplicates_ignore_case_and_spaces_and_skip_the_document_itself():
    rows = [{"id": 1, "doc_type_id": 3, "doc_no": "PO260001"}, {"id": 2, "doc_type_id": 7, "doc_no": " po260001 "},
            {"id": 3, "doc_type_id": 7, "doc_no": None}]
    assert [r["id"] for r in rules.find_duplicates("PO260001", rows, exclude_id=1)] == [2]
    assert rules.find_duplicates("", rows) == []


def test_receiving_records_are_type_6_with_an_rcv_number():
    assert rules.is_receiving({"doc_type_id": 6, "doc_no": "RCV-20261010222657"})
    assert not rules.is_receiving({"doc_type_id": 6, "doc_no": "641318"})          # a real vendor packing list
    assert not rules.is_receiving({"doc_type_id": 3, "doc_no": "RCV-1"})


def test_a_purchase_order_refers_to_itself():
    v = {"doc_type_id": 3, "doc_no": "PO260001"}
    rules.apply_ref_po(v, {})
    assert v["ref_po"] == "PO260001"
    q = {"doc_no": "QR260002"}
    rules.apply_ref_po(q, {"doc_type_id": 1})
    assert "ref_po" not in q
    keep = {"doc_no": "PO260003", "ref_po": "PO250001"}
    rules.apply_ref_po(keep, {"doc_type_id": 3})
    assert keep["ref_po"] == "PO250001"


def test_totals_and_extended_price():
    assert rules.doc_total([{"qty": 6, "unit_price": 4.5}, {"qty": 2, "unit_price": None}, {"qty": -1, "unit_price": 3.25}]) == 23.75
    assert rules.ext_price(4.5, 6) == 27.0 and rules.ext_price(None, 6) is None


def test_names_come_from_the_lookups_and_unknown_ids_stay_blank():
    look = {"types": [{"id": 3, "name": "Purchase Order", "code": "PO", "folder": "C - Purchase Order"}],
            "jobs": [{"id": 1164, "name": "Stock"}]}
    maps = rules.name_maps(look, {"93": "Acme Supply", "1816": "D&M Fabrications, Inc."})
    row = rules.with_names({"id": 1, "doc_type_id": 3, "doc_no": "PO260001", "vendor_id": 93, "project_id": 999, "billing_id": 1816,
                            "shipping_id": None}, maps)
    assert (row["doc_type"], row["doc_code"], row["vendor"], row["job"], row["billing"], row["shipping"], row["received"]) == \
        ("Purchase Order", "PO", "Acme Supply", "", "D&M Fabrications, Inc.", "", False)


def test_pdf_path_follows_the_filing_rule(tmp_path):
    p = rules.pdf_path(tmp_path, "Acme Supply", "C - Purchase Order", "2026-11-22T00:00:00", "PO260001", "Stock")
    assert p == tmp_path / "Acme Supply" / "C - Purchase Order" / "20261122 - PO260001 - Stock.pdf"
    odd = rules.pdf_path(tmp_path, 'A/B "Co"', "C - Purchase Order", None, "PO 22/03", "")
    assert odd.parent.parent.parent == tmp_path and odd.parent.parent.name == "A-B Co" and odd.name.endswith(" - PO 22-03.pdf")
    with pytest.raises(rules.PurchaseError) as e:
        rules.pdf_path(tmp_path, "", "", "2026-11-22", "", "Stock")
    assert set(e.value.fields) == {"vendor_id", "doc_type_id", "doc_no"}
```

- [ ] **Step 2: Run it to verify it fails**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_rules.py -q -p no:cacheprovider`
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'purchasing_rules'`.

- [ ] **Step 3: Write the implementation**

```python
# access-hub/purchasing_rules.py
"""
Purchasing rules that need no database: the header and line fields, how input is cleaned, what a save needs, the PO/QR number, document
totals, which rows are the inventory app's receiving records, the names a row shows and where its PDF is filed. Used by
purchasing_access (writes), the mirror refresh and purchasing_routes. Nothing here reads or writes Access or the disk.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional

from contact_documents import BadName, sanitize_name

# (api key, Access column, kind, max length or None). kinds: text, lookup (positive id), date, status (Open/Close)
FIELDS = [
    ("doc_type_id", "DocType_ID", "lookup", None), ("doc_no", "Doc_No", "text", 255), ("ref_po", "RefPO", "text", 255),
    ("ref_doc1_type_id", "RefDoc1Type_ID", "lookup", None), ("ref_doc1_no", "RefDoc1_No", "text", 255),
    ("ref_doc2_type_id", "RefDoc2Type_ID", "lookup", None), ("ref_doc2_no", "RefDoc2_No", "text", 255),
    ("ref_doc3_type_id", "RefDoc3Type_ID", "lookup", None), ("ref_doc3_no", "RefDoc3_No", "text", 255),
    ("vendor_id", "Vendor_ID", "lookup", None), ("project_id", "Project_ID", "lookup", None),
    ("billing_id", "BillingAddrs_ID", "lookup", None), ("shipping_id", "ShippingAddrs_ID", "lookup", None),
    ("created_by_id", "CreatedBy_ID", "lookup", None), ("submitted_by_id", "SubmittedBy_ID", "lookup", None),
    ("approved_by_id", "ApprovedBy_ID", "lookup", None),
    ("doc_date", "Created_Date", "date", None), ("submitted_date", "Submitted_Date", "date", None),
    ("approved_date", "Approved_Date", "date", None), ("required_date", "Required_Date", "date", None),
    ("freight_terms_id", "FreightTerms_ID", "lookup", None), ("payment_terms_id", "PaymentTerms_ID", "lookup", None),
    ("notes", "Notes", "text", None), ("notes_admin", "Notes_Admin", "text", None), ("status", "DocStatus", "status", None),
]
# line kinds add qty (any whole number: credit memos are negative) and price (any finite number)
LINE_FIELDS = [
    ("part_id", "Part_ID", "lookup", None), ("size", "Size", "text", 255), ("qty", "Qty", "qty", None),
    ("uom_id", "UOM_ID", "lookup", None), ("unit_price", "Unit_Price", "price", None), ("expected_date", "Expected_Date", "date", None),
    ("notes_part", "Notes_Part", "text", None), ("part_status", "PartStatus", "status", None), ("notes_admin", "Notes_Admin", "text", None),
]
KEYS = [f[0] for f in FIELDS]
COLUMN_OF = {f[0]: f[1] for f in FIELDS}
KIND = {f[0]: f[2] for f in FIELDS}
LINE_KEYS = [f[0] for f in LINE_FIELDS]
LINE_COLUMN_OF = {f[0]: f[1] for f in LINE_FIELDS}
LINE_KIND = {f[0]: f[2] for f in LINE_FIELDS}
_INT_MAX = 2147483647

STATUSES = ("Open", "Close")
PO_TYPE_ID = 3                         # T_PurchaseDocType 'Purchase Order'
RECEIVING_TYPE_ID = 6                  # 'Vendor Packing List'; the inventory app's receiving records use it with an RCV- number
NUMBERED_TYPE_IDS = {1: "QR", 3: "PO"}  # the only types Access numbers itself (Cmd CBT_DocNum)
# What the Access form (CBT_Save_Click) insists on, with the message shown next to the field
REQUIRED = {"doc_type_id": "Choose the document type", "doc_no": "Enter the document number", "doc_date": "Enter the document date",
            "project_id": "Choose the job", "billing_id": "Choose the billing address", "shipping_id": "Choose the shipping address",
            "vendor_id": "Choose the vendor", "status": "Choose the status"}


class PurchaseError(Exception):
    """Input that cannot be saved. `fields` maps an api key (or 'lines.<index>.<key>') to a message shown next to that field."""

    def __init__(self, fields: dict):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


def parse_date(v) -> Optional[datetime]:
    """A date from the browser ('2026-11-22', an ISO date-time) or the database; None when it is not one (years 1900-2100 only)."""
    if isinstance(v, datetime):
        return v.replace(microsecond=0)
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(s, fmt)
            break
        except ValueError:
            continue
    else:
        return None
    return d if 1900 <= d.year <= 2100 else None


def _clean_one(kind: str, maxlen: Optional[int], v):
    """(cleaned value, error message or None)."""
    if isinstance(v, str):
        v = v.strip() or None
    if v is None:
        return None, None
    if kind in ("lookup", "qty"):
        if isinstance(v, bool) or (isinstance(v, float) and not v.is_integer()):
            return None, "Must be a whole number"
        try:
            n = int(v) if isinstance(v, (int, float)) else int(str(v))
        except (TypeError, ValueError):
            return None, "Must be a whole number"
        if abs(n) > _INT_MAX:
            return None, "Too large"
        if kind == "lookup" and n < 1:
            return None, "Choose a value"
        return n, None
    if kind == "price":
        if isinstance(v, bool):
            return None, "Must be a number"
        try:
            n = float(v)
        except (TypeError, ValueError):
            return None, "Must be a number"
        if not math.isfinite(n) or abs(n) > 1e12:
            return None, "Must be a number"
        return round(n, 4), None
    if kind == "date":
        d = parse_date(v)
        return (d, None) if d else (None, "Enter a date (YYYY-MM-DD)")
    if kind == "status":
        s = str(v).strip().capitalize()
        return (s, None) if s in STATUSES else (None, "Choose Open or Close")
    v = str(v)
    if maxlen and len(v) > maxlen:
        return None, f"Too long (at most {maxlen} characters)"
    return v, None


def _clean(payload: dict, fields: list) -> dict:
    out, errors = {}, {}
    for key, _col, kind, maxlen in fields:
        if key not in payload:
            continue
        val, err = _clean_one(kind, maxlen, payload[key])
        if err:
            errors[key] = err
        else:
            out[key] = val
    if errors:
        raise PurchaseError(errors)
    return out


def clean(payload: dict) -> dict:
    """Known header fields only; strings stripped and blank -> None; ids, dates and status typed. Raises PurchaseError listing every bad field."""
    return _clean(payload, FIELDS)


def clean_line(payload: dict) -> dict:
    """The same for one line."""
    return _clean(payload, LINE_FIELDS)


def check_required(values: dict, *, partial: bool = False) -> dict:
    """What is missing. A new document needs every REQUIRED field. An edit (partial) only reports a required field the edit itself
    clears, so an old document that never had, say, a billing address can still have its notes changed."""
    return {k: m for k, m in REQUIRED.items() if (k in values or not partial) and values.get(k) in (None, "")}


def check_line(values: dict, *, new: bool) -> dict:
    """A new line needs a part and a quantity (Qty is a required column); an edited line may not clear its quantity."""
    missing = {}
    if new and not values.get("part_id"):
        missing["part_id"] = "Choose the part"
    if (new or "qty" in values) and values.get("qty") is None:
        missing["qty"] = "Enter the quantity"
    return missing


def apply_ref_po(values: dict, current: dict) -> None:
    """A purchase order refers to itself: when its number is set and RefPO is not sent, RefPO follows the number (Access CBT_DocNum)."""
    type_id = values.get("doc_type_id", current.get("doc_type_id"))
    if type_id == PO_TYPE_ID and values.get("doc_no") and "ref_po" not in values:
        values["ref_po"] = values["doc_no"]


def is_receiving(row: dict) -> bool:
    """A goods-received record written by the inventory phone app: type 6 with an RCV- number. Read-only in the Hub."""
    return row.get("doc_type_id") == RECEIVING_TYPE_ID and str(row.get("doc_no") or "").strip().upper().startswith("RCV-")


def _norm(s) -> str:
    return " ".join(str(s or "").lower().split())


def next_doc_number(code: str, existing: Iterable, today: Optional[date] = None) -> str:
    """<code><yy><NNNN>: the highest PO/QR suffix already used this year plus one. Access counts the documents whose number ends in
    <yy>NNNN instead (Q_MaxDocNum), so the Hub never goes below that count either and the two never hand out the same next number."""
    code = (code or "").strip().upper()
    if code not in NUMBERED_TYPE_IDS.values():
        raise PurchaseError({"doc_type_id": "Only purchase orders and quote requests get an automatic number"})
    yy = f"{(today or date.today()).year % 100:02d}"
    rx = re.compile(r"(?:PO|QR)" + yy + r"(\d{4,})", re.I)
    nums = [str(n or "").strip() for n in existing]
    top = max([int(m.group(1)) for m in map(rx.fullmatch, nums) if m] or [0])
    access_count = sum(1 for n in nums if len(n) >= 6 and n[-6:-4] == yy)
    return f"{code}{yy}{max(top, access_count) + 1:04d}"


def find_duplicates(doc_no: Optional[str], rows: Iterable[dict], exclude_id: Optional[int] = None) -> list:
    """Rows ({id, doc_type_id, doc_no}) that already use this number, ignoring case and extra spaces; blank never matches."""
    want = _norm(doc_no)
    if not want:
        return []
    return [r for r in rows if _norm(r.get("doc_no")) == want and (exclude_id is None or int(r["id"]) != int(exclude_id))]


def ext_price(unit_price, qty) -> Optional[float]:
    """Ext_Price as Access stores it: Unit_Price x Qty (None when either is missing)."""
    if unit_price is None or qty is None:
        return None
    return round(float(unit_price) * int(qty), 4)


def doc_total(lines: Iterable[dict]) -> float:
    """The document total the Access form shows: the sum of Unit_Price x Qty over the lines."""
    return round(sum(float(ln.get("unit_price") or 0) * int(ln.get("qty") or 0) for ln in lines), 2)


def name_maps(look: dict, contact_names: dict) -> dict:
    """Lookups as dictionaries, built once per refresh or request (2,000+ jobs)."""
    return {"types": {t["id"]: t for t in look.get("types") or []}, "jobs": {j["id"]: j.get("name") or "" for j in look.get("jobs") or []},
            "contacts": {str(k): v for k, v in (contact_names or {}).items()}}


def with_names(row: dict, maps: dict) -> dict:
    """A row from Access (ids only) plus the names the screens show. An id that is in no list gets a blank name."""
    t = maps["types"].get(row.get("doc_type_id")) or {}
    c = maps["contacts"]

    def contact(key):
        return c.get(str(row.get(key)), "") if row.get(key) else ""
    out = dict(row)
    out.update(doc_type=t.get("name") or "", doc_code=t.get("code") or "", vendor=contact("vendor_id"),
               job=maps["jobs"].get(row.get("project_id"), ""), billing=contact("billing_id"), shipping=contact("shipping_id"),
               received=is_receiving(row))
    return out


def _safe_part(s) -> str:
    return sanitize_name(str(s or "").replace("/", "-").replace("\\", "-"))


def pdf_path(vendor_root: Path, vendor: str, folder: str, doc_date, doc_no: str, job: str) -> Path:
    """The filing rule: <Vendor Documents>\\<vendor>\\<type FolderName>\\<yyyymmdd> - <Doc_No> - <job name>.pdf. The date is the
    document date (today when blank); each part is made safe as one file or folder name."""
    errors = {}
    try:
        v = _safe_part(vendor)
    except BadName:
        errors["vendor_id"] = "Choose the vendor before making the PDF"
    try:
        f = _safe_part(folder)
    except BadName:
        errors["doc_type_id"] = "Choose the document type before making the PDF"
    if not (doc_no or "").strip():
        errors["doc_no"] = "Enter the document number before making the PDF"
    if errors:
        raise PurchaseError(errors)
    d = parse_date(doc_date) if doc_date else None
    stem = " - ".join(s for s in ((d or datetime.now()).strftime("%Y%m%d"), doc_no.strip(), (job or "").strip()) if s)
    return Path(vendor_root) / v / f / _safe_part(stem + ".pdf")
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_rules.py -q -p no:cacheprovider`
Expected: `14 passed`.

---

### Task 2: `purchasing_access.py` (gateway, in-memory backend, service)

**Files:**
- Create: `access-hub/purchasing_access.py`
- Test: `access-hub/test_purchasing_access.py`

**Interfaces:**
- Consumes: everything Task 1 produces; `contacts_access.ConflictError(modified_by, date_modified, current)`, `NotFound`, `ReferencedError(refs)`, `SavedNotReread`; `email_access.EmailConfigUnavailable`; `mirror.store.mirror_store().purchase_doc_numbers()` (added in Task 4; until then the `try` in `_all_numbers` swallows its absence).
- Produces: exceptions `ReadOnlyDoc`, `DuplicateNumber(matches)` and the re-exported `ConflictError`, `NotFound`, `ReferencedError`, `SavedNotReread`, `EmailConfigUnavailable`, `PurchaseError`; constants `USER`, `SELECT_SQL`, `LINE_SELECT_SQL`, `TOTALS_SQL`, `CONTACT_NAMES_SQL`, `JOBS_SQL`, `LOOKUPS` (tuple of `(key, sql, params, make)`); readers `read_all_docs(cur) -> list`, `read_totals(cur) -> {doc_id: (count, total)}`, `read_lookups(cur, prev) -> dict` with keys `types vendors jobs billing shipping employees uoms freight payment_terms`; `person(first, last) -> str`; classes `MemoryBackend`, `AccessBackend(conn_factory=None)` with the same methods (`read_doc numbers insert_doc update_doc delete_doc references list_lines save_lines count_files list_files get_file add_file remove_file`); `set_backend(b)`; service `require_doc(doc_id)`, `require_writable(doc_id)`, `next_number(type_id, *, today=None)`, `create_doc(payload, *, force=False)`, `update_doc(doc_id, payload, *, expected_modified, force=False)`, `list_lines(doc_id)`, `save_lines(doc_id, lines, *, expected_modified) -> (header, lines)`, `list_references(doc_id)`, `delete_doc(doc_id)`, `count_files`, `list_files`, `get_file(doc_id, file_id)`, `add_file(doc_id, name, path)`, `remove_file(doc_id, file_id)` — every service function also takes `backend=` (keyword).
- Row shape: header = the Task 1 keys plus `id date_created date_modified created_by modified_by` (dates as ISO strings, lookup `0` read as `None`); line = `id doc_id item_no ext_price date_created date_modified` plus the line keys; attachment = `id doc_id name path`.
- `save_lines` contract: `lines` is the whole set in display order; an item with `id` is an existing line (only changed keys needed), one without is new; existing lines left out are deleted; `Item_No` = position + 1; validation errors are keyed `lines.<index>.<key>`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_purchasing_access.py
import pytest

import purchasing_access as pa
import purchasing_rules as rules

HEAD = {"doc_type_id": 3, "doc_no": "PO260001", "doc_date": "2026-11-22", "project_id": 1164, "billing_id": 1816, "shipping_id": 1817,
        "vendor_id": 93, "status": "Open"}


@pytest.fixture()
def mem():
    m = pa.MemoryBackend()
    pa.set_backend(m)
    yield m
    pa.set_backend(None)


def _old(mem, doc_id, **kw):
    """A document as Access holds it, written by something other than the Hub."""
    row = {k: None for k in rules.KEYS}
    row.update(id=doc_id, date_created=None, date_modified=None, created_by=None, modified_by=None)
    row.update(kw)
    mem.docs[doc_id] = row


def test_create_needs_the_access_form_fields_and_sets_ref_po(mem):
    with pytest.raises(rules.PurchaseError) as e:
        pa.create_doc({"doc_no": "PO260001"})
    assert "vendor_id" in e.value.fields and "status" not in e.value.fields      # status defaults to Open
    row = pa.create_doc(HEAD)
    assert row["id"] == 1 and row["ref_po"] == "PO260001" and row["status"] == "Open" and row["created_by"] == "Hub (owner)"
    assert row["doc_date"] == "2026-11-22T00:00:00"


def test_a_po_number_already_used_needs_force_but_vendor_numbers_may_repeat(mem):
    pa.create_doc(HEAD)
    with pytest.raises(pa.DuplicateNumber) as e:
        pa.create_doc({**HEAD, "doc_no": "po260001"})
    assert [m["id"] for m in e.value.matches] == [1]
    assert pa.create_doc({**HEAD, "doc_no": "PO260001"}, force=True)["id"] == 2
    invoice = {**HEAD, "doc_type_id": 7, "doc_no": "1036717"}
    pa.create_doc(invoice)
    assert pa.create_doc(invoice)["doc_no"] == "1036717"


def test_next_number_is_only_for_po_and_qr(mem):
    from datetime import date
    pa.create_doc({**HEAD, "doc_no": "PO260007"})
    assert pa.next_number(3, today=date(2026, 11, 22)) == "PO260008"
    assert pa.next_number(1, today=date(2026, 11, 22)) == "QR260008"
    with pytest.raises(rules.PurchaseError):
        pa.next_number(7)


def test_update_sends_only_changes_checks_the_stamp_and_refuses_clearing_a_required_field(mem):
    row = pa.create_doc(HEAD)
    assert pa.update_doc(1, {"doc_no": "PO260001", "doc_date": "2026-11-22"}, expected_modified=row["date_modified"]) == row
    out = pa.update_doc(1, {"notes": "Call before delivery"}, expected_modified=row["date_modified"])
    assert out["notes"] == "Call before delivery" and out["date_modified"] != row["date_modified"]
    with pytest.raises(pa.ConflictError):
        pa.update_doc(1, {"notes": "x"}, expected_modified=row["date_modified"])
    with pytest.raises(rules.PurchaseError) as e:
        pa.update_doc(1, {"billing_id": ""}, expected_modified=out["date_modified"])
    assert set(e.value.fields) == {"billing_id"}


def test_an_old_document_without_a_billing_address_can_still_be_edited(mem):
    _old(mem, 9, doc_type_id=7, doc_no="V1", vendor_id=93)
    assert pa.update_doc(9, {"notes": "paid"}, expected_modified=None)["notes"] == "paid"


def test_receiving_records_are_read_only(mem):
    _old(mem, 5, doc_type_id=6, doc_no="RCV-20261010222657")
    with pytest.raises(pa.ReadOnlyDoc):
        pa.update_doc(5, {"notes": "x"}, expected_modified=None)
    with pytest.raises(pa.ReadOnlyDoc):
        pa.save_lines(5, [], expected_modified=None)
    with pytest.raises(pa.ReadOnlyDoc):
        pa.delete_doc(5)
    with pytest.raises(rules.PurchaseError):
        pa.create_doc({**HEAD, "doc_type_id": 6, "doc_no": "RCV-1"})


def test_save_lines_adds_edits_reorders_and_removes_in_one_go(mem):
    row = pa.create_doc(HEAD)
    doc, lines = pa.save_lines(1, [{"part_id": 2, "qty": 6, "unit_price": 4.5}, {"part_id": 3, "qty": "2", "size": "36x80"}],
                               expected_modified=row["date_modified"])
    assert [(ln["item_no"], ln["ext_price"], ln["part_status"]) for ln in lines] == [(1, 27.0, "Open"), (2, None, "Open")]
    assert doc["date_modified"] != row["date_modified"]                  # the header carries the version of the line set too
    a, b = lines
    doc, lines = pa.save_lines(1, [{"id": b["id"], "unit_price": 10}, {"part_id": 4, "qty": 1, "unit_price": 1}],
                               expected_modified=doc["date_modified"])
    assert [(ln["item_no"], ln["part_id"], ln["ext_price"]) for ln in lines] == [(1, 3, 20.0), (2, 4, 1.0)]
    assert all(ln["id"] != a["id"] for ln in lines)


def test_lines_need_the_current_version_and_known_line_ids(mem):
    row = pa.create_doc(HEAD)
    doc, lines = pa.save_lines(1, [{"part_id": 2, "qty": 1}], expected_modified=row["date_modified"])
    with pytest.raises(pa.ConflictError):
        pa.save_lines(1, [], expected_modified=row["date_modified"])
    with pytest.raises(pa.ConflictError):
        pa.save_lines(1, [{"id": 999, "qty": 2}], expected_modified=doc["date_modified"])
    with pytest.raises(pa.ConflictError):
        pa.save_lines(1, [{"id": lines[0]["id"]}, {"id": lines[0]["id"]}], expected_modified=doc["date_modified"])


def test_line_errors_name_the_line_and_the_field(mem):
    row = pa.create_doc(HEAD)
    with pytest.raises(rules.PurchaseError) as e:
        pa.save_lines(1, [{"part_id": 2, "qty": 1}, {"qty": "x"}], expected_modified=row["date_modified"])
    assert e.value.fields == {"lines.1.qty": "Must be a whole number"}
    with pytest.raises(rules.PurchaseError) as e:
        pa.save_lines(1, [{"size": "x"}], expected_modified=row["date_modified"])
    assert set(e.value.fields) == {"lines.0.part_id", "lines.0.qty"}
    assert pa.list_lines(1) == []


def test_untouched_lines_keep_their_old_values_and_a_changed_one_loses_a_bad_status(mem):
    row = pa.create_doc(HEAD)
    doc, lines = pa.save_lines(1, [{"part_id": 2, "qty": 1}, {"part_id": 3, "qty": 1}], expected_modified=row["date_modified"])
    for ln in mem.lines.values():
        ln.update(part_status="#N/A", ext_price=99.0)
    doc, lines = pa.save_lines(1, [{"id": lines[0]["id"], "qty": 5}, {"id": lines[1]["id"]}], expected_modified=doc["date_modified"])
    assert [(ln["qty"], ln["part_status"], ln["ext_price"]) for ln in lines] == [(5, None, None), (1, "#N/A", 99.0)]


def test_an_unchanged_line_set_writes_nothing(mem):
    row = pa.create_doc(HEAD)
    doc, lines = pa.save_lines(1, [{"part_id": 2, "qty": 1}], expected_modified=row["date_modified"])
    again, same = pa.save_lines(1, [{"id": lines[0]["id"], "qty": "1"}], expected_modified=doc["date_modified"])
    assert again["date_modified"] == doc["date_modified"] and same == lines


def test_a_failed_line_write_leaves_the_old_lines(mem):
    row = pa.create_doc(HEAD)
    doc, _ = pa.save_lines(1, [{"part_id": 2, "qty": 1}], expected_modified=row["date_modified"])
    mem.fail_lines = True
    with pytest.raises(RuntimeError):
        pa.save_lines(1, [{"part_id": 3, "qty": 2}], expected_modified=doc["date_modified"])
    assert [ln["part_id"] for ln in pa.list_lines(1)] == [2]


def test_delete_is_refused_while_lines_attachments_or_other_documents_use_it(mem):
    row = pa.create_doc(HEAD)
    doc, _ = pa.save_lines(1, [{"part_id": 2, "qty": 1}], expected_modified=row["date_modified"])
    with pytest.raises(pa.ReferencedError) as e:
        pa.delete_doc(1)
    assert e.value.refs[0]["where"].startswith("1 line;")
    pa.save_lines(1, [], expected_modified=doc["date_modified"])
    f = pa.add_file(1, "quote.pdf", r"C:\x\1 - quote.pdf")
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(1)
    pa.remove_file(1, f["id"])
    pa.create_doc({**HEAD, "doc_type_id": 7, "doc_no": "INV-9", "ref_po": "PO260001"})
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(1)
    pa.delete_doc(2)
    pa.delete_doc(1)
    assert mem.docs == {}


def test_delete_fails_safe_and_access_down_is_reported(mem):
    pa.create_doc(HEAD)
    mem.refs_fail = True
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(1)
    assert 1 in mem.docs
    mem.refs_fail = False
    mem.down = True
    with pytest.raises(pa.EmailConfigUnavailable):
        pa.list_references(1)


def test_attachment_rows_round_trip(mem):
    pa.create_doc(HEAD)
    f = pa.add_file(1, "quote.pdf", r"C:\x\1 - quote.pdf")
    assert pa.count_files(1) == 1 and pa.get_file(1, f["id"])["name"] == "quote.pdf"
    with pytest.raises(pa.NotFound):
        pa.get_file(2, f["id"])
    pa.remove_file(1, f["id"])
    assert pa.list_files(1) == []


def test_sql_never_names_the_attachment_column_or_the_password():
    assert "[Documents]" not in pa.SELECT_SQL and "Password" not in " ".join(sql for _, sql, _, _ in pa.LOOKUPS)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_access.py -q -p no:cacheprovider`
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'purchasing_access'`.

- [ ] **Step 3: Write the implementation**

```python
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


def create_doc(payload: dict, *, force: bool = False, backend: Any = None) -> dict:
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


def save_lines(doc_id: int, lines: list, *, expected_modified: Optional[str], backend: Any = None) -> tuple:
    """Replace the document's line set in one Access transaction and return (header, lines). `lines` is the whole set in display order:
    an item with an `id` is an existing line (only its changed keys need be sent), one without is new; existing lines left out are
    deleted. Item_No follows the order (1, 2, 3 ...). Lines nobody touched are not rewritten. A failure leaves every old line as it was."""
    be = _be(backend)
    current = require_writable(doc_id, backend=be)
    _check_stamp(current, expected_modified)
    have = {ln["id"]: ln for ln in be.list_lines(doc_id)}
    errors, updates, inserts, keep = {}, {}, [], set()
    for i, raw in enumerate(lines or []):
        item = dict(raw or {})
        lid = item.pop("id", None)
        if lid is not None:
            lid = int(lid)
            old = have.get(lid)
            if old is None or lid in keep:     # deleted meanwhile, or sent twice: the screen is out of date
                raise ConflictError(current.get("modified_by"), current.get("date_modified"), current)
            keep.add(lid)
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
            vals.update(item_no=i + 1, ext_price=rules.ext_price(vals.get("unit_price"), vals.get("qty")))
            inserts.append(vals)
            continue
        if vals and old.get("part_status") not in (None, *rules.STATUSES) and "part_status" not in vals:
            vals["part_status"] = None         # '#N/A' and other odd values are blanked when the line is saved
        if "qty" in vals or "unit_price" in vals:
            vals["ext_price"] = rules.ext_price(vals.get("unit_price", old.get("unit_price")), vals.get("qty", old.get("qty")))
        if old.get("item_no") != i + 1:
            vals["item_no"] = i + 1
        if vals:
            updates[lid] = vals
    if errors:
        raise PurchaseError(errors)
    deletes = [lid for lid in have if lid not in keep]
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
    return _be(backend).add_file(doc_id, name, path)


def remove_file(doc_id: int, file_id: int, *, backend: Any = None) -> None:
    _be(backend).remove_file(doc_id, file_id)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_access.py test_purchasing_rules.py -q -p no:cacheprovider`
Expected: `30 passed`.

---

### Task 3: `AccessBackend` against a temporary copy of the scratch back end (integration)

**Files:**
- Test: `access-hub/test_purchasing_access_db.py`
- Modify only if a test fails: `access-hub/purchasing_access.py`

**Interfaces:**
- Consumes: `AccessBackend(conn_factory)`, the readers and service functions from Task 2.
- Produces: proof on real ACE that the bracketed SQL runs, the line transaction rolls back (the factory opens connections with `autocommit=True`, like production), numbering reads the real numbers, receiving rows are refused and attachment rows round-trip. The test copies the scratch file into `tmp_path`; it is skipped when `D:\HubDev\e2e\DBMS_be.e2e.accdb` is absent.

- [ ] **Step 1: Write the test**

```python
# access-hub/test_purchasing_access_db.py
"""AccessBackend against a COPY of the scratch Access database made inside the test (never the live share, never the scratch file
itself). Skipped when the scratch file is not there."""
import shutil
from datetime import date
from pathlib import Path

import pytest

import purchasing_access as pa
import purchasing_rules as rules

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")
pytestmark = pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")


def _factory(path):
    import pyodbc

    def make():
        # autocommit like the Hub's real connection (access_bridge_test.get_connection): proves the line transaction switches it off
        return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={path};", autocommit=True)
    return make


@pytest.fixture()
def copy(tmp_path):
    dst = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, dst)
    return dst


@pytest.fixture()
def be(copy):
    return pa.AccessBackend(conn_factory=_factory(copy))


@pytest.fixture()
def look(be):
    conn = be._conn()
    try:
        return pa.read_lookups(conn.cursor(), {})
    finally:
        conn.close()


def _head(look, **kw):
    v = {"doc_type_id": 3, "doc_no": "ZZPLAN-1", "doc_date": "2026-11-22", "project_id": look["jobs"][0]["id"],
         "billing_id": look["billing"][0]["id"], "shipping_id": look["shipping"][0]["id"], "vendor_id": look["vendors"][0]["id"],
         "status": "Open"}
    v.update(kw)
    return v


def test_readers_see_the_real_tables(be, look):
    conn = be._conn()
    try:
        cur = conn.cursor()
        rows = pa.read_all_docs(cur)
        totals = pa.read_totals(cur)
    finally:
        conn.close()
    assert len(rows) > 5000 and all("documents" not in r for r in rows)
    assert sum(1 for r in rows if rules.is_receiving(r)) > 1000
    assert all(isinstance(n, int) and isinstance(t, float) for n, t in totals.values())
    assert {t["code"] for t in look["types"]} == {"QR", "QT", "PO", "AK", "SO", "PL", "IN", "CM"}
    assert look["billing"] and look["shipping"] and look["employees"] and look["vendors"] and len(look["jobs"]) > 1000
    assert all(set(e) == {"id", "name"} for e in look["employees"])          # never the Password column


def test_create_edit_lines_and_delete_round_trip(be, look):
    row = pa.create_doc(_head(look), backend=be)
    assert row["ref_po"] == "ZZPLAN-1" and row["created_by"] == "Hub (owner)" and row["doc_date"].startswith("2026-11-22")
    row = pa.update_doc(row["id"], {"notes": "plan test"}, expected_modified=row["date_modified"], backend=be)
    assert row["notes"] == "plan test"
    doc, lines = pa.save_lines(row["id"], [{"part_id": 2, "qty": 6, "unit_price": 4.5},
                                           {"part_id": 2, "qty": -1, "unit_price": 3.25, "size": "36x80"}],
                               expected_modified=row["date_modified"], backend=be)
    assert [(ln["item_no"], ln["qty"], ln["ext_price"], ln["part_status"]) for ln in lines] == [(1, 6, 27.0, "Open"), (2, -1, -3.25, "Open")]
    a, b = lines
    doc, lines = pa.save_lines(row["id"], [{"id": b["id"], "qty": 2}, {"part_id": 2, "qty": 1, "unit_price": 1}],
                               expected_modified=doc["date_modified"], backend=be)
    assert [(ln["id"] == b["id"], ln["item_no"], ln["ext_price"]) for ln in lines] == [(True, 1, 6.5), (False, 2, 1.0)]
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(row["id"], backend=be)
    doc, lines = pa.save_lines(row["id"], [], expected_modified=doc["date_modified"], backend=be)
    assert lines == []
    pa.delete_doc(row["id"], backend=be)
    assert be.read_doc(row["id"]) is None


class _FailOnLineInsert:
    """Wraps a pyodbc connection: every INSERT into T_PurchaseDocDetails fails, as a locked table or a bad value would."""

    def __init__(self, conn):
        self._c = conn

    @property
    def autocommit(self):
        return self._c.autocommit

    @autocommit.setter
    def autocommit(self, value):
        self._c.autocommit = value

    def cursor(self):
        return _FailingCursor(self._c.cursor())

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        self._c.close()


class _FailingCursor:
    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, *args):
        if sql.startswith("INSERT INTO T_PurchaseDocDetails"):
            raise RuntimeError("simulated failure")
        self._cur.execute(sql, *args)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


def test_a_failed_line_write_leaves_every_old_line(be, look, copy):
    row = pa.create_doc(_head(look, doc_no="ZZPLAN-2"), backend=be)
    doc, lines = pa.save_lines(row["id"], [{"part_id": 2, "qty": 1, "unit_price": 5}], expected_modified=row["date_modified"], backend=be)
    real = _factory(copy)
    bad = pa.AccessBackend(conn_factory=lambda: _FailOnLineInsert(real()))
    with pytest.raises(RuntimeError):
        pa.save_lines(row["id"], [{"id": lines[0]["id"], "qty": 9}, {"part_id": 2, "qty": 3}], expected_modified=doc["date_modified"],
                      backend=bad)
    assert [(ln["id"], ln["qty"]) for ln in pa.list_lines(row["id"], backend=be)] == [(lines[0]["id"], 1)]   # the update was rolled back
    assert be.read_doc(row["id"])["date_modified"] == doc["date_modified"]
    pa.save_lines(row["id"], [], expected_modified=doc["date_modified"], backend=be)
    pa.delete_doc(row["id"], backend=be)


def test_next_number_and_duplicate_check_use_the_real_numbers(be, look):
    assert pa.next_number(3, today=date(2024, 9, 10), backend=be) == "PO249798"    # the scratch copy's last 2024 PO is PO249797
    with pytest.raises(pa.DuplicateNumber):
        pa.create_doc(_head(look, doc_no="po249797"), backend=be)


def test_receiving_rows_are_refused(be):
    conn = be._conn()
    try:
        rid = conn.cursor().execute("SELECT TOP 1 [ID] FROM T_PurchasingDocs WHERE [DocType_ID] = 6 AND [Doc_No] LIKE 'RCV-%'").fetchone()[0]
    finally:
        conn.close()
    with pytest.raises(pa.ReadOnlyDoc):
        pa.update_doc(rid, {"notes": "x"}, expected_modified=None, backend=be)


def test_attachment_rows_round_trip(be, look):
    row = pa.create_doc(_head(look, doc_no="ZZPLAN-3"), backend=be)
    f = pa.add_file(row["id"], "quote.pdf", rf"C:\x\{row['id']} - quote.pdf", backend=be)
    assert pa.count_files(row["id"], backend=be) == 1 and pa.get_file(row["id"], f["id"], backend=be)["name"] == "quote.pdf"
    with pytest.raises(pa.ReferencedError):
        pa.delete_doc(row["id"], backend=be)
    pa.remove_file(row["id"], f["id"], backend=be)
    pa.delete_doc(row["id"], backend=be)
    assert be.read_doc(row["id"]) is None
```

- [ ] **Step 2: Run it**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_access_db.py -q -p no:cacheprovider`
Expected: `6 passed` (about 30 s: each test copies the back end). It exercises Task 2's code, so it may pass at once; if a test fails, fix `purchasing_access.py` (never the test's expectations about Access) and run again. Afterwards confirm the scratch file itself is unchanged: its modified time is the same as before the run.

---

### Task 4: Mirror table `purchase_docs` and the refresh

**Files:**
- Modify: `access-hub/mirror/store.py` (imports, constants, tombstone dict, schema, methods)
- Modify: `access-hub/mirror/refresh.py` (new `refresh_purchase_docs`, register in `refresh_all`)
- Test: `access-hub/test_purchasing_mirror.py`, `access-hub/test_purchasing_refresh.py`

**Interfaces:**
- Consumes: `purchasing_rules.is_receiving`, `name_maps`, `with_names`; `purchasing_access.read_all_docs`, `read_totals`, `read_lookups`, `CONTACT_NAMES_SQL`; `MirrorStore._like`, `get_meta`, `set_meta`.
- Produces on `MirrorStore`: `replace_purchase_docs(rows, now=None) -> int`, `upsert_purchase_doc(row)`, `remove_purchase_doc(doc_id, now=None)`, `get_purchase_doc(doc_id) -> dict | None` (the whole stored row plus `line_count`, `total`, `received: bool`), `purchase_doc_numbers() -> [{id, doc_type_id, doc_no}]`, `list_purchase_docs(q="", doc_type_id=None, vendor_id=None, project_id=None, status="", date_from="", date_to="", received=False, sort="date", desc=True, page=1, page_size=50) -> {items, total}` (sorts `date type number vendor job status lines total`), `purchase_type_counts(same filters) -> [{doc_type_id, doc_type, count}]`. In `mirror.refresh`: `refresh_purchase_docs(store=None, conn_factory=None) -> {"purchase_docs": n}`, writing meta `purchasing_lookups`, `purchasing_contact_names` (`{"<id>": company}`), `purchasing_synced_at`; `refresh_all` result key `purchasing`.

- [ ] **Step 1: Write the failing tests**

```python
# access-hub/test_purchasing_mirror.py
from datetime import date, datetime, timedelta

import pytest

import purchasing_access as pa
from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _doc(i, no, **kw):
    r = {"id": i, "doc_type_id": 3, "doc_type": "Purchase Order", "doc_no": no, "vendor_id": 93, "vendor": "Acme Supply",
         "project_id": 1164, "job": "Stock", "status": "Open", "doc_date": "2026-11-02T00:00:00", "line_count": 2, "total": 27.5,
         "notes": None, "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}
    r.update(kw)
    return r


def test_round_trip_keeps_every_field(st):
    assert st.replace_purchase_docs([_doc(1, "PO260001", notes="Rush", billing_id=1816)]) == 1
    got = st.get_purchase_doc(1)
    assert (got["doc_no"], got["notes"], got["billing_id"], got["total"], got["line_count"], got["received"]) == \
        ("PO260001", "Rush", 1816, 27.5, 2, False)


def test_receiving_records_are_hidden_unless_asked_for(st):
    st.replace_purchase_docs([_doc(1, "PO260001"), _doc(2, "RCV-20261010222657", doc_type_id=6, doc_type="Vendor Packing List"),
                              _doc(3, "641318", doc_type_id=6, doc_type="Vendor Packing List")])
    assert {r["id"] for r in st.list_purchase_docs()["items"]} == {1, 3}
    assert st.list_purchase_docs(received=True)["total"] == 3 and st.get_purchase_doc(2)["received"] is True


def test_filters_search_sort_and_paging(st):
    st.replace_purchase_docs([
        _doc(1, "PO260001", doc_date="2026-10-01T00:00:00", total=5),
        _doc(2, "QR260002", doc_type_id=1, doc_type="Quote Request", vendor_id=7, vendor="Zed Glass", doc_date="2026-11-01T00:00:00", total=50),
        _doc(3, "1036717", doc_type_id=7, doc_type="Vendor Invoice", status="Close", job="Lincoln Park", project_id=2,
             doc_date="2026-11-15T00:00:00", total=500)])
    assert [r["id"] for r in st.list_purchase_docs()["items"]] == [3, 2, 1]                  # newest first by default
    assert [r["id"] for r in st.list_purchase_docs(doc_type_id=1)["items"]] == [2]
    assert [r["id"] for r in st.list_purchase_docs(vendor_id=7)["items"]] == [2]
    assert [r["id"] for r in st.list_purchase_docs(project_id=2)["items"]] == [3]
    assert [r["id"] for r in st.list_purchase_docs(status="Close")["items"]] == [3]
    assert [r["id"] for r in st.list_purchase_docs(q="park lincoln")["items"]] == [3]           # every word, any order
    assert [r["id"] for r in st.list_purchase_docs(q="100%")["items"]] == []                    # LIKE characters are literal
    assert [r["id"] for r in st.list_purchase_docs(date_from="2026-11-01", date_to="2026-11-14")["items"]] == [2]
    assert [r["id"] for r in st.list_purchase_docs(sort="total", desc=False)["items"]] == [1, 2, 3]
    res = st.list_purchase_docs(page=2, page_size=2)
    assert res["total"] == 3 and [r["id"] for r in res["items"]] == [1]


def test_type_counts_ignore_the_type_filter_and_follow_the_rest(st):
    st.replace_purchase_docs([_doc(1, "PO1"), _doc(2, "PO2"), _doc(3, "QR3", doc_type_id=1, doc_type="Quote Request"),
                              _doc(4, "RCV-1", doc_type_id=6, doc_type="Vendor Packing List")])
    assert st.purchase_type_counts(doc_type_id=3) == [{"doc_type_id": 1, "doc_type": "Quote Request", "count": 1},
                                                      {"doc_type_id": 3, "doc_type": "Purchase Order", "count": 2}]
    assert len(st.purchase_type_counts(received=True)) == 3


def test_replace_keeps_a_fresh_local_save_and_a_fresh_local_create(st):
    now = datetime(2026, 11, 22, 10, 0, 0)
    st.replace_purchase_docs([_doc(1, "PO1")])
    st.upsert_purchase_doc(_doc(1, "PO1", notes="edited", date_modified=(now - timedelta(seconds=10)).isoformat()))
    st.upsert_purchase_doc(_doc(2, "PO2", date_created=(now - timedelta(seconds=5)).isoformat(), date_modified=(now - timedelta(seconds=5)).isoformat()))
    st.replace_purchase_docs([_doc(1, "PO1", date_modified="2026-01-01T00:00:00")], now=now)       # Access still shows the old row
    assert st.get_purchase_doc(1)["notes"] == "edited" and st.get_purchase_doc(2) is not None


def test_replace_drops_old_rows_and_honours_the_delete_tombstone(st):
    now = datetime(2026, 11, 22, 10, 0, 0)
    st.replace_purchase_docs([_doc(1, "A"), _doc(2, "B")])
    st.remove_purchase_doc(2, now=now)
    st.replace_purchase_docs([_doc(1, "A"), _doc(2, "B")], now=now + timedelta(seconds=20))          # Access lag: still lists 2
    assert st.get_purchase_doc(2) is None
    st.replace_purchase_docs([_doc(1, "A")], now=now + timedelta(seconds=200))
    assert [r["id"] for r in st.list_purchase_docs()["items"]] == [1]


def test_gateway_numbers_include_the_mirror(st, monkeypatch):
    import mirror.store as ms
    monkeypatch.setattr(ms, "mirror_store", lambda: st)
    pa.set_backend(pa.MemoryBackend())
    try:
        st.replace_purchase_docs([_doc(50, "PO260041")])
        assert st.purchase_doc_numbers() == [{"id": 50, "doc_type_id": 3, "doc_no": "PO260041"}]
        assert pa.next_number(3, today=date(2026, 11, 22)) == "PO260042"
        with pytest.raises(pa.DuplicateNumber):
            pa.create_doc({"doc_type_id": 3, "doc_no": "po260041", "doc_date": "2026-11-22", "project_id": 1, "billing_id": 1,
                           "shipping_id": 1, "vendor_id": 1})
    finally:
        pa.set_backend(None)
```

```python
# access-hub/test_purchasing_refresh.py
from datetime import datetime
from decimal import Decimal

import pytest

import purchasing_rules as rules
from mirror import refresh
from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


class FakeCur:
    """Answers each SQL by a substring of the SQL text plus its parameters; an Exception as the answer is raised."""

    def __init__(self, answers):
        self.answers, self._rows = answers, []

    def execute(self, sql, params=()):
        text = sql + " " + repr(tuple(params))
        for key, rows in self.answers.items():
            if key in text:
                if isinstance(rows, Exception):
                    raise rows
                self._rows = rows
                return self
        raise AssertionError("unexpected SQL: " + sql)

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, answers):
        self.cur = FakeCur(answers)

    def cursor(self):
        return self.cur

    def close(self):
        pass


def _doc_row(**kw):
    """A header row in purchasing_access.SELECT_SQL order."""
    cols = rules.KEYS + ["id", "date_created", "date_modified", "created_by", "modified_by"]
    row = dict.fromkeys(cols)
    row.update(kw)
    return tuple(row[c] for c in cols)


def _answers(**over):
    a = {
        "FROM T_PurchasingDocs": [
            _doc_row(id=1, doc_type_id=3, doc_no="PO260001", vendor_id=93, project_id=1164, billing_id=1816, status="Open",
                     doc_date=datetime(2026, 11, 2)),
            _doc_row(id=2, doc_type_id=6, doc_no="RCV-20261010222657", project_id=1, freight_terms_id=0, created_by="Sunil")],
        "FROM T_PurchaseDocDetails": [(1, 2, Decimal("27.5000")), (None, 68, Decimal("0"))],
        "FROM T_PurchaseDocType": [(3, "Purchase Order", "PO", "CBF", "C - Purchase Order"),
                                   (6, "Vendor Packing List", "PL", "Vendor", "F - Vendor Packing List")],
        "Company-Billing": [(1816, "D&M Fabrications, Inc.", "Sunil", "Singnapure")],
        "Company-Shipping": [(1817, "D&M Fabrications, Inc.", "Brian", None)],
        "Employee": [(36, "Sunil", "Singnapure")],
        "'Vendor'": [(93, "Acme Supply", "Nick", "Shurba", "nick@acme.test")],
        "FROM (T_Inquiry": [(1164, "Stock", "Chicago BiFold", "2020-1-99")],
        "FROM T_UOM": [(3, "EA", "Each")],
        "FROM T_Freight_Terms": [(1, "EXW", "Ex Works")],
        "FROM T_PaymentTerms": [(4, "Net 30", "30 days")],
        "SELECT [ID], [Company] FROM T_Contacts": [(93, "Acme Supply"), (1816, "D&M Fabrications, Inc."), (1817, "D&M Fabrications, Inc.")],
    }
    a.update(over)
    return a


def test_refresh_copies_headers_with_names_totals_and_lookups(st):
    assert refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn(_answers())) == {"purchase_docs": 2}
    one = st.get_purchase_doc(1)
    assert (one["doc_type"], one["doc_code"], one["vendor"], one["job"], one["billing"], one["line_count"], one["total"]) == \
        ("Purchase Order", "PO", "Acme Supply", "Stock", "D&M Fabrications, Inc.", 2, 27.5)
    assert one["doc_date"] == "2026-11-02T00:00:00" and one["received"] is False
    two = st.get_purchase_doc(2)
    assert two["received"] is True and two["freight_terms_id"] is None and two["line_count"] == 0 and two["created_by"] == "Sunil"
    look = st.get_meta("purchasing_lookups")
    assert look["billing"] == [{"id": 1816, "name": "D&M Fabrications, Inc.", "contact": "Sunil, Singnapure"}]
    assert look["shipping"][0]["contact"] == "Brian" and look["employees"] == [{"id": 36, "name": "Sunil, Singnapure"}]
    assert look["jobs"] == [{"id": 1164, "name": "Stock", "customer": "Chicago BiFold", "inquiry_no": "2020-1-99"}]
    assert look["types"][0] == {"id": 3, "name": "Purchase Order", "code": "PO", "owner": "CBF", "folder": "C - Purchase Order"}
    assert look["vendors"] == [{"id": 93, "name": "Acme Supply", "contact": "Nick, Shurba", "email": "nick@acme.test"}]
    assert st.get_meta("purchasing_contact_names")["1816"] == "D&M Fabrications, Inc." and st.get_meta("purchasing_synced_at")


def test_a_failing_lookup_keeps_its_last_good_list(st):
    refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn(_answers()))
    refresh.refresh_purchase_docs(store=st, conn_factory=lambda: FakeConn(_answers(**{"FROM T_UOM": RuntimeError("locked")})))
    assert st.get_meta("purchasing_lookups")["uoms"] == [{"id": 3, "name": "EA", "description": "Each"}]


def test_refresh_all_runs_purchasing_after_the_parts_cards():
    import inspect
    src = inspect.getsource(refresh.refresh_all)
    assert src.index('("part_cards", refresh_part_cards)') < src.index('("purchasing", refresh_purchase_docs)')
    assert '"purchasing": None' in src
```

- [ ] **Step 2: Run them to verify they fail**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_mirror.py test_purchasing_refresh.py -q -p no:cacheprovider`
Expected: FAIL with `AttributeError: 'MirrorStore' object has no attribute 'replace_purchase_docs'` and `module 'mirror.refresh' has no attribute 'refresh_purchase_docs'`.

- [ ] **Step 3: Edit `mirror/store.py`**

(a) Directly below the line `import contacts_rules as _contact_rules  # noqa: E402  (column list only; no I/O)` add:

```python
import purchasing_rules as _purchasing_rules  # noqa: E402  (no I/O)
```

(b) Directly below the `_PART_SORTS = {...}` assignment (its last line ends `"purchase": "purchase_price", "sales": "sales_price"}`) add:

```python
_PURCHASE_SORTS = {"date": "doc_date", "type": "doc_type COLLATE NOCASE", "number": "doc_no COLLATE NOCASE", "vendor": "vendor COLLATE NOCASE",
                   "job": "job COLLATE NOCASE", "status": "status", "lines": "line_count", "total": "total"}
_PURCHASE_SEARCH = ("doc_no", "ref_po", "vendor", "job", "doc_type", "doc_code", "notes", "ref_doc1_no", "ref_doc2_no", "ref_doc3_no")
```

(c) In `MirrorStore.__init__`, directly below `self._part_tombstones: dict = {}` add:

```python
        self._purchase_tombstones: dict = {}
```

(d) In `_init_schema`, directly below the `CREATE TABLE IF NOT EXISTS finishes (...)` statement (it ends `extended_warranty REAL, tubelite_setup_cost REAL)")`), still inside the `with` block, add:

```python
            # the Purchasing list: the columns it filters and sorts on, plus the whole header as JSON (lines are read live from Access)
            self._conn.execute("CREATE TABLE IF NOT EXISTS purchase_docs (id INTEGER PRIMARY KEY, doc_type_id INTEGER, doc_type TEXT DEFAULT '', "
                               "doc_no TEXT DEFAULT '', vendor_id INTEGER, vendor TEXT DEFAULT '', project_id INTEGER, job TEXT DEFAULT '', "
                               "status TEXT DEFAULT '', doc_date TEXT DEFAULT '', line_count INTEGER DEFAULT 0, total REAL DEFAULT 0, "
                               "received INTEGER DEFAULT 0, date_created TEXT, date_modified TEXT, search_text TEXT DEFAULT '', data TEXT NOT NULL)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_purchase_docs_no ON purchase_docs(doc_no COLLATE NOCASE)")
```

(e) Directly above the comment line `    # ── writes (full swap) ──────…` (the section that starts with `def replace_parts`) add these methods:

```python
    # ── purchase documents (the Purchasing module) ─────────────────────────────────────────────────────
    @staticmethod
    def _purchase_values(r: dict) -> dict:
        return {"id": int(r["id"]), "doc_type_id": r.get("doc_type_id"), "doc_type": r.get("doc_type") or "", "doc_no": r.get("doc_no") or "",
                "vendor_id": r.get("vendor_id"), "vendor": r.get("vendor") or "", "project_id": r.get("project_id"), "job": r.get("job") or "",
                "status": r.get("status") or "", "doc_date": str(r.get("doc_date") or ""), "line_count": int(r.get("line_count") or 0),
                "total": float(r.get("total") or 0), "received": 1 if _purchasing_rules.is_receiving(r) else 0,
                "date_created": r.get("date_created"), "date_modified": r.get("date_modified"),
                "search_text": " ".join(str(r.get(k) or "") for k in _PURCHASE_SEARCH).lower(), "data": json.dumps(r, default=str)}

    def _put_purchase(self, r: dict) -> None:
        v = self._purchase_values(r)
        cols = list(v)
        self._conn.execute(f"INSERT OR REPLACE INTO purchase_docs ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", v)

    def replace_purchase_docs(self, rows: Iterable[dict], now: Optional[datetime] = None) -> int:
        """Full swap from Access, except a row the Hub saved a moment ago is kept while Access still shows the older version, a row the
        Hub created in the last 60 seconds is kept even if Access does not list it yet, and a deleted row stays hidden for 60 seconds."""
        incoming = [r for r in rows if r.get("id") is not None]
        cutoff = (now or datetime.now()) - timedelta(seconds=60)
        with self._lock, self._conn:
            self._purchase_tombstones = {k: t for k, t in self._purchase_tombstones.items() if t >= cutoff}
            incoming = [r for r in incoming if int(r["id"]) not in self._purchase_tombstones]
            local = {r["id"]: r["date_modified"] or "" for r in self._conn.execute("SELECT id, date_modified FROM purchase_docs")}
            keep = set()
            for r in incoming:
                mine = local.get(int(r["id"])) or ""
                if mine > (r.get("date_modified") or ""):
                    try:
                        if datetime.fromisoformat(str(mine)) >= cutoff:
                            keep.add(int(r["id"]))
                    except (ValueError, TypeError):
                        pass
            incoming_ids = {int(r["id"]) for r in incoming}
            fresh = set()
            for did, created in self._conn.execute("SELECT id, date_created FROM purchase_docs").fetchall():
                if did in incoming_ids or not created:
                    continue
                try:
                    if datetime.fromisoformat(str(created)) >= cutoff:
                        fresh.add(int(did))
                except (ValueError, TypeError):
                    pass
            for did in [d for d in local if int(d) not in incoming_ids and int(d) not in fresh]:
                self._conn.execute("DELETE FROM purchase_docs WHERE id = ?", (int(did),))
            for r in incoming:
                if int(r["id"]) not in keep:
                    self._put_purchase(r)
        return len(incoming)

    def upsert_purchase_doc(self, row: dict) -> None:
        with self._lock, self._conn:
            self._put_purchase(row)

    def remove_purchase_doc(self, doc_id: int, now: Optional[datetime] = None) -> None:
        with self._lock, self._conn:
            self._purchase_tombstones[int(doc_id)] = now or datetime.now()
            self._conn.execute("DELETE FROM purchase_docs WHERE id = ?", (int(doc_id),))

    @staticmethod
    def _purchase_out(r) -> dict:
        d = json.loads(r["data"])
        d.update(line_count=r["line_count"], total=r["total"], received=bool(r["received"]))
        return d

    def get_purchase_doc(self, doc_id: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM purchase_docs WHERE id = ?", (int(doc_id),)).fetchone()
        return self._purchase_out(r) if r else None

    def purchase_doc_numbers(self) -> list:
        with self._lock:
            return [{"id": r[0], "doc_type_id": r[1], "doc_no": r[2]}
                    for r in self._conn.execute("SELECT id, doc_type_id, doc_no FROM purchase_docs WHERE doc_no <> ''")]

    @staticmethod
    def _purchase_where(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received) -> tuple:
        where, args = [], []
        for word in (q or "").lower().split():
            where.append("search_text LIKE ? ESCAPE '\\'")
            args.append(MirrorStore._like(word))
        for col, val in (("doc_type_id", doc_type_id), ("vendor_id", vendor_id), ("project_id", project_id)):
            if val not in (None, ""):
                where.append(f"{col} = ?")
                args.append(int(val))
        if status:
            where.append("status = ?")
            args.append(status)
        if date_from:
            where.append("substr(doc_date, 1, 10) >= ?")
            args.append(str(date_from)[:10])
        if date_to:
            where.append("substr(doc_date, 1, 10) <= ?")
            args.append(str(date_to)[:10])
        if not received:
            where.append("received = 0")
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    def list_purchase_docs(self, q: str = "", doc_type_id=None, vendor_id=None, project_id=None, status: str = "", date_from: str = "",
                           date_to: str = "", received: bool = False, sort: str = "date", desc: bool = True, page: int = 1,
                           page_size: int = 50) -> dict:
        where, args = self._purchase_where(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received)
        order = _PURCHASE_SORTS.get(sort, _PURCHASE_SORTS["date"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM purchase_docs" + where, args).fetchone()[0]
            rows = self._conn.execute(f"SELECT * FROM purchase_docs{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, id LIMIT ? OFFSET ?",
                                      [*args, page_size, (page - 1) * page_size]).fetchall()
        return {"items": [self._purchase_out(r) for r in rows], "total": total}

    def purchase_type_counts(self, q: str = "", doc_type_id=None, vendor_id=None, project_id=None, status: str = "", date_from: str = "",
                             date_to: str = "", received: bool = False) -> list:
        """Documents per type for the filters (the type filter itself is ignored so the chips always show every type), in type order."""
        where, args = self._purchase_where(q, None, vendor_id, project_id, status, date_from, date_to, received)
        with self._lock:
            rows = self._conn.execute(f"SELECT doc_type_id AS i, doc_type AS t, COUNT(*) AS n FROM purchase_docs{where} "
                                      "GROUP BY doc_type_id, doc_type", args).fetchall()
        out = [{"doc_type_id": r["i"], "doc_type": r["t"] or "No type", "count": r["n"]} for r in rows]
        out.sort(key=lambda g: (g["doc_type_id"] is None, g["doc_type_id"] or 0))
        return out
```

- [ ] **Step 4: Edit `mirror/refresh.py`**

(a) Directly above `def refresh_contacts(` add:

```python
def refresh_purchase_docs(store: Optional[MirrorStore] = None, conn_factory: Optional[ConnFactory] = None) -> dict:
    """Copy every purchase document header (names, line count and total worked out) and the purchasing lookup lists into the mirror
    for the Purchasing screen. Lines are not copied: the card reads them live from Access."""
    import purchasing_access
    import purchasing_rules
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        rows = purchasing_access.read_all_docs(cur)
        totals = purchasing_access.read_totals(cur)
        look = purchasing_access.read_lookups(cur, store.get_meta("purchasing_lookups") or {})
        try:
            cur.execute(purchasing_access.CONTACT_NAMES_SQL)
            names = {str(int(r[0])): (r[1] or "").strip() for r in cur.fetchall()}
        except Exception as e:  # noqa: BLE001 - keep the last good names
            names = store.get_meta("purchasing_contact_names") or {}
            log.info("mirror: contact names for purchasing skipped (%s)", e)
    finally:
        conn.close()
    maps = purchasing_rules.name_maps(look, names)
    out = []
    for r in rows:
        n, total = totals.get(r["id"], (0, 0.0))
        out.append({**purchasing_rules.with_names(r, maps), "line_count": n, "total": total})
    count = store.replace_purchase_docs(out)
    store.set_meta("purchasing_lookups", look)
    store.set_meta("purchasing_contact_names", names)
    store.set_meta("purchasing_synced_at", datetime.now(timezone.utc).isoformat())
    return {"purchase_docs": count}
```

(b) In `refresh_all`, in the `result` dict replace `"part_cards": None, "finishes": None, "errors": []}` with `"part_cards": None, "finishes": None, "purchasing": None, "errors": []}`, and in `stages` replace `("part_cards", refresh_part_cards), ("projects", refresh_projects),` with `("part_cards", refresh_part_cards), ("purchasing", refresh_purchase_docs), ("projects", refresh_projects),`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_mirror.py test_purchasing_refresh.py test_parts_mirror.py test_parts_refresh.py test_mirror_refresh.py -q -p no:cacheprovider`
Expected: all pass (the two new files add 10 tests; the Parts and refresh tests prove nothing else moved).

---

### Task 5: `purchasing_documents.py` (attachment and vendor folders)

**Files:**
- Create: `access-hub/purchasing_documents.py`
- Test: `access-hub/test_purchasing_documents.py`

**Interfaces:**
- Consumes: `contact_documents` helpers `ALLOWED_EXTENSIONS, MAX_BYTES, MAX_PATH, BadName, inside, is_allowed, media_type, reachable, sanitize_name, unique_name` (re-exported for the routes).
- Produces: `attachments_dir() -> Path` (env `PURCHASE_DOC_DIR_OVERRIDE`, else T_Directory `Purchase Doc Attachements`, else `Z:\Database\Documnts\Purchase`), `vendor_dir() -> Path` (env `VENDOR_DOC_DIR_OVERRIDE`, else T_Directory `Vendor Documents`, else `Z:\Database\Vendor`), `stored_name(doc_id, name) -> "<id> - <name>"`, `free_name(folder, doc_id, name, taken) -> str`, `_reset_cache()`, `_read_directory_path(purpose)`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_purchasing_documents.py
import purchasing_documents as pdocs


def test_the_environment_overrides_win(monkeypatch, tmp_path):
    monkeypatch.setenv("PURCHASE_DOC_DIR_OVERRIDE", str(tmp_path / "att"))
    monkeypatch.setenv("VENDOR_DOC_DIR_OVERRIDE", str(tmp_path / "ven"))
    assert pdocs.attachments_dir() == tmp_path / "att" and pdocs.vendor_dir() == tmp_path / "ven"


def test_t_directory_is_read_once_per_purpose(monkeypatch):
    monkeypatch.delenv("PURCHASE_DOC_DIR_OVERRIDE", raising=False)
    monkeypatch.delenv("VENDOR_DOC_DIR_OVERRIDE", raising=False)
    calls = []

    def fake(purpose):
        calls.append(purpose)
        return {"Purchase Doc Attachements": r"\\srv\share\Purchase", "Vendor Documents": r"\\srv\share\Vendor"}[purpose]
    monkeypatch.setattr(pdocs, "_read_directory_path", fake)
    pdocs._reset_cache()
    assert str(pdocs.attachments_dir()) == r"\\srv\share\Purchase" and str(pdocs.vendor_dir()) == r"\\srv\share\Vendor"
    pdocs.attachments_dir()
    assert calls == ["Purchase Doc Attachements", "Vendor Documents"]
    pdocs._reset_cache()


def test_unreadable_access_falls_back_to_the_documented_folders(monkeypatch):
    monkeypatch.delenv("PURCHASE_DOC_DIR_OVERRIDE", raising=False)
    monkeypatch.delenv("VENDOR_DOC_DIR_OVERRIDE", raising=False)

    def boom(purpose):
        raise RuntimeError("no access")
    monkeypatch.setattr(pdocs, "_read_directory_path", boom)
    pdocs._reset_cache()
    assert str(pdocs.attachments_dir()) == r"Z:\Database\Documnts\Purchase" and str(pdocs.vendor_dir()) == r"Z:\Database\Vendor"
    pdocs._reset_cache()


def test_free_name_avoids_this_documents_rows_and_files_on_disk(tmp_path):
    (tmp_path / "7 - quote.pdf").write_bytes(b"x")
    assert pdocs.stored_name(7, "quote.pdf") == "7 - quote.pdf"
    assert pdocs.free_name(tmp_path, 7, "quote.pdf", set()) == "quote (2).pdf"
    assert pdocs.free_name(tmp_path, 7, "spec.pdf", {"spec.pdf"}) == "spec (2).pdf"
    assert pdocs.free_name(tmp_path, 8, "quote.pdf", set()) == "quote.pdf"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_documents.py -q -p no:cacheprovider`
Expected: FAIL with `ModuleNotFoundError: No module named 'purchasing_documents'`.

- [ ] **Step 3: Write the implementation**

```python
# access-hub/purchasing_documents.py
"""
Where purchasing files live.

Attachments: the folder T_Directory names 'Purchase Doc Attachements' (sic, normally Z:\\Database\\Documnts\\Purchase). It is one flat
folder: Access copies a file there as '<document ID> - <file name>' and keeps the original name in T_PurchaseDocAttachments.FileName;
the Hub does the same. PURCHASE_DOC_DIR_OVERRIDE wins (tests, the scratch Hub).

PDFs: the 'Vendor Documents' folder (normally Z:\\Database\\Vendor), filed by purchasing_rules.pdf_path. VENDOR_DOC_DIR_OVERRIDE wins.

Each T_Directory path is read once per five minutes; when Access cannot be read the documented default is used for 30 seconds.
Names, types, sizes and the path-safety check are the contact documents helpers.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

from contact_documents import (ALLOWED_EXTENSIONS, MAX_BYTES, MAX_PATH, BadName, inside, is_allowed, media_type,  # noqa: F401
                               reachable, sanitize_name, unique_name)

logger = logging.getLogger("hub.purchasing_documents")
ATTACH_PURPOSE, ATTACH_FALLBACK = "Purchase Doc Attachements", r"Z:\Database\Documnts\Purchase"     # sic: the client's spelling
VENDOR_PURPOSE, VENDOR_FALLBACK = "Vendor Documents", r"Z:\Database\Vendor"
CACHE_SECONDS = 300
FAILED_CACHE_SECONDS = 30
_lock = threading.Lock()
_cache: dict = {}                        # purpose -> (expires_at, Path)


def _reset_cache() -> None:
    with _lock:
        _cache.clear()


def _read_directory_path(purpose: str) -> Optional[str]:
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        row = conn.cursor().execute("SELECT [Path] FROM T_Directory WHERE [Purpose] = ?", (purpose,)).fetchone()
        path = (row[0] or "").strip() if row else ""
        return path or None
    finally:
        conn.close()


def _base(purpose: str, env: str, fallback: str) -> Path:
    override = (os.environ.get(env) or "").strip()
    if override:
        return Path(override)
    with _lock:
        hit = _cache.get(purpose)
        if hit and hit[0] > time.time():
            return hit[1]
    try:
        path, ttl = Path(_read_directory_path(purpose) or fallback), CACHE_SECONDS
    except Exception as e:  # noqa: BLE001 - Access unreachable: use the documented default
        logger.warning("could not read T_Directory '%s', using %s: %s", purpose, fallback, e)
        path, ttl = Path(fallback), FAILED_CACHE_SECONDS
    with _lock:
        _cache[purpose] = (time.time() + ttl, path)
    return path


def attachments_dir() -> Path:
    return _base(ATTACH_PURPOSE, "PURCHASE_DOC_DIR_OVERRIDE", ATTACH_FALLBACK)


def vendor_dir() -> Path:
    return _base(VENDOR_PURPOSE, "VENDOR_DOC_DIR_OVERRIDE", VENDOR_FALLBACK)


def stored_name(doc_id: int, name: str) -> str:
    """The file's name on disk, as Access makes it."""
    return f"{int(doc_id)} - {name}"


def free_name(folder: Path, doc_id: int, name: str, taken: set) -> str:
    """The FileName to record: `name`, or 'name (2)' ..., so that neither another row of this document nor a file already in the
    folder has it. `taken` holds this document's FileNames in lower case."""
    prefix = f"{int(doc_id)} - "
    disk = unique_name(folder, prefix + name, {(prefix + t).lower() for t in taken})
    return disk[len(prefix):]
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_documents.py test_part_documents.py -q -p no:cacheprovider`
Expected: all pass (`4` new).

---

### Task 6: `purchase_pdf.py` (the printable document)

**Files:**
- Create: `access-hub/purchase_pdf.py`
- Test: `access-hub/test_purchase_pdf.py`

**Interfaces:**
- Consumes: reportlab (installed, `requirements.txt` pins `reportlab==5.0.1`).
- Produces: `build_pdf(doc, lines, parties, *, compress=True) -> bytes`. `doc` keys used: `doc_type doc_no doc_date job required_date ref_po freight_terms payment_terms vendor notes` (`notes_admin` is never printed). `lines` keys: `item_no cbf_part_no vendor_part_no part_description size qty uom unit_price`. `parties`: `{"vendor"|"billing"|"shipping": contact dict}` with contact keys `company first_name last_name address_1 address_2 city state zip business_phone email` (the contacts mirror's shape). Amount = unit price x qty; total = their sum (spec rule 3). The filing path is Task 1's `pdf_path`; saving is Task 7's job.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_purchase_pdf.py
import purchase_pdf

DOC = {"doc_type": "Purchase Order", "doc_no": "PO260001", "doc_date": "2026-11-22T00:00:00", "job": "Stock", "vendor": "Acme Supply",
       "required_date": "2026-12-01T00:00:00", "ref_po": "PO260001", "freight_terms": "EXW", "payment_terms": "Net 30",
       "notes": "Deliver to dock 2", "notes_admin": "internal only"}
LINES = [{"item_no": 1, "cbf_part_no": "CBF-1101", "vendor_part_no": "V-9", "part_description": "Lever handle", "size": "", "qty": 6,
          "uom": "EA", "unit_price": 4.5},
         {"item_no": 2, "cbf_part_no": "GLS-3001", "part_description": "Glass & co <clear>", "qty": 2, "uom": "", "unit_price": None}]
PARTIES = {"vendor": {"company": "Acme Supply", "address_1": "1 Main St", "city": "Chicago", "state": "IL", "zip": "60601"},
           "billing": {"company": "D&M Fabrications, Inc.", "first_name": "Sunil", "last_name": "Singnapure"}, "shipping": {}}


def test_pdf_has_the_heading_parties_lines_total_and_printed_notes_only():
    data = purchase_pdf.build_pdf(DOC, LINES, PARTIES, compress=False)
    assert data[:4] == b"%PDF"
    for s in (b"PURCHASE ORDER", b"PO260001", b"Lever handle", b"CBF-1101", b"$27.00", b"Deliver to dock 2", b"Acme Supply", b"Net 30",
              b"Chicago, IL 60601", b"Sunil Singnapure", b"Glass & co <"):     # markup is escaped, not parsed
        assert s in data, s
    assert b"internal only" not in data


def test_an_empty_document_still_prints():
    data = purchase_pdf.build_pdf({"doc_no": "X1"}, [], {})
    assert data[:4] == b"%PDF"


def test_money_and_party_lines():
    assert purchase_pdf._money(-3.25) == "-$3.25" and purchase_pdf._money(1234.5) == "$1,234.50" and purchase_pdf._money(None) == ""
    assert purchase_pdf._party({"company": "Acme", "city": "Chicago", "zip": "60601"}) == ["Acme", "Chicago 60601"]
```

- [ ] **Step 2: Run it to verify it fails**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchase_pdf.py -q -p no:cacheprovider`
Expected: FAIL with `ModuleNotFoundError: No module named 'purchase_pdf'`.

- [ ] **Step 3: Write the implementation**

```python
# access-hub/purchase_pdf.py
"""
The printable purchase document (purchase order, quote request or any other type): the company and document heading, the facts (date,
job, required-by date, reference PO, freight and payment terms), vendor / bill-to / ship-to blocks, the part lines with their amounts and
the total, and the printed notes. Notes_Admin is never printed. Built with reportlab, the library the list exports already use; saving it
in the vendor folder is the route's job (filing rule in purchasing_rules.pdf_path).
"""
from __future__ import annotations

import io
from xml.sax.saxutils import escape

COMPANY = "Chicago BiFold"


def _money(v) -> str:
    if v is None:
        return ""
    v = float(v)
    return f"{'-' if v < 0 else ''}${abs(v):,.2f}"


def _day(v) -> str:
    return str(v or "")[:10]


def _party(c: dict) -> list:
    """A contact as address lines: company, person, street lines, 'City, ST ZIP', phone, email (blanks left out)."""
    c = c or {}

    def g(k):
        return str(c.get(k) or "").strip()
    person = " ".join(p for p in (g("first_name"), g("last_name")) if p)
    place = " ".join(p for p in (", ".join(p for p in (g("city"), g("state")) if p), g("zip")) if p)
    return [s for s in (g("company"), person, g("address_1"), g("address_2"), place, g("business_phone"), g("email")) if s]


def build_pdf(doc: dict, lines: list, parties: dict, *, compress: bool = True) -> bytes:
    """`doc` is the header with names (doc_type, vendor, job, freight_terms, payment_terms ...); `lines` carry cbf_part_no,
    vendor_part_no, part_description, size, qty, uom and unit_price; `parties` maps vendor / billing / shipping to contact dicts."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    navy, rule = colors.HexColor("#0F1A2E"), colors.HexColor("#d0d5de")
    base = ParagraphStyle("b", fontName="Helvetica", fontSize=9, leading=11)
    bold = ParagraphStyle("k", parent=base, fontName="Helvetica-Bold")
    right = ParagraphStyle("r", parent=base, alignment=TA_RIGHT)
    right_bold = ParagraphStyle("rb", parent=right, fontName="Helvetica-Bold")
    head = ParagraphStyle("h", parent=bold, textColor=colors.white)
    head_right = ParagraphStyle("hr", parent=head, alignment=TA_RIGHT)
    big = ParagraphStyle("big", parent=bold, fontSize=16, leading=20, textColor=navy)
    title = ParagraphStyle("t", parent=big, fontSize=14, leading=18, alignment=TA_RIGHT)

    def p(text, style=base):
        return Paragraph(escape(str("" if text is None else text)), style)

    def block(label, rows):
        return Paragraph(f"<b>{escape(label)}</b><br/>" + "<br/>".join(escape(r) for r in rows), base)

    margin = 40
    width = letter[0] - 2 * margin
    kind = (doc.get("doc_type") or "Purchase document").upper()
    flat = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]
    story = [Table([[Paragraph(escape(COMPANY), big), Paragraph(f"{escape(kind)}<br/>{escape(doc.get('doc_no') or '')}", title)]],
                   colWidths=[width * 0.5, width * 0.5], style=flat), Spacer(1, 8)]
    facts = [(k, v) for k, v in (("Date", _day(doc.get("doc_date"))), ("Job", doc.get("job")), ("Required by", _day(doc.get("required_date"))),
                                 ("Reference PO", doc.get("ref_po")), ("Freight", doc.get("freight_terms")),
                                 ("Payment terms", doc.get("payment_terms"))) if v]
    if facts:
        story.append(Table([[p(k + ":", bold), p(v)] for k, v in facts], colWidths=[90, width - 90], style=flat))
    vendor = _party((parties or {}).get("vendor")) or ([doc["vendor"]] if doc.get("vendor") else [])
    story += [Spacer(1, 10),
              Table([[block("Vendor", vendor), block("Bill to", _party((parties or {}).get("billing"))),
                      block("Ship to", _party((parties or {}).get("shipping")))]], colWidths=[width / 3] * 3,
                    style=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOX", (0, 0), (-1, -1), 0.5, rule), ("INNERGRID", (0, 0), (-1, -1), 0.5, rule)]),
              Spacer(1, 12)]
    cols = [("#", 0.05, False), ("Part no", 0.15, False), ("Description", 0.33, False), ("Size", 0.10, False), ("Qty", 0.07, True),
            ("UOM", 0.07, False), ("Unit price", 0.11, True), ("Amount", 0.12, True)]
    body = [[Paragraph(escape(c[0]), head_right if c[2] else head) for c in cols]]
    total = 0.0
    for i, ln in enumerate(lines or [], 1):
        qty, price = ln.get("qty"), ln.get("unit_price")
        amount = float(price) * int(qty) if price is not None and qty is not None else None
        total += amount or 0.0
        desc = ln.get("part_description") or ""
        if ln.get("vendor_part_no"):
            desc = f"{desc} (vendor no. {ln['vendor_part_no']})".strip()
        values = [ln.get("item_no") or i, ln.get("cbf_part_no"), desc, ln.get("size"), qty, ln.get("uom"), _money(price), _money(amount)]
        body.append([p(v, right if c[2] else base) for v, c in zip(values, cols)])
    body.append([p("") for _ in range(6)] + [p("Total", right_bold), p(_money(round(total, 2)), right_bold)])
    lines_table = Table(body, colWidths=[width * c[1] for c in cols], repeatRows=1)
    lines_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), navy), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                     ("LINEBELOW", (0, 0), (-1, -2), 0.25, rule), ("LINEABOVE", (0, -1), (-1, -1), 1, navy)]))
    story.append(lines_table)
    if (doc.get("notes") or "").strip():
        story += [Spacer(1, 12), Paragraph("<b>Notes</b><br/>" + escape(doc["notes"].strip()).replace("\n", "<br/>"), base)]
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=letter, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
                      title=f"{kind.title()} {doc.get('doc_no') or ''}".strip(), author=COMPANY,
                      pageCompression=1 if compress else 0).build(story)
    return out.getvalue()
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchase_pdf.py -q -p no:cacheprovider`
Expected: `3 passed`.

---

### Task 7: REST routes `purchasing_routes.py` and `main.py`

**Files:**
- Create: `access-hub/purchasing_routes.py`
- Modify: `access-hub/main.py` (import and include the router)
- Test: `access-hub/test_purchasing_routes.py`

**Interfaces:**
- Consumes: Tasks 1, 2, 4, 5, 6; `dashboard_auth.require_dashboard`; `mirror_store().get_part_card(id)` and `get_contact(id)`; `export_formats._safe_stem`.
- Produces (all under `/api/dashboard/purchasing`, owner session):
  - `GET ""` filters `q doc_type_id vendor_id project_id status(Open|Close) date_from date_to(YYYY-MM-DD) received(bool) sort desc page page_size(<=2000)` -> `{items, total, page, page_size, counts, synced_at}`
  - `GET /lookups` -> the nine lists plus `synced_at`; `GET /next-number?type_id=` -> `{doc_no}` (422 for types other than 1 and 3)
  - `GET /{id}` -> header + `lines` (each with `cbf_part_no vendor_part_no part_description uom`), `attachments_count`, `read_only`
  - `POST ""` `{values, force}`; `PUT /{id}` `{values, expected_modified, force}` -> header; `PUT /{id}/lines` `{lines, expected_modified}` -> `{doc, lines}`
  - `GET /{id}/references` -> `{refs}`; `DELETE /{id}` -> `{deleted}`
  - `GET|POST /{id}/attachments`, `GET /{id}/attachments/{file_id}/download[?inline=1]`, `DELETE /{id}/attachments/{file_id}`
  - `POST /{id}/pdf` -> `application/pdf` inline, header `X-Saved-To` (URL-quoted path) or `X-Save-Error`
  - Errors: `{"detail": {"code", "message", ...}}` with codes `invalid` (422, `fields`), `duplicate_doc_number` (409, `matches`), `read_only` (409), `conflict` (409), `referenced` (409, `refs`), `not_found` (404), `saved_unconfirmed` / `access_down` / `folder_unreachable` (503), `bad_type` (415), `too_big` (413).
- Helper used by tests: `purchasing_routes._enrich(row, line_count=None, total=None) -> dict`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_purchasing_routes.py
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

import purchasing_access as pa
import purchasing_routes
import purchasing_rules as rules
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/purchasing"
LOOK = {"types": [{"id": 1, "name": "Quote Request", "code": "QR", "owner": "CBF", "folder": "A - Quote Request"},
                  {"id": 3, "name": "Purchase Order", "code": "PO", "owner": "CBF", "folder": "C - Purchase Order"},
                  {"id": 7, "name": "Vendor Invoice", "code": "IN", "owner": "Vendor", "folder": "G - Vendor Invoice"}],
        "vendors": [{"id": 93, "name": "Acme Supply", "contact": "", "email": ""}],
        "jobs": [{"id": 1164, "name": "Stock", "customer": "", "inquiry_no": ""}],
        "billing": [{"id": 1816, "name": "D&M Fabrications, Inc.", "contact": "Sunil, Singnapure"}],
        "shipping": [{"id": 1817, "name": "D&M Fabrications, Inc.", "contact": "Brian"}],
        "employees": [{"id": 36, "name": "Sunil, Singnapure"}], "uoms": [{"id": 3, "name": "EA", "description": "Each"}],
        "freight": [{"id": 1, "name": "EXW", "description": "Ex Works"}], "payment_terms": [{"id": 4, "name": "Net 30", "description": ""}]}
HEAD = {"doc_type_id": 3, "doc_no": "PO260001", "doc_date": "2026-11-22", "project_id": 1164, "billing_id": 1816, "shipping_id": 1817,
        "vendor_id": 93, "status": "Open", "payment_terms_id": 4}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import mirror.store as ms
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = pa.MemoryBackend()
    pa.set_backend(mem)
    att, ven = tmp_path / "Purchase", tmp_path / "Vendor"
    att.mkdir()
    ven.mkdir()
    monkeypatch.setenv("PURCHASE_DOC_DIR_OVERRIDE", str(att))
    monkeypatch.setenv("VENDOR_DOC_DIR_OVERRIDE", str(ven))
    monkeypatch.setattr(purchasing_routes, "mirror_store", lambda: store)
    monkeypatch.setattr(ms, "mirror_store", lambda: store)
    store.set_meta("purchasing_lookups", LOOK)
    store.set_meta("purchasing_contact_names", {"93": "Acme Supply", "1816": "D&M Fabrications, Inc.", "1817": "D&M Fabrications, Inc."})
    yield store, mem, att, ven
    pa.set_backend(None)


def _make(**kw):
    return client.post(BASE, json={"values": {**HEAD, **kw}})


def _rcv(mem, doc_id):
    row = {k: None for k in rules.KEYS}
    row.update(id=doc_id, doc_type_id=6, doc_no="RCV-20261010222657", date_created=None, date_modified=None, created_by="Sunil",
               modified_by=None)
    mem.docs[doc_id] = row
    return row


def test_create_returns_the_names_and_the_document_is_listed(env):
    r = _make()
    assert r.status_code == 200, r.text
    row = r.json()
    assert (row["id"], row["doc_type"], row["vendor"], row["job"], row["ref_po"], row["lines"], row["read_only"]) == \
        (1, "Purchase Order", "Acme Supply", "Stock", "PO260001", [], False)
    lst = client.get(BASE).json()
    assert lst["total"] == 1 and lst["items"][0]["doc_no"] == "PO260001"
    assert lst["counts"] == [{"doc_type_id": 3, "doc_type": "Purchase Order", "count": 1}]


def test_create_validation_duplicate_number_and_force(env):
    r = client.post(BASE, json={"values": {"doc_no": "PO260009"}})
    assert r.status_code == 422 and {"vendor_id", "project_id", "billing_id"} <= set(r.json()["detail"]["fields"])
    _make()
    r = _make()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_doc_number" and r.json()["detail"]["matches"][0]["id"] == 1
    assert client.post(BASE, json={"values": HEAD, "force": True}).status_code == 200


def test_edit_and_conflict(env):
    row = _make().json()
    r = client.put(f"{BASE}/1", json={"values": {"notes": "Rush"}, "expected_modified": row["date_modified"]})
    assert r.status_code == 200 and r.json()["notes"] == "Rush" and r.json()["vendor"] == "Acme Supply"
    r = client.put(f"{BASE}/1", json={"values": {"notes": "Again"}, "expected_modified": row["date_modified"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict"


def test_conflict_with_a_stale_access_copy_does_not_roll_the_cache_back(env):
    store, mem, _, _ = env
    row = _make().json()
    newer = store.get_purchase_doc(1)["date_modified"]
    mem.docs[1]["date_modified"] = "2000-01-01T00:00:00"     # ACE serving a copy older than what we just saved
    r = client.put(f"{BASE}/1", json={"values": {"notes": "x"}, "expected_modified": row["date_modified"]})
    assert r.status_code == 409 and store.get_purchase_doc(1)["date_modified"] == newer


def test_lines_save_updates_the_list_total_and_the_card_shows_part_names(env):
    store, mem, _, _ = env
    store.replace_part_cards([{"id": 2, "cbf_part_no": "CBF-1101", "vendor_part_no": "V-9", "part_description": "Lever handle",
                               "part_type_id": 4, "vendor_id": 93}])
    row = _make().json()
    r = client.put(f"{BASE}/1/lines", json={"lines": [{"part_id": 2, "qty": 6, "unit_price": 4.5, "uom_id": 3}],
                                            "expected_modified": row["date_modified"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["doc"]["total"] == 27.0 and body["doc"]["line_count"] == 1
    ln = body["lines"][0]
    assert (ln["cbf_part_no"], ln["part_description"], ln["uom"], ln["ext_price"]) == ("CBF-1101", "Lever handle", "EA", 27.0)
    assert client.get(BASE).json()["items"][0]["total"] == 27.0
    card = client.get(f"{BASE}/1").json()
    assert card["lines"][0]["id"] == ln["id"] and card["date_modified"] == body["doc"]["date_modified"]


def test_line_errors_come_back_per_line(env):
    row = _make().json()
    r = client.put(f"{BASE}/1/lines", json={"lines": [{"size": "x"}], "expected_modified": row["date_modified"]})
    assert r.status_code == 422 and set(r.json()["detail"]["fields"]) == {"lines.0.part_id", "lines.0.qty"}


def test_receiving_records_open_read_only_and_refuse_changes(env):
    store, mem, _, _ = env
    store.replace_purchase_docs([purchasing_routes._enrich(_rcv(mem, 5))])
    assert client.get(BASE).json()["total"] == 0 and client.get(BASE, params={"received": "true"}).json()["total"] == 1
    assert client.get(f"{BASE}/5").json()["read_only"] is True
    r = client.put(f"{BASE}/5", json={"values": {"notes": "x"}, "expected_modified": None})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "read_only"
    assert client.post(f"{BASE}/5/attachments", files={"file": ("a.pdf", b"x", "application/pdf")}).status_code == 409
    assert client.delete(f"{BASE}/5").status_code == 409


def test_delete_guard_delete_and_missing_document(env):
    store, mem, _, _ = env
    row = _make().json()
    doc = client.put(f"{BASE}/1/lines", json={"lines": [{"part_id": 2, "qty": 1}], "expected_modified": row["date_modified"]}).json()["doc"]
    assert client.get(f"{BASE}/1/references").json()["refs"][0]["count"] == 1
    r = client.delete(f"{BASE}/1")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "referenced"
    client.put(f"{BASE}/1/lines", json={"lines": [], "expected_modified": doc["date_modified"]})
    assert client.delete(f"{BASE}/1").json() == {"deleted": 1} and store.get_purchase_doc(1) is None
    _make(doc_no="PO260002")
    mem.docs.clear()
    assert client.put(f"{BASE}/2", json={"values": {"notes": "x"}}).status_code == 404 and store.get_purchase_doc(2) is None


def test_next_number_and_lookups(env):
    from datetime import date
    yy = date.today().strftime("%y")
    _make(doc_no=f"PO{yy}0041")
    assert client.get(f"{BASE}/next-number", params={"type_id": 3}).json() == {"doc_no": f"PO{yy}0042"}
    assert client.get(f"{BASE}/next-number", params={"type_id": 7}).status_code == 422
    lk = client.get(f"{BASE}/lookups").json()
    assert [t["code"] for t in lk["types"]] == ["QR", "PO", "IN"] and lk["jobs"][0]["name"] == "Stock"


def test_attachments_upload_list_download_delete(env):
    store, mem, att, _ = env
    _make()
    r = client.post(f"{BASE}/1/attachments", files={"file": ("quote.pdf", b"hello", "application/pdf")})
    assert r.status_code == 200, r.text
    item = r.json()
    assert item["name"] == "quote.pdf" and item["size"] == 5 and (att / "1 - quote.pdf").read_bytes() == b"hello"
    again = client.post(f"{BASE}/1/attachments", files={"file": ("quote.pdf", b"second", "application/pdf")}).json()
    assert again["name"] == "quote (2).pdf" and (att / "1 - quote (2).pdf").exists()
    assert [i["id"] for i in client.get(f"{BASE}/1/attachments").json()["items"]] == [item["id"], again["id"]]
    dl = client.get(f"{BASE}/1/attachments/{item['id']}/download")
    assert dl.status_code == 200 and dl.content == b"hello"
    assert client.get(f"{BASE}/1").json()["attachments_count"] == 2
    assert client.delete(f"{BASE}/1/attachments/{item['id']}").status_code == 200 and not (att / "1 - quote.pdf").exists()


def test_attachment_rules(env):
    _make()
    assert client.post(f"{BASE}/1/attachments", files={"file": ("bad.exe", b"MZ", "application/octet-stream")}).status_code == 415
    assert client.post(f"{BASE}/1/attachments", files={"file": ("empty.pdf", b"", "application/pdf")}).status_code == 422
    assert client.get(f"{BASE}/1/attachments/99/download").status_code == 404


def test_pdf_is_returned_and_filed_in_the_vendor_folder(env):
    store, mem, _, ven = env
    _make()
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and r.headers["content-type"] == "application/pdf"
    target = ven / "Acme Supply" / "C - Purchase Order" / "20261122 - PO260001 - Stock.pdf"
    assert target.read_bytes() == r.content and unquote(r.headers["x-saved-to"]) == str(target)


def test_pdf_still_opens_when_the_vendor_folder_cannot_be_written(env, monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x")
    monkeypatch.setenv("VENDOR_DOC_DIR_OVERRIDE", str(blocker))
    _make()
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and "x-save-error" in r.headers and "x-saved-to" not in r.headers


def test_pdf_needs_a_vendor(env):
    store, mem, _, _ = env
    _make()
    mem.docs[1]["vendor_id"] = None
    r = client.post(f"{BASE}/1/pdf")
    assert r.status_code == 422 and "vendor_id" in r.json()["detail"]["fields"]


def test_access_down_is_503(env):
    store, mem, _, _ = env
    mem.down = True
    r = _make()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "access_down"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_routes.py -q -p no:cacheprovider`
Expected: FAIL at collection with `ModuleNotFoundError: No module named 'purchasing_routes'`.

- [ ] **Step 3: Write `purchasing_routes.py`**

```python
# access-hub/purchasing_routes.py
"""
Purchasing API for the owner dashboard: the document list (from the mirror), the card (header from the mirror, lines read live from
Access), add / edit / close / delete, the line set, the next PO/QR number, attachments and the printable PDF filed in the vendor folder.
Every write goes straight to Access (purchasing_access) and the saved header is put back in the mirror at once. Owner session only
(dashboard_auth.require_dashboard). Receiving records from the inventory app (RCV-...) are read-only.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

import dashboard_auth
import purchase_pdf
import purchasing_access as pa
import purchasing_documents as pdocs
import purchasing_rules as rules
from email_access import EmailConfigUnavailable
from mirror.store import mirror_store

logger = logging.getLogger("hub.purchasing_routes")

router = APIRouter(prefix="/api/dashboard/purchasing", tags=["purchasing"], dependencies=[Depends(dashboard_auth.require_dashboard)])

LOOKUP_KEYS = ("types", "vendors", "jobs", "billing", "shipping", "employees", "uoms", "freight", "payment_terms")
DATE = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
STATUS = Query("", pattern="^(|Open|Close)$")


class DocCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    force: bool = False


class DocUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    expected_modified: Optional[str] = None
    force: bool = False


class LinesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lines: list[dict[str, Any]] = Field(default_factory=list)
    expected_modified: Optional[str] = None


def _err(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _lookups() -> dict:
    return mirror_store().get_meta("purchasing_lookups") or {k: [] for k in LOOKUP_KEYS}


def _enrich(row: dict, line_count: Optional[int] = None, total: Optional[float] = None) -> dict:
    """A header from Access (ids only) with the names, line count and total the screens show. Counts not given stay what the mirror has."""
    st = mirror_store()
    out = rules.with_names(row, rules.name_maps(_lookups(), st.get_meta("purchasing_contact_names") or {}))
    old = st.get_purchase_doc(row["id"]) or {}
    for key, name in (("vendor_id", "vendor"), ("project_id", "job"), ("billing_id", "billing"), ("shipping_id", "shipping")):
        if not out[name] and row.get(key) and old.get(key) == row.get(key):   # a name the lists do not have yet: keep the last one known
            out[name] = old.get(name) or ""
    out["line_count"] = int(old.get("line_count") or 0) if line_count is None else line_count
    out["total"] = float(old.get("total") or 0) if total is None else total
    return out


def _line_out(ln: dict) -> dict:
    """A line with the part number, description and unit name the grid shows (from the Parts mirror and the lookups)."""
    part = mirror_store().get_part_card(ln["part_id"]) if ln.get("part_id") else None
    uom = next((u["name"] for u in _lookups().get("uoms", []) if u["id"] == ln.get("uom_id")), "")
    return {**ln, "cbf_part_no": (part or {}).get("cbf_part_no") or "", "vendor_part_no": (part or {}).get("vendor_part_no") or "",
            "part_description": (part or {}).get("part_description") or "", "uom": uom}


def _run(fn, doc_id: Optional[int] = None):
    """Call a purchasing_access function and turn its errors into the API's error shapes."""
    try:
        return fn()
    except rules.PurchaseError as e:
        raise _err(422, "invalid", "Fix the highlighted fields.", fields=e.fields)
    except pa.DuplicateNumber as e:
        raise _err(409, "duplicate_doc_number", "Another document already uses this number.", matches=e.matches)
    except pa.ReadOnlyDoc:
        raise _err(409, "read_only", "Receiving records from the inventory app cannot be changed here.")
    except pa.ConflictError as e:
        who = e.modified_by or "someone else"
        # ACE can serve a copy a few seconds old: only refresh the cache when Access's copy is not older than ours
        st, cur = mirror_store(), e.current
        have = st.get_purchase_doc(cur["id"]) if cur and cur.get("id") is not None else None
        if cur and (have is None or str(cur.get("date_modified") or "") >= str(have.get("date_modified") or "")):
            st.upsert_purchase_doc(_enrich(cur))
        when = str(e.date_modified or "").replace("T", " ")
        raise _err(409, "conflict", f"This document was changed by {who}{f' ({when})' if when else ''}. Reload it and try again.",
                   modified_by=e.modified_by, date_modified=e.date_modified)
    except pa.ReferencedError as e:
        raise _err(409, "referenced", "This document is still in use and cannot be deleted.", refs=e.refs)
    except pa.NotFound:
        if doc_id is not None:
            mirror_store().remove_purchase_doc(doc_id)
        raise _err(404, "not_found", "No such document.")
    except pa.SavedNotReread:
        raise _err(503, "saved_unconfirmed", "Saved in Access but could not be re-read; it will appear within a minute.")
    except EmailConfigUnavailable as e:
        raise _err(503, "access_down", f"Access is not reachable, so nothing was saved. {e}")
    except Exception as e:  # noqa: BLE001
        if type(e).__module__.split(".")[0] == "pyodbc":
            logger.warning("Access error during purchasing request: %s", e)
            raise _err(503, "access_down", "Access returned an error, so nothing may have been saved. Check the document and try again.")
        raise


def _filters(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received) -> dict:
    return dict(q=q, doc_type_id=doc_type_id, vendor_id=vendor_id, project_id=project_id, status=status, date_from=date_from,
                date_to=date_to, received=received)


@router.get("")
def list_docs(q: str = "", doc_type_id: Optional[int] = None, vendor_id: Optional[int] = None, project_id: Optional[int] = None,
              status: str = STATUS, date_from: str = DATE, date_to: str = DATE, received: bool = False, sort: str = "date",
              desc: bool = True, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=2000)):
    st = mirror_store()
    f = _filters(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received)
    res = st.list_purchase_docs(**f, sort=sort, desc=desc, page=page, page_size=page_size)
    return {"items": res["items"], "total": res["total"], "page": page, "page_size": page_size, "counts": st.purchase_type_counts(**f),
            "synced_at": st.get_meta("purchasing_synced_at")}


@router.get("/lookups")
def lookups():
    return {**_lookups(), "synced_at": mirror_store().get_meta("purchasing_synced_at")}


@router.get("/next-number")
def next_number(type_id: int):
    return {"doc_no": _run(lambda: pa.next_number(type_id))}


@router.get("/{doc_id}")
def get_doc(doc_id: int):
    st = mirror_store()
    lines = [_line_out(ln) for ln in _run(lambda: pa.list_lines(doc_id), doc_id)]
    row = st.get_purchase_doc(doc_id)
    if row is None:
        row = _enrich(_run(lambda: pa.require_doc(doc_id), doc_id), len(lines), rules.doc_total(lines))
        st.upsert_purchase_doc(row)
    n = _run(lambda: pa.count_files(doc_id))
    return {**row, "lines": lines, "attachments_count": n, "read_only": bool(row.get("received"))}


@router.post("")
def add_doc(body: DocCreate):
    row = _enrich(_run(lambda: pa.create_doc(body.values, force=body.force)), 0, 0.0)
    mirror_store().upsert_purchase_doc(row)
    return {**row, "lines": [], "attachments_count": 0, "read_only": False}


@router.put("/{doc_id}")
def edit_doc(doc_id: int, body: DocUpdate):
    row = _enrich(_run(lambda: pa.update_doc(doc_id, body.values, expected_modified=body.expected_modified, force=body.force), doc_id))
    mirror_store().upsert_purchase_doc(row)
    return row


@router.put("/{doc_id}/lines")
def save_lines(doc_id: int, body: LinesUpdate):
    doc, lines = _run(lambda: pa.save_lines(doc_id, body.lines, expected_modified=body.expected_modified), doc_id)
    row = _enrich(doc, len(lines), rules.doc_total(lines))
    mirror_store().upsert_purchase_doc(row)
    return {"doc": row, "lines": [_line_out(ln) for ln in lines]}


@router.get("/{doc_id}/references")
def doc_references(doc_id: int):
    return {"refs": _run(lambda: pa.list_references(doc_id), doc_id)}


@router.delete("/{doc_id}")
def delete_doc(doc_id: int):
    _run(lambda: pa.delete_doc(doc_id), doc_id)
    mirror_store().remove_purchase_doc(doc_id)
    return {"deleted": doc_id}


# -- attachments ----------------------------------------------------------------------------------------------------------

def _file_item(f: dict, base: Path) -> dict:
    size = None
    real = pdocs.inside(base, f["path"]) if f.get("path") else None
    try:
        if real is not None and real.is_file():
            size = real.stat().st_size
    except OSError:
        size = None
    return {"id": f["id"], "name": f["name"], "size": size}


@router.get("/{doc_id}/attachments")
def list_attachments(doc_id: int):
    _run(lambda: pa.require_doc(doc_id), doc_id)
    base = pdocs.attachments_dir()
    return {"items": [_file_item(f, base) for f in _run(lambda: pa.list_files(doc_id))]}


@router.post("/{doc_id}/attachments")
def add_attachment(doc_id: int, file: UploadFile = File(...)):
    _run(lambda: pa.require_writable(doc_id), doc_id)
    base = pdocs.attachments_dir()
    if not pdocs.reachable(base):
        raise _err(503, "folder_unreachable", f"The attachments folder cannot be reached ({base}), so nothing was saved.")
    try:
        name = pdocs.sanitize_name(file.filename or "")
    except pdocs.BadName as e:
        raise _err(422, "invalid", str(e))
    if not pdocs.is_allowed(name):
        raise _err(415, "bad_type", "That file type is not allowed. Allowed: " + ", ".join(sorted(pdocs.ALLOWED_EXTENSIONS)) + ".")
    data = file.file.read(pdocs.MAX_BYTES + 1)
    if len(data) > pdocs.MAX_BYTES:
        raise _err(413, "too_big", "That file is larger than 25 MB.")
    if not data:
        raise _err(422, "invalid", "The file is empty.")
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise _err(503, "folder_unreachable", f"Could not create the attachments folder, so nothing was saved. {e}")
    taken = {f["name"].lower() for f in _run(lambda: pa.list_files(doc_id))}
    name = pdocs.free_name(base, doc_id, name, taken)
    target = base / pdocs.stored_name(doc_id, name)
    if len(str(target)) > pdocs.MAX_PATH:
        raise _err(422, "invalid", "The folder path plus file name is too long. Use a shorter file name.")
    try:
        target.write_bytes(data)
    except OSError as e:
        raise _err(503, "folder_unreachable", f"Could not save the file. {e}")
    try:
        f = _run(lambda: pa.add_file(doc_id, name, str(target)))
    except HTTPException:
        target.unlink(missing_ok=True)       # no row, no orphan file
        raise
    return _file_item(f, base)


@router.get("/{doc_id}/attachments/{file_id}/download")
def download_attachment(doc_id: int, file_id: int, inline: int = 0):
    f = _run(lambda: pa.get_file(doc_id, file_id))
    real = pdocs.inside(pdocs.attachments_dir(), f["path"])
    if real is None or not real.is_file():
        raise _err(404, "not_found", "The file is not in the attachments folder any more.")
    return FileResponse(str(real), media_type=pdocs.media_type(f["name"]), filename=f["name"],
                        content_disposition_type="inline" if inline else "attachment")


@router.delete("/{doc_id}/attachments/{file_id}")
def delete_attachment(doc_id: int, file_id: int):
    _run(lambda: pa.require_writable(doc_id), doc_id)
    f = _run(lambda: pa.get_file(doc_id, file_id))
    _run(lambda: pa.remove_file(doc_id, file_id))
    real = pdocs.inside(pdocs.attachments_dir(), f["path"]) if f.get("path") else None
    if real is not None:
        real.unlink(missing_ok=True)
    return {"deleted": file_id}


# -- printable PDF --------------------------------------------------------------------------------------------------------

@router.post("/{doc_id}/pdf")
def make_pdf(doc_id: int):
    """Build the PDF, file it in the vendor folder (purchasing_rules.pdf_path) and return it to open in the browser. A folder that cannot
    be written still returns the PDF, with X-Save-Error saying why; X-Saved-To names the file when it was saved (both URL-quoted)."""
    import export_formats as ef
    st, look = mirror_store(), _lookups()
    row = _enrich(_run(lambda: pa.require_doc(doc_id), doc_id))
    lines = [_line_out(ln) for ln in _run(lambda: pa.list_lines(doc_id), doc_id)]

    def name(key, i):
        return next((x.get("name") or "" for x in look.get(key, []) if x["id"] == i), "")
    doc = {**row, "freight_terms": name("freight", row.get("freight_terms_id")), "payment_terms": name("payment_terms", row.get("payment_terms_id"))}
    parties = {k: (st.get_contact(row[col]) or {}) if row.get(col) else {}
               for k, col in (("vendor", "vendor_id"), ("billing", "billing_id"), ("shipping", "shipping_id"))}
    folder = next((t.get("folder") or "" for t in look.get("types", []) if t["id"] == row.get("doc_type_id")), "")
    root = pdocs.vendor_dir()
    try:
        path = rules.pdf_path(root, row.get("vendor") or "", folder, row.get("doc_date"), row.get("doc_no") or "", row.get("job") or "")
    except rules.PurchaseError as e:
        raise _err(422, "invalid", "Fill these in before making the PDF.", fields=e.fields)
    data = purchase_pdf.build_pdf(doc, lines, parties)
    headers = {"Content-Disposition": f'inline; filename="{ef._safe_stem(path.stem)}.pdf"'}
    try:
        if pdocs.inside(root, path) is None:
            raise OSError("the file would land outside the vendor folder")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        headers["X-Saved-To"] = quote(str(path))
    except OSError as e:
        logger.warning("purchase PDF for %s not saved to %s: %s", doc_id, path, e)
        headers["X-Save-Error"] = quote(str(e)[:200])
    return Response(content=data, media_type="application/pdf", headers=headers)
```

- [ ] **Step 4: Include the router in `main.py`**

Directly below `from part_routes import router as part_router` add:

```python
from purchasing_routes import router as purchasing_router
```

and directly below `app.include_router(part_router)` add:

```python
app.include_router(purchasing_router)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_routes.py test_parts_routes.py -q -p no:cacheprovider`
Expected: all pass (`15` new).

---

### Task 8: List export and the parts picker

**Files:**
- Modify: `access-hub/purchasing_routes.py` (two endpoints)
- Test: `access-hub/test_purchasing_export.py`

**Interfaces:**
- Consumes: `export_formats.Col`, `export_formats.respond_export(fmt, title, cols, rows, stem, meta)`; `MirrorStore.list_purchase_docs`, `MirrorStore.list_part_cards(q=, vendor_id=, discontinued="no", page_size=)`; the shared `env` fixture, `client`, `BASE`, `_make` from `test_purchasing_routes.py`.
- Produces: `GET /export?format=csv|xlsx|pdf` + the list filters -> the file (400 for any other format); `GET /parts?q=&vendor_id=&limit=` -> `{items: [{id cbf_part_no vendor_part_no part_description vendor_id vendor price_uom_id price_uom purchase_price}], vendor_match}` (the vendor's active parts; when none match, every vendor's with `vendor_match: false`).

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_purchasing_export.py
from test_purchasing_routes import BASE, _make, client, env  # noqa: F401  (env is the shared fixture)


def test_export_formats_follow_the_filters(env):  # noqa: F811
    _make()
    _make(doc_type_id=7, doc_no="1036717")
    r = client.get(f"{BASE}/export", params={"format": "csv", "doc_type_id": 7})
    assert r.status_code == 200 and "1036717" in r.text and "PO260001" not in r.text and "Vendor" in r.text and "2026-11-22" in r.text
    assert client.get(f"{BASE}/export", params={"format": "xlsx"}).content[:2] == b"PK"
    assert client.get(f"{BASE}/export", params={"format": "pdf"}).content[:4] == b"%PDF"
    assert client.get(f"{BASE}/export", params={"format": "doc"}).status_code == 400


def test_export_and_picker_are_not_taken_for_a_document_id(env):  # noqa: F811
    assert client.get(f"{BASE}/export").status_code == 200 and client.get(f"{BASE}/parts").status_code == 200


def test_part_picker_prefers_the_vendor_and_falls_back_to_every_vendor(env):  # noqa: F811
    store = env[0]
    store.replace_part_cards([
        {"id": 2, "cbf_part_no": "CBF-1101", "vendor_part_no": "V-9", "part_description": "Lever handle", "vendor_id": 93,
         "vendor": "Acme Supply", "price_uom_id": 3, "price_uom": "EA", "purchase_price": 4.5, "part_type_id": 4, "discontinued": False},
        {"id": 3, "cbf_part_no": "GLS-3001", "part_description": "Clear glass", "vendor_id": 7, "vendor": "Zed", "part_type_id": 3, "discontinued": False},
        {"id": 4, "cbf_part_no": "CBF-1102", "part_description": "Old handle", "vendor_id": 93, "discontinued": True, "part_type_id": 4}])
    r = client.get(f"{BASE}/parts", params={"q": "handle", "vendor_id": 93}).json()
    assert r["vendor_match"] is True and [p["id"] for p in r["items"]] == [2]
    p = r["items"][0]
    assert (p["price_uom_id"], p["price_uom"], p["purchase_price"], p["vendor_part_no"]) == (3, "EA", 4.5, "V-9")
    r = client.get(f"{BASE}/parts", params={"q": "glass", "vendor_id": 93}).json()
    assert r["vendor_match"] is False and [p["id"] for p in r["items"]] == [3]
```

- [ ] **Step 2: Run it to verify it fails**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_export.py -q -p no:cacheprovider`
Expected: FAIL: `/export` and `/parts` answer 422 because `GET /{doc_id}` takes them as a document id.

- [ ] **Step 3: Add the endpoints**

In `purchasing_routes.py`, insert this block directly below the `next_number` endpoint and **above** `@router.get("/{doc_id}")` (FastAPI matches routes in order, so these must come first):

```python
EXPORT_COLUMNS = [("Date", "doc_date", "date"), ("Type", "doc_type", "text"), ("Number", "doc_no", "text"), ("Vendor", "vendor", "text"),
                  ("Job", "job", "text"), ("Status", "status", "text"), ("Lines", "line_count", "number"), ("Total", "total", "money")]


@router.get("/export")
def export_docs(q: str = "", doc_type_id: Optional[int] = None, vendor_id: Optional[int] = None, project_id: Optional[int] = None,
                status: str = STATUS, date_from: str = DATE, date_to: str = DATE, received: bool = False, format: str = Query("csv")):
    """The list with the same filters as CSV, Excel or PDF (export_formats); unknown format -> 400."""
    import export_formats as ef
    st, rows, page = mirror_store(), [], 1
    f = _filters(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received)
    while True:
        res = st.list_purchase_docs(**f, page=page, page_size=1000)
        rows += [{**r, "doc_date": str(r.get("doc_date") or "")[:10]} for r in res["items"]]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    cols = [ef.Col(label, key, kind) for label, key, kind in EXPORT_COLUMNS]
    return ef.respond_export(format, "Purchase documents", cols, rows, "purchase-documents",
                             {"filters": {"Search": q, "Status": status, "From": date_from, "To": date_to,
                                          "Received goods": "included" if received else ""}})


def _pick(p: dict) -> dict:
    return {k: p.get(k) for k in ("id", "cbf_part_no", "vendor_part_no", "part_description", "vendor_id", "vendor", "price_uom_id",
                                  "price_uom", "purchase_price")}


@router.get("/parts")
def part_picker(q: str = "", vendor_id: Optional[int] = None, limit: int = Query(25, ge=1, le=100)):
    """Active parts for a line, from the Parts mirror: the document's vendor's parts first; when none match, every vendor's
    (vendor_match tells the screen which it got)."""
    st = mirror_store()
    items = st.list_part_cards(q=q, vendor_id=vendor_id, discontinued="no", page_size=limit)["items"] if vendor_id else []
    match = bool(items)
    if not items:
        items = st.list_part_cards(q=q, discontinued="no", page_size=limit)["items"]
    return {"items": [_pick(p) for p in items], "vendor_match": match}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_export.py test_purchasing_routes.py test_export_formats.py -q -p no:cacheprovider`
Expected: all pass (`3` new).

---

### Task 9: Dashboard page (nav, section, card, script, styles, packaged copies, browser check)

**Files:**
- Modify: `access-hub/templates/_hubnav.html`, `access-hub/templates/dashboard.html`, `access-hub/static/hub.css`, `access-hub/main.py` (cache-buster), `access-hub/test_modal_layout.py`, `.claude/launch.json`
- Create: `access-hub/static/purchasing.js`, `access-hub/test_purchasing_page.py`, `.claude/dev-hub-purchasing.bat`
- Copy (byte-identical): `deploy/installer/module-src/resources/templates/dashboard.html`, `.../templates/_hubnav.html`, `.../static/hub.css`, `.../static/purchasing.js`

**Interfaces:**
- Consumes: every endpoint of Tasks 7 and 8; `window.exportWire(buttonId, urlFor)` and `window.queueSticky` from `dashboard.html`; the generic `.modal`, `.modal-bg.open`, `.m-body`, `.m-foot`, `.schip`, `.dsheet`, `.btn` styles.
- Produces: element ids `detail-purchasing pu-search pu-type pu-vendor pu-job pu-status pu-from pu-to pu-received pu-add pu-export pu-notice pu-chips pu-rows pu-empty pu-count pu-prev pu-next pu-modal-bg pu-modal pu-dialog`; card field ids `pu-f-<key>`; hash `#purchasing`.
- Behaviour fixed by the script: list with type chips, filters, sort, paging, "Include received goods"; card always editable (read-only for receiving records) in four boxes Document / Parties / Terms / Notes, a line grid (part picker fills unit and price, qty, unit, price, amount, expected date, status, notes, up / down / remove, add), live total, attachments, Save (header PUT then lines PUT with the new stamp), Close document / Reopen, PDF (opens in a new tab, says where it was filed), Delete (references first), discard prompt, duplicate-number prompt with "Save anyway", conflict prompt with Reload, field and per-line errors.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_purchasing_page.py
import re
from pathlib import Path

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)
HERE = Path(__file__).parent
IDS = ["detail-purchasing", "pu-search", "pu-type", "pu-vendor", "pu-job", "pu-status", "pu-from", "pu-to", "pu-received", "pu-add",
       "pu-export", "pu-notice", "pu-chips", "pu-rows", "pu-empty", "pu-count", "pu-prev", "pu-next", "pu-modal-bg", "pu-modal", "pu-dialog"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def _js():
    r = client.get("/static/purchasing.js")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_purchasing_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert 'data-anchor="purchasing"' in html and "/dashboard#purchasing" in html and "/static/purchasing.js" in html


def test_every_id_the_script_reads_exists_in_the_page():
    html, js = _page(), _js()
    used = set(re.findall(r'\$\("(pu-[a-z-]+)"\)', js))
    assert used, "the script should read some pu- ids"
    for i in used:
        assert f'id="{i}"' in html, i


def test_the_card_sits_outside_every_page_section():
    html = _page()
    before = html[:html.index('id="pu-modal-bg"')]
    assert before.rfind("</section>") > before.rfind("<section")


def test_script_never_asks_for_the_attachment_column_or_a_password():
    js = _js()
    assert not re.search(r"[{,]\s*[\"']?documents[\"']?\s*:|\.documents\b|\[\s*[\"']documents[\"']\s*\]", js, re.I)
    assert "password" not in js.lower()


def test_script_uses_the_documented_endpoints():
    js = _js()
    assert 'var API = "/api/dashboard/purchasing"' in js
    for frag in ("/lookups", "/next-number", "/lines", "/attachments", "/pdf", "/parts?", "/export?", "/references"):
        assert frag in js, frag


def test_card_is_an_accessible_dialog_that_asks_before_discarding():
    js = _js()
    assert "aria-modal" in js and "aria-labelledby" in js and '"Escape"' in js
    assert "Discard your changes?" in js and "Keep editing" in js


def test_untouched_fields_are_never_sent_and_unknown_ids_round_trip():
    js = _js()
    assert '"(unknown)"' in js and "dataset.start" in js and "v !== was" in js
    assert "v[k] !== ln.start[k]" in js                  # a line sends only the fields that changed


def test_failed_first_load_can_be_retried():
    js = _js()
    show = js[js.index("function show()"):]
    assert ".catch(" in show and "st.loaded = false" in show.split(".catch(")[1]


def test_hub_css_styles_the_page_and_the_lines_scroll_on_a_phone():
    css = client.get("/static/hub.css").text
    assert "#detail-purchasing .pu-chips" in css and "#pu-modal .pu-lines-wrap { overflow-x:auto; }" in css


def test_hash_router_page_meta_and_cache_buster_know_purchasing():
    html = _page()
    block = html[html.index("HASH_TO_SECTION"):]
    assert 'purchasing: "purchasing"' in block.split("}")[0]
    assert re.search(r'^\s*purchasing:\s*\["Purchasing"', html, re.M)
    assert '"purchasing.js")' in (HERE / "main.py").read_text(encoding="utf-8")


def test_packaged_copy_of_the_script_matches_the_source():
    packed = HERE.parent / "deploy" / "installer" / "module-src" / "resources" / "static" / "purchasing.js"
    assert packed.read_bytes() == (HERE / "static" / "purchasing.js").read_bytes()
```

- [ ] **Step 2: Run it to verify it fails**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_page.py -q -p no:cacheprovider`
Expected: FAIL (`detail-purchasing` missing, `/static/purchasing.js` 404).

- [ ] **Step 3: Nav entry (`templates/_hubnav.html`)**

In `_items`, directly below `     ('parts',         '/dashboard#parts',           'Parts'),` add:

```
     ('purchasing',    '/dashboard#purchasing',      'Purchasing'),
```

In `_icons`, directly above the `'users':` entry add:

```
  'purchasing':    '<svg viewBox="0 0 24 24"><path d="M3 4h2l2.4 11h11.2L21 7H6.2"/><circle cx="9.5" cy="19" r="1.5"/><circle cx="17" cy="19" r="1.5"/></svg>',
```

- [ ] **Step 4: Section, card, router and script tag (`templates/dashboard.html`)**

(a) Directly after the Parts section's closing `</section>` (the one right after `<tbody id="pt-price-rows"></tbody></table></div>` and `</div>`), before the `<!-- ── inquiries pipeline` comment, insert:

```html
  <section class="hub-detail" data-anchor="purchasing" id="detail-purchasing" hidden>
    <div class="toolbar sticky-tools">
      <input id="pu-search" type="search" placeholder="Search number, vendor, job, notes" autocomplete="off" class="ctl" style="min-width:240px;">
      <select id="pu-type" class="ctl" aria-label="Document type"><option value="">All types</option></select>
      <select id="pu-vendor" class="ctl" aria-label="Vendor"><option value="">All vendors</option></select>
      <select id="pu-job" class="ctl" aria-label="Job"><option value="">All jobs</option></select>
      <select id="pu-status" class="ctl" aria-label="Status"><option value="">Open and closed</option><option value="Open">Open</option><option value="Close">Closed</option></select>
      <label class="pu-date">From <input id="pu-from" type="date" class="ctl"></label>
      <label class="pu-date">To <input id="pu-to" type="date" class="ctl"></label>
      <label class="pu-check"><input id="pu-received" type="checkbox"> Include received goods</label>
      <button id="pu-add" type="button" class="btn">New document</button>
      <button id="pu-export" type="button" class="btn" title="Download this list as CSV, Excel or PDF">Export &#9662;</button>
    </div>
    <div id="pu-notice" class="note" role="status" hidden></div>
    <div id="pu-chips" class="pu-chips" aria-label="Documents by type"></div>
    <div class="panel">
      <div class="dsheet-wrap"><table class="dsheet">
        <thead><tr><th class="rs">#</th><th data-sort="date">Date</th><th data-sort="type">Type</th><th data-sort="number">Number</th>
          <th data-sort="vendor">Vendor</th><th data-sort="job">Job</th><th data-sort="status">Status</th>
          <th data-sort="lines" class="pu-num">Lines</th><th data-sort="total" class="pu-num">Total</th></tr></thead>
        <tbody id="pu-rows"></tbody></table></div>
      <div class="empty" id="pu-empty" hidden>No documents match these filters.</div>
      <div class="pu-pager"><span id="pu-count">Showing 0 of 0</span>
        <div><button class="btn sm ghost" id="pu-prev" type="button" disabled>Previous</button>
        <button class="btn sm ghost" id="pu-next" type="button" disabled>Next</button></div></div>
    </div>
  </section>
```

(b) Directly below `    <dialog id="pt-dialog"></dialog>` (the Parts card, outside the page sections) insert:

```html
<!-- purchase document card (built by purchasing.js; outside the page sections so it centres on the viewport) -->
<div class="modal-bg" id="pu-modal-bg"><div class="modal" id="pu-modal" role="dialog" aria-modal="true" aria-labelledby="pu-title" tabindex="-1"></div></div>
    <dialog id="pu-dialog"></dialog>
```

(c) In `HASH_TO_SECTION` replace `contacts: "contacts", parts: "parts"` with `contacts: "contacts", parts: "parts", purchasing: "purchasing"`.

(d) In `PAGE_META`, directly below the `parts:` line add:

```javascript
    purchasing:    ["Purchasing", "Purchase orders, quote requests and vendor documents"],
```

(e) Directly below `  <script src="/static/parts.js?v={{ hub_css_v }}" defer></script>` add:

```html
  <script src="/static/purchasing.js?v={{ hub_css_v }}" defer></script>
```

- [ ] **Step 5: Cache-buster (`main.py`)**

Replace `for n in ("hub.css", "hub-polish.css", "hub-motion.js", "parts.js")` with `for n in ("hub.css", "hub-polish.css", "hub-motion.js", "parts.js", "purchasing.js")`.

- [ ] **Step 6: The script (`static/purchasing.js`)**

```javascript
/* purchasing module */
(function () {
  var API = "/api/dashboard/purchasing";
  var $ = function (id) { return document.getElementById(id); };
  var st = { page: 1, size: 200, sort: "date", desc: true, look: null, loaded: false, cur: null, form: null, lines: [], removed: 0,
             initial: "", seq: 0, opener: null, lineErrs: null, ro: false, linesBody: null, totalEl: null, msg: null };
  var GROUPS = [
    ["Document", [["doc_type_id", "Type", "types"], ["doc_no", "Number", "number"], ["doc_date", "Date", "date"], ["status", "Status", "status"],
                  ["required_date", "Required by", "date"], ["ref_po", "Reference PO"],
                  ["ref_doc1_type_id", "Reference 1 type", "types"], ["ref_doc1_no", "Reference 1 number"],
                  ["ref_doc2_type_id", "Reference 2 type", "types"], ["ref_doc2_no", "Reference 2 number"],
                  ["ref_doc3_type_id", "Reference 3 type", "types"], ["ref_doc3_no", "Reference 3 number"]]],
    ["Parties", [["vendor_id", "Vendor", "vendors"], ["project_id", "Job", "jobs"], ["billing_id", "Bill to", "billing"],
                 ["shipping_id", "Ship to", "shipping"], ["created_by_id", "Originator", "employees"],
                 ["submitted_by_id", "Submitted by", "employees"], ["submitted_date", "Submitted on", "date"],
                 ["approved_by_id", "Approved by", "employees"], ["approved_date", "Approved on", "date"]]],
    ["Terms", [["freight_terms_id", "Freight", "freight"], ["payment_terms_id", "Payment terms", "payment_terms"]]],
    ["Notes", [["notes", "Notes (printed)", "area"], ["notes_admin", "Admin notes (not printed)", "area"]]]
  ];
  var LISTS = { types: 1, vendors: 1, jobs: 1, billing: 1, shipping: 1, employees: 1, uoms: 1, freight: 1, payment_terms: 1 };
  var ENRICHED = { doc_type_id: "doc_type", vendor_id: "vendor", project_id: "job", billing_id: "billing", shipping_id: "shipping" };
  var LINE_KEYS = ["part_id", "size", "qty", "uom_id", "unit_price", "expected_date", "part_status", "notes_part"];
  var LINE_NUM = { part_id: 1, qty: 1, uom_id: 1, unit_price: 1 };
  var NUMBERED = { "1": true, "3": true };
  var timer;

  /* ---------- helpers ---------- */
  function el(tag, attrs, text) {
    var n = document.createElement(tag), k;
    for (k in (attrs || {})) if (Object.prototype.hasOwnProperty.call(attrs, k)) n.setAttribute(k, attrs[k]);
    if (text != null) n.textContent = text;
    return n;
  }
  function api(method, url, body) {
    var opt = { method: method, credentials: "same-origin", headers: {} };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    return fetch(url, opt).then(function (r) {
      return r.text().then(function (t) {
        var j = null;
        try { j = t ? JSON.parse(t) : null; } catch (e) { j = null; }
        if (!r.ok) throw { status: r.status, body: j };
        return j;
      });
    });
  }
  function has(v) { return v != null && String(v).trim() !== ""; }
  function sval(v) { return v == null ? "" : String(v); }
  function day(v) { return v ? String(v).slice(0, 10) : ""; }
  function stamp(t) { return t ? String(t).replace("T", " ").slice(0, 19) : ""; }
  function today() {
    var d = new Date();
    return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2);
  }
  function money(v) { return v == null || v === "" ? "" : (Number(v) < 0 ? "-$" : "$") + Math.abs(Number(v)).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
  function errText(err, fallback) {
    var d = err && err.body && err.body.detail;
    if (d && typeof d === "object" && d.message) return d.message;
    if (typeof d === "string") return d;
    return fallback || "Something went wrong. Try again.";
  }
  function btn(label, cls, handler) {
    var b = el("button", { type: "button", "class": cls || "btn" }, label);
    if (handler) b.addEventListener("click", handler);
    return b;
  }
  function notice(msg) { var n = $("pu-notice"); n.textContent = msg || ""; n.hidden = !msg; }
  function dialog(title, message, buttons) {
    var d = $("pu-dialog"); d.textContent = "";
    d.appendChild(el("h3", {}, title));
    (Array.isArray(message) ? message : [message]).forEach(function (m) { d.appendChild(el("p", {}, m)); });
    var row = el("div", { "class": "pu-dlg-row" });
    buttons.forEach(function (b) { row.appendChild(btn(b[0], "btn", function () { d.close(); if (b[1]) b[1](); })); });
    d.appendChild(row); d.showModal();
  }

  /* ---------- lookups ---------- */
  function labelOf(list, x) {
    if (list === "jobs") return [x.name, x.customer, x.inquiry_no].filter(has).join(" - ");
    if (list === "billing" || list === "shipping") return [x.name, x.contact].filter(has).join(" - ");
    if (list === "freight" || list === "payment_terms") return [x.name, x.description].filter(has).join(" - ");
    return x.name || String(x.id);
  }
  function optionsFor(sel, list, val, known) {
    var items = (st.look && st.look[list]) || [];
    sel.appendChild(el("option", { value: "" }, ""));
    items.forEach(function (x) { sel.appendChild(el("option", { value: String(x.id) }, labelOf(list, x))); });
    // a stored id missing from the list gets its own option, so the form round-trips it instead of blanking it
    if (val !== "" && !items.some(function (x) { return String(x.id) === val; })) sel.appendChild(el("option", { value: val }, known || "(unknown)"));
    sel.value = val;
  }
  function statusSelect(sel, val) {
    sel.appendChild(el("option", { value: "" }, ""));
    sel.appendChild(el("option", { value: "Open" }, "Open"));
    sel.appendChild(el("option", { value: "Close" }, "Closed"));
    if (val !== "" && val !== "Open" && val !== "Close") sel.appendChild(el("option", { value: val }, val));
    sel.value = val;
  }
  function fillFilter(sel, list, label) {
    var keep = sel.value;
    sel.textContent = "";
    sel.appendChild(el("option", { value: "" }, label));
    ((st.look && st.look[list]) || []).forEach(function (x) { sel.appendChild(el("option", { value: String(x.id) }, labelOf(list, x))); });
    sel.value = keep;
  }
  function loadLookups() {
    return api("GET", API + "/lookups").then(function (l) {
      st.look = l;
      fillFilter($("pu-type"), "types", "All types");
      fillFilter($("pu-vendor"), "vendors", "All vendors");
      fillFilter($("pu-job"), "jobs", "All jobs");
      notice(l.synced_at ? "" : "The purchasing lists have not been copied from Access yet; they appear after the next refresh.");
    });
  }

  /* ---------- list ---------- */
  function filters() {
    var p = new URLSearchParams(), q = $("pu-search").value.trim();
    if (q) p.set("q", q);
    [["pu-type", "doc_type_id"], ["pu-vendor", "vendor_id"], ["pu-job", "project_id"], ["pu-status", "status"], ["pu-from", "date_from"],
     ["pu-to", "date_to"]].forEach(function (m) { if ($(m[0]).value) p.set(m[1], $(m[0]).value); });
    if ($("pu-received").checked) p.set("received", "true");
    return p;
  }
  function qs() {
    var p = filters();
    p.set("sort", st.sort); p.set("desc", st.desc); p.set("page", st.page); p.set("page_size", st.size);
    return p.toString();
  }
  function markSort() {
    Array.prototype.forEach.call(document.querySelectorAll("#detail-purchasing th[data-sort]"), function (th) {
      var on = th.getAttribute("data-sort") === st.sort;
      th.setAttribute("aria-sort", on ? (st.desc ? "descending" : "ascending") : "none");
    });
  }
  function renderChips(counts) {
    var box = $("pu-chips"), cur = $("pu-type").value;
    box.textContent = "";
    (counts || []).forEach(function (c) {
      var id = c.doc_type_id == null ? "" : String(c.doc_type_id);
      var b = btn(c.doc_type + " (" + c.count + ")", "pu-chip" + (id && id === cur ? " active" : ""), function () {
        $("pu-type").value = id === cur ? "" : id; reload();
      });
      b.setAttribute("aria-pressed", id && id === cur ? "true" : "false");
      if (!id) b.disabled = true;
      box.appendChild(b);
    });
  }
  function load() {
    return api("GET", API + "?" + qs()).then(function (r) {
      var body = $("pu-rows"), items = r.items || [], first = (r.page - 1) * r.page_size;
      body.textContent = "";
      items.forEach(function (d, i) {
        var tr = el("tr", { tabindex: "0", "data-id": String(d.id) });
        if (d.received) tr.className = "pu-muted";
        tr.appendChild(el("td", { "class": "rs" }, String(first + i + 1)));
        tr.appendChild(el("td", {}, day(d.doc_date)));
        tr.appendChild(el("td", { title: d.doc_type || "" }, d.doc_code || d.doc_type || ""));
        var no = el("td", {}, d.doc_no || "");
        if (d.received) no.appendChild(el("span", { "class": "pu-badge" }, "received"));
        tr.appendChild(no);
        [d.vendor, d.job, d.status === "Close" ? "Closed" : d.status].forEach(function (v) { tr.appendChild(el("td", {}, v || "")); });
        tr.appendChild(el("td", { "class": "pu-num" }, String(d.line_count || 0)));
        tr.appendChild(el("td", { "class": "pu-num" }, money(d.total)));
        tr.addEventListener("click", function () { openCard(d.id, tr); });
        tr.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); openCard(d.id, tr); } });
        body.appendChild(tr);
      });
      var from = items.length ? first + 1 : 0, to = first + items.length;
      $("pu-count").textContent = "Showing " + from + (items.length ? "-" + to : "") + " of " + r.total;
      $("pu-prev").disabled = r.page <= 1; $("pu-next").disabled = to >= r.total;
      $("pu-empty").hidden = items.length > 0; $("pu-empty").textContent = "No documents match these filters.";
      renderChips(r.counts);
      if (window.queueSticky) window.queueSticky();
    });
  }
  function reload() {
    st.page = 1;
    load().catch(function (e) { $("pu-empty").hidden = false; $("pu-empty").textContent = errText(e, "Could not load documents."); });
  }

  /* ---------- card ---------- */
  function cardOpen() { return $("pu-modal-bg").classList.contains("open"); }
  function focusables() {
    return Array.prototype.filter.call($("pu-modal").querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])'),
      function (n) { return !n.disabled && !n.hidden && n.type !== "hidden" && n.offsetParent !== null; });
  }
  function closeCard() {
    $("pu-modal-bg").classList.remove("open"); st.seq += 1; st.form = null; st.initial = "";
    var o = st.opener; st.opener = null;
    if (!o || !o.isConnected) o = $("pu-add");
    o.focus();
  }
  function collect(form) { var out = {}; Object.keys(form).forEach(function (k) { out[k] = form[k].value; }); return out; }
  function collectLine(ln) { var out = {}; LINE_KEYS.forEach(function (k) { out[k] = ln.ctl[k].value; }); return out; }
  function snapshot() {
    return JSON.stringify({ h: st.form ? collect(st.form) : null, r: st.removed,
                            l: st.lines.map(function (ln) { return [ln.id || 0, ln.ctl ? collectLine(ln) : ln.cur]; }) });
  }
  function dirty() { return !!st.form && snapshot() !== st.initial; }
  function requestClose() {
    if (dirty()) dialog("Discard your changes?", "You have unsaved changes to this document.", [["Keep editing", null], ["Discard", closeCard]]);
    else closeCard();
  }
  function openCard(id, opener) {
    if (!cardOpen()) st.opener = opener || document.activeElement;
    var modal = $("pu-modal"), seq = st.seq = st.seq + 1;
    $("pu-modal-bg").classList.add("open"); st.form = null;
    modal.textContent = ""; modal.appendChild(el("p", { "class": "pu-loading", role: "status" }, id ? "Loading..." : "New document"));
    modal.focus();
    (id ? api("GET", API + "/" + id) : Promise.resolve({ status: "Open", doc_date: today(), lines: [] })).then(function (c) {
      if (seq !== st.seq) return;
      renderCard(c, null, null);
    }).catch(function (e) {
      if (seq !== st.seq) return;
      modal.textContent = ""; modal.appendChild(el("p", { role: "alert", "class": "pu-loading" }, errText(e, "Could not open the document.")));
      modal.appendChild(btn("Close", "btn", closeCard));
    });
  }
  function partLabel(x) { return [x.cbf_part_no, x.vendor_part_no, x.part_description].filter(has).join(" - ") || (x.part_id ? "Part " + x.part_id : ""); }
  function lineState(l, i) {
    var s = {};
    LINE_KEYS.forEach(function (k) { s[k] = k === "expected_date" ? day(l[k]) : sval(l[k]); });
    return { id: l.id || null, pos: i, start: s, cur: JSON.parse(JSON.stringify(s)), label: partLabel(l), uom: l.uom || "", ctl: null };
  }
  function box(title) { var b = el("section", { "class": "pu-box" }); b.appendChild(el("h4", {}, title)); return b; }
  function renderCard(c, errors, draft) {
    var modal = $("pu-modal"), form = {}, ro = !!c.read_only;
    modal.textContent = ""; st.form = null; st.cur = c;
    if (!draft) { st.lines = (c.lines || []).map(lineState); st.removed = 0; }
    var head = el("div", { "class": "modal-head" }), h = el("h3", { id: "pu-title" }, c.doc_no || "New document");
    if (c.doc_type) h.appendChild(el("span", { "class": "schip synced" }, c.doc_type));
    if (c.status === "Close") h.appendChild(el("span", { "class": "schip discarded" }, "Closed"));
    if (ro) h.appendChild(el("span", { "class": "schip" }, "Received goods (read only)"));
    head.appendChild(h);
    var x = btn("Close", "btn modal-x", requestClose); x.setAttribute("aria-label", "Close"); x.textContent = "×"; head.appendChild(x);
    modal.appendChild(head);
    var body = el("div", { "class": "m-body m-body--card" });
    GROUPS.forEach(function (g) {
      var bx = box(g[0]), grid = el("div", { "class": "pu-grid" });
      g[1].forEach(function (f) { grid.appendChild(fieldEl(c, f, errors, draft, form, ro)); });
      bx.appendChild(grid); body.appendChild(bx);
    });
    body.appendChild(linesBox(errors, ro));
    if (c.id) body.appendChild(filesBox(c, ro));
    st.msg = el("p", { "class": "pu-msg", role: "status" }); body.appendChild(st.msg);
    var parts = [], by1 = has(c.created_by) ? " by " + c.created_by : "";
    if (c.date_created || by1) parts.push("Created" + (c.date_created ? " " + stamp(c.date_created) : "") + by1 + ".");
    if (c.date_modified) parts.push("Last changed " + stamp(c.date_modified) + ".");
    if (parts.length) body.appendChild(el("p", { "class": "pu-audit" }, parts.join(" ")));
    modal.appendChild(body);
    var foot = el("div", { "class": "m-foot" });
    if (c.id && !ro) foot.appendChild(btn("Delete", "btn ghost pu-danger", function () { askDelete(c); }));
    if (c.id && !ro) foot.appendChild(btn(c.status === "Close" ? "Reopen" : "Close document", "btn ghost", function () { setStatus(c, c.status === "Close" ? "Open" : "Close"); }));
    if (c.id) foot.appendChild(btn("PDF", "btn ghost", function () { makePdf(c); }));
    foot.appendChild(btn(ro ? "Close" : "Cancel", "btn ghost", requestClose));
    if (!ro) foot.appendChild(btn("Save", "btn", function () { save(c, false); }));
    modal.appendChild(foot);
    modal.setAttribute("aria-labelledby", "pu-title");
    st.form = form;
    if (!draft) st.initial = snapshot();        // after a failed save the card still differs from what Access holds
    var first = ro ? null : modal.querySelector(".m-body input, .m-body select, .m-body textarea");
    (first || focusables()[0] || modal).focus();
  }
  function fieldEl(c, f, errs, draft, form, ro) {
    var key = f[0], kind = f[2] || "text", id = "pu-f-" + key, wrap = el("div", { "class": "pu-field" + (kind === "area" ? " wide" : "") });
    var start = kind === "date" ? day(c[key]) : sval(c[key]), val = draft && draft[key] != null ? draft[key] : start, input;
    wrap.appendChild(el("label", { "for": id }, f[1]));
    if (LISTS[kind]) { input = el("select", { id: id, "class": "ctl" }); optionsFor(input, kind, val, c[ENRICHED[key]]); }
    else if (kind === "status") { input = el("select", { id: id, "class": "ctl" }); statusSelect(input, val); }
    else if (kind === "area") { input = el("textarea", { id: id, "class": "ctl", rows: "3" }); input.value = val; }
    else { input = el("input", { id: id, "class": "ctl", type: kind === "date" ? "date" : "text" }); input.value = val; }
    input.dataset.start = start; input.dataset.kind = kind;
    if (ro) input.disabled = true;
    form[key] = input;
    var errBox = el("div", { "class": "pu-err", id: "pu-e-" + key, role: "alert" }, errs && errs[key] ? errs[key] : "");
    if (kind === "number" && !ro) {
      var row = el("div", { "class": "pu-inline" }); row.appendChild(input);
      row.appendChild(btn("Next number", "btn sm ghost", function () { nextNumber(form, errBox); }));
      wrap.appendChild(row);
    } else wrap.appendChild(input);
    if (errs && errs[key]) input.setAttribute("aria-invalid", "true");
    input.setAttribute("aria-describedby", errBox.id);
    wrap.appendChild(errBox);
    return wrap;
  }
  function nextNumber(form, errBox) {
    var t = form.doc_type_id.value;
    errBox.textContent = "";
    if (!NUMBERED[t]) { errBox.textContent = "Only purchase orders and quote requests get an automatic number."; return; }
    function go() {
      api("GET", API + "/next-number?type_id=" + encodeURIComponent(t)).then(function (r) { form.doc_no.value = r.doc_no || ""; })
        .catch(function (e) { errBox.textContent = errText(e, "Could not make a number."); });
    }
    if (form.doc_no.value.trim()) dialog("Replace the number?", "This document already has a number. Replace it with the next one?", [["Replace", go], ["Keep it", null]]);
    else go();
  }

  /* ---------- lines ---------- */
  function linesBox(errs, ro) {
    var b = box("Lines"), wrap = el("div", { "class": "pu-lines-wrap" }), table = el("table", { "class": "dsheet pu-lines" });
    var thead = el("thead", {}), hr = el("tr", {});
    ["#", "Part", "Size", "Qty", "Unit", "Unit price", "Amount", "Expected", "Status", "Notes", ""].forEach(function (t) { hr.appendChild(el("th", {}, t)); });
    thead.appendChild(hr); table.appendChild(thead);
    st.linesBody = el("tbody", {}); table.appendChild(st.linesBody);
    wrap.appendChild(table); b.appendChild(wrap);
    st.totalEl = el("p", { "class": "pu-total", "aria-live": "polite" }); b.appendChild(st.totalEl);
    if (!ro) b.appendChild(btn("Add line", "btn sm", addLine));
    st.lineErrs = errs || null; st.ro = ro;
    renderLines();
    return b;
  }
  function renderLines() {
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    var body = st.linesBody;
    body.textContent = "";
    if (!st.lines.length) {
      var tr = el("tr", {}); tr.appendChild(el("td", { colspan: "11", "class": "pu-lbl" }, "No lines yet.")); body.appendChild(tr);
    }
    st.lines.forEach(function (ln, i) { body.appendChild(lineRow(ln, i)); });
    updateTotal();
  }
  function cellInput(type, val, label) { var n = el("input", { type: type, "class": "ctl", "aria-label": label }); n.value = val; return n; }
  function lineRow(ln, i) {
    var tr = el("tr", {}), c = ln.cur, ctl = ln.ctl = {}, errs = st.lineErrs || {}, n = i + 1;
    function cell(node, key, cls) {
      var td = el("td", cls ? { "class": cls } : {}), msg = errs["lines." + i + "." + key];
      td.appendChild(node);
      if (msg) {
        (key === "part_id" ? ln.partBtn : node).setAttribute("aria-invalid", "true");
        td.appendChild(el("div", { "class": "pu-err", role: "alert" }, msg));
      }
      tr.appendChild(td);
    }
    tr.appendChild(el("td", { "class": "rs" }, String(n)));
    ctl.part_id = el("input", { type: "hidden" }); ctl.part_id.value = c.part_id;
    ln.partBtn = btn(ln.label || (c.part_id ? "Part " + c.part_id : "Choose part"), "btn sm ghost pu-partbtn", function () { pickPart(ln); });
    ln.partBtn.setAttribute("aria-label", "Part for line " + n + ": " + ln.partBtn.textContent);
    var pc = el("div", {}); pc.appendChild(ctl.part_id); pc.appendChild(ln.partBtn); cell(pc, "part_id");
    ctl.size = cellInput("text", c.size, "Size, line " + n); cell(ctl.size, "size");
    ctl.qty = cellInput("number", c.qty, "Quantity, line " + n); ctl.qty.setAttribute("step", "1"); cell(ctl.qty, "qty", "pu-num");
    ctl.uom_id = el("select", { "class": "ctl", "aria-label": "Unit, line " + n }); optionsFor(ctl.uom_id, "uoms", c.uom_id, ln.uom); cell(ctl.uom_id, "uom_id");
    ctl.unit_price = cellInput("number", c.unit_price, "Unit price, line " + n); ctl.unit_price.setAttribute("step", "any");
    cell(ctl.unit_price, "unit_price", "pu-num");
    ln.ext = el("td", { "class": "pu-num" }); tr.appendChild(ln.ext);
    ctl.expected_date = cellInput("date", c.expected_date, "Expected date, line " + n); cell(ctl.expected_date, "expected_date");
    ctl.part_status = el("select", { "class": "ctl", "aria-label": "Status, line " + n }); statusSelect(ctl.part_status, c.part_status);
    cell(ctl.part_status, "part_status");
    ctl.notes_part = cellInput("text", c.notes_part, "Notes, line " + n); cell(ctl.notes_part, "notes_part");
    var acts = el("td", { "class": "pu-lineacts" });
    if (!st.ro) {
      var up = btn("Up", "btn sm ghost", function () { move(i, -1); }), down = btn("Down", "btn sm ghost", function () { move(i, 1); });
      up.setAttribute("aria-label", "Move line " + n + " up"); down.setAttribute("aria-label", "Move line " + n + " down");
      up.disabled = i === 0; down.disabled = i === st.lines.length - 1;
      var rm = btn("Remove", "btn sm ghost", function () { removeLine(i); }); rm.setAttribute("aria-label", "Remove line " + n);
      acts.appendChild(up); acts.appendChild(down); acts.appendChild(rm);
    }
    tr.appendChild(acts);
    [ctl.qty, ctl.unit_price].forEach(function (inp) { inp.addEventListener("input", function () { updateExt(ln); updateTotal(); }); });
    if (st.ro) { Object.keys(ctl).forEach(function (k) { ctl[k].disabled = true; }); ln.partBtn.disabled = true; }
    updateExt(ln);
    return tr;
  }
  function amount(ln) {
    var q = parseFloat(ln.ctl.qty.value), p = parseFloat(ln.ctl.unit_price.value);
    return isFinite(q) && isFinite(p) ? q * p : null;
  }
  function updateExt(ln) { var a = amount(ln); ln.ext.textContent = a == null ? "" : money(a); }
  function updateTotal() {
    var t = 0;
    st.lines.forEach(function (ln) { if (ln.ctl) t += amount(ln) || 0; });
    st.totalEl.textContent = "Total " + money(t);
  }
  function move(i, d) {
    var j = i + d, t;
    if (j < 0 || j >= st.lines.length) return;
    st.lines.forEach(function (ln) { if (ln.ctl) ln.cur = collectLine(ln); });
    t = st.lines[i]; st.lines[i] = st.lines[j]; st.lines[j] = t;
    st.lineErrs = null; renderLines();
  }
  function removeLine(i) { if (st.lines[i].id) st.removed += 1; st.lines.splice(i, 1); st.lineErrs = null; renderLines(); }
  function addLine() {
    var blank = { part_id: "", size: "", qty: "", uom_id: "", unit_price: "", expected_date: "", part_status: "Open", notes_part: "" };
    st.lines.push({ id: null, pos: -1, start: blank, cur: JSON.parse(JSON.stringify(blank)), label: "", uom: "", ctl: null });
    renderLines();
    st.lines[st.lines.length - 1].partBtn.focus();
  }
  function setSelect(sel, id, label) {
    var v = String(id);
    if (!Array.prototype.some.call(sel.options, function (o) { return o.value === v; })) sel.appendChild(el("option", { value: v }, label || "(unknown)"));
    sel.value = v;
  }
  function setPart(ln, x) {
    ln.ctl.part_id.value = String(x.id); ln.label = partLabel(x); ln.partBtn.textContent = ln.label;
    if (x.price_uom_id) setSelect(ln.ctl.uom_id, x.price_uom_id, x.price_uom);
    if (x.purchase_price != null) ln.ctl.unit_price.value = String(x.purchase_price);
    updateExt(ln); updateTotal(); ln.partBtn.focus();
  }
  function pickPart(ln) {
    var d = $("pu-dialog"), t;
    d.textContent = "";
    d.appendChild(el("h3", {}, "Choose a part"));
    var q = el("input", { type: "search", "class": "ctl", placeholder: "Part no, vendor part no or description", "aria-label": "Search parts" });
    var note = el("p", { "class": "pu-lbl", role: "status" }), list = el("ul", { "class": "pu-pick" });
    function run() {
      var p = new URLSearchParams(), v = st.form && st.form.vendor_id ? st.form.vendor_id.value : "";
      if (q.value.trim()) p.set("q", q.value.trim());
      if (v) p.set("vendor_id", v);
      api("GET", API + "/parts?" + p.toString()).then(function (r) {
        list.textContent = "";
        note.textContent = v && !r.vendor_match ? "No parts of this vendor match; showing every vendor's." : "";
        (r.items || []).forEach(function (x) {
          var li = el("li", {});
          li.appendChild(btn(partLabel(x) + (x.vendor ? " (" + x.vendor + ")" : ""), "btn ghost pu-pick-btn", function () { d.close(); setPart(ln, x); }));
          list.appendChild(li);
        });
        if (!(r.items || []).length) list.appendChild(el("li", { "class": "pu-lbl" }, "No parts match."));
      }).catch(function (e) { note.textContent = errText(e, "Could not search parts."); });
    }
    q.addEventListener("input", function () { clearTimeout(t); t = setTimeout(run, 250); });
    d.appendChild(q); d.appendChild(note); d.appendChild(list);
    var row = el("div", { "class": "pu-dlg-row" }); row.appendChild(btn("Cancel", "btn", function () { d.close(); })); d.appendChild(row);
    d.showModal(); q.focus(); run();
  }

  /* ---------- attachments ---------- */
  function filesBox(c, ro) {
    var b = box("Attachments"), msg = el("p", { "class": "pu-err", role: "status" }), list = el("ul", { "class": "pu-docs" });
    var input = el("input", { type: "file", multiple: "multiple", hidden: "hidden" });
    var drop = el("div", { "class": "pu-drop", tabindex: ro ? "-1" : "0", role: "button" }, ro ? "Receiving records are read only." : "Drop files here or choose files");
    var add = btn("Add", "btn sm", pick); add.disabled = ro;
    function pick() { if (!ro) { input.value = ""; input.click(); } }
    function render(items) {
      list.textContent = "";
      if (!items.length) list.appendChild(el("li", { "class": "pu-lbl" }, "No attachments."));
      items.forEach(function (f) {
        var li = el("li", {}), url = API + "/" + c.id + "/attachments/" + f.id + "/download";
        li.appendChild(el("span", { "class": "pu-docname" }, f.name + (f.size != null ? " (" + Math.max(1, Math.round(f.size / 1024)) + " KB)" : "")));
        var acts = el("span", { "class": "pu-docacts" });
        acts.appendChild(el("a", { "class": "btn sm ghost", href: url + "?inline=1", target: "_blank", rel: "noopener noreferrer" }, "View"));
        acts.appendChild(el("a", { "class": "btn sm ghost", href: url, download: f.name }, "Download"));
        if (!ro) acts.appendChild(btn("Delete", "btn sm ghost", function () {
          dialog("Delete " + f.name + "?", "This removes the file from the shared folder.", [["Cancel", null], ["Delete", function () {
            api("DELETE", API + "/" + c.id + "/attachments/" + f.id).then(refresh)
              .catch(function (e) { msg.textContent = errText(e, "Could not delete " + f.name + "."); });
          }]]);
        }));
        li.appendChild(acts); list.appendChild(li);
      });
    }
    function refresh() {
      return api("GET", API + "/" + c.id + "/attachments").then(function (r) { render(r.items || []); })
        .catch(function (e) { msg.textContent = errText(e, "Could not load the attachments."); });
    }
    function upload(files) {
      files = Array.prototype.slice.call(files || []);
      if (ro || !files.length) return;
      var errs = [];
      msg.textContent = "Uploading...";
      (function next() {
        if (!files.length) { msg.textContent = errs.join(" "); refresh(); return; }
        var f = files.shift(), fd = new FormData(); fd.append("file", f, f.name);
        fetch(API + "/" + c.id + "/attachments", { method: "POST", body: fd, credentials: "same-origin" }).then(function (r) {
          return r.ok ? null : r.json().then(function (j) { return errText({ body: j }, f.name + " was not saved."); }, function () { return f.name + " was not saved."; });
        }, function () { return f.name + ": the connection was lost."; }).then(function (err) { if (err) errs.push(err); next(); });
      })();
    }
    input.addEventListener("change", function () { upload(input.files); });
    drop.addEventListener("click", pick);
    drop.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
    ["dragenter", "dragover"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); if (!ro) drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) { upload(e.dataTransfer && e.dataTransfer.files); });
    b.appendChild(drop); b.appendChild(add); b.appendChild(input); b.appendChild(msg); b.appendChild(list);
    refresh();
    return b;
  }

  /* ---------- saving ---------- */
  function typedHead(kind, raw) { raw = String(raw).trim(); if (raw === "") return null; return LISTS[kind] ? Number(raw) : raw; }
  function headPayload(c) {
    var values = {}, n = 0;
    Object.keys(st.form).forEach(function (k) {
      var inp = st.form[k], v = inp.value, was = inp.dataset.start;  // the field's own starting value, so an untouched field is never sent
      if (c.id ? v !== was : String(v).trim() !== "") { values[k] = typedHead(inp.dataset.kind, v); n += 1; }
    });
    return n ? values : null;
  }
  function typedLine(k, raw) { raw = String(raw).trim(); if (raw === "") return null; return LINE_NUM[k] ? Number(raw) : raw; }
  function linesPayload() {
    var out = [], changed = st.removed > 0;
    st.lines.forEach(function (ln, i) {
      var v = collectLine(ln), item = {};
      if (ln.id) {
        item.id = ln.id;
        LINE_KEYS.forEach(function (k) { if (v[k] !== ln.start[k]) { item[k] = typedLine(k, v[k]); changed = true; } });
        if (ln.pos !== i) changed = true;
      } else {
        LINE_KEYS.forEach(function (k) { if (String(v[k]).trim() !== "") item[k] = typedLine(k, v[k]); });
        changed = true;
      }
      out.push(item);
    });
    return changed ? out : null;
  }
  function save(c, force) {
    var head = headPayload(c), lp = linesPayload(), draft = collect(st.form), saved = null;
    if (c.id && !head && !lp) { st.msg.textContent = "Nothing to save."; return; }
    st.msg.textContent = "Saving...";
    var first = c.id ? (head ? api("PUT", API + "/" + c.id, { values: head, expected_modified: c.date_modified, force: !!force }) : Promise.resolve(null))
                     : api("POST", API, { values: head || {}, force: !!force });
    first.then(function (doc) {
      saved = doc;
      var cur = doc || c;
      if (!lp) return { doc: cur, lines: null };
      return api("PUT", API + "/" + cur.id + "/lines", { lines: lp, expected_modified: cur.date_modified }).then(function (r) { return { doc: r.doc, lines: r.lines }; });
    }).then(function (r) {
      renderCard(Object.assign({}, r.doc, { lines: r.lines || c.lines || [], attachments_count: c.attachments_count || 0, read_only: false }), null, null);
      st.msg.textContent = "Saved.";
      load().catch(function () {});
    }).catch(function (e) {
      var d = (e && e.body && e.body.detail) || {}, base = saved ? Object.assign({}, saved, { lines: c.lines || [] }) : c;
      if (e.status === 409 && d.code === "duplicate_doc_number") {
        var m = d.matches || [];
        dialog("This number is already used", m.map(function (x) { return (x.doc_no || "") + " (document " + x.id + ")"; }).concat(["Save it anyway?"]),
          [["Save anyway", function () { save(base, true); }], ["Back", null]]);
      } else if (e.status === 409 && d.code === "conflict") {
        dialog("Changed by someone else", d.message || "This document was changed. Reload it and try again.", [["Reload", function () { openCard(base.id); }]]);
      } else if (e.status === 422 && d.fields) {
        renderCard(base, d.fields, draft);
        st.msg.textContent = "Fix the highlighted fields.";
      } else {
        if (saved) renderCard(base, null, draft);
        dialog("Not saved", errText(e), [["OK", null]]);
      }
    });
  }
  function setStatus(c, status) {
    if (dirty()) { dialog("Save first", "Save or discard your changes before closing or reopening the document.", [["OK", null]]); return; }
    api("PUT", API + "/" + c.id, { values: { status: status }, expected_modified: c.date_modified }).then(function (r) {
      renderCard(Object.assign({}, r, { lines: c.lines || [], attachments_count: c.attachments_count || 0, read_only: false }), null, null);
      load().catch(function () {});
    }).catch(function (e) { dialog("Not saved", errText(e), [["OK", null]]); });
  }
  function askDelete(c) {
    api("GET", API + "/" + c.id + "/references").then(function (r) {
      var refs = r.refs || [];
      if (refs.length) {
        dialog("Cannot delete", ["This document is still in use:"].concat(refs.map(function (x) { return x.where; }))
          .concat(["Close it instead, or remove these first."]), [["OK", null]]);
      } else {
        dialog("Delete permanently?", "Delete " + (c.doc_no || "this document") + " permanently? This cannot be undone.", [["Cancel", null], ["Delete", function () {
          api("DELETE", API + "/" + c.id).then(function () { st.form = null; closeCard(); load().catch(function () {}); })
            .catch(function (e) { dialog("Not deleted", errText(e), [["OK", null]]); });
        }]]);
      }
    }).catch(function (e) { dialog("Could not check", errText(e), [["OK", null]]); });
  }
  function makePdf(c) {
    if (dirty()) { dialog("Save first", "Save your changes before making the PDF.", [["OK", null]]); return; }
    var w = window.open("", "_blank");  // opened now, while the click still counts, so a popup blocker lets it through
    st.msg.textContent = "Making the PDF...";
    fetch(API + "/" + c.id + "/pdf", { method: "POST", credentials: "same-origin" }).then(function (r) {
      if (!r.ok) return r.json().then(function (j) { throw { status: r.status, body: j }; }, function () { throw { status: r.status, body: null }; });
      var savedTo = r.headers.get("X-Saved-To"), bad = r.headers.get("X-Save-Error");
      return r.blob().then(function (b) {
        var url = URL.createObjectURL(b);
        if (w) w.location = url; else window.open(url, "_blank");
        st.msg.textContent = savedTo ? "PDF saved to " + decodeURIComponent(savedTo) + "."
          : "The PDF opened but was not saved to the vendor folder: " + decodeURIComponent(bad || "unknown error") + ".";
      });
    }).catch(function (e) {
      if (w) w.close();
      st.msg.textContent = "";
      dialog("No PDF", errText(e, "Could not make the PDF."), [["OK", null]]);
    });
  }

  /* ---------- wiring ---------- */
  (function () {
    var bg = $("pu-modal-bg"), modal = $("pu-modal");
    modal.setAttribute("role", "dialog"); modal.setAttribute("aria-modal", "true"); modal.setAttribute("aria-labelledby", "pu-title");
    bg.addEventListener("click", function (e) { if (e.target === bg) requestClose(); });
    document.addEventListener("keydown", function (e) {
      if (!cardOpen() || $("pu-dialog").open) return;
      if (e.key === "Escape") { e.preventDefault(); requestClose(); return; }
      if (e.key !== "Tab") return;
      var f = focusables(); if (!f.length) return;
      var inside = modal.contains(document.activeElement);
      if (e.shiftKey && (!inside || document.activeElement === f[0])) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (!inside || document.activeElement === f[f.length - 1])) { e.preventDefault(); f[0].focus(); }
    });
  })();
  $("pu-search").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(reload, 250); });
  ["pu-type", "pu-vendor", "pu-job", "pu-status", "pu-from", "pu-to", "pu-received"].forEach(function (id) { $(id).addEventListener("change", reload); });
  $("pu-prev").addEventListener("click", function () { st.page -= 1; load(); });
  $("pu-next").addEventListener("click", function () { st.page += 1; load(); });
  $("pu-add").addEventListener("click", function () { openCard(null, $("pu-add")); });
  Array.prototype.forEach.call(document.querySelectorAll("#detail-purchasing th[data-sort]"), function (th) {
    th.addEventListener("click", function () {
      var k = th.getAttribute("data-sort"); st.desc = st.sort === k ? !st.desc : k === "date"; st.sort = k; st.page = 1; markSort(); load();
    });
  });
  if (window.exportWire) {
    window.exportWire("pu-export", function (fmt) { return API + "/export?format=" + encodeURIComponent(fmt) + "&" + filters().toString(); });
  }
  markSort();
  function show() {
    if (st.loaded) { reload(); return; }
    st.loaded = true;
    loadLookups().then(load).catch(function (e) {
      st.loaded = false; $("pu-empty").hidden = false; $("pu-empty").textContent = "Could not load documents: " + errText(e, "the Hub did not answer.");
    });
  }
  window.addEventListener("hashchange", function () { if (location.hash === "#purchasing") show(); });
  if (location.hash === "#purchasing") show();
})();
/* end purchasing module */
```

- [ ] **Step 7: Styles (append to the end of `static/hub.css`)**

```css
/* ── Purchasing page ────────────────────────────────────────────────────── */
#detail-purchasing .pu-chips { display:flex; flex-wrap:wrap; gap:var(--sp-2); margin:0 0 var(--sp-3); }
#detail-purchasing .pu-chip {
  border:1px solid var(--border-strong); background:var(--card); color:var(--text); border-radius:999px;
  padding:4px 12px; font-size:12.5px; cursor:pointer;
}
#detail-purchasing .pu-chip:hover { background:var(--sunken); }
#detail-purchasing .pu-chip.active { background:var(--brand); border-color:var(--brand); color:#fff; }
#detail-purchasing .pu-chip:disabled { opacity:.6; cursor:default; }
#detail-purchasing tbody tr[data-id] { cursor:pointer; }
#detail-purchasing tbody tr:focus-visible { outline:2px solid var(--brand); outline-offset:-2px; }
#detail-purchasing .pu-muted td { color:var(--muted); }
#detail-purchasing .pu-date, #detail-purchasing .pu-check { display:inline-flex; align-items:center; gap:6px; font-size:12.5px; color:var(--muted); }
.pu-num { text-align:right; font-variant-numeric:tabular-nums; }
.pu-badge {
  margin-left:8px; padding:1px 7px; border-radius:999px; font-size:11px; font-weight:700;
  background:var(--sunken); color:var(--muted); border:1px solid var(--border);
}
.pu-pager { display:flex; justify-content:space-between; align-items:center; gap:var(--sp-3); padding:var(--sp-3) var(--sp-4); font-size:12.5px; color:var(--muted); }
.pu-pager > div { display:flex; gap:var(--sp-2); }
.pu-loading { padding:var(--sp-5); margin:0; }
.pu-lbl { font-size:12px; color:var(--muted); }
#pu-modal { max-width:1180px; }
#pu-modal .pu-box { border:1px solid var(--border); border-radius:10px; padding:var(--sp-3) var(--sp-4); margin-bottom:var(--sp-3); }
#pu-modal .pu-box h4 { margin:0 0 var(--sp-2); font-size:12.5px; letter-spacing:.03em; text-transform:uppercase; color:var(--muted); }
#pu-modal .pu-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(210px, 1fr)); gap:var(--sp-3); }
#pu-modal .pu-field.wide { grid-column:1 / -1; }
#pu-modal .pu-field label { display:block; font-size:12px; color:var(--muted); margin-bottom:2px; }
#pu-modal .pu-field .ctl { width:100%; box-sizing:border-box; }
#pu-modal .pu-inline { display:flex; gap:var(--sp-2); align-items:center; }
#pu-modal .pu-err { color:var(--bad); font-size:12px; min-height:0; }
#pu-modal .pu-msg { font-size:12.5px; color:var(--muted); margin:var(--sp-2) 0 0; overflow-wrap:anywhere; }
#pu-modal .pu-audit { font-size:12px; color:var(--muted); margin:var(--sp-2) 0 0; }
#pu-modal .pu-danger { margin-right:auto; color:var(--bad); }
#pu-modal .pu-lines-wrap { overflow-x:auto; }
#pu-modal .pu-lines { min-width:1040px; }
#pu-modal .pu-lines td { vertical-align:top; padding:4px; }
#pu-modal .pu-lines .ctl { width:100%; min-width:64px; box-sizing:border-box; }
#pu-modal .pu-partbtn { max-width:260px; text-align:left; white-space:normal; }
#pu-modal .pu-lineacts { white-space:nowrap; }
#pu-modal .pu-total { text-align:right; font-weight:650; margin:var(--sp-2) 0; }
#pu-modal .pu-drop { border:1.5px dashed var(--border-strong); border-radius:8px; padding:var(--sp-3); text-align:center; font-size:12.5px; color:var(--muted); cursor:pointer; margin-bottom:var(--sp-2); }
#pu-modal .pu-drop.over, #pu-modal .pu-drop:focus-visible { border-color:var(--brand); color:var(--text); outline:none; }
#pu-modal .pu-docs { list-style:none; margin:var(--sp-2) 0 0; padding:0; }
#pu-modal .pu-docs li { display:flex; justify-content:space-between; align-items:center; gap:var(--sp-2); padding:4px 0; border-top:1px solid var(--border); font-size:13px; }
#pu-modal .pu-docname { overflow-wrap:anywhere; }
#pu-modal .pu-docacts { display:flex; gap:var(--sp-1); flex:none; }
#pu-dialog { background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:14px; box-shadow:var(--shadow-lg); padding:16px 24px; width:100%; max-width:min(560px, 92vw); }
#pu-dialog::backdrop { background:rgba(15,23,42,.55); backdrop-filter:blur(2px); }
#pu-dialog h3 { margin:0 0 8px; font-size:1.02rem; font-weight:650; }
#pu-dialog p { margin:0 0 8px; font-size:13px; line-height:1.5; }
#pu-dialog .ctl { width:100%; box-sizing:border-box; }
#pu-dialog .pu-pick { list-style:none; margin:8px 0 0; padding:0; max-height:50vh; overflow-y:auto; }
#pu-dialog .pu-pick-btn { width:100%; text-align:left; white-space:normal; }
.pu-dlg-row { display:flex; gap:8px; justify-content:flex-end; margin-top:12px; }
@media (max-width:720px) {
  #detail-purchasing .toolbar { flex-direction:column; align-items:stretch; }
  #detail-purchasing .toolbar .ctl, #detail-purchasing .toolbar #pu-search { width:100%; min-width:0 !important; box-sizing:border-box; }
  #detail-purchasing .pu-date, #detail-purchasing .pu-check { justify-content:space-between; }
  .pu-pager { flex-direction:column; align-items:flex-start; }
}
```

- [ ] **Step 8: Modal layout exemption (`test_modal_layout.py`)**

Replace

```python
        if m.group(1) == "pt-modal-bg":  # Parts card: empty shell, parts.js builds m-body/m-foot at open
```

with

```python
        if m.group(1) in ("pt-modal-bg", "pu-modal-bg"):  # Parts and Purchasing cards: empty shells, their scripts build m-body/m-foot
```

- [ ] **Step 9: Packaged copies**

From the repo root (PowerShell):

```powershell
$r = "deploy\installer\module-src\resources"
Copy-Item access-hub\templates\dashboard.html "$r\templates\dashboard.html"
Copy-Item access-hub\templates\_hubnav.html "$r\templates\_hubnav.html"
Copy-Item access-hub\static\hub.css "$r\static\hub.css"
Copy-Item access-hub\static\purchasing.js "$r\static\purchasing.js"
```

- [ ] **Step 10: Run the page tests**

Run: `..\.venv\Scripts\python.exe -m pytest test_purchasing_page.py test_modal_layout.py test_parts_page.py test_ui_polish.py test_hubnav_pin_resize.py test_dashboard_template.py test_export_menus_everywhere.py -q -p no:cacheprovider`
Expected: all pass (`11` new). Also check the script parses: `node -e "new Function(require('fs').readFileSync('static/purchasing.js','utf8'))"` prints nothing and exits 0.

- [ ] **Step 11: Scratch launcher**

Create `.claude/dev-hub-purchasing.bat`:

```bat
@echo off
REM  Isolated Hub for checking the Purchasing module. Port 8192. Works on its OWN copy of the scratch back end (copied once into the
REM  scratch folder below; D:\HubDev\e2e\DBMS_be.e2e.accdb itself is never opened), scratch queue/timesheet/mirror, scratch attachment
REM  and vendor folders, no email, no sync. Nothing here points at Z: or the live share. Delete the copy to start again from the scratch file.
set S=C:\Users\darsh\AppData\Local\Temp\claude\43f9ddf27a49cf36\4e9fce36-790d-4ad2-8041-200a5d9eb7d1\scratchpad\purchasing
if not exist "%S%" mkdir "%S%"
if not exist "%S%\attachments" mkdir "%S%\attachments"
if not exist "%S%\vendor" mkdir "%S%\vendor"
if not exist "%S%\DBMS_be.purch.accdb" copy "D:\HubDev\e2e\DBMS_be.e2e.accdb" "%S%\DBMS_be.purch.accdb"
cd /d "%~dp0..\access-hub"
set HUB_RESOURCES_DIR=
set WEBROOT_DIR=
set ACCESS_DB_PATH=%S%\DBMS_be.purch.accdb
set TS_WRITE_THROUGH=0
set AUTO_SYNC_ENABLED=0
set EMAIL_ENABLED=0
set MIRROR_REFRESH_SECONDS=30
set DASHBOARD_PASSWORD=demo-pass
set QUEUE_DB_PATH=%S%\queue.db
set DB_PATH=%S%\queue.db
set TIMESHEET_DB_PATH=%S%\timesheet.db
set MIRROR_DB_URL=sqlite:///%S%\mirror.db
set PART_IMAGE_BASE_DIR=%S%\part-images
set PART_DOC_BASE_DIR=%S%\part-docs
set PART_DOC_DIR_OVERRIDE=%S%\part-docs
set CONTACT_DOC_BASE_DIR=%S%\contact-docs
set PURCHASE_DOC_DIR_OVERRIDE=%S%\attachments
set VENDOR_DOC_DIR_OVERRIDE=%S%\vendor
set DNM_DB_PATH=%S%\DnM DB.accdb
set LOG_DIR=%S%\logs
"%~dp0..\.venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8192 --workers 1
```

Add to the `configurations` array of `.claude/launch.json` (after the `access-hub-parts` entry):

```json
    {
      "name": "access-hub-purchasing",
      "runtimeExecutable": "cmd",
      "runtimeArgs": ["/c", ".claude\\dev-hub-purchasing.bat"],
      "port": 8192
    }
```

If the scratch folder path in the launcher no longer exists on this PC, replace it with this session's scratch folder (never with a path on `Z:` or under `D:\HubDev`).

- [ ] **Step 12: Browser check on the scratch Hub (never the live ones)**

Start the `access-hub-purchasing` preview (port 8192), wait for the first mirror refresh (the log shows `purchase_docs`), sign in as the scratch owner with the launcher's test password, open `#purchasing` and check, at 1280 px and at 375 px, with no console errors:
1. The list shows real documents newest first, the type chips count them, receiving records appear only with "Include received goods" and are greyed with a "received" badge; filters, sort, paging and the three exports work.
2. Open a PO: every box filled, a job id that is not in the job list shows "(unknown)" and survives a save of another field (check in Access that `Project_ID` is unchanged).
3. New document: type Purchase Order, "Next number" fills `PO<yy>NNNN`, choose vendor / job / bill to / ship to, add a line, the picker lists the vendor's parts and fills unit and price, change the quantity, the amount and total follow; Save; the card shows the number and the line; the list row shows the total.
4. Edit a line and the notes, Save, reopen: values kept. Move a line up, remove a line, Save: order and count right.
5. Save the same number on a second new PO: the duplicate prompt appears; "Save anyway" saves.
6. PDF: a tab opens with the document and the card says "PDF saved to …\vendor\<vendor>\C - Purchase Order\<yyyymmdd> - <number> - <job>.pdf" inside the launcher's scratch `vendor` folder.
7. Attachments: upload, view, download, delete; the file is `<id> - <name>` in the scratch `attachments` folder.
8. Delete with lines: refused with the reasons; remove the lines, Save, Delete: gone from the list.
9. Open a receiving record: every field disabled, no Save / Delete / attachment buttons.
10. Escape with unsaved changes asks "Discard your changes?"; focus stays in the card.
Restart the preview after editing a template (templates are read once at start).

---

### Task 10: Docs, regenerated API reference, full suites

**Files:**
- Modify: `docs/operations/CONFIGURATION-REFERENCE.md`, `CHANGELOG.md`, `docs/ROADMAP.md`
- Regenerate: `docs/api/API-REFERENCE.md`

**Interfaces:**
- Consumes: the finished module. Produces: documentation only.

- [ ] **Step 1: Configuration reference**

In `docs/operations/CONFIGURATION-REFERENCE.md`, directly below the `CONTACT_DOC_BASE_DIR` row add:

```markdown
| `PURCHASE_DOC_DIR_OVERRIDE` | blank | — | Where purchase document attachments are stored. Blank = the folder Access `T_Directory` lists as "Purchase Doc Attachements" (`...\Documnts\Purchase`, keep the spelling); files are `<document ID> - <file name>` in that one folder, as Access saves them. Set only for tests and the scratch Hub. |
| `VENDOR_DOC_DIR_OVERRIDE` | blank | — | Where purchase PDFs are filed. Blank = the folder `T_Directory` lists as "Vendor Documents" (`Z:\Database\Vendor`), as `<vendor>\<type folder>\<yyyymmdd> - <number> - <job>.pdf`. Set only for tests and the scratch Hub. |
```

- [ ] **Step 2: Regenerate the API reference**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe tools\gen_api_reference.py` then `..\.venv\Scripts\python.exe tools\gen_api_reference.py --check`
Expected: the second command reports no drift; the reference now lists the `/api/dashboard/purchasing` routes.

- [ ] **Step 3: CHANGELOG**

In `CHANGELOG.md`, under `## [Unreleased]`, directly below the `### Parts module (not yet released)` block add:

```markdown
### Purchasing module (not yet released)

#### Added
- **Purchasing page.** List of every purchase document (quote requests, purchase orders and the six vendor document types) with type chips, filters, sort and CSV / Excel / PDF export; goods-received records from the inventory app are hidden unless asked for and are read-only. Card with header, part lines (part picker fills unit and price), live total, attachments, Close / Reopen, guarded delete and a printable PDF filed as `<Vendor Documents>\<vendor>\<type folder>\<yyyymmdd> - <number> - <job>.pdf`. PO and QR numbers are generated (`PO<yy>NNNN`, never below Access's own counter) and checked for duplicates. Reads and writes `T_PurchasingDocs`, `T_PurchaseDocDetails` and `T_PurchaseDocAttachments`; the line set is saved in one Access transaction. No database change. New settings `PURCHASE_DOC_DIR_OVERRIDE` and `VENDOR_DOC_DIR_OVERRIDE` (tests and scratch only).
```

- [ ] **Step 4: ROADMAP**

In `docs/ROADMAP.md`, row R-38, replace `**Status: Parts v1 is built (not yet released); Purchasing and Invoice remain.**` with `**Status: Parts v1 and Purchasing v1 are built (not yet released); Invoice remains.**`

- [ ] **Step 5: Full suites, sequentially**

Run (from `access-hub/`): `..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
Then (from `deploy\installer`): `..\..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
Then (from `Timesheet`): `..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`
Expected: all pass; the Hub suite gains 82 tests. Do not run suites in parallel (they share the dev test databases).

- [ ] **Step 6: Report**

Report the file list and the test totals to the owner. Do not commit, do not build a module, do not touch `Z:`.

---

## Self-review (spec coverage)

| Spec | Task |
|---|---|
| 1 scope (list, card, lines, auto number, attachments, PDF to vendor folder) | 2, 4, 5, 6, 7, 8, 9 |
| 2 tables, receiving rows hidden, vendor-owned numbers, odd `PartStatus` | 1 (`is_receiving`), 2 (status blanked on a changed line), 4 (`received` filter), 9 |
| 3.1 required fields | 1 (`REQUIRED`, `check_required`), 2, 9 (field errors) |
| 3.2 numbering + RefPO | 1 (`next_doc_number`, `apply_ref_po`), 2 (`next_number`, `_check_number`, mirror union), 3 (real numbers), 7, 9 |
| 3.3 total = Σ unit price × qty, `Ext_Price` stored | 1 (`doc_total`, `ext_price`), 2 (written only for changed or new lines), 4 (`read_totals`), 6, 9 |
| 3.4 filing rule | 1 (`pdf_path`), 5 (`vendor_dir`), 7 (`/pdf`), 9 |
| 3.5 status Open/Close, by/date pairs stored | 1, 9 (Close / Reopen, People fields in Parties) |
| 4 architecture, keep-newer / grace / tombstone, refresh after parts | 2, 4, 7 |
| 5 API table | 7, 8 |
| 6 UI, unsaved guard, conflict, duplicate prompt, mobile | 9 |
| 7.1 number race | 2 (mirror union + final check), 7 (409 + force) |
| 7.2 line transaction | 2, 3 (rollback on real ACE with autocommit connections) |
| 7.3 receiving rows never edited | 1, 2 (`ReadOnlyDoc`), 3, 7, 9 |
| 7.4 / 7.5 PDF look, no printer | 6 (fields only), 9 (opens in the browser) |
| 7.6 lists from the Access queries | 2 (`LOOKUPS`, `JOBS_SQL`), 3 (real lists), 4 |
| 8 testing | every task; 3 is the scratch-copy integration; 9 step 12 is the browser check |

Type consistency: header keys come from `purchasing_rules.KEYS` plus `id date_created date_modified created_by modified_by`; `with_names` adds `doc_type doc_code vendor job billing shipping received`; the mirror stores the whole row and adds `line_count total`; routes add `lines attachments_count read_only`; the script reads exactly these names. `save_lines(doc_id, lines, *, expected_modified)` returns `(header, lines)` and the route answers `{doc, lines}`. Both backends expose `read_doc numbers insert_doc update_doc delete_doc references list_lines save_lines(doc_id, deletes, updates, inserts, user) count_files list_files get_file add_file remove_file`.
