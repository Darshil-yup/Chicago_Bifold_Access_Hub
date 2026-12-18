# access-hub/invoice_routes.py
"""
Invoice API for the owner dashboard: the invoice list (from the mirror), the card (header from the mirror, lines and the job's payments
read live from Access), create / save (header and lines in one Access transaction) / delete, the next-number suggestion, payments,
the printable PDF filed in the Invoice Documents folder, the list export, and the two prefilled drafts (deposit from a job, final or
card from a deposit). Every write goes straight to Access (invoice_access) and the saved header is put back in the mirror at once,
with the job's balance worked out again. Owner session only (dashboard_auth.require_dashboard). Until the tables tool has run on the
back end every Access call answers 503 tables_missing and the list carries the missing table names.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Any, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

import module_access
import invoice_access as ia
import invoice_packages as pk
import invoice_documents as idocs
import invoice_pdf
import invoice_rules as rules
from email_access import EmailConfigUnavailable
from mirror.store import mirror_store

logger = logging.getLogger("hub.invoice_routes")

_GUARD = module_access.guard("Invoice")
router = APIRouter(prefix="/api/dashboard/invoices", tags=["invoices"], dependencies=[Depends(_GUARD)])

LOOKUP_KEYS = ("jobs", "contacts", "tax_statuses", "ship_vias", "ship_terms", "freight_terms", "payment_terms", "product_types", "payment_methods", "package_types",
               "types", "statuses", "status_flow", "freight_generic", "freight_rows", "nmfc_items", "help")
DATE = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
STATUS = Query("", max_length=30)       # the names come from T_Invoice_Statuses / T_Invoice_Types, so they are not fixed here
TYPE = Query("", max_length=30)


class InvoiceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    lines: list[dict[str, Any]] = Field(default_factory=list)


class InvoiceSave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)
    lines: list[dict[str, Any]] = Field(default_factory=list)
    removed: list[int] = Field(default_factory=list)   # ids of existing lines the user removed; nothing else is deleted
    expected_modified: Optional[str] = None
    revise: bool = False        # the owner changes a printed, paid or void invoice: it is saved as the next revision


class ValuesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    values: dict[str, Any] = Field(default_factory=dict)


def _err(status: int, code: str, message: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


def follow_access(look: dict, cfg: dict) -> None:
    """Make the invoice rules follow the tables the client edits in Access (read into `look` and `cfg` by the mirror refresh)."""
    rules.use(look, cfg)
    pk.use(look, cfg)


def _today() -> date:
    return date.today()


def _lookups() -> dict:
    return mirror_store().get_meta("invoice_lookups") or {k: [] for k in LOOKUP_KEYS}


def _cfg() -> dict:
    """The settings, and (as a side effect, because every save and every PDF asks for them) the rule tables of Access: invoice types, statuses and
    status flow, the freight classes and the default deposit percent."""
    cfg = rules.settings(mirror_store().get_meta("invoice_settings") or {})
    follow_access(_lookups(), cfg)
    return cfg


def _received(inquiry_id) -> Decimal:
    raw = (mirror_store().get_meta("invoice_received") or {}).get(str(inquiry_id))
    return Decimal(raw) if raw else Decimal(0)


def _rebalance(inquiry_id) -> float:
    """Work the job's outstanding balance out again from the mirror's invoices and the payments known for the job."""
    if inquiry_id is None:
        return 0.0
    st = mirror_store()
    out = float(rules.job_balance(st.invoices_for_job(inquiry_id), _received(inquiry_id))["outstanding"])
    st.set_job_balance(inquiry_id, out)
    return out


def _enrich(row: dict) -> dict:
    """A header from Access (ids only) with the names the screens show. A name the lists do not have yet keeps the last one known."""
    st = mirror_store()
    out = rules.with_names(row, rules.name_maps(_lookups()))
    old = st.get_invoice(row["id"]) or {}
    for key, name in (("inquiry_id", "job"), ("inquiry_id", "job_no"), ("bill_to_id", "customer"), ("ship_to_id", "ship_to")):
        if not out[name] and row.get(key) and old.get(key) == row.get(key):
            out[name] = old.get(name) or ""
    out["balance"] = float(old.get("balance") or 0)
    return out


def _store(row: dict, old_job=None) -> dict:
    """Put a saved header in the mirror and re-work the balance of its job (and of the job it moved from)."""
    st = mirror_store()
    st.upsert_invoice(row)
    for job in {old_job, row.get("inquiry_id")} - {None}:
        _rebalance(job)
    return st.get_invoice(row["id"]) or row


def _money_out(t: dict) -> dict:
    return {k: float(v) for k, v in t.items()}


def _run(fn, invoice_id: Optional[int] = None, *, drop_on_missing: bool = True):
    """Call an invoice_access function and turn its errors into the API's error shapes."""
    try:
        return fn()
    except rules.InvoiceError as e:
        raise _err(422, "invalid", "Fix the highlighted fields.", fields=e.fields)
    except ia.DuplicateNumber as e:
        raise _err(409, "duplicate_invoice_number", "Another invoice already uses this number.", matches=e.matches)
    except ia.TablesMissing as e:
        raise _err(503, "tables_missing", f"{e} Run tools\\add_invoice_tables_to_access.py on the back end first.", missing=e.missing)
    except ia.ConflictError as e:
        who = e.modified_by or "someone else"
        # ACE can serve a copy a few seconds old: only refresh the cache when Access's copy is not older than ours
        st, cur = mirror_store(), e.current
        have = st.get_invoice(cur["id"]) if cur and cur.get("id") is not None else None
        if cur and (have is None or str(cur.get("date_modified") or "") >= str(have.get("date_modified") or "")):
            st.upsert_invoice(_enrich(cur))
        when = str(e.date_modified or "").replace("T", " ")
        raise _err(409, "conflict", f"This invoice was changed by {who}{f' ({when})' if when else ''}. Reload it and try again.",
                   modified_by=e.modified_by, date_modified=e.date_modified)
    except ia.ReferencedError as e:
        raise _err(409, "referenced", "This invoice has payments recorded against it and cannot be deleted.", refs=e.refs)
    except ia.NotFound:
        if invoice_id is not None and drop_on_missing:
            mirror_store().remove_invoice(invoice_id)
        raise _err(404, "not_found", "No such invoice or payment.")
    except ia.SavedNotReread:
        raise _err(503, "saved_unconfirmed", "Saved in Access but could not be re-read; it will appear within a minute.")
    except EmailConfigUnavailable as e:
        raise _err(503, "access_down", f"Access is not reachable, so nothing was saved. {e}")
    except Exception as e:  # noqa: BLE001
        if type(e).__module__.split(".")[0] == "pyodbc":
            logger.warning("Access error during invoice request: %s", e)
            raise _err(503, "access_down", "Access returned an error, so nothing may have been saved. Check the invoice and try again.")
        raise


