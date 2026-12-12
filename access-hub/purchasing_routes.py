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

import module_access
import purchase_pdf
import purchasing_access as pa
import purchasing_documents as pdocs
import purchasing_rules as rules
from email_access import EmailConfigUnavailable
from mailer import security as mail_security
from mirror.store import mirror_store

logger = logging.getLogger("hub.purchasing_routes")

router = APIRouter(prefix="/api/dashboard/purchasing", tags=["purchasing"], dependencies=[Depends(module_access.guard("PurchaseDocuments"))])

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
    removed: list[int] = Field(default_factory=list)   # ids of existing lines the user removed; nothing else is deleted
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
    return {**ln, "cbf_part_no": (part or {}).get("cbf_part_no") or "", "vendor_part_no": (part or {}).get("vendor_part_no") or "", "finish_code": (part or {}).get("finish_code") or "",
            "part_description": (part or {}).get("part_description") or "", "uom": uom}


def _run(fn, doc_id: Optional[int] = None, *, drop_on_missing: bool = True):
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
        if doc_id is not None and drop_on_missing:   # the lines endpoint can see a stale read right after a save: keep the mirror row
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


def _filters(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received, number="", vendor_q="", job_q="", ref="",
             notes="", attention="") -> dict:
    f = dict(q=q, doc_type_id=doc_type_id, vendor_id=vendor_id, project_id=project_id, status=status, date_from=date_from,
             date_to=date_to, received=received, number=number, vendor_q=vendor_q, job_q=job_q, ref=ref, notes=notes)
    if attention:
        sets = _attention_sets()
        if attention not in sets:
            raise _err(400, "bad_attention", "Unknown 'needs attention' list.")
        f["ids"] = sets[attention]
    return f


def _attention_sets() -> dict:
    st = mirror_store()
    return rules.attention_ids(st.purchase_chain_rows(), st.get_meta("purchase_attach_counts"))


def _sync_items(row: dict, lines: list) -> None:
    """The lines the Hub just saved go straight into the Item list (the next sync recounts from Access)."""
    st = mirror_store()
    uoms = {u["id"]: u["name"] for u in _lookups().get("uoms", [])}
    st.replace_items_for_doc(row["id"], [rules.item_row(ln, row, st.get_part_card(ln["part_id"]) if ln.get("part_id") else None, uoms)
                                         for ln in lines])


def _bump_attachments(doc_id: int, delta: int) -> None:
    """Keep the attachment counts the 'No attachment' list uses in step with what was just saved (the next sync recounts from Access)."""
    st = mirror_store()
    counts = st.get_meta("purchase_attach_counts")
    if counts is not None:
        counts[str(doc_id)] = max(0, int(counts.get(str(doc_id), 0)) + delta)
        st.set_meta("purchase_attach_counts", counts)


def _ref_text(row: dict, types: list) -> str:
    """Access's Ref. columns in one cell: the reference PO, then each reference document as '<type code> <number>'."""
    code = {t["id"]: t.get("code") or "" for t in types}
    parts = [str(row.get("ref_po") or "").strip()]
    for n in (1, 2, 3):
        no = str(row.get(f"ref_doc{n}_no") or "").strip()
        if no:
            parts.append(f"{code.get(row.get(f'ref_doc{n}_type_id'), '')} {no}".strip())
    return " ".join(p for p in parts if p)


@router.get("")
def list_docs(q: str = "", doc_type_id: Optional[int] = None, vendor_id: Optional[int] = None, project_id: Optional[int] = None,
              status: str = STATUS, date_from: str = DATE, date_to: str = DATE, received: bool = False, sort: str = "date",
              desc: bool = True, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=2000), number: str = "",
              vendor_q: str = "", job_q: str = "", ref: str = "", notes: str = "", attention: str = ""):
    st = mirror_store()
    f = _filters(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received, number, vendor_q, job_q, ref, notes, attention)
    res = st.list_purchase_docs(**f, sort=sort, desc=desc, page=page, page_size=page_size)
    types = _lookups().get("types", [])
    files = st.get_meta("purchase_attach_counts")
    return {"items": [{**r, "ref_text": _ref_text(r, types), "files": None if files is None else files.get(str(r["id"]), 0)} for r in res["items"]], "total": res["total"], "page": page, "page_size": page_size, "counts": st.purchase_type_counts(**f),
            "synced_at": st.get_meta("purchasing_synced_at")}


