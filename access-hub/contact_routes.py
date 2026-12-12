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

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

import contact_documents as cd
import contacts_access as ca
import contacts_rules as rules
import module_access
from email_access import EmailConfigUnavailable
from mirror.store import mirror_store

logger = logging.getLogger("hub.contact_routes")

router = APIRouter(
    prefix="/api/dashboard/contacts",
    tags=["contacts"],
    dependencies=[Depends(module_access.guard("Contacts"))],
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
        # ACE can serve a copy a few seconds old: only refresh the cache when it is not older than ours
        st, cur = mirror_store(), e.current
        have = st.get_contact(cur["id"]) if cur and cur.get("id") is not None else None
        if cur and (have is None or str(cur.get("date_modified") or "") >= str(have.get("date_modified") or "")):
            st.upsert_contact(cur)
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


@router.get("/facets")
def contact_facets(q: str = "", contact_type: str = "", state: str = "", active: str = Query("active", pattern="^(active|inactive|all)$"),
                   company: str = "", name: str = "", email: str = "", phone: str = "", city: str = ""):
    """The types and states still possible with the other filters and the search: the dropdowns narrow as you type."""
    return mirror_store().contact_facets(q, contact_type, state, active, company=company, name=name, email=email, phone=phone, city=city)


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


# The datasheet's columns, in order: (label as in the table header, row key, kind). Row # is added first.
DATASHEET_COLUMNS = [
    ("#", "_n", "number"), ("Company", "company", "text"), ("Name", "name", "text"), ("Type", "contact_type", "text"),
    ("Business phone", "business_phone", "text"), ("Mobile phone", "mobile_phone_1", "text"), ("Email", "email", "text"),
    ("City", "city", "text"), ("State", "state", "text"), ("ZIP", "zip", "text"), ("Job title", "job_title", "text"),
    ("Address 1", "address_1", "text"), ("Country", "country", "text"), ("Payment terms", "payment_terms", "text"),
    ("Credit limit", "credit_limit", "money"), ("Active", "active", "text"), ("Date modified", "date_modified", "text"),
    ("Modified by", "modified_by", "text"),
]


def _export_datasheet(fmt: str, rows: list, filters: dict):
    import export_formats as ef
    terms = {}
    try:
        for t in (mirror_store().get_meta("contacts_lookups") or {}).get("payment_terms", []):
            terms[str(t.get("id"))] = t.get("name")
    except Exception:  # noqa: BLE001 - the term names are a nicety; the id still exports
        terms = {}
    out = []
    for i, r in enumerate(rows, 1):
        d = _shape(r)
        pt = d.get("payment_terms")
        d["payment_terms"] = "" if pt in (None, "", 0, "0") else terms.get(str(pt), str(pt))
        cl = d.get("credit_limit")
        d["credit_limit"] = None if cl in (None, "", 0, "0") else cl
        d["active"] = "Yes" if d.get("active") in (1, True, "1", "true", "True") else "No"
        d["date_modified"] = str(d.get("date_modified") or "").replace("T", " ")
        d["_n"] = i
        out.append(d)
    cols = [ef.Col(label, key, kind) for label, key, kind in DATASHEET_COLUMNS]
    return ef.respond_export(fmt, "Contacts", cols, out, "contacts", {"filters": filters})


@router.get("/export/csv")
def export_csv(q: str = "", contact_type: str = "", state: str = "", active: str = Query("active", pattern="^(active|inactive|all)$"),
               company: str = "", name: str = "", email: str = "", phone: str = "", city: str = "",
               format: str = Query("csv")):
    """The filtered contacts as a download. csv (default) keeps its exact old bytes (every column, BOM, formula guard);
    xlsx and pdf carry the datasheet's columns (row #, labels as in the table header)."""
    import export_formats as ef
    fmt = (format or "csv").strip().lower()
    if fmt not in ef.FORMATS:
        raise HTTPException(status_code=400, detail=f"Unknown export format '{format}'. Use csv, xlsx or pdf.")
    st, rows, page = mirror_store(), [], 1
    while True:
        res = st.list_contacts(q, contact_type, state, active, "company", False, page, 1000,
                               company=company, name=name, email=email, phone=phone, city=city)
        rows += res["items"]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    if fmt != "csv":
        return _export_datasheet(fmt, rows, {"Search": q, "Type": contact_type, "State": state,
                                             "Show": "" if active == "all" else active.capitalize(),
                                             "Company": company, "Name": name, "Email": email, "Phone": phone, "City": city})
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


# -- documents ------------------------------------------------------------------------------------------------------------
# Files live under the folder T_Directory names for contacts (contact_documents.base_dir()); T_ContactDocAttachments points at them.

NO_TABLE = "Documents need the database update"


def _doc_item(d: dict, base) -> dict:
    size = None
    real = cd.inside(base, d["path"]) if d.get("path") else None
    try:
        if real is not None and real.is_file():
            size = real.stat().st_size
    except OSError:
        size = None
    return {"id": d["id"], "name": d["name"], "size": size, "added": d.get("added"), "added_by": d.get("added_by")}


@router.get("/{contact_id}/documents")
def list_documents(contact_id: int):
    _run(lambda: ca.require_contact(contact_id), contact_id)
    if not _run(ca.documents_available):
        return {"available": False, "items": [], "reason": NO_TABLE}
    base = cd.base_dir()
    items = [_doc_item(d, base) for d in _run(lambda: ca.list_documents(contact_id), contact_id)]
    if not cd.reachable(base):
        return {"available": False, "items": items, "reason": f"The documents folder cannot be reached ({base})."}
    return {"available": True, "items": items, "reason": None}


def _read_upload(upload: UploadFile) -> bytes:
    chunks, total = [], 0
    while True:
        part = upload.file.read(1024 * 1024)
        if not part:
            break
        total += len(part)
        if total > cd.MAX_BYTES:
            raise _err(413, "too_big", f"That file is larger than {cd.MAX_BYTES // (1024 * 1024)} MB.")
        chunks.append(part)
    return b"".join(chunks)


@router.post("/{contact_id}/documents")
def add_document(contact_id: int, file: UploadFile = File(...)):
    contact = _run(lambda: ca.require_contact(contact_id), contact_id)
    if not _run(ca.documents_available):
        raise _err(503, "no_documents_table", NO_TABLE)
    base = cd.base_dir()
    if not cd.reachable(base):
        raise _err(503, "folder_unreachable", f"The documents folder cannot be reached ({base}), so nothing was saved.")
    try:
        name = cd.sanitize_name(file.filename or "")
    except cd.BadName as e:
        raise _err(422, "invalid", str(e))
    if not cd.is_allowed(name):
        raise _err(415, "bad_type", "That file type is not allowed. Allowed: " + ", ".join(sorted(cd.ALLOWED_EXTENSIONS)) + ".")
    data = _read_upload(file)
    if not data:
        raise _err(422, "invalid", "The file is empty.")
    folder = cd.contact_folder(base, {**contact, "id": contact_id})
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        logger.warning("cannot create %s: %s", folder, e)
        raise _err(503, "folder_unreachable", f"The documents folder cannot be reached ({base}), so nothing was saved.")
    taken = {d["name"].lower() for d in _run(lambda: ca.list_documents(contact_id), contact_id)}
    target = None
    for _ in range(100):
        name = cd.unique_name(folder, name, taken)
        target = folder / name
        if len(str(target)) > cd.MAX_PATH:
            raise _err(422, "invalid", "The folder path plus file name is too long. Use a shorter file name.")
        try:
            with open(target, "xb") as fh:
                fh.write(data)
            break
        except FileExistsError:
            taken.add(name.lower())
        except OSError as e:
            logger.warning("cannot write %s: %s", target, e)
            raise _err(503, "folder_unreachable", "The file could not be written to the documents folder, so nothing was saved.")
    else:
        raise _err(409, "conflict", "Could not find a free file name. Try again.")
    try:
        row = _run(lambda: ca.add_document(contact_id, name, str(target)), contact_id)
    except BaseException:
        try:
            target.unlink()
        except OSError:
            logger.warning("could not remove %s after a failed save", target)
        raise
    return _doc_item(row, base)


def _doc_or_404(contact_id: int, doc_id: int) -> dict:
    try:
        return ca.get_document(contact_id, doc_id)
    except ca.NotFound:
        raise _err(404, "not_found", "No such document.")
    except EmailConfigUnavailable as e:
        raise _err(503, "access_down", f"Access is not reachable. {e}")


INLINE_EXT = frozenset({"pdf", "png", "jpg", "jpeg", "gif", "txt", "csv"})


@router.get("/{contact_id}/documents/{doc_id}/download")
def download_document(contact_id: int, doc_id: int, inline: int = Query(0)):
    d = _doc_or_404(contact_id, doc_id)
    real = cd.inside(cd.base_dir(), d["path"]) if d.get("path") else None
    if real is None:
        logger.warning("document %s of contact %s points outside the documents folder: %s", doc_id, contact_id, d.get("path"))
        raise _err(404, "not_found", "That file is not in the documents folder.")
    if not real.is_file():
        raise _err(404, "not_found", "The file is missing from the documents folder.")
    from urllib.parse import quote
    ascii_name = d["name"].encode("ascii", "replace").decode().replace('"', "").replace("?", "_")
    # inline only for types a browser shows safely (never html/svg/script-capable types); everything else stays a download
    viewable = bool(inline) and cd.extension_of(d["name"]) in INLINE_EXT
    disp = '%s; filename="%s"; filename*=UTF-8%s%s' % ("inline" if viewable else "attachment", ascii_name, chr(39) * 2, quote(d["name"]))
    return FileResponse(str(real), media_type=cd.media_type(d["name"]),
                        headers={"Content-Disposition": disp, "X-Content-Type-Options": "nosniff"})


@router.delete("/{contact_id}/documents/{doc_id}")
def delete_document(contact_id: int, doc_id: int):
    d = _doc_or_404(contact_id, doc_id)
    real = cd.inside(cd.base_dir(), d["path"]) if d.get("path") else None
    if real is not None:
        try:
            real.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning("cannot delete %s: %s", real, e)
            raise _err(409, "file_in_use", "The file could not be removed (it may be open). Close it and try again.")
    _run(lambda: ca.remove_document(contact_id, doc_id), contact_id)
    return {"deleted": doc_id}