def _filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes) -> dict:
    return dict(q=q, invoice_type=invoice_type, status=status, date_from=date_from, date_to=date_to, inquiry_id=inquiry_id, number=number,
                customer_q=customer_q, job_q=job_q, notes=notes)


@router.get("")
def list_invoices(q: str = "", invoice_type: str = TYPE, status: str = STATUS, date_from: str = DATE, date_to: str = DATE,
                  inquiry_id: Optional[int] = None, sort: str = "date", desc: bool = True, page: int = Query(1, ge=1),
                  page_size: int = Query(50, ge=1, le=2000), number: str = "", customer_q: str = "", job_q: str = "", notes: str = ""):
    st = mirror_store()
    f = _filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes)
    res = st.list_invoices(**f, sort=sort, desc=desc, page=page, page_size=page_size)
    return {"items": res["items"], "total": res["total"], "page": page, "page_size": page_size, "counts": st.invoice_type_counts(**f),
            "synced_at": st.get_meta("invoices_synced_at"), "missing": st.get_meta("invoice_tables_missing") or []}


@router.get("/facets")
def facets(q: str = "", invoice_type: str = TYPE, status: str = STATUS, date_from: str = DATE, date_to: str = DATE,
           inquiry_id: Optional[int] = None, number: str = "", customer_q: str = "", job_q: str = "", notes: str = ""):
    """The statuses still possible with the search and the other filters: the Status list narrows as you search."""
    return mirror_store().invoice_facets(**_filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes))


@router.get("/lookups")
def lookups(who: dict = Depends(_GUARD)):
    cfg = _cfg()
    st = mirror_store()
    look = _lookups()
    used = st.invoice_names()
    have = {"invoice_type": {n.lower() for n in rules.type_names()}, "status": {n.lower() for n in rules.status_names()}}
    unknown = {"types": [n for n in used["invoice_type"] if n.lower() not in have["invoice_type"]], "statuses": [n for n in used["status"] if n.lower() not in have["status"]]}
    rule_lists = ("types", "statuses", "status_flow", "freight_generic", "freight_rows", "nmfc_items")      # the Hub applies these itself; the page gets the catalog
    return {**{k: v for k, v in look.items() if k not in rule_lists + ("help",)}, "is_owner": bool(who.get("owner")), "catalog": rules.catalog(), "unknown_names": unknown, "help": rules.help_texts(look.get("help")),
            "settings": {"cc_percent": float(cfg["cc_percent"]), "cc_fixed": float(cfg["cc_fixed"]), "freight_markup": float(cfg["freight_markup"]),
                         "suggest_number": cfg["suggest_number"], "deposit_percent": float(cfg["deposit_percent"]), "default_ship_via": cfg["default_ship_via"]},
            "synced_at": st.get_meta("invoices_synced_at"), "missing": st.get_meta("invoice_tables_missing") or []}


