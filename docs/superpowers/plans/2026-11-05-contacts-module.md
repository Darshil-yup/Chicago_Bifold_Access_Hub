# Contacts Module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Contacts tab on the owner dashboard that lists every `T_Contacts` row from a fast local mirror and lets the owner add, edit, deactivate, restore and (when unreferenced) delete contacts, writing straight to Access.

**Architecture:** `mirror/` keeps a `contacts` copy (no `Password`, `ProfilePicture`, `Documents`) refreshed with the other stages. `contacts_rules.py` holds pure validation; `contacts_access.py` does every Access read/write behind a swappable backend (real pyodbc / in-memory for tests); `contact_routes.py` exposes `/api/dashboard/contacts` behind `dashboard_auth.require_dashboard`; a new section in `templates/dashboard.html` is the screen.

**Tech Stack:** Python 3.10, FastAPI, pydantic, pyodbc (Access ACE driver), SQLite (mirror), pytest, vanilla JS in `dashboard.html`.

**Spec:** `docs/superpowers/specs/2026-11-05-contacts-module-design.md`

## Global Constraints

- Work only in `D:\project\CHICAGO BIFOLD WEB`; Hub code is in `access-hub/`. Run tests from `access-hub/`: `python -m pytest <file> -q`.
- Owner-only: every route depends on `dashboard_auth.require_dashboard`. `ModifiedBy`/`CreatedBy` is the literal `Hub (owner)`.
- Tests must never touch a real Access file. Route and service tests use `contacts_access.MemoryBackend`; `conftest.py` already points `ACCESS_DB_PATH` at the dev copy. Never write to the live `Z:` database.
- The mirror and every API response must never carry `Password`, `ProfilePicture` or `Documents`. The CSV export has no such columns either.
- Hard delete is refused if any reference lookup fails or finds a row (fail safe = "referenced").
- `Password` is never read or written by this module. Employee PINs stay with `employees_access.py`.
- Many files in the working tree are already modified with unrelated work. NEVER `git add -A` / `git add .`. Commit only the new files each task creates. Edits to files that were already modified (`mirror/store.py`, `mirror/refresh.py`, `main.py`, `templates/dashboard.html`, `templates/_hubnav.html`, `test_dashboard_template.py`) are left unstaged; the final task reports them to the owner. Commit messages carry no attribution lines.
- No update package, release notes or CHANGELOG entry until the owner asks.

## File Structure

| File | Responsibility |
|---|---|
| `access-hub/contacts_rules.py` (new) | Field table, cleaning, required-field rules, duplicate matching. No I/O. |
| `access-hub/contacts_access.py` (new) | Backend interface (`AccessBackend`, `MemoryBackend`), service functions, error classes. |
| `access-hub/mirror/store.py` (edit) | `contacts` table; `replace_contacts`, `upsert_contact`, `remove_contact`, `list_contacts`, `get_contact`. |
| `access-hub/mirror/refresh.py` (edit) | `refresh_contacts`, added to `refresh_all`. |
| `access-hub/contact_routes.py` (new) | HTTP API. |
| `access-hub/main.py` (edit) | Include the router. |
| `access-hub/templates/_hubnav.html`, `dashboard.html` (edit) | Nav entry, Contacts section, JS. |
| `access-hub/test_contacts_*.py`, `test_contact_routes.py` (new) | Tests per layer. |

---

### Task 1: Validation rules (pure)

**Files:**
- Create: `access-hub/contacts_rules.py`
- Test: `access-hub/test_contacts_rules.py`

**Interfaces:**
- Produces:
  - `FIELDS: list[tuple[key, access_column, kind, max_len]]`, `KEYS: list[str]`, `COLUMN_OF: dict[str,str]`
  - `class ContactError(Exception)` with `.fields: dict[str, str]`
  - `clean(payload: dict) -> dict` (strips, `''`→`None`, types; length and shape errors raise `ContactError`)
  - `check_required(values: dict, creating: bool) -> dict[str, str]`
  - `find_duplicates(candidate: dict, rows: list[dict], exclude_id: int | None = None) -> list[dict]`
  - `is_person_type(contact_type) -> bool`

- [ ] **Step 1: Write the failing tests** — create `access-hub/test_contacts_rules.py`:

```python
import pytest

import contacts_rules as r


def test_clean_strips_blanks_and_ignores_unknown_keys():
    out = r.clean({"company": "  Acme  ", "city": "", "bogus": "x", "payment_terms": "3", "credit_limit": "1500.5"})
    assert out == {"company": "Acme", "city": None, "payment_terms": 3, "credit_limit": 1500.5}


@pytest.mark.parametrize("key,value", [("company", "x" * 51), ("zip", "1" * 16), ("business_phone", "1" * 26)])
def test_clean_rejects_too_long(key, value):
    with pytest.raises(r.ContactError) as e:
        r.clean({key: value})
    assert key in e.value.fields


@pytest.mark.parametrize("bad", ["not-an-email", "a@b", "a b@c.com"])
def test_clean_rejects_bad_email(bad):
    with pytest.raises(r.ContactError) as e:
        r.clean({"email": bad})
    assert "email" in e.value.fields


@pytest.mark.parametrize("good", ["312-555-0100", "(312) 555 0100 x12", "+1 312.555.0100"])
def test_clean_accepts_mixed_phone_shapes(good):
    assert r.clean({"business_phone": good})["business_phone"] == good


def test_clean_rejects_phone_without_enough_digits():
    with pytest.raises(r.ContactError) as e:
        r.clean({"mobile_phone_1": "call me"})
    assert "mobile_phone_1" in e.value.fields


def test_clean_rejects_negative_or_non_numeric_credit_limit():
    for bad in ("-1", "abc"):
        with pytest.raises(r.ContactError):
            r.clean({"credit_limit": bad})


def test_required_company_for_business_types_and_name_for_people():
    assert r.check_required({"contact_type": "Customer-Architect"}, True) == {"company": "Enter the company name"}
    assert r.check_required({"contact_type": "Vendor", "company": "V"}, True) == {}
    assert r.check_required({"contact_type": "Employee-Designer"}, True) == {"first_name": "Enter a first or last name"}
    assert r.check_required({"contact_type": "Employee-Designer", "last_name": "Lee"}, True) == {}


def test_required_type_only_when_creating():
    assert r.check_required({"company": "A"}, True) == {"contact_type": "Choose a contact type"}
    assert r.check_required({"company": "A"}, False) == {}
    assert r.check_required({}, False) == {"company": "Enter a company or a name"}


def test_job_location_only_needs_a_company():
    assert r.check_required({"contact_type": "Job-Location", "company": "Midway Tower"}, True) == {}


ROWS = [
    {"id": 1, "company": "Acme Glazing", "contact_type": "Customer-Glazing Contractor", "email": "a@acme.com"},
    {"id": 2, "company": "Acme Glazing", "contact_type": "Vendor", "email": ""},
    {"id": 3, "company": "Other", "contact_type": "Vendor", "email": "SALES@x.com"},
]


def test_duplicates_same_company_and_type():
    d = r.find_duplicates({"company": " acme glazing ", "contact_type": "Vendor"}, ROWS)
    assert [x["id"] for x in d] == [2]


def test_duplicates_same_email_ignoring_case():
    d = r.find_duplicates({"company": "New", "contact_type": "Vendor", "email": "sales@X.com"}, ROWS)
    assert [x["id"] for x in d] == [3]


def test_duplicates_exclude_self_and_ignore_blank_email():
    assert r.find_duplicates({"company": "Acme Glazing", "contact_type": "Vendor", "email": ""}, ROWS, exclude_id=2) == []
    assert r.find_duplicates({"company": "Zed", "contact_type": "Vendor", "email": ""}, ROWS) == []
```

- [ ] **Step 2: Run to verify failure**

Run: `cd access-hub && python -m pytest test_contacts_rules.py -q`
Expected: collection error `ModuleNotFoundError: No module named 'contacts_rules'`.

- [ ] **Step 3: Write `access-hub/contacts_rules.py`:**

