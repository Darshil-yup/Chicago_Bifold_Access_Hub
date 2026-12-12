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

import module_access
import part_documents as pdoc
import part_pictures as pp
import parts_access as pa
import parts_duplicates as pdup
import parts_rules as rules
from email_access import EmailConfigUnavailable
from mirror.store import mirror_store

logger = logging.getLogger("hub.part_routes")

router = APIRouter(prefix="/api/dashboard/parts", tags=["parts"], dependencies=[Depends(module_access.guard("PartsList", owner_only=module_access.parts_owner_only))])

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
    contacts = st.get_meta("part_contact_names") or {}  # every contact, not just Vendor-typed ones
    fin = next((f for f in st.get_finishes() if f["id"] == row.get("finish_id")), None) or {}
    old = st.get_part_card(row["id"]) or {}
    out = dict(row)
    out.update(part_type=name("types", row.get("part_type_id")), vendor=contacts.get(str(row.get("vendor_id"))) or name("vendors", row.get("vendor_id")) or old.get("vendor") or "",
               manufacturer=contacts.get(str(row.get("manufacturer_id"))) or old.get("manufacturer") or "", price_uom=name("uoms", row.get("price_uom_id")),
               finish=fin.get("color") or fin.get("description") or "", finish_code=fin.get("code") or "",
               purchase_price=(old.get("purchase_price") if old.get("purchase_price") is not None else rules.list_price(None, row.get("effective_purchase_price"))),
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
        # ACE can serve a copy a few seconds old: only refresh the cache when it is not older than ours
        st, cur = mirror_store(), e.current
        have = st.get_part_card(cur["id"]) if cur and cur.get("id") is not None else None
        if cur and (have is None or str(cur.get("date_modified") or "") >= str(have.get("date_modified") or "")):
            st.upsert_part_card(_enrich(cur))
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


def _filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued, priced=False) -> dict:
    return dict(q=q, part_type_id=part_type_id, vendor_id=vendor_id, finish_id=finish_id, cbf=cbf, vendor_part=vendor_part,
                description=description, discontinued=discontinued, priced=priced)


@router.get("")
def list_parts(q: str = "", part_type_id: Optional[int] = None, vendor_id: Optional[int] = None, finish_id: Optional[int] = None,
               cbf: str = "", vendor_part: str = "", description: str = "", discontinued: str = DISC, sort: str = "cbf",
               desc: bool = False, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=2000), priced: bool = False):
    st = mirror_store()
    f = _filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued, priced)
    res = st.list_part_cards(**f, sort=sort, desc=desc, page=page, page_size=page_size)
    return {"items": res["items"], "total": res["total"], "page": page, "page_size": page_size, "counts": st.part_type_counts(**f),
            "synced_at": st.get_meta("parts_synced_at")}


@router.get("/facets")
def facets(q: str = "", part_type_id: Optional[int] = None, vendor_id: Optional[int] = None, finish_id: Optional[int] = None,
           cbf: str = "", vendor_part: str = "", description: str = "", discontinued: str = DISC, priced: bool = False):
    """Which vendors, finishes and types still have parts under the other filters, so the three lists can shrink as the search narrows."""
    return mirror_store().part_facets(**_filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued, priced))


@router.get("/lookups")
def lookups():
    st = mirror_store()
    look = _lookups()
    return {**look, "finishes": st.get_finishes(), "synced_at": st.get_meta("parts_synced_at"),
            "finishes_error": st.get_meta("finishes_error") or None}


# -- duplicates (same CBF part number on more than one row; the oldest row is the original) -----------------------------------

def _all_cards() -> list:
    st, out, page = mirror_store(), [], 1
    while True:
        res = st.list_part_cards(discontinued="all", page=page, page_size=5000)
        out += res["items"]
        if len(out) >= res["total"] or not res["items"]:
            return out
        page += 1


