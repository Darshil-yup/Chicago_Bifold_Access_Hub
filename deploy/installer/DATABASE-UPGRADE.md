# Upgrading the Access database for the Hub

The Hub needs a few small additions to `DBMS_be.accdb` (PIN storage for the
worker app, fractional timesheet hours, a clean timesheet list). **Setup offers
this upgrade automatically** the first time you point it at a database that has
not been upgraded yet — you only have to click **Yes**.

If you chose **No** at that point, or the database was open on another PC, run it
later:

**Start menu → Chicago BiFold Access Hub → Upgrade Access database**

1. Close Access on every PC.
2. Press **Enter** to accept the database the Hub is already using (or type another path).
3. Choose **1 (Preview)** first — it changes nothing and lists what would change.
4. Run it again and choose **2 (Apply)**.

## What makes it safe

- Preview by default; nothing changes without choosing Apply.
- Refuses to run while the database is open on any PC.
- A backup (`DBMS_be.backup-<date>.accdb`) is saved **next to the database** before any change, and kept.
- If any step fails, the database is restored from that backup automatically.
- After applying, every step is re-checked; success is reported only if nothing is left to do.
- Safe to run again: steps already done are skipped.
- Rows that carry Notes are never deleted; partly-filled rows are listed for a person to review.
- The Hub is stopped while the file is changed and started again afterwards.

The backup needs about 1.5× the database's size free next to it.

## What it changes

See `CLIENT_DATABASE_CHANGES.md` in this folder for the plain list, or
`manual_changes.sql` if the tool cannot be run and a person must apply the changes in Access.

A report is saved after every run in
`C:\ProgramData\Chicago BiFold Access Hub\db-upgrade-reports\`.