```python
"""
Contact rules that need no database: which fields exist, how input is cleaned, what is required for each type, and what counts as a
duplicate. Used by contacts_access (writes) and contact_routes (messages). Nothing here reads or writes Access.
"""
from __future__ import annotations

import re
from typing import Optional

# (api key, Access column, kind, max length or None)
FIELDS = [
    ("contact_type", "Contact Type", "text", 255), ("company", "Company", "text", 50),
    ("first_name", "First Name", "text", 50), ("middle_name", "Middle Name", "text", 50), ("last_name", "Last Name", "text", 50),
    ("job_title", "Job Title", "text", 50), ("cert_contractor", "Cert Contractor", "text", 255),
    ("business_phone", "Business Phone", "phone", 25), ("extension", "Extension", "text", 255),
    ("direct_phone_1", "Direct Phone-1", "phone", 25), ("direct_phone_2", "Direct Phone-2", "phone", 25),
    ("mobile_phone_1", "Mobile Phone-1", "phone", 25), ("mobile_phone_2", "Mobile Phone-2", "phone", 25),
    ("fax", "Fax Number", "phone", 25), ("email", "E-mail Address", "email", 50), ("web_page", "Web Page", "text", None),
    ("address_1", "Address-1", "text", 255), ("address_2", "Address-2", "text", 255), ("city", "City", "text", 50),
    ("state", "State", "text", 50), ("zip", "ZIP", "text", 15), ("country", "Country", "text", 50),
    ("tax_status", "Tax Status", "text", None), ("payment_terms", "Payment Terms", "int", None),
    ("credit_limit", "Credit Limit", "money", None), ("notes", "Notes", "text", None),
]
KEYS = [f[0] for f in FIELDS]
COLUMN_OF = {f[0]: f[1] for f in FIELDS}
_KIND = {f[0]: f[2] for f in FIELDS}
_MAX = {f[0]: f[3] for f in FIELDS}

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_CHARS = re.compile(r"^[0-9\s().+\-x#/]+$", re.I)


class ContactError(Exception):
    """Input that cannot be saved. `fields` maps an api key to a message the form shows next to that field."""

    def __init__(self, fields: dict):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


def is_person_type(contact_type: Optional[str]) -> bool:
    return bool(contact_type) and contact_type.strip().lower().startswith("employee")


def clean(payload: dict) -> dict:
    """Known fields only, strings stripped and blank -> None, numbers typed. Raises ContactError listing every bad field."""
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
        if kind == "int":
            try:
                out[key] = int(v)
            except (TypeError, ValueError):
                errors[key] = "Must be a whole number"
            continue
        if kind == "money":
            try:
                n = float(v)
            except (TypeError, ValueError):
                errors[key] = "Must be a number"
                continue
            if n < 0:
                errors[key] = "Cannot be negative"
                continue
            out[key] = n
            continue
        v = str(v)
        if _MAX[key] and len(v) > _MAX[key]:
            errors[key] = f"Too long (at most {_MAX[key]} characters)"
            continue
        if kind == "email" and not _EMAIL.match(v):
            errors[key] = "Enter a valid email address"
            continue
        if kind == "phone" and not (_PHONE_CHARS.match(v) and sum(c.isdigit() for c in v) >= 7):
            errors[key] = "Enter a phone number (at least 7 digits)"
            continue
        out[key] = v
    if errors:
        raise ContactError(errors)
    return out


def check_required(values: dict, creating: bool) -> dict:
    """What is missing. People need a first or last name; every other type needs a company. The type itself is only required on create."""
    ctype = (values.get("contact_type") or "").strip()
    if creating and not ctype:
        return {"contact_type": "Choose a contact type"}
    if is_person_type(ctype):
        if not ((values.get("first_name") or "").strip() or (values.get("last_name") or "").strip()):
            return {"first_name": "Enter a first or last name"}
        return {}
    if ctype and ctype.lower() != "none":
        return {} if (values.get("company") or "").strip() else {"company": "Enter the company name"}
    has_name = (values.get("first_name") or "").strip() or (values.get("last_name") or "").strip()
    return {} if ((values.get("company") or "").strip() or has_name) else {"company": "Enter a company or a name"}


def _norm(s) -> str:
    return " ".join((s or "").lower().split())


def find_duplicates(candidate: dict, rows: list, exclude_id: Optional[int] = None) -> list:
    """Rows with the same company AND type, or the same email. `rows` are api-shaped dicts (id, company, contact_type, email)."""
    company, ctype, email = _norm(candidate.get("company")), _norm(candidate.get("contact_type")), _norm(candidate.get("email"))
    hits = []
    for row in rows:
        if exclude_id is not None and row.get("id") == exclude_id:
            continue
        same_company = bool(company) and _norm(row.get("company")) == company and _norm(row.get("contact_type")) == ctype
        same_email = bool(email) and _norm(row.get("email")) == email
        if same_company or same_email:
            hits.append(row)
    return hits
```

- [ ] **Step 4: Run to verify pass**

Run: `cd access-hub && python -m pytest test_contacts_rules.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add access-hub/contacts_rules.py access-hub/test_contacts_rules.py
git commit -m "feat(contacts): validation and duplicate rules"
```

---

### Task 2: Access backend and service

**Files:**
- Create: `access-hub/contacts_access.py`
- Test: `access-hub/test_contacts_access.py`

**Interfaces:**
- Consumes: `contacts_rules` (Task 1) as named above; `email_access.EmailConfigUnavailable`; `access_bridge_test.get_connection`.
- Produces:
  - Row shape (api row): every key in `contacts_rules.KEYS` plus `id: int`, `active: bool`, `date_created`, `date_modified`, `created_by`, `modified_by` (datetimes as `YYYY-MM-DDTHH:MM:SS` strings or `None`).
  - Errors: `NotFound`, `DuplicateError(matches)`, `ConflictError(modified_by, date_modified)`, `ReferencedError(refs)`, re-export `ContactError`, `EmailConfigUnavailable`.
  - `USER = "Hub (owner)"`
  - Backend methods: `read_row(cid) -> dict | None`, `insert(values: dict, user: str) -> dict`, `update(cid, values: dict, user: str) -> dict`, `set_active(cid, active: bool, user: str) -> dict`, `delete(cid) -> None`, `references(cid) -> list[{"where": str, "count": int}]` (raises on any failure), `similar(company, email) -> list[api row]`, `zip_lookup(zip5: str) -> dict | None` (`{"city","state"}`).
  - Service functions (all take optional `backend=`): `create_contact(payload, *, force=False)`, `update_contact(cid, payload, *, expected_modified, force=False)`, `deactivate(cid)`, `restore(cid)`, `delete_contact(cid)`, `list_references(cid)`, `lookup_zip(zip5)`, and module-level `set_backend(b)`.
  - `MemoryBackend(rows=None)` with `.rows` dict, `.down` flag, `.zips` dict, `.refs` dict `{cid: [{"where","count"}]}`, `.refs_fail` bool.

- [ ] **Step 1: Write the failing tests** — create `access-hub/test_contacts_access.py`:

```python
import pytest

import contacts_access as ca
from email_access import EmailConfigUnavailable


@pytest.fixture()
def mem():
    m = ca.MemoryBackend()
    ca.set_backend(m)
    yield m
    ca.set_backend(None)


def _new(**kw):
    base = {"contact_type": "Vendor", "company": "Acme Supply"}
    base.update(kw)
    return ca.create_contact(base)


def test_create_stamps_owner_and_returns_the_saved_row(mem):
    row = _new(email="a@acme.com")
    assert row["id"] and row["active"] is True
    assert row["created_by"] == "Hub (owner)" == row["modified_by"]
    assert row["date_created"] and row["date_modified"]
    assert mem.read_row(row["id"])["company"] == "Acme Supply"


def test_create_refuses_missing_required_fields(mem):
    with pytest.raises(ca.ContactError) as e:
        ca.create_contact({"contact_type": "Vendor"})
    assert e.value.fields == {"company": "Enter the company name"}
    assert mem.rows == {}


def test_create_warns_on_duplicate_unless_forced(mem):
    first = _new()
    with pytest.raises(ca.DuplicateError) as e:
        _new()
    assert [m["id"] for m in e.value.matches] == [first["id"]]
    second = ca.create_contact({"contact_type": "Vendor", "company": "Acme Supply"}, force=True)
    assert second["id"] != first["id"]


def test_update_changes_only_sent_fields_and_restamps(mem):
    row = _new(city="Chicago")
    out = ca.update_contact(row["id"], {"city": "Joliet"}, expected_modified=row["date_modified"])
    assert out["city"] == "Joliet" and out["company"] == "Acme Supply"
    assert out["date_modified"] != row["date_modified"]


def test_update_refuses_when_someone_else_changed_it(mem):
    row = _new()
    mem.rows[row["id"]]["date_modified"] = "2030-01-01T10:00:00"
    mem.rows[row["id"]]["modified_by"] = "Brian"
    with pytest.raises(ca.ConflictError) as e:
        ca.update_contact(row["id"], {"city": "X"}, expected_modified=row["date_modified"])
    assert e.value.modified_by == "Brian"


def test_update_unknown_id_is_not_found(mem):
    with pytest.raises(ca.NotFound):
        ca.update_contact(999, {"city": "X"}, expected_modified=None)


def test_update_does_not_flag_the_contact_itself_as_duplicate(mem):
    row = _new()
    ca.update_contact(row["id"], {"company": "Acme Supply"}, expected_modified=row["date_modified"])


def test_update_that_leaves_a_business_contact_without_company_is_refused(mem):
    row = _new()
    with pytest.raises(ca.ContactError):
        ca.update_contact(row["id"], {"company": ""}, expected_modified=row["date_modified"])


def test_deactivate_and_restore(mem):
    row = _new()
    assert ca.deactivate(row["id"])["active"] is False
    assert ca.restore(row["id"])["active"] is True


def test_delete_refused_when_referenced(mem):
    row = _new()
    mem.refs[row["id"]] = [{"where": "T_Inquiry.Customer_ID", "count": 3}]
    with pytest.raises(ca.ReferencedError) as e:
        ca.delete_contact(row["id"])
    assert e.value.refs[0]["count"] == 3
    assert row["id"] in mem.rows


def test_delete_refused_when_the_reference_check_fails(mem):
    row = _new()
    mem.refs_fail = True
    with pytest.raises(ca.ReferencedError):
        ca.delete_contact(row["id"])
    assert row["id"] in mem.rows


def test_delete_refused_for_employee_contacts(mem):
    row = ca.create_contact({"contact_type": "Employee-Designer", "last_name": "Lee"})
    with pytest.raises(ca.ReferencedError):
        ca.delete_contact(row["id"])


def test_delete_unreferenced(mem):
    row = _new()
    ca.delete_contact(row["id"])
    assert row["id"] not in mem.rows


def test_access_down_surfaces_as_unavailable(mem):
    mem.down = True
    with pytest.raises(EmailConfigUnavailable):
        _new()


def test_zip_lookup(mem):
    mem.zips["60601"] = {"city": "Chicago", "state": "IL"}
    assert ca.lookup_zip("60601") == {"city": "Chicago", "state": "IL"}
    assert ca.lookup_zip("00000") is None
    assert ca.lookup_zip("abc") is None
```

