"""
Migration 003 - link timesheet employees to T_Contacts.

Why
---
Three separate directories describe the same person:

  * Timesheet/timesheet.db employees  - workbook nicknames ("Les", "Frank T.")
  * T_AppUsers  (Access)              - logins for the mobile app
  * T_Contacts  (Access)              - who hours are actually filed against,
                                        via T_TimeSheetList/Details.Employee_ID

Nothing joined them, so the sync resolved employees by display name and failed
for all 8 real employees: their timesheet weeks would have parked in
needs_review with "employee 'Les' not found in T_Contacts".

Why this is not automatic
-------------------------
Matching on the workbook's initials looks convincing and is dangerous:

    FT  Frank T. -> 8     Frank C Trevino     correct, unambiguous
    LG  Les      -> 2047  Leslie T Gibbs      correct, but 2 other L.G. exist
    CL  Chris    -> 3745  Chad Lupton         CONFIDENTLY WRONG
    JD  James    -> Joe Dolan | Jessica Doporcyk | Jon Driscoll | ...

A wrong match puts one person's hours on another person's payroll, silently.
So this proposes candidates and an owner confirms them; it never guesses.

Usage
-----
    # 1. see what it proposes (writes nothing)
    python migrations/003_map_timesheet_employees.py

    # 2. write a mapping file to edit by hand
    python migrations/003_map_timesheet_employees.py --write-proposal mapping.json

    # 3. apply a reviewed file
    python migrations/003_map_timesheet_employees.py --apply mapping.json

`--apply` verifies every contact id exists in T_Contacts before writing, and
prints the name it is about to attach so a mistake is visible at the moment it
is made rather than in a payroll report a month later.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pyodbc  # noqa: E402

import config  # noqa: E402

TIMESHEET_DB = Path(__file__).resolve().parent.parent.parent / "Timesheet" / "timesheet.db"

# Nicknames the workbook used that will never equal a legal first name.
# Only used to RANK candidates, never to pick one.
NICKNAMES = {
    "les": "leslie", "frank": "frank", "greg": "gregory", "jim": "james",
    "jd": "james", "chris": "christopher", "joe": "joseph", "jon": "jonathan",
    "dave": "david", "mike": "michael", "bob": "robert", "bill": "william",
    "tom": "thomas", "dan": "daniel", "matt": "matthew", "nick": "nicholas",
}


def _norm(s) -> str:
    return " ".join(str(s or "").split()).lower()


def score(emp_id: str, nickname: str, first: str, middle: str, last: str,
          has_history: bool = False) -> tuple[int, list[str]]:
    """Higher is better. Reasons are shown so a human can judge the match."""
    pts, why = 0, []
    nick = _norm(nickname).rstrip(".")
    first_n, last_n = _norm(first), _norm(last)
    initials = ((first[:1] or "") + (last[:1] or "")).upper()

    if emp_id and initials == emp_id.upper():
        pts += 3
        why.append(f"initials={initials}")

    head = nick.split()[0] if nick else ""
    if head and head == first_n:
        pts += 4
        why.append("first name matches")
    elif head and NICKNAMES.get(head) == first_n:
        pts += 4
        why.append(f"'{head}' is short for {first}")
    elif head and first_n.startswith(head):
        pts += 2
        why.append(f"{first} starts with '{head}'")

    # "Frank T." — trailing initial should agree with the surname.
    parts = nick.replace(".", " ").split()
    if len(parts) > 1 and len(parts[-1]) == 1 and last_n.startswith(parts[-1]):
        pts += 3
        why.append(f"surname starts with '{parts[-1].upper()}'")

    # Timesheet history is a TIEBREAKER, never evidence on its own. Awarding it
    # unconditionally made every contact who ever filed an hour a candidate for
    # every nickname — "Chris" then proposed "Frank C Trevino" purely because
    # Frank has history. It only counts once the name or initials already
    # agree, where it is decisive: it is what separates "James M Dick" (2044,
    # has history) from "James Dyer" (1974, never filed an hour).
    if pts == 0:
        return 0, []
    if has_history:
        pts += 6
        why.append("already has timesheet history in Access")

    return pts, why


def load_contacts(cur) -> list[tuple]:
    return [
        (r[0], (r[1] or "").strip(), (r[2] or "").strip(), (r[3] or "").strip())
        for r in cur.execute(
            "SELECT ID, [First Name], [Middle Name], [Last Name] FROM T_Contacts"
        )
    ]


def full_name(first, middle, last) -> str:
    return " ".join(p for p in (first, middle, last) if p)


def contacts_with_timesheet_history(cur) -> set[int]:
    """Contact ids that already appear as Employee_ID in T_TimeSheetList."""
    return {
        int(r[0])
        for r in cur.execute(
            "SELECT DISTINCT Employee_ID FROM T_TimeSheetList WHERE Employee_ID IS NOT NULL"
        )
        if r[0]
    }


def propose(cur, employees) -> dict:
    contacts = load_contacts(cur)
    history = contacts_with_timesheet_history(cur)
    out = {}
    for emp_id, name, contact_id in employees:
        ranked = []
        for cid, f, m, l in contacts:
            pts, why = score(emp_id, name, f, m, l, has_history=cid in history)
            if pts > 0:
                ranked.append((pts, cid, full_name(f, m, l), why))
        ranked.sort(key=lambda r: -r[0])
        out[emp_id] = {
            "nickname": name,
            "current_contact_id": contact_id,
            "candidates": [
                {"contact_id": cid, "name": nm, "score": pts, "why": why}
                for pts, cid, nm, why in ranked[:4]
            ],
        }
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-proposal", metavar="FILE")
    ap.add_argument("--apply", metavar="FILE")
    ap.add_argument("--timesheet-db", default=str(TIMESHEET_DB))
    args = ap.parse_args()

    if not config.ACCESS_DB_PATH or not Path(config.ACCESS_DB_PATH).exists():
        print(f"Access database not found: {config.ACCESS_DB_PATH}")
        return 2

    tconn = sqlite3.connect(args.timesheet_db)
    tconn.row_factory = sqlite3.Row
    cols = {r["name"] for r in tconn.execute("PRAGMA table_info(employees)")}
    if "contact_id" not in cols:
        print("employees.contact_id is missing — start the Hub once so init_db() adds it.")
        return 2

    employees = [
        (r["emp_id"], r["name"], r["contact_id"])
        for r in tconn.execute(
            "SELECT emp_id, name, contact_id FROM employees WHERE active = 1 ORDER BY emp_id"
        )
    ]

    conn = pyodbc.connect(
        f"DRIVER={{{config.ACCESS_ODBC_DRIVER}}};DBQ={config.ACCESS_DB_PATH};", autocommit=True
    )
    cur = conn.cursor()

    # ---- apply a reviewed mapping ------------------------------------
    if args.apply:
        mapping = json.loads(Path(args.apply).read_text(encoding="utf-8"))
        by_id = {c[0]: c for c in load_contacts(cur)}
        changes, problems = [], []
        for emp_id, entry in mapping.items():
            cid = entry.get("contact_id") if isinstance(entry, dict) else entry
            if cid in (None, "", 0):
                problems.append(f"{emp_id}: no contact_id chosen — left unmapped")
                continue
            if int(cid) not in by_id:
                problems.append(f"{emp_id}: contact_id {cid} does not exist in T_Contacts")
                continue
            _, f, m, l = by_id[int(cid)]
            changes.append((emp_id, int(cid), full_name(f, m, l)))

        for emp_id, cid, nm in changes:
            print(f"  {emp_id} -> {cid}  {nm}")
        for p in problems:
            print(f"  [SKIP] {p}")
        if problems and not changes:
            return 1
        with tconn:
            for emp_id, cid, _ in changes:
                tconn.execute(
                    "UPDATE employees SET contact_id = ? WHERE emp_id = ?", (cid, emp_id)
                )
        print(f"\nMapped {len(changes)} employee(s); {len(problems)} left unmapped.")
        return 0

    # ---- propose ------------------------------------------------------
    proposal = propose(cur, employees)
    mapped = sum(1 for e in employees if e[2])
    print(f"{len(employees)} active timesheet employees, {mapped} already mapped.\n")
    for emp_id, info in proposal.items():
        head = f"{emp_id}  {info['nickname']}"
        if info["current_contact_id"]:
            print(f"{head:<18} already -> {info['current_contact_id']}")
            continue
        if not info["candidates"]:
            print(f"{head:<18} NO CANDIDATE — choose by hand")
            continue
        best = info["candidates"][0]
        rest = info["candidates"][1:]
        confident = best["score"] >= 10 and (not rest or best["score"] - rest[0]["score"] >= 3)
        print(f"{head:<18} {'likely' if confident else 'AMBIGUOUS'}: "
              f"{best['contact_id']} {best['name']}  ({', '.join(best['why'])})")
        for c in rest:
            print(f"{'':<18}    or: {c['contact_id']} {c['name']}  ({', '.join(c['why'])})")

    if args.write_proposal:
        skeleton = {
            emp_id: {
                "nickname": info["nickname"],
                "contact_id": (info["candidates"][0]["contact_id"]
                               if len(info["candidates"]) == 1 else None),
                "choices": [f"{c['contact_id']} = {c['name']}" for c in info["candidates"]],
            }
            for emp_id, info in proposal.items()
            if not info["current_contact_id"]
        }
        Path(args.write_proposal).write_text(
            json.dumps(skeleton, indent=2), encoding="utf-8"
        )
        print(f"\nWrote {args.write_proposal}. Fill in each contact_id, then re-run with "
              f"--apply {args.write_proposal}.")
        print("Only unambiguous single-candidate rows are pre-filled; everything else is null "
              "on purpose.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
