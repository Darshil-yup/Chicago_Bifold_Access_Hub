# Chicago BiFold Access Hub — start here

**You only need one thing: `AccessHub-Setup-{{VERSION}}.exe`.**
Double-click it and follow the screens. It installs everything — the Hub, the
Access database driver (only if this PC does not already have it), the Windows
service and the firewall rule — and starts the Hub. There is nothing else to
download, no terminal, and nothing to install by hand.

| In this folder | What it is | When you need it |
|---|---|---|
| `AccessHub-Setup-{{VERSION}}.exe` | The installer. | Always — run this on the Hub PC. |
| `MOVE-TO-MAIN-DATABASE.md` | **The plan for switching to your main database**: before, install, upgrade, link the new tables, first checks, what to switch on, and how to go back. | **Read this first.** |
| `Access-Database-Changes-Day1-to-Latest.pdf` | 4 pages: every change made to the Access database since day 1 (tables added with their columns, columns added, rows added). | Read it so you know exactly what changes. |
| `Data Merge\` | `Merge-Databases.exe`: copies the rows the main database is missing out of test databases (Access or `.db` files), shows how many went from which file into which table, and never overwrites. | Use it when a test copy holds data that must also be in the main database. Read its `README.md` first. |
| `INSTALL-GUIDE.md` | Step-by-step guide with what to expect on each screen. | Read before installing (5 minutes). |
| `GO-LIVE-CHECKLIST.md` | Ordered checklist for switching on the quote follow-up emails and the new timesheet and clock features safely (test mode first). | Before turning on customer emails. |
| `Database Changes\` | The one-time upgrade for your `DBMS_be.accdb` (every change since day 1), the script that shows the new tables in the Access front-end, and the change lists. | Setup offers the upgrade by itself. Use this folder to upgrade *before* installing, or to link the new tables (`link_timeoff_tables.ps1`). |
| `Database Backend\DBMS_be.accdb` | A Hub-ready copy of the database (already upgraded). | Only for a test PC or a clean start — **not** to replace your live database. See the note in that folder. |
| `SHA256SUMS.txt` | Fingerprints of every file, to prove nothing was damaged in transit. | Optional. |

## The install in one minute

1. On the always-on Hub PC, double-click **`AccessHub-Setup-{{VERSION}}.exe`** → **Yes**.
2. **Next** through the *System readiness check* (every line should say `[ OK ]`).
3. In **First-time setup**, pick your `DBMS_be.accdb`, choose a dashboard password, and press **Save and continue**.
4. If asked to upgrade the database, close Access on every PC and click **Yes** (a backup is made first).
5. The Hub starts and the dashboard opens. Done.

Then show the new tables in the Access front-end (`Database Changes\link_timeoff_tables.ps1`) and follow the checks in `MOVE-TO-MAIN-DATABASE.md`.

If anything is not right, `INSTALL-GUIDE.md` has a short table of symptoms and fixes, and `MOVE-TO-MAIN-DATABASE.md` explains how to go back.