@router.get("/next-number")
def next_number():
    return {"invoice_no": _run(lambda: ia.next_number(enabled=_cfg()["suggest_number"]))}


EXPORT_COLUMNS = [("Date", "invoice_date", "date"), ("Type", "invoice_type", "text"), ("Number", "invoice_no", "text"),
                  ("Customer", "customer", "text"), ("Job", "job", "text"), ("Job no.", "job_no", "text"), ("Status", "status", "text"),
                  ("Total due", "total_due", "money"), ("Job balance", "balance", "money")]


@router.get("/export")
def export_invoices(q: str = "", invoice_type: str = TYPE, status: str = STATUS, date_from: str = DATE, date_to: str = DATE,
                    inquiry_id: Optional[int] = None, format: str = Query("csv"), number: str = "", customer_q: str = "", job_q: str = "",
                    notes: str = ""):
    """The list with the same filters as CSV, Excel or PDF (export_formats); unknown format -> 400."""
    import export_formats as ef
    st, rows, page = mirror_store(), [], 1
    f = _filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes)
    while True:
        res = st.list_invoices(**f, page=page, page_size=1000)
        rows += [{**r, "invoice_date": str(r.get("invoice_date") or "")[:10]} for r in res["items"]]
        if not res["items"] or len(rows) >= res["total"]:
            break
        page += 1
    cols = [ef.Col(label, key, kind) for label, key, kind in EXPORT_COLUMNS]
    return ef.respond_export(format, "Invoices", cols, rows, "invoices",
                             {"filters": {"Search": q, "Type": invoice_type, "Status": status, "From": date_from, "To": date_to,
                                          "Invoice no.": number, "Customer contains": customer_q, "Job contains": job_q, "Notes": notes}})


LINE_EXPORT_COLUMNS = [("Date", "invoice_date", "date"), ("Type", "invoice_type", "text"), ("Number", "invoice_no", "text"), ("Customer", "customer", "text"),
                       ("Job", "job", "text"), ("Status", "status", "text"), ("Item", "item_no", "text"), ("Qty", "qty", "text"),
                       ("Description", "description", "text"), ("Unit price", "unit_price", "money"), ("Amount", "amount", "money")]
MAX_LINE_REPORT_INVOICES = 500


@router.get("/export-lines")
def export_invoice_lines(q: str = "", invoice_type: str = TYPE, status: str = STATUS, date_from: str = DATE, date_to: str = DATE,
                         inquiry_id: Optional[int] = None, format: str = Query("csv"), number: str = "", customer_q: str = "", job_q: str = "",
                         notes: str = ""):
    """The document list: every line (description, unit price, amount) of the invoices the same filters pick, one row per line. The lines
    live in Access only, so they are read one invoice at a time; more than MAX_LINE_REPORT_INVOICES invoices asks for narrower filters."""
    import export_formats as ef
    st = mirror_store()
    f = _filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes)
    first = st.list_invoices(**f, page=1, page_size=MAX_LINE_REPORT_INVOICES)
    if first["total"] > MAX_LINE_REPORT_INVOICES:
        raise _err(400, "too_many", f"{first['total']} invoices match; narrow the filters to at most {MAX_LINE_REPORT_INVOICES} (a date range or a customer).")
    rows, by_inv = [], {}
    for ln in _run(lambda: ia.list_lines_many([i["id"] for i in first["items"]]), drop_on_missing=False):
        by_inv.setdefault(ln["invoice_id"], []).append(ln)
    for inv in first["items"]:
        for ln in by_inv.get(inv["id"], []):
            rows.append({**inv, "invoice_date": str(inv.get("invoice_date") or "")[:10], "item_no": ln.get("item_no"), "qty": ln.get("qty"),
                         "description": ln.get("description"), "unit_price": ln.get("unit_price"), "amount": ln.get("amount")})
    cols = [ef.Col(label, key, kind) for label, key, kind in LINE_EXPORT_COLUMNS]
    return ef.respond_export(format, "Invoice lines", cols, rows, "invoice-lines",
                             {"filters": {"Search": q, "Type": invoice_type, "Status": status, "From": date_from, "To": date_to,
                                          "Invoice no.": number, "Customer contains": customer_q, "Job contains": job_q, "Notes": notes}})