@router.get("/duplicates/count")
def duplicates_count():
    """The number on the Duplicates button: duplicate entries (originals not counted), from the Hub's copy so it costs nothing."""
    return {"count": pdup.count(_all_cards())}


@router.get("/duplicates")
def duplicates():
    """Each duplicated part number with its original and its duplicates side by side, and how many lines of each area use every row (live from Access)."""
    groups = pdup.group_rows(_all_cards())
    ids = [int(r["id"]) for g in groups for r in [g["original"], *g["duplicates"]]]
    used = _run(lambda: _usage(ids)) if ids else {}

    def card(r):
        u = used.get(int(r["id"]), {})
        return {**{k: r.get(k) for k in ("id", "cbf_part_no", "vendor_part_no", "manufacturer_part_no", "part_description", "part_type", "vendor",
                                         "finish", "list_purchase_price", "sales_price", "discontinued", "date_created", "date_modified")},
                "uses": {pdup.AREAS[t]: n for t, n in u.items()}, "used_total": sum(u.values())}
    return {"count": sum(len(g["duplicates"]) for g in groups), "areas": list(pdup.AREAS.values()),
            "groups": [{"cbf": g["cbf"], "original": card(g["original"]), "duplicates": [card(d) for d in g["duplicates"]]} for g in groups],
            "note": "Invoice lines hold text, not a part, so there is nothing to switch on invoices."}


def _usage(ids):
    from access_bridge_test import get_connection
    conn = get_connection()
    try:
        return pdup.usage(conn, ids)
    finally:
        conn.close()


class SwitchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    duplicate_id: int
    original_id: int


def _switch(fn):
    try:
        return _run(fn)
    except pdup.SwitchError as e:
        raise _err(409, "not_duplicates", e.message)


@router.get("/duplicates/{pid}/documents")
def duplicate_documents(pid: int):
    """The purchase documents, MTO documents and inventory count dates that use one part (read live from Access), so each can be opened."""
    def read():
        from access_bridge_test import get_connection
        conn = get_connection()
        try:
            return pdup.documents(conn, pid)
        finally:
            conn.close()
    return _run(read)


@router.post("/duplicates/switch")
def duplicates_switch(body: SwitchBody):
    """Point every purchase line, MTO line and inventory count of one duplicate at its original."""
    return _switch(lambda: pdup.switch(body.duplicate_id, body.original_id))


@router.post("/duplicates/switch-all")
def duplicates_switch_all():
    """Do that for every duplicate in the parts list."""
    return _switch(pdup.switch_all)


@router.get("/next-number")
def next_number(part_type_id: int, vendor_id: Optional[int] = None, vendor_part: str = "", finish_id: Optional[int] = None):
    st, look = mirror_store(), _lookups()
    ptype = next((t["name"] for t in look["types"] if t["id"] == part_type_id), "")
    vendor = next((v["name"] for v in look["vendors"] if v["id"] == vendor_id), "")
    fin = next((f for f in st.get_finishes() if f["id"] == finish_id), None) or {}
    return {"cbf_part_no": _run(lambda: pa.generate_number(part_type_id, part_type_name=ptype, vendor_name=vendor,
                                                           vendor_part_no=vendor_part, finish_code=fin.get("code") or ""))}


PRICE_COLUMNS = [("Part type", "part_type", "text"), ("Vendor", "vendor", "text"), ("CBF part no", "cbf_part_no", "text"),
                 ("Vendor part no", "vendor_part_no", "text"), ("Finish", "finish", "text"), ("Description", "part_description", "text"),
                 ("Purchase price", "purchase_price", "money"), ("Sales price", "sales_price", "money")]


def _price_row(r: dict) -> dict:
    return {k: r.get(k) for k in ("id", "part_type", "vendor", "cbf_part_no", "vendor_part_no", "finish", "part_description",
                                  "purchase_price", "sales_price")}


