"""
Turn the company's PTO Tracker workbook into pto_seed.json, which the Hub loads for the PTO page.

    python Timesheet/export_pto_seed.py "PTO Tracker V1.xlsx" [year]

Needs openpyxl (a developer-machine tool; the Hub itself only reads the JSON). The workbook's sheet
protection password is not needed to read it.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime
from pathlib import Path

import openpyxl


def _iso(v):
    return v.date().isoformat() if isinstance(v, datetime) else (v.isoformat() if isinstance(v, date) else None)


# Timesheet logins that cannot be matched to the workbook by first name (a spelling that differs).
ALIASES = {"Jordon": "Jordan Ferrel"}


def export(workbook: str, year: int = 2026) -> dict:
    wv = openpyxl.load_workbook(workbook, data_only=True)
    calc, log = wv[f"{year} PTO Calc"], wv[f"{year} Absence Log"]
    staff = []
    for r in range(3, calc.max_row + 1):
        name = calc.cell(r, 1).value
        if not name or str(name).strip().upper() in ("TOTAL HOURS",) or str(name).startswith("Brian was"):
            continue
        hired = calc.cell(r, 6).value or calc.cell(r, 7).value      # F: D&M Architectural, G: D&M Fabrications
        prior = calc.cell(r, 12).value                              # L: credit for previous work (years)
        staff.append({
            "name": str(name).strip(), "status": calc.cell(r, 2).value or "Active",
            "hire_date": _iso(hired), "prior_years": float(prior or 0),
            "carry_over": float(calc.cell(r, 25).value or 0),       # Y
            "hours_worked": float(calc.cell(r, 24).value or 0),     # X
        })
    absences, last = [], None
    for r in range(2, log.max_row + 1):
        name, approval, kind, day, hours, notes = (log.cell(r, c).value for c in (2, 3, 4, 5, 6, 7))
        if not name or not day:
            continue
        absences.append({"name": str(name).strip(), "approval": approval or "", "kind": kind or "",
                         "date": _iso(day), "hours": float(hours or 0), "notes": notes or ""})
        last = max(last, day) if last else day
    as_of = calc["X1"].value
    return {"year": year, "as_of": _iso(as_of), "absences_through": _iso(last) or _iso(as_of),
            "aliases": ALIASES, "staff": staff, "absences": absences}


if __name__ == "__main__":
    src = sys.argv[1]
    yr = int(sys.argv[2]) if len(sys.argv) > 2 else 2026
    data = export(src, yr)
    out = Path(__file__).resolve().parent / "pto_seed.json"
    out.write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"Wrote {out}: {len(data['staff'])} staff, {len(data['absences'])} absences, as of {data['as_of']}")
