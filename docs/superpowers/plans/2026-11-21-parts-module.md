# Parts Module (v1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An owner-only **Parts** page on the Hub dashboard (part list, part card with add/edit/discontinue/delete and documents, and the price list), reading and writing `T_Parts` in Access.

**Architecture:** Same shape as the Contacts module. Access is the record; a refreshed SQLite copy (`part_cards`) serves search; every write goes straight to Access through a gateway (`parts_access.py`) and the saved row is read back and put in the mirror. Pure rules live in `parts_rules.py`. Finishes are read-only from `DnM DB.accdb` into a `finishes` cache. The phone app's `parts` table and `GET /api/parts` are untouched.

**Tech Stack:** Python 3.10, FastAPI, pyodbc (Access ODBC), SQLite (mirror), pytest, vanilla JS (ES5 style, no build step).

**Spec:** `docs/superpowers/specs/2026-11-21-parts-module-design.md` (read it first; the plan implements it).

## Global Constraints

- Repo root `D:\project\CHICAGO BIFOLD WEB`; Hub code in `access-hub/` (flat modules and flat `test_*.py` files); run tests from `access-hub/` with `..\.venv\Scripts\python.exe -m pytest <file> -q -p no:cacheprovider`.
- **Never write to `Z:` or any real database.** Tests use `MemoryBackend`, temp folders and temp SQLite only. The one integration test works on a *copy* of a scratch database (`D:\HubDev\e2e\DBMS_be.e2e.accdb`) made inside the test.
- Owner rule: all data comes from Access; no Hub-only lists or stores.
- Never name the Access attachment columns `PartPicture` or `Documents` in an `INSERT`/`UPDATE` (reading `PartPicture` is fine).
- Lookup columns `PartType_ID`, `Vendor_ID`, `Manufacturer_ID`, `PriceUOM_ID` hold a 4-byte little-endian integer as Short Text: **read with `decode_lookup`, write plain integers**.
- Every column name in SQL is wrapped in `[ ]` (names such as `LeadTime(Days)` and `Thermal Performance`).
- Audit user string is `Hub (owner)`. `Discontinued` is the text `Yes` or `No`.
- Do not add attribution lines to commit messages. Commit only when the owner asks; the executing agent leaves changes uncommitted and reports the file list.
- Packaged copies under `deploy/installer/module-src/resources/` must equal the sources (an existing test enforces it).
- No placeholders, no `TODO` left in code.

## File Structure

| File | Responsibility |
|---|---|
| Create `access-hub/parts_rules.py` | Fields, validation, lookup decoder, number generator, price rule, duplicate finder. Pure. |
| Create `access-hub/parts_access.py` | Access gateway: row decode, readers, `AccessBackend`, `MemoryBackend`, service functions, documents rows. |
| Create `access-hub/part_documents.py` | Part documents folder and path safety (reuses `contact_documents`). |
| Modify `access-hub/config.py` | Add `DNM_DB_PATH`. |
| Modify `access-hub/mirror/store.py` | Tables `part_cards`, `finishes`; list/search/upsert/replace/remove/count functions. |
| Modify `access-hub/mirror/refresh.py` | `refresh_finishes`, `refresh_part_cards`; register both in `refresh_all`. |
| Create `access-hub/part_routes.py` | REST under `/api/dashboard/parts`. |
| Modify `access-hub/main.py` | Include the router. |
| Modify `access-hub/templates/_hubnav.html`, `templates/dashboard.html` | Nav entry and the Parts section markup. |
| Create `access-hub/static/parts.js` | The Parts page script. |
| Modify `access-hub/static/hub.css` | Parts page styles. |
| Tests | `test_parts_rules.py`, `test_parts_access.py`, `test_parts_access_db.py`, `test_parts_mirror.py`, `test_parts_refresh.py`, `test_part_documents.py`, `test_parts_routes.py`, `test_parts_page.py` |
| Docs | `docs/api/API-REFERENCE.md` (regenerate), `docs/operations/CONFIGURATION-REFERENCE.md`, `CHANGELOG.md`, `docs/ROADMAP.md` |

---

### Task 1: `parts_rules.py` (pure rules)

**Files:**
- Create: `access-hub/parts_rules.py`
- Test: `access-hub/test_parts_rules.py`

**Interfaces:**
- Produces: `FIELDS`, `KEYS`, `COLUMN_OF`, `LOOKUP_KEYS`, `PartError(fields)`, `decode_lookup(raw) -> int|None`, `clean(payload) -> dict`, `check_required(values) -> dict`, `next_part_number(part_type, existing, *, vendor="", vendor_part_no="", finish_code="") -> str`, `find_duplicates(cbf, rows, exclude_id=None) -> list`, `invoice_unit_price(prices) -> float|None`, `list_price(invoice_max, effective) -> float|None`, constants `PRICE_FACTOR=1.2`, `PRICE_WINDOW_DAYS=730`, `VENDOR_INVOICE_DOCTYPE_ID=7`, `TUBELITE_VENDOR="Tubelite, Inc"`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_parts_rules.py
import pytest

import parts_rules as r


@pytest.mark.parametrize("raw, want", [
    (None, None), ("", None), ("\x02\x00\x00\x00", 2), ("]\x00\x00\x00", 93), ("\x00\x00\x00\x00", None),
    ("\u2026\x00\x00\x00", 0x85), ("\x81\x00\x00\x00", 0x81), ("\xd6\x13\x00\x00", 0x13D6), (7, 7),
])
def test_decode_lookup(raw, want):
    assert r.decode_lookup(raw) == want


def test_decode_lookup_round_trips_every_byte_value():
    for n in range(1, 256):
        raw = bytes([n, 0, 0, 0]).decode("cp1252", errors="replace")
        if "\ufffd" in raw:       # byte undefined in cp1252: the driver gives U+00xx instead
            raw = bytes([n, 0, 0, 0]).decode("latin-1")
        assert r.decode_lookup(raw) == n