- [ ] **Step 2: Run to verify failure**

Run: `cd access-hub && python -m pytest test_contacts_access.py -q`
Expected: `ModuleNotFoundError: No module named 'contacts_access'`.

- [ ] **Step 3: Write `access-hub/contacts_access.py`:**

```python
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
    ("T_PartsVendor", "Vendor_ID"),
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


class ConflictError(Exception):
    def __init__(self, modified_by: Optional[str], date_modified: Optional[str]):
        super().__init__("changed by someone else")
        self.modified_by, self.date_modified = modified_by, date_modified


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
            return self._read(cur, int(r[0]))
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
            return self._read(cur, cid)
        finally:
            conn.close()

    def set_active(self, cid: int, active: bool, user: str) -> dict:
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute("UPDATE T_Contacts SET Active = ?, DateModified = ?, ModifiedBy = ? WHERE ID = ?",
                        (bool(active), _now(), user, int(cid)))
            conn.commit()
            return self._read(cur, cid)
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


def update_contact(cid: int, payload: dict, *, expected_modified: Optional[str], force: bool = False, backend: Any = None) -> dict:
    be = _be(backend)
    current = be.read_row(cid)
    if current is None:
        raise NotFound(cid)
    if (current.get("date_modified") or None) != (expected_modified or None):
        raise ConflictError(current.get("modified_by"), current.get("date_modified"))
    values = rules.clean(payload)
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
```

- [ ] **Step 4: Run to verify pass**

Run: `cd access-hub && python -m pytest test_contacts_access.py test_contacts_rules.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add access-hub/contacts_access.py access-hub/test_contacts_access.py
git commit -m "feat(contacts): Access backend, service and in-memory test backend"
```

---

### Task 3: Mirror table and refresh

**Files:**
- Modify: `access-hub/mirror/store.py` (module constants; table in `_init_schema`; methods on `MirrorStore`)
- Modify: `access-hub/mirror/refresh.py` (add `refresh_contacts`; add the stage to `refresh_all`)
- Test: `access-hub/test_contacts_mirror.py`

**Interfaces:**
- Consumes: `contacts_rules.KEYS`, `contacts_rules.COLUMN_OF` (Task 1).
- Produces (on `MirrorStore`): `replace_contacts(rows: list[dict]) -> int` (keeps a mirror row whose `date_modified` is newer than the incoming one), `upsert_contact(row: dict) -> None`, `remove_contact(cid: int) -> None`, `get_contact(cid: int) -> dict | None`, `list_contacts(q="", contact_type="", state="", active="active", sort="company", desc=False, page=1, page_size=50) -> {"items": list[dict], "total": int}`, `contact_filters() -> {"types": list[str], "states": list[str]}`; plus `refresh.refresh_contacts(store=None, conn_factory=None) -> {"contacts": int}`. Lookups live in meta key `contacts_lookups` as `{"types": [...], "states": [{"name","abbr"}], "payment_terms": [{"id","name"}]}`; sync time in meta `contacts_synced_at`. Contact dicts carry every `contacts_rules.KEYS` key plus `id, active (bool), date_created, date_modified, created_by, modified_by`.

- [ ] **Step 1: Write the failing tests** — create `access-hub/test_contacts_mirror.py`:

```python
import pytest

import contacts_rules as rules
from mirror import refresh
from mirror.store import MirrorStore


@pytest.fixture()
def store(tmp_path):
    return MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")


def _row(i, **kw):
    base = {k: None for k in rules.KEYS}
    base.update(id=i, contact_type="Vendor", company=f"Co {i}", active=True, date_created="2026-01-01T00:00:00",
               date_modified="2026-01-01T00:00:00", created_by="x", modified_by="x")
    base.update(kw)
    return base


def test_replace_and_get_roundtrip(store):
    assert store.replace_contacts([_row(1, email="A@x.com", credit_limit=10.5), _row(2)]) == 2
    got = store.get_contact(1)
    assert got["email"] == "A@x.com" and got["credit_limit"] == 10.5 and got["active"] is True
    assert store.get_contact(99) is None


def test_mirror_has_no_secret_columns(store):
    cols = {r[1].lower() for r in store._conn.execute("PRAGMA table_info(contacts)")}
    assert not ({"password", "profilepicture", "documents", "profile_picture"} & cols)


def test_replace_drops_rows_gone_from_access(store):
    store.replace_contacts([_row(1), _row(2)])
    store.replace_contacts([_row(1)])
    assert store.get_contact(2) is None
    store.replace_contacts([])
    assert store.get_contact(1) is None


def test_replace_keeps_a_newer_local_row(store):
    store.replace_contacts([_row(1, city="Old")])
    store.upsert_contact(_row(1, city="New", date_modified="2026-11-05T09:00:00"))
    store.replace_contacts([_row(1, city="Old")])            # Access still shows the old value for a few seconds
    assert store.get_contact(1)["city"] == "New"
    store.replace_contacts([_row(1, city="Newer", date_modified="2026-11-05T09:05:00")])
    assert store.get_contact(1)["city"] == "Newer"


def test_list_filters_search_sort_and_paging(store):
    store.replace_contacts([
        _row(1, company="Acme Glazing", city="Chicago", state="IL", contact_type="Customer-Glazing Contractor", email="q@acme.com"),
        _row(2, company="Bravo", city="Joliet", state="IL", contact_type="Vendor"),
        _row(3, company="Cedar", city="Austin", state="TX", contact_type="Vendor", active=False),
        _row(4, contact_type="Employee-Designer", company=None, first_name="Pia", last_name="Lee"),
    ])
    ids = lambda r: [x["id"] for x in r["items"]]
    assert set(ids(store.list_contacts())) == {1, 2, 4}                 # inactive hidden by default
    assert store.list_contacts()["total"] == 3
    assert store.list_contacts(active="inactive")["total"] == 1
    assert store.list_contacts(active="all")["total"] == 4
    assert ids(store.list_contacts(q="acme.com")) == [1]
    assert ids(store.list_contacts(q="pia lee")) == [4]
    assert ids(store.list_contacts(contact_type="Vendor")) == [2]
    assert ids(store.list_contacts(state="TX", active="all")) == [3]
    assert ids(store.list_contacts(sort="company", desc=True, active="all"))[0] == 3
    page = store.list_contacts(active="all", page=2, page_size=2)
    assert len(page["items"]) == 2 and page["total"] == 4


def test_list_rejects_unknown_sort_column(store):
    store.replace_contacts([_row(1)])
    assert store.list_contacts(sort="password; drop table contacts")["total"] == 1


def test_filters_list_types_and_states(store):
    store.replace_contacts([_row(1, state="IL"), _row(2, state="TX", contact_type="Customer")])
    assert store.contact_filters() == {"types": ["Customer", "Vendor"], "states": ["IL", "TX"]}


def test_remove_contact(store):
    store.replace_contacts([_row(1)])
    store.remove_contact(1)
    assert store.get_contact(1) is None


class FakeCursor:
    def __init__(self, conn):
        self.conn, self.description, self._rows = conn, None, []

    def execute(self, sql, *a):
        self.conn.sql.append(sql)
        if "FROM T_Contacts" in sql:
            cols = [rules.COLUMN_OF[k] for k in rules.KEYS] + ["ID", "Active", "DateCreated", "DateModified", "CreatedBy", "ModifiedBy"]
            self.description = [(c,) for c in cols]
            row = [None] * len(cols)
            row[cols.index("ID")], row[cols.index("Active")], row[cols.index("Company")] = 7, True, "Zed"
            row[cols.index("Contact Type")] = "Vendor"
            self._rows = [tuple(row)]
        elif "T_ContactType" in sql:
            self.description, self._rows = [("Type",)], [("Vendor",), ("Customer",)]
        elif "T_USStates" in sql:
            self.description, self._rows = [("a",), ("b",)], [("Illinois", "IL")]
        elif "T_PaymentTerms" in sql:
            self.description, self._rows = [("a",), ("b",)], [(1, "Net 30")]
        return self

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self):
        self.sql = []

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        pass


def test_refresh_contacts_never_selects_secret_columns_and_stores_lookups(store):
    conn = FakeConn()
    out = refresh.refresh_contacts(store, conn_factory=lambda: conn)
    assert out["contacts"] == 1
    contacts_sql = [s for s in conn.sql if "FROM T_Contacts" in s][0]
    for secret in ("Password", "ProfilePicture", "Documents"):
        assert secret not in contacts_sql
    assert store.get_contact(7)["company"] == "Zed"
    look = store.get_meta("contacts_lookups")
    assert look["types"] == ["Vendor", "Customer"] and look["states"] == [{"name": "Illinois", "abbr": "IL"}]
    assert look["payment_terms"] == [{"id": 1, "name": "Net 30"}]
    assert store.get_meta("contacts_synced_at")
```

