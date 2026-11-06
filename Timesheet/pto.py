"""
Paid time off for the worker's PTO page.

Access is the record. The company's time-off log, each worker's yearly balances and the rules all live in Access
(T_Timeoff_logs, T_Timeoff_Balances, T_Timeoff_Policy, plus Joining Date and Previous Service Years on T_Contacts).
This module works on a small cache of those tables in the Hub (refreshed from Access, see
access-hub/timeoff_access.py) and never invents data of its own.

The rules follow the employee handbook:

  * PTO a year = full years of service at 12/31 of last year x 10 h, capped at 120 h
    (1 h for every 200 h worked, 2000 h a year).
  * PTO earned = hours worked this year x (that yearly PTO / 2000); available = beginning balance + earned.
  * Sick leave = 16 h a year once the person has been here more than 90 days.
  * PTO and the holiday benefit need one full year of service by January 1.
  * Paid holiday: one paid day (8 h) for each pair of months - Jan-Feb, Mar-Apr, May-Jun, Jul-Aug, Sep-Oct, Nov-Dec - in which
    the worker took no time off. It is used when the log records a day as holiday pay.

The numbers (10, 120, 2000, 16, 90 and an optional carry-forward limit) come from T_Timeoff_Policy.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from Timesheet import db as tdb

logger = logging.getLogger("hub.timesheet.pto")

# Used only when T_Timeoff_Policy has no value for a name.
POLICY_DEFAULTS = {
    "PTO_Hours_Per_Year_Of_Service": 10.0, "PTO_Cap_Hours": 120.0, "PTO_Accrual_Base_Hours": 2000.0,
    "Sick_Hours_Per_Year": 16.0, "Sick_Wait_Days": 90.0, "Holiday_Hours_Per_Period": 8.0, "PTO_Notice_Hours": 48.0,
}

PTO_CAP_HOURS = POLICY_DEFAULTS["PTO_Cap_Hours"]          # kept for callers that import the constants
YEARLY_HOURS = POLICY_DEFAULTS["PTO_Accrual_Base_Hours"]
SICK_HOURS = POLICY_DEFAULTS["Sick_Hours_Per_Year"]
SICK_WAIT_DAYS = int(POLICY_DEFAULTS["Sick_Wait_Days"])

CONFIRM_FROM = (1, 1)       # a worker confirms the beginning balance from 1 January ...
CONFIRM_UNTIL = (1, 15)     # ... to 15 January

KIND_FROM_TYPE = {"pto": "pto", "p.t.o.": "pto", "sick": "sick", "autho. absence": "auth", "auth. t.o.": "auth",
                  "authorized absence": "auth", "unpaid": "unpaid"}
ITEM_FROM_KIND = {"pto": "P.T.O.", "sick": "Sick", "auth": "Auth. T.O.", "unpaid": "Unpaid"}


def norm(name: str) -> str:
    return " ".join((name or "").split()).lower()


def _d(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


# ── the cache (rebuilt from Access) ─────────────────────────────────────────

def load_snapshot(snapshot: dict, conn=None) -> dict:
    """
    Replace the cache with what Access holds: {"staff": [...], "balances": [...], "logs": [...], "policy": {...}}.
    What the worker's grid has already shown (shown / acked) survives the refresh.
    """
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        keep = {r["access_id"]: (r["shown"], r["acked"]) for r in
                conn.execute("SELECT access_id, shown, acked FROM pto_absences WHERE access_id IS NOT NULL")}
        by_contact = {s["contact_id"]: s for s in snapshot.get("staff", [])}
        with conn:
            conn.execute("DELETE FROM pto_staff")
            conn.execute("DELETE FROM pto_balances")
            conn.execute("DELETE FROM pto_absences")
            conn.execute("DELETE FROM pto_policy")
            for s in snapshot.get("staff", []):
                conn.execute(
                    "INSERT OR REPLACE INTO pto_staff (name_key, contact_id, name, status, hire_date, prior_years) VALUES (?,?,?,?,?,?)",
                    (norm(s["name"]), s["contact_id"], s["name"].strip(), s.get("status") or "Active", s.get("hire_date"),
                     float(s.get("prior_years") or 0)))
            for b in snapshot.get("balances", []):
                conn.execute(
                    "INSERT OR REPLACE INTO pto_balances (contact_id, year, beginning, worked_before, counted_from, ending, confirmed_date) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (b["contact_id"], b["year"], float(b.get("beginning") or 0), float(b.get("worked_before") or 0),
                     b.get("counted_from"), b.get("ending"), b.get("confirmed_date")))
            for l in snapshot.get("logs", []):
                person = by_contact.get(l["contact_id"])
                kind = KIND_FROM_TYPE.get(norm(l.get("type") or ""))
                shown, acked = keep.get(l.get("access_id"), (0, 0))
                conn.execute(
                    "INSERT INTO pto_absences (access_id, contact_id, name_key, day, kind, approval, hours, notes, status, request_id, "
                    "approved_by, approval_date, requested_by, created_at, shown, acked) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (l.get("access_id"), l["contact_id"], norm(person["name"]) if person else "", l["day"], kind or "",
                     l.get("absence") or "", float(l.get("hours") or 0), l.get("notes") or "",
                     (l.get("status") or "approved").lower(), l.get("request_id"), l.get("approved_by") or "",
                     l.get("approval_date"), l.get("requested_by") or "", l.get("created_at"), shown, acked))
            for name, p in (snapshot.get("policy") or {}).items():
                conn.execute("INSERT OR REPLACE INTO pto_policy (name, value, text) VALUES (?,?,?)",
                             (name, p.get("value"), p.get("text")))
        return {"staff": len(snapshot.get("staff", [])), "absences": len(snapshot.get("logs", []))}
    finally:
        if own:
            conn.close()


def load_seed(data: dict, conn=None) -> dict:
    """Fill the cache from a PTO Tracker-shaped dict (see seed_to_snapshot); tests and one-off tooling."""
    return load_snapshot(seed_to_snapshot(data), conn)


def seed_to_snapshot(data: dict) -> dict:
    """
    Turn a PTO Tracker-shaped dict into the snapshot Access would give:
    {"as_of": "2026-10-13", "staff": [{name, hire_date, prior_years, carry_over, hours_worked}],
     "absences": [{name, date, kind, approval, hours, notes}], "aliases": {...}}
    """
    as_of = str(data.get("as_of") or date.today().isoformat())[:10]
    year = int(as_of[:4])
    staff, balances, ids = [], [], {}
    for i, s in enumerate(data.get("staff", []), start=1000):
        ids[norm(s["name"])] = i
        staff.append({"contact_id": i, "name": s["name"], "status": s.get("status") or "Active", "hire_date": s.get("hire_date"),
                      "prior_years": float(s.get("prior_years") or 0)})
        balances.append({"contact_id": i, "year": year, "beginning": float(s.get("carry_over") or 0),
                         "worked_before": float(s.get("hours_worked") or 0), "counted_from": as_of, "ending": None,
                         "confirmed_date": None})
    for alias, full in (data.get("aliases") or {}).items():       # a second name for the same person
        if norm(full) in ids:
            ids[norm(alias)] = ids[norm(full)]
    logs = []
    for k, a in enumerate(data.get("absences", []), start=1):
        cid = ids.get(norm(a["name"]))
        if cid is None or not a.get("date"):
            continue
        logs.append({"access_id": k, "contact_id": cid, "absence": a.get("approval") or "", "type": a.get("kind") or "",
                     "day": str(a["date"])[:10], "hours": float(a.get("hours") or 0), "notes": a.get("notes") or "",
                     "status": "approved", "request_id": None, "approved_by": "", "approval_date": None})
    return {"staff": staff, "balances": balances, "logs": logs, "policy": {}}


def policy(conn) -> dict:
    """The rules, from T_Timeoff_Policy (defaults where a name is missing). carry_cap None = no limit."""
    vals = dict(POLICY_DEFAULTS)
    cap = None
    for r in conn.execute("SELECT name, value FROM pto_policy"):
        if r["name"] == "Carry_Forward_Cap_Hours":
            cap = float(r["value"]) if r["value"] is not None and r["value"] >= 0 else None
        elif r["value"] is not None:
            vals[r["name"]] = float(r["value"])
    vals["carry_cap"] = cap
    return vals


# ── who is who ──────────────────────────────────────────────────────────────

def _first_token(name: str) -> str:
    parts = norm(name).replace(".", " ").split()
    return parts[0] if parts else ""


def contact_for_login(conn, employee: str):
    """The Access contact a timesheet login is linked to (employees.contact_id), if any."""
    row = conn.execute("SELECT contact_id FROM employees WHERE name = ? COLLATE NOCASE", (employee,)).fetchone()
    return row["contact_id"] if row and row["contact_id"] else None


def resolve_staff(conn, employee: str):
    """
    The cached person for a timesheet login: the contact the login is linked to in Access, else the same name,
    else the one person whose first name starts with the login's ("Chris" -> "Christopher Lentowski").
    Ambiguous or unknown -> None.
    """
    cid = contact_for_login(conn, employee)
    if cid is not None:
        row = conn.execute("SELECT * FROM pto_staff WHERE contact_id = ?", (cid,)).fetchone()
        if row:
            return row
    row = conn.execute("SELECT * FROM pto_staff WHERE name_key = ?", (norm(employee),)).fetchone()
    if row:
        return row
    first = _first_token(employee)
    if len(first) < 3:
        return None
    hits = [r for r in conn.execute("SELECT * FROM pto_staff") if _first_token(r["name"]).startswith(first)]
    return hits[0] if len(hits) == 1 else None


def _contact_id(conn, employee: str):
    cid = contact_for_login(conn, employee)
    if cid is None:
        s = resolve_staff(conn, employee)
        cid = s["contact_id"] if s else None
    return cid


# ── the balances ────────────────────────────────────────────────────────────

def _timesheet_names(conn, contact_id: int, employee: str | None = None) -> list[str]:
    """
    Every name a person's timesheet rows can be stored under: the login(s) linked to the contact, the name the page was asked
    for, and the roster name in Access. The worker's page asks by login and the manager's by roster name; both must find the same hours.
    """
    names = [r["name"] for r in conn.execute("SELECT name FROM employees WHERE contact_id = ?", (contact_id,))]
    if employee:
        names.append(employee)
    s = conn.execute("SELECT name FROM pto_staff WHERE contact_id = ?", (contact_id,)).fetchone()
    if s:
        names.append(s["name"])
    out, seen = [], set()
    for n in names:
        if n and n.strip().lower() not in seen:
            seen.add(n.strip().lower())
            out.append(n)
    return out


def _worked_after(conn, names: list[str], after: date, year: int) -> float:
    """Hours worked (everything except Time Off) on the timesheet of any of `names` after `after`, within `year`."""
    worked = 0.0
    for name in names:
        rows = conn.execute(
            "SELECT job, sun, mon, tue, wed, thu, fri, sat, week_start FROM entries "
            "WHERE employee = ? COLLATE NOCASE AND week_start >= ? AND week_start <= ?",
            (name, (after - timedelta(days=6)).isoformat(), date(year, 12, 31).isoformat())).fetchall()
        for r in rows:
            if (r["job"] or "").strip().lower() == "time off":
                continue
            start = date.fromisoformat(r["week_start"])
            for i, col in enumerate(tdb.DAY_COLUMNS):
                day = start + timedelta(days=i)
                if day > after and day.year == year:
                    worked += r[col] or 0.0
    return worked


def years_of_service(hire: date, prior_years: float, on: date) -> float:
    return max(0.0, prior_years + (on - hire).days / 365.25)


def _first_jan1_on_or_after(d: date) -> date:
    return d if (d.month, d.day) == (1, 1) else date(d.year + 1, 1, 1)


def _balance_row(conn, contact_id: int, year: int):
    return conn.execute("SELECT * FROM pto_balances WHERE contact_id = ? AND year = ?", (contact_id, year)).fetchone()


def _first_year(conn, contact_id: int) -> int | None:
    row = conn.execute("SELECT MIN(year) AS y FROM pto_balances WHERE contact_id = ?", (contact_id,)).fetchone()
    return row["y"] if row and row["y"] is not None else None


def _year_state(conn, s, employee: str, year: int, pol: dict) -> dict:
    """
    One worker's PTO for one calendar year.

    The beginning balance is the worker's T_Timeoff_Balances row for the year. If Access has no row yet (a future
    year, shown as a projection) it is the year before's ending balance, less anything over the carry-forward limit.
    Time off taken is every Approved day in the log; hours worked are the row's "before" hours plus the timesheet.
    """
    cid = s["contact_id"]
    hire = _d(s["hire_date"])
    full_years = 0
    yearly_pto = 0.0
    if hire:
        full_years = int(years_of_service(hire, s["prior_years"] or 0, date(year - 1, 12, 31)))
        yearly_pto = round(min(full_years * pol["PTO_Hours_Per_Year_Of_Service"], pol["PTO_Cap_Hours"]))

    bal = _balance_row(conn, cid, year)
    first = _first_year(conn, cid)
    lost = 0.0
    if bal is not None:
        carry, base_worked = bal["beginning"] or 0.0, bal["worked_before"] or 0.0
        counted_from = _d(bal["counted_from"]) or date(year - 1, 12, 31)
        carry_note = "Beginning balance (T_Timeoff_Balances)"
    elif first is not None and year > first:
        prev = _year_state(conn, s, employee, year - 1, pol)
        ending = max(prev["remaining"], 0.0)
        cap = pol["carry_cap"]
        carry = min(ending, cap) if cap is not None else ending
        lost = round(ending - carry, 2)
        base_worked, counted_from = 0.0, date(year - 1, 12, 31)
        carry_note = f"{year - 1} ending balance"
    else:
        carry, base_worked, counted_from, carry_note = 0.0, 0.0, date(year - 1, 12, 31), "No balance row in Access"
    if counted_from.year < year and counted_from != date(year - 1, 12, 31):
        counted_from = date(year - 1, 12, 31)

    used = {"pto": 0.0, "sick": 0.0, "auth": 0.0, "unpaid": 0.0}
    history = []
    for a in conn.execute("SELECT * FROM pto_absences WHERE contact_id = ? AND status = 'approved' AND substr(day,1,4) = ? "
                          "ORDER BY day", (cid, str(year))):
        if a["kind"] in used:
            used[a["kind"]] += a["hours"]
        history.append({"date": a["day"], "kind": a["kind"], "hours": a["hours"], "approval": a["approval"] or a["approved_by"],
                        "notes": a["notes"], "source": "access"})

    hours_worked = base_worked + _worked_after(conn, _timesheet_names(conn, cid, employee), counted_from, year)
    accrued = round(hours_worked * (yearly_pto / pol["PTO_Accrual_Base_Hours"]), 2)
    available = round(carry + accrued, 2)
    return {"year": year, "full_years": full_years, "yearly_pto": yearly_pto, "hours_worked": hours_worked,
            "carry": carry, "carry_note": carry_note, "lost": lost, "accrued": accrued, "available": available,
            "used": used, "remaining": round(available - used["pto"], 2), "history": history, "has_row": bal is not None,
            "counted_from": counted_from.isoformat(), "first_year": first}


HOLIDAY_PERIODS = ((1, 2, "Jan–Feb"), (3, 4, "Mar–Apr"), (5, 6, "May–Jun"), (7, 8, "Jul–Aug"), (9, 10, "Sep–Oct"), (11, 12, "Nov–Dec"))


def _holiday_pay(notes) -> bool:
    return "holiday" in (notes or "").lower()


def _holiday_pay_lines(conn, contact_id: int, year: int) -> list[tuple[str, float]]:
    """[(day, hours)] from "Time Off / Holiday pay" lines on the worker's timesheet in `year`."""
    out: list[tuple[str, float]] = []
    for name in _timesheet_names(conn, contact_id):
        for r in conn.execute("SELECT week_start, sun, mon, tue, wed, thu, fri, sat FROM entries WHERE employee = ? COLLATE NOCASE "
                              "AND LOWER(job) = 'time off' AND LOWER(service_item) = 'holiday pay' AND year = ?", (name, year)):
            start = date.fromisoformat(r["week_start"])
            for i, col in enumerate(tdb.DAY_COLUMNS):
                if r[col]:
                    d = start + timedelta(days=i)
                    if d.year == year:
                        out.append((d.isoformat(), float(r[col])))
    return out


