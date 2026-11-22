"""
QuickBooks .IIF timesheet export.

A pure writer: it is handed the same `entries` rows the CSV export reads and
returns the text of an IIF file. One TIMEACT line per entry per day that has
hours (the CSV carries a week per row with a Sun..Sat split; QuickBooks wants a
line per day). Tab separated, CRLF endings. The layout follows the owner's real
QuickBooks sample (Timesheet/tests/fixtures/free_timesheet_template.iif): no
TIMERHDR lines, an HDR block, QuickBooks-style quoting (a field is wrapped in
double quotes only when it holds a comma or a double quote, which is doubled),
plain decimal hours. Employees are named the way the client's QuickBooks lists them, "First Middle Last"
("Christopher J Lentowski"): taken from the employee's Access contact (First Name, Middle Name, Last Name).

Env switches (read on every export, so a hub.env edit needs only a restart):
  IIF_EMPLOYEE_NAMES   "Chris=Christopher J Lentowski;Jordon=Jordan S Ferrel": the QuickBooks name for a Hub name, used before
                       anything else (for a contact that is incomplete, or a name that differs from the contact's)
  IIF_EMPLOYEE_FORMAT  quickbooks (default: the override, else the contact's First Middle Last, else the stored name) |
                       last_first ("Mielcarek, Joyce") | as_stored
  IIF_PAYROLL_ITEM     the payroll item written on every line (default Hourly, as in the client's QuickBooks; empty = none)
  IIF_DURATION_FORMAT  decimal (default) | hhmm
  IIF_BILLING_STATUS   auto (default: 1 for FAB customer-project jobs, else 0) | 0 | 1
"""
from __future__ import annotations

import os
import re
import time
from datetime import date, datetime, timedelta
from typing import Iterable, Mapping

from . import weeks

COMPANY = "Chicago BiFold"      # kept for callers; the sample's layout has no company line
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")

_SEP = re.compile(r"[\t\r\n]+")
_COLON = re.compile(r"\s*:\s*")


def clean(value) -> str:
    """A value safe for a tab-separated IIF cell: tabs and line breaks become one space."""
    if value is None:
        return ""
    return _SEP.sub(" ", str(value)).strip()


def job_key(name) -> str:
    """How a job name is compared: spacing and case ignored, as the Timesheet's own job list does."""
    return " ".join(str(name or "").split()).lower()


def load_job_map(conn) -> dict[str, str]:
    """{job_key(job_name): QuickBooks 'Customer:Job' name} from the jobs table; the first listing of a name wins.

    The Timesheet stores customer_job as "Customer: Job" (a space after the colon); QuickBooks' own name for a
    sub-job has none, so the spacing around the colon is dropped.
    """
    out: dict[str, str] = {}
    for r in conn.execute("SELECT job_name, customer_job FROM jobs ORDER BY active DESC, sq, id"):
        key = job_key(r["job_name"])
        qb = _COLON.sub(":", clean(r["customer_job"]))      # the sheet stores "Customer: Job"; QuickBooks names it "Customer:Job"
        if key and qb and key not in out:
            out[key] = qb
    return out


def load_job_types(conn) -> dict[str, str]:
    """{job_key(job_name): jobs.type} (FAB | OVHD | ADM | PTO | DMA); the first listing of a name wins."""
    out: dict[str, str] = {}
    for r in conn.execute("SELECT job_name, type FROM jobs ORDER BY active DESC, sq, id"):
        key = job_key(r["job_name"])
        if key and key not in out:
            out[key] = str(r["type"] or "").strip().upper()
    return out


def _switch(name: str, allowed: tuple[str, ...], default: str) -> str:
    v = os.getenv(name, "").strip().lower()
    return v if v in allowed else default


def quote(value) -> str:
    """QuickBooks-style field quoting: wrapped in double quotes iff it holds a comma or a double quote (doubled inside)."""
    v = "" if value is None else str(value)
    if "," in v or '"' in v:
        return '"' + v.replace('"', '""') + '"'
    return v


def row(cells: Iterable) -> str:
    """One IIF line (no line ending): the cells quoted as needed and joined with tabs."""
    return "\t".join(quote(c) for c in cells)


_SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv"}


def _name_overrides() -> dict:
    """IIF_EMPLOYEE_NAMES as {Hub name casefolded: QuickBooks name}; entries are 'Hub name=QuickBooks name' split by ; or a new line."""
    out: dict = {}
    for part in re.split(r"[;\n]+", os.getenv("IIF_EMPLOYEE_NAMES", "")):
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = " ".join(clean(k).split()).casefold(), " ".join(clean(v).split())
            if k and v:
                out[k] = v
    return out