ITEM_EXPORT_COLUMNS = [("Date", "doc_date", "date"), ("Type", "doc_code", "text"), ("Document no.", "doc_no", "text"), ("Vendor", "vendor", "text"),
                       ("Job", "job", "text"), ("Part", "cbf_part_no", "text"), ("Vendor part", "vendor_part_no", "text"),
                       ("Description", "part_description", "text"), ("Size", "size", "text"), ("Qty", "qty", "number"), ("Unit", "uom", "text"),
                       ("Unit price", "unit_price", "money"), ("Ext. price", "ext_price", "money"), ("Expected", "expected_date", "date"),
                       ("Line status", "part_status", "text"), ("Doc. status", "doc_status", "text")]


@router.get("/facets")
def facets(q: str = "", doc_type_id: Optional[int] = None, vendor_id: Optional[int] = None, project_id: Optional[int] = None,
           status: str = STATUS, date_from: str = DATE, date_to: str = DATE, received: bool = False, number: str = "", vendor_q: str = "",
           job_q: str = "", ref: str = "", notes: str = "", attention: str = ""):
    """The vendors and statuses still possible with the other filters and the search: the dropdowns narrow as you type."""
    return mirror_store().purchase_facets(**_filters(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received, number,
                                                     vendor_q, job_q, ref, notes, attention))


@router.get("/items")
def list_items(q: str = "", doc_type_id: Optional[int] = None, vendor_id: Optional[int] = None, status: str = STATUS, date_from: str = DATE,
               date_to: str = DATE, received: bool = False, sort: str = "date", desc: bool = True, page: int = Query(1, ge=1),
               page_size: int = Query(50, ge=1, le=2000), number: str = "", vendor_q: str = "", job_q: str = "", part_q: str = ""):
    """The Purchase Item list: every purchase line with its document and part, for the same kind of filters as the document list."""
    st = mirror_store()
    res = st.list_purchase_items(q=q, doc_type_id=doc_type_id, vendor_id=vendor_id, status=status, date_from=date_from, date_to=date_to,
                                 received=received, sort=sort, desc=desc, page=page, page_size=page_size, number=number, vendor_q=vendor_q,
                                 job_q=job_q, part_q=part_q)
    return {**res, "page": page, "page_size": page_size, "synced_at": st.get_meta("purchasing_synced_at")}


@router.get("/items/export")
def export_items(q: str = "", doc_type_id: Optional[int] = None, vendor_id: Optional[int] = None, status: str = STATUS, date_from: str = DATE,
                 date_to: str = DATE, received: bool = False, format: str = Query("csv"), number: str = "", vendor_q: str = "",
                 job_q: str = "", part_q: str = ""):
    """The Item list with the same filters as CSV, Excel or PDF (export_formats); unknown format -> 400."""
    import export_formats as ef
    st, rows, page = mirror_store(), [], 1
    while True:
        res = st.list_purchase_items(q=q, doc_type_id=doc_type_id, vendor_id=vendor_id, status=status, date_from=date_from, date_to=date_to,
                                     received=received, page=page, page_size=1000, number=number, vendor_q=vendor_q, job_q=job_q, part_q=part_q)
        rows += res["items"]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    cols = [ef.Col(label, key, kind) for label, key, kind in ITEM_EXPORT_COLUMNS]
    return ef.respond_export(format, "Purchase items", cols, rows, "purchase-items",
                             {"filters": {"Search": q, "Status": status, "From": date_from, "To": date_to, "Document no.": number,
                                          "Vendor contains": vendor_q, "Job contains": job_q, "Part contains": part_q,
                                          "Received goods": "included" if received else ""}})


@router.get("/attention")
def attention(q: str = "", vendor_id: Optional[int] = None, project_id: Optional[int] = None, date_from: str = DATE, date_to: str = DATE,
              received: bool = False):
    """The 'needs attention' lists with how many documents each holds (for the same search, vendor, job and date filters)."""
    st, sets = mirror_store(), _attention_sets()
    ready = st.get_meta("purchase_attach_counts") is not None
    out = []
    for code, label, hint in rules.ATTENTION:
        f = _filters(q, None, vendor_id, project_id, "", date_from, date_to, received)
        n = st.list_purchase_docs(**f, ids=sets[code], page_size=1)["total"]
        out.append({"code": code, "label": label, "hint": hint, "count": n, "ready": ready or code != "no_attachment"})
    return {"items": out}


