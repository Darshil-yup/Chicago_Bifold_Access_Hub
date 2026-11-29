r"""
Copy the Hub's older clock history into Access.

The Hub keeps every punch it has ever shown (including the ones imported from the client's Excel workbook) in its own database,
timesheet.db, table clock_events. Access only has the punches the Hub wrote since it started writing there, so Access reports and
queries miss almost everything older. This tool adds the missing days to the client's table T_EmployeeClocking, in the same format the
Hub writes today (times of day on 1899-12-30, Time_Worked as a fraction of a day). It only ADDS: a day that already has a row for that
employee is left alone, so running it again adds nothing. It never changes or deletes an existing row.

  python backfill_clocking_to_access.py --db "Z:\\Database\\DBMS_be.accdb"                     (dry run: writes nothing)
  python backfill_clocking_to_access.py --db "Z:\\Database\\DBMS_be.accdb" --apply             (copies the database first)

Options:
  --hub-db FILE      the Hub's timesheet.db (default C:\\ProgramData\\Chicago BiFold Access Hub\\timesheet.db), opened read-only
  --map-file FILE    CSV with the columns hub_name,contact_id for names the Hub cannot match by itself (see the dry run's list)
  --tables WHICH     employee (default: T_EmployeeClocking), timesheet (T_TimeSheetClocking) or both
  --include-open     also add punches with a clock-in but no clock-out (hours left empty); default is to skip them
  --no-backup        skip the copy of the database that --apply makes first

Who a punch belongs to: the Hub's employees table says which Access contact each Hub name is (contact_id); --map-file adds to that.
A punch whose name has no contact is listed and skipped. Test names (Alpha, Bravo, anything starting 'ZZ TEST' or 'Preview') are skipped.
A day with neither a clock-in nor a clock-out is skipped.

Close Access, and stop the Hub or run this when nobody is punching. Needs pyodbc and Microsoft Access (the database driver).
Exit code 0 on success, 1 when it could not run, 2 when some punches were skipped for a reason worth looking at.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import shutil
import sqlite3
import sys
from collections import Counter
from pathlib import Path

DEFAULT_HUB_DB = r"C:\ProgramData\Chicago BiFold Access Hub\timesheet.db"
TIME_BASE = dt.datetime(1899, 12, 30)
TEST_NAMES = {"alpha", "bravo", "preview admin", "preview worker"}


def is_test_name(name: str) -> bool:
    n = (name or "").strip().lower()
    return n in TEST_NAMES or n.startswith("zz test") or n.startswith("preview")


def parse_iso(s):
    return dt.datetime.fromisoformat(s) if s else None


def time_of_day(d):
    return None if d is None else TIME_BASE.replace(hour=d.hour, minute=d.minute, second=d.second)


def classify(events, contact_of: dict, existing: dict, include_open: bool = False) -> dict:
    """Sort Hub punches into what to write and what to skip. Pure: touches nothing.
    events: dicts with employee, work_date, clock_in, clock_out, no_lunch, duration.
    contact_of: Hub name -> Access contact id. existing: {(contact_id, 'YYYY-MM-DD'): (clock_in_hhmmss|None, clock_out_hhmmss|None)}."""
    out = {"write": [], "present": 0, "conflict": [], "unmapped": Counter(), "test": 0, "empty": 0, "open": 0}
    seen = set()
    for e in events:
        name = e["employee"]
        if is_test_name(name):
            out["test"] += 1
            continue
        cid = contact_of.get(name)
        if not cid:
            out["unmapped"][name] += 1
            continue
        cin, cout = parse_iso(e["clock_in"]), parse_iso(e["clock_out"])
        if cin is None and cout is None:
            out["empty"] += 1
            continue
        key = (int(cid), e["work_date"])
        if key in existing:
            out["present"] += 1
            old_in, old_out = existing[key]
            def hms(d):
                return None if d is None else d.strftime("%H:%M:%S")
            if (old_in and hms(cin) and old_in[:5] != hms(cin)[:5]) or (old_out and hms(cout) and old_out[:5] != hms(cout)[:5]):
                out["conflict"].append((name, e["work_date"], f"Access {old_in}-{old_out}", f"Hub {hms(cin)}-{hms(cout)}"))
            continue
        if cout is None and not include_open:
            out["open"] += 1
            continue
        if key in seen:                         # the same employee and day twice in the Hub: keep the first
            continue
        seen.add(key)
        out["write"].append({"cid": int(cid), "date": e["work_date"], "in": cin, "out": cout,
                             "no_lunch": e["no_lunch"], "duration": e["duration"]})
    return out


def _connect(db: str, readonly: bool = False):
    import pyodbc
    return pyodbc.connect(f"DRIVER={{Microsoft Access Driver (*.mdb, *.accdb)}};DBQ={db};" + ("ReadOnly=1;" if readonly else ""))


def _read_existing(cur, which: str) -> dict:
    """(contact_id, date) -> (clock_in 'HH:MM:SS' or None, clock_out ...) for the table(s) asked for. A day counts as present when
    ANY chosen table already has it, so the same day is never doubled."""
    ex: dict = {}
    def hms(v):
        return None if v is None else v.strftime("%H:%M:%S")
    if which in ("employee", "both"):
        for e, d, i, o in cur.execute("SELECT Employee_ID, Clock_Date, [Clock-In], [Clock-Out] FROM T_EmployeeClocking"):
            if e is not None and d is not None:
                ex[(int(e), d.strftime("%Y-%m-%d"))] = (hms(i), hms(o))
    if which in ("timesheet", "both"):
        for e, d, i, o in cur.execute("SELECT Employee_ID, Dt_Date, Clock_In, Clock_Out FROM T_TimeSheetClocking"):
            if e is not None and d is not None:
                ex.setdefault((int(e), d.strftime("%Y-%m-%d")), (hms(i), hms(o)))
    return ex


def _load_map(path: str | None) -> dict:
    m = {}
    if path:
        with open(path, newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if (row.get("hub_name") or "").strip() and (row.get("contact_id") or "").strip().isdigit():
                    m[row["hub_name"].strip()] = int(row["contact_id"])
    return m


def _candidates(cur, name: str) -> list:
    first = name.split()[0].replace(".", "").lower() if name else ""
    out = []
    for i, f, l, t in cur.execute("SELECT ID, [First Name], [Last Name], [Contact Type] FROM T_Contacts"):
        if first and (f or "").strip().lower().startswith(first) and "employ" in (t or "").lower():
            out.append(f"{i}: {(f or '').strip()} {(l or '').strip()}")
    return out[:4]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--db", required=True, help="the Access back end (DBMS_be.accdb)")
    ap.add_argument("--hub-db", default=DEFAULT_HUB_DB)
    ap.add_argument("--map-file")
    ap.add_argument("--tables", choices=("employee", "timesheet", "both"), default="employee")
    ap.add_argument("--include-open", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--no-backup", action="store_true")
    a = ap.parse_args(argv)

    for label, p in (("Access database", a.db), ("Hub database", a.hub_db)):
        if not Path(p).is_file():
            print(f"{label} not found: {p}")
            return 1
    hub = sqlite3.connect("file:" + Path(a.hub_db).as_posix() + "?mode=ro", uri=True)
    hub.row_factory = sqlite3.Row
    contact_of = {r["name"]: r["contact_id"] for r in hub.execute("SELECT name, contact_id FROM employees WHERE contact_id IS NOT NULL")}
    contact_of.update(_load_map(a.map_file))
    events = [dict(r) for r in hub.execute(
        "SELECT employee, work_date, clock_in, clock_out, no_lunch, duration FROM clock_events ORDER BY work_date, id")]
    hub.close()

    conn = _connect(a.db, readonly=not a.apply)         # a dry run opens the database read-only
    try:
        cur = conn.cursor()
        needed = ["T_EmployeeClocking"] if a.tables == "employee" else ["T_TimeSheetClocking"] if a.tables == "timesheet" else ["T_EmployeeClocking", "T_TimeSheetClocking"]
        for t in needed:
            if not any(True for _ in cur.tables(table=t, tableType="TABLE")):
                print(f"{t} was not found in {a.db}.")
                return 1
        plan = classify(events, contact_of, _read_existing(cur, a.tables), a.include_open)
        years = Counter(w["date"][:4] for w in plan["write"])
        print(f"Hub punches read:           {len(events)}")
        print(f"To add to Access:           {len(plan['write'])}   by year {dict(sorted(years.items()))}")
        print(f"Already in Access:          {plan['present']}   (left alone; {len(plan['conflict'])} of them show different times)")
        print(f"Skipped, no contact for name: {sum(plan['unmapped'].values())}")
        print(f"Skipped, still open:        {plan['open']}   (add --include-open to write them)")
        print(f"Skipped, no times at all:   {plan['empty']}")
        print(f"Skipped, test names:        {plan['test']}")
        for name, n in plan["unmapped"].most_common():
            hints = _candidates(cur, name)
            print(f"  ? '{name}' x{n}: " + ("; ".join(hints) if hints else "no obvious employee contact") + "   -> add  \"" + name + ",<contact id>\"  to the map file")
        for c in plan["conflict"][:10]:
            print("  ~ differs:", *c)
        code = 2 if plan["unmapped"] or plan["conflict"] else 0
        if not a.apply:
            print("Dry run: nothing was written. Add --apply to write these rows.")
            return code
        if not plan["write"]:
            print("Nothing to add.")
            return code
        weeks = None
        if a.tables in ("timesheet", "both"):
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
            try:
                from Timesheet import weeks  # type: ignore
            except Exception as e:  # noqa: BLE001
                print(f"--tables {a.tables} needs the Hub's Timesheet package (for week numbers), which was not found: {e}")
                return 1
        if not a.no_backup:
            conn.close()
            src = Path(a.db)
            backup = src.with_name(f"{src.stem}.backup-{dt.datetime.now():%Y%m%d-%H%M%S}-clockfill{src.suffix}")
            shutil.copy2(src, backup)
            print(f"Backup: {backup}")
            conn = _connect(a.db)
            cur = conn.cursor()
        now = dt.datetime.now()
        done = 0
        for w in plan["write"]:
            day = dt.datetime.strptime(w["date"], "%Y-%m-%d")
            if a.tables in ("employee", "both"):
                cur.execute("INSERT INTO T_EmployeeClocking (Employee_ID, Clock_Date, [Clock-In], [Clock-Out], Time_Worked) VALUES (?,?,?,?,?)",
                            (w["cid"], day, time_of_day(w["in"]), time_of_day(w["out"]),
                             None if w["duration"] is None else float(w["duration"]) / 24.0))
            if a.tables in ("timesheet", "both"):
                d = day.date()
                cur.execute("INSERT INTO T_TimeSheetClocking (Employee_ID, Dt_Year, Dt_Week, Dt_Date, Clock_In, Clock_Out, Lunch, Duration, DateCreated, DateModified) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (w["cid"], weeks.week_year(d), weeks.week_number(d), day, w["in"], w["out"], not bool(w["no_lunch"]),
                             w["duration"], now, now))
            done += 1
            if done % 500 == 0:
                conn.commit()
                print(f"  ... {done}/{len(plan['write'])}")
        conn.commit()
        for t in needed:
            print(f"{t} now has {cur.execute('SELECT COUNT(*) FROM ' + t).fetchone()[0]} rows.")
        print(f"Added {done} day(s).")
        return code
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