def holiday_year(conn, s, year: int, today: date, pol: dict, _depth: int = 0) -> dict:
    """
    Paid holiday hours for one calendar year: carried from last year, earned (a paid day for each pair of months with no time
    off taken), used (days the log records as holiday pay) and what is available. Needs one full year of service by January 1.
    """
    hire = _d(s["hire_date"])
    anniversary = date(hire.year + 1, hire.month, min(hire.day, 28)) if hire else None
    from_day = _first_jan1_on_or_after(anniversary) if anniversary else None
    eligible = bool(from_day) and from_day <= date(year, 1, 1)
    per = float(pol.get("Holiday_Hours_Per_Period", 8.0))
    rows = list(conn.execute("SELECT day, kind, hours, notes FROM pto_absences WHERE contact_id = ? AND status = 'approved' "
                             "AND substr(day,1,4) = ?", (s["contact_id"], str(year))))
    paid_days = [(r["day"], r["hours"]) for r in rows if _holiday_pay(r["notes"])]
    logged = {d for d, _h in paid_days}
    paid_days += [(d, h) for d, h in _holiday_pay_lines(conn, s["contact_id"], year) if d not in logged]    # timesheet "Holiday pay" lines
    used = round(sum(h for _d, h in paid_days), 2)
    periods, earned = [], 0.0
    for m1, m2, label in HOLIDAY_PERIODS:
        end = date(year, m2, 28) + timedelta(days=4)
        end = end - timedelta(days=end.day)                              # last day of the second month
        off = round(sum(r["hours"] for r in rows if r["kind"] in ("pto", "sick", "auth", "unpaid") and not _holiday_pay(r["notes"])
                        and int(r["day"][5:7]) in (m1, m2)), 2)
        paid = round(sum(h for d, h in paid_days if int(d[5:7]) in (m1, m2)), 2)
        if paid > 0:                                                      # the log already shows the day was paid
            status, got, why = "earned", paid, "Holiday pay recorded"
        elif not eligible:
            status, got, why = "not_eligible", 0.0, "Needs one full year of service by January 1"
        elif off > 0:
            status, got, why = "missed", 0.0, "%s h of time off taken in these months" % (("%.2f" % off).rstrip("0").rstrip("."))
        elif today <= end:
            status, got, why = "in_progress", 0.0, "Earned at the end of %s if no time off is taken" % label.split("–")[1]
        else:
            status, got, why = "earned", per, "No time off taken"
        earned += got
        periods.append({"label": label, "status": status, "earned": got, "note": why, "ends": end.isoformat()})
    carry = 0.0
    first = _first_year(conn, s["contact_id"])
    if _depth < 6 and first is not None and year - 1 >= first:
        prev = holiday_year(conn, s, year - 1, today, pol, _depth + 1)
        carry = max(0.0, prev["available"])
    return {"year": year, "eligible": eligible, "from": from_day.isoformat() if from_day else None, "per_period": per,
            "periods": periods, "carry": round(carry, 2), "earned": round(earned, 2), "used": used,
            "available": round(carry + earned - used, 2)}