- [ ] **Step 2: Run to verify failure**

Run: `cd access-hub && python -m pytest test_contacts_mirror.py -q`
Expected: `AttributeError: 'MirrorStore' object has no attribute 'replace_contacts'`.

- [ ] **Step 3: Edit `access-hub/mirror/store.py`.**

3a. After the `_INQUIRY_COLUMNS` tuple, add:

```python
import contacts_rules as _contact_rules  # noqa: E402  (column list only; no I/O)

_CONTACT_COLUMNS = ("id",) + tuple(_contact_rules.KEYS) + ("active", "date_created", "date_modified", "created_by", "modified_by")
_CONTACT_SEARCH = ("company", "first_name", "middle_name", "last_name", "email", "business_phone", "direct_phone_1", "direct_phone_2",
                   "mobile_phone_1", "mobile_phone_2", "city", "contact_type")
_CONTACT_SORTS = {"company": "company COLLATE NOCASE", "name": "last_name COLLATE NOCASE, first_name COLLATE NOCASE",
                  "contact_type": "contact_type COLLATE NOCASE", "city": "city COLLATE NOCASE", "state": "state COLLATE NOCASE",
                  "date_modified": "date_modified"}
```

3b. In `_init_schema`, inside the existing `with self._lock, self._conn:` block, after the last existing `CREATE TABLE`/`ALTER` statement, add:

```python
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS contacts ("
                "id INTEGER PRIMARY KEY, "
                + ", ".join(f"{k} TEXT" for k in _contact_rules.KEYS if k not in ("payment_terms", "credit_limit"))
                + ", payment_terms INTEGER, credit_limit REAL, active INTEGER DEFAULT 1, "
                  "date_created TEXT, date_modified TEXT, created_by TEXT, modified_by TEXT, search_text TEXT DEFAULT '')")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_contacts_company ON contacts(company COLLATE NOCASE)")
```

3c. Add these methods to `MirrorStore` (anywhere after `get_meta`):

```python
    # ── contacts ────────────────────────────────────────────────
    @staticmethod
    def _contact_values(r: dict) -> dict:
        v = {c: r.get(c) for c in _CONTACT_COLUMNS}
        v["id"] = int(r["id"])
        v["active"] = 1 if r.get("active", True) else 0
        v["search_text"] = " ".join(str(r.get(k) or "") for k in _CONTACT_SEARCH).lower()
        return v

    def _put_contact(self, r: dict) -> None:
        v = self._contact_values(r)
        cols = list(v)
        self._conn.execute(f"INSERT OR REPLACE INTO contacts ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})", v)

    def replace_contacts(self, rows: Iterable[dict]) -> int:
        """Full swap from Access, except a row the Hub saved a moment ago is kept while Access still shows the older version."""
        incoming = [r for r in rows if r.get("id") is not None]
        with self._lock, self._conn:
            local = {r["id"]: r["date_modified"] or "" for r in self._conn.execute("SELECT id, date_modified FROM contacts")}
            keep = {int(r["id"]) for r in incoming if (local.get(int(r["id"])) or "") > (r.get("date_modified") or "")}
            if incoming:
                self._conn.execute("DELETE FROM contacts WHERE id NOT IN (%s)" % ",".join(str(int(r["id"])) for r in incoming))
            else:
                self._conn.execute("DELETE FROM contacts")
            for r in incoming:
                if int(r["id"]) not in keep:
                    self._put_contact(r)
        return len(incoming)

    def upsert_contact(self, row: dict) -> None:
        with self._lock, self._conn:
            self._put_contact(row)

    def remove_contact(self, cid: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM contacts WHERE id = ?", (int(cid),))

    @staticmethod
    def _contact_out(r) -> dict:
        d = {k: r[k] for k in _CONTACT_COLUMNS}
        d["active"] = bool(d["active"])
        return d

    def get_contact(self, cid: int) -> Optional[dict]:
        with self._lock:
            r = self._conn.execute("SELECT * FROM contacts WHERE id = ?", (int(cid),)).fetchone()
        return self._contact_out(r) if r else None

    @staticmethod
    def _contact_where(q: str, contact_type: str, state: str, active: str) -> tuple:
        where, args = [], []
        for word in (q or "").lower().split():
            where.append("search_text LIKE ?")
            args.append(f"%{word}%")
        if contact_type:
            where.append("contact_type = ?")
            args.append(contact_type)
        if state:
            where.append("state = ?")
            args.append(state)
        if active == "active":
            where.append("active = 1")
        elif active == "inactive":
            where.append("active = 0")
        return ((" WHERE " + " AND ".join(where)) if where else ""), args

    def list_contacts(self, q: str = "", contact_type: str = "", state: str = "", active: str = "active", sort: str = "company",
                      desc: bool = False, page: int = 1, page_size: int = 50) -> dict:
        where, args = self._contact_where(q, contact_type, state, active)
        order = _CONTACT_SORTS.get(sort, _CONTACT_SORTS["company"])
        page, page_size = max(1, int(page)), max(1, min(int(page_size), 5000))
        with self._lock:
            total = self._conn.execute("SELECT COUNT(*) FROM contacts" + where, args).fetchone()[0]
            rows = self._conn.execute(
                f"SELECT * FROM contacts{where} ORDER BY {order} {'DESC' if desc else 'ASC'}, id LIMIT ? OFFSET ?",
                [*args, page_size, (page - 1) * page_size]).fetchall()
        return {"items": [self._contact_out(r) for r in rows], "total": total}

    def contact_filters(self) -> dict:
        with self._lock:
            types = [r[0] for r in self._conn.execute(
                "SELECT DISTINCT contact_type FROM contacts WHERE contact_type IS NOT NULL ORDER BY contact_type COLLATE NOCASE")]
            states = [r[0] for r in self._conn.execute(
                "SELECT DISTINCT state FROM contacts WHERE state IS NOT NULL AND state <> '' ORDER BY state COLLATE NOCASE")]
        return {"types": types, "states": states}
```

`list_contacts` accepts `page_size` up to 5000 so the CSV export (Task 4) can take the whole filtered list.

- [ ] **Step 4: Edit `access-hub/mirror/refresh.py`.**

4a. After `ALL_CONTACTS_SQL` add:

```python
CONTACTS_SQL = (
    "SELECT ID, [Contact Type], Company, [First Name], [Middle Name], [Last Name], [Job Title], [Cert Contractor], [Business Phone], "
    "Extension, [Direct Phone-1], [Direct Phone-2], [Mobile Phone-1], [Mobile Phone-2], [Fax Number], [E-mail Address], [Web Page], "
    "[Address-1], [Address-2], City, State, ZIP, Country, [Tax Status], [Payment Terms], [Credit Limit], Notes, "
    "Active, DateCreated, DateModified, CreatedBy, ModifiedBy FROM T_Contacts"
)
CONTACT_TYPES_SQL = "SELECT [Type] FROM T_ContactType ORDER BY [Type]"
CONTACT_STATES_SQL = "SELECT [State Name], [USPS Abbreviation] FROM T_USStates ORDER BY [State Name]"
CONTACT_TERMS_SQL = "SELECT ID, [Payment Term] FROM T_PaymentTerms ORDER BY ID"
```

4b. After `refresh_jobs`, add:

```python
def refresh_contacts(
    store: Optional[MirrorStore] = None,
    conn_factory: Optional[ConnFactory] = None,
) -> dict:
    """Copy every contact (never Password, ProfilePicture or Documents) and the lookup lists into the mirror for the Contacts screen."""
    import contacts_rules
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        cur.execute(CONTACTS_SQL)
        raw = _rows_as_dicts(cur)
        look = {"types": [], "states": [], "payment_terms": []}
        for sql, add in ((CONTACT_TYPES_SQL, lambda r: look["types"].append(r[0])),
                         (CONTACT_STATES_SQL, lambda r: look["states"].append({"name": r[0], "abbr": r[1]})),
                         (CONTACT_TERMS_SQL, lambda r: look["payment_terms"].append({"id": int(r[0]), "name": r[1]}))):
            try:
                cur.execute(sql)
                for r in cur.fetchall():
                    add(r)
            except Exception as e:  # noqa: BLE001 - a missing lookup table must not stop the contacts copy
                log.info("mirror: contact lookup skipped (%s)", e)
    finally:
        conn.close()
    rows = []
    for r in raw:
        row = {k: r.get(contacts_rules.COLUMN_OF[k]) for k in contacts_rules.KEYS}
        row["id"] = int(r["ID"])
        row["active"] = bool(r["Active"]) if r.get("Active") is not None else True
        for k, col in (("date_created", "DateCreated"), ("date_modified", "DateModified")):
            v = r.get(col)
            row[k] = v.replace(microsecond=0).isoformat() if hasattr(v, "isoformat") else (str(v) if v else None)
        row["created_by"], row["modified_by"] = r.get("CreatedBy"), r.get("ModifiedBy")
        for k in contacts_rules.KEYS:
            if isinstance(row[k], str):
                row[k] = row[k].strip() or None
        rows.append(row)
    n = store.replace_contacts(rows)
    store.set_meta("contacts_lookups", look)
    store.set_meta("contacts_synced_at", datetime.now(timezone.utc).isoformat())
    return {"contacts": n}
```

