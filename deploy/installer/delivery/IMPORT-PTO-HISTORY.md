# Import the old time-off history (2022-2025) into Access

The PTO Tracker workbook holds every time-off record back to 2022. Access (`T_Timeoff_logs`) only holds
this year's. This tool copies the **past** years from the workbook into Access, so the Hub shows them on the
dashboard's time-off History and on each person's page (the Hub reads Access every minute).

It never touches the current year (the database upgrade already loaded that), never duplicates a record
Access already has, and never guesses a name: people it cannot match are listed and skipped.

## What you need

- The workbook: `PTO Tracker V1.xlsx` (the file with the `2022 PTO Log` ... `2026 Absence Log` sheets).
- A PC with Python, `openpyxl` and `pyodbc`, and the Microsoft Access driver (the development PC has them).
- The database already upgraded (it has `T_Timeoff_logs` with `Request_ID` and `ApprovalStatus_ID`). If not,
  the tool says exactly which column is missing.

Run everything from the `access-hub` folder.

## 1. Look first (dry run, changes nothing)

```
python tools\import_pto_history.py --workbook "C:\path\PTO Tracker V1.xlsx" --access-db "Z:\Database\DBMS_be.accdb"
```

A dry run only reads the database, so it is safe on the live file. It writes `pto-history-preview.md` and
`pto-history-preview.csv` in the current folder. Read the markdown file: it lists, by year, employee and
type, what would be added, which rows are already in Access, and which names were not matched.

- **Names not matched** (for example `Frank Costello`, who is not an Employee contact): add the person as an
  Employee contact in Access and run again, or tell the tool who it is: `--map "Frank Costello=1234"` (the
  contact's ID).
- **Conflicts**: a day for which Access already holds a different record. Skipped; look at them by hand.
- **Rows over 8 hours in a day** are imported as the workbook says but listed so you can check them.

## 2. Write it

Do this when nobody is using Access and the Hub is idle (evening or weekend).

1. Close Access on every PC.
2. Copy `DBMS_be.accdb` somewhere safe yourself (the tool also makes a backup, but you want your own).
3. Run the same command with `--apply --allow-live`:

```
python tools\import_pto_history.py --workbook "C:\path\PTO Tracker V1.xlsx" --access-db "Z:\Database\DBMS_be.accdb" --apply --allow-live
```

`--allow-live` is needed because the tool refuses to write to drive `Z:`, a network share, or the file the
Hub is set up to use, unless you say so. With `--apply` it:

- saves a copy next to the database (`DBMS_be.backup-<date>-<time>.accdb`; it needs free space about the size
  of the database),
- adds all rows in **one transaction** (all or nothing) and checks the row counts before and after,
- prints how many rows were added.

Running it a second time adds nothing: rows already in Access are skipped.

Within a minute the Hub picks the rows up. History for a year shows on the dashboard (time-off History, filter
by year) and the workers' pages.

## How the workbook is read

| In the workbook | In Access |
|---|---|
| Employee | the Employee contact with that name (`T_Contacts`); `Emanuel H Ivy`, `Chris`, `Trevor Parks Jr` are handled |
| Abscent Type `Not Approved` | status **Declined** (these are unapproved absences, not time taken: they do not count against anyone's balance) |
| Abscent Type `Approved`, `Partial Day`, `Sick` (and every row on the 2022 sheet) | status **Approved** |
| PTO Type `PTO`, `Sick`, `Autho. Absence`, `Unpaid` | the same type |
| PTO Type `Holiday` (4 rows in 2025) | `Autho. Absence`, with `Holiday` kept in the notes |
| PTO Type empty and Abscent Type `Sick` | `Sick` |
| PTO Type empty otherwise | type left **empty** (as the 2026 import did). `--blank-type unpaid` files them as Unpaid instead |
| Date, Hours, Notes | the same |

"Past" means a day before 1 January of this year (`--before 2025-01-01` changes that). Each day becomes its
own request (own `Request_ID`, oldest first) so the dashboard History lists it. `--no-request-ids` leaves
the Request_ID empty, but then the History table does not show those rows.
`--skip-not-approved` leaves out the `Not Approved` rows altogether.

## Undo

Every row the tool adds has `ModifiedBy = Imported from PTO workbook`. To remove them all:

```
python tools\import_pto_history.py --access-db "Z:\Database\DBMS_be.accdb" --undo              (shows how many)
python tools\import_pto_history.py --access-db "Z:\Database\DBMS_be.accdb" --undo --apply --allow-live
```

Close Access first. A row a manager later edited in the Hub is no longer marked and stays. Or restore the
backup the tool saved next to the database.