def confirmation(conn, s, st: dict, today: date) -> dict:
    """
    The January check: does the worker agree with the beginning balance, and by when. It applies from the first
    year-end rollover on; the year the balance came from the PTO Tracker has none.
    """
    year = st["year"]
    opens, closes = date(year, *CONFIRM_FROM), date(year, *CONFIRM_UNTIL)
    bal = _balance_row(conn, s["contact_id"], year)
    confirmed = bal["confirmed_date"] if bal is not None else None
    rolled = st["first_year"] is not None and year > st["first_year"]
    return {
        "year": year, "balance": round(st["carry"], 2), "opens": opens.isoformat(), "deadline": closes.isoformat(),
        "applies": rolled,
        "open": rolled and opens <= today <= closes and not confirmed,
        "confirmed_at": confirmed,
        "confirmed_balance": round(st["carry"], 2) if confirmed else None,
        "overdue": rolled and today > closes and not confirmed and st["carry"] > 0,
    }


def ensure_rollover(backend, today: date | None = None) -> int:
    """
    Make sure every worker has a T_Timeoff_Balances row for the current year. If not, write the year-end rollover to
    Access: the previous year's Ending_Balance, and this year's row starting from it (less any carry-forward limit).
    Returns how many Access rows were written; 0 when nothing was needed or Access is not writable.
    """
    if backend is None:
        return 0
    today = today or date.today()
    year = today.year
    conn = tdb.get_connection()
    try:
        pol = policy(conn)
        wrote = 0
        for s in conn.execute("SELECT * FROM pto_staff").fetchall():
            first = _first_year(conn, s["contact_id"])
            if first is None or first >= year or _balance_row(conn, s["contact_id"], year) is not None:
                continue
            login = conn.execute("SELECT name FROM employees WHERE contact_id = ? LIMIT 1", (s["contact_id"],)).fetchone()
            employee = login["name"] if login else s["name"]
            prev = _year_state(conn, s, employee, year - 1, pol)
            ending = round(max(prev["remaining"], 0.0), 2)
            cap = pol["carry_cap"]
            carry = min(ending, cap) if cap is not None else ending
            try:
                backend.upsert_balance(s["contact_id"], year - 1, ending=prev["remaining"])
                backend.upsert_balance(s["contact_id"], year, beginning=round(carry, 2), worked_before=0.0,
                                       counted_from=date(year - 1, 12, 31).isoformat())
                wrote += 2
            except Exception:  # noqa: BLE001 - Access busy: try again on the next refresh
                logger.exception("could not write the %s rollover for contact %s", year, s["contact_id"])
        return wrote
    finally:
        conn.close()


