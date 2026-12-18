# Access database changes - complete list

Applies to the **backend file** `DBMS_be.accdb` (live: `Z:\Database\DBMS_be.accdb`). Every change is made by `upgrade_database.bat`
in this folder (schema version 12). It makes a backup first, changes nothing that is already there, verifies the result and rolls
back on any failure. Nothing in your existing data is renamed or removed except the two cleanups marked **(cleanup)**.

Run it twice if you like: the second run reports "ok" for every line and changes nothing.

## A. Changes to tables you already had

| # | Table | Change | Why |
|---|---|---|---|
| 1 | `T_AppUsers` | add `PinHash` TEXT(255), `PinSetAt` DATETIME, `IsDisabled` YESNO, `MustChangePin` YESNO | PINs are stored securely; accounts can be switched off |
| 2 | `T_AppUsers` | widen `Access` to TEXT(20) | the role name `Shop_Superviser` did not fit in 10 characters |
| 3 | `T_TimeSheetDetails` | `Time_Sunday` ... `Time_Saturday` and `Activity_Total` change from whole numbers to DOUBLE | 7.5 hours was being stored as 7 or 8 |
| 4 | `T_TimeSheetClocking` | `Duration` changes to DOUBLE | same reason |
| 5 | `T_TimeSheetDetails` | add `Status` TEXT(10) and `Paid_Hours` DOUBLE | approval state of a line; paid hours (clocked time + paid time off) |
| 6 | `T_TimeSheetList` | rebuild the week key `EmpID_YY_WK` where it is missing or wrong; delete empty rows and collapse duplicate person-weeks **(cleanup)**; add a unique index `idx_tsl_key` | one row per person per week; rows that cannot be repaired are listed for a person to review, not deleted |
| 7 | `T_Contacts` | add `Joining Date` (date), `Probation Days` (number) and `Previous Service Years` DOUBLE | PTO is earned by years of service |
| 8 | `T_Contacts` | add a contact (Contact Type = Employee) for each of Chris, Douglas, Jesse, Jordon if missing | every timesheet worker is a contact |
| 9 | `T_Inquiry` | add `Customer_Response_A` TEXT(255), `Customer_Response_B` TEXT(255), `Customer_Response_Date` DATETIME, `Do_Not_Contact` INTEGER, `Recipient_Email` TEXT(255), `Duplicate_Of` INTEGER | what a customer answered on the follow-up page; the "do not contact" flag; a quote copied for another recipient (who it goes to, and which quote it was copied from) |
| 10 | `T_Timeoff_logs` (if an older copy exists) | add `ApprovalStatus_ID`, `ApprovalDate`, `Approved_by`; every old row is set to Approved | approval tracking |

## B. New tables for time off (PTO)

| Table | Holds |
|---|---|
| `T_Timeoff_AbsenceType` | lookup: `Approved`, `Partial Day` |
| `T_Timeoff_Type` | lookup: `PTO`, `Sick`, `Autho. Absence`, `Unpaid` |
| `T_Timeoff_ApprovalStatus` | lookup with fixed IDs: 1 `Pending`, 2 `Approved`, 3 `Declined` - **do not renumber** |
| `T_Timeoff_logs` | one row per day of time off: employee (-> `T_Contacts.ID`), type, absence type, **status**, **approval date**, **Approved_by**, date, hours, notes, `Request_ID` (days of one request share it) |
| `T_Timeoff_Balances` | one row per person per year: beginning (carried-forward) balance, hours worked before the Hub took over, counted-from date, ending balance, **confirmed date**. Unique on person + year |
| `T_Timeoff_Policy` | the rules: `PTO_Hours_Per_Year_Of_Service` 10, `PTO_Cap_Hours` 120, `PTO_Accrual_Base_Hours` 2000, `Sick_Hours_Per_Year` 16, `Sick_Wait_Days` 90, `Carry_Forward_Cap_Hours` (blank = no limit), `Approver_Name` (blank = "Hub manager") |

**Rows loaded once from the PTO Tracker workbook:** the 61 absences already taken (all Approved), the 2026 beginning balance and
hours worked for the six people in the tracker, and earlier-service years where they apply. Nothing is loaded twice.

## C. New tables for email and follow-ups (created empty - the Hub fills them with what it uses today)

