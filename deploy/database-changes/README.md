# Database changes

Brings the client's `DBMS_be.accdb` up to what the Hub needs. **Read this first.**

| File | What it is |
|---|---|
| `upgrade_database.bat` | Double-click launcher: asks for the database path, then Preview or Apply |
| `upgrade_database.py` | The upgrade itself (what the launcher runs) |
| `CLIENT_DATABASE_CHANGES.md` | Plain list of every change, for the client to read |
| `manual_changes.sql` | The same changes as SQL, only if the script cannot be run |
| `reports/` | A report is saved here after every run |

## How to run

1. Close Access on every PC and stop the Hub.
2. Double-click `upgrade_database.bat`, enter the path to `DBMS_be.accdb`.
3. Choose **1 (Preview)** first. It changes nothing and lists what would change.
4. Choose **2 (Apply)**.

Or from a command prompt:

```
python upgrade_database.py --db "Z:\Database\DBMS_be.accdb"            (preview)
python upgrade_database.py --db "Z:\Database\DBMS_be.accdb" --apply    (apply)
```

Optional: add `--timesheet-db "<Hub>\Timesheet\timesheet.db"` to also re-point
timesheet workers at their real Employee contact (a worker must never map to a
customer or job site).

## Safety

- Preview by default; nothing changes without `--apply`.
- Refuses to apply while the database is open by anyone.
- A timestamped backup (`DBMS_be.backup-<date>.accdb`) is taken **before** any change and kept.
- If any step fails, the database is restored from the backup automatically.
- After applying, every step is re-checked; success is only reported if nothing is left to do.
- Safe to re-run: steps already done are skipped.
- Rows carrying Notes are never deleted; partly-filled rows are listed for a person to review.

## What it changes

1. `T_AppUsers` - PIN columns; `Access` widened to 20 characters
2. Timesheet columns - hours become fractional; `Status` / `Paid_Hours` added
3. `T_TimeSheetList` - missing keys rebuilt, empty rows and duplicates removed, unique index
4. `T_Contacts` - Employee records for workers that have none (Chris, Douglas, Jesse, Jordon)
5. `T_HubSchema` - records the version applied

Users and PINs are **not** touched: create them from the Hub's admin screen.

## Exit codes

`0` ok / already up to date - `1` failed, backup restored - `2` could not start - `3` preview found changes pending

## Requirements

Python 3 with `pyodbc`, and the Microsoft Access Database Engine (the same
driver the Hub uses). The database file needs about 1.5x its size free next to it, for the backup.