@router.get("/lookups")
def lookups():
    return {**_lookups(), "synced_at": mirror_store().get_meta("purchasing_synced_at")}


@router.get("/next-number")
def next_number(type_id: int):
    return {"doc_no": _run(lambda: pa.next_number(type_id))}


def _chain(key: str, anchor: Optional[dict] = None) -> dict:
    rows = mirror_store().purchase_chain_rows()
    return rules.build_chain(rows, key, anchor)


@router.get("/chain")
def chain_by_number(po: str = Query(..., min_length=1, max_length=255)):
    """Every document of one purchase order, from a PO number as typed ('250142', 'PO 250142')."""
    return _chain(rules.chain_key(po))


@router.get("/{doc_id}/chain")
def doc_chain(doc_id: int):
    """The order chain the document belongs to: quote to invoice, with what is missing."""
    row = mirror_store().get_purchase_doc(doc_id)
    if row is None:
        raise _err(404, "not_found", "No such document.")
    anchor = {k: row.get(k) for k in ("id", "doc_type_id", "doc_type", "doc_no", "vendor", "status", "doc_date", "total", "line_count", "received", "ref_po")}
    return {**_chain(rules.doc_chain_key(row), anchor), "current_id": doc_id}


EXPORT_COLUMNS = [("Date", "doc_date", "date"), ("Type", "doc_type", "text"), ("Number", "doc_no", "text"), ("Vendor", "vendor", "text"),
                  ("Job", "job", "text"), ("Status", "status", "text"), ("Ref.", "ref_text", "text"), ("Lines", "line_count", "number"), ("Total", "total", "money")]


@router.get("/export")
def export_docs(q: str = "", doc_type_id: Optional[int] = None, vendor_id: Optional[int] = None, project_id: Optional[int] = None,
                status: str = STATUS, date_from: str = DATE, date_to: str = DATE, received: bool = False, format: str = Query("csv"), number: str = "", vendor_q: str = "", job_q: str = "",
                ref: str = "", notes: str = "", attention: str = ""):
    """The list with the same filters as CSV, Excel or PDF (export_formats); unknown format -> 400."""
    import export_formats as ef
    st, rows, page = mirror_store(), [], 1
    f = _filters(q, doc_type_id, vendor_id, project_id, status, date_from, date_to, received, number, vendor_q, job_q, ref, notes, attention)
    types = _lookups().get("types", [])
    while True:
        res = st.list_purchase_docs(**f, page=page, page_size=1000)
        rows += [{**r, "doc_date": str(r.get("doc_date") or "")[:10], "ref_text": _ref_text(r, types)} for r in res["items"]]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    cols = [ef.Col(label, key, kind) for label, key, kind in EXPORT_COLUMNS]
    return ef.respond_export(format, "Purchase documents", cols, rows, "purchase-documents",
                             {"filters": {"Search": q, "Status": status, "From": date_from, "To": date_to,
                                          "Document no.": number, "Vendor contains": vendor_q, "Job contains": job_q,
                                          "Ref.": ref, "Notes": notes, "Received goods": "included" if received else ""}})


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
    doc, lines = _run(lambda: pa.save_lines(doc_id, body.lines, expected_modified=body.expected_modified, removed=body.removed),
                      doc_id, drop_on_missing=False)
    row = _enrich(doc, len(lines), rules.doc_total(lines))
    mirror_store().upsert_purchase_doc(row)
    _sync_items(row, lines)
    return {"doc": row, "lines": [_line_out(ln) for ln in lines]}


@router.get("/{doc_id}/references")
def doc_references(doc_id: int):
    return {"refs": _run(lambda: pa.list_references(doc_id), doc_id)}


@router.delete("/{doc_id}")
def delete_doc(doc_id: int):
    _run(lambda: pa.delete_doc(doc_id), doc_id)
    mirror_store().remove_purchase_doc(doc_id)
    mirror_store().remove_items_for_doc(doc_id)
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
    _bump_attachments(doc_id, 1)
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
    _bump_attachments(doc_id, -1)
    real = pdocs.inside(pdocs.attachments_dir(), f["path"]) if f.get("path") else None
    if real is not None:
        try:
            real.unlink(missing_ok=True)
        except OSError as e:     # the row is already gone; a locked file must not turn that into a 500
            logger.warning("attachment file %s could not be removed: %s", real, e)
    return {"deleted": file_id}


