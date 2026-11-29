# Database Backend — `DBMS_be.accdb`

This is a **Hub-ready copy** of your Access backend: your data as of the copy we
received, with the Hub's additions already applied (PIN storage, fractional
timesheet hours, a clean timesheet list, the four missing Employee records, and
the schema-version marker). It opens normally in Access.

## Do NOT replace your live database with this file

Your live `DBMS_be.accdb` has everything entered since this copy was made.
Overwriting it would lose that work.

To make **your live database** Hub-ready, keep it where it is and let Setup do it
(or **Start menu → Upgrade Access database**). That keeps all of your data and
makes a backup first.

## When this copy is useful

- **A test PC / rehearsal** — install the Hub against this file to try everything
  without touching live data.
- **A clean start** on a new PC, if you accept starting from this snapshot.
- **A known-good reference** if a live database ever needs to be compared.

## Using it

1. Copy it to a folder on the PC (or server) that will hold the database, e.g. `C:\Database\`.
2. Run Setup and, when asked for the database, choose this copy.
   Setup will report that it is already up to date.

Keep Access closed on other PCs while the Hub is being set up, and give the account
that runs the Hub **Modify** rights on the *folder* (Access creates a lock file there).