def quickbooks_name(first, middle, last) -> str:
    """'First Middle Last' as QuickBooks lists an employee ('Emanuel H Ivy'); '' when the first or last name is missing."""
    f, m, l = (" ".join(clean(x).split()) for x in (first, middle, last))
    if not f or not l:
        return ""
    return " ".join(x for x in (f, m.rstrip("."), l) if x)


def resolve_employee_names(names: Mapping, lookup) -> tuple[dict, list]:
    """
    names: {Hub employee name: Access contact id or None}; lookup(contact id) -> a dict with first_name, middle_name, last_name (or None).
    Returns ({Hub name: QuickBooks name} for the names that could be built from the contact, [Hub names QuickBooks cannot be told
    apart for: no contact, an incomplete contact, and no IIF_EMPLOYEE_NAMES entry]).
    """
    over = _name_overrides()
    built: dict = {}
    missing: list = []
    for hub_name, cid in names.items():
        key = " ".join(clean(hub_name).split())
        if key.casefold() in over:
            continue
        qb = ""
        if cid:
            try:
                c = lookup(int(cid)) or {}
            except Exception:  # noqa: BLE001 - the contact copy is unreadable: fall back to the stored name
                c = {}
            qb = quickbooks_name(c.get("first_name"), c.get("middle_name"), c.get("last_name"))
        if qb:
            built[hub_name] = qb
        else:
            missing.append(hub_name)
    return built, sorted(missing)


def warning_header(names: list) -> str:
    """The X-IIF-Warnings value: who QuickBooks will not recognise, plain ASCII for an HTTP header."""
    text = ("QuickBooks name unknown for: " + ", ".join(names) + ". Add the First, Middle and Last name to their Access contact, "
            "or set IIF_EMPLOYEE_NAMES in hub.env.")
    return text.encode("ascii", "replace").decode("ascii")[:480]


def payroll_item() -> str:
    """PITEM for every line: IIF_PAYROLL_ITEM, default 'Hourly' (the client's QuickBooks timesheet shows Payroll Item = Hourly)."""
    v = os.getenv("IIF_PAYROLL_ITEM")
    return "Hourly" if v is None else clean(v)


def employee_name(name, qb_names: Mapping | None = None) -> str:
    """
    The employee as QuickBooks names them (IIF_EMPLOYEE_FORMAT=quickbooks, the default): IIF_EMPLOYEE_NAMES first, then
    `qb_names` (built from the Access contact by resolve_employee_names), else the name as stored.
    IIF_EMPLOYEE_FORMAT=last_first writes QuickBooks' "Last, First" (the older sample's style):
    'Joyce Mielcarek' -> 'Mielcarek, Joyce'; the last word is the last name, the rest the first name;
    Jr/Sr/II/III/IV stay with the last name ('Trevor Parks Jr' -> 'Parks Jr, Trevor'); a one-word name or one that
    already holds a comma is left alone. IIF_EMPLOYEE_FORMAT=as_stored writes the name as stored.
    """
    n = " ".join(clean(name).split())
    mode = _switch("IIF_EMPLOYEE_FORMAT", ("quickbooks", "last_first", "as_stored"), "quickbooks")
    if mode == "quickbooks":
        return _name_overrides().get(n.casefold()) or (qb_names or {}).get(name) or (qb_names or {}).get(n) or n
    if mode == "as_stored":
        return n
    if "," in n:
        return n
    parts = n.split(" ")
    if len(parts) < 2:
        return n
    last = [parts.pop()]
    if last[0].lower() in _SUFFIXES and len(parts) > 1:
        last.insert(0, parts.pop())
    return f"{' '.join(last)}, {' '.join(parts)}"


def duration(hours) -> str:
    """
    Hours as a QuickBooks duration. Default (IIF_DURATION_FORMAT=decimal): plain decimal hours rounded to 2 places with
    trailing zeros trimmed (7, 7.5, 7.25, 0.25). IIF_DURATION_FORMAT=hhmm: H:MM to the nearest minute (7:30).
    """
    if _switch("IIF_DURATION_FORMAT", ("decimal", "hhmm"), "decimal") == "hhmm":
        minutes = int(round(float(hours) * 60))
        return f"{minutes // 60}:{minutes % 60:02d}"
    text = f"{round(float(hours), 2):.2f}".rstrip("0").rstrip(".")
    return text or "0"