4c. In `refresh_all`, add `"contacts": None,` to the `result` dict and `("contacts", refresh_contacts)` to the end of the `stages` tuple.

- [ ] **Step 5: Run to verify pass**

Run: `cd access-hub && python -m pytest test_contacts_mirror.py test_mirror_refresh.py test_mirror_store.py -q`
Expected: all pass. If an existing test asserts the exact key set of `refresh_all`'s result, add `"contacts"` to that expectation.

- [ ] **Step 6: Commit** (new test file only; `store.py`/`refresh.py` were already modified, leave them unstaged)

```bash
git add access-hub/test_contacts_mirror.py
git commit -m "test(contacts): mirror table, refresh and listing"
```

---

### Task 4: HTTP API

**Files:**
- Create: `access-hub/contact_routes.py`
- Modify: `access-hub/main.py` (import and `app.include_router(contact_router)` next to the other `include_router` calls)
- Test: `access-hub/test_contact_routes.py`

**Interfaces:**
- Consumes: `contacts_access` (Task 2), `MirrorStore` contact methods (Task 3), `dashboard_auth.require_dashboard`, `Timesheet.db.get_connection` (table `employees` has `name`, `contact_id`, `active`).
- Produces: `router` (prefix `/api/dashboard/contacts`). Each contact JSON = mirror row + `name` (`"First Last"`, may be empty). Error JSON: `{"detail": {"code": <str>, "message": <str>, ...}}` with codes `invalid` (422, `fields`), `duplicate` (409, `matches`), `conflict` (409, `modified_by`, `date_modified`), `referenced` (409, `refs`), `worker_lockout` (409, `worker`), `access_down` (503), `not_found` (404).
- `POST /{id}/deactivate` takes JSON `{"confirm_worker": bool}` (body optional).
- `PUT /{id}` takes `{"expected_modified": str|null, "force": bool, "values": {...}}`; `POST ""` takes `{"force": bool, "values": {...}}`.

- [ ] **Step 1: Write the failing tests** — create `access-hub/test_contact_routes.py`:

```python
import pytest
from fastapi.testclient import TestClient

import config
import contact_routes
import contacts_access as ca
from main import app
from mirror.store import MirrorStore

client = TestClient(app)
BASE = "/api/dashboard/contacts"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    store = MirrorStore(f"sqlite:///{tmp_path / 'm.db'}")
    mem = ca.MemoryBackend()
    ca.set_backend(mem)
    monkeypatch.setattr(contact_routes, "mirror_store", lambda: store)
    monkeypatch.setattr(contact_routes, "active_worker_for", lambda cid: None)
    yield store, mem
    ca.set_backend(None)


def _add(**v):
    body = {"values": {"contact_type": "Vendor", "company": "Acme Supply", **v}}
    return client.post(BASE, json=body)


def test_requires_dashboard_session(env, monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "pw")
    assert client.get(BASE).status_code == 401
    assert client.post(BASE, json={"values": {}}).status_code == 401


def test_create_then_list_get_and_edit_roundtrip(env):
    r = _add(email="a@acme.com", city="Chicago")
    assert r.status_code == 200, r.text
    row = r.json()
    assert row["company"] == "Acme Supply" and row["created_by"] == "Hub (owner)"
    assert client.get(BASE).json()["total"] == 1
    got = client.get(f"{BASE}/{row['id']}").json()
    assert got["email"] == "a@acme.com"
    r2 = client.put(f"{BASE}/{row['id']}", json={"expected_modified": row["date_modified"], "values": {"city": "Joliet"}})
    assert r2.status_code == 200 and r2.json()["city"] == "Joliet"
    assert client.get(f"{BASE}/{row['id']}").json()["city"] == "Joliet"     # mirror updated at once


def test_responses_never_carry_secret_fields(env):
    row = _add().json()
    for body in (row, client.get(f"{BASE}/{row['id']}").json(), client.get(BASE).json()["items"][0]):
        assert not ({"password", "Password", "profile_picture", "ProfilePicture", "documents", "Documents"} & set(body))


def test_validation_errors_are_422_with_field_messages(env):
    r = client.post(BASE, json={"values": {"contact_type": "Vendor"}})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid" and "company" in r.json()["detail"]["fields"]
    r = client.post(BASE, json={"values": {"contact_type": "Vendor", "company": "X", "email": "bad"}})
    assert r.status_code == 422 and "email" in r.json()["detail"]["fields"]


def test_duplicate_is_409_and_force_saves(env):
    _add()
    r = _add()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "duplicate" and r.json()["detail"]["matches"]
    r = client.post(BASE, json={"force": True, "values": {"contact_type": "Vendor", "company": "Acme Supply"}})
    assert r.status_code == 200


def test_edit_conflict_is_409_with_who_changed_it(env):
    store, mem = env
    row = _add().json()
    mem.rows[row["id"]].update(date_modified="2030-01-01T00:00:00", modified_by="Brian")
    r = client.put(f"{BASE}/{row['id']}", json={"expected_modified": row["date_modified"], "values": {"city": "X"}})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "conflict" and r.json()["detail"]["modified_by"] == "Brian"


def test_deactivate_hides_from_default_list_and_restore_brings_back(env):
    row = _add().json()
    assert client.post(f"{BASE}/{row['id']}/deactivate", json={}).json()["active"] is False
    assert client.get(BASE).json()["total"] == 0
    assert client.get(BASE, params={"active": "inactive"}).json()["total"] == 1
    assert client.post(f"{BASE}/{row['id']}/restore").json()["active"] is True
    assert client.get(BASE).json()["total"] == 1


def test_deactivating_an_active_timesheet_worker_needs_confirmation(env, monkeypatch):
    row = client.post(BASE, json={"values": {"contact_type": "Employee-Designer", "last_name": "Lee"}}).json()
    monkeypatch.setattr(contact_routes, "active_worker_for", lambda cid: "Pia Lee")
    r = client.post(f"{BASE}/{row['id']}/deactivate", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "worker_lockout"
    assert client.post(f"{BASE}/{row['id']}/deactivate", json={"confirm_worker": True}).status_code == 200


def test_delete_refused_when_referenced_and_allowed_when_not(env):
    store, mem = env
    row = _add().json()
    mem.refs[row["id"]] = [{"where": "T_Inquiry.Customer_ID", "count": 2}]
    r = client.delete(f"{BASE}/{row['id']}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "referenced"
    assert client.get(f"{BASE}/{row['id']}/references").json()["refs"][0]["count"] == 2
    mem.refs.clear()
    assert client.delete(f"{BASE}/{row['id']}").status_code == 200
    assert client.get(f"{BASE}/{row['id']}").status_code == 404


def test_access_down_is_503(env):
    store, mem = env
    mem.down = True
    r = _add()
    assert r.status_code == 503 and r.json()["detail"]["code"] == "access_down"


def test_unknown_id_is_404(env):
    assert client.get(f"{BASE}/12345").status_code == 404
    assert client.put(f"{BASE}/12345", json={"expected_modified": None, "values": {"city": "X"}}).status_code == 404


def test_zip_lookup_and_meta(env):
    store, mem = env
    mem.zips["60601"] = {"city": "Chicago", "state": "IL"}
    assert client.get(f"{BASE}/lookup/zip/60601").json() == {"city": "Chicago", "state": "IL"}
    assert client.get(f"{BASE}/lookup/zip/00000").json() == {"city": None, "state": None}
    store.set_meta("contacts_lookups", {"types": ["Vendor"], "states": [{"name": "Illinois", "abbr": "IL"}], "payment_terms": []})
    m = client.get(f"{BASE}/meta").json()
    assert m["types"] == ["Vendor"] and m["states"][0]["abbr"] == "IL" and "synced_at" in m


def test_csv_export_has_filtered_rows_and_no_secrets(env):
    _add(city="Chicago")
    client.post(BASE, json={"values": {"contact_type": "Vendor", "company": "=cmd|' /C calc'!A0"}})
    r = client.get(f"{BASE}/export/csv")
    assert r.status_code == 200 and "text/csv" in r.headers["content-type"]
    header = r.text.splitlines()[0].lower()
    assert "company" in header and "password" not in header
    assert "'=cmd" in r.text                              # spreadsheet formula neutralised
    only = client.get(f"{BASE}/export/csv", params={"q": "chicago"}).text
    assert "Acme Supply" in only and "cmd" not in only
```

- [ ] **Step 2: Run to verify failure**

Run: `cd access-hub && python -m pytest test_contact_routes.py -q`
Expected: `ModuleNotFoundError: No module named 'contact_routes'`.

- [ ] **Step 3: Write `access-hub/contact_routes.py`:**

