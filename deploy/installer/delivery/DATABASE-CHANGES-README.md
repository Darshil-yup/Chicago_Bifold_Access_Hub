# Database Changes

The Hub needs additions to your `DBMS_be.accdb`: PIN storage for the worker app, fractional
timesheet hours, a clean timesheet list, time off (PTO), email and quote follow-up settings, the
weekly timesheet and access levels, and a few service items. **One run applies every change since
day 1** (about 150 on an early database; only what is missing on a newer one). **Setup offers
this automatically**, so you normally never open this folder. Use it if you want
to upgrade the database before installing, or you skipped it during setup.

## To upgrade

1. Close Access on every PC (and stop the Hub if it is already installed).
2. Double-click **`Upgrade-Database.exe`** → **Yes** on the Windows prompt.
3. Type or paste the full path to your `DBMS_be.accdb` (for example `C:\Database\DBMS_be.accdb`).
4. Choose **1 (Preview)** first — it changes nothing and lists what would change.
5. Run it again and choose **2 (Apply)**.

## What makes it safe

- Preview by default; nothing changes without choosing Apply.
- Refuses to run while the database is open on any PC.
- A backup (`DBMS_be.backup-<date>.accdb`) is saved **next to the database** before any change and kept.
- If any step fails, the database is restored from that backup automatically.
- After applying, every step is re-checked; success is reported only if nothing is left to do.
- Safe to run again: steps already done are skipped.
- Rows that carry Notes are never deleted; partly-filled rows are listed for a person to review.

The backup needs about 1.5× the database's size free next to it.

## Files here

| File | What it is |
|---|---|
| `Upgrade-Database.exe` | The upgrade tool. No Python or other software needed. |
| `link_timeoff_tables.ps1` | Run once **after** the upgrade, with Access closed: shows the new tables in the Access front-end (`DBMS.accdb`). Preview first with `-Preview`. See `MOVE-TO-MAIN-DATABASE.md`. |
| `ACCESS-DATABASE-CHANGES-LIST.md` | Every table and column the upgrade adds, why, and how to check it worked. |
| `CLIENT_DATABASE_CHANGES.md` | Plain list of every change, for you to read. |
| `manual_changes.sql` | The same changes as SQL, only if the tool cannot be run. |

The 4-page PDF `Access-Database-Changes-Day1-to-Latest.pdf` (in the folder above this one) summarises all of it.

A report of each run is saved in `C:\ProgramData\Chicago BiFold Access Hub\db-upgrade-reports\`.
If the Hub is already installed, the tool stops it while the file is changed and starts it again afterwards.
