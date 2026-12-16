# Database changes

Brings the client's `DBMS_be.accdb` up to what the Hub needs. **Read this first.**

| File | What it is |
|---|---|
| `upgrade_database.bat` | Double-click launcher: asks for the database path, then Preview or Apply |
| `upgrade_database.py` | The upgrade itself (what the launcher runs) |
| `CLIENT_DATABASE_CHANGES.md` | Plain list of every change, for the client to read |
| `link_timeoff_tables.ps1` | Links the new time-off tables into the Access front-end (`DBMS.accdb`) so they appear in its navigation pane (all the new time-off, email, settings and follow-up tables) |
| `manual_changes.sql` | The same changes as SQL, only if the script cannot be run |
| `reports/` | A report is saved here after every run |

## How to run

**Automatic:** `AccessHub-Manager.exe` > **Update now** runs this same upgrade while the Hub is stopped (it previews first, makes a backup only when something is missing, and rolls the whole update back if the database cannot be upgraded). The steps below are for running it by hand.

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
5. Time off - `T_Timeoff_logs` (+ `T_Timeoff_AbsenceType`, `T_Timeoff_Type`), `Joining Date` and
   `Probation Days` on `T_Contacts`, and the PTO Tracker history imported once
6. Contact documents - `T_ContactDocAttachments` (files attached to a contact; the files themselves sit in the
   folder `T_Directory` names for "Contact Doc Attachements")
7. `T_HubSchema` - records the version applied

Users and PINs are **not** touched: create them from the Hub's admin screen.

## Exit codes

`0` ok / already up to date - `1` failed, backup restored - `2` could not start - `3` preview found changes pending

## Requirements

Python 3 with `pyodbc`, and the Microsoft Access Database Engine (the same
driver the Hub uses). The database file needs about 1.5x its size free next to it, for the backup.

## After the upgrade: show the new tables in the front-end

The upgrade changes the **back-end** (`DBMS_be.accdb`). The front-end (`DBMS.accdb`) only shows tables it
has *linked*, so `T_Timeoff_logs`, `T_Timeoff_AbsenceType`, `T_Timeoff_Type` and `T_Timeoff_ApprovalStatus` do not appear there by
themselves (new columns on an already-linked table, such as `Joining Date`, do).

Close Access on every PC, then either run (PowerShell):

    .\link_timeoff_tables.ps1 -FrontEnd "Z:\Database\DBMS.accdb" -Preview     (look first)
    .\link_timeoff_tables.ps1 -FrontEnd "Z:\Database\DBMS.accdb"             (link them)

or do it by hand in Access: **External Data > New Data Source > From Database > Access**, browse to the
back-end, choose **Link to the data source**, tick every new table (`T_Timeoff_...`, `T_Email_...`, `T_Hub_Settings`, `T_Followup_...`), OK.
If every PC has its own copy of the front-end, repeat for each copy.