```python
"""
Contacts API for the owner dashboard: list, search, add, edit, deactivate, restore, delete, ZIP lookup, CSV export.
Reads come from the local mirror; every write goes straight to Access (contacts_access) and the saved row is put back in the mirror
at once. Owner session only (dashboard_auth.require_dashboard).
"""
from __future__ import annotations

import csv
import io
import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

import contacts_access as ca
import contacts_rules as rules
import dashboard_auth
from email_access import EmailConfigUnavailable
from mirror.store import mirror_store

logger = logging.getLogger("hub.contact_routes")

router = APIRouter(
    prefix="/api/dashboard/contacts",
    tags=["contacts"],
    dependencies=[Depends(dashboard_auth.require_dashboard)],
)


class ContactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    force: bool = False


class ContactUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    expected_modified: Optional[str] = None
    force: bool = False


class DeactivateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm_worker: bool = False


def active_worker_for(contact_id: int) -> Optional[str]:
    """Name of the active timesheet worker linked to this contact, if any (deactivating would lock them out)."""
    from Timesheet import db as tdb
    conn = tdb.get_connection()
    try:
        r = conn.execute("SELECT name FROM employees WHERE contact_id = ? AND active = 1", (int(contact_id),)).fetchone()
        return r["name"] if r else None
    except Exception:  # noqa: BLE001 - the timesheet database may not exist on a bare install
        return None
    finally:
        conn.close()


def _err(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _shape(row: dict) -> dict:
    out = dict(row)
    out["name"] = " ".join(p for p in (row.get("first_name"), row.get("last_name")) if p)
    return out


def _run(fn):
    """Call a contacts_access function and turn its errors into the API's error shapes."""
    try:
        return fn()
    except rules.ContactError as e:
        raise _err(422, "invalid", "Fix the highlighted fields.", fields=e.fields)
    except ca.DuplicateError as e:
        raise _err(409, "duplicate", "A similar contact already exists.", matches=[_shape(m) for m in e.matches])
    except ca.ConflictError as e:
        who = e.modified_by or "someone else"
        raise _err(409, "conflict", f"This contact was changed by {who} ({e.date_modified}). Reload it and try again.",
                   modified_by=e.modified_by, date_modified=e.date_modified)
    except ca.ReferencedError as e:
        raise _err(409, "referenced", "This contact is in use and cannot be deleted. Deactivate it instead.", refs=e.refs)
    except ca.NotFound:
        raise _err(404, "not_found", "No such contact.")
    except EmailConfigUnavailable as e:
        raise _err(503, "access_down", f"Access is not reachable, so nothing was saved. {e}")


@router.get("")
def list_contacts(q: str = "", contact_type: str = "", state: str = "", active: str = Query("active", pattern="^(active|inactive|all)$"),
                  sort: str = "company", desc: bool = False, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    st = mirror_store()
    res = st.list_contacts(q, contact_type, state, active, sort, desc, page, page_size)
    return {"items": [_shape(r) for r in res["items"]], "total": res["total"], "page": page, "page_size": page_size,
            "synced_at": st.get_meta("contacts_synced_at")}


@router.get("/meta")
def contact_meta():
    st = mirror_store()
    look = st.get_meta("contacts_lookups") or {"types": [], "states": [], "payment_terms": []}
    return {**look, "synced_at": st.get_meta("contacts_synced_at"), "filters": st.contact_filters()}


@router.get("/lookup/zip/{zip5}")
def zip_lookup(zip5: str):
    hit = _run(lambda: ca.lookup_zip(zip5))
    return hit or {"city": None, "state": None}


@router.get("/export/csv")
def export_csv(q: str = "", contact_type: str = "", state: str = "", active: str = Query("active", pattern="^(active|inactive|all)$")):
    rows = mirror_store().list_contacts(q, contact_type, state, active, "company", False, 1, 5000)["items"]
    cols = ["id", *rules.KEYS, "active", "date_created", "date_modified", "created_by", "modified_by"]

    def safe(v):
        s = "" if v is None else str(v)
        return "'" + s if s[:1] in ("=", "+", "-", "@") else s

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        w.writerow([safe(r.get(c)) for c in cols])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="contacts.csv"'})


@router.get("/{contact_id}")
def get_contact(contact_id: int):
    row = mirror_store().get_contact(contact_id)
    if row is None:
        raise _err(404, "not_found", "No such contact.")
    return _shape(row)


@router.get("/{contact_id}/references")
def contact_references(contact_id: int):
    return {"refs": _run(lambda: ca.list_references(contact_id))}


@router.post("")
def add_contact(body: ContactCreate):
    row = _run(lambda: ca.create_contact(body.values, force=body.force))
    mirror_store().upsert_contact(row)
    return _shape(row)


@router.put("/{contact_id}")
def edit_contact(contact_id: int, body: ContactUpdate):
    row = _run(lambda: ca.update_contact(contact_id, body.values, expected_modified=body.expected_modified, force=body.force))
    mirror_store().upsert_contact(row)
    return _shape(row)


@router.post("/{contact_id}/deactivate")
def deactivate_contact(contact_id: int, body: DeactivateBody = DeactivateBody()):
    worker = active_worker_for(contact_id)
    if worker and not body.confirm_worker:
        raise _err(409, "worker_lockout",
                   f"{worker} is an active timesheet worker linked to this contact. Deactivating it will stop them signing in.",
                   worker=worker)
    row = _run(lambda: ca.deactivate(contact_id))
    mirror_store().upsert_contact(row)
    return _shape(row)


@router.post("/{contact_id}/restore")
def restore_contact(contact_id: int):
    row = _run(lambda: ca.restore(contact_id))
    mirror_store().upsert_contact(row)
    return _shape(row)


@router.delete("/{contact_id}")
def delete_contact(contact_id: int):
    _run(lambda: ca.delete_contact(contact_id))
    mirror_store().remove_contact(contact_id)
    return {"deleted": contact_id}
```

- [ ] **Step 4: Register the router** — in `access-hub/main.py`, add `from contact_routes import router as contact_router` beside the other router imports, and `app.include_router(contact_router)` after `app.include_router(job_router)`.

- [ ] **Step 5: Run to verify pass**

Run: `cd access-hub && python -m pytest test_contact_routes.py test_contacts_access.py test_contacts_rules.py test_contacts_mirror.py -q`
Expected: all pass.

- [ ] **Step 6: Commit** (new files only; `main.py` stays unstaged)

```bash
git add access-hub/contact_routes.py access-hub/test_contact_routes.py
git commit -m "feat(contacts): dashboard API for list, edit, deactivate, delete, ZIP lookup and CSV"
```

---

### Task 5: Dashboard screen

**Files:**
- Modify: `access-hub/templates/_hubnav.html` (nav entry and icon)
- Modify: `access-hub/templates/dashboard.html` (new `<section>`, JS)
- Modify: `access-hub/test_dashboard_template.py` (add the new element ids to `REQUIRED_IDS`)
- Test: `access-hub/test_contacts_page.py`

**Interfaces:**
- Consumes: the API of Task 4 (shapes above).
- Produces: element ids the JS reads: `detail-contacts` (section, `data-anchor="contacts"`), `ct-search`, `ct-type`, `ct-state`, `ct-active`, `ct-add`, `ct-export`, `ct-synced`, `ct-rows`, `ct-count`, `ct-prev`, `ct-next`, `ct-page`, `ct-panel`, `ct-dialog`.

- [ ] **Step 1: Write the failing test** — create `access-hub/test_contacts_page.py`:

```python
import re

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)
IDS = ["detail-contacts", "ct-search", "ct-type", "ct-state", "ct-active", "ct-add", "ct-export", "ct-synced", "ct-rows",
       "ct-count", "ct-prev", "ct-next", "ct-page", "ct-panel", "ct-dialog"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_contacts_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert 'data-anchor="contacts"' in html


def test_nav_links_to_contacts():
    assert "/dashboard#contacts" in _page()


def test_script_never_asks_for_secret_fields():
    html = _page()
    block = html[html.index("/* contacts module */"):html.index("/* end contacts module */")]
    assert not re.search(r"password|profile_picture|documents", block, re.I)
```

- [ ] **Step 2: Run to verify failure**

Run: `cd access-hub && python -m pytest test_contacts_page.py -q`
Expected: FAIL (`detail-contacts` not found).

- [ ] **Step 3: Nav.** In `templates/_hubnav.html`, add to `_items` after the `inventory` row: `('contacts',      '/dashboard#contacts',        'Contacts'),` and to `_icons` add:

```
  'contacts':      '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="11" r="2.4"/><path d="M5.5 17c.4-2 1.9-3 3.5-3s3.1 1 3.5 3M14.5 9.5h4M14.5 13h4"/></svg>',
```

- [ ] **Step 4: Section markup.** Read `dashboard.html` around lines 5186-5260 (the `detailSections` / anchor handling) to confirm whether anchors are discovered from `.hub-detail[data-anchor]` or listed in an array; if listed, add `"contacts"`. Check the Inventory section (~line 1335) for the class names the toolbar and buttons use and match them. Then insert, just before the `<section ... data-anchor="inquiries" id="detail-inquiries" hidden>` line:

```html
  <section class="hub-detail" data-anchor="contacts" id="detail-contacts" hidden>
    <div class="toolbar sticky-tools">
      <input id="ct-search" type="search" placeholder="Search company, name, email, phone, city" autocomplete="off" style="min-width:260px;">
      <select id="ct-type"><option value="">All types</option></select>
      <select id="ct-state"><option value="">All states</option></select>
      <select id="ct-active">
        <option value="active">Active</option><option value="inactive">Inactive</option><option value="all">All</option>
      </select>
      <button id="ct-add" type="button" class="btn">Add contact</button>
      <button id="ct-export" type="button" class="btn">Export CSV</button>
      <span id="ct-synced" class="muted"></span>
    </div>
    <div style="display:flex; gap:16px; align-items:flex-start;">
      <div class="tablewrap" style="flex:1; min-width:0;">
        <table>
          <thead><tr>
            <th data-sort="company">Company</th><th data-sort="name">Name</th><th data-sort="contact_type">Type</th>
            <th>Phone</th><th>Email</th><th data-sort="city">City</th><th data-sort="state">State</th><th>Active</th>
          </tr></thead>
          <tbody id="ct-rows"></tbody>
        </table>
        <div style="display:flex; gap:12px; align-items:center; padding:8px 0;">
          <button id="ct-prev" type="button" class="btn">Previous</button>
          <span id="ct-page"></span>
          <button id="ct-next" type="button" class="btn">Next</button>
          <span id="ct-count" class="muted"></span>
        </div>
      </div>
      <aside id="ct-panel" hidden style="width:420px; max-width:45%;"></aside>
    </div>
    <dialog id="ct-dialog"></dialog>
  </section>
```

- [ ] **Step 5: Script.** In `dashboard.html`, inside the main inline `<script>` (next to the inquiries block, outside any other function), add the block below. It builds all DOM with `textContent` (no `innerHTML` with data) and shows the server's field messages.

```javascript
/* contacts module */
(function () {
  var API = "/api/dashboard/contacts";
  var GROUPS = [
    ["Identity", [["contact_type", "Type", "type"], ["company", "Company"], ["first_name", "First name"], ["middle_name", "Middle name"],
                  ["last_name", "Last name"], ["job_title", "Job title"], ["cert_contractor", "Cert contractor"]]],
    ["Phones", [["business_phone", "Business phone"], ["extension", "Extension"], ["direct_phone_1", "Direct phone 1"],
                ["direct_phone_2", "Direct phone 2"], ["mobile_phone_1", "Mobile phone 1"], ["mobile_phone_2", "Mobile phone 2"], ["fax", "Fax"]]],
    ["Email and web", [["email", "Email"], ["web_page", "Web page"]]],
    ["Address", [["address_1", "Address 1"], ["address_2", "Address 2"], ["zip", "ZIP", "zip"], ["city", "City"], ["state", "State", "state"],
                 ["country", "Country"]]],
    ["Business", [["tax_status", "Tax status"], ["payment_terms", "Payment terms", "terms"], ["credit_limit", "Credit limit"]]],
    ["Notes", [["notes", "Notes", "area"]]]
  ];
  var st = { page: 1, size: 50, sort: "company", desc: false, meta: null, current: null, loaded: false };
  var $ = function (id) { return document.getElementById(id); };

  function el(tag, attrs, text) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text != null) n.textContent = text;
    return n;
  }
  function api(method, url, body) {
    var opt = { method: method, headers: {}, credentials: "same-origin" };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    return fetch(url, opt).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok) { var e = new Error((j.detail && j.detail.message) || "Request failed"); e.status = r.status; e.detail = j.detail || {}; throw e; }
        return j;
      });
    });
  }
  function qs() {
    var p = new URLSearchParams();
    p.set("q", $("ct-search").value.trim()); p.set("contact_type", $("ct-type").value); p.set("state", $("ct-state").value);
    p.set("active", $("ct-active").value);
    return p;
  }
  function fillSelect(sel, items, first) {
    var keep = sel.value; sel.textContent = "";
    sel.appendChild(el("option", { value: "" }, first));
    items.forEach(function (v) { sel.appendChild(el("option", { value: v }, v)); });
    sel.value = keep;
  }
  function loadMeta() {
    return api("GET", API + "/meta").then(function (m) {
      st.meta = m;
      var types = (m.types && m.types.length) ? m.types : m.filters.types;
      st.meta.types = types;
      fillSelect($("ct-type"), types, "All types");
      fillSelect($("ct-state"), m.filters.states, "All states");
    });
  }
  function load() {
    var p = qs(); p.set("page", st.page); p.set("page_size", st.size); p.set("sort", st.sort); p.set("desc", st.desc);
    return api("GET", API + "?" + p.toString()).then(function (res) {
      var tb = $("ct-rows"); tb.textContent = "";
      res.items.forEach(function (c) {
        var tr = el("tr", { style: "cursor:pointer" });
        if (!c.active) tr.style.opacity = "0.55";
        [c.company, c.name, c.contact_type, c.business_phone || c.mobile_phone_1 || c.direct_phone_1, c.email, c.city, c.state,
         c.active ? "Yes" : "No"].forEach(function (v) { tr.appendChild(el("td", {}, v || "")); });
        tr.addEventListener("click", function () { openPanel(c.id); });
        tb.appendChild(tr);
      });
      var pages = Math.max(1, Math.ceil(res.total / st.size));
      $("ct-page").textContent = "Page " + st.page + " of " + pages;
      $("ct-count").textContent = res.total + " contact" + (res.total === 1 ? "" : "s");
      $("ct-prev").disabled = st.page <= 1; $("ct-next").disabled = st.page >= pages;
      $("ct-synced").textContent = res.synced_at ? "Last synced " + new Date(res.synced_at).toLocaleTimeString() : "Not synced yet";
    }).catch(function (e) { $("ct-count").textContent = "Could not load: " + e.message; });
  }
  function reload() { st.page = 1; load(); }

  function dialog(title, message, buttons) {
    var d = $("ct-dialog"); d.textContent = "";
    d.appendChild(el("h3", {}, title));
    (Array.isArray(message) ? message : [message]).forEach(function (m) { d.appendChild(el("p", {}, m)); });
    var row = el("div", { style: "display:flex; gap:8px; justify-content:flex-end; margin-top:12px;" });
    buttons.forEach(function (b) {
      var btn = el("button", { type: "button", "class": "btn" }, b[0]);
      btn.addEventListener("click", function () { d.close(); if (b[1]) b[1](); });
      row.appendChild(btn);
    });
    d.appendChild(row); d.showModal();
  }

  function readRow(c) {
    var dl = el("dl", {});
    GROUPS.forEach(function (g) {
      dl.appendChild(el("h4", {}, g[0]));
      g[1].forEach(function (f) {
        if (c[f[0]] == null || c[f[0]] === "") return;
        dl.appendChild(el("dt", {}, f[1])); dl.appendChild(el("dd", {}, String(c[f[0]])));
      });
    });
    dl.appendChild(el("h4", {}, "Record"));
    dl.appendChild(el("dd", {}, "Created " + (c.date_created || "?") + " by " + (c.created_by || "?")));
    dl.appendChild(el("dd", {}, "Last changed " + (c.date_modified || "?") + " by " + (c.modified_by || "?")));
    return dl;
  }

  function field(f, value, errors) {
    var wrap = el("label", { style: "display:block; margin:6px 0;" }); wrap.appendChild(el("span", {}, f[1]));
    var kind = f[2], input;
    if (kind === "type" || kind === "state" || kind === "terms") {
      input = el("select", {}); input.appendChild(el("option", { value: "" }, ""));
      var opts = kind === "type" ? (st.meta.types || []) :
                 kind === "state" ? (st.meta.states || []).map(function (s) { return s.abbr; }) :
                 (st.meta.payment_terms || []);
      opts.forEach(function (o) {
        var v = typeof o === "object" ? o.id : o, t = typeof o === "object" ? o.name : o;
        input.appendChild(el("option", { value: String(v) }, t));
      });
      if (value != null && !Array.prototype.some.call(input.options, function (o) { return o.value === String(value); }))
        input.appendChild(el("option", { value: String(value) }, String(value)));
      input.value = value == null ? "" : String(value);
    } else if (kind === "area") { input = el("textarea", { rows: "4", style: "width:100%" }); input.value = value || ""; }
    else { input = el("input", { type: "text", style: "width:100%" }); input.value = value == null ? "" : String(value); }
    input.setAttribute("data-key", f[0]);
    wrap.appendChild(input);
    if (errors && errors[f[0]]) wrap.appendChild(el("span", { style: "color:#b42318; display:block;" }, errors[f[0]]));
    if (kind === "zip") input.addEventListener("input", function () {
      var z = input.value.trim(); if (!/^\d{5}$/.test(z)) return;
      api("GET", API + "/lookup/zip/" + z).then(function (r) {
        var panel = $("ct-panel"), city = panel.querySelector('[data-key="city"]'), state = panel.querySelector('[data-key="state"]');
        if (!r.city) { wrap.appendChild(el("span", { style: "color:#b54708; display:block;" }, "ZIP not found in the ZIP list. You can still save.")); return; }
        if (city && !city.value) city.value = r.city;
        if (state && !state.value) state.value = r.state;
      });
    });
    return wrap;
  }

  function openPanel(id) {
    var panel = $("ct-panel"); panel.hidden = false; panel.textContent = "Loading...";
    var get = id ? api("GET", API + "/" + id) : Promise.resolve({ active: true });
    get.then(function (c) { st.current = c; renderPanel(c, !id, null); })
       .catch(function (e) { panel.textContent = "Could not open: " + e.message; });
  }

  function renderPanel(c, editing, errors) {
    var panel = $("ct-panel"); panel.textContent = "";
    var head = el("div", { style: "display:flex; justify-content:space-between; align-items:center;" });
    head.appendChild(el("h3", {}, c.id ? (c.company || c.name || "Contact " + c.id) : "New contact"));
    var close = el("button", { type: "button", "class": "btn" }, "Close"); close.addEventListener("click", function () { panel.hidden = true; });
    head.appendChild(close); panel.appendChild(head);
    if (c.id && !c.active) panel.appendChild(el("p", { style: "color:#b54708;" }, "Inactive"));
    if (!editing) {
      panel.appendChild(readRow(c));
      var bar = el("div", { style: "display:flex; gap:8px; flex-wrap:wrap; margin-top:12px;" });
      var edit = el("button", { type: "button", "class": "btn" }, "Edit"); edit.addEventListener("click", function () { renderPanel(c, true, null); });
      bar.appendChild(edit);
      var tog = el("button", { type: "button", "class": "btn" }, c.active ? "Deactivate" : "Restore");
      tog.addEventListener("click", function () { c.active ? deactivate(c, false) : restore(c); }); bar.appendChild(tog);
      var del = el("button", { type: "button", "class": "btn" }, "Delete permanently");
      del.addEventListener("click", function () { askDelete(c); }); bar.appendChild(del);
      panel.appendChild(bar);
      return;
    }
    var form = el("form", {});
    GROUPS.forEach(function (g) {
      form.appendChild(el("h4", {}, g[0]));
      g[1].forEach(function (f) { form.appendChild(field(f, c[f[0]], errors)); });
    });
    var bar2 = el("div", { style: "display:flex; gap:8px; margin-top:12px;" });
    var save = el("button", { type: "submit", "class": "btn" }, "Save");
    var cancel = el("button", { type: "button", "class": "btn" }, "Cancel");
    cancel.addEventListener("click", function () { c.id ? renderPanel(c, false, null) : (panel.hidden = true); });
    bar2.appendChild(save); bar2.appendChild(cancel); form.appendChild(bar2);
    form.addEventListener("submit", function (ev) { ev.preventDefault(); submit(c, form, false); });
    panel.appendChild(form);
  }

  function collect(form) {
    var v = {};
    Array.prototype.forEach.call(form.querySelectorAll("[data-key]"), function (i) { v[i.getAttribute("data-key")] = i.value; });
    return v;
  }
  function submit(c, form, force) {
    var values = collect(form);
    var req = c.id ? api("PUT", API + "/" + c.id, { values: values, expected_modified: c.date_modified || null, force: force })
                   : api("POST", API, { values: values, force: force });
    req.then(function (saved) { st.current = saved; renderPanel(saved, false, null); load(); })
       .catch(function (e) {
         var d = e.detail || {};
         if (d.code === "invalid") { var merged = Object.assign({}, c, values); renderPanel(merged, true, d.fields); }
         else if (d.code === "duplicate") {
           var names = d.matches.map(function (m) { return (m.company || m.name) + " (" + (m.contact_type || "") + (m.email ? ", " + m.email : "") + ")"; });
           dialog("Possible duplicate", ["These contacts already exist:"].concat(names), [
             ["Open existing", function () { openPanel(d.matches[0].id); }],
             ["Save anyway", function () { submit(c, form, true); }], ["Back", null]]);
         } else if (d.code === "conflict") {
           dialog("Changed by someone else", d.message, [["Reload", function () { openPanel(c.id); }]]);
         } else dialog("Not saved", e.message, [["OK", null]]);
       });
  }
  function deactivate(c, confirmWorker) {
    api("POST", API + "/" + c.id + "/deactivate", { confirm_worker: confirmWorker }).then(function (saved) { renderPanel(saved, false, null); load(); })
      .catch(function (e) {
        if (e.detail && e.detail.code === "worker_lockout")
          dialog("Linked timesheet worker", e.message, [["Deactivate anyway", function () { deactivate(c, true); }], ["Cancel", null]]);
        else dialog("Not saved", e.message, [["OK", null]]);
      });
  }
  function restore(c) {
    api("POST", API + "/" + c.id + "/restore").then(function (saved) { renderPanel(saved, false, null); load(); })
      .catch(function (e) { dialog("Not saved", e.message, [["OK", null]]); });
  }
  function askDelete(c) {
    api("GET", API + "/" + c.id + "/references").then(function (r) {
      if (r.refs.length) {
        dialog("Cannot delete", ["This contact is in use:"].concat(r.refs.map(function (x) { return x.where + ": " + x.count; })).concat(
          ["Deactivate it instead."]), [["OK", null]]);
      } else dialog("Delete permanently?", "This removes the contact from Access and cannot be undone.", [
        ["Delete", function () {
          api("DELETE", API + "/" + c.id).then(function () { $("ct-panel").hidden = true; load(); })
            .catch(function (e) { dialog("Not deleted", e.message, [["OK", null]]); });
        }], ["Cancel", null]]);
    }).catch(function (e) { dialog("Could not check", e.message, [["OK", null]]); });
  }

  var timer;
  $("ct-search").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(reload, 250); });
  ["ct-type", "ct-state", "ct-active"].forEach(function (id) { $(id).addEventListener("change", reload); });
  $("ct-prev").addEventListener("click", function () { st.page -= 1; load(); });
  $("ct-next").addEventListener("click", function () { st.page += 1; load(); });
  $("ct-add").addEventListener("click", function () { openPanel(null); });
  $("ct-export").addEventListener("click", function () { window.location.href = API + "/export/csv?" + qs().toString(); });
  Array.prototype.forEach.call(document.querySelectorAll("#detail-contacts th[data-sort]"), function (th) {
    th.style.cursor = "pointer";
    th.addEventListener("click", function () {
      var k = th.getAttribute("data-sort"); st.desc = (st.sort === k) ? !st.desc : false; st.sort = k; st.page = 1; load();
    });
  });
  function show() { if (st.loaded) return; st.loaded = true; loadMeta().then(load); }
  window.addEventListener("hashchange", function () { if (location.hash === "#contacts") show(); });
  if (location.hash === "#contacts") show();
})();
/* end contacts module */
```