# -- printable PDF --------------------------------------------------------------------------------------------------------

def _pdf_for(doc_id: int):
    """Build the PDF and file it in the vendor folder (purchasing_rules.pdf_path). Returns (bytes, path, header, saved-or-error headers)."""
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
    if not pdocs.reachable(root):
        raise _err(503, "folder_unreachable", f"The vendor documents folder cannot be reached ({root}), so no PDF was filed.")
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
    return data, path, row, headers


@router.post("/{doc_id}/pdf")
def make_pdf(doc_id: int):
    """Build the PDF, file it in the vendor folder and return it to show in the card. A folder that cannot be written still returns the PDF,
    with X-Save-Error saying why; X-Saved-To names the file when it was saved (both URL-quoted)."""
    data, _path, _row, headers = _pdf_for(doc_id)
    return Response(content=data, media_type="application/pdf", headers=headers)


@router.get("/{doc_id}/contact")
def pdf_contact(doc_id: int):
    """Who the PDF goes to: the contact linked to the document (its vendor), for the small card shown before sending."""
    row = _run(lambda: pa.require_doc(doc_id), doc_id)
    c = mirror_store().get_contact(row["vendor_id"]) if row.get("vendor_id") else None
    if not c:
        raise _err(404, "no_contact", "This document has no contact linked to it. Choose the vendor first.")
    return {"id": c["id"], "company": c.get("company") or "", "name": " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x),
            "job_title": c.get("job_title") or "", "email": c.get("email") or "",
            "phone": c.get("business_phone") or c.get("direct_phone_1") or c.get("mobile_phone_1") or ""}


class EmailPdf(BaseModel):
    """The message as edited in the card; blank fields keep the standard text."""
    model_config = ConfigDict(extra="forbid")
    subject: str = Field("", max_length=200)
    body: str = Field("", max_length=5000)


@router.post("/{doc_id}/outlook-draft")
def outlook_draft(doc_id: int, payload: EmailPdf | None = None):
    """An unsent .eml draft (To, subject, body, PDF attached) that opens in Outlook as an editable message. The Hub sends nothing, so this
    works with email switched off and the test-mode redirect does not apply."""
    import export_formats as ef
    from email.message import EmailMessage as MimeMessage
    payload = payload or EmailPdf()
    c = pdf_contact(doc_id)
    to = (c["email"] or "").strip()
    if not mail_security.is_valid_email(to):
        raise _err(422, "no_email", f"{c['company'] or 'This contact'} has no valid email address. Add one on the Contacts page first.")
    data, path, row, _headers = _pdf_for(doc_id)
    label = " ".join(x for x in (row.get("doc_type"), row.get("doc_no")) if x)
    m = MimeMessage()
    m["To"], m["X-Unsent"] = to, "1"            # X-Unsent makes Outlook open it as a draft to edit, not as a received message
    m["Subject"] = " ".join((payload.subject.strip() or f"{label} - {c['company']}".rstrip(" -")).split())
    m.set_content(payload.body.strip() or "Hello" + (" " + c["name"] if c["name"] else "") + ",\n\nPlease find " + label + " attached.\n\nChicago BiFold")
    m.add_attachment(data, maintype="application", subtype="pdf", filename=path.name)
    eml = bytes(m)
    headers = {"Content-Disposition": f'attachment; filename="{ef._safe_stem(path.stem)}.eml"'}
    try:                                         # keep a copy in <Vendor Documents>\Mail, same name overwritten; never blocks the draft
        mail_dir = pdocs.vendor_dir() / "Mail"
        target = mail_dir / f"{ef._safe_stem(path.stem)}.eml"
        if pdocs.inside(mail_dir.parent, target) is None:
            raise OSError("the file would land outside the vendor folder")
        mail_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(eml)
        headers["X-Saved-To"] = quote(str(target))
    except OSError as e:
        logger.warning("Outlook draft for %s not saved to the Mail folder: %s", doc_id, e)
        headers["X-Save-Error"] = quote(str(e)[:200])
    return Response(content=eml, media_type="message/rfc822", headers=headers)
