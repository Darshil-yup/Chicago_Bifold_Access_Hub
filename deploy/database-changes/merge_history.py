"""
Bring the timesheet HISTORY into Access.

The old Excel workbook (and the Hub's own timesheet.db, which was filled from it) holds every timesheet line and every clock punch the shop
has recorded. Until now only the clock punches were copied into Access, and timesheet lines were written to Access only for weeks entered in the Hub
after it went live. So Access's T_TimeSheetList / T_TimeSheetDetails lacked everything before that: the history is here.

What it does, per employee-week and per clock day:
  * Already in Access (same person, same week or day): left exactly as it is. A week whose hours differ from the source's is reported (never changed).
  * Not in Access: written with the Hub's own, proven writer (`sync_writer`), so the rows are identical to a week entered in the Hub:
    header in T_TimeSheetList, one line per job and service item in T_TimeSheetDetails, the day dates filled, CreatedBy "Excel history import".
  * A week is written whole or not at all. A week is not written when a person is not linked to an Access contact, or a job or service item
    is not in Access; the report lists each one with the number of lines it holds. `--create-missing-jobs` adds the missing jobs to T_Contacts
    (Contact Type "Job-Location", created by "AccessHub-AutoProvision") so those weeks can be written too.
Nothing is deleted or overwritten.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

import merge_databases as md

ACTOR = "Excel history import"
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_writer(create_missing: bool):
    """The Hub's own Access writer and resolvers (they are bundled in the packaged tool, or found beside it when run from the project)."""
    os.environ["HUB_QUIET_RESOLVE"] = "1"
    os.environ["TS_AUTO_PROVISION"] = "1" if create_missing else "0"
    for p in (repo_root(), repo_root() / "access-hub"):
        if p.is_dir() and str(p) not in sys.path:
            sys.path.append(str(p))
    import resolvers  # noqa: PLC0415
    import sync_writer  # noqa: PLC0415
    from Timesheet import weeks  # noqa: PLC0415
    return sync_writer, resolvers, weeks


