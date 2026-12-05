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
    """The filing rule: <Vendor Documents>\\<vendor>\\<type FolderName>\\<yyyymmdd> - <Doc_No> - <job name>.pdf, as in the client's own
    files (20230202 - PO230004 - Jim N Nicks Rome.pdf); the type is the folder, not part of the name. The date is the document
    date (today when blank); each part is made safe as one file or folder name."""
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


# -- order chain: the documents that belong to one purchase order ---------------------------------------------------------------------
# T_PurchaseDocType in stage order. Fixed because the Access table is fixed (the Hub already hard-codes PO_TYPE_ID above).
STAGES = [(1, "QR", "Quote Request"), (2, "QT", "Vendor Quote"), (3, "PO", "Purchase Order"), (4, "AK", "Vendor Acknowledgement"),
          (5, "SO", "Vendor Sales Order"), (6, "PL", "Vendor Packing List"), (7, "IN", "Vendor Invoice"), (8, "CM", "Vendor Credit Memo")]
_PL, _IN = 6, 7


def chain_key(text) -> str:
    """What ties a document to its purchase order. Vendor documents keep only the digits in RefPO ('250142') while the PO is numbered
    'PO250142' or 'PO 250142', so compare with spaces, punctuation and a leading PO dropped."""
    k = re.sub(r"[^A-Z0-9]", "", str(text or "").upper())
    return k[2:] if re.fullmatch(r"PO\d+", k) else k


def doc_chain_key(doc: dict) -> str:
    return chain_key(doc.get("doc_no") if doc.get("doc_type_id") == PO_TYPE_ID else doc.get("ref_po"))


def build_chain(rows: Iterable[dict], key: str, anchor: Optional[dict] = None) -> dict:
    """The documents sharing `key`, grouped by stage in order, with plain-English notes about what is missing. `anchor` (the document the
    user opened) is always included, even when it carries no PO reference."""
    docs = [r for r in rows if key and doc_chain_key(r) == key]
    if anchor is not None and all(d["id"] != anchor["id"] for d in docs):
        docs.append(anchor)
    docs.sort(key=lambda d: (str(d.get("doc_date") or ""), d["id"]))
    stages, by_type = [], {}
    for type_id, code, name in STAGES:
        mine = [d for d in docs if d.get("doc_type_id") == type_id]
        by_type[type_id] = mine
        stages.append({"doc_type_id": type_id, "code": code, "doc_type": name, "docs": mine, "total": round(sum(float(d.get("total") or 0) for d in mine), 2)})
    other = [d for d in docs if d.get("doc_type_id") not in by_type]
    if other:
        stages.append({"doc_type_id": None, "code": "", "doc_type": "No type", "docs": other, "total": 0})
    notes = []
    if not key and anchor is not None:
        notes.append("This document has no PO reference, so it is not linked to an order.")
    elif docs and not by_type[PO_TYPE_ID]:
        notes.append("No purchase order was found with this number.")
    if len(by_type[PO_TYPE_ID]) > 1:
        notes.append(f"{len(by_type[PO_TYPE_ID])} purchase orders share this number. Check they belong together.")
    if by_type[_PL] and not by_type[_IN]:
        notes.append("Goods were received but there is no vendor invoice yet.")
    elif by_type[_IN] and not by_type[_PL]:
        notes.append("There is an invoice but no packing list.")
    elif by_type[PO_TYPE_ID] and not by_type[_PL] and not by_type[_IN]:
        notes.append("Nothing has been received or invoiced yet.")
    open_n = sum(1 for d in docs if d.get("status") == "Open")
    if open_n:
        notes.append(f"{open_n} document{'s are' if open_n != 1 else ' is'} still Open.")
    return {"key": key, "stages": stages, "count": len(docs), "notes": notes}


# -- needs attention: the lists a document controller works through ---------------------------------------------------------------------
VENDOR_TYPE_IDS = {2, 4, 5, 6, 7, 8}     # T_PurchaseDocType.DocOwner = 'Vendor': the paper comes from the vendor, so it should be attached
ATTENTION = [("open_invoices", "Open invoices", "Vendor invoices still marked Open."),
             ("uninvoiced", "Received, not invoiced", "Packing lists whose order has no vendor invoice yet."),
             ("no_packing", "Invoice, no packing list", "Vendor invoices whose order has no packing list."),
             ("open_po", "Open PO, nothing received", "Open purchase orders with no packing list and no invoice."),
             ("no_attachment", "No attachment", "Vendor documents with no file attached (our own POs and quote requests are left out).")]


def attention_ids(rows: Iterable[dict], attach_counts: Optional[dict]) -> dict:
    """{category code: set of document ids}. `attach_counts` is {document id as text: attachment rows}; None means the counts have not
    been read yet, so the attachment category stays empty instead of flagging every document."""
    out = {code: set() for code, _, _ in ATTENTION}
    chains: dict = {}
    for r in rows:
        key = doc_chain_key(r)
        if key:
            chains.setdefault(key, []).append(r)
        if r.get("doc_type_id") == _IN and r.get("status") == "Open":
            out["open_invoices"].add(r["id"])
        if attach_counts is not None and r.get("doc_type_id") in VENDOR_TYPE_IDS and not r.get("received") and not attach_counts.get(str(r["id"])):
            out["no_attachment"].add(r["id"])
    for docs in chains.values():
        types = {d.get("doc_type_id") for d in docs}
        ids = lambda t, only_open=False: {d["id"] for d in docs if d.get("doc_type_id") == t and (not only_open or d.get("status") == "Open")}
        if _PL in types and _IN not in types:
            out["uninvoiced"] |= ids(_PL)
        if _IN in types and _PL not in types:
            out["no_packing"] |= ids(_IN)
        if PO_TYPE_ID in types and not types & {_PL, _IN}:
            out["open_po"] |= ids(PO_TYPE_ID, True)
    return out


# -- the Item list: every purchase line with its document and part (Access form "Purchase Item List") --------------------------------
def item_row(line: dict, doc: dict, part: Optional[dict], uoms: dict) -> dict:
    """One line shaped for the Item list: the line, the names of its part and unit, and the columns of its document that the list filters on."""
    part = part or {}
    qty, price = float(line.get("qty") or 0), float(line.get("unit_price") or 0)
    out = {"id": line["id"], "doc_id": line.get("doc_id"), "item_no": line.get("item_no"), "part_id": line.get("part_id"),
           "cbf_part_no": part.get("cbf_part_no") or "", "vendor_part_no": part.get("vendor_part_no") or "",
           "part_description": part.get("part_description") or "", "size": line.get("size") or "", "qty": qty,
           "uom": uoms.get(line.get("uom_id"), ""), "unit_price": price, "ext_price": round(qty * price, 2),
           "expected_date": str(line.get("expected_date") or "")[:10], "part_status": line.get("part_status") or "",
           "notes_part": line.get("notes_part") or "", "doc_type_id": doc.get("doc_type_id"), "doc_code": doc.get("doc_code") or "",
           "doc_no": doc.get("doc_no") or "", "doc_date": str(doc.get("doc_date") or "")[:10], "doc_status": doc.get("status") or "",
           "vendor_id": doc.get("vendor_id"), "vendor": doc.get("vendor") or "", "job": doc.get("job") or "",
           "received": bool(doc.get("received"))}
    out["search_text"] = " ".join(str(out[k]) for k in ("cbf_part_no", "vendor_part_no", "part_description", "size", "notes_part", "doc_no", "vendor", "job")).lower()
    return out
