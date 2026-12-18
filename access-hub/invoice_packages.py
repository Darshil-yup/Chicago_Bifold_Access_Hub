# access-hub/invoice_packages.py
"""The crates and packages of a job (T_ShippingPackages): its size and weight, and the freight class and NMFC number worked out from them
exactly as the client's workbook does (sheet Basics, "CRATES" table and the CLASS / SUB table beside it).

Density = weight / (L x W x H / 1728), rounded UP to a whole number. The generic class is looked up by that density; the class and the NMFC
sub-number are looked up by the density and the package type (Panel = door item 34265, Framing = 13120, Glass = 86700, over 96" or not).
Hardware has no NMFC text and takes the generic class. SUB in the workbook is that NMFC sub-number."""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional

import invoice_access as ia
import invoice_defaults as defaults
from invoice_rules import InvoiceError, dec

# The tables below come from Access (T_Shipping_PackageType, T_Freight_Generic, T_Freight_Class_Rows, T_NMFC_Items and two settings) through use();
# until they are read, and for any table that is missing or empty, the starting contents in invoice_defaults apply.
_RULE_COL = {"Door": 0, "Frame": 1, "Glass": 2}
TYPES: tuple = ("Panel", "Framing", "Glass", "Hardware")
GENERIC: list = []        # generic class by density: (from density, class), ascending
_ROWS: dict = {}          # density -> (class: door, frame, glass >96", glass <=96"; sub: the same four)
NMFC_TEXT: dict = {}      # package type -> (NMFC number, text, rule column: Door / Frame / Glass)
OVER_LENGTH, EXTREME_LENGTH = 96, 144           # FedEx LTL limits (workbook K52:L53)


def use(look: dict | None, cfg: dict | None = None) -> None:
    """Take the freight rules from the lists the Hub read out of Access (`look`) and the two length limits from the settings (`cfg`)."""
    global TYPES, GENERIC, _ROWS, NMFC_TEXT, OVER_LENGTH, EXTREME_LENGTH
    look, cfg = look or {}, cfg or {}
    names = tuple(x["name"] for x in look.get("package_types") or [] if x.get("name"))
    TYPES = names or ("Panel", "Framing", "Glass", "Hardware")
    gen = sorted((float(x["from"]), float(x["class"])) for x in look.get("freight_generic") or [])
    GENERIC = gen or [(float(a), float(b)) for a, b in defaults.FREIGHT_GENERIC]
    rows = {int(x["density"]): tuple(float(x[k]) for k in ("door", "frame", "glass_over", "glass_under", "door_sub", "frame_sub", "glass_over_sub", "glass_under_sub"))
            for x in look.get("freight_rows") or []}
    _ROWS = rows or {int(r[0]): tuple(float(v) for v in r[1:]) for r in defaults.FREIGHT_ROWS}
    items = {x["type"]: (x["nmfc"], x["text"], x["rule"]) for x in look.get("nmfc_items") or [] if x.get("type") and x.get("rule") in _RULE_COL}
    NMFC_TEXT = items or {t: (n, d, r) for t, n, d, r in defaults.NMFC_ITEMS}
    OVER_LENGTH, EXTREME_LENGTH = cfg.get("over_length") or 96, cfg.get("extreme_length") or 144


use(None)

FIELDS = [("inquiry_id", "Inquiry_ID", "lookup"), ("number", "Number", "int"), ("package_type", "PackageType", "text"), ("length", "Length", "num"),
          ("width", "Width", "num"), ("height", "Height", "num"), ("weight", "Weight", "num"), ("freight_class", "FreightClass", "text"),
          ("density", "Density", "num"), ("nmfc", "NMFC", "text"), ("special_service", "SpecialService", "text"),
          ("density_round_down", "DensityRoundDown", "num"), ("length_over_96", "LengthOver96", "flag"), ("rounded_class", "RoundedClass", "text"),
          ("sub", "Sub", "text")]
KEYS = [f[0] for f in FIELDS]
COLUMN_OF = {f[0]: f[1] for f in FIELDS}
SELECT_SQL = "SELECT " + ", ".join(f"[{c}]" for c in ["ID"] + [f[1] for f in FIELDS]) + " FROM [T_ShippingPackages]"


def _g(x) -> str:                                   # 77.5 -> "77.5", 400.0 -> "400"
    return f"{x:g}"


def work_out(package_type: str, length, width, height, weight) -> dict:
    """The density, the generic class, the type's class and NMFC text, the special service and the over-96-inch flag of one package."""
    l, w, h, wt = (dec(v) for v in (length, width, height, weight))
    if None in (l, w, h, wt) or min(l, w, h) <= 0 or wt < 0:
        raise InvoiceError({"length": "Enter the length, width, height and weight"})
    density = int(math.ceil(float(wt / (l * w * h / 1728))))
    generic = next(c for lo, c in reversed(GENERIC) if density >= lo)
    over = max(l, w, h) > OVER_LENGTH
    out = {"density": density, "density_round_down": density, "freight_class": _g(generic), "length_over_96": over, "rounded_class": _g(generic),
           "nmfc": None, "sub": None,
           "special_service": "Extreme Length" if l >= EXTREME_LENGTH else "Over Length" if l >= OVER_LENGTH else None}
    if package_type in NMFC_TEXT:
        row = _ROWS[max((d for d in _ROWS if d <= density), default=min(_ROWS))]      # the nearest row at or below: a row deleted in Access never crashes a save
        rule = _RULE_COL[NMFC_TEXT[package_type][2]]
        col = rule if rule < 2 else (2 if over else 3)
        sub = f"{int(row[4 + col]):02d}"
        out.update(rounded_class=_g(row[col]), sub=sub, nmfc=f"{NMFC_TEXT[package_type][0]}-{sub} {NMFC_TEXT[package_type][1]}")
    return out