@router.get("/price-list")
def price_list(q: str = "", part_type_id: Optional[int] = None, vendor_id: Optional[int] = None, finish_id: Optional[int] = None,
               cbf: str = "", vendor_part: str = "", description: str = "", discontinued: str = DISC, sort: str = "cbf",
               desc: bool = False, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), priced: bool = False):
    st = mirror_store()
    f = _filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued, priced)
    res = st.list_part_cards(**f, sort=sort, desc=desc, page=page, page_size=page_size)
    return {"items": [_price_row(r) for r in res["items"]], "total": res["total"], "page": page, "page_size": page_size,
            "synced_at": st.get_meta("parts_synced_at")}


@router.get("/price-list/export")
def price_list_export(q: str = "", part_type_id: Optional[int] = None, vendor_id: Optional[int] = None, finish_id: Optional[int] = None,
                      cbf: str = "", vendor_part: str = "", description: str = "", discontinued: str = DISC, format: str = Query("csv"), view: str = "price",
                      priced: bool = False):
    import export_formats as ef
    fmt = (format or "csv").strip().lower()
    if fmt not in ef.FORMATS:
        raise HTTPException(status_code=400, detail=f"Unknown export format '{format}'. Use csv, xlsx or pdf.")
    st, rows, page = mirror_store(), [], 1
    f = _filters(q, part_type_id, vendor_id, finish_id, cbf, vendor_part, description, discontinued, priced)
    while True:
        res = st.list_part_cards(**f, page=page, page_size=1000)
        rows += [_price_row(r) for r in res["items"]]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    lst = view == "list"  # the Parts tab exports the six list columns, no prices
    cols = [ef.Col(label, key, kind) for label, key, kind in (PRICE_COLUMNS[:6] if lst else PRICE_COLUMNS)]
    return ef.respond_export(fmt, "Parts list" if lst else "Part price list", cols, rows, "parts-list" if lst else "part-price-list",
                             {"filters": {"Search": q, "Show": {"no": "Active", "yes": "Discontinued", "all": ""}[discontinued]}})