PAYMENT_LOG_COLUMNS = [("Project #", "job_no", "text"), ("Customer", "customer", "text"), ("Job", "job", "text"), ("Invoice type", "invoice_type", "text"),
                       ("Invoice amount", "total_due", "money"), ("Customer invoice no.", "invoice_no", "text"),
                       ("Customer invoice date", "invoice_date", "date"), ("QB invoice no.", "qb_invoice_no", "text"),
                       ("QB invoice date", "qb_invoice_date", "date"), ("Payment amount", "paid", "money"), ("Check or ACH", "method", "text"),
                       ("Payment date", "paid_on", "date"), ("Status", "log_status", "text"), ("Notes", "notes", "text"), ("Days open", "days_open", "text"),
                       ("Billed to customer", "billed_freight", "text"), ("Agent", "shipping_agent", "text"), ("Trucking comp.", "shipping_company", "text"),
                       ("Quoted", "shipping_quote", "money"), ("Billed", "freight_billed", "money"), ("Ship date", "ship_date", "date"), ("BOL no.", "bol_no", "text")]


def _payment_log_rows(f: dict, strict: bool = True) -> tuple:
    """One row per invoice the filters pick (quotes are not billed, so they are left out) with what was paid against it, CLOSED when it is paid in
    full or void and Open otherwise, and for an Open invoice the days since its date. Returns (rows, how many invoices matched). More than
    MAX_LINE_REPORT_INVOICES matching is refused for a download (strict) and cut to the newest ones for the screen."""
    st = mirror_store()
    res = st.list_invoices(**f, page=1, page_size=MAX_LINE_REPORT_INVOICES)
    if strict and res["total"] > MAX_LINE_REPORT_INVOICES:
        raise _err(400, "too_many", f"{res['total']} invoices match; narrow the filters to at most {MAX_LINE_REPORT_INVOICES} (a date range or a customer).")
    today, by_job, billed, rows = _today(), {}, {}, []
    jobs = {i.get("inquiry_id") for i in res["items"] if not rules.is_quote(i.get("invoice_type")) and i.get("inquiry_id")}
    for p in _run(lambda: ia.list_payments_many(sorted(jobs)), drop_on_missing=False):
        by_job.setdefault(p["inquiry_id"], []).append(p)
    for inv in res["items"]:
        if rules.is_quote(inv.get("invoice_type")):
            continue
        job = inv.get("inquiry_id")
        mine = [p for p in by_job.get(job, []) if p.get("invoice_id") == inv["id"]]
        if not mine and job:       # a payment recorded before it had to name an invoice counts for the job's only billed invoice
            if job not in billed:
                billed[job] = [i["id"] for i in st.invoices_for_job(job) if not rules.is_quote(i.get("invoice_type")) and rules.status_role(rules.norm_status(i.get("status"))) != rules.VOID]
            if billed[job] == [inv["id"]]:
                mine = [p for p in by_job.get(job, []) if not p.get("invoice_id")]
        status_now = rules.norm_status(inv.get("status"))
        opened = rules.status_role(status_now) in (rules.PENDING, rules.PARTIAL)
        try:
            days = (today - date.fromisoformat(str(inv.get("invoice_date") or "")[:10])).days if opened else ""
        except ValueError:
            days = ""
        rows.append({**inv, "invoice_date": str(inv.get("invoice_date") or "")[:10], "paid": float(sum((rules.dec(p.get("amount")) or Decimal(0) for p in mine), Decimal(0))) if mine else None,
                     "method": ", ".join(sorted({p["method"] for p in mine if p.get("method")})),
                     "paid_on": max((str(p.get("pay_date") or "")[:10] for p in mine), default=""),
                     "log_status": "Open" if opened else "CLOSED", "days_open": days,
                     "billed_freight": "Yes" if float(inv.get("freight_billed") or 0) else "No"})
    return rows, res["total"]


