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


def hub_references(contact_id: int) -> list:
    """Hub-side places that hold this contact: any timesheet employee row linked to it, active or not. Any error counts as referenced."""
    try:
        from Timesheet import db as tdb
        conn = tdb.get_connection()
        try:
            rows = conn.execute("SELECT name FROM employees WHERE contact_id = ?", (int(contact_id),)).fetchall()
        finally:
            conn.close()
        return [{"where": f"Timesheet worker {r['name']}", "count": 1} for r in rows]
    except Exception as e:  # noqa: BLE001 - cannot prove it is unused, so treat it as in use
        logger.warning("timesheet reference check for contact %s failed: %s", contact_id, e)
        return [{"where": "timesheet check could not finish", "count": 1}]


def _err(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def _shape(row: dict) -> dict:
    out = dict(row)
    out["name"] = " ".join(p for p in (row.get("first_name"), row.get("last_name")) if p)
    return out


def _run(fn, cid: Optional[int] = None):
    """Call a contacts_access function and turn its errors into the API's error shapes.
    `cid`, when given, lets a NotFound drop the stale mirror row and a ConflictError refresh it from Access."""
    try:
        return fn()
    except rules.ContactError as e:
        raise _err(422, "invalid", "Fix the highlighted fields.", fields=e.fields)
    except ca.DuplicateError as e:
        raise _err(409, "duplicate", "A similar contact already exists.", matches=[_shape(m) for m in e.matches])
    except ca.ConflictError as e:
        who = e.modified_by or "someone else"
        if e.current:
            mirror_store().upsert_contact(e.current)
        when = str(e.date_modified or "").replace("T", " ")
        raise _err(409, "conflict", f"This contact was changed by {who} ({when}). Reload it and try again.",
                   modified_by=e.modified_by, date_modified=e.date_modified)
    except ca.ReferencedError as e:
        raise _err(409, "referenced", "This contact is in use and cannot be deleted. Deactivate it instead.", refs=e.refs)
    except ca.NotFound:
        if cid is not None:
            mirror_store().remove_contact(cid)
        raise _err(404, "not_found", "No such contact.")
    except ca.SavedNotReread:
        raise _err(503, "saved_unconfirmed", "Saved in Access but could not be re-read; it will appear within a minute.")
    except EmailConfigUnavailable as e:
        raise _err(503, "access_down", f"Access is not reachable, so nothing was saved. {e}")
    except Exception as e:  # noqa: BLE001
        if type(e).__module__.split(".")[0] == "pyodbc":
            logger.warning("Access error during contacts request: %s", e)
            raise _err(503, "access_down", "Access returned an error, so nothing may have been saved. Check the contact and try again.")
        raise


@router.get("")
def list_contacts(q: str = "", contact_type: str = "", state: str = "", active: str = Query("active", pattern="^(active|inactive|all)$"),
                  sort: str = "company", desc: bool = False, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
                  company: str = "", name: str = "", email: str = "", phone: str = "", city: str = ""):
    st = mirror_store()
    res = st.list_contacts(q, contact_type, state, active, sort, desc, page, page_size,
                           company=company, name=name, email=email, phone=phone, city=city)
    return {"items": [_shape(r) for r in res["items"]], "total": res["total"], "page": page, "page_size": page_size,
            "synced_at": st.get_meta("contacts_synced_at")}


@router.get("/summary")
def contact_summary(q: str = "", contact_type: str = "", state: str = "", active: str = Query("active", pattern="^(active|inactive|all)$"),
                    company: str = "", name: str = "", email: str = "", phone: str = "", city: str = ""):
    """Contacts per type for the current filters (the Pipeline view's columns). A typeless contact comes back as contact_type null;
    ask the list endpoint for those with contact_type=__none__."""
    return mirror_store().contact_type_counts(q, contact_type, state, active, company=company, name=name, email=email,
                                              phone=phone, city=city)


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
def export_csv(q: str = "", contact_type: str = "", state: str = "", active: str = Query("active", pattern="^(active|inactive|all)$"),
               company: str = "", name: str = "", email: str = "", phone: str = "", city: str = ""):
    st, rows, page = mirror_store(), [], 1
    while True:
        res = st.list_contacts(q, contact_type, state, active, "company", False, page, 1000,
                               company=company, name=name, email=email, phone=phone, city=city)
        rows += res["items"]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    cols = ["id", *rules.KEYS, "active", "date_created", "date_modified", "created_by", "modified_by"]

    def safe(v):
        s = "" if v is None else str(v)
        return "'" + s if s[:1] in ("=", "+", "-", "@") else s

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for r in rows:
        w.writerow([safe(r.get(c)) for c in cols])
    return StreamingResponse(iter([("﻿" + buf.getvalue()).encode("utf-8")]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="contacts.csv"'})


@router.get("/{contact_id}")
def get_contact(contact_id: int):
    row = mirror_store().get_contact(contact_id)
    if row is None:
        raise _err(404, "not_found", "No such contact.")
    return _shape(row)


@router.get("/{contact_id}/references")
def contact_references(contact_id: int):
    return {"refs": _run(lambda: ca.list_references(contact_id), contact_id) + hub_references(contact_id)}


@router.post("")
def add_contact(body: ContactCreate):
    row = _run(lambda: ca.create_contact(body.values, force=body.force))
    mirror_store().upsert_contact(row)
    return _shape(row)


@router.put("/{contact_id}")
def edit_contact(contact_id: int, body: ContactUpdate):
    row = _run(lambda: ca.update_contact(contact_id, body.values, expected_modified=body.expected_modified, force=body.force),
               contact_id)
    mirror_store().upsert_contact(row)
    return _shape(row)


@router.post("/{contact_id}/deactivate")
def deactivate_contact(contact_id: int, body: DeactivateBody = DeactivateBody()):
    worker = active_worker_for(contact_id)
    if worker and not body.confirm_worker:
        raise _err(409, "worker_lockout",
                   f"{worker} is an active timesheet worker linked to this contact. Deactivating it will stop them signing in.",
                   worker=worker)
    row = _run(lambda: ca.deactivate(contact_id), contact_id)
    mirror_store().upsert_contact(row)
    return _shape(row)


@router.post("/{contact_id}/restore")
def restore_contact(contact_id: int):
    row = _run(lambda: ca.restore(contact_id), contact_id)
    mirror_store().upsert_contact(row)
    return _shape(row)


@router.delete("/{contact_id}")
def delete_contact(contact_id: int):
    refs = _run(lambda: ca.list_references(contact_id), contact_id) + hub_references(contact_id)
    if refs:
        raise _err(409, "referenced", "This contact is in use and cannot be deleted. Deactivate it instead.", refs=refs)
    _run(lambda: ca.delete_contact(contact_id), contact_id)
    mirror_store().remove_contact(contact_id)
    return {"deleted": contact_id}
