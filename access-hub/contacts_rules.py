"""
Contact rules that need no database: which fields exist, how input is cleaned, what is required for each type, and what counts as a
duplicate. Used by contacts_access (writes) and contact_routes (messages). Nothing here reads or writes Access.
"""
from __future__ import annotations

import math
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
# Shown and mirrored, never written: Access refuses any UPDATE/INSERT that names a multi-valued field (error -3209).
READ_ONLY_KEYS = ("tax_status",)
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
        if key not in payload or key in READ_ONLY_KEYS:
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
            if not math.isfinite(n):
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