@router.get("/payments-log")
def payments_log(q: str = "", invoice_type: str = TYPE, status: str = STATUS, date_from: str = DATE, date_to: str = DATE,
                 inquiry_id: Optional[int] = None, number: str = "", customer_q: str = "", job_q: str = "", notes: str = ""):
    """The Invoice Payment Log as a table on the screen (the same rows as the export), newest payment first."""
    rows, matched = _payment_log_rows(_filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes), strict=False)
    rows.sort(key=lambda r: (r.get("paid_on") or "", r.get("invoice_date") or ""), reverse=True)
    return {"items": [{**r, "total_due": float(rules.dec(r.get("total_due")) or 0), "paid": r.get("paid")} for r in rows], "total": len(rows), "matched": matched}


@router.get("/export-payment-log")
def export_payment_log(q: str = "", invoice_type: str = TYPE, status: str = STATUS, date_from: str = DATE, date_to: str = DATE,
                       inquiry_id: Optional[int] = None, format: str = Query("csv"), number: str = "", customer_q: str = "", job_q: str = "",
                       notes: str = ""):
    """The workbook's Invoice Payment Log as a download (see _payment_log_rows)."""
    import export_formats as ef
    rows, _ = _payment_log_rows(_filters(q, invoice_type, status, date_from, date_to, inquiry_id, number, customer_q, job_q, notes))
    cols = [ef.Col(label, key, kind) for label, key, kind in PAYMENT_LOG_COLUMNS]
    return ef.respond_export(format, "Invoice payment log", cols, rows, "invoice-payment-log",
                             {"filters": {"Search": q, "Type": invoice_type, "Status": status, "From": date_from, "To": date_to,
                                          "Invoice no.": number, "Customer contains": customer_q, "Job contains": job_q, "Notes": notes}})


MAX_DOCUMENTS = 1000
_DOC_KINDS = ("Quote", "Packing Slip", "Install Cover", "Crate Labels")


@router.get("/documents")
def documents(q: str = Query("", max_length=80)):
    """The PDFs filed in the Invoice Documents folder (<customer>/<yyyymmdd> - <invoice no> - <project>[ - Quote|Packing Slip|...][ - Rev n].pdf),
    newest first, up to MAX_DOCUMENTS; `q` keeps the ones whose customer or file name contains it."""
    root = idocs.invoice_dir()
    if not idocs.reachable(root):
        raise _err(503, "folder_unreachable", f"The invoice documents folder cannot be reached ({root}).")
    needle = q.strip().lower()
    found = [d for d in _documents_listing(root) if not needle or needle in d["customer"].lower() or needle in d["file"].lower()]
    return {"items": found[:MAX_DOCUMENTS], "total": len(found)}


_DOCS = {"root": None, "at": -1e9, "items": []}
DOCS_TTL = 30.0           # seconds: the folder is read at most this often, however fast the search box is typed in


def _documents_listing(root) -> list:
    """Every filed PDF, newest first. The folder (a network share with thousands of files) is walked once per DOCS_TTL seconds, not once per keystroke;
    a PDF filed by this Hub shows at once (_scan_documents is dropped when one is written), one filed by another PC within DOCS_TTL seconds."""
    import time
    now = time.monotonic()
    if _DOCS["root"] != str(root) or now - _DOCS["at"] > DOCS_TTL:
        _DOCS.update(root=str(root), at=now, items=_scan_documents(root))
    return _DOCS["items"]


def _scan_documents(root) -> list:
    found = []
    for f in root.glob("*/*.pdf"):
        try:
            stat = f.stat()
        except OSError:
            continue
        parts = f.stem.split(" - ")
        rev = next((p[4:] for p in parts if p.startswith("Rev ")), "")
        kind = next((p for p in parts if p in _DOC_KINDS), "Invoice")
        found.append({"customer": f.parent.name, "file": f.name, "path": f"{f.parent.name}/{f.name}", "date": parts[0] if parts and parts[0].isdigit() else "",
                      "invoice_no": parts[1] if len(parts) > 1 else "", "kind": kind, "revision": rev,
                      "modified": dt_iso(stat.st_mtime), "size": stat.st_size})
    found.sort(key=lambda d: d["modified"], reverse=True)
    return found


def dt_iso(ts: float) -> str:
    from datetime import datetime
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


