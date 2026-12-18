"""
Invoice rules that need no database: the header, line and payment fields, how input is cleaned, what a save needs, the money (line
amounts, subtotal, deposit, freight, the typed tax, the card fee, the total due), the number suggestion, status changes, the job
balance, the names a row shows, the settings and where the PDF is filed. Used by invoice_access (writes), the mirror refresh and
invoice_routes. Nothing here reads or writes Access or the disk.

Money is Decimal everywhere (never float) and rounds half-up to cents; each line amount is rounded first and the totals are added up
from the rounded lines, like the workbook. Two rules are kept in one function each so a later change touches one place:
tax_amount() (v1: the amount typed by hand, nothing calculated) and suggest_invoice_no() (v1: highest plain number + 1).
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable, Optional

import invoice_defaults as defaults
from contact_documents import BadName, sanitize_name
from purchasing_rules import parse_date

ZERO, CENT, UNIT = Decimal("0"), Decimal("0.01"), Decimal("0.0001")   # Access Currency keeps four decimals
# The four ways an invoice is worked out (a type's Behaves_As in T_Invoice_Types) and the four things a status does (its Role in T_Invoice_Statuses).
# Deposit = a share of the order. Final = the balance after earlier payments. Invoice = a plain invoice with no deposit before it (a parts order),
# worked out like a Final. Quote = the project total, nothing paid against it. Credit card is a payment method, not a type.
DEPOSIT, FINAL, PLAIN, QUOTE = "Deposit", "Final", "Invoice", "Quote"
# Pending = nothing paid yet (the only status that can be edited); Paid Partial and Paid in Full follow the payments; Void stays void.
PENDING, PARTIAL, PAID, VOID = "Pending", "Paid Partial", "Paid in Full", "Void"
TYPE_ROLES, STATUS_ROLES = (DEPOSIT, FINAL, PLAIN, QUOTE), (PENDING, PARTIAL, PAID, VOID)
LEGACY_STATUS = {"draft": PENDING, "issued": PENDING, "paid": PAID}      # the words of 1.6.0 to 1.6.29, read as the workbook's (by role)
LOCKED_EDITABLE = ("status", "notes", "issued_on")      # all a locked invoice still lets you change (issued_on: Reopen clears it)
DEFAULT_SHIP_VIA = "Will-Call"

# The catalog: the types, statuses and status changes the Hub follows. use() replaces it with what T_Invoice_Types, T_Invoice_Statuses and
# T_Invoice_StatusFlow hold in Access; until then, and for any table that is missing or empty, invoice_defaults applies.
_TYPES: list = []       # (name, behaves_as, pdf title)
_STATUSES: list = []    # (name, role)
_FLOW: dict = {}        # status name -> names it may become


_DEPOSIT_PERCENT = Decimal(50)     # the setting invoice_deposit_percent: what a Deposit asks for when the invoice has no percent of its own


def deposit_default() -> Decimal:
    return _DEPOSIT_PERCENT


def use(look: Optional[dict], cfg: Optional[dict] = None) -> None:
    """Take the invoice types, statuses and status flow from the lists the Hub read out of Access (`look`), and the default deposit percent
    from the settings (`cfg`, as settings() returns it)."""
    global _TYPES, _STATUSES, _FLOW, _DEPOSIT_PERCENT
    look = look or {}
    _DEPOSIT_PERCENT = dec((cfg or {}).get("deposit_percent")) or Decimal(50)
    types = [(x["name"], x["behaves_as"], x.get("title") or x["name"].upper()) for x in look.get("types") or [] if x.get("name") and x.get("behaves_as") in TYPE_ROLES]
    _TYPES = types or list(defaults.TYPES)
    stat = [(x["name"], x["role"]) for x in look.get("statuses") or [] if x.get("name") and x.get("role") in STATUS_ROLES]
    _STATUSES = stat or list(defaults.STATUSES)
    names = {n.lower(): n for n, _ in _STATUSES}
    flow = {n: [] for n, _ in _STATUSES}
    for x in look.get("status_flow") or []:
        a, b = names.get(str(x.get("from", "")).lower()), names.get(str(x.get("to", "")).lower())
        if a and b and b not in flow[a]:
            flow[a].append(b)
    if not any(flow.values()):              # no flow table (or none of its rows fit the statuses): the standard changes, by role
        role_of = dict(_STATUSES)
        for fr, to in defaults.STATUS_FLOW:
            for a in (n for n, r in _STATUSES if r == fr):
                flow[a] += [b for b, r in _STATUSES if r == to and b != a and b not in flow[a]]
    _FLOW = {a: tuple(b) for a, b in flow.items()}


def catalog() -> dict:
    """What the page needs of the types, statuses and status flow (sent with the lookups)."""
    return {"types": [{"name": n, "behaves_as": b, "title": t} for n, b, t in _TYPES], "statuses": [{"name": n, "role": r} for n, r in _STATUSES],
            "flow": {a: list(b) for a, b in _FLOW.items()}}


def help_texts(rows) -> dict:
    """Field key -> help text: the rows of T_Invoice_FieldHelp over the built-in texts (a key the table lacks keeps its built-in text)."""
    out = dict(defaults.HELP)
    for x in rows or []:
        if x.get("key") and x.get("text"):
            out[x["key"]] = x["text"]
    return out


def type_names() -> tuple:
    return tuple(n for n, _, _ in _TYPES)


def type_role(name) -> Optional[str]:
    """How an invoice of this type is worked out (Deposit, Final, Invoice or Quote); None for a name that is not a type."""
    s = str(name or "").strip().lower()      # a name the table no longer lists (renamed in Access) still works as it did, by the built-in name
    return next((r for n, r, _ in _TYPES if n.lower() == s), None) or next((r for n, r, _ in defaults.TYPES if n.lower() == s), None)


def type_name_for(role: str) -> str:
    """The first type that is worked out this way (the name a new Deposit / Final / Quote document is given)."""
    return next((n for n, r, _ in _TYPES if r == role), role)


def type_title(name) -> str:
    s = str(name or "").strip().lower()
    return next((t for n, _, t in _TYPES if n.lower() == s), str(name or "").upper())


def is_quote(name) -> bool:
    return type_role(name) == QUOTE


def status_names() -> tuple:
    return tuple(n for n, _ in _STATUSES)


def status_role(name) -> Optional[str]:
    s = str(name or "").strip().lower()
    return next((r for n, r in _STATUSES if n.lower() == s), None) or next((r for n, r in defaults.STATUSES if n.lower() == s), None)


def status_name(role: str) -> str:
    """The first status that plays this role (the word the Hub writes when payments move an invoice to it)."""
    return next((n for n, r in _STATUSES if r == role), role)

COMPANY_HEADER = ("Chicago BiFold\n2640 Condit St. - Highland, IN 46322\n(708) 532-4365 - www.chicagobifold.com\n"
                  "Fax (219) 315-0196 - info@chicagobifold.com")
# T_Hub_Settings name -> (key, default). A missing or unreadable value uses the default.
SETTINGS = {"invoice_cc_percent": ("cc_percent", Decimal("3.4")), "invoice_cc_fixed": ("cc_fixed", Decimal("0.30")),
            "invoice_freight_markup": ("freight_markup", Decimal("15")), "invoice_suggest_number": ("suggest_number", True),
            "invoice_company_header": ("company_header", COMPANY_HEADER),
            "invoice_default_ship_via": ("default_ship_via", DEFAULT_SHIP_VIA), "invoice_deposit_percent": ("deposit_percent", Decimal("50")),
            "invoice_over_length": ("over_length", Decimal("96")), "invoice_extreme_length": ("extreme_length", Decimal("144")),
            "invoice_quote_validity": ("quote_validity", "Quote validity 15 days")}

# (api key, Access column, kind, max length or None). kinds: lookup (positive id), type, text, date, money, number, percent, status
FIELDS = [
    ("inquiry_id", "Inquiry_ID", "lookup", None), ("invoice_type", "InvoiceType", "type", None), ("invoice_no", "Invoice_No", "text", 50),
    ("invoice_date", "Invoice_Date", "date", None), ("bill_to_id", "BillTo_ID", "lookup", None), ("ship_to_id", "ShipTo_ID", "lookup", None),
    ("attention", "Attention", "text", 255), ("project_line1", "ProjectLine1", "text", 255), ("project_line2", "ProjectLine2", "text", 255),
    ("project_line3", "ProjectLine3", "text", 255), ("customer_po", "Customer_PO", "text", 255), ("ship_via", "ShipVia", "text", 100),
    ("freight_terms", "FreightTerms", "text", 100), ("non_taxable", "NonTaxable", "money", None), ("tax_state", "TaxState", "percent", None),
    ("tax_county", "TaxCounty", "percent", None), ("tax_district", "TaxDistrict", "percent", None), ("tax_amount", "TaxAmount", "money", None),
    ("freight_cost", "FreightCost", "money", None), ("freight_markup", "FreightMarkup", "percent", None),
    ("previous_payments", "PreviousPayments", "money", None), ("cc_percent", "CCPercent", "percent", None), ("cc_fixed", "CCFixed", "money", None),
    ("notes", "Notes", "text", None), ("status", "Status", "status", None),
    # the columns of the client's "Invoice Table Format" workbook (T_Invoices got them in the 1.6.30 database upgrade)
    ("payment_terms", "Payment_Terms", "text", 100), ("product_type", "Product_Type", "text", 30), ("deposit_percent", "Deposit_Percent", "percent", None), ("validity", "Validity", "text", 30),
    ("expiry_date", "Expiry_Date", "date", None), ("allowed_payment_methods", "Allowed_Payment_Methods", "text", 255),
    ("used_payment_method", "Used_Payment_Method", "text", 30), ("qb_invoice_no", "QB_Invoice_No", "text", 50),
    ("qb_invoice_date", "QB_Invoice_Date", "date", None), ("shipping_agent", "Shipping_Agent", "text", 100),
    ("shipping_company", "Shipping_Comp", "text", 100), ("shipping_quote", "Shipping_Quote_Amount", "money", None),
    ("ship_date", "Ship_Date", "date", None), ("bol_no", "BOL_No", "text", 50), ("tracking_no", "Tracking_Number", "text", 100),
    ("auto_reminder", "Send_Auto_Reminder", "flag", None),
    ("revision", "Revision", "lookup", None),          # 2, 3 ... once the owner changed a printed, paid or void invoice; blank is the original
    ("issued_on", "Issued_On", "date", None),          # the day the invoice PDF was first made for the customer: from then on it is locked
    # the project specification the Install Cover prints (the workbook's Basics sheet)
    ("spec_configuration", "Spec_Configuration", "text", 100), ("spec_finish", "Spec_Finish", "text", 100),
    ("spec_frame", "Spec_Frame_Type", "text", 100), ("spec_panel", "Spec_Panel_Type", "text", 100), ("spec_sill", "Spec_Sill_Type", "text", 100),
    ("spec_glass", "Spec_Glass_Type", "text", 100), ("installed_by", "Installed_By", "text", 100),
]
NEW_COLUMNS = [f[1] for f in FIELDS[FIELDS.index(("notes", "Notes", "text", None)) + 2:]]   # what an Access file upgraded before 1.6.30 does not have
COMPUTED = [("subtotal", "Subtotal"), ("freight_billed", "FreightBilled"), ("cc_charge", "CCCharge"), ("total_due", "TotalDue")]
LINE_FIELDS = [("qty", "Qty", "number", None), ("description", "Description", "text", None), ("unit_price", "Unit_Price", "money", None),
               ("notes", "Notes", "text", None)]
PAYMENT_FIELDS = [("inquiry_id", "Inquiry_ID", "lookup", None), ("invoice_id", "Invoice_ID", "lookup", None), ("pay_date", "Pay_Date", "date", None),
                  ("amount", "Amount", "money", None), ("reference", "Reference", "text", 255), ("method", "Pay_Method", "text", 30)]
NEW_PAYMENT_COLUMNS = ["Pay_Method"]
KEYS = [f[0] for f in FIELDS]
COLUMN_OF = {**{f[0]: f[1] for f in FIELDS}, **dict(COMPUTED)}
KIND = {**{f[0]: f[2] for f in FIELDS}, **{k: "money" for k, _ in COMPUTED}}
LINE_KEYS = [f[0] for f in LINE_FIELDS]
LINE_COLUMN_OF = {**{f[0]: f[1] for f in LINE_FIELDS}, "item_no": "Item_No", "amount": "Amount"}
LINE_KIND = {f[0]: f[2] for f in LINE_FIELDS}
PAYMENT_KEYS = [f[0] for f in PAYMENT_FIELDS]
PAYMENT_COLUMN_OF = {f[0]: f[1] for f in PAYMENT_FIELDS}
PAYMENT_KIND = {f[0]: f[2] for f in PAYMENT_FIELDS}
NON_NEGATIVE = ("non_taxable", "tax_amount", "freight_cost", "previous_payments", "cc_fixed")
MONEY_KINDS = ("money", "number", "percent")
_INT_MAX, _MONEY_MAX = 2147483647, Decimal("1000000000000")
REQUIRED = {"inquiry_id": "Choose the job", "invoice_type": "Choose the invoice type", "invoice_no": "Enter the invoice number",
            "invoice_date": "Enter the invoice date", "bill_to_id": "Choose who is billed"}
PAYMENT_REQUIRED = {"inquiry_id": "Choose the job", "invoice_id": "Choose the invoice this payment is for", "pay_date": "Enter the payment date",
                    "amount": "Enter the amount"}


class InvoiceError(Exception):
    """Input that cannot be saved. `fields` maps an api key (or 'lines.<index>.<key>') to a message shown next to that field."""

    def __init__(self, fields: dict):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


# ── money ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def dec(v) -> Optional[Decimal]:
    """A Decimal from a browser number, a string or an Access Currency value; None when blank. Raises ValueError on anything else."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, bool):
        raise ValueError("not a number")
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v).strip())
    except InvalidOperation:
        raise ValueError("not a number") from None
    if not d.is_finite():
        raise ValueError("not a number")
    return d