def confirm_balance(employee: str, today: date | None = None, conn=None) -> dict:
    """Record, in Access, that the worker has checked and agrees with their beginning balance (January only)."""
    import timeoff_access
    today = today or date.today()
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        s = resolve_staff(conn, employee)
        if s is None:
            raise ValueError("You are not in the PTO tracker.")
        st = _year_state(conn, s, employee, today.year, policy(conn))
        c = confirmation(conn, s, st, today)
        if not c["open"]:
            raise ValueError("Your balance is already confirmed." if c["confirmed_at"]
                             else f"Confirmation is open from 1 to 15 January ({today.year}).")
        backend = timeoff_access.get_backend(for_write=True)
        if backend is None:
            raise ValueError("The Hub cannot reach Access to record your confirmation. Try again shortly.")
        when = datetime.now().isoformat(timespec="seconds")
        backend.upsert_balance(s["contact_id"], today.year, confirmed_date=when)
        with conn:
            conn.execute("UPDATE pto_balances SET confirmed_date = ? WHERE contact_id = ? AND year = ?",
                         (when, s["contact_id"], today.year))
        return confirmation(conn, s, st, today)
    finally:
        if own:
            conn.close()


def balances(employee: str, today: date | None = None, conn=None) -> dict | None:
    """The PTO page for one worker, or None if the worker is not in the PTO tracker."""
    today = today or date.today()
    year = today.year
    own = conn is None
    conn = conn or tdb.get_connection()
    try:
        s = resolve_staff(conn, employee)
        if s is None:
            return None
        pol = policy(conn)
        hire = _d(s["hire_date"])
        st = _year_state(conn, s, employee, year, pol)
        nxt = _year_state(conn, s, employee, year + 1, pol)
        used = st["used"]

        sick_eligible = bool(hire) and (today - hire).days > pol["Sick_Wait_Days"]
        sick_allowed = pol["Sick_Hours_Per_Year"] if sick_eligible else 0.0
        anniversary = date(hire.year + 1, hire.month, min(hire.day, 28)) if hire else None
        pto_from = _first_jan1_on_or_after(anniversary) if anniversary else None
        pto_eligible = bool(pto_from) and pto_from <= date(year, 1, 1)
        sick_from = hire + timedelta(days=int(pol["Sick_Wait_Days"]) + 1) if hire else None

        return {
            "employee": s["name"],
            "status": s["status"],
            "year": year,
            "joining_date": hire.isoformat() if hire else None,
            "years_of_service": round(years_of_service(hire, s["prior_years"] or 0, today), 2) if hire else None,
            "full_years_at_year_start": st["full_years"],
            "data_as_of": st["counted_from"],
            "pto": {
                "yearly_entitlement": st["yearly_pto"], "hours_worked": round(st["hours_worked"], 2),
                "carry_over": round(st["carry"], 2), "accrued": st["accrued"], "available": st["available"],
                "used": round(used["pto"], 2), "remaining": st["remaining"],
            },
            "year_end": {
                "closing_year": year, "closing_balance": st["remaining"],
                "next_year": year + 1, "next_year_beginning": round(nxt["carry"], 2),
                "will_not_carry": nxt["lost"], "carry_cap": pol["carry_cap"],
            },
            "policy": {"pto_per_year": pol["PTO_Hours_Per_Year_Of_Service"], "pto_cap": pol["PTO_Cap_Hours"],
                       "pto_base": pol["PTO_Accrual_Base_Hours"], "sick_hours": pol["Sick_Hours_Per_Year"],
                       "sick_wait_days": pol["Sick_Wait_Days"], "holiday_hours": pol["Holiday_Hours_Per_Period"],
                       "notice_hours": pol["PTO_Notice_Hours"], "carry_cap": pol["carry_cap"]},
            "carry_note": st["carry_note"],
            "confirmation": confirmation(conn, s, st, today),
            "sick": {"allowed": sick_allowed, "used": round(used["sick"], 2),
                     "remaining": round(sick_allowed - used["sick"], 2)},
            "authorized_absence": {"used": round(used["auth"], 2)},
            "unpaid": {"used": round(used["unpaid"], 2)},
            "eligibility": {
                "pto": {"eligible": pto_eligible, "from": pto_from.isoformat() if pto_from else None,
                        "rule": "One full year of service by January 1"},
                "sick": {"eligible": sick_eligible, "from": sick_from.isoformat() if sick_from else None,
                         "rule": f"After the first {int(pol['Sick_Wait_Days'])} days of service"},
                "paid_holiday": {"eligible": pto_eligible, "from": pto_from.isoformat() if pto_from else None,
                                 "rule": "One full year of service by January 1, and two consecutive paired "
                                         "months worked without time off"},
            },
            "history": st["history"],
            "holiday": holiday_year(conn, s, year, today, pol),
        }
    finally:
        if own:
            conn.close()