def clean(payload: dict) -> dict:
    errors, out = {}, {}
    for k in ("package_type", "length", "width", "height", "weight", "number", "inquiry_id"):
        v = payload.get(k)
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        if k == "package_type":
            t = next((t for t in TYPES if t.lower() == str(v).strip().lower()), None)
            if t:
                out[k] = t
            else:
                errors[k] = "Choose " + ", ".join(TYPES[:-1]) + (" or " if len(TYPES) > 1 else "") + TYPES[-1]
        elif k in ("number", "inquiry_id"):
            try:
                n = int(v)
                if n <= 0:
                    raise ValueError
                out[k] = n
            except (TypeError, ValueError):
                errors[k] = "Enter a whole number"
        else:
            try:
                d = dec(v)
                if d is None or d <= 0 or d > 10000:         # inches or pounds: a crate of 0 would be class 500, one of 1e9 overflows Access
                    raise ValueError
                out[k] = d.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            except (ValueError, ArithmeticError):
                errors[k] = "Enter a number above 0 (up to 10,000)"
    if errors:
        raise InvoiceError(errors)
    return out


def _full(values: dict) -> dict:
    missing = {k: m for k, m in (("package_type", "Choose the package type"), ("length", "Enter the length"), ("width", "Enter the width"),
                                  ("height", "Enter the height"), ("weight", "Enter the weight")) if values.get(k) is None}
    if missing:
        raise InvoiceError(missing)
    return {**values, **work_out(values["package_type"], values["length"], values["width"], values["height"], values["weight"])}


def _plain(r: dict) -> dict:
    return {k: (float(v) if isinstance(v, Decimal) else v) for k, v in r.items()}


def _mem(be) -> bool:
    return isinstance(be, ia.MemoryBackend)


def _row(r) -> dict:
    out = {"id": int(r[0])}
    for (k, _c, kind), v in zip(FIELDS, r[1:]):
        out[k] = (None if v is None else int(v) if kind in ("lookup", "int") else float(v) if kind == "num"
                  else bool(v) if kind == "flag" else (str(v).strip() or None))
    return out


def list_packages(inquiry_id: int, *, backend: Any = None) -> list:
    be = ia._be(backend)
    if _mem(be):
        be._check()
        return sorted((dict(p) for p in getattr(be, "packages", {}).values() if p["inquiry_id"] == int(inquiry_id)), key=lambda p: (p["number"], p["id"]))
    conn = be._conn()
    try:
        cur = conn.cursor()
        cur.execute(SELECT_SQL + " WHERE [Inquiry_ID] = ? ORDER BY [Number], [ID]", (int(inquiry_id),))
        return [_row(r) for r in cur.fetchall()]
    finally:
        conn.close()


def save_package(inquiry_id: int, payload: dict, package_id: Optional[int] = None, *, backend: Any = None) -> dict:
    """Add a package to a job (or change one): its size and weight come from the browser, the class and NMFC are worked out here."""
    be = ia._be(backend)
    got = clean(payload or {})
    with ia._WRITE_LOCK:
        have = list_packages(inquiry_id, backend=be)
        if package_id is not None:
            cur = next((p for p in have if p["id"] == int(package_id)), None)
            if cur is None:
                raise ia.NotFound(package_id)
            values = _full({**{k: cur[k] for k in ("package_type", "length", "width", "height", "weight", "number")}, **got})
        else:
            values = _full(got)
            values["number"] = got.get("number") or (max((p["number"] or 0 for p in have), default=0) + 1)
        values["inquiry_id"] = int(inquiry_id)
        values = {k: v for k, v in values.items() if k in KEYS}
        if _mem(be):
            be._check()
            store = be.__dict__.setdefault("packages", {})
            pid = int(package_id) if package_id is not None else max(store, default=0) + 1
            row = {**dict.fromkeys(KEYS), **_plain(values), "id": pid}
            store[pid] = row
            return dict(row)
        conn = be._conn()
        try:
            cur = conn.cursor()
            now = ia._now()
            if package_id is None:
                cols = [COLUMN_OF[k] for k in values] + ia._AUDIT
                cur.execute(f"INSERT INTO [T_ShippingPackages] ({', '.join(f'[{c}]' for c in cols)}) VALUES ({', '.join('?' for _ in cols)})",
                            (*values.values(), now, now, ia.USER, ia.USER))
                pid = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])
            else:
                pid = int(package_id)
                sets = [f"[{COLUMN_OF[k]}] = ?" for k in values] + ["[DateModified] = ?", "[ModifiedBy] = ?"]
                cur.execute(f"UPDATE [T_ShippingPackages] SET {', '.join(sets)} WHERE [ID] = ?", (*values.values(), now, ia.USER, pid))
            conn.commit()
            r = cur.execute(SELECT_SQL + " WHERE [ID] = ?", (pid,)).fetchone()
            if r is None:
                raise ia.SavedNotReread(pid)
            return _row(r)
        finally:
            conn.close()


def delete_package(inquiry_id: int, package_id: int, *, backend: Any = None) -> None:
    be = ia._be(backend)
    with ia._WRITE_LOCK:
        if not any(p["id"] == int(package_id) for p in list_packages(inquiry_id, backend=be)):
            raise ia.NotFound(package_id)
        if _mem(be):
            be.packages.pop(int(package_id), None)
            return
        conn = be._conn()
        try:
            conn.cursor().execute("DELETE FROM [T_ShippingPackages] WHERE [ID] = ? AND [Inquiry_ID] = ?", (int(package_id), int(inquiry_id)))
            conn.commit()
        finally:
            conn.close()