| Table | Holds |
|---|---|
| `T_Email_AlertRules` | which events send an email, to whom (full copy and view-only copy), instant or digest |
| `T_Email_Templates` | the follow-up (quote reminder) email templates |
| `T_Email_Mailboxes` | the sending mailboxes: from/reply-to, server, port, security, user, daily limit, default, enabled (no password) |
| `T_Email_Settings` | mail-server settings: sending on/off, provider, host, port, TLS, user, from, reply-to, test redirect |
| `T_Email_Secrets` | the mailbox passwords, **encrypted** by Windows for the Hub PC (unreadable scrambled text) |
| `T_Hub_Settings` | the link addresses used in emails and QR codes (`public_app_url`, `admin_link_url`, `followup_public_url`) and `hours_display` (`decimal` = 8.27, the default, or `hhmm` = 8:16) |
| `T_Email_Outbox` | every email the Hub has queued, sent, failed or discarded |
| `T_Followup_Schedules` | one row per quote reminder schedule: recipient, frequency, count, next due, active / paused / stopped |
| `T_Followup_Settings` | the reminder settings: master switch, sending window, default copy, subject format |
| `T_Followup_SendLog` | one row per reminder email sent, with status and error |
| `T_Timesheet_AccessRoles` | the timesheet **access levels** by role (from the client's "Access Permission Level" workbook): for each table (Time Log, Clock Log, Time Off Log, Job Hours Log, Project Status) and permission (view / edit, current / previous week) whether the role may do it on its own records (`AllowSelf`) and on other people's (`AllowOthers`). The Hub fills it the first time; edit a tick here and the Hub follows within a minute |
| `T_Access_Roles` | the **role names** behind those ticks (Employee, Supervisor, Accountant, Sales, Data Entry, Admin) in the workbook's order. Made by the Database Changes tool, filled by the Hub; rows the client adds or edits are never overwritten |
| `T_Access_Modules` | every **module** and what can be ticked on it (Time Log: view current week, ...; Contacts: view, create; Prices: view prices), with the module's name and whether the tick has a Self / Others split. Made by the Database Changes tool, filled by the Hub |
| `T_Timesheet_AccessUsers` | changes an admin made for one worker on the dashboard (only the cells that differ from the role). Delete a worker's rows to put them back on the role's defaults |
| `T_Timesheet_Weeks` | the weekly timesheet sign-off: one row per worker per week with its status (`open`, `submitted`, `approved`, `returned`), who submitted and when, who approved or returned it and when, an optional note, the hours on the week, and **Unlocked** (an approver let a past week be edited again). Set Status back to `open` or tick Unlocked here and the Hub follows within a minute |
| `T_ContactDocAttachments` | the documents attached to a contact: **Contact_ID** (`T_Contacts.ID`), **FileName**, **FilePath** (the full path of the saved file, under the folder `T_Directory` lists as "Contact Doc Attachements", normally `Z:\Database\Documnts\Contact\<Contact Type>\<Company>\<ID>-<First Middle Last>\`), **DateAdded** and **AddedBy**. The Hub writes it when a document is added on the Contacts page. A contact that has documents here cannot be deleted (deactivate it instead). Starts empty |

Times in the follow-up and outbox tables are **UTC** (Chicago time plus 5 or 6 hours).

## C2. Invoices (the Invoices page)

All of it is added by the upgrade tool (step 6l). Nothing that is already there is changed, and the client's own Access holds no invoice data before this.

| Table | Holds |
|---|---|
| `T_Invoices` | one row per invoice, deposit, final, invoice or quote: job, number, date, bill-to, ship-to, amounts (all CURRENCY, exact to four decimals), tax, freight, credit card charge, **Status** (`Pending`, `Paid Partial`, `Paid in Full`, `Void`), product type, payment terms, deposit percent, validity and expiry, allowed and used payment methods, QuickBooks number and date, shipping agent, trucking company, quoted freight, ship date, BOL, tracking, automatic reminder, the project specification (`Spec_*`, `Installed_By`) and **`Issued_On`** (the day the PDF was made; an invoice with a date there is locked until it is reopened on the card), and **`Revision`** (2, 3 ... when the owner changed a printed, paid or void invoice; blank is the original) |
| `T_InvoiceLines` | the lines of each invoice: item number, quantity, description, unit price, amount, notes |
| `T_InvoicePayments` | payments received: job, **invoice**, date, amount, reference, **`Pay_Method`** (never a card or bank number) |
| `T_ShippingPackages` | the crates and packages of a job: type, size, weight, density, freight class, NMFC number |
| `T_Invoice_ShipVia`, `T_Invoice_ShipTerms`, `T_Invoice_PaymentMethod`, `T_Invoice_ProductType`, `T_Shipping_PackageType` | the pick lists on the invoice card, seeded once from the Invoice Table Format workbook; edit them in Access afterwards |
| `T_Invoice_Types`, `T_Invoice_Statuses`, `T_Invoice_StatusFlow`, `T_Freight_Generic`, `T_Freight_Class_Rows`, `T_NMFC_Items`, `T_Invoice_FieldHelp` | the invoice rules, new in schema version 12: the types (and how each is worked out and titled on the PDF), the statuses (and what each does) with the status changes allowed, the freight class by density, the NMFC items and the field-help texts. Seeded once from the built-in rules; the Hub follows your edits within a minute. Rename a type or status only together with the same words on the existing invoices |

Also: the freight terms of the workbook (FOBO, FOBD, FP, FC, TPB) are added to `T_Freight_Terms` when they are missing; the folder row `Invoice Documents` is added to `T_Directory`; the invoice settings (card fee, freight mark-up, number suggestion, company header) are added to `T_Hub_Settings`. Invoices saved by an earlier build as Draft, Issued or Paid are rewritten as Pending, Pending and Paid in Full.

## D. Version marker

`T_HubSchema` (created if missing) gets one row per applied version; the last row is `11`.

## D1. A fourth time-off status: Revoked

`T_Timeoff_ApprovalStatus` gets a row **4 = Revoked** (the upgrade tool adds it; the Hub also adds it the first time a worker revokes). When a worker gives back approved time off that has not been taken, those days stay in `T_Timeoff_logs` with this status and a note (`[revoked by <worker>: <reason>]`); they no longer count against the balance. Days already taken are never changed.

## D2. New timesheet service items

`T_TimeSheetServiceItems` gets any of these it lacks (the upgrade tool does it, and the Hub also adds missing ones by itself on its next refresh): **Holiday pay** (Type TOF, a paid time-off item entered by a manager), Training, Shop Work, Miscellaneous, CNC, Vinyl, Loading-Unloading, Admin, Cold Calling. Nothing is renamed or removed.

## E. What the Hub writes later (normal operation, no action needed)

- `T_Timeoff_logs`: a Pending row per requested day; status, date and approver when a manager decides.
- `T_Timeoff_Balances`: the year-end rollover each January (last year's ending balance, this year's beginning balance) and the date a worker confirms.
- The `T_Email_*`, `T_Hub_Settings` and `T_Followup_*` tables: every change made on the Hub's Email page and every reminder sent; changes you make in these tables reach the Hub within about a minute.
- `T_TimeSheetDetails` / `T_TimeSheetList`: timesheets, as before.
- `T_TimeSheetServiceItems`: if the worker pick list offers a service item that this table lacks (for example `Training`), the Hub adds it (Type FAB / OHD / ADM / TOF) on its next refresh and files the weeks that were waiting on it. Nothing in the table is ever renamed or removed.

## F. How to apply it on the live database

**With the update (automatic).** `AccessHub-Manager.exe`, **Update now**, does this by itself: it stops the Hub, previews the database, and if anything is missing it makes a backup next to the database, applies the changes, verifies them, then starts the Hub. If someone still has Access open, or anything fails, the database is put back as it was, the update is rolled back, and the window says why. Close Access on every PC before you press **Update now**. (`Apply-Update.bat` copies the files only; it does not upgrade the database.)

**By hand** (only if the Manager cannot reach the database):

1. Tell everyone to close the database (front-end `DBMS.accdb` too) and stop the Hub service. Check no one has `DBMS_be.accdb` open.
2. Run `upgrade_database.bat` from this folder and type the path to `DBMS_be.accdb`. Choose **1** first to preview the changes without making any, then run it again and choose **2** to apply them.
3. Read the end of the window: **Verified: the database needs no further changes.** The backup is kept next to the database.
4. Run `link_timeoff_tables.ps1` once so the new tables appear in the front-end `DBMS.accdb`.
5. Start the Hub service again and open the Hub (see the checklist in the update README).

To undo everything, close the database and copy the backup file back over `DBMS_be.accdb`.

## G. Quick check that it worked (Access: Create > Query Design > SQL View)

```sql
SELECT MAX(SchemaVersion) FROM T_HubSchema;            -- 11
SELECT COUNT(*) FROM T_Timeoff_Balances;                -- 6 (the people in the PTO Tracker)
SELECT COUNT(*) FROM T_Timeoff_Policy;                  -- 7
SELECT COUNT(*) FROM T_Email_AlertRules;                -- 9 once the Hub has started
```
