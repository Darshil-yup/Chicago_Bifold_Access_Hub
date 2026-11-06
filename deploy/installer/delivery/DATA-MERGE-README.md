# Data Merge: bring the data entered in a test copy into the main database

Use this when a test copy of the database (for example the one used for the pilot) holds data that must also be in the main database,
`DBMS_be.accdb`: timesheet weeks, clock punches, time off, new quotes, new people or jobs.
It copies **only what the main database does not have yet**, tells you exactly how many rows went from which file into which table, and
never overwrites or deletes anything.

## Do it on a copy of the main database first

Every step below says "main database". For the **first run, point it at a copy** of the main database, read the report, and check the
copy. Only when that is clean, run it again on the real one. A backup is made either way, but a trial costs nothing.

## The three folders

| Folder | What goes in it |
|---|---|
| `incoming\` | The files to copy **from**: the test copy of the database (`.accdb` / `.mdb`). For the timesheet history also put in the Excel workbook `CBF Timesheet.xlsm` and the Hub's `timesheet.db` (see below). Leave `mirror.db` and `pending_transactions.db` out; the tool recognises them and does not merge them. |
| `destination\` | `where-is-the-main-database.txt`: put the full path of the main database on a line of its own (for example `Z:\Database\DBMS_be.accdb`). Or put a copy of the main database in this folder instead. **No note at all:** add `--main "D:\Data Merge\main-copy.accdb"` to any command below. If the tool cannot find the path it says which folder and which files it looked at. (In Notepad, save as type *All files*, so it does not become `where.txt.txt`.) |
| `reports\` | Made by the program: a text report of every preview, every copy and every check. |

## How to run it

0. **Upgrade the main database first** (`Upgrade-Database.exe`): the pilot copy has tables and columns an older main database lacks (time off, week sign-off, contact joining dates), and rows can only be copied into tables and columns that exist.
1. **Stop the Hub service** (Services > Chicago BiFold Access Hub > Stop) if it is using the main database, and **close Access on every PC**. The tool refuses to copy otherwise.
2. Put the test copy into `incoming\` and check the path in `destination\where-is-the-main-database.txt`. The first line of the report always
   starts with **MAIN DATABASE: <path>**: read it before anything else.
3. **Look at the main database first** (optional, changes nothing): `Merge-Databases.exe --check` lists orphaned timesheet lines, a week that appears twice,
   two punches for a person on a day, and rows pointing at a person, job or service item that is not there.
4. Double-click **`Merge-Databases.exe`** (or run it from a terminal). It shows a **preview**: for every table, rows read, rows that
   *would be copied*, rows *already there*, *conflicts* and rows *not copied* (with the reason). **Nothing has been changed yet.**
5. If it is what you expect, answer **y**, then type **YES**. It makes a backup next to the main database
   (`<name>.merge-backup-<date>.accdb`), copies, prints the same table with the real counts, then **checks the main database again** and tells you
   if the copy introduced any problem. Everything is saved in `reports\`.
6. Run it again: a second run copies nothing, because everything is already there.
7. Start the Hub again.

## How rows are recognised (why the numbers are trustworthy)

Two copies of one database that were each added to separately hand out the **same new ID numbers to different rows**. So the tool does not trust IDs for work records:

| Kind of row | Same row when |
|---|---|
| a timesheet week | same person and same week (`EmpID_YY_WK`) |
| a clock punch | same person and same day (the client's old punch table: also the same times) |
| a day of time off / a leave balance | same person, day and type / same person and year |
| a quote | same quote number |
| everything else | same ID |

* A **new** row is copied. If its ID is free in the main database it keeps it; if the ID is already used for something else it gets a fresh one.
* A **week** is copied **whole** (header and lines) when the main database does not have it. A week the main database already has is **left exactly as it is**:
  its lines are compared with the copy's, and any difference is reported ("week ... has different lines in the main database; the main database's lines are kept").
* A new person or job added in the test copy is copied **before** the hours that point at it.

## Bringing the timesheet history (the Excel workbook) into Access

The old workbook holds every timesheet line and clock punch the shop recorded, but only the clock punches were ever copied into Access. To bring the lines in:

1. Put **`CBF Timesheet.xlsm`** (the workbook) in `incoming\`.
2. Put the Hub's **`timesheet.db`** in `incoming\` too (from `C:\ProgramData\Chicago BiFold Access Hub\`; copy it while the Hub is stopped). The workbook calls people by nickname (Chris, Emanuel ...); `timesheet.db` holds the link of each one to their contact in Access, which is how the tool knows who is who.
3. Run the preview. For each file it says how many **weeks**, **lines** and **clock punches** are new, how many are already in Access, and why anything cannot be copied:
   * *"X is not linked to a person in Access"* → link that worker to their contact (dashboard > Users > Timesheet workers) and run again.
   * *"N job(s) are not in Access"* → old, finished jobs that are no longer in the job list. Run with **`--create-missing-jobs`** to add them to `T_Contacts` (type Job-Location, created by "AccessHub-AutoProvision") so those weeks can be written. Without it those weeks are skipped, whole.
   * *Another way to link a name:* put a file **`employee-map.csv`** in `incoming\`, one line per person, `name,contact_id` (for example `Frank,8`). It beats the links in `timesheet.db`.
4. A week Access already has is **never changed**. If its hours differ from the file's, it is listed in `reports\merge-differences-<date>.csv` so a person can decide; open it in Excel.
5. Apply. The history is written like any week entered in the Hub, and `CreatedBy` says "Excel history import".

## What it will not copy, on purpose

* **Hub settings and logs**: email settings, mailboxes, the email outbox, follow-up schedules, access levels, Hub settings, the schema marker.
  A test copy's queued test emails must not become the main database's queued emails. They are listed under "Left alone on purpose". (`--include-config` copies them; normally you do not want that.)
* **A row that points at something missing**: a line for a job, person or service item that is in neither database. Listed with the number.
* **A line with no week**, and **a week with no key** (the old half-filled rows): listed.
* **A row the main database refuses** because it would repeat something it already has (a duplicate): skipped and counted; the rest of that table still goes in.
* **Attachment and multi-value fields** (for example `ProfilePicture`, `Documents`, `ProductType`, `Tax Status`): Access cannot fill these by a program. The row is copied without them and the report names the columns.
* **Conflicts**: the same identity with different values. The main database keeps its row; the clash is listed so a person decides.

## Undoing a run

Stop the Hub, close Access, and copy the `.merge-backup-<date>` file over the main database. If a run stops with an unexpected error the tool puts the backup back by itself.

## Command line (for the developer)

```
Merge-Databases.exe --folder "D:\Data Merge" --check              (look at the main database only)
Merge-Databases.exe --folder "D:\Data Merge"                      (preview)
Merge-Databases.exe --folder "D:\Data Merge" --apply --yes
Merge-Databases.exe --clean                                      (preview: repeated blank rows of T_ProjectManagement)
Merge-Databases.exe --clean --apply --yes                          (remove them; backup first)
Merge-Databases.exe --only T_Contacts,T_TimeSheetList,T_TimeSheetDetails
Merge-Databases.exe --skip T_Inquiry
Merge-Databases.exe --include-config                              (also Hub settings and logs: normally NOT wanted)
Merge-Databases.exe --force                                       (copy even though the Hub service is running on this database)
```

Without `--apply` it only previews.