# ── requests (rows of the Access log that have a Request_ID) ────────────────

def _grouped(rows) -> list[dict]:
    """Day rows -> one dict per request: {request_id, contact_id, item, status, days{iso: hours}, total, reason, ...}."""
    out: dict[int, dict] = {}
    for r in rows:
        g = out.setdefault(r["request_id"], {
            "request_id": r["request_id"], "contact_id": r["contact_id"], "item": ITEM_FROM_KIND.get(r["kind"], ""),
            "kind": r["kind"], "status": r["status"], "days": {}, "reason": r["notes"] or "", "approved_by": r["approved_by"] or "",
            "approval_date": r["approval_date"], "requested_by": r["requested_by"] or "", "created_at": r["created_at"],
            "name_key": r["name_key"], "revoked_days": {}})
        g.setdefault("_rows", []).append(r)
    for g in out.values():
        # One status per request: waiting if any day waits, else approved if any day stands, else revoked. Days that were
        # revoked out of an approved request are listed apart, so the request shows only what still stands.
        statuses = {x["status"] for x in g["_rows"]}
        main = ("pending" if "pending" in statuses else "approved" if "approved" in statuses
                else "revoked" if "revoked" in statuses else g["status"])
        g["status"] = main
        for x in g["_rows"]:
            bucket = "days" if x["status"] == main or main not in ("pending", "approved") else "revoked_days"
            g.setdefault(bucket, {})
            g[bucket][x["day"]] = g[bucket].get(x["day"], 0.0) + (x["hours"] or 0.0)
        g.setdefault("days", {})
        g.setdefault("revoked_days", {})
        del g["_rows"]
        g["total"] = round(sum(g["days"].values()), 2)
        g["first_day"] = min(g["days"]) if g["days"] else None
    return sorted(out.values(), key=lambda g: g["request_id"])