def money(v) -> Decimal:
    """Cents, rounded half-up (blank counts as 0)."""
    d = dec(v)
    return ZERO.quantize(CENT) if d is None else d.quantize(CENT, rounding=ROUND_HALF_UP)


def line_amount(qty, unit_price) -> Optional[Decimal]:
    """qty x unit price in cents. A line with a price and no quantity is a lump sum (the workbook's '-' quantity): its amount is the
    price. No price: no amount."""
    p = dec(unit_price)
    if p is None:
        return None
    q = dec(qty)
    return money(p if q is None else q * p)


def subtotal(lines: Iterable[dict]) -> Decimal:
    """The sum of the rounded line amounts."""
    return sum((line_amount(ln.get("qty"), ln.get("unit_price")) or ZERO for ln in lines or []), ZERO.quantize(CENT))


def deposit_due(sub, percent=None, default=None) -> Decimal:
    """The deposit invoice asks for 50% of the subtotal (Deposit Inv!H28 = H25/2; the setting invoice_deposit_percent) unless the invoice
    carries its own deposit percent."""
    p = dec(percent)
    return money(dec(sub) * (default or _DEPOSIT_PERCENT if p is None else p) / 100)


def freight_billed(cost, markup_percent) -> Decimal:
    """Freight cost x (1 + mark-up %) in cents; no cost, no freight (Basics!C16 = C14*(1+C15))."""
    c = dec(cost)
    if c is None:
        return money(0)
    return money(c * (1 + (dec(markup_percent) or ZERO) / 100))