@router.get("/documents/file")
def document_file(path: str = Query(..., max_length=400)):
    """Open one filed PDF; only a .pdf inside the Invoice Documents folder is served."""
    from fastapi.responses import FileResponse
    root = idocs.invoice_dir()
    real = idocs.inside(root, root / path) if path.lower().endswith(".pdf") else None
    if real is None or not real.is_file():
        raise _err(404, "not_found", "That document is not in the invoice documents folder.")
    return FileResponse(real, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{real.name}"'})


@router.get("/drafts/deposit")
def deposit_draft(inquiry_id: int):
    """A new deposit invoice for the job, prefilled and NOT saved (the card opens it as a new invoice)."""
    look = _lookups()
    job = next((j for j in look.get("jobs", []) if j["id"] == inquiry_id), None)
    if job is None:
        raise _err(404, "not_found", "No such job in the job list.")
    number = _run(lambda: ia.next_number(enabled=_cfg()["suggest_number"]))
    return rules.deposit_draft(job, look.get("contacts", []), _cfg(), number, _today())


@router.get("/drafts/final")
def final_draft(from_id: int, card: bool = False):
    """A new final (or credit card) invoice from an invoice of the job, prefilled and NOT saved: its lines, and previous payments =
    the payments recorded for the job."""
    src = _run(lambda: ia.require_invoice(from_id), from_id, drop_on_missing=False)
    lines = _run(lambda: ia.list_lines(from_id), from_id, drop_on_missing=False)
    received = _run(lambda: ia.received_for(src["inquiry_id"])) if src.get("inquiry_id") else Decimal(0)
    number = _run(lambda: ia.next_number(enabled=_cfg()["suggest_number"]))
    return rules.final_draft(src, lines, received, _cfg(), number, _today(), card=card)


@router.get("/jobs/{inquiry_id}/payments")
def job_payments(inquiry_id: int):
    """The payments recorded for a job and its balance; also brings the mirror's copy of the job's payments up to date."""
    st = mirror_store()
    items = _run(lambda: ia.list_payments(inquiry_id))
    received = sum((rules.dec(p["amount"]) or Decimal(0) for p in items), Decimal(0))
    st.set_meta("invoice_received", {**(st.get_meta("invoice_received") or {}), str(inquiry_id): str(received)})
    _rebalance(inquiry_id)
    return {"items": items, "balance": _money_out(rules.job_balance(st.invoices_for_job(inquiry_id), received))}


def _prepaid(row: dict) -> bool:
    """A bill the customer already paid in full before it was written: earlier payments cover it, so nothing is owed and no payment can be recorded."""
    return (rules.dec(row.get("previous_payments")) or Decimal(0)) > 0 and (rules.dec(row.get("total_due")) or Decimal(0)) <= 0 \
        and not rules.is_quote(row.get("invoice_type"))


def _settle(row: dict, lines: list) -> dict:
    """A Pending invoice that is already paid for becomes Paid in Full when it is saved; on any failure the row is left as it is."""
    if lines and _prepaid(row) and rules.status_role(rules.norm_status(row.get("status"))) == rules.PENDING:
        try:
            return ia.save_invoice(row["id"], {"status": rules.status_name(rules.PAID)}, [], expected_modified=row.get("date_modified"))[0]
        except Exception:  # noqa: BLE001
            logger.warning("invoice %s not marked paid", row.get("id"), exc_info=True)
    return row


def _after_revision(row: dict) -> dict:
    """A revised invoice that was Paid in Full but now asks for more than was paid becomes Paid Partial. One with no payment recorded is left as it is
    (it may have been marked paid by hand). A failure here keeps the revision as saved."""
    try:
        if rules.status_role(rules.norm_status(row.get("status"))) != rules.PAID:
            return row
        paid = sum((rules.dec(p.get("amount")) or Decimal(0) for p in ia.list_payments(row["inquiry_id"]) if p.get("invoice_id") == row["id"]), Decimal(0))
        if 0 < paid < (rules.dec(row.get("total_due")) or Decimal(0)):
            return ia.save_invoice(row["id"], {"status": rules.status_name(rules.PARTIAL)}, [], expected_modified=row.get("date_modified"))[0]
    except Exception:  # noqa: BLE001
        logger.warning("status of revised invoice %s not moved", row.get("id"), exc_info=True)
    return row


def _follow_payments(invoice_id) -> bool:
    """After a payment is added or removed, the invoice it is tied to becomes Paid in Full, Paid Partial or Pending by what was paid.
    A void invoice and a quote stay as they are. A failure here must not undo the payment: it is logged and False is returned so the
    screen can say the status was not moved."""
    if not invoice_id:
        return True
    try:
        row = ia.require_invoice(invoice_id)
        if rules.is_quote(row.get("invoice_type")) or rules.status_role(rules.norm_status(row.get("status"))) == rules.VOID:
            return True
        paid = sum((rules.dec(p.get("amount")) or Decimal(0) for p in ia.list_payments(row["inquiry_id"]) if p.get("invoice_id") == invoice_id), Decimal(0))
        due = rules.dec(row.get("total_due")) or Decimal(0)
        want = rules.status_name(rules.PAID if due > 0 and paid >= due or _prepaid(row) else rules.PARTIAL if paid > 0 else rules.PENDING)
        if want != rules.norm_status(row.get("status")):
            saved, _ = ia.save_invoice(invoice_id, {"status": want}, [], expected_modified=row.get("date_modified"))
            _store(_enrich(saved))
        return True
    except Exception:  # noqa: BLE001
        logger.warning("invoice %s status not updated after a payment", invoice_id, exc_info=True)
        return False


@router.post("/payments")
def add_payment(body: ValuesBody):
    p = _run(lambda: ia.add_payment(body.values))
    ok = _follow_payments(p.get("invoice_id"))
    return {"payment": p, "status_updated": ok, **job_payments(p["inquiry_id"])}


@router.delete("/payments/{payment_id}")
def delete_payment(payment_id: int):
    p = _run(lambda: ia.delete_payment(payment_id))
    ok = _follow_payments(p.get("invoice_id"))
    return {"deleted": payment_id, "status_updated": ok, **job_payments(p["inquiry_id"])}


@router.get("/jobs/{inquiry_id}/packages")
def job_packages(inquiry_id: int):
    """The crates and packages of a job with the freight class and NMFC number worked out from their size and weight (invoice_packages)."""
    return {"items": _run(lambda: pk.list_packages(inquiry_id))}


@router.post("/jobs/{inquiry_id}/packages")
def add_package(inquiry_id: int, body: ValuesBody):
    _cfg()          # loads the freight rules of Access
    return {"package": _run(lambda: pk.save_package(inquiry_id, body.values)), **job_packages(inquiry_id)}


@router.put("/jobs/{inquiry_id}/packages/{package_id}")
def change_package(inquiry_id: int, package_id: int, body: ValuesBody):
    return {"package": _run(lambda: pk.save_package(inquiry_id, body.values, package_id)), **job_packages(inquiry_id)}


@router.delete("/jobs/{inquiry_id}/packages/{package_id}")
def delete_package(inquiry_id: int, package_id: int):
    _run(lambda: pk.delete_package(inquiry_id, package_id))
    return {"deleted": package_id, **job_packages(inquiry_id)}


def _card(row: dict, lines: list) -> dict:
    st, look = mirror_store(), _lookups()
    contact = st.get_contact(row["bill_to_id"]) if row.get("bill_to_id") else None
    return {**row, "lines": lines, "totals": _money_out(rules.shown_totals(row.get("invoice_type"), row, lines)),
            "tax_notice": rules.tax_notice((contact or {}).get("tax_status"), look.get("tax_statuses", [])),
            "locked": not rules.is_editable(row)}


@router.get("/{invoice_id}")
def get_invoice(invoice_id: int):
    st = mirror_store()
    lines = _run(lambda: ia.list_lines(invoice_id), invoice_id, drop_on_missing=False)
    row = st.get_invoice(invoice_id)
    if row is None:
        row = _store(_enrich(_run(lambda: ia.require_invoice(invoice_id), invoice_id, drop_on_missing=False)))
    return _card(row, lines)


@router.post("")
def add_invoice(body: InvoiceCreate):
    row, lines = _run(lambda: ia.create_invoice(body.values, body.lines, cfg=_cfg()))
    return _card(_store(_enrich(_settle(row, lines))), lines)


@router.put("/{invoice_id}")
def save_invoice(invoice_id: int, body: InvoiceSave, who: dict = Depends(_GUARD)):
    if body.revise and not who.get("owner"):          # changing a printed or paid invoice is the owner's; the button is hidden for others, this is the real check
        raise _err(403, "owner_only", "Only the owner can change a printed or paid invoice as a new revision.")
    old = mirror_store().get_invoice(invoice_id) or {}
    row, lines = _run(lambda: ia.save_invoice(invoice_id, body.values, body.lines, expected_modified=body.expected_modified, removed=body.removed, cfg=_cfg(), revise=body.revise),
                      invoice_id, drop_on_missing=False)
    if body.revise and row.get("revision") != old.get("revision"):
        row = _after_revision(row)
    return _card(_store(_enrich(_settle(row, lines)), old.get("inquiry_id")), lines)


@router.get("/{invoice_id}/references")
def invoice_references(invoice_id: int):
    return {"refs": _run(lambda: ia.list_references(invoice_id), invoice_id, drop_on_missing=False)}


@router.delete("/{invoice_id}")
def delete_invoice(invoice_id: int):
    old = mirror_store().get_invoice(invoice_id) or {}
    _run(lambda: ia.delete_invoice(invoice_id), invoice_id)
    mirror_store().remove_invoice(invoice_id)
    _rebalance(old.get("inquiry_id"))
    return {"deleted": invoice_id}


@router.post("/{invoice_id}/pdf")
def make_pdf(invoice_id: int, kind: str = Query("invoice", pattern="^(invoice|quote|packing|cover|labels)$"),
             crates: Optional[int] = Query(None, ge=1, le=invoice_pdf.MAX_CRATES)):
    """Build the PDF, file it in the Invoice Documents folder (invoice_rules.pdf_path) and return it to open in the browser. A folder
    that cannot be written still returns the PDF, with X-Save-Error saying why; X-Saved-To names the file when it was saved.
    ?kind=quote or ?kind=packing prints the workbook's Quote or Packing Slip sheet from this invoice's lines; each is filed beside the
    invoice with ' - Quote' or ' - Packing Slip' after the project name, so it never replaces the invoice PDF. ?kind=cover prints the
    Install Cover (' - Install Cover'; its order date is the job's first payment) and ?kind=labels&crates=N the Crate Labels, one page per
    crate (' - Crate Labels'); the labels need the number of crates, which the Hub does not record."""
    import export_formats as ef
    if kind == "labels" and not crates:
        raise _err(422, "invalid", "Say how many crates there are before making the labels.", fields={"crates": "Enter the number of crates (1 to %d)" % invoice_pdf.MAX_CRATES})
    st = mirror_store()
    row = _enrich(_run(lambda: ia.require_invoice(invoice_id), invoice_id, drop_on_missing=False))
    lines = _run(lambda: ia.list_lines(invoice_id), invoice_id, drop_on_missing=False)
    parties = {k: (st.get_contact(row[col]) or {}) if row.get(col) else {} for k, col in (("bill_to", "bill_to_id"), ("ship_to", "ship_to_id"))}
    root = idocs.invoice_dir()
    if not idocs.reachable(root):
        raise _err(503, "folder_unreachable", f"The invoice documents folder cannot be reached ({root}), so no PDF was filed.")
    try:
        suffix = {"quote": " - Quote", "packing": " - Packing Slip", "cover": " - Install Cover", "labels": " - Crate Labels"}.get(kind, "")
        if int(row.get("revision") or 1) > 1:          # a revised invoice is filed beside the earlier copy, never over it
            suffix += f" - Rev {int(row['revision'])}"
        path = rules.pdf_path(root, row.get("customer") or "", row.get("invoice_date"), row.get("invoice_no") or "",
                              (row.get("project_line1") or row.get("job") or "") + suffix)
    except rules.InvoiceError as e:
        raise _err(422, "invalid", "Fill these in before making the PDF.", fields=e.fields)
    if kind == "cover" and row.get("inquiry_id"):
        try:                                   # the order date is when the deposit came in: the job's earliest payment
            dates = sorted(str(p["pay_date"])[:10] for p in ia.list_payments(row["inquiry_id"]) if p.get("pay_date"))
            row = {**row, "order_date": dates[0] if dates else ""}
        except Exception:  # noqa: BLE001 - a blank order date is better than no cover sheet
            logger.warning("order date for the install cover of invoice %s not read", invoice_id, exc_info=True)
    data = invoice_pdf.build_pdf(row, lines, parties, _cfg(), kind=kind, crates=crates or 0)
    if kind == "invoice" and not rules.is_quote(row.get("invoice_type")) and rules.is_editable(row):      # the customer gets this bill: lock it so its amounts stay as printed (a quote is still revised)
        try:
            saved, _ = ia.save_invoice(invoice_id, {"issued_on": _today().isoformat()}, [], expected_modified=row.get("date_modified"))
            _store(_enrich(saved))
        except Exception:  # noqa: BLE001 - the PDF is still right; the invoice just stays unlocked
            logger.warning("invoice %s was not locked after its PDF was made", invoice_id, exc_info=True)
    headers = {"Content-Disposition": f'inline; filename="{ef._safe_stem(path.stem)}.pdf"'}
    try:
        if idocs.inside(root, path) is None:
            raise OSError("the file would land outside the invoice documents folder")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        _DOCS["at"] = -1e9                      # the Documents list reads the folder again on its next call
        headers["X-Saved-To"] = quote(str(path))
    except OSError as e:
        logger.warning("invoice PDF for %s not saved to %s: %s", invoice_id, path, e)
        headers["X-Save-Error"] = quote(str(e)[:200])
    return Response(content=data, media_type="application/pdf", headers=headers)
