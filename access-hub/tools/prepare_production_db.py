r"""
Turn the client's Access backend into a Hub-ready PRODUCTION database.

The client sends DBMS_be.accdb as they last saved it. It has their newest
business data but none of what the Hub added: PIN columns on T_AppUsers, the
fractional-hours timesheet columns, a keyed T_TimeSheetList, and a worker ->
Access contact mapping that is valid against THAT file. This builds the
production copy without touching the client's original:

    python tools/prepare_production_db.py ^
        --source "D:\project\CHICAGO BIFOLD WEB\DBMS_be.accdb" ^
        --reference "Z:\Database\DBMS_be.accdb" ^
        --out "D:\project\CHICAGO BIFOLD WEB\production"

Writes into --out:
    DBMS_be.accdb        the prepared production database
    timesheet.db         a copy of Timesheet/timesheet.db re-mapped to it, with
                         the Access cutover date recorded
    PREPARE_REPORT.txt   everything that was changed, and anything to look at

What it does
------------
 1. Copies the client file (never modifies it).
 2. migrations 001 + 002: hours columns become DOUBLE, Status/Paid_Hours added,
    T_TimeSheetList keys repaired and made UNIQUE.
 3. T_AppUsers: adds PinHash/PinSetAt/IsDisabled/MustChangePin, widens Access to
    20 characters, and restores the app users and their PINs from --reference
    (the client's file predates them).
 4. Worker mapping: every timesheet worker must map to a T_Contacts row of type
    'Employee'. The Hub-created contact ids in the development database collide
    with real client contacts (id 3754 is a customer's job site in the client's
    file, not "Chris"), so any worker whose id is not an Employee is re-pointed
    at their real Employee contact, or a new one is created. Nothing is guessed:
    ambiguous names are reported, not mapped.
 5. Records the cutover date. From that date Access is the record for hours and
    punches, and the reconcile tool compares from there.

Idempotent on the output folder only when --force is given; it will not
overwrite an existing production file otherwise.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

HUB = Path(__file__).resolve().parent.parent
REPO = HUB.parent
sys.path.insert(0, str(HUB))
sys.path.insert(0, str(REPO))

import pyodbc  # noqa: E402

DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
APP_USER_COLUMNS = (
    ("PinHash", "TEXT(255)"),
    ("PinSetAt", "DATETIME"),
    ("IsDisabled", "BIT"),
    ("MustChangePin", "BIT"),
)

LOG: list[str] = []


def say(msg: str = "") -> None:
    print(msg)
    LOG.append(msg)


def connect(path: Path, readonly: bool = False):
    return pyodbc.connect(f"DRIVER={{{DRIVER}}};DBQ={path};{'ReadOnly=1;' if readonly else ''}",
                          autocommit=True)


def run_migration(script: str, db: Path) -> None:
    say(f"-- migration {script}")
    env = dict(os.environ, ACCESS_DB_PATH=str(db))
    r = subprocess.run([sys.executable, str(HUB / "migrations" / script), "--db", str(db), "--apply"],
                       capture_output=True, text=True, env=env, cwd=str(HUB))
    for line in (r.stdout or "").splitlines():
        if line.strip():
            say("   " + line)
    if r.returncode != 0:
        say(r.stderr[-800:])
        raise SystemExit(f"migration {script} failed (exit {r.returncode})")


def columns(conn, table: str) -> dict[str, str]:
    cur = conn.cursor()
    cur.execute(f"SELECT * FROM [{table}] WHERE 1=0")
    return {d[0]: d[1].__name__ for d in cur.description}


def step_app_users(conn, ref_path: Path | None) -> None:
    say("\n== T_AppUsers ==")
    cols = columns(conn, "T_AppUsers")
    cur = conn.cursor()
    for col, ddl in APP_USER_COLUMNS:
        if col not in cols:
            cur.execute(f"ALTER TABLE T_AppUsers ADD COLUMN [{col}] {ddl}")
            say(f"   added column {col} {ddl}")
    width = [c for c in cur.columns(table="T_AppUsers") if c.column_name == "Access"][0].column_size
    if width < 20:
        cur.execute("ALTER TABLE T_AppUsers ALTER COLUMN [Access] TEXT(20)")
        say(f"   widened Access {width} -> 20 (role names such as Shop_Superviser do not fit in 10)")

    if not ref_path:
        say("   no --reference given: users and PINs NOT restored")
        return
    ref = connect(ref_path, readonly=True)
    try:
        rcur = ref.cursor()
        rcur.execute("SELECT UserID, UserName, [Password], [Access], PinHash, PinSetAt, IsDisabled, "
                     "MustChangePin FROM T_AppUsers ORDER BY UserID")
        ref_rows = rcur.fetchall()
    finally:
        ref.close()

    have = {r[0]: r[1] for r in cur.execute("SELECT UserID, UserName FROM T_AppUsers")}
    have_names = {v.lower() for v in have.values() if v}
    updated = inserted = 0
    for uid, name, pw, role, pin_hash, pin_at, disabled, must in ref_rows:
        if uid in have:
            if (have[uid] or "").lower() != (name or "").lower():
                say(f"   !! UserID {uid} is '{have[uid]}' in the client file but '{name}' in the "
                    f"reference - left alone, resolve by hand")
                continue
            cur.execute("UPDATE T_AppUsers SET [Access]=?, PinHash=?, PinSetAt=?, IsDisabled=?, "
                        "MustChangePin=? WHERE UserID=?", (role, pin_hash, pin_at, disabled, must, uid))
            updated += 1
        elif (name or "").lower() in have_names:
            say(f"   !! '{name}' exists under a different UserID - skipped")
        else:
            cur.execute("INSERT INTO T_AppUsers (UserID, UserName, [Password], [Access], PinHash, "
                        "PinSetAt, IsDisabled, MustChangePin) VALUES (?,?,?,?,?,?,?,?)",
                        (uid, name, pw, role, pin_hash, pin_at, disabled, must))
            inserted += 1
    say(f"   restored from reference: {updated} updated, {inserted} added "
        f"({sum(1 for r in ref_rows if r[4])} with a PIN hash)")


def step_worker_mapping(conn, ts_path: Path) -> None:
    say("\n== Worker -> Access contact mapping ==")
    t = sqlite3.connect(str(ts_path))
    t.row_factory = sqlite3.Row
    cur = conn.cursor()
    emp_rows = cur.execute(
        "SELECT ID, [First Name], [Last Name] FROM T_Contacts WHERE [Contact Type] = 'Employee'"
    ).fetchall()
    employees = {r[0]: (r[1] or "", r[2] or "") for r in emp_rows}

    def first_token(n: str) -> str:
        return n.split()[0].rstrip(".")

    changes = 0
    for w in t.execute("SELECT name, contact_id FROM employees ORDER BY name").fetchall():
        name, cid = w["name"], w["contact_id"]
        if name == "Preview Admin":
            continue
        if cid is None:
            say(f"   {name:12} unmapped (no contact id) - not touched")
            continue
        if cid in employees:
            first = employees[cid][0].lower()
            tok = first_token(name).lower()
            ok = first.startswith(tok) or tok.startswith(first)
            say(f"   {name:12} -> {cid} {employees[cid][0]} {employees[cid][1]}"
                + ("" if ok else "   !! name does not look like this contact - CHECK"))
            continue

        # The id points at something that is not an Employee (or does not exist).
        cur.execute("SELECT [Contact Type], Company FROM T_Contacts WHERE ID = ?", (cid,))
        bad = cur.fetchone()
        what = f"{bad[0]} '{bad[1]}'" if bad else "nothing"
        tok = first_token(name)
        initial = name.split()[1].rstrip(".").upper() if len(name.split()) > 1 else ""
        cands = [i for i, (f, l) in employees.items()
                 if f.lower() == tok.lower() and (not initial or l.upper().startswith(initial))]
        if len(cands) == 1:
            new = cands[0]
            say(f"   {name:12} {cid} was {what} -> re-pointed to existing Employee {new} "
                f"({employees[new][0]} {employees[new][1]})")
        elif len(cands) == 0:
            cur.execute("INSERT INTO T_Contacts ([Contact Type], Company, [First Name], Active) "
                        "VALUES (?,?,?,?)", ("Employee", "Chicago BiFold", tok, True))
            new = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])
            employees[new] = (tok, "")
            say(f"   {name:12} {cid} was {what} -> created Employee contact {new} "
                f"('{tok}', Chicago BiFold; fill in the legal name later)")
        else:
            say(f"   {name:12} {cid} was {what} -> !! {len(cands)} Employees match '{tok}': "
                f"{cands} - NOT mapped, choose one by hand")
            continue
        t.execute("UPDATE employees SET contact_id = ? WHERE name = ?", (new, name))
        changes += 1
    t.commit()
    t.close()
    say(f"   {changes} worker mapping(s) corrected")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, help="the client's DBMS_be.accdb")
    ap.add_argument("--reference", help="the Hub's current DB, for the app users and PINs")
    ap.add_argument("--out", required=True, help="output folder")
    ap.add_argument("--timesheet-db", default=str(REPO / "Timesheet" / "timesheet.db"))
    ap.add_argument("--cutover", default=date.today().isoformat(),
                    help="first day Access is the record for hours/punches (default: today)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    src, out = Path(a.source), Path(a.out)
    ref = Path(a.reference) if a.reference else None
    for p, label in ((src, "source"), (Path(a.timesheet_db), "timesheet db")) + (((ref, "reference"),) if ref else ()):
        if not p.exists():
            print(f"No such {label}: {p}")
            return 2
    out.mkdir(parents=True, exist_ok=True)
    dst, ts_dst = out / "DBMS_be.accdb", out / "timesheet.db"
    if (dst.exists() or ts_dst.exists()) and not a.force:
        print(f"{out} already holds a production database. Use --force to rebuild it.")
        return 2

    say(f"Prepare production database  {datetime.now():%Y-%m-%d %H:%M}")
    say(f"  source    {src}  (read only, never modified)")
    say(f"  reference {ref}")
    say(f"  output    {dst}")
    shutil.copy2(src, dst)
    shutil.copy2(a.timesheet_db, ts_dst)
    for sfx in ("-wal", "-shm"):
        try:
            os.remove(str(ts_dst) + sfx)
        except OSError:
            pass

    say("\n== Timesheet schema (migrations) ==")
    run_migration("001_timesheet_hours_double.py", dst)
    run_migration("002_timesheet_list_cleanup.py", dst)

    conn = connect(dst)
    try:
        step_app_users(conn, ref)
        step_worker_mapping(conn, ts_dst)
    finally:
        conn.close()

    t = sqlite3.connect(str(ts_dst))
    t.execute("INSERT INTO settings (key, value) VALUES ('access_cutover', ?) "
              "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (a.cutover,))
    t.commit()
    t.close()
    say(f"\nAccess cutover recorded: {a.cutover}")

    say("\nNext:")
    say(f"  1. Point the Hub at it:  ACCESS_DB_PATH={dst}  TIMESHEET_DB_PATH={ts_dst}")
    say("  2. Restart the Hub; punches and timesheet saves now land in Access.")
    say("  3. Verify any time:  python tools/reconcile_timesheets.py")
    (out / "PREPARE_REPORT.txt").write_text("\n".join(LOG), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