def tax_amount(values: dict, sub=None) -> Decimal:
    """A tax amount typed on the invoice wins. With none typed, the tax is (subtotal - non-taxable amount) x (state + county + district %)
    (the workbook taxes the material line only: Basics!D66:D69); no rates, no tax."""
    if dec(values.get("tax_amount")) is not None:
        return money(values.get("tax_amount"))
    rate = sum((dec(values.get(k)) or ZERO for k in ("tax_state", "tax_county", "tax_district")), ZERO)
    if rate <= 0 or sub is None:
        return money(0)
    return money(max(dec(sub) - money(values.get("non_taxable")), ZERO) * rate / 100)


def card_fee(amount, percent, fixed) -> tuple:
    """(billed, charge): billed = ROUNDUP((amount + fixed) / (1 - percent/100), 2) and charge = billed - amount (Basics!R8, R9).
    Nothing due, nothing charged."""
    a = money(amount)
    if a <= 0:
        return a, money(0)
    p, f = dec(percent) or ZERO, dec(fixed) or ZERO
    if not 0 <= p < 100:                      # 100 divides by zero; above it the fee turns negative
        raise InvoiceError({"cc_percent": "The card percentage must be from 0 up to below 100"})
    billed = ((a + f) / (1 - p / 100)).quantize(CENT, rounding=ROUND_UP)
    return billed, billed - a


