# Moving to the main database: step by step

This is the plan for switching the Hub, the worker app and the timesheet over to your **real (main) database**, `DBMS_be.accdb`.
It takes about 45 minutes. Do it at a quiet time (end of the day or a weekend) with Darshil on the phone or on site.

**The main database is yours.** Nothing in this folder replaces it. The upgrade only *adds* what the Hub needs (new tables, a few columns, a few
list entries); it renames and deletes nothing in your existing data, and it makes a backup first. Every change since day 1 is listed in
`Access-Database-Changes-Day1-to-Latest.pdf` (4 pages: new tables with their columns, columns added to old tables, rows added).

---

## 1. Before you start (10 minutes)

| ☐ | What |
|---|---|
| ☐ | Pick the **Hub PC**: one always-on Windows 10/11 PC that can open the database (for example `Z:\Database\DBMS_be.accdb` or `\\server\Database\DBMS_be.accdb`). |
| ☐ | Tell everyone to **close Access** (the front-end `DBMS.accdb` too) and to stop using the worker app until you say so. Check nobody still has `DBMS_be.accdb` open. |
| ☐ | **Make your own copy** of `DBMS_be.accdb` into a safe folder (copy and paste, then rename it `DBMS_be - before Hub.accdb`). The tool also makes its own backup; this one is yours. |
| ☐ | Make sure the drive has free space of about **1.5 times the size** of the database (for the tool's backup). |
| ☐ | Have ready: the path to `DBMS_be.accdb`, a **dashboard password** you choose, and (only if the database is on a network share) a Windows login that can read and write that share. |
| ☐ | If you use the Hub PC for the first time: **reserve its address** in the router (DHCP reservation) so phones always find it. |

## 2. Install the Hub (15 minutes)

1. On the Hub PC double-click **`AccessHub-Setup-<version>.exe`** and click **Yes**. Follow `INSTALL-GUIDE.md` (every readiness line must say `[ OK ]`).
2. In **First-time setup** pick the **main** `DBMS_be.accdb`, set the dashboard password, and press **Save and continue**.
3. When Setup says the database needs the one-time upgrade, close Access everywhere and click **Yes**. It makes a backup next to the database, applies every change, checks the result and puts the backup back by itself if anything goes wrong.
   * Prefer to do it by hand first? Run **`Database Changes\Upgrade-Database.exe`**: choose **1 (Preview)** to see what would change, then run it again and choose **2 (Apply)**. It ends with *Verified: the database needs no further changes*.
4. The dashboard opens. The health panel should be green.

## 3. Show the new tables in Access (5 minutes)

The upgrade adds tables to the **back-end**. Your Access screens (the front-end `DBMS.accdb`) only show tables that are linked, so link them once:

1. Close the front-end on every PC.
2. Open PowerShell in the `Database Changes` folder and run (look first):
   `powershell -ExecutionPolicy Bypass -File .\link_timeoff_tables.ps1 -FrontEnd "Z:\Database\DBMS.accdb" -Preview`
   then the same line without `-Preview`. (Use the real path of your front-end file.)
3. It backs up the front-end, links the time-off, email, follow-up, timesheet sign-off and access-level tables, and refreshes the links to the tables that got new columns.

## 4. First look (10 minutes)

| ☐ | Check |
|---|---|
| ☐ | Dashboard: **Overview** is green, **Timesheets** lists your jobs, **Quotes** lists your inquiries, **Inventory** shows your count dates. |
| ☐ | **Email** tab: leave **test mode ON** (everything goes to one address) until the pilot is over. |
| ☐ | Worker app: on a phone on the same Wi-Fi open `http://<Hub PC address>:8000`. If the address is wrong, change **Save worker app address** on the dashboard. |
| ☐ | Timesheet: sign in as one worker, open the **PTO** tab, **Employee Handbook** and the **Clock in / out** window. |

## 5. Switch things on, in this order

1. **Link each worker's login to their contact** (dashboard > Users > Timesheet workers) so PTO and time-off requests find them. If the upgrade report lists *new Employee contacts* (for example Chris, Douglas, Jesse, Jordon), add their last names in Access.
2. **Alert recipients** (Email tab > Alert rules): who is emailed for *timesheet submitted*, *timesheet reopened*, *not submitted*, *time off revoked*, *customer answered a quote*. They start empty.
3. **PTO numbers**: the rules are in Access, table `T_Timeoff_Policy` (hours per year of service 10, cap 120, 2,000-hour base, sick leave 16, 90 days). Change a number there and the worker pages follow within a minute.
4. **Employee Handbook**: Timesheets > Handbook > upload the latest PDF.
5. **Company holidays** (Email tab > Testing & test mode > *Company holidays*): extra closed days, so a week can be submitted the day before a holiday Friday.
6. **Access levels** (who may see or edit what): dashboard > Users > *Customize access*. Roles come from your permission workbook.
7. Follow `GO-LIVE-CHECKLIST.md` for the quote follow-up emails (pilot with test mode first, then go live).

## 6. If something is wrong, how to go back

1. Stop the service: *Services* > **Chicago BiFold Access Hub** > Stop.
2. Close Access everywhere.
3. Copy **`DBMS_be - before Hub.accdb`** (your copy) or the tool's backup `DBMS_be.backup-<date>.accdb` over `DBMS_be.accdb`.
4. Your Access screens work exactly as before. The extra tables linked in step 3 will show an error when opened, because the restored database no longer has them: just ignore or delete those links.

## 7. What you will notice in the report

* *"20 partial rows left for review"* (`T_TimeSheetList`): old timesheet header rows that are only half filled in. The tool never deletes information; open them in Access and finish or remove them when convenient.
* *"New Employee contacts"*: people the timesheet already knew who had no contact row. Add their last names.
* A person from the PTO Tracker who matches no Employee contact is listed with `!!`: set their balance row by hand (the report names the table).

A report of every run is kept in `C:\ProgramData\Chicago BiFold Access Hub\db-upgrade-reports\`. Send it to Darshil if anything looks odd.

## 8. Bringing data over from a test database

If a test copy of the database holds data that the main database must also have, use **`Data Merge\Merge-Databases.exe`** (its own `README.md` explains it
in two minutes): put the test files in `incoming\`, write the path of the main database in `destination\where-is-the-main-database.txt`, close Access
everywhere, run it, read the preview (rows read / would be copied / already there / conflicts for every table), and answer YES only when it looks right.
It makes its own backup first, never overwrites a row, and lists every conflict so a person decides.

## 9. Files in this folder

| File | Use |
|---|---|
| `AccessHub-Setup-<version>.exe` | The installer (Hub, worker app, database driver, Windows service). |
| `Database Changes\Upgrade-Database.exe` | The one-time database upgrade (also offered by Setup). |
| `Database Changes\link_timeoff_tables.ps1` | Shows the new tables in the Access front-end. |
| `Database Changes\ACCESS-DATABASE-CHANGES-LIST.md`, `CLIENT_DATABASE_CHANGES.md`, `manual_changes.sql` | The same changes in words and as SQL (only if the tool cannot be used). |
| `Data Merge\Merge-Databases.exe` | Copies the rows the main database is missing out of test databases. |
| `Access-Database-Changes-Day1-to-Latest.pdf` | The 4-page summary of every change since day 1. |
| `INSTALL-GUIDE.md`, `GO-LIVE-CHECKLIST.md`, `CLIENT-MEETING-QUESTIONS.md` | The install guide, the email go-live checklist and the open questions. |
| `SHA256SUMS.txt` | Fingerprints, to prove nothing was damaged in transit. |