def is_history_source(path: str) -> bool:
    """A Hub timesheet.db: it has the timesheet lines and the workers."""
    try:
        c = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        try:
            names = {r[0].lower() for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            c.close()
        return {"entries", "employees"} <= names
    except sqlite3.Error:
        return False


def convert_workbook(path: str) -> str:
    """The Excel workbook as a temporary timesheet.db (the same importer the Hub used)."""
    for p in (repo_root(),):
        if p.is_dir() and str(p) not in sys.path:
            sys.path.append(str(p))
    from Timesheet.import_workbook import import_workbook  # noqa: PLC0415
    out = Path(tempfile.mkdtemp(prefix="cbf-workbook-")) / "workbook-timesheet.db"
    import_workbook(Path(path), str(out))
    return str(out)


def employee_contacts(path: str) -> dict[str, int]:
    """{worker name (lower case): Access contact id} as the owner linked them in a Hub timesheet.db."""
    c = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(employees)")}
        if "contact_id" not in cols:
            return {}
        return {str(n).strip().lower(): int(cid) for n, cid in c.execute("SELECT name, contact_id FROM employees WHERE contact_id IS NOT NULL")}
    finally:
        c.close()


def _ymd(v: Any) -> str:
    return v.strftime("%Y-%m-%d") if isinstance(v, (date, datetime)) else str(v)[:10]


def merge_history(label: str, src_path: str, dest_path: str, apply: bool, create_missing: bool, emp_map: dict[str, int],
                  planned: dict, forced: set = frozenset(), out=print) -> list[md.TableResult]:
    import pyodbc

    sync_writer, resolvers, weeks_mod = load_writer(create_missing)
    src = sqlite3.connect(Path(src_path).resolve().as_uri() + "?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    ids = employee_contacts(src_path)
    for name, cid in emp_map.items():
        if name in forced:
            ids[name] = cid                               # a link the owner wrote by hand (employee-map.csv) beats the file's own
        else:
            ids.setdefault(name, cid)

    entries = [dict(r) for r in src.execute("SELECT * FROM entries ORDER BY week_start, employee, job, service_item")]
    clocks = [dict(r) for r in src.execute("SELECT * FROM clock_events ORDER BY work_date, employee")] if \
        src.execute("SELECT 1 FROM sqlite_master WHERE name = 'clock_events'").fetchone() else []
    src.close()

    wk_res = md.TableResult(label, "Timesheet weeks (history)")
    ln_res = md.TableResult(label, "Timesheet lines (history)")
    ck_res = md.TableResult(label, "Clock punches (history)")

    # Two connections: one only reads (the questions "is it there, does the job exist"), and one only writes, with no cursor ever left open on it
    # (the writer changes the connection's mode, which Access refuses while a cursor is open).
    rconn = pyodbc.connect(f"Driver={{{md.DRIVER}}};Dbq={dest_path};ReadOnly=1;", autocommit=True)
    wconn = pyodbc.connect(f"Driver={{{md.DRIVER}}};Dbq={dest_path};ReadOnly=0;", autocommit=True) if apply else None
    try:
        cur = rconn.cursor()
        contact_ids = {int(r[0]) for r in cur.execute("SELECT ID FROM T_Contacts") if r[0] is not None}
        have_weeks: dict[str, float] = {}
        for k, t in cur.execute("SELECT EmpID_YY_WK, SUM(Activity_Total) FROM T_TimeSheetDetails GROUP BY EmpID_YY_WK").fetchall():
            if k:
                have_weeks[str(k).strip().lower()] = float(t or 0)
        for (k,) in cur.execute("SELECT EmpID_YY_WK FROM T_TimeSheetList").fetchall():
            if k:
                have_weeks.setdefault(str(k).strip().lower(), 0.0)

        job_cache: dict[str, bool] = {}
        item_cache: dict[str, bool] = {}

        def job_ok(name: str) -> bool:
            if name not in job_cache:
                job_cache[name] = resolvers.resolve_job_contact_id(name, conn=rconn, auto_provision=False) is not None
            return job_cache[name]

        def item_ok(name: str) -> bool:
            if name not in item_cache:
                item_cache[name] = resolvers.resolve_service_item_id(name, conn=rconn, auto_provision=False) is not None
            return item_cache[name]

        # ── weeks ──
        by_week: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for e in entries:
            by_week[(e["employee"], str(e["week_start"])[:10])].append(e)
        wk_res.read, ln_res.read = len(by_week), len(entries)
        missing_jobs: Counter = Counter()
        missing_items: Counter = Counter()
        not_linked: Counter = Counter()
        to_create_jobs: set = set()
        for (emp, ws), lines in sorted(by_week.items(), key=lambda kv: (kv[0][1], kv[0][0].lower())):
            cid = ids.get(emp.strip().lower())
            if cid is None:
                wk_res.skipped += 1
                ln_res.skipped += len(lines)
                not_linked[emp] += len(lines)
                continue
            if cid not in contact_ids:
                wk_res.skipped += 1
                ln_res.skipped += len(lines)
                not_linked[f"{emp} (contact {cid} is not in T_Contacts)"] += len(lines)
                continue
            wk_date = date.fromisoformat(ws)
            key = f"{cid}_{wk_date.strftime('%y')}_{weeks_mod.week_number(wk_date)}".lower()
            src_total = round(sum(float(x.get("total") or 0) for x in lines), 2)
            if key in have_weeks or key in planned:
                wk_res.existing += 1
                ln_res.existing += len(lines)
                if key in have_weeks and have_weeks[key] and abs(have_weeks[key] - src_total) > 0.05:
                    wk_res.conflicts += 1
                    wk_res.example(f"{emp}, week {ws}: Access has {have_weeks[key]:g} h, this file has {src_total:g} h (Access is kept)")
                    wk_res.differences.append((emp, ws, f"{have_weeks[key]:g} h", f"{src_total:g} h", "Access kept"))
                elif key not in have_weeks and key in planned and abs(planned[key][1] - src_total) > 0.05:
                    wk_res.conflicts += 1                    # two of the files being brought in disagree about a week that is not in Access yet
                    wk_res.example(f"{emp}, week {ws}: {planned[key][0]} has {planned[key][1]:g} h, this file has {src_total:g} h ({planned[key][0]} is used)")
                    wk_res.differences.append((emp, ws, f"{planned[key][1]:g} h ({planned[key][0]})", f"{src_total:g} h", f"{planned[key][0]} used"))
                continue
            bad = False
            for x in lines:
                if not job_ok(x["job"]):
                    if create_missing:
                        to_create_jobs.add(x["job"])
                    else:
                        missing_jobs[x["job"]] += 1
                        bad = True
                if not item_ok(x["service_item"]):
                    missing_items[x["service_item"]] += 1
                    bad = True
            if bad:
                wk_res.skipped += 1
                ln_res.skipped += len(lines)
                continue
            if apply:
                merged: dict = {}                       # Access allows one line per job and service item in a week: repeats are added together
                for x in lines:
                    m = merged.setdefault((x["job"].strip().lower(), x["service_item"].strip().lower()),
                                          {"job": x["job"], "service_item": x["service_item"], "notes": "", "status": x.get("status") or "",
                                           **{d: 0 for d in DAYS}})
                    for d in DAYS:
                        m[d] += x.get(d) or 0
                    n = (x.get("notes") or "").strip()
                    if n and n not in m["notes"]:
                        m["notes"] = (m["notes"] + "; " + n) if m["notes"] else n
                payload = {"employee": emp, "employee_contact_id": cid, "week_start": ws, "actor": ACTOR, "entries": list(merged.values())}
                res = sync_writer.write_timesheet_transaction(payload, shared_conn=wconn)
                if not res.get("success"):
                    wk_res.skipped += 1
                    ln_res.skipped += len(lines)
                    wk_res.example(f"{emp}, week {ws} not written: " + "; ".join(str(d) for d in (res.get("details") or [res.get("reason"), res.get("error")])[:2]))
                    continue
            planned[key] = (label, src_total)
            wk_res.copied += 1
            ln_res.copied += len(lines)
        for who, n in not_linked.most_common(8):
            wk_res.example(f"not copied: {who} is not linked to a person in Access ({n} lines)")
        if missing_jobs:
            total = sum(missing_jobs.values())
            wk_res.example(f"not copied: {len(missing_jobs)} job(s) are not in Access ({total} lines): " + ", ".join(f"{j} ({n})" for j, n in missing_jobs.most_common(12))
                           + ("  -> run again with --create-missing-jobs to add them" if missing_jobs else ""))
        if missing_items:
            wk_res.example("not copied: service item(s) not in Access: " + ", ".join(f"{i} ({n})" for i, n in missing_items.most_common(8)))
        if to_create_jobs:
            wk_res.note = f"{len(to_create_jobs)} job(s) {'were' if apply else 'would be'} added to T_Contacts as Job-Location: " + ", ".join(sorted(to_create_jobs)[:12])

        # ── clock punches ──
        have_days: set = set()
        for tbl, col in (("T_TimeSheetClocking", "Dt_Date"), ("T_EmployeeClocking", "Clock_Date")):
            try:
                for e, d in cur.execute(f"SELECT Employee_ID, {col} FROM {tbl}").fetchall():
                    if e is not None and d is not None:
                        have_days.add((int(e), _ymd(d)))
            except pyodbc.Error:
                pass
        ck_res.read = len(clocks)
        gone: Counter = Counter()
        for ev in clocks:
            cid = ids.get(str(ev["employee"]).strip().lower())
            day = str(ev["work_date"])[:10]
            if cid is None or cid not in contact_ids:
                ck_res.skipped += 1
                gone[ev["employee"]] += 1
                continue
            if (cid, day) in have_days or (cid, day) in planned:
                ck_res.existing += 1
                continue
            if apply:
                res = sync_writer.write_clock_transaction({
                    "employee": ev["employee"], "employee_contact_id": cid, "work_date": day, "clock_in": ev.get("clock_in"),
                    "clock_out": ev.get("clock_out"), "no_lunch": bool(ev.get("no_lunch")), "duration": ev.get("duration"), "actor": ACTOR},
                    shared_conn=wconn)
                if not res.get("success"):
                    ck_res.skipped += 1
                    ck_res.example(f"{ev['employee']} {day} not written: " + "; ".join(str(d) for d in (res.get("details") or [res.get("reason")])[:2]))
                    continue
            planned[(cid, day)] = (label, 0.0)
            ck_res.copied += 1
        for who, n in gone.most_common(6):
            ck_res.example(f"not copied: {who} is not linked to a person in Access ({n} punches)")
    finally:
        rconn.close()
        if wconn is not None:
            wconn.close()
    return [wk_res, ln_res, ck_res]