def norm_status(s) -> str:
    """The workbook's status for a stored one (an invoice saved with the older words reads as Pending / Paid in Full); blank is Pending."""
    s = str(s or "").strip()
    if not s:
        return status_name(PENDING)
    own = next((n for n, _ in _STATUSES if n.lower() == s.lower()), None)
    if own:
        return own
    role = LEGACY_STATUS.get(s.lower()) or next((r for n, r in defaults.STATUSES if n.lower() == s.lower()), None)
    return status_name(role) if role else s       # an old word of a renamed status reads as the status that now plays its role


def is_editable(values: dict) -> bool:
    """Only a Pending invoice that has not been printed for the customer can be edited and re-priced; printing it (issued_on) locks it,
    so the total the customer holds is the total the Hub keeps."""
    return status_role(norm_status(values.get("status"))) == PENDING and not values.get("issued_on")


def is_card(values: dict) -> bool:
    """The card charge applies when the customer pays by credit card (Used Payment Method)."""
    return str(values.get("used_payment_method") or "").strip().lower() == "credit card"


def card_rate(values: dict) -> tuple:
    """(percent, fixed fee) of a card invoice: its own values, else the defaults."""
    pct, fixed = values.get("cc_percent"), values.get("cc_fixed")
    return (SETTINGS["invoice_cc_percent"][1] if pct is None else dec(pct)), (SETTINGS["invoice_cc_fixed"][1] if fixed is None else dec(fixed))


