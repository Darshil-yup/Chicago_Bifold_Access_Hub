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
    except Exception as e:  # noqa: BLE001
        if type(e).__module__.split(".")[0] == "pyodbc":
            logger.warning("Access error during contacts request: %s", e)
            raise _err(503, "access_down", "Access returned an error, so nothing may have been saved. Check the contact and try again.")
        raise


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