- [ ] **Step 6: Register ids with the existing template guard.** In `access-hub/test_dashboard_template.py`, append the ids from the Produces list above to `REQUIRED_IDS` (keep the file's style).

- [ ] **Step 7: Run to verify pass**

Run: `cd access-hub && python -m pytest test_contacts_page.py test_dashboard_template.py test_ui_polish.py -q`
Expected: all pass. `test_dashboard_template.py` also syntax-checks the inline script, so a typo in Step 5 fails there.

- [ ] **Step 8: Look at it in the browser (dev database only).** Start the Hub with the project's preview configuration (`mcp__Claude_Browser__preview_start` with the entry from `.claude/launch.json`; if none exists, ask the owner before inventing one). Sign in as the owner and open `#contacts`. Verify: the list loads, search narrows it, Add contact opens the form, ZIP `60601` fills Chicago/IL, saving a "ZZ TEST" contact works against the dev copy only, a second identical save shows the duplicate dialog, Deactivate hides it, Delete permanently removes the test row. Report anything that behaves differently. Never run this against `Z:`.

- [ ] **Step 9: Commit** (new test file only)

```bash
git add access-hub/test_contacts_page.py
git commit -m "test(contacts): dashboard section and nav guards"
```

---

### Task 6: Full verification and hand-off

**Files:**
- `docs/api/API-REFERENCE.md`: regenerate with `access-hub/tools/gen_api_reference.py` only if `git log -3 -- docs/api/API-REFERENCE.md` shows it is regenerated with route changes; if it is regenerated per release, skip and say so.

- [ ] **Step 1: Run the full suites** (sequentially; they share temp databases)

```bash
cd access-hub && python -m pytest -q
cd ../Timesheet && python -m pytest -q
```
Expected: Hub previously 1,216 passed (46 deselected), Timesheet 154 passed, plus the new contacts tests, no failures. If a test fails, fix its cause; do not skip or delete it.

- [ ] **Step 2: Leak check**

```bash
cd access-hub && python -m pytest test_contacts_mirror.py test_contact_routes.py test_contacts_page.py -q
```
Expected: pass (they assert no Password/ProfilePicture/Documents anywhere).

- [ ] **Step 3: Report to the owner.** List what was built; list the already-modified files left unstaged (`mirror/store.py`, `mirror/refresh.py`, `main.py`, `templates/dashboard.html`, `templates/_hubnav.html`, `test_dashboard_template.py`) so the owner can include them in the next commit; repeat the two open questions from the spec (access-level sheet row, the 4 type-"None" contacts); state that nothing was written to the live `Z:` database and that no release package was built.
