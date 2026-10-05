# Database Changes

The Hub needs a few small additions to your `DBMS_be.accdb` (PIN storage for the
worker app, fractional timesheet hours, a clean timesheet list). **Setup offers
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
| `CLIENT_DATABASE_CHANGES.md` | Plain list of every change, for you to read. |
| `manual_changes.sql` | The same changes as SQL, only if the tool cannot be run. |

A report of each run is saved in `C:\ProgramData\Chicago BiFold Access Hub\db-upgrade-reports\`.
If the Hub is already installed, the tool stops it while the file is changed and starts it again afterwards.
