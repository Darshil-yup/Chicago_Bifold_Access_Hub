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
    b = bytearray()
    for c in str(raw):                       # per character: one odd char must not turn the rest into '?'
        try:
            b += c.encode("cp1252")
        except UnicodeEncodeError:
            b += c.encode("latin-1", "replace")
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
            if kind == "lookup" and n < 1:
                errors[key] = "Choose a value"
            elif n < 0:
                errors[key] = "Cannot be negative"
            elif n > _INT_MAX:
                errors[key] = "Too large"
            else:
                out[key] = n
            continue
        if kind == "money":
            if isinstance(v, bool):
                errors[key] = "Must be a number"
                continue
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
    rx = re.compile(re.escape(prefix) + re.escape(mask.rstrip("?")) + r"\d{%d}" % mask.count("?"), re.I)
    found = [int(m.group(0)[4:]) for m in (rx.fullmatch((n or "").strip()) for n in existing) if m]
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


def price_summary(rows: Iterable[dict]) -> dict:
    """Headline numbers for a part's price history: the vendor-invoice price steps, oldest to newest.
    Only priced vendor invoices (type 7) count; a credit memo or an unpriced PO/packing list never moves the price."""
    inv = sorted((r for r in rows if r.get("doc_type_id") == VENDOR_INVOICE_DOCTYPE_ID and (r.get("unit_price") or 0) > 0),
                 key=lambda r: (r.get("doc_date") or "", r.get("doc_id") or 0))
    steps = []
    for r in inv:
        if not steps or round(steps[-1]["unit_price"], 4) != round(r["unit_price"], 4):
            steps.append({"doc_date": r["doc_date"], "unit_price": r["unit_price"], "doc_no": r.get("doc_no")})
    if not inv:
        return {"invoice_count": 0, "latest": None, "first": None, "change_pct": None, "steps": []}
    first, latest = inv[0], inv[-1]
    pct = round((latest["unit_price"] - first["unit_price"]) / first["unit_price"] * 100, 1)
    pick = lambda r: {"unit_price": r["unit_price"], "doc_date": r["doc_date"], "doc_no": r.get("doc_no"), "qty": r.get("qty"), "vendor": r.get("vendor") or ""}
    return {"invoice_count": len(inv), "latest": pick(latest), "first": pick(first), "change_pct": pct, "steps": steps}