@router.get("/hardware-price-sheet")
def hardware_price_sheet(format: str = Query("pdf")):
    """The customer price sheet for BiFold hardware (the workbook's Hardware Price sheet): active Hardware parts that have a sales price.
    pdf is the printable sheet; csv and xlsx are the same rows. 404 when no hardware part has a sales price yet."""
    import export_formats as ef
    import hardware_sheet as hs
    fmt = (format or "pdf").strip().lower()
    if fmt not in ef.FORMATS:
        raise HTTPException(status_code=400, detail=f"Unknown export format '{format}'. Use csv, xlsx or pdf.")
    st, cards, page = mirror_store(), [], 1
    while True:
        res = st.list_part_cards(**_filters("", None, None, None, "", "", "", "no"), page=page, page_size=1000)
        cards += res["items"]
        if not res["items"] or len(cards) >= res["total"]:
            break
        page += 1
    rows = hs.sheet_rows(cards)
    if not rows:
        raise _err(404, "no_prices", "No active Hardware part has a sales price yet, so there is nothing to list. Enter the sales prices on the parts first.")
    if fmt == "pdf":
        import invoice_rules
        from fastapi.responses import Response
        data = hs.build_pdf(rows, invoice_rules.settings(st.get_meta("invoice_settings") or {}))
        return Response(content=data, media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="hardware-price-list.pdf"'})
    cols = [ef.Col("#", "n", "number")] + [ef.Col(label, key, kind) for label, key, kind in
                                        zip(hs.COLUMNS, ("sku", "mfr_part_no", "color", "name", "weight", "dimension", "price"),
                                            ("text",) * 6 + ("money",))]
    return ef.respond_export(fmt, "Hardware price list", cols, rows, "hardware-price-list")


@router.get("/{pid}")
def get_part(pid: int):
    row = mirror_store().get_part_card(pid)
    if row is None:
        raise _err(404, "not_found", "No such part.")
    n = _run(lambda: pa.count_documents(row["cbf_part_no"])) if row.get("cbf_part_no") else 0
    return {**row, "documents_count": n}


@router.get("/{pid}/price-history")
def part_price_history(pid: int):
    """Every purchase line for the part (quote to invoice), newest first, with the vendor-invoice price steps. Read live from Access."""
    rows = _run(lambda: pa.price_history(pid), pid)
    st = mirror_store()
    for r in rows:
        doc = st.get_purchase_doc(r["doc_id"]) or {}
        r["vendor"] = doc.get("vendor") or ""
    return {"rows": rows, "summary": rules.price_summary(rows)}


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


# -- picture --------------------------------------------------------------------------------------------------------------

def _picture_part(pid: int) -> tuple:
    row = _run(lambda: pa.require_part(pid), pid)
    if not (row.get("cbf_part_no") or "").strip():
        raise _err(422, "no_part_number", "Give the part a CBF part number before changing its picture.")
    base = pp.base_dir()
    if not pdoc.reachable(base):
        raise _err(503, "folder_unreachable", f"The pictures folder cannot be reached ({base}), so nothing was changed.")
    return row, base


def _store_picture(row: dict, has_image: bool) -> dict:
    """Put the saved part in the mirror (card and the app's parts list) and make the picture server forget the old picture."""
    st = mirror_store()
    card = _enrich(row)
    card["has_image"] = has_image
    st.upsert_part_card(card)
    st.set_part_has_image(row["cbf_part_no"], has_image)
    pp.forget(row["cbf_part_no"])
    return card


@router.post("/{pid}/picture")
def replace_picture(pid: int, file: UploadFile = File(...)):
    """Save the uploaded picture as <CBF part no>.<ext> in the pictures folder, where the Hub looks first. A picture of that name the part
    already had is kept in the _removed folder, not deleted. Access is not written: T_Parts.PartPicture is a multi-valued field, which
    Access refuses to update."""
    row, base = _picture_part(pid)
    data = file.file.read(pp.MAX_BYTES + 1)
    if len(data) > pp.MAX_BYTES:
        raise _err(413, "too_big", "That picture is larger than 10 MB.")
    ext = pp.sniff(data) if data else None
    if ext is None:
        raise _err(415 if data else 422, "bad_type" if data else "invalid",
                   "That file is not a picture. Use a JPG, PNG, GIF, WebP or BMP." if data else "The file is empty.")
    mine, _shared = pp.classify(base, row, mirror_store().picture_refs())
    target = base / f"{pp.file_stem(row['cbf_part_no'])}{ext}"
    try:
        if target.exists():
            pp.archive(base, target, keep=True)
        # the same part number under another file type would outrank the new picture: put it aside first
        for f in mine:
            if f.name.lower() != target.name.lower() and f.stem.lower() == target.stem.lower():
                pp.archive(base, f)
        pp.save(base, row["cbf_part_no"], data, ext)
    except OSError as e:
        raise _err(503, "folder_unreachable", f"Could not save the picture. {e}")
    return _store_picture(row, True)


@router.delete("/{pid}/picture")
def remove_picture(pid: int):
    """Move the part's picture file(s) into the _removed folder. Refused while another part shares a file that would keep the picture
    showing. Access is not written (PartPicture is multi-valued; see replace_picture)."""
    row, base = _picture_part(pid)
    mine, shared = pp.classify(base, row, mirror_store().picture_refs())
    if shared:
        raise _err(409, "shared_picture", "This picture file is also used by another part, so it cannot be removed from this part alone. "
                   "Upload a new picture to replace it.", files=[f.name for f in shared])
    try:
        for f in mine:
            pp.archive(base, f)
    except OSError as e:
        raise _err(503, "folder_unreachable", f"The picture file could not be moved. {e}")
    return _store_picture(row, False)