# jobs.type values that are time booked to a customer project (the others: OVHD overhead, ADM admin, PTO time off, DMA).
BILLABLE_TYPES = ("FAB",)


def billing_status(job_type) -> str:
    """
    BILLINGSTATUS: '1' for time booked to a customer project job (jobs.type FAB), '0' for overhead, admin, time off,
    DMA and any job the jobs table does not know. IIF_BILLING_STATUS=0 or 1 forces that value; auto is the default.
    """
    mode = _switch("IIF_BILLING_STATUS", ("auto", "0", "1"), "auto")
    if mode != "auto":
        return mode
    return "1" if str(job_type or "").strip().upper() in BILLABLE_TYPES else "0"


def _us_date(d: date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def _hours(v) -> float:
    try:
        return float(v) if v not in (None, "") else 0.0
    except (TypeError, ValueError):
        return 0.0


def build_iif(
    entries: Iterable[Mapping],
    jobs: Mapping[str, str] | None = None,
    *,
    job_types: Mapping[str, str] | None = None,
    today: date | None = None,
    now: int | None = None,
    company: str = COMPANY,      # unused: the QuickBooks sample has no TIMERHDR/company line
    date_from: date | None = None,
    date_to: date | None = None,
    qb_names: Mapping[str, str] | None = None,
) -> str:
    """
    The text of an IIF file for these timesheet entries.

    `entries` are rows with employee, week_start (YYYY-MM-DD, a Sunday), job,
    service_item, notes and the sun..sat hours. `jobs` maps job_key(job name) to
    the QuickBooks "Customer:Job"; a job not in it is written as the entry holds
    it, which is what the CSV shows. `job_types` maps job_key(job name) to jobs.type
    for BILLINGSTATUS. Lines with no hours are left out. Sorted by date, then
    employee, then job. `date_from` / `date_to` (inclusive, either may be None) drop days outside a
    custom range: entries are whole Sun..Sat weeks, so a range that starts or ends mid-week would
    otherwise pull in the rest of those weeks. `qb_names` maps a Hub employee name to the QuickBooks name
    built from the Access contact (see resolve_employee_names).
    """
    jobs = jobs or {}
    job_types = job_types or {}
    today = today or date.today()
    stamp = int(time.time()) if now is None else int(now)
    pitem = payroll_item()

    acts: list[tuple] = []
    for e in entries:
        try:
            start = datetime.strptime(str(e["week_start"])[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError, KeyError):
            continue
        job = clean(jobs.get(job_key(e["job"]), e["job"]))
        emp = employee_name(e["employee"], qb_names)
        billing = billing_status(job_types.get(job_key(e["job"])))
        item = clean(e["service_item"])
        note = clean(e["notes"])
        for offset, col in enumerate(DAYS):
            h = _hours(e[col])
            if round(h, 2) <= 0:
                continue
            day = start + timedelta(days=offset)
            if (date_from is not None and day < date_from) or (date_to is not None and day > date_to):
                continue
            acts.append((day, emp.casefold(), job.casefold(), day, job, emp, item, duration(h), note, billing))
    acts.sort(key=lambda a: a[:3])

    lines = [
        row(("!HDR", "PROD", "VER", "REL", "IIFVER", "DATE", "TIME", "ACCNTNT", "ACCNTNTSPLITTIME", "", "")),
        row(("HDR", "QuickBooks Pro", "Version 20.0D", "Release R1", "1", _us_date(today), stamp, "N", "0", "", "")),     # the sample's HDR row also ends with two empty columns
        row(("!TIMEACT", "DATE", "JOB", "EMP", "ITEM", "PITEM", "DURATION", "PROJ", "NOTE", "XFERTOPAYROLL", "BILLINGSTATUS")),
    ]
    for _, _, _, day, job, emp, item, dur, note, billing in acts:
        lines.append(row(("TIMEACT", _us_date(day), job, emp, item, pitem, dur, "", note, "N", billing)))
    return "\r\n".join(lines) + "\r\n"


def filename(first_week: date, last_week: date, is_range: bool, names: list[str]) -> str:
    """timesheets-<range>.iif, tagged the way the CSV export tags its file."""
    if is_range or first_week != last_week:
        tag = f"{first_week.isoformat()}_{last_week.isoformat()}"
    else:
        tag = f"week-{weeks.week_number(first_week)}-{first_week.isoformat()}"
    if names:
        tag += "_" + "-".join(n.replace(" ", "") for n in names)[:40]
    return f"timesheets-{tag}.iif"