def decision_note(g: dict) -> str:
    """Who made the decision a request list shows. A revoked request names whoever revoked it (the notes carry
    "[revoked by NAME: reason]"), not the person who approved it first."""
    if g["status"] == "revoked":
        m = re.search(r"\[revoked by ([^:\]]+)", g.get("reason") or "")
        return f"revoked by {m.group(1).strip()}" if m else "revoked"
    return f"by {g['approved_by']}" if g["approved_by"] else ""


def requests(conn, status: str | None = None, contact_id: int | None = None) -> list[dict]:
    sql = "SELECT * FROM pto_absences WHERE request_id IS NOT NULL"
    params: list = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if contact_id is not None:
        sql += " AND contact_id = ?"
        params.append(contact_id)
    return _grouped(conn.execute(sql + " ORDER BY request_id, day", params).fetchall())


def request_rows(conn, name: str | None = None, date_from: str | None = None, date_to: str | None = None,
                 status: str | None = None) -> list[dict]:
    """
    Every worker's time-off requests, newest first, for the supervisor's list: who, what kind, which days and hours, and the
    decision. Filters: worker name, a date range (a request matches when any of its days falls in it) and status.
    """
    out = []
    names = {r["contact_id"]: r["name"] for r in conn.execute("SELECT contact_id, name FROM pto_staff")}
    for g in requests(conn, status=status or None):
        who = g["requested_by"] or names.get(g["contact_id"], "?")
        if name and norm(who) != norm(name) and norm(names.get(g["contact_id"], "")) != norm(name):
            continue
        days = sorted(g["days"].items())
        if date_from and not any(d >= date_from for d, _h in days):
            continue
        if date_to and not any(d <= date_to for d, _h in days):
            continue
        if (date_from or date_to) and not any((not date_from or d >= date_from) and (not date_to or d <= date_to) for d, _h in days):
            continue
        out.append({"id": g["request_id"], "employee": who, "worker": names.get(g["contact_id"]) or who, "type": g["item"], "status": g["status"], "total": g["total"],
                    "days": [{"date": d, "hours": h} for d, h in days], "first_day": g["first_day"],
                    "requested_at": (g["created_at"] or "")[:16].replace("T", " "), "reason": g["reason"],
                    "decided_by": g["approved_by"], "decided_at": (g["approval_date"] or "")[:10]})
    out.sort(key=lambda r: r["id"], reverse=True)
    return out