def test_clean_types_and_blank_to_none():
    out = r.clean({"cbf_part_no": " CBF-1101 ", "part_type_id": "4", "vendor_id": 93, "sales_price": "12.5",
                   "reorder_level": "3", "notes": "  ", "unknown": "x"})
    assert out == {"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93, "sales_price": 12.5, "reorder_level": 3, "notes": None}


def test_clean_lists_every_bad_field():
    with pytest.raises(r.PartError) as e:
        r.clean({"sales_price": "-1", "reorder_level": "x", "part_type_id": "0", "cbf_part_no": "A" * 300, "weight": "1.5"})
    assert set(e.value.fields) == {"sales_price", "reorder_level", "part_type_id", "cbf_part_no", "weight"}


def test_required_fields():
    assert r.check_required({}) == {"part_type_id": "Choose the part type", "vendor_id": "Choose the vendor",
                                    "cbf_part_no": "Enter the CBF part number"}
    assert r.check_required({"part_type_id": 4, "vendor_id": 9, "cbf_part_no": "CBF-1"}) == {}
    assert "cbf_part_no" in r.check_required({"part_type_id": 4, "vendor_id": 9, "cbf_part_no": "  "})


@pytest.mark.parametrize("ptype, existing, want", [
    ("Hardware", [], "CBF-1101"),
    ("Hardware", ["CBF-1188", "CBF-1103", "CBF-1288", "CBF-9501"], "CBF-1189"),     # 12xx is outside CBF-11??
    ("Glass", ["GLS-3043", "gls-3040"], "GLS-3044"),
    ("Extrusion", [], "EXT-2001"),
    ("Hinge", ["CGH-4077"], "CGH-4078"),
    ("Crate", [], "CRT-9101"), ("Screen", [], "SCR-9201"), ("Tools", [], "CBF-9301"), ("Miscellaneous", ["CBF-9512"], "CBF-9513"),
    ("Office Supplies", [], "CBF-9701"), ("Msc-Charges", ["CBF-9845"], "CBF-9846"),
    ("Product", [], "CBF-9951"), ("Something New", ["CBF-9960"], "CBF-9961"),
])
def test_next_part_number_by_type(ptype, existing, want):
    assert r.next_part_number(ptype, existing) == want


def test_tubelite_extrusion_uses_vendor_part_and_finish_code():
    got = r.next_part_number("Extrusion", [], vendor="Tubelite, Inc", vendor_part_no=" E0743 ", finish_code="0R")
    assert got == "E0743-0R"
    with pytest.raises(r.PartError):
        r.next_part_number("Extrusion", [], vendor="Tubelite, Inc", vendor_part_no="E0743", finish_code="")
    assert r.next_part_number("Extrusion", [], vendor="Other Co", vendor_part_no="E1", finish_code="C2") == "EXT-2001"


def test_next_part_number_needs_a_type():
    with pytest.raises(r.PartError):
        r.next_part_number("", [])


def test_find_duplicates_is_case_insensitive_and_ignores_blank_and_self():
    rows = [{"id": 1, "cbf_part_no": "CBF-1"}, {"id": 2, "cbf_part_no": "cbf-1"}, {"id": 3, "cbf_part_no": ""}]
    assert [d["id"] for d in r.find_duplicates("CBF-1", rows)] == [1, 2]
    assert [d["id"] for d in r.find_duplicates("CBF-1", rows, exclude_id=1)] == [2]
    assert r.find_duplicates("", rows) == []


def test_price_rule_matches_the_access_query():
    assert r.invoice_unit_price([10.4, 12.6, 9.0]) == 13        # MAX(ROUND(price)): 10, 13, 9
    assert r.invoice_unit_price([]) is None
    assert r.list_price(13, 5.0) == 15.6                         # 1.2 x 13
    assert r.list_price(None, 5.0) == 5.0
    assert r.list_price(None, None) is None
```

- [ ] **Step 2: Run it to verify it fails**

Run: `..\.venv\Scripts\python.exe -m pytest test_parts_rules.py -q -p no:cacheprovider` (from `access-hub/`)
Expected: FAIL (`ModuleNotFoundError: parts_rules`).

- [ ] **Step 3: Write the implementation**

```python
# access-hub/parts_rules.py
"""
Part rules that need no database: which fields exist, how input is cleaned, what is required, how a new CBF part number is made, how the
price-list purchase price is worked out, and what counts as a duplicate. Used by parts_access (writes) and part_routes (messages).
Nothing here reads or writes Access.
"""
from __future__ import annotations

import math
import re
from typing import Iterable, Optional

# (api key, Access column, kind, max length or None). kinds: text, int (>= 0), money (>= 0), lookup (positive id)
FIELDS = [
    ("cbf_part_no", "CBFPartNumber", "text", 255), ("vendor_part_no", "VendorPartNumber", "text", 255),
    ("manufacturer_part_no", "ManufacturerPartNumber", "text", 255), ("part_description", "PartDescription", "text", 255),
    ("purpose", "Purpose", "text", 255), ("website", "Website", "text", None), ("notes", "Notes", "text", None),
    ("part_type_id", "PartType_ID", "lookup", None), ("vendor_id", "Vendor_ID", "lookup", None),
    ("manufacturer_id", "Manufacturer_ID", "lookup", None), ("price_uom_id", "PriceUOM_ID", "lookup", None),
    ("finish_id", "Finish_ID", "int", None),
    ("list_purchase_price", "ListPurchasePrice", "money", None), ("effective_purchase_price", "EffectivePurchasePrice", "money", None),
    ("sales_price", "SalesPrice", "money", None), ("price_section", "PriceSection", "text", 255),
    ("finish_multiplier", "FinishMultiplier", "int", None), ("finish_setup_cost", "FinishSetupCost", "text", 255),
    ("makeup", "MakeUp", "text", 255), ("thermal_performance", "Thermal Performance", "text", 255),
    ("thickness", "Thickness", "int", None), ("width", "Width", "int", None), ("breadth", "Breadth", "int", None),
    ("length", "Length", "int", None), ("weight", "Weight", "int", None), ("weight_uom", "WeightUOM", "text", 255),
    ("standard_warranty", "StandardWarranty", "text", 255), ("extended_warranty", "ExtendedWarranty", "text", 255),
    ("extended_warranty_cost", "ExtendedWarrantyCost", "text", 255),
    ("lead_time_days", "LeadTime(Days)", "int", None), ("reorder_level", "ReorderLevel", "int", None),
    ("target_level", "TargetLevel", "int", None), ("quantity_per_unit", "QuantityPerUnit", "int", None),
    ("minimum_order_quantity", "MinimumOrderQuantity", "int", None),
]
KEYS = [f[0] for f in FIELDS]
COLUMN_OF = {f[0]: f[1] for f in FIELDS}
LOOKUP_KEYS = tuple(f[0] for f in FIELDS if f[2] == "lookup")
_KIND = {f[0]: f[2] for f in FIELDS}
_MAX = {f[0]: f[3] for f in FIELDS}
_INT_MAX = 2147483647

PRICE_FACTOR = 1.2                 # Access Q_PurchasePrice: 1.2 * Max(Round(Unit_Price))
PRICE_WINDOW_DAYS = 730            # ... over vendor invoices created in the last two years
VENDOR_INVOICE_DOCTYPE_ID = 7      # T_PurchaseDocType 'Vendor Invoice'
TUBELITE_VENDOR = "Tubelite, Inc"


class PartError(Exception):
    """Input that cannot be saved. `fields` maps an api key to a message shown next to that field."""

    def __init__(self, fields: dict):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


def decode_lookup(raw) -> Optional[int]:
    """An Access lookup column the ODBC driver returns as 4 raw bytes in a text value ('\\x02\\x00\\x00\\x00' is 2). None for empty or 0."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, int):
        return raw or None
    s = str(raw)
    try:
        b = s.encode("cp1252")
    except UnicodeEncodeError:
        b = s.encode("latin-1", "replace")
    if not b:
        return None
    n = int.from_bytes(b[:4].ljust(4, b"\x00"), "little")
    return n or None


def clean(payload: dict) -> dict:
    """Known fields only; strings stripped and blank -> None; numbers typed. Raises PartError listing every bad field."""
    out, errors = {}, {}
    for key in KEYS:
        if key not in payload:
            continue
        v = payload[key]
        if isinstance(v, str):
            v = v.strip() or None
        kind = _KIND[key]
        if v is None:
            out[key] = None
            continue
        if kind in ("int", "lookup"):
            if isinstance(v, bool) or (isinstance(v, float) and not float(v).is_integer()):
                errors[key] = "Must be a whole number"
                continue
            try:
                n = int(str(v).strip()) if not isinstance(v, (int, float)) else int(v)
            except (TypeError, ValueError):
                errors[key] = "Must be a whole number"
                continue
            if n < (1 if kind == "lookup" else 0) or n > _INT_MAX:
                errors[key] = "Choose a value" if kind == "lookup" else "Cannot be negative"
                continue
            out[key] = n
            continue
        if kind == "money":
            try:
                n = float(v)
            except (TypeError, ValueError):
                errors[key] = "Must be a number"
                continue
            if not math.isfinite(n):
                errors[key] = "Must be a number"
            elif n < 0:
                errors[key] = "Cannot be negative"
            else:
                out[key] = n
            continue
        v = str(v)
        if _MAX[key] and len(v) > _MAX[key]:
            errors[key] = f"Too long (at most {_MAX[key]} characters)"
            continue
        out[key] = v
    if errors:
        raise PartError(errors)
    return out


def check_required(values: dict) -> dict:
    """What is missing: part type, vendor and CBF part number are required on every save."""
    missing = {}
    if not values.get("part_type_id"):
        missing["part_type_id"] = "Choose the part type"
    if not values.get("vendor_id"):
        missing["vendor_id"] = "Choose the vendor"
    if not (values.get("cbf_part_no") or "").strip():
        missing["cbf_part_no"] = "Enter the CBF part number"
    return missing


# part type -> (template, start). The ?s are digits; the 4 characters before them are the prefix (Access Cmd_NewPartNum).
NUMBER_TEMPLATES = {
    "Hardware": ("CBF-11??", 1100), "Extrusion": ("EXT-2???", 2000), "Glass": ("GLS-3???", 3500), "Hinge": ("CGH-4???", 4500),
    "Crate": ("CRT-91??", 9100), "Screen": ("SCR-92??", 9200), "Tools": ("CBF-93??", 9300), "Miscellaneous": ("CBF-95??", 9500),
    "Office Supplies": ("CBF-97??", 9700), "Msc-Charges": ("CBF-98??", 9800),
}
DEFAULT_TEMPLATE = ("CBF-99??", 9950)      # Product and any other type


def _norm(s) -> str:
    return " ".join(str(s or "").lower().split())


def next_part_number(part_type: str, existing: Iterable[str], *, vendor: str = "", vendor_part_no: str = "",
                     finish_code: str = "") -> str:
    """The next CBF part number for a type, as Access's 'generate' button makes it: the highest number already used inside the type's
    range, else the start, plus one. A Tubelite extrusion is '<vendor part no>-<finish code>' instead. Existing numbers that do not
    follow the pattern are ignored (never an error)."""
    if not (part_type or "").strip():
        raise PartError({"part_type_id": "Choose the part type first"})
    if part_type == "Extrusion" and _norm(vendor) == _norm(TUBELITE_VENDOR):
        if not (vendor_part_no or "").strip() or not (finish_code or "").strip():
            raise PartError({"vendor_part_no": "Enter the vendor part number and the finish first"})
        return f"{vendor_part_no.strip()}-{finish_code.strip()}"
    template, start = NUMBER_TEMPLATES.get(part_type, DEFAULT_TEMPLATE)
    prefix, mask = template[:4], template[4:]
    rx = re.compile(re.escape(prefix) + re.escape(mask.rstrip("?")) + r"\d{%d}$" % mask.count("?"), re.I)
    found = [int(m.group(0)[4:]) for m in (rx.search(n or "") for n in existing) if m]
    return f"{prefix}{(max(found) if found else start) + 1}"


def find_duplicates(cbf: Optional[str], rows: Iterable[dict], exclude_id: Optional[int] = None) -> list:
    """Rows (api-shaped dicts with id and cbf_part_no) that already use this part number, ignoring case; blank never matches."""
    want = _norm(cbf)
    if not want:
        return []
    return [r for r in rows if _norm(r.get("cbf_part_no")) == want and (exclude_id is None or int(r["id"]) != int(exclude_id))]


def invoice_unit_price(prices: Iterable[float]) -> Optional[float]:
    """Max(Round(Unit_Price)) over vendor-invoice lines (VBA Round: to the nearest whole number, halves to even). None when no lines."""
    rounded = [round(float(p)) for p in prices if p is not None]
    return float(max(rounded)) if rounded else None


def list_price(invoice_max: Optional[float], effective: Optional[float]) -> Optional[float]:
    """The price list's purchase price: 1.2 x the invoice figure when there is one, else the part's effective purchase price."""
    if invoice_max is None:
        return effective
    return round(PRICE_FACTOR * invoice_max, 2)
```

- [ ] **Step 4: Run it to verify it passes**

Run: `..\.venv\Scripts\python.exe -m pytest test_parts_rules.py -q -p no:cacheprovider`
Expected: all pass. If a decoder round-trip case fails for a byte that cp1252 cannot encode, make the fallback in `decode_lookup` handle it (the test documents the intent).

---

### Task 2: `parts_access.py` gateway, in-memory backend and service

**Files:**
- Create: `access-hub/parts_access.py`
- Test: `access-hub/test_parts_access.py`

**Interfaces:**
- Consumes: Task 1 (`parts_rules`); `contacts_access.NotFound`, `ConflictError`, `ReferencedError`, `SavedNotReread`; `email_access.EmailConfigUnavailable`.
- Produces: `USER`, `DuplicateNumber(matches)`, `row_from_access(tuple) -> dict`, `SELECT_COLUMNS`, `read_all_rows(cur)`, `invoice_prices(cur, today=None)`, `read_finishes(path)`, `MemoryBackend`, `AccessBackend(conn_factory=None)`, `set_backend(b)`, service functions `create_part(payload, *, force=False, backend=None)`, `update_part(pid, payload, *, expected_modified, force=False, backend=None)`, `discontinue(pid, *, backend=None)`, `restore(pid, *, backend=None)`, `list_references(pid, *, backend=None)`, `delete_part(pid, *, backend=None)`, `numbers(*, backend=None) -> list[dict]`, `generate_number(part_type_id, *, part_type_name, vendor_name="", vendor_part_no="", finish_code="", backend=None) -> str`, `require_part(pid, *, backend=None) -> dict`, document service `list_documents(cbf)`, `count_documents(cbf)`, `get_document(cbf, doc_id)`, `add_document(cbf, name, path)`, `remove_document(cbf, doc_id)`.
- Row shape (api keys): `id` plus every key in `parts_rules.KEYS` (lookups already decoded to int|None), plus `discontinued` (bool), `part_picture` (str|None), `date_created`, `date_modified` (ISO strings), `created_by`, `modified_by`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_parts_access.py
import pytest

import parts_access as pa
import parts_rules as rules


@pytest.fixture()
def mem():
    m = pa.MemoryBackend()
    pa.set_backend(m)
    yield m
    pa.set_backend(None)


def _new(**kw):
    base = {"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93, "part_description": "Lever handle"}
    base.update(kw)
    return pa.create_part(base)


def test_create_stamps_audit_and_defaults(mem):
    row = _new()
    assert row["id"] == 1 and row["discontinued"] is False
    assert row["created_by"] == "Hub (owner)" == row["modified_by"] and row["date_created"] == row["date_modified"]
    assert row["part_type_id"] == 4 and row["vendor_id"] == 93


def test_create_requires_type_vendor_and_number(mem):
    with pytest.raises(rules.PartError) as e:
        pa.create_part({"part_description": "x"})
    assert set(e.value.fields) == {"part_type_id", "vendor_id", "cbf_part_no"}


def test_duplicate_number_needs_force(mem):
    _new()
    with pytest.raises(pa.DuplicateNumber) as e:
        _new(part_description="again", cbf_part_no="cbf-1101")
    assert [m["id"] for m in e.value.matches] == [1]
    assert pa.create_part({"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93}, force=True)["id"] == 2


def test_update_changes_only_what_was_sent_and_checks_the_stamp(mem):
    row = _new()
    out = pa.update_part(1, {"sales_price": "12.5", "part_description": "Lever handle"}, expected_modified=row["date_modified"])
    assert out["sales_price"] == 12.5 and out["date_modified"] != row["date_modified"]
    with pytest.raises(pa.ConflictError):
        pa.update_part(1, {"sales_price": 9}, expected_modified=row["date_modified"])      # stale stamp


def test_update_unchanged_payload_returns_current_row(mem):
    row = _new()
    assert pa.update_part(1, {"cbf_part_no": "CBF-1101"}, expected_modified=row["date_modified"]) == row


def test_renaming_into_a_duplicate_is_refused_and_moves_document_rows(mem):
    a, b = _new(), _new(cbf_part_no="CBF-1102")
    pa.add_document("CBF-1102", "spec.pdf", r"Z:\x\CBF-1102\spec.pdf")
    with pytest.raises(pa.DuplicateNumber):
        pa.update_part(2, {"cbf_part_no": "CBF-1101"}, expected_modified=b["date_modified"])
    pa.update_part(2, {"cbf_part_no": "CBF-1199"}, expected_modified=b["date_modified"])
    assert pa.list_documents("CBF-1102") == [] and [d["name"] for d in pa.list_documents("CBF-1199")] == ["spec.pdf"]


def test_discontinue_and_restore(mem):
    _new()
    assert pa.discontinue(1)["discontinued"] is True
    assert pa.restore(1)["discontinued"] is False


def test_missing_part_is_not_found(mem):
    with pytest.raises(pa.NotFound):
        pa.discontinue(99)


def test_delete_is_refused_when_anything_uses_the_part(mem):
    _new()
    mem.refs[1] = [{"where": "T_PurchaseDocDetails.Part_ID", "count": 3}]
    with pytest.raises(pa.ReferencedError) as e:
        pa.delete_part(1)
    assert e.value.refs[0]["count"] == 3
    mem.refs.clear()
    pa.add_document("CBF-1101", "a.pdf", "p")
    with pytest.raises(pa.ReferencedError):
        pa.delete_part(1)                       # a document counts too
    pa.remove_document("CBF-1101", 1)
    pa.delete_part(1)
    assert mem.rows == {}


def test_delete_fails_safe_when_the_check_cannot_finish(mem):
    _new()
    mem.refs_fail = True
    with pytest.raises(pa.ReferencedError):
        pa.delete_part(1)
    assert 1 in mem.rows


def test_generate_number_uses_existing_numbers_and_the_tubelite_rule(mem):
    _new(cbf_part_no="CBF-1188")
    assert pa.generate_number(4, part_type_name="Hardware") == "CBF-1189"
    assert pa.generate_number(2, part_type_name="Extrusion", vendor_name="Tubelite, Inc", vendor_part_no="E1", finish_code="C2") == "E1-C2"


def test_access_down_is_reported(mem):
    mem.down = True
    with pytest.raises(pa.EmailConfigUnavailable):
        _new()
```

- [ ] **Step 2: Run it to verify it fails** (`ModuleNotFoundError: parts_access`)

- [ ] **Step 3: Write the implementation**

```python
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
    cur.execute(SELECT_SQL + " ORDER BY ID")
    return [row_from_access(r) for r in cur.fetchall()]


def invoice_prices(cur, today: Optional[date] = None) -> dict:
    """{part id: Max(Round(Unit_Price))} over vendor-invoice lines of the last PRICE_WINDOW_DAYS days."""
    today = today or date.today()
    cur.execute(
        "SELECT d.Part_ID, d.Unit_Price FROM T_PurchaseDocDetails AS d INNER JOIN T_PurchasingDocs AS p ON p.ID = d.PurchDoc_ID "
        "WHERE p.DocType_ID = ? AND p.Created_Date >= ? AND p.Created_Date <= ?",
        (rules.VENDOR_INVOICE_DOCTYPE_ID, datetime.combine(today - timedelta(days=rules.PRICE_WINDOW_DAYS), datetime.min.time()),
         datetime.combine(today, datetime.max.time().replace(microsecond=0))))
    by: dict = {}
    for pid, price in cur.fetchall():
        if pid is not None and price is not None:
            by.setdefault(int(pid), []).append(float(price))
    return {pid: rules.invoice_unit_price(v) for pid, v in by.items()}


FINISH_SQL = ("SELECT ID, FINISH, COLOR, DESCRIPTION, MULTIPLIER, WARRANTY, STD_WARRANTY, EXTENDED_WARRANTY, TUBELITE_SETUP_COST "
              "FROM Tbl_Metal_Finish ORDER BY ID")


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
        r = cur.execute(SELECT_SQL + " WHERE ID = ?", (int(pid),)).fetchone()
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
            cur.execute("SELECT ID, CBFPartNumber FROM T_Parts WHERE CBFPartNumber IS NOT NULL")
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
            r = cur.execute("SELECT MAX(ID) FROM T_Parts WHERE CreatedBy = ? AND DateCreated = ?", (user, now)).fetchone()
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
            cur.execute(f"UPDATE T_Parts SET {', '.join(sets)} WHERE ID = ?", (*values.values(), _now(), user, int(pid)))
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
            cur.execute("UPDATE T_Parts SET Discontinued = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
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
            conn.cursor().execute("DELETE FROM T_Parts WHERE ID = ?", (int(pid),))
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
                n = cur.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (int(pid),)).fetchone()[0]
                if n:
                    refs.append({"where": f"{table}.{col}", "count": int(n)})
            return refs
        finally:
            conn.close()

    # documents
    def count_documents(self, cbf):
        conn = self._conn()
        try:
            return int(conn.cursor().execute(f"SELECT COUNT(*) FROM {DOCS_TABLE} WHERE CBFPartNumber = ?", (cbf,)).fetchone()[0])
        finally:
            conn.close()

    @staticmethod
    def _doc(r) -> dict:
        return {"id": int(r[0]), "part_no": (r[1] or "").strip(), "name": (r[2] or "").strip(), "path": (r[3] or "").strip()}

    def list_documents(self, cbf):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT ID, CBFPartNumber, FileName, FilePath FROM {DOCS_TABLE} WHERE CBFPartNumber = ? ORDER BY ID", (cbf,))
            return [self._doc(r) for r in cur.fetchall()]
        finally:
            conn.close()

    def get_document(self, cbf, doc_id):
        conn = self._conn()
        try:
            r = conn.cursor().execute(f"SELECT ID, CBFPartNumber, FileName, FilePath FROM {DOCS_TABLE} WHERE ID = ? AND CBFPartNumber = ?",
                                      (int(doc_id), cbf)).fetchone()
            return self._doc(r) if r else None
        finally:
            conn.close()

    def add_document(self, cbf, name, path):
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(f"INSERT INTO {DOCS_TABLE} (CBFPartNumber, FileName, FilePath) VALUES (?, ?, ?)", (cbf, name, path))
            conn.commit()
            r = cur.execute(f"SELECT ID, CBFPartNumber, FileName, FilePath FROM {DOCS_TABLE} WHERE ID = "
                            f"(SELECT MAX(ID) FROM {DOCS_TABLE} WHERE CBFPartNumber = ? AND FilePath = ?)", (cbf, path)).fetchone()
            if r is None:
                raise SavedNotReread(path)
            return self._doc(r)
        finally:
            conn.close()

    def remove_document(self, cbf, doc_id):
        conn = self._conn()
        try:
            conn.cursor().execute(f"DELETE FROM {DOCS_TABLE} WHERE ID = ? AND CBFPartNumber = ?", (int(doc_id), cbf))
            conn.commit()
        finally:
            conn.close()

    def rename_documents(self, old, new):
        conn = self._conn()
        try:
            conn.cursor().execute(f"UPDATE {DOCS_TABLE} SET CBFPartNumber = ? WHERE CBFPartNumber = ?", (new, old))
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


def numbers(*, backend: Any = None) -> list:
    return _be(backend).numbers()


def create_part(payload: dict, *, force: bool = False, backend: Any = None) -> dict:
    be = _be(backend)
    values = rules.clean(payload)
    missing = rules.check_required(values)
    if missing:
        raise PartError(missing)
    if not force:
        dupes = rules.find_duplicates(values.get("cbf_part_no"), be.numbers())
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
        dupes = rules.find_duplicates(new_no, be.numbers(), exclude_id=int(pid))
        if dupes:
            raise DuplicateNumber(dupes)
    row = be.update(pid, values, USER)
    if new_no and new_no != current.get("cbf_part_no") and current.get("cbf_part_no"):
        be.rename_documents(current["cbf_part_no"], new_no)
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
    existing = [n["cbf_part_no"] for n in _be(backend).numbers()]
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
```

- [ ] **Step 4: Run it to verify it passes**

Run: `..\.venv\Scripts\python.exe -m pytest test_parts_access.py test_parts_rules.py -q -p no:cacheprovider`
Expected: all pass.

---

### Task 3: `AccessBackend` against a scratch copy (integration)

**Files:**
- Test: `access-hub/test_parts_access_db.py`
- Modify (only if a defect shows): `access-hub/parts_access.py`

**Interfaces:**
- Consumes: Task 2 `AccessBackend(conn_factory)`, `read_all_rows`, `invoice_prices`, `numbers`.

- [ ] **Step 1: Write the test.** It copies the scratch database into a temp folder, never touches any other file, and is skipped when the scratch database is absent.

```python
# access-hub/test_parts_access_db.py
"""AccessBackend against a COPY of the scratch Access database (never the live share). Skipped when the scratch file is not there."""
import shutil
from pathlib import Path

import pytest

import parts_access as pa

SCRATCH = Path(r"D:\HubDev\e2e\DBMS_be.e2e.accdb")
pytestmark = pytest.mark.skipif(not SCRATCH.is_file(), reason="scratch Access database not available")


@pytest.fixture()
def be(tmp_path):
    import pyodbc
    copy = tmp_path / "scratch.accdb"
    shutil.copy2(SCRATCH, copy)

    def factory():
        return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={copy};")
    return pa.AccessBackend(conn_factory=factory)


def test_read_all_decodes_the_lookup_columns(be):
    conn = be._conn()
    try:
        rows = pa.read_all_rows(conn.cursor())
    finally:
        conn.close()
    assert len(rows) > 1000
    typed = [r for r in rows if r["part_type_id"]]
    assert typed and all(isinstance(r["part_type_id"], int) and 1 <= r["part_type_id"] <= 11 for r in typed)
    assert any(r["vendor_id"] and r["vendor_id"] > 1 for r in rows)


def test_insert_update_discontinue_delete_round_trip(be):
    row = pa.create_part({"cbf_part_no": "ZZ-PLAN-1", "part_type_id": 4, "vendor_id": 93, "part_description": "plan test",
                          "sales_price": "9.5", "lead_time_days": 3, "thermal_performance": "x"}, backend=be)
    assert row["part_type_id"] == 4 and row["vendor_id"] == 93 and row["sales_price"] == 9.5 and row["lead_time_days"] == 3
    out = pa.update_part(row["id"], {"part_description": "changed", "part_type_id": 2}, expected_modified=row["date_modified"], backend=be)
    assert out["part_description"] == "changed" and out["part_type_id"] == 2
    assert pa.discontinue(row["id"], backend=be)["discontinued"] is True
    assert pa.restore(row["id"], backend=be)["discontinued"] is False
    assert pa.list_references(row["id"], backend=be) == []
    pa.delete_part(row["id"], backend=be)
    assert be.read_row(row["id"]) is None


def test_duplicate_numbers_are_found_in_access(be):
    first = pa.create_part({"cbf_part_no": "ZZ-PLAN-2", "part_type_id": 4, "vendor_id": 93}, backend=be)
    with pytest.raises(pa.DuplicateNumber):
        pa.create_part({"cbf_part_no": "zz-plan-2", "part_type_id": 4, "vendor_id": 93}, backend=be)
    pa.delete_part(first["id"], backend=be)


def test_documents_rows_round_trip(be):
    pa.add_document("ZZ-PLAN-3", "a.pdf", r"C:\x\ZZ-PLAN-3\a.pdf", backend=be)
    (d,) = pa.list_documents("ZZ-PLAN-3", backend=be)
    assert d["name"] == "a.pdf" and pa.count_documents("ZZ-PLAN-3", backend=be) == 1
    be.rename_documents("ZZ-PLAN-3", "ZZ-PLAN-4")
    assert pa.get_document("ZZ-PLAN-4", d["id"], backend=be)["path"].endswith("a.pdf")
    pa.remove_document("ZZ-PLAN-4", d["id"], backend=be)
    assert pa.list_documents("ZZ-PLAN-4", backend=be) == []


def test_invoice_prices_follow_the_access_rule(be):
    conn = be._conn()
    try:
        prices = pa.invoice_prices(conn.cursor())
    finally:
        conn.close()
    assert all(isinstance(k, int) and v == int(v) for k, v in prices.items())


def test_numbers_lists_every_part(be):
    assert len(be.numbers()) > 1000
```

- [ ] **Step 2: Run it.** `..\.venv\Scripts\python.exe -m pytest test_parts_access_db.py -q -p no:cacheprovider`
  Expected: pass (about a minute; it copies a ~150 MB file). If an ODBC statement fails (for example the `INSERT` of `thermal_performance`, or a parameter type), fix `AccessBackend` in `parts_access.py` (quote the column, pass `int`/`float`/`datetime`) and re-run; the scratch test is the source of truth for the SQL.

---

### Task 4: Mirror store: `part_cards` and `finishes`

**Files:**
- Modify: `access-hub/mirror/store.py` (constants near the top, `__init__`, `_init_schema`, and a new section after `contact_filters`)
- Test: `access-hub/test_parts_mirror.py`

**Interfaces:**
- Produces (methods on `MirrorStore`): `replace_part_cards(rows, now=None) -> int`, `upsert_part_card(row)`, `remove_part_card(pid, now=None)`, `get_part_card(pid) -> dict|None`, `list_part_cards(q="", part_type_id=None, vendor_id=None, finish_id=None, cbf="", vendor_part="", description="", discontinued="no", sort="cbf", desc=False, page=1, page_size=50) -> {"items", "total"}`, `part_type_counts(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued) -> [{"part_type_id","part_type","count"}]`, `replace_finishes(rows) -> int`, `get_finishes() -> list[dict]`.
- Row shape in (from the refresh and the routes): api keys of `parts_rules.KEYS` + `id`, `discontinued` (bool), `part_picture`, `date_created`, `date_modified`, `created_by`, `modified_by` + resolved names `part_type`, `vendor`, `manufacturer`, `finish`, `finish_code`, `price_uom` + `purchase_price` (float|None) + `has_image` (bool). Rows out carry the same keys, `discontinued` and `has_image` as bool, plus `duplicate_number` (bool, computed).

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_parts_mirror.py
from datetime import datetime, timedelta

import pytest

from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _row(pid, cbf, **kw):
    r = {"id": pid, "cbf_part_no": cbf, "part_type_id": 4, "part_type": "Hardware", "vendor_id": 93, "vendor": "Acme",
         "finish_id": 2, "finish": "Clear", "finish_code": "C2", "part_description": "Lever handle", "vendor_part_no": "V-1",
         "discontinued": False, "has_image": False, "purchase_price": None, "sales_price": 5.0,
         "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}
    r.update(kw)
    return r


def test_replace_and_get_round_trip_with_types(st):
    assert st.replace_part_cards([_row(1, "CBF-1101", width=12, sales_price=5.5, discontinued=True, has_image=True)]) == 1
    got = st.get_part_card(1)
    assert got["cbf_part_no"] == "CBF-1101" and got["width"] == 12 and got["sales_price"] == 5.5
    assert got["discontinued"] is True and got["has_image"] is True and got["duplicate_number"] is False


def test_list_filters_search_sort_and_paging(st):
    st.replace_part_cards([_row(1, "CBF-1101"), _row(2, "GLS-3001", part_type_id=3, part_type="Glass", part_description="Clear glass 1/4"),
                           _row(3, "CBF-1102", discontinued=True), _row(4, "EXT-2001", vendor_id=7, vendor="Zed", vendor_part_no="E9")])
    assert [r["cbf_part_no"] for r in st.list_part_cards()["items"]] == ["CBF-1101", "EXT-2001", "GLS-3001"]      # discontinued hidden
    assert st.list_part_cards(discontinued="all")["total"] == 4 and st.list_part_cards(discontinued="yes")["total"] == 1
    assert [r["id"] for r in st.list_part_cards(part_type_id=3)["items"]] == [2]
    assert [r["id"] for r in st.list_part_cards(vendor_id=7)["items"]] == [4]
    assert [r["id"] for r in st.list_part_cards(q="clear glass")["items"]] == [2]        # every word, any order
    assert [r["id"] for r in st.list_part_cards(vendor_part="e9")["items"]] == [4]
    assert [r["id"] for r in st.list_part_cards(cbf="gls")["items"]] == [2]
    assert [r["id"] for r in st.list_part_cards(description="handle", sort="cbf", desc=True)["items"]] == [1]
    res = st.list_part_cards(page=2, page_size=2)
    assert res["total"] == 3 and len(res["items"]) == 1


def test_counts_per_type_follow_the_filters(st):
    st.replace_part_cards([_row(1, "A"), _row(2, "B"), _row(3, "C", part_type_id=3, part_type="Glass"), _row(4, "D", discontinued=True)])
    assert st.part_type_counts() == [{"part_type_id": 4, "part_type": "Hardware", "count": 2},
                                     {"part_type_id": 3, "part_type": "Glass", "count": 1}]


def test_duplicate_number_flag_ignores_case_and_blank(st):
    st.replace_part_cards([_row(1, "CBF-1"), _row(2, "cbf-1"), _row(3, ""), _row(4, "")])
    flags = {r["id"]: r["duplicate_number"] for r in st.list_part_cards(discontinued="all")["items"]}
    assert flags == {1: True, 2: True, 3: False, 4: False}


def test_replace_keeps_a_fresh_local_save_and_a_fresh_local_create(st):
    now = datetime(2026, 11, 21, 10, 0, 0)
    st.replace_part_cards([_row(1, "CBF-1")])
    st.upsert_part_card(_row(1, "CBF-1", part_description="edited", date_modified=(now - timedelta(seconds=10)).isoformat()))
    st.upsert_part_card(_row(2, "CBF-2", date_created=(now - timedelta(seconds=5)).isoformat(),
                             date_modified=(now - timedelta(seconds=5)).isoformat()))
    st.replace_part_cards([_row(1, "CBF-1", date_modified="2026-01-01T00:00:00")], now=now)      # Access still shows the old row
    assert st.get_part_card(1)["part_description"] == "edited" and st.get_part_card(2) is not None


def test_replace_drops_old_rows_and_honours_the_delete_tombstone(st):
    now = datetime(2026, 11, 21, 10, 0, 0)
    st.replace_part_cards([_row(1, "A"), _row(2, "B")])
    st.remove_part_card(2, now=now)
    st.replace_part_cards([_row(1, "A"), _row(2, "B")], now=now + timedelta(seconds=20))          # Access lag: still lists 2
    assert st.get_part_card(2) is None
    st.replace_part_cards([_row(1, "A")], now=now + timedelta(seconds=200))
    assert [r["id"] for r in st.list_part_cards(discontinued="all")["items"]] == [1]


def test_finishes_round_trip(st):
    assert st.replace_finishes([{"id": 2, "code": "C2", "color": "CLASS II CLEAR", "description": "C2 - CLASS II CLEAR",
                                 "multiplier": 1.0}]) == 1
    assert st.get_finishes()[0]["code"] == "C2"


def test_the_phone_apps_parts_table_is_untouched(st):
    st.replace_part_cards([_row(1, "CBF-1")])
    assert st.get_parts() == []
```

- [ ] **Step 2: Run to verify it fails** (`AttributeError: replace_part_cards`).

- [ ] **Step 3: Implement.** In `mirror/store.py`:

(a) Module constants (next to `_CONTACT_COLUMNS` etc.):

```python
_PART_TEXT = ("cbf_part_no", "vendor_part_no", "manufacturer_part_no", "part_type", "vendor", "manufacturer", "finish", "finish_code",
              "part_description", "purpose", "price_uom", "price_section", "finish_setup_cost", "makeup", "thermal_performance",
              "weight_uom", "standard_warranty", "extended_warranty", "extended_warranty_cost", "notes", "website", "part_picture",
              "date_created", "date_modified", "created_by", "modified_by")
_PART_INT = ("part_type_id", "vendor_id", "manufacturer_id", "price_uom_id", "finish_id", "finish_multiplier", "thickness", "width",
             "breadth", "length", "weight", "lead_time_days", "reorder_level", "target_level", "quantity_per_unit",
             "minimum_order_quantity", "discontinued", "has_image")
_PART_REAL = ("list_purchase_price", "effective_purchase_price", "sales_price", "purchase_price")
_PART_COLUMNS = ("id",) + _PART_TEXT + _PART_INT + _PART_REAL
_PART_SEARCH = ("cbf_part_no", "vendor_part_no", "manufacturer_part_no", "part_type", "vendor", "finish", "finish_code", "part_description")
_PART_SORTS = {"cbf": "cbf_part_no COLLATE NOCASE", "type": "part_type COLLATE NOCASE", "vendor": "vendor COLLATE NOCASE",
               "vendor_part": "vendor_part_no COLLATE NOCASE", "finish": "finish COLLATE NOCASE",
               "description": "part_description COLLATE NOCASE", "purchase": "purchase_price", "sales": "sales_price"}
```

(b) In `__init__` next to `self._contact_tombstones`: `self._part_tombstones: dict = {}`.

(c) In `_init_schema`, after the contacts block:

```python
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS part_cards (id INTEGER PRIMARY KEY, "
                + ", ".join(f"{c} TEXT DEFAULT ''" for c in _PART_TEXT)
                + ", " + ", ".join(f"{c} INTEGER" for c in _PART_INT)
                + ", " + ", ".join(f"{c} REAL" for c in _PART_REAL)
                + ", search_text TEXT DEFAULT '')")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_part_cards_cbf ON part_cards(cbf_part_no COLLATE NOCASE)")
            self._conn.execute("CREATE TABLE IF NOT EXISTS finishes (id INTEGER PRIMARY KEY, code TEXT, color TEXT, description TEXT, "
                               "multiplier REAL, warranty TEXT, std_warranty TEXT, extended_warranty REAL, tubelite_setup_cost REAL)")
```

(d) A new section (methods of `MirrorStore`) after `contact_filters`:

```python
    # ── part cards (the Parts module) ──────────────────────────────────────────────────────────────
    @staticmethod
    def _part_values(r: dict) -> dict:
        v = {"id": int(r["id"])}
        for c in _PART_TEXT:
            x = r.get(c)
            v[c] = "" if x is None else str(x)
        for c in _PART_INT:
            x = r.get(c)
            v[c] = None if x is None else (1 if x is True else 0 if x is False else int(x))
        for c in _PART_REAL:
            x = r.get(c)
            v[c] = None if x is None else float(x)
        v["search_text"] = " ".join(str(r.get(k) or "") for k in _PART_SEARCH).lower()
        return v

    def _put_part(self, r: dict) -> None:
        v = self._part_values(r)
        cols = list(v)
        self._conn.execute(f"INSERT OR REPLACE INTO part_cards ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", v)

    def replace_part_cards(self, rows: Iterable[dict], now: Optional[datetime] = None) -> int:
        """Full swap from Access, except a row the Hub saved a moment ago is kept while Access still shows the older version, a row the
        Hub created in the last 60 seconds is kept even if Access does not list it yet, and a deleted row stays hidden for 60 seconds."""
        incoming = [r for r in rows if r.get("id") is not None]
        cutoff = (now or datetime.now()) - timedelta(seconds=60)
        with self._lock, self._conn:
            self._part_tombstones = {k: t for k, t in self._part_tombstones.items() if t >= cutoff}
            incoming = [r for r in incoming if int(r["id"]) not in self._part_tombstones]
            local = {r["id"]: r["date_modified"] or "" for r in self._conn.execute("SELECT id, date_modified FROM part_cards")}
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
            for pid, created in self._conn.execute("SELECT id, date_created FROM part_cards").fetchall():
                if pid in incoming_ids or not created:
                    continue
                try:
                    if datetime.fromisoformat(str(created)) >= cutoff:
                        fresh.add(int(pid))
                except (ValueError, TypeError):
                    pass
            for pid in [p for p in local if int(p) not in incoming_ids and int(p) not in fresh]:
                self._conn.execute("DELETE FROM part_cards WHERE id = ?", (int(pid),))
            for r in incoming:
                if int(r["id"]) not in keep:
                    self._put_part(r)
        return len(incoming)

    def upsert_part_card(self, row: dict) -> None:
        with self._lock, self._conn:
            self._put_part(row)

    def remove_part_card(self, pid: int, now: Optional[datetime] = None) -> None:
        with self._lock, self._conn:
            self._part_tombstones[int(pid)] = now or datetime.now()
            self._conn.execute("DELETE FROM part_cards WHERE id = ?", (int(pid),))

    @staticmethod
    def _part_out(r) -> dict:
        d = {k: r[k] for k in _PART_COLUMNS}
        for k in ("part_picture", "notes", "website", "purpose"):
            d[k] = d[k] or None
        d["discontinued"], d["has_image"] = bool(d["discontinued"]), bool(d["has_image"])
        d["duplicate_number"] = bool(r["duplicate_number"])
        return d

    _PART_SELECT = ("SELECT p.*, (p.cbf_part_no <> '' AND (SELECT COUNT(*) FROM part_cards d "
                    "WHERE d.cbf_part_no = p.cbf_part_no COLLATE NOCASE) > 1) AS duplicate_number FROM part_cards p")

    def get_part_card(self, pid: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute(self._PART_SELECT + " WHERE p.id = ?", (int(pid),)).fetchone()
        return self._part_out(r) if r else None

    @staticmethod
    def _part_where(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued) -> tuple:
        where, args = [], []
        like = MirrorStore._like
        for word in (q or "").lower().split():
            where.append("p.search_text LIKE ? ESCAPE '\\'")
            args.append(like(word))
        for col, text in (("p.cbf_part_no", cbf), ("p.vendor_part_no", vendor_part), ("p.part_description", description)):
            for word in (text or "").lower().split():
                where.append(f"LOWER({col}) LIKE ? ESCAPE '\\'")
                args.append(like(word))
        for col, val in (("p.part_type_id", part_type_id), ("p.vendor_id", vendor_id), ("p.finish_id", finish_id)):
            if val not in (None, ""):
                where.append(f"{col} = ?")
                args.append(int(val))
        if discontinued == "no":
            where.append("p.discontinued = 0")
        elif discontinued == "yes":
            where.append("p.discontinued = 1")
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    def list_part_cards(self, q: str = "", part_type_id=None, vendor_id=None, finish_id=None, cbf: str = "", vendor_part: str = "",
                        description: str = "", discontinued: str = "no", sort: str = "cbf", desc: bool = False, page: int = 1,
                        page_size: int = 50) -> dict:
        where, args = self._part_where(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued)
        order = _PART_SORTS.get(sort, _PART_SORTS["cbf"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM part_cards p" + where, args).fetchone()[0]
            rows = self._conn.execute(f"{self._PART_SELECT}{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, p.id LIMIT ? OFFSET ?",
                                      [*args, page_size, (page - 1) * page_size]).fetchall()
        return {"items": [self._part_out(r) for r in rows], "total": total}

    def part_type_counts(self, q: str = "", part_type_id=None, vendor_id=None, finish_id=None, cbf: str = "", vendor_part: str = "",
                         description: str = "", discontinued: str = "no") -> list:
        """Parts per type for the filters (the type filter itself is ignored so the chips always show every type)."""
        where, args = self._part_where(q, None, vendor_id, finish_id, cbf, vendor_part, description, discontinued)
        with self._lock:
            rows = self._conn.execute(f"SELECT p.part_type_id AS i, p.part_type AS t, COUNT(*) AS n FROM part_cards p{where} "
                                      "GROUP BY p.part_type_id, p.part_type", args).fetchall()
        out = [{"part_type_id": r["i"], "part_type": r["t"] or "No type", "count": r["n"]} for r in rows]
        out.sort(key=lambda g: (-g["count"], g["part_type"].lower()))
        return out

    def replace_finishes(self, rows: Iterable[dict]) -> int:
        rows = [r for r in rows if r.get("id") is not None]
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM finishes")
            for r in rows:
                self._conn.execute("INSERT INTO finishes (id, code, color, description, multiplier, warranty, std_warranty, extended_warranty, "
                                   "tubelite_setup_cost) VALUES (:id, :code, :color, :description, :multiplier, :warranty, :std_warranty, "
                                   ":extended_warranty, :tubelite_setup_cost)",
                                   {k: r.get(k) for k in ("id", "code", "color", "description", "multiplier", "warranty", "std_warranty",
                                                          "extended_warranty", "tubelite_setup_cost")})
        return len(rows)

    def get_finishes(self) -> list:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM finishes ORDER BY id").fetchall()]
```

- [ ] **Step 4: Run it to verify it passes**: `..\.venv\Scripts\python.exe -m pytest test_parts_mirror.py test_mirror_store.py -q -p no:cacheprovider` (the existing mirror tests must still pass).

---

### Task 5: Refresh job and config

**Files:**
- Modify: `access-hub/config.py` (add `DNM_DB_PATH`), `access-hub/mirror/refresh.py` (two functions + registration)
- Test: `access-hub/test_parts_refresh.py`

**Interfaces:**
- Consumes: Task 2 `read_all_rows`, `invoice_prices`, `read_finishes`; Task 4 store methods.
- Produces: `refresh_finishes(store=None, reader=None) -> dict|None`, `refresh_part_cards(store=None, conn_factory=None) -> dict`. Mirror meta keys `part_lookups` (`{"types": [{"id","name"}], "vendors": [{"id","name"}], "uoms": [{"id","name"}]}`), `parts_synced_at`, `finishes_synced_at`, `finishes_error`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_parts_refresh.py
import pytest

import parts_access as pa
from mirror import refresh
from mirror.store import MirrorStore


@pytest.fixture()
def st(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


class FakeCur:
    """Answers each SQL by substring with canned rows; rows for T_Parts come in parts_access.SELECT_COLUMNS order."""

    def __init__(self, answers):
        self.answers, self._rows = answers, []

    def execute(self, sql, *params):
        for key, rows in self.answers.items():
            if key in sql:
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


def _part_row(pid, cbf, ptype="\x04\x00\x00\x00", vendor="]\x00\x00\x00", finish=2, discontinued="No", pic=""):
    cols = pa.SELECT_COLUMNS
    row = [None] * len(cols)
    for name, val in (("ID", pid), ("CBFPartNumber", cbf), ("PartType_ID", ptype), ("Vendor_ID", vendor), ("Finish_ID", finish),
                      ("Discontinued", discontinued), ("PartPicture", pic), ("PartDescription", "Handle"),
                      ("EffectivePurchasePrice", 4.0), ("DateModified", None)):
        row[cols.index(name)] = val
    return tuple(row)


def _answers():
    return {
        "FROM T_Parts": [_part_row(1, "CBF-1101"), _part_row(2, "CBF-1102", pic="x.jpg", discontinued="Yes")],
        "FROM T_PurchaseDocDetails": [(1, 10.4), (1, 12.6)],
        "FROM T_PartType": [(4, "Hardware")],
        "WHERE [Contact Type] = 'Vendor'": [(93, "Acme Supply")],
        "SELECT ID, Company FROM T_Contacts": [(93, "Acme Supply")],
        "FROM T_UOM": [(3, "EA")],
    }


def test_refresh_part_cards_decodes_names_prices_and_lookups(st):
    st.replace_finishes([{"id": 2, "code": "C2", "color": "CLASS II CLEAR", "description": "C2 - CLASS II CLEAR"}])
    out = refresh.refresh_part_cards(store=st, conn_factory=lambda: FakeConn(_answers()))
    assert out == {"part_cards": 2}
    one = st.get_part_card(1)
    assert (one["part_type"], one["vendor"], one["finish"], one["finish_code"]) == ("Hardware", "Acme Supply", "CLASS II CLEAR", "C2")
    assert one["purchase_price"] == 15.6 and one["effective_purchase_price"] == 4.0          # 1.2 x ROUND(12.6)
    two = st.get_part_card(2)
    assert two["discontinued"] is True and two["has_image"] is True and two["purchase_price"] == 4.0      # no invoice: effective price
    meta = st.get_meta("part_lookups")
    assert meta["types"] == [{"id": 4, "name": "Hardware"}] and meta["vendors"] == [{"id": 93, "name": "Acme Supply"}]
    assert st.get_meta("parts_synced_at")


def test_refresh_finishes_keeps_the_last_list_when_dnm_is_unreachable(st):
    rows = [{"id": 1, "code": "OR", "color": "MILL", "description": "OR - MILL"}]
    assert refresh.refresh_finishes(store=st, reader=lambda: rows) == {"finishes": 1}

    def boom():
        raise OSError("file is busy")
    assert refresh.refresh_finishes(store=st, reader=boom) is None
    assert len(st.get_finishes()) == 1 and "busy" in st.get_meta("finishes_error")
    refresh.refresh_finishes(store=st, reader=lambda: rows)
    assert st.get_meta("finishes_error") in (None, "")


def test_refresh_all_registers_the_new_stages():
    import inspect
    src = inspect.getsource(refresh.refresh_all)
    assert '"finishes", refresh_finishes' in src and '"part_cards", refresh_part_cards' in src
```

(The fake answers the two contacts queries by distinct substrings: `FakeCur.execute` returns the first key found in the SQL, so keep the more specific key `WHERE [Contact Type] = 'Vendor'` before the general one in the dict, as written.)

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement.**

`config.py`, next to `ACCESS_DB_PATH`:

```python
# The finish list the Access forms use is linked from a separate file; the Parts module reads it read-only.
DNM_DB_PATH: str = os.getenv("DNM_DB_PATH") or (
    os.path.join(os.path.dirname(ACCESS_DB_PATH), "DnM DB.accdb") if ACCESS_DB_PATH else r"Z:\Database\DnM DB.accdb")
```

`mirror/refresh.py` (new functions near `refresh_contacts`):

```python
def refresh_finishes(store: Optional[MirrorStore] = None, reader: Optional[Callable] = None) -> Optional[dict]:
    """Copy the finish list from DnM DB.accdb (read-only). A file that cannot be opened keeps the last good list; returns None then."""
    import parts_access
    store = store or mirror_store()
    try:
        rows = (reader or (lambda: parts_access.read_finishes(config.DNM_DB_PATH)))()
    except Exception as e:  # noqa: BLE001 - the Parts page still works from the last copy
        store.set_meta("finishes_error", str(e)[:200])
        log.info("mirror: finishes not refreshed (%s)", e)
        return None
    n = store.replace_finishes(rows)
    store.set_meta("finishes_error", "")
    store.set_meta("finishes_synced_at", datetime.now(timezone.utc).isoformat())
    return {"finishes": n}


def refresh_part_cards(store: Optional[MirrorStore] = None, conn_factory: Optional[ConnFactory] = None) -> dict:
    """Copy every part (names resolved, purchase price worked out) and the lookup lists into the mirror for the Parts screen."""
    import parts_access
    import parts_rules
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        rows = parts_access.read_all_rows(cur)
        prices = parts_access.invoice_prices(cur)
        look = {"types": [], "vendors": [], "uoms": []}
        prev = store.get_meta("part_lookups") or {}
        for key, sql in (("types", "SELECT ID, Part_Type FROM T_PartType ORDER BY Part_Type"),
                         ("vendors", "SELECT ID, Company FROM T_Contacts WHERE [Contact Type] = 'Vendor' ORDER BY Company"),
                         ("uoms", "SELECT ID, UOM FROM T_UOM ORDER BY UOM")):
            try:
                cur.execute(sql)
                look[key] = [{"id": int(r[0]), "name": (r[1] or "").strip()} for r in cur.fetchall()]
            except Exception as e:  # noqa: BLE001 - keep the last good list
                look[key] = list(prev.get(key) or [])
                log.info("mirror: part lookup %s skipped (%s)", key, e)
        names = {}
        try:
            cur.execute("SELECT ID, Company FROM T_Contacts")
            names = {int(r[0]): (r[1] or "").strip() for r in cur.fetchall()}
        except Exception as e:  # noqa: BLE001
            log.info("mirror: contact names for parts skipped (%s)", e)
    finally:
        conn.close()
    types = {t["id"]: t["name"] for t in look["types"]}
    uoms = {u["id"]: u["name"] for u in look["uoms"]}
    fin = {f["id"]: f for f in store.get_finishes()}
    stems = _scan_image_folder()
    for r in rows:
        f = fin.get(r.get("finish_id"))
        r["part_type"] = types.get(r.get("part_type_id"), "")
        r["vendor"] = names.get(r.get("vendor_id"), "")
        r["manufacturer"] = names.get(r.get("manufacturer_id"), "")
        r["price_uom"] = uoms.get(r.get("price_uom_id"), "")
        r["finish"] = (f or {}).get("color") or (f or {}).get("description") or ""
        r["finish_code"] = (f or {}).get("code") or ""
        r["purchase_price"] = parts_rules.list_price(prices.get(r["id"]), r.get("effective_purchase_price"))
        r["has_image"] = bool(r.get("part_picture")) or (stems is not None and (r.get("cbf_part_no") or "").lower() in stems)
    n = store.replace_part_cards(rows)
    store.set_meta("part_lookups", look)
    store.set_meta("parts_synced_at", datetime.now(timezone.utc).isoformat())
    return {"part_cards": n}
```

(`Callable`, `config` and `_scan_image_folder` already exist or are imported in this module; add an import if one is missing.) In `refresh_all`: add `"part_cards": None, "finishes": None` to the `result` dict and put `("finishes", refresh_finishes), ("part_cards", refresh_part_cards)` in `stages` right after `("parts", refresh_parts)` (finishes first, so names resolve).

- [ ] **Step 4: Run it to verify it passes**: `..\.venv\Scripts\python.exe -m pytest test_parts_refresh.py test_mirror_refresh.py -q -p no:cacheprovider`. Fix any existing refresh test that counts stages (update the expected stage list in that test only).

---

### Task 6: `part_documents.py`

**Files:**
- Create: `access-hub/part_documents.py`
- Test: `access-hub/test_part_documents.py`

**Interfaces:**
- Consumes: `contact_documents` helpers (`sanitize_name`, `BadName`, `is_allowed`, `media_type`, `unique_name`, `inside`, `reachable`, `MAX_BYTES`, `MAX_PATH`, `extension_of`, `ALLOWED_EXTENSIONS`).
- Produces: `base_dir() -> Path`, `folder_name(cbf) -> str`, `part_folder(cbf) -> Path|None`, plus re-exports of the helpers above.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_part_documents.py
import part_documents as pd


def test_folder_name_is_a_safe_single_folder(monkeypatch, tmp_path):
    assert pd.folder_name("CBF-1101") == "CBF-1101"
    name = pd.folder_name("E1/3:4*?")
    assert name and not any(ch in name for ch in '/\\:*?"<>|')
    assert pd.folder_name("  ") == ""
    monkeypatch.setattr(pd, "base_dir", lambda: tmp_path)
    assert pd.part_folder("CBF-1101") == tmp_path / "CBF-1101"
    assert pd.part_folder("") is None


def test_base_dir_prefers_the_environment_then_config(monkeypatch, tmp_path):
    monkeypatch.setenv("PART_DOC_DIR_OVERRIDE", str(tmp_path))
    assert pd.base_dir() == tmp_path


def test_base_dir_falls_back_to_the_configured_folder_when_t_directory_is_unreadable(monkeypatch):
    import config
    monkeypatch.delenv("PART_DOC_DIR_OVERRIDE", raising=False)

    def boom():
        raise RuntimeError("no access")
    monkeypatch.setattr(pd, "_read_directory_path", boom)
    pd._reset_cache()
    assert str(pd.base_dir()) == config.PART_DOC_BASE_DIR
    pd._reset_cache()
```

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement**

```python
# access-hub/part_documents.py
"""
Files attached to a part: where they are kept and the folder name. Reuses the contact documents helpers (allowed types, size limit, name
cleaning, the path-safety check). Where: the folder Access names in T_Directory (Purpose 'Part Doc Attachements'), read once per five
minutes; PART_DOC_DIR_OVERRIDE (tests) wins; config.PART_DOC_BASE_DIR is the fallback. A file is saved as <base>\\<CBFPartNumber>\\<name> and
T_PartDocAttachments holds the full path.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

import config
from contact_documents import (ALLOWED_EXTENSIONS, MAX_BYTES, MAX_PATH, BadName, extension_of, inside, is_allowed,  # noqa: F401
                               media_type, reachable, sanitize_name, unique_name)

logger = logging.getLogger("hub.part_documents")
DIRECTORY_PURPOSE = "Part Doc Attachements"        # sic: the spelling in the client's T_Directory
CACHE_SECONDS = 300
FAILED_CACHE_SECONDS = 30
_lock = threading.Lock()
_cache: Optional[tuple] = None


def _reset_cache() -> None:
    global _cache
    with _lock:
        _cache = None


def _read_directory_path() -> Optional[str]:
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        row = conn.cursor().execute("SELECT [Path] FROM T_Directory WHERE Purpose = ?", (DIRECTORY_PURPOSE,)).fetchone()
        path = (row[0] or "").strip() if row else ""
        return path or None
    finally:
        conn.close()


def base_dir() -> Path:
    env = (os.environ.get("PART_DOC_DIR_OVERRIDE") or "").strip()
    if env:
        return Path(env)
    global _cache
    with _lock:
        if _cache and _cache[0] > time.time():
            return _cache[1]
    try:
        found = _read_directory_path()
        path, ttl = Path(found or config.PART_DOC_BASE_DIR), CACHE_SECONDS
    except Exception as e:  # noqa: BLE001 - Access unreachable: use the configured default
        logger.warning("could not read T_Directory for part documents, using %s: %s", config.PART_DOC_BASE_DIR, e)
        path, ttl = Path(config.PART_DOC_BASE_DIR), FAILED_CACHE_SECONDS
    with _lock:
        _cache = (time.time() + ttl, path)
    return path


def folder_name(cbf: Optional[str]) -> str:
    """The CBF part number as one safe folder name ('' when there is nothing usable)."""
    try:
        return sanitize_name(cbf or "")
    except BadName:
        return ""


def part_folder(cbf: Optional[str]) -> Optional[Path]:
    name = folder_name(cbf)
    return (base_dir() / name) if name else None
```

- [ ] **Step 4: Run it to verify it passes.** If `sanitize_name("E1/3:4*?")` returns something with a separator, fix `folder_name` to drop it (the test asserts no reserved characters, not an exact value).

---

### Task 7: REST routes `part_routes.py`

**Files:**
- Create: `access-hub/part_routes.py`
- Modify: `access-hub/main.py` (two lines next to the contacts router)
- Test: `access-hub/test_parts_routes.py`

**Interfaces:**
- Consumes: Tasks 1, 2, 4, 6; `dashboard_auth.require_dashboard`; `mirror.store.mirror_store`.
- Produces (all under `/api/dashboard/parts`): `GET ""`, `GET /lookups`, `GET /next-number`, `GET /{pid}`, `POST ""`, `PUT /{pid}`, `POST /{pid}/discontinue`, `POST /{pid}/restore`, `DELETE /{pid}`, `GET /{pid}/references`, `GET /{pid}/documents`, `POST /{pid}/documents`, `GET /{pid}/documents/{doc_id}/download`, `DELETE /{pid}/documents/{doc_id}`. Error body: `{"detail": {"code", "message", ...}}` with codes `invalid` 422 (+`fields`), `duplicate_part_number` 409 (+`matches`), `conflict` 409, `referenced` 409 (+`refs`), `not_found` 404, `saved_unconfirmed` 503, `access_down` 503, `no_part_number` 422, `too_big` 413, `bad_type` 415, `folder_unreachable` 503. Body models: `PartCreate{values, force}`, `PartUpdate{values, expected_modified, force}`.
- Row JSON out = mirror row shape (Task 4) plus `documents_count` on `GET /{pid}`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_parts_routes.py
import pytest
from fastapi.testclient import TestClient

import parts_access as pa
import part_routes
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/parts"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = pa.MemoryBackend()
    pa.set_backend(mem)
    base = tmp_path / "Part"
    base.mkdir()
    monkeypatch.setenv("PART_DOC_DIR_OVERRIDE", str(base))
    monkeypatch.setattr(part_routes, "mirror_store", lambda: store)
    store.set_meta("part_lookups", {"types": [{"id": 4, "name": "Hardware"}, {"id": 2, "name": "Extrusion"}],
                                    "vendors": [{"id": 93, "name": "Acme Supply"}, {"id": 153, "name": "Tubelite, Inc"}],
                                    "uoms": [{"id": 3, "name": "EA"}]})
    store.replace_finishes([{"id": 2, "code": "C2", "color": "CLASS II CLEAR", "description": "C2 - CLASS II CLEAR"}])
    yield store, mem, base
    pa.set_backend(None)


def _make(**kw):
    values = {"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93, "part_description": "Lever handle"}
    values.update(kw)
    return client.post(BASE, json={"values": values})


def test_create_returns_the_row_with_names_and_it_is_listed(env):
    r = _make()
    assert r.status_code == 200, r.text
    row = r.json()
    assert (row["id"], row["part_type"], row["vendor"], row["created_by"]) == (1, "Hardware", "Acme Supply", "Hub (owner)")
    lst = client.get(BASE).json()
    assert lst["total"] == 1 and lst["items"][0]["cbf_part_no"] == "CBF-1101" and lst["counts"][0]["count"] == 1


def test_create_validation_and_duplicate_errors(env):
    r = client.post(BASE, json={"values": {"part_description": "x"}})
    assert r.status_code == 422 and set(r.json()["detail"]["fields"]) == {"part_type_id", "vendor_id", "cbf_part_no"}
    _make()
    r = _make()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate_part_number"
    assert client.post(BASE, json={"values": {"cbf_part_no": "CBF-1101", "part_type_id": 4, "vendor_id": 93}, "force": True}).status_code == 200


def test_edit_resolves_finish_name_and_conflicts(env):
    row = _make().json()
    r = client.put(f"{BASE}/1", json={"values": {"finish_id": 2, "sales_price": 9.5}, "expected_modified": row["date_modified"]})
    assert r.status_code == 200 and r.json()["finish"] == "CLASS II CLEAR" and r.json()["finish_code"] == "C2"
    r = client.put(f"{BASE}/1", json={"values": {"sales_price": 1}, "expected_modified": row["date_modified"]})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict"


def test_discontinue_restore_and_the_list_filter(env):
    _make()
    assert client.post(f"{BASE}/1/discontinue").json()["discontinued"] is True
    assert client.get(BASE).json()["total"] == 0 and client.get(BASE, params={"discontinued": "yes"}).json()["total"] == 1
    assert client.post(f"{BASE}/1/restore").json()["discontinued"] is False


def test_delete_guard_and_delete(env):
    store, mem, _ = env
    _make()
    mem.refs[1] = [{"where": "T_PurchaseDocDetails.Part_ID", "count": 2}]
    r = client.delete(f"{BASE}/1")
    assert r.status_code == 409 and r.json()["detail"]["refs"][0]["count"] == 2
    mem.refs.clear()
    assert client.delete(f"{BASE}/1").json() == {"deleted": 1}
    assert client.get(f"{BASE}/1").status_code == 404


def test_missing_part_is_404_and_drops_the_stale_mirror_row(env):
    store, mem, _ = env
    _make()
    mem.rows.clear()
    assert client.post(f"{BASE}/1/discontinue").status_code == 404
    assert store.get_part_card(1) is None


def test_lookups_and_next_number(env):
    lk = client.get(f"{BASE}/lookups").json()
    assert {t["name"] for t in lk["types"]} == {"Hardware", "Extrusion"}
    assert {v["name"] for v in lk["vendors"]} == {"Acme Supply", "Tubelite, Inc"} and lk["finishes"][0]["code"] == "C2"
    _make(cbf_part_no="CBF-1188")
    assert client.get(f"{BASE}/next-number", params={"part_type_id": 4}).json() == {"cbf_part_no": "CBF-1189"}
    r = client.get(f"{BASE}/next-number", params={"part_type_id": 2, "vendor_id": 153, "vendor_part": "E1", "finish_id": 2})
    assert r.json() == {"cbf_part_no": "E1-C2"}
    assert client.get(f"{BASE}/next-number", params={"part_type_id": 2, "vendor_id": 153}).status_code == 422


def test_documents_upload_list_download_delete(env):
    store, mem, base = env
    _make()
    r = client.post(f"{BASE}/1/documents", files={"file": ("spec.pdf", b"hello", "application/pdf")})
    assert r.status_code == 200, r.text
    item = r.json()
    assert item["name"] == "spec.pdf" and item["size"] == 5
    assert (base / "CBF-1101" / "spec.pdf").read_bytes() == b"hello"
    assert client.get(f"{BASE}/1/documents").json()["items"][0]["id"] == item["id"]
    dl = client.get(f"{BASE}/1/documents/{item['id']}/download")
    assert dl.status_code == 200 and dl.content == b"hello"
    assert client.get(f"{BASE}/1").json()["documents_count"] == 1
    assert client.delete(f"{BASE}/1/documents/{item['id']}").status_code == 200
    assert not (base / "CBF-1101" / "spec.pdf").exists() and client.get(f"{BASE}/1/documents").json()["items"] == []


def test_document_rules(env):
    store, mem, _ = env
    _make()
    assert client.post(f"{BASE}/1/documents", files={"file": ("bad.exe", b"MZ", "application/octet-stream")}).status_code == 415
    assert client.post(f"{BASE}/1/documents", files={"file": ("empty.pdf", b"", "application/pdf")}).status_code == 422
    _make(cbf_part_no="CBF-1102")
    mem.rows[2]["cbf_part_no"] = None
    assert client.post(f"{BASE}/2/documents", files={"file": ("a.pdf", b"x", "application/pdf")}).status_code == 422


def test_access_down_is_503(env):
    store, mem, _ = env
    mem.down = True
    r = _make()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "access_down"
```

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement**

```python
# access-hub/part_routes.py
"""
Parts API for the owner dashboard: list, search, card, add, edit, discontinue, restore, guarded delete, the number generator, lookups and
part documents. Reads come from the local mirror; every write goes straight to Access (parts_access) and the saved row is put back in the
mirror at once. Owner session only (dashboard_auth.require_dashboard).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

import dashboard_auth
import part_documents as pdoc
import parts_access as pa
import parts_rules as rules
from email_access import EmailConfigUnavailable
from mirror.store import mirror_store

logger = logging.getLogger("hub.part_routes")

router = APIRouter(prefix="/api/dashboard/parts", tags=["parts"], dependencies=[Depends(dashboard_auth.require_dashboard)])

DISC = Query("no", pattern="^(no|yes|all)$")


class PartCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    force: bool = False


class PartUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    expected_modified: Optional[str] = None
    force: bool = False


def _err(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _lookups() -> dict:
    return mirror_store().get_meta("part_lookups") or {"types": [], "vendors": [], "uoms": []}


def _enrich(row: dict) -> dict:
    """A row from Access (ids only) with the names the screens show; the purchase price stays what the last refresh worked out."""
    st, look = mirror_store(), _lookups()

    def name(key, i):
        return next((x["name"] for x in look.get(key, []) if x["id"] == i), "")
    fin = next((f for f in st.get_finishes() if f["id"] == row.get("finish_id")), None) or {}
    old = st.get_part_card(row["id"]) or {}
    out = dict(row)
    out.update(part_type=name("types", row.get("part_type_id")), vendor=name("vendors", row.get("vendor_id")),
               manufacturer=old.get("manufacturer") or "", price_uom=name("uoms", row.get("price_uom_id")),
               finish=fin.get("color") or fin.get("description") or "", finish_code=fin.get("code") or "",
               purchase_price=old.get("purchase_price") if old else rules.list_price(None, row.get("effective_purchase_price")),
               has_image=bool(row.get("part_picture")) or bool(old.get("has_image")))
    return out


def _run(fn, pid: Optional[int] = None):
    """Call a parts_access function and turn its errors into the API's error shapes."""
    try:
        return fn()
    except rules.PartError as e:
        raise _err(422, "invalid", "Fix the highlighted fields.", fields=e.fields)
    except pa.DuplicateNumber as e:
        raise _err(409, "duplicate_part_number", "Another part already uses this part number.", matches=e.matches)
    except pa.ConflictError as e:
        who = e.modified_by or "someone else"
        if e.current:
            mirror_store().upsert_part_card(_enrich(e.current))
        when = str(e.date_modified or "").replace("T", " ")
        raise _err(409, "conflict", f"This part was changed by {who} ({when}). Reload it and try again.",
                   modified_by=e.modified_by, date_modified=e.date_modified)
    except pa.ReferencedError as e:
        raise _err(409, "referenced", "This part is in use and cannot be deleted. Discontinue it instead.", refs=e.refs)
    except pa.NotFound:
        if pid is not None:
            mirror_store().remove_part_card(pid)
        raise _err(404, "not_found", "No such part.")
    except pa.SavedNotReread:
        raise _err(503, "saved_unconfirmed", "Saved in Access but could not be re-read; it will appear within a minute.")
    except EmailConfigUnavailable as e:
        raise _err(503, "access_down", f"Access is not reachable, so nothing was saved. {e}")
    except Exception as e:  # noqa: BLE001
        if type(e).__module__.split(".")[0] == "pyodbc":
            logger.warning("Access error during parts request: %s", e)
            raise _err(503, "access_down", "Access returned an error, so nothing may have been saved. Check the part and try again.")
        raise


def _filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued) -> dict:
    return dict(q=q, part_type_id=part_type_id, vendor_id=vendor_id, finish_id=finish_id, cbf=cbf, vendor_part=vendor_part,
                description=description, discontinued=discontinued)


@router.get("")
def list_parts(q: str = "", part_type_id: Optional[int] = None, vendor_id: Optional[int] = None, finish_id: Optional[int] = None,
               cbf: str = "", vendor_part: str = "", description: str = "", discontinued: str = DISC, sort: str = "cbf",
               desc: bool = False, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    st = mirror_store()
    f = _filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued)
    res = st.list_part_cards(**f, sort=sort, desc=desc, page=page, page_size=page_size)
    return {"items": res["items"], "total": res["total"], "page": page, "page_size": page_size, "counts": st.part_type_counts(**f),
            "synced_at": st.get_meta("parts_synced_at")}


@router.get("/lookups")
def lookups():
    st = mirror_store()
    look = _lookups()
    return {**look, "finishes": st.get_finishes(), "synced_at": st.get_meta("parts_synced_at"),
            "finishes_error": st.get_meta("finishes_error") or None}


@router.get("/next-number")
def next_number(part_type_id: int, vendor_id: Optional[int] = None, vendor_part: str = "", finish_id: Optional[int] = None):
    st, look = mirror_store(), _lookups()
    ptype = next((t["name"] for t in look["types"] if t["id"] == part_type_id), "")
    vendor = next((v["name"] for v in look["vendors"] if v["id"] == vendor_id), "")
    fin = next((f for f in st.get_finishes() if f["id"] == finish_id), None) or {}
    return {"cbf_part_no": _run(lambda: pa.generate_number(part_type_id, part_type_name=ptype, vendor_name=vendor,
                                                           vendor_part_no=vendor_part, finish_code=fin.get("code") or ""))}


# (the price-list endpoints from Task 8 go here, before the /{pid} routes)


@router.get("/{pid}")
def get_part(pid: int):
    row = mirror_store().get_part_card(pid)
    if row is None:
        raise _err(404, "not_found", "No such part.")
    n = _run(lambda: pa.count_documents(row["cbf_part_no"])) if row.get("cbf_part_no") else 0
    return {**row, "documents_count": n}


@router.post("")
def add_part(body: PartCreate):
    row = _enrich(_run(lambda: pa.create_part(body.values, force=body.force)))
    mirror_store().upsert_part_card(row)
    return row


@router.put("/{pid}")
def edit_part(pid: int, body: PartUpdate):
    row = _enrich(_run(lambda: pa.update_part(pid, body.values, expected_modified=body.expected_modified, force=body.force), pid))
    mirror_store().upsert_part_card(row)
    return row


@router.post("/{pid}/discontinue")
def discontinue_part(pid: int):
    row = _enrich(_run(lambda: pa.discontinue(pid), pid))
    mirror_store().upsert_part_card(row)
    return row


@router.post("/{pid}/restore")
def restore_part(pid: int):
    row = _enrich(_run(lambda: pa.restore(pid), pid))
    mirror_store().upsert_part_card(row)
    return row


@router.get("/{pid}/references")
def part_references(pid: int):
    return {"refs": _run(lambda: pa.list_references(pid), pid)}


@router.delete("/{pid}")
def delete_part(pid: int):
    _run(lambda: pa.delete_part(pid), pid)
    mirror_store().remove_part_card(pid)
    return {"deleted": pid}


# -- documents ------------------------------------------------------------------------------------------------------------

def _part_no(pid: int) -> str:
    row = _run(lambda: pa.require_part(pid), pid)
    return row.get("cbf_part_no") or ""


def _doc_item(d: dict, base: Path) -> dict:
    size = None
    real = pdoc.inside(base, d["path"]) if d.get("path") else None
    try:
        if real is not None and real.is_file():
            size = real.stat().st_size
    except OSError:
        size = None
    return {"id": d["id"], "name": d["name"], "size": size}


@router.get("/{pid}/documents")
def list_documents(pid: int):
    cbf = _part_no(pid)
    base = pdoc.base_dir()
    return {"items": [_doc_item(d, base) for d in _run(lambda: pa.list_documents(cbf))] if cbf else []}


@router.post("/{pid}/documents")
def add_document(pid: int, file: UploadFile = File(...)):
    cbf = _part_no(pid)
    folder = pdoc.part_folder(cbf)
    if folder is None:
        raise _err(422, "no_part_number", "Give the part a CBF part number before adding documents.")
    base = pdoc.base_dir()
    if not pdoc.reachable(base):
        raise _err(503, "folder_unreachable", f"The documents folder cannot be reached ({base}), so nothing was saved.")
    try:
        name = pdoc.sanitize_name(file.filename or "")
    except pdoc.BadName as e:
        raise _err(422, "invalid", str(e))
    if not pdoc.is_allowed(name):
        raise _err(415, "bad_type", "That file type is not allowed. Allowed: " + ", ".join(sorted(pdoc.ALLOWED_EXTENSIONS)) + ".")
    data = file.file.read(pdoc.MAX_BYTES + 1)
    if len(data) > pdoc.MAX_BYTES:
        raise _err(413, "too_big", "That file is larger than 25 MB.")
    if not data:
        raise _err(422, "invalid", "The file is empty.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise _err(503, "folder_unreachable", f"Could not create the part's folder, so nothing was saved. {e}")
    taken = {d["name"].lower() for d in _run(lambda: pa.list_documents(cbf))}
    name = pdoc.unique_name(folder, name, taken)
    target = folder / name
    if len(str(target)) > pdoc.MAX_PATH:
        raise _err(422, "invalid", "The folder path plus file name is too long. Use a shorter file name.")
    try:
        target.write_bytes(data)
    except OSError as e:
        raise _err(503, "folder_unreachable", f"Could not save the file. {e}")
    try:
        d = _run(lambda: pa.add_document(cbf, name, str(target)))
    except HTTPException:
        target.unlink(missing_ok=True)       # no row, no orphan file
        raise
    return _doc_item(d, base)


@router.get("/{pid}/documents/{doc_id}/download")
def download_document(pid: int, doc_id: int, inline: int = 0):
    cbf = _part_no(pid)
    d = _run(lambda: pa.get_document(cbf, doc_id))
    real = pdoc.inside(pdoc.base_dir(), d["path"])
    if real is None or not real.is_file():
        raise _err(404, "not_found", "The file is not in the documents folder any more.")
    return FileResponse(str(real), media_type=pdoc.media_type(d["name"]), filename=d["name"],
                        content_disposition_type="inline" if inline else "attachment")


@router.delete("/{pid}/documents/{doc_id}")
def delete_document(pid: int, doc_id: int):
    cbf = _part_no(pid)
    d = _run(lambda: pa.get_document(cbf, doc_id))
    _run(lambda: pa.remove_document(cbf, doc_id))
    real = pdoc.inside(pdoc.base_dir(), d["path"]) if d.get("path") else None
    if real is not None:
        real.unlink(missing_ok=True)
    return {"deleted": doc_id}
```

`main.py`: next to `from contact_routes import router as contact_router` add `from part_routes import router as part_router`, and next to `app.include_router(contact_router)` add `app.include_router(part_router)`.

- [ ] **Step 4: Run it to verify it passes**: `..\.venv\Scripts\python.exe -m pytest test_parts_routes.py -q -p no:cacheprovider`. If `next-number` for an Extrusion without a finish does not return 422, make sure the `PartError` raised inside the lambda reaches `_run` (it does).

---

### Task 8: Price list endpoints and export

**Files:**
- Modify: `access-hub/part_routes.py` (replace the marker comment `# (the price-list endpoints from Task 8 go here ...)` with the code below, so both routes are registered BEFORE `@router.get("/{pid}")`)
- Test: append to `access-hub/test_parts_routes.py`

**Interfaces:**
- Produces: `GET /price-list` (same filters and paging as the list; items `{id, part_type, vendor, cbf_part_no, vendor_part_no, finish, part_description, purchase_price, sales_price}`) and `GET /price-list/export?format=csv|xlsx|pdf` (same filters, all rows, through `export_formats.respond_export`).

- [ ] **Step 1: Write the failing test** (append to `test_parts_routes.py`)

```python
def _seed_prices(store):
    store.replace_part_cards([
        {"id": 1, "cbf_part_no": "CBF-1101", "part_type_id": 4, "part_type": "Hardware", "vendor_id": 93, "vendor": "Acme",
         "finish": "CLASS II CLEAR", "finish_code": "C2", "part_description": "Lever", "purchase_price": 15.6, "sales_price": 20.0,
         "discontinued": False, "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"},
        {"id": 2, "cbf_part_no": "GLS-3001", "part_type_id": 3, "part_type": "Glass", "vendor_id": 7, "vendor": "Zed",
         "part_description": "Glass", "purchase_price": None, "sales_price": None, "discontinued": False,
         "date_created": "2026-01-01T00:00:00", "date_modified": "2026-01-01T00:00:00"}])


def test_price_list_rows_and_filters(env):
    store, _, _ = env
    _seed_prices(store)
    res = client.get(f"{BASE}/price-list").json()
    assert res["total"] == 2
    first = res["items"][0]
    assert first["cbf_part_no"] == "CBF-1101" and first["purchase_price"] == 15.6 and first["sales_price"] == 20.0 and first["finish"] == "CLASS II CLEAR"
    assert [i["cbf_part_no"] for i in client.get(f"{BASE}/price-list", params={"part_type_id": 3}).json()["items"]] == ["GLS-3001"]


def test_price_list_export_formats(env):
    store, _, _ = env
    _seed_prices(store)
    r = client.get(f"{BASE}/price-list/export", params={"format": "csv"})
    assert r.status_code == 200 and "CBF-1101" in r.text and "15.6" in r.text and "Purchase price" in r.text
    x = client.get(f"{BASE}/price-list/export", params={"format": "xlsx"})
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert client.get(f"{BASE}/price-list/export", params={"format": "doc"}).status_code == 400
```

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement** (replace the marker comment in `part_routes.py`):

```python
PRICE_COLUMNS = [("Part type", "part_type", "text"), ("Vendor", "vendor", "text"), ("CBF part no", "cbf_part_no", "text"),
                 ("Vendor part no", "vendor_part_no", "text"), ("Finish", "finish", "text"), ("Description", "part_description", "text"),
                 ("Purchase price", "purchase_price", "money"), ("Sales price", "sales_price", "money")]


def _price_row(r: dict) -> dict:
    return {k: r.get(k) for k in ("id", "part_type", "vendor", "cbf_part_no", "vendor_part_no", "finish", "part_description",
                                  "purchase_price", "sales_price")}


@router.get("/price-list")
def price_list(q: str = "", part_type_id: Optional[int] = None, vendor_id: Optional[int] = None, finish_id: Optional[int] = None,
               cbf: str = "", vendor_part: str = "", description: str = "", discontinued: str = DISC, sort: str = "cbf",
               desc: bool = False, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    st = mirror_store()
    f = _filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued)
    res = st.list_part_cards(**f, sort=sort, desc=desc, page=page, page_size=page_size)
    return {"items": [_price_row(r) for r in res["items"]], "total": res["total"], "page": page, "page_size": page_size,
            "synced_at": st.get_meta("parts_synced_at")}


@router.get("/price-list/export")
def price_list_export(q: str = "", part_type_id: Optional[int] = None, vendor_id: Optional[int] = None, finish_id: Optional[int] = None,
                      cbf: str = "", vendor_part: str = "", description: str = "", discontinued: str = DISC, format: str = Query("csv")):
    import export_formats as ef
    fmt = (format or "csv").strip().lower()
    if fmt not in ef.FORMATS:
        raise HTTPException(status_code=400, detail=f"Unknown export format '{format}'. Use csv, xlsx or pdf.")
    st, rows, page = mirror_store(), [], 1
    f = _filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued)
    while True:
        res = st.list_part_cards(**f, page=page, page_size=1000)
        rows += [_price_row(r) for r in res["items"]]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    cols = [ef.Col(label, key, kind) for label, key, kind in PRICE_COLUMNS]
    return ef.respond_export(fmt, "Part price list", cols, rows, "part-price-list",
                             {"filters": {"Search": q, "Show": {"no": "Active", "yes": "Discontinued", "all": ""}[discontinued]}})
```

- [ ] **Step 4: Run it to verify it passes.** If the `csv` text check fails because `respond_export` formats numbers differently, assert on what it actually returns (the contacts export tests show the shape) but keep the three facts under test: filtered rows, the purchase and sales price columns, and 400 on an unknown format.

---

### Task 9: Dashboard page (nav, section, script)

**Files:**
- Modify: `access-hub/templates/_hubnav.html` (add `('parts', '/dashboard#parts', 'Parts')` after contacts and a `'parts'` icon), `access-hub/templates/dashboard.html` (a `<section data-anchor="parts" id="detail-parts">` after the contacts section and a `<script src="/static/parts.js" defer></script>` at the end of the page next to the other script includes), `access-hub/static/hub.css` (Parts styles)
- Create: `access-hub/static/parts.js`
- Test: `access-hub/test_parts_page.py`
- Packaged copies: `deploy/installer/module-src/resources/templates/dashboard.html`, `.../templates/_hubnav.html`, `.../static/hub.css`, `.../static/parts.js` (copy after editing; the existing resource-equality test must pass)

**Interfaces:**
- Consumes: the Task 7 and 8 endpoints. The script runs only on `#parts`, loads lookups once, renders the list and the card, and never sends or reads secret fields.
- Element ids (the test checks them): `detail-parts`, `pt-search`, `pt-type`, `pt-vendor`, `pt-finish`, `pt-disc`, `pt-add`, `pt-tab-list`, `pt-tab-price`, `pt-chips`, `pt-rows`, `pt-count`, `pt-prev`, `pt-next`, `pt-empty`, `pt-synced`, `pt-notice`, `pt-price-view`, `pt-price-rows`, `pt-export`, `pt-modal-bg`, `pt-modal`, `pt-dialog`.

- [ ] **Step 1: Write the failing test**

```python
# access-hub/test_parts_page.py
import re

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)
IDS = ["detail-parts", "pt-search", "pt-type", "pt-vendor", "pt-finish", "pt-disc", "pt-add", "pt-tab-list", "pt-tab-price", "pt-chips",
       "pt-rows", "pt-count", "pt-prev", "pt-next", "pt-empty", "pt-synced", "pt-notice", "pt-price-view", "pt-price-rows", "pt-export",
       "pt-modal-bg", "pt-modal", "pt-dialog"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def _js():
    r = client.get("/static/parts.js")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_parts_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert 'data-anchor="parts"' in html and "/dashboard#parts" in html and "/static/parts.js" in html


def test_every_id_the_script_reads_exists_in_the_page():
    html, js = _page(), _js()
    used = set(re.findall(r'\$\("(pt-[a-z-]+)"\)', js))
    assert used, "the script should read some pt- ids"
    for i in used:
        assert f'id="{i}"' in html, i


def test_script_never_asks_for_the_attachment_columns():
    js = _js()
    assert not re.search(r"profile_?picture|[{,]\s*[\"']?documents[\"']?\s*:|\.documents\b|\[\s*[\"']documents[\"']\s*\]", js, re.I)
    assert "PartPicture" not in js


def test_script_uses_the_documented_endpoints_only():
    js = _js()
    assert 'var API = "/api/dashboard/parts"' in js
    for frag in ("/lookups", "/next-number", "/price-list", "/documents", "/discontinue", "/restore"):
        assert frag in js, frag


def test_card_is_an_accessible_dialog_that_asks_before_discarding():
    js = _js()
    assert "aria-modal" in js and "aria-labelledby" in js and '"Escape"' in js
    assert "Discard your changes?" in js and "Keep editing" in js


def test_failed_first_load_can_be_retried():
    js = _js()
    show = js[js.index("function show()"):]
    assert ".catch(" in show and "st.loaded = false" in show.split(".catch(")[1]


def test_hub_css_styles_the_parts_page():
    css = client.get("/static/hub.css").text
    assert "#detail-parts" in css or ".pt-" in css
```

- [ ] **Step 2: Run to verify it fails.**

- [ ] **Step 3: Implement.**

(a) `_hubnav.html`: add the nav tuple `('parts',         '/dashboard#parts',           'Parts'),` after the contacts line, and an icon entry in `_icons`: `'parts': '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3.2"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M18.7 5.3l-2.1 2.1M7.4 16.6l-2.1 2.1"/></svg>',`.

(b) `dashboard.html`, directly after the contacts section's closing `</section>`:

```html
  <section class="hub-detail" data-anchor="parts" id="detail-parts" hidden>
    <div class="toolbar sticky-tools">
      <input id="pt-search" type="search" placeholder="Search part no, vendor part no, description, vendor" autocomplete="off" class="ctl" style="min-width:260px;">
      <select id="pt-type" class="ctl" aria-label="Part type"><option value="">All types</option></select>
      <select id="pt-vendor" class="ctl" aria-label="Vendor"><option value="">All vendors</option></select>
      <select id="pt-finish" class="ctl" aria-label="Finish"><option value="">All finishes</option></select>
      <select id="pt-disc" class="ctl" aria-label="Show"><option value="no">Active</option><option value="yes">Discontinued</option><option value="all">All</option></select>
      <div class="vseg" role="group" aria-label="View">
        <button type="button" id="pt-tab-list" class="active" aria-pressed="true">Parts</button>
        <button type="button" id="pt-tab-price" aria-pressed="false">Price list</button>
      </div>
      <button id="pt-add" type="button" class="btn">Add part</button>
      <button id="pt-export" type="button" class="btn" title="Download the price list as CSV, Excel or PDF" hidden>Export &#9662;</button>
      <span id="pt-synced" class="muted"></span>
    </div>
    <div id="pt-notice" class="note" role="status" hidden></div>
    <div id="pt-chips" class="pt-chips" aria-label="Parts by type"></div>
    <div class="panel" id="pt-table-view">
      <div class="dsheet-wrap"><table class="dsheet">
        <thead><tr><th class="rs">#</th><th data-sort="cbf">CBF part no</th><th data-sort="type">Type</th><th data-sort="vendor">Vendor</th>
          <th data-sort="vendor_part">Vendor part no</th><th data-sort="finish">Finish</th><th data-sort="description">Description</th></tr></thead>
        <tbody id="pt-rows"></tbody></table></div>
      <div class="empty" id="pt-empty" hidden>No parts match these filters.</div>
      <div class="pt-pager"><span id="pt-count">Showing 0 of 0</span>
        <div><button class="btn sm ghost" id="pt-prev" type="button" disabled>Previous</button>
        <button class="btn sm ghost" id="pt-next" type="button" disabled>Next</button></div></div>
    </div>
    <div class="panel" id="pt-price-view" hidden>
      <div class="dsheet-wrap"><table class="dsheet">
        <thead><tr><th class="rs">#</th><th>Type</th><th>Vendor</th><th>CBF part no</th><th>Vendor part no</th><th>Finish</th>
          <th>Description</th><th style="text-align:right">Purchase price</th><th style="text-align:right">Sales price</th></tr></thead>
        <tbody id="pt-price-rows"></tbody></table></div>
    </div>
    <div class="modal-bg" id="pt-modal-bg"><div class="modal" id="pt-modal" role="dialog" aria-modal="true" aria-labelledby="pt-title" tabindex="-1"></div></div>
    <dialog id="pt-dialog"></dialog>
  </section>
```

(c) `static/parts.js`: one IIFE, ES5 style, starting with this fixed header (copy exactly), then the functions described below:

```javascript
/* parts module */
(function () {
  var API = "/api/dashboard/parts";
  var $ = function (id) { return document.getElementById(id); };
  var st = { page: 1, size: 50, sort: "cbf", desc: false, view: "list", look: null, loaded: false, cur: null, initial: "" };
  var GROUPS = [
    ["Details", [["cbf_part_no", "CBF part no", "number"], ["part_type_id", "Type", "type"], ["vendor_id", "Vendor", "vendor"],
                 ["vendor_part_no", "Vendor part no"], ["manufacturer_part_no", "Manufacturer part no"], ["finish_id", "Finish", "finish"],
                 ["part_description", "Description"], ["purpose", "Purpose"], ["website", "Website"]]],
    ["Pricing", [["list_purchase_price", "List purchase price", "money"], ["effective_purchase_price", "Effective purchase price", "money"],
                 ["sales_price", "Sales price", "money"], ["price_uom_id", "Price unit", "uom"], ["price_section", "Price section"],
                 ["finish_multiplier", "Finish multiplier", "int"], ["finish_setup_cost", "Finish setup cost"], ["makeup", "Make-up"],
                 ["standard_warranty", "Standard warranty"], ["extended_warranty", "Extended warranty"],
                 ["extended_warranty_cost", "Extended warranty cost"]]],
    ["Size and stock", [["thickness", "Thickness", "int"], ["width", "Width", "int"], ["breadth", "Breadth", "int"], ["length", "Length", "int"],
                        ["weight", "Weight", "int"], ["weight_uom", "Weight unit"], ["thermal_performance", "Thermal performance"],
                        ["lead_time_days", "Lead time (days)", "int"], ["reorder_level", "Reorder level", "int"],
                        ["target_level", "Target level", "int"], ["minimum_order_quantity", "Minimum order quantity", "int"],
                        ["quantity_per_unit", "Quantity per unit", "int"]]]
  ];
  var NOTES = ["notes", "Notes", "area"];
```

Then, in this order, each as a small function (the implementer writes the bodies; the behaviour is fixed by the page tests above and these rules):
1. `el(tag, attrs, text)`, `api(method, url, body)` (JSON fetch returning a Promise; on a non-2xx status reject with `{status, body}`), `qs()` (the filters as a query string: `q`, `part_type_id`, `vendor_id`, `finish_id`, `discontinued`, `sort`, `desc`, `page`, `page_size`), `money(v)`, `has(v)`, `stamp(t)`, `errText(err, fallback)` (reads `body.detail.message`).
2. `loadLookups()` fills `st.look` from `GET /lookups` and the three filter selects; shows `#pt-notice` with "The finish list could not be refreshed from DnM DB; showing the last copy." when `finishes_error` is set.
3. `load()` calls `GET ?...` and renders `#pt-rows` (row number, CBF part no with a "duplicate" badge when `duplicate_number`, type, vendor, vendor part no, finish, description; discontinued rows muted), the type chips in `#pt-chips` (a click sets the type filter), `#pt-count` "Showing x-y of n", prev/next, `#pt-empty`, `#pt-synced`; a row opens the card on click or Enter; header cells with `data-sort` toggle `st.sort` and `st.desc`.
4. `loadPrice()` calls `GET /price-list?...` into `#pt-price-rows` (money formatted, blank when null); `#pt-export` opens a small menu (CSV, Excel, PDF) that navigates to `/price-list/export?format=...&` plus the same filters; `setView` shows the Export button and `#pt-price-view` only on the price tab and `#pt-table-view` only on the list tab.
5. The card: `openCard(id, opener)` (`null` = new part) fetches `GET /{id}` and calls `renderCard(c, editing, errors)`. `renderCard` builds `#pt-modal` (`role="dialog" aria-modal="true" aria-labelledby="pt-title"`) with a head (CBF part no or "New part", type chip, "Discontinued" chip), the three `GROUPS` boxes in view mode (label and value pairs, money formatted), a Notes box, a **Documents** box (drop zone and Add button, list with View / Download / Delete through `/documents`, `/documents/{id}/download` and `?inline=1`, delete confirmed through `#pt-dialog`; disabled with a note when the part has no part number), a **Picture** box (`<img src="/api/parts/{cbf}/image">` when `has_image`, else "No picture"), the audit line "Created … by … . Last changed … by …" that omits missing parts, and a foot with Edit, Discontinue or Restore, Delete permanently. In edit mode each field is an input (`type`, `vendor`, `finish`, `uom` are selects from `st.look`; `money` and `int` are numeric inputs; `area` is a textarea) with the server's field errors under the field; beside the CBF part no input a **Generate** button calls `GET /next-number` with the current type, vendor, vendor part no and finish and fills the field (it shows the 422 message otherwise).
6. Saving: `submit(c, form, force)` sends `POST ""` (new) or `PUT /{id}` with `{values, expected_modified: c.date_modified}` (changed fields only for PUT); on 409 `duplicate_part_number` it shows the dialog "Another part already uses this part number" with **Save anyway** (re-sends with `force: true`), **Open existing** and **Back**; on 409 `conflict` it shows the message and reloads the card; on 422 it re-renders the form with the `fields` errors; on success it updates the list row and returns to view mode.
7. Discontinue and Restore POST the action. Delete permanently first calls `GET /{id}/references`; if there are refs it lists them in the dialog (no delete button); otherwise it asks "Delete permanently? This cannot be undone." and sends `DELETE`.
8. Closing: Escape or a backdrop click closes; if the form differs from `st.initial` it shows "Discard your changes?" with **Keep editing** and **Discard**; focus is trapped in the card and restored to the opener.
9. `show()` runs when `location.hash === "#parts"` (listen to `hashchange` and run once at start): the first time it calls `loadLookups().then(load).catch(function (e) { st.loaded = false; /* show the error in #pt-empty */ })` so a failed first load can be retried; later calls only reload. The filters (`#pt-search` debounced 250 ms, the selects, `#pt-disc`) call `reload()`, which resets `st.page = 1`.

End the file with `/* end parts module */`.

(d) `static/hub.css`: styles for `#detail-parts .pt-chips` (a wrapping row of pill buttons with an active state), `.pt-pager` (flex, space-between, the same padding as the contacts pager), `.pt-dup` badge, `.pt-muted` rows, the card grid (reuse the generic `.modal`, `.modal-bg` classes), a `.pt-menu` for the export menu, and a rule at `max-width: 720px` that stacks the toolbar. Keep it to what the page needs.

(e) Copy `templates/dashboard.html`, `templates/_hubnav.html`, `static/hub.css` and `static/parts.js` into `deploy/installer/module-src/resources/` at the same relative paths.

- [ ] **Step 4: Run the tests.**

Run: `..\.venv\Scripts\python.exe -m pytest test_parts_page.py test_dashboard_template.py -q -p no:cacheprovider` and, from `deploy\installer`, `..\..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider -k "resource or template or module"`.
Expected: pass. Fix the script until `test_every_id_the_script_reads_exists_in_the_page` and the secret-column guard pass.

- [ ] **Step 5: Browser check on the scratch Hub** (never the live ones): start the `access-hub-contacts` preview (port 8193, scratch Access copy), sign in as the scratch owner, open `#parts`; verify the list, filters, type chips, sort, paging, the card (view, edit, generate number, save, duplicate dialog, discontinue, restore, delete guard), a document upload and delete, the price list tab and the three exports, at 1280 px and 375 px, with no console errors. Restart the preview after changing a template (the Hub reads templates once at start).

---

### Task 10: Docs, regenerated API reference, final checks

**Files:**
- Modify: `docs/operations/CONFIGURATION-REFERENCE.md` (add `DNM_DB_PATH`), `CHANGELOG.md` (an "Added" entry for the Parts module), `docs/ROADMAP.md` (R-38 note: Parts v1 built; Purchasing and Invoice remain), `docs/api/API-REFERENCE.md` (regenerate)

- [ ] **Step 1:** Regenerate the API reference: `cd access-hub && ..\.venv\Scripts\python.exe tools\gen_api_reference.py` then `..\.venv\Scripts\python.exe tools\gen_api_reference.py --check` (must report no drift).
- [ ] **Step 2:** Add to `CONFIGURATION-REFERENCE.md` a row: `DNM_DB_PATH` | `DnM DB.accdb` beside the back end | the separate Access file that holds the finish list the Parts module reads, read-only.
- [ ] **Step 3:** Add the CHANGELOG entry: Parts page (list, card, add/edit/discontinue/delete, documents, picture, price list with CSV/Excel/PDF), generated CBF part numbers per type, finishes read from DnM DB, no database change.
- [ ] **Step 4:** Run the whole Hub suite sequentially, then the packaged-resource test: `cd access-hub && ..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` (all pass; the new files add roughly 100 tests) and `cd ..\deploy\installer && ..\..\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider`.
- [ ] **Step 5:** Report the file list and test totals to the owner. Do not commit, do not build the module, do not touch `Z:`.

---

## Self-review (spec coverage)

| Spec section | Task |
|---|---|
| 2.1 required fields, 2.2 audit | 1, 2 |
| 2.3 number generator and Tubelite rule | 1 (rules), 7 (`/next-number`), 9 (Generate button) |
| 2.4 purchase price rule | 1 (`invoice_unit_price`, `list_price`), 2 (`invoice_prices`), 5 (refresh), 8 (price list) |
| 2.5 documents | 2 (rows), 6 (folder), 7 (routes), 9 (Documents box) |
| 2.6 discontinued hidden by default | 4 (`discontinued="no"`), 7, 9 |
| 3 architecture, config `DNM_DB_PATH` | 2, 4, 5, 6, 7 |
| 4 mirror tables, lookup decoding | 1, 4, 5 |
| 5 API table | 7, 8 |
| 6 write path, duplicates, DnM read-only, mirror rules | 2, 3, 4, 5, 7 |
| 7 UI | 9 |
| 8 testing | every task has its tests; Task 3 is the scratch integration; Task 9 step 5 is the browser check |
| 9 risks | decoder test (1), tombstones (4), cached finishes (5), duplicates flagged (4, 9) |
| 10 delivery/docs | 10 |

Type consistency: row keys come from `parts_rules.KEYS` plus the meta keys fixed in Task 2; the mirror (Task 4), refresh (Task 5) and routes (Task 7) use those exact names; `generate_number(part_type_id, *, part_type_name, vendor_name, vendor_part_no, finish_code)` is called with those keywords in Task 7; `AccessBackend` and `MemoryBackend` expose the same methods (`read_row`, `numbers`, `insert`, `update`, `set_discontinued`, `delete`, `references`, `count_documents`, `list_documents`, `get_document`, `add_document`, `remove_document`, `rename_documents`).