def totals(invoice_type: str, values: dict, lines: Iterable[dict]) -> dict:
    """Every amount the invoice shows. Deposit: half the subtotal (freight and tax print as TBD). Final: subtotal + freight billed =
    before tax; + tax = after tax; - previous payments = total due. Credit card: the final total due plus the card charge."""
    lines = list(lines or [])
    sub = subtotal(lines)
    fb = freight_billed(values.get("freight_cost"), values.get("freight_markup"))
    tax = tax_amount(values, sub)
    prev = money(values.get("previous_payments"))
    out = {"subtotal": sub, "freight_billed": fb, "tax_amount": tax, "before_tax": sub + fb, "after_tax": sub + fb + tax,
           "previous_payments": prev, "cc_charge": money(0)}
    role = type_role(invoice_type)
    if role == DEPOSIT:
        out["total_due"] = deposit_due(sub, values.get("deposit_percent"))
        return out
    if role == QUOTE:                          # a quote is what the project will cost: nothing is paid against it, no card charge
        out["total_due"] = out["after_tax"]
        return out
    due = out["after_tax"] - prev
    if is_card(values):
        due, out["cc_charge"] = card_fee(due, *card_rate(values))
    out["total_due"] = due
    return out


def shown_totals(invoice_type: str, values: dict, lines: Iterable[dict]) -> dict:
    """What an invoice shows: worked out from the lines while it is Pending, the amounts stored when it left Pending for any other status
    (never re-priced)."""
    t = totals(invoice_type, values, lines)
    if is_editable(values):
        return t
    t["tax_amount"] = money(values.get("tax_amount"))          # never worked out again from the rates: only what was stored at issue
    for k in ("subtotal", "freight_billed", "cc_charge", "total_due"):
        if values.get(k) is not None:
            t[k] = money(values[k])
    t["before_tax"], t["after_tax"] = t["subtotal"] + t["freight_billed"], t["subtotal"] + t["freight_billed"] + t["tax_amount"]
    return t