def get_request(conn, request_id: int) -> dict | None:
    rows = conn.execute("SELECT * FROM pto_absences WHERE request_id = ? ORDER BY day", (request_id,)).fetchall()
    g = _grouped(rows)
    return g[0] if g else None


def pending_hours(conn, employee: str, kind: str) -> float:
    """Hours already asked for (and not yet decided) for one kind of time off: they reserve the balance."""
    cid = _contact_id(conn, employee)
    if cid is None:
        return 0.0
    row = conn.execute("SELECT COALESCE(SUM(hours), 0) AS h FROM pto_absences WHERE request_id IS NOT NULL AND status = 'pending' "
                       "AND contact_id = ? AND kind = ?", (cid, kind)).fetchone()
    return round(row["h"], 2)


def week_requests(conn, employee: str, week_start: date) -> list[dict]:
    """What the worker's grid shows for one week: waiting requests, and decided ones until their next sign-in."""
    cid = _contact_id(conn, employee)
    if cid is None:
        return []
    days = [(week_start + timedelta(days=i)).isoformat() for i in range(7)]
    rows = conn.execute(
        "SELECT * FROM pto_absences WHERE request_id IS NOT NULL AND contact_id = ? AND day >= ? AND day <= ? "
        "AND status != 'revoked' AND (status = 'pending' OR acked = 0) ORDER BY request_id, day", (cid, days[0], days[6])).fetchall()
    out = []
    for g in _grouped(rows):
        cells = {tdb.DAY_COLUMNS[days.index(d)]: h for d, h in g["days"].items() if d in days}
        out.append({"id": g["request_id"], "status": g["status"], "service_item": g["item"], "days": cells,
                    "total": round(sum(cells.values()), 2), "reason": g["reason"], "admin_note": ""})
    return out


def mark_shown(conn, employee: str) -> None:
    """The worker's own grid has displayed their decisions; the next sign-in clears them."""
    cid = _contact_id(conn, employee)
    if cid is None:
        return
    with conn:
        conn.execute("UPDATE pto_absences SET shown = 1 WHERE request_id IS NOT NULL AND contact_id = ? "
                     "AND status != 'pending' AND shown = 0", (cid,))


def ack(employee: str) -> None:
    """Sign-in: decisions the worker has already seen go away (declined rows vanish, green fades)."""
    conn = tdb.get_connection()
    try:
        cid = _contact_id(conn, employee)
        if cid is None:
            return
        with conn:
            conn.execute("UPDATE pto_absences SET acked = 1 WHERE request_id IS NOT NULL AND contact_id = ? "
                         "AND status != 'pending' AND shown = 1", (cid,))
    finally:
        conn.close()