def computed(invoice_type: str, values: dict, lines: Iterable[dict]) -> dict:
    """The four amounts stored on the header at save (Subtotal, FreightBilled, CCCharge, TotalDue)."""
    t = totals(invoice_type, values, lines)
    out = {k: t[k] for k, _ in COMPUTED}
    if not is_editable(values) and dec(values.get("tax_amount")) is None and t["tax_amount"]:
        out["tax_amount"] = t["tax_amount"]            # printing or leaving Pending freezes a tax worked out from the rates, so it prints as it was issued
    return out


def job_balance(invoices: Iterable[dict], received) -> dict:
    """The job's billed total, payments received and what is still owed. A final invoice already nets the earlier payments, so the
    job's billed total is the largest 'gross' (total due + previous payments) among its invoices that are not void; adding the
    invoices up would count the deposit twice. Void the alternative (final or card) the customer did not use."""
    gross = [money(i.get("total_due")) + money(i.get("previous_payments")) for i in invoices
             if status_role(norm_status(i.get("status"))) != VOID and not is_quote(i.get("invoice_type"))]       # a quote is not billed
    invoiced = max(gross) if gross else money(0)
    rec = money(received)
    return {"invoiced": invoiced, "received": rec, "outstanding": invoiced - rec}


# ── cleaning and checks ───────────────────────────────────────────────────────────────────────────────────────────

def _or_list(names) -> str:
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def _clean_one(kind: str, maxlen: Optional[int], v):
    """(cleaned value, error message or None)."""
    if isinstance(v, str):
        v = v.strip() or None
    if v is None:
        return None, None
    if kind == "lookup":
        if isinstance(v, bool) or (isinstance(v, float) and not v.is_integer()):
            return None, "Choose a value"
        try:
            n = int(v) if isinstance(v, (int, float)) else int(str(v))
        except (TypeError, ValueError):
            return None, "Choose a value"
        return (n, None) if 0 < n <= _INT_MAX else (None, "Choose a value")
    if kind in MONEY_KINDS:
        try:
            d = dec(v)
        except ValueError:
            return None, "Must be a number"
        if abs(d) >= _MONEY_MAX:
            return None, "Too large"
        if kind == "percent" and not (0 <= d <= 1000):
            return None, "Enter a percentage from 0 to 1000"
        return d.quantize(UNIT, rounding=ROUND_HALF_UP), None
    if kind == "flag":
        return (v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")), None
    if kind == "date":
        d = parse_date(v)
        return (d, None) if d else (None, "Enter a date (YYYY-MM-DD)")
    if kind == "type":
        t = next((t for t in type_names() if t.lower() == str(v).strip().lower()), None)
        return (t, None) if t else (None, "Choose " + _or_list(type_names()))
    if kind == "status":
        s = norm_status(v)
        s = next((x for x in status_names() if x.lower() == s.lower()), None)
        return (s, None) if s else (None, "Choose " + _or_list(status_names()))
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
        raise InvoiceError(errors)
    return out


def clean(payload: dict) -> dict:
    """Known header fields only; strings stripped and blank -> None; ids, dates, money and choices typed. Raises InvoiceError
    listing every bad field. The four calculated amounts are never taken from the browser."""
    return _clean(payload, FIELDS)


def clean_line(payload: dict) -> dict:
    return _clean(payload, LINE_FIELDS)


def clean_payment(payload: dict) -> dict:
    return _clean(payload, PAYMENT_FIELDS)


def check_required(values: dict, *, partial: bool = False) -> dict:
    """What is missing. A new invoice needs every REQUIRED field; an edit (partial) only reports a required field it clears."""
    missing = {k: m for k, m in REQUIRED.items() if (k in values or not partial) and values.get(k) in (None, "")}
    if values.get("cc_percent") is not None and not 0 <= values["cc_percent"] < 100:
        missing["cc_percent"] = "The card percentage must be from 0 up to below 100"
    for k in NON_NEGATIVE:                    # a stray minus sign here would print a plausible but wrong bill (lines may be negative: credits)
        if values.get(k) is not None and values[k] < 0:
            missing[k] = "Cannot be below 0"
    return missing


def check_line(values: dict, *, new: bool) -> dict:
    """A new line needs a description; an edited line may not clear it."""
    if (new or "description" in values) and not values.get("description"):
        return {"description": "Enter the description"}
    return {}


def check_payment(values: dict) -> dict:
    missing = {k: m for k, m in PAYMENT_REQUIRED.items() if values.get(k) in (None, "")}
    if not missing and values["amount"] == 0:
        missing["amount"] = "Enter an amount other than 0"
    return missing


def check_status(old: Optional[str], new: str) -> None:
    """Pending -> Paid Partial / Paid in Full / Void; Paid Partial -> Pending / Paid in Full / Void; Paid in Full -> Pending / Paid
    Partial; Void stays void."""
    old = norm_status(old)
    if new != old and new not in _FLOW.get(old, ()):
        allowed = " or ".join(_FLOW.get(old, ())) or "nothing (a void invoice stays void)"
        raise InvoiceError({"status": f"A {old.lower()} invoice can only become {allowed}"})


def changes_locked(changed: dict, lines_changed: bool) -> bool:
    """True when a save touches more than a locked invoice's status and notes."""
    return bool(lines_changed or set(changed) - set(LOCKED_EDITABLE) - {"revision"})


def check_locked(current: dict, changed: dict, lines_changed: bool, revise: bool = False) -> None:
    """Only a Pending invoice can be edited; once it is paid (in part or in full) or void it takes a status change and notes only,
    unless the owner saves it as a new revision (revise)."""
    if is_editable(current) or revise:
        return
    if lines_changed or set(changed) - set(LOCKED_EDITABLE):
        why = "has been printed for the customer" if status_role(norm_status(current.get("status"))) == PENDING else "is " + norm_status(current.get("status")).lower()
        raise InvoiceError({"status": f"This invoice {why}: only its status and notes can change. Reopen it, or edit it as a new revision, to change anything else."})


# ── numbers ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _norm(s) -> str:
    return " ".join(str(s or "").lower().split())


def suggest_invoice_no(existing: Iterable, enabled: bool = True) -> str:
    """The number offered for a new invoice: the highest plain whole number already used + 1 (50714, 50720 -> 50721). '' when the
    suggestion is switched off (setting invoice_suggest_number) or no plain number exists yet. The only place the rule lives."""
    if not enabled:
        return ""
    nums = [int(s) for s in (str(n or "").strip() for n in existing) if s.isdecimal() and s.isascii()]
    return str(max(nums) + 1) if nums else ""


def find_duplicates(invoice_no: Optional[str], rows: Iterable[dict], exclude_id: Optional[int] = None) -> list:
    """Rows ({id, invoice_no}) that already use this number, ignoring case and extra spaces; blank never matches."""
    want = _norm(invoice_no)
    if not want:
        return []
    return [r for r in rows if _norm(r.get("invoice_no")) == want and (exclude_id is None or int(r["id"]) != int(exclude_id))]


# ── settings, names, notices, drafts, filing ──────────────────────────────────────────────────────────────────────

def settings(raw: Optional[dict]) -> dict:
    """The invoice settings from T_Hub_Settings rows ({SettingName: SettingValue}); each missing or bad value uses its default."""
    out = {}
    for name, (key, default) in SETTINGS.items():
        v = (raw or {}).get(name)
        if isinstance(default, bool):
            out[key] = default if v in (None, "") else str(v).strip().lower() not in ("0", "no", "off", "false")
        elif isinstance(default, Decimal):
            try:
                d = dec(v)
                out[key] = default if d is None or d < 0 or (key == "cc_percent" and d >= 100) or (key == "deposit_percent" and d > 100) or (key.endswith("_length") and d == 0) else d
            except ValueError:
                out[key] = default
        else:
            out[key] = default if v in (None, "") else str(v).replace("\\n", "\n")
    return out


def name_maps(look: dict) -> dict:
    """Lookups as dictionaries, built once per refresh or request."""
    return {"jobs": {j["id"]: j for j in look.get("jobs") or []}, "contacts": {c["id"]: c for c in look.get("contacts") or []}}


def with_names(row: dict, maps: dict) -> dict:
    """A header from Access (ids only) plus the names the screens show. An id in no list gets a blank name."""
    job = maps["jobs"].get(row.get("inquiry_id")) or {}
    bill = maps["contacts"].get(row.get("bill_to_id")) or {}
    ship = maps["contacts"].get(row.get("ship_to_id")) or bill
    out = dict(row)
    out.update(job=job.get("name") or "", job_no=job.get("inquiry_no") or "", customer=bill.get("name") or bill.get("contact") or "",
               ship_to=ship.get("name") or ship.get("contact") or "")
    return out


def tax_notice(tax_status, statuses: Iterable[dict]) -> str:
    """'Tax exempt: <status>' when the contact's Tax Status names an exempt status of T_TaxExemptionStatus (the client spells it
    'Excempt'); '' otherwise. Information only: nothing is calculated from it."""
    ids = {s.strip() for s in str(tax_status if tax_status is not None else "").replace(",", ";").split(";") if s.strip()}
    names = [s["name"] for s in statuses or [] if str(s.get("id")) in ids]
    exempt = [n for n in names if ("exempt" in n.lower() or "excempt" in n.lower()) and not n.lower().startswith("non")]
    return "Tax exempt: " + ", ".join(exempt) if exempt else ""


def deposit_draft(job: dict, look_contacts: Iterable[dict], cfg: dict, number: str, today: date) -> dict:
    """A new deposit invoice for a job, not saved: the job's customer billed and shipped to, the job name as the project, the
    suggested number, today, Will-Call, the freight mark-up setting and no lines."""
    known = {c["id"] for c in look_contacts or []}
    cust = job.get("customer_id") if job.get("customer_id") in known else None
    return {"invoice_type": next((n for n, r, _ in _TYPES if r == DEPOSIT), DEPOSIT), "inquiry_id": job["id"], "bill_to_id": cust, "ship_to_id": None, "invoice_no": number,
            "invoice_date": today.isoformat(), "project_line1": job.get("name") or "", "ship_via": cfg.get("default_ship_via") or DEFAULT_SHIP_VIA,
            "freight_markup": float(cfg["freight_markup"]), "status": status_name(PENDING), "lines": []}


def final_draft(deposit: dict, lines: Iterable[dict], received, cfg: dict, number: str, today: date, card: bool = False) -> dict:
    """A new final (or credit card) invoice from a deposit invoice, not saved: the deposit's header and lines (new lines, no ids),
    previous payments = the payments recorded for the job, and on a card invoice the card fee settings."""
    keep = ("inquiry_id", "bill_to_id", "ship_to_id", "attention", "project_line1", "project_line2", "project_line3", "customer_po",
            "ship_via", "freight_terms", "freight_cost", "freight_markup", "tax_state", "tax_county", "tax_district")
    out = {k: deposit.get(k) for k in keep}
    out.update(invoice_type=next((n for n, r, _ in _TYPES if r == FINAL), FINAL), invoice_no=number, invoice_date=today.isoformat(), status=status_name(PENDING),
               previous_payments=float(money(received)),
               lines=[{k: ln.get(k) for k in LINE_KEYS} for ln in lines or []])
    if out.get("freight_markup") is None:
        out["freight_markup"] = float(cfg["freight_markup"])
    if card:                                   # the customer pays by card: the card charge of today's settings is added
        out.update(used_payment_method="Credit Card", cc_percent=float(cfg["cc_percent"]), cc_fixed=float(cfg["cc_fixed"]))
    return out


def _safe_part(s) -> str:
    return sanitize_name(str(s or "").replace("/", "-").replace("\\", "-"))


def pdf_path(root: Path, customer: str, invoice_date, invoice_no: str, project: str) -> Path:
    """The filing rule: <Invoice Documents>\\<customer>\\<yyyymmdd> - <invoice no> - <project>.pdf (the invoice date, today when
    blank). Each part is made safe as one file or folder name."""
    errors = {}
    try:
        c = _safe_part(customer)
    except BadName:
        errors["bill_to_id"] = "Choose who is billed before making the PDF"
    if not (invoice_no or "").strip():
        errors["invoice_no"] = "Enter the invoice number before making the PDF"
    if errors:
        raise InvoiceError(errors)
    d = parse_date(invoice_date) if invoice_date else None
    stem = " - ".join(s for s in ((d or datetime.now()).strftime("%Y%m%d"), invoice_no.strip(), (project or "").strip()) if s)
    return Path(root) / c / _safe_part(stem + ".pdf")


use(None)      # the built-in rules until the first read of Access
