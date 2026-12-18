# Access database changes required for the Hub

> **Easiest way:** run `upgrade_database.bat` in this folder. It makes a backup, applies every change below, verifies the result and rolls back automatically if anything fails. The steps below are what it does, for reference or manual use.

Applies to: `DBMS_be.accdb` (the backend file).

**Before you start**
- Make a backup copy of `DBMS_be.accdb`.
- Close the database on every PC, and ask everyone to close it. The changes below cannot be made while the file is open.
- Run each statement in Access: **Create > Query Design > SQL View**, paste it, then **Run**. Run them one at a time.

None of these changes remove any of your existing data, except the small cleanup in section 4.

---

## 1. `T_AppUsers` (worker app logins)

The role name `Shop_Superviser` does not fit in the current 10-character `Access` column, and the app now stores PINs securely.

```sql
ALTER TABLE T_AppUsers ALTER COLUMN [Access] TEXT(20);
ALTER TABLE T_AppUsers ADD COLUMN PinHash TEXT(255);
ALTER TABLE T_AppUsers ADD COLUMN PinSetAt DATETIME;
ALTER TABLE T_AppUsers ADD COLUMN IsDisabled YESNO;
ALTER TABLE T_AppUsers ADD COLUMN MustChangePin YESNO;
```

**Users:** we will send you the list of users and roles to add (Frank, James, Emmanual, Darshil, Ninja, plus updates to the roles on the existing users). PINs are set from the Hub, so nothing needs to be typed into these new columns.

## 2. `T_TimeSheetDetails` (hours can now be fractional, e.g. 7.5)

Today these columns are whole numbers, so 7.5 hours would silently be stored as 7 or 8.

```sql
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Sunday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Monday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Tuesday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Wednesday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Thursday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Friday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Time_Saturday DOUBLE;
ALTER TABLE T_TimeSheetDetails ALTER COLUMN Activity_Total DOUBLE;
ALTER TABLE T_TimeSheetDetails ADD COLUMN [Status] TEXT(10);
ALTER TABLE T_TimeSheetDetails ADD COLUMN Paid_Hours DOUBLE;
```

`Status` holds Bank or Pay (banked hours). `Paid_Hours` is the hours paid out when banked hours are recalled.

## 3. `T_TimeSheetClocking`

```sql
ALTER TABLE T_TimeSheetClocking ALTER COLUMN Duration DOUBLE;
```

## 4. `T_TimeSheetList` (one row per person per week)

The Hub files each employee-week under a unique key, `EmpID_YY_WK` (for example `2043_26_40` is employee 2043, year 26, week 40). Right now this table has:
- 60 rows with an empty key
- a few duplicate keys (for example `2045_23_7` appears 5 times)

Rebuilding the keys and removing duplicates needs a small script, not one SQL line. **We will send you a ready-made cleanup tool, or you can send us the database and we will do it.** It does the following:
- rebuilds the key on 39 rows that have an employee and a week start date
- deletes 1 completely empty row
- removes 44 duplicate rows (the lowest ID is kept)
- leaves 20 partly-filled rows alone for you to review

After the cleanup, add the uniqueness rule:

```sql
CREATE UNIQUE INDEX idx_tsl_key ON T_TimeSheetList (EmpID_YY_WK);
```

## 5. `T_Contacts`: four new employees

Four timesheet workers have no employee record in your contact list. Please add them (or tell us if they already exist under another name):

| Contact Type | Company | First Name | Last Name | Active |
|---|---|---|---|---|
| Employee | Chicago BiFold | Chris | (please provide) | Yes |
| Employee | Chicago BiFold | Douglas | (please provide) | Yes |
| Employee | Chicago BiFold | Jesse | (please provide) | Yes |
| Employee | Chicago BiFold | Jordon | (please provide) | Yes |

Please send us the ID that Access assigns to each one, so we can link them.

**Also confirm** that Emanuel Ivy (ID 4438) and Caleb (ID 4044) are the same Emanuel and Caleb who use the timesheet.


## 6. Time off: `T_Timeoff_logs`, and employment dates on contacts

The PTO Tracker workbook becomes an Access table, so time off lives in the company database.

| `T_Timeoff_logs` column | Meaning |
|---|---|
| `ID` | the "#" of the sheet (automatic) |
| `Employee_ID` | the person: `T_Contacts.ID` (an Employee contact) |
| `AbsenceType_ID` | "Absent Type": `T_Timeoff_AbsenceType` (Approved, Partial Day) |
| `TimeoffType_ID` | "PTO Type": `T_Timeoff_Type` (PTO, Sick, Autho. Absence, Unpaid) |
| `Timeoff_Date`, `Hours`, `Notes` | Date, Hours, Notes |
| `ApprovalStatus_ID` | the approval status, from `T_Timeoff_ApprovalStatus` (1 Pending, 2 Approved, 3 Declined) |
| `ApprovalDate` | the date the entry was approved or declined (empty until decided) |
| `Approved_by` | the name of the person who approved or declined it (empty until decided) |
| `Request_ID` | groups the day rows of one request, so a request for several days is approved or declined as one |
| `DateCreated`, `DateModified`, `CreatedBy`, `ModifiedBy` | audit columns, as on the other tables |

### PTO balances and rules (also in Access)

Everything the Hub uses for PTO is in Access, so you can check it and change it there. The Hub only reads it.

| Table | What it holds |
|---|---|
| `T_Timeoff_Balances` | one row per worker and year: `Beginning_Balance` (hours carried forward from last year), `Hours_Worked_Before` (hours worked this year before the timesheet counts them, from `Counted_From`), `Ending_Balance` (filled at the end of the year), `Confirmed_Date` (when the worker confirmed the beginning balance) |
| `T_Timeoff_Policy` | the numbers behind the rules: PTO hours per year of service (10), the yearly cap (120), the base hours (2000), sick leave hours (16) and wait (90 days), the **carry-forward limit** (blank = everything carries forward) and the **approver name** written to `Approved_by` |
| `T_Email_AlertRules` | who is emailed for each event: on/off, the recipients (full copy), the view-only copy list, instant or digest, and a description. Edit a row in Access and the Hub uses it within a minute; edits made on the Hub's Email page are written here. Starts empty - the Hub fills it with the rules it already uses |
| `T_Email_Templates` | the follow-up (quote reminder) email templates: name, subject, wording (plain text and HTML) and which one is the default. Same behaviour as the alert rules. Mailbox passwords are deliberately **not** kept in Access |
| `T_Email_Mailboxes` | the mailboxes the Hub sends from: label, display name, from and reply-to addresses, SMTP host, port, security (starttls / ssl / none), username, daily send limit, default and enabled. **The password is not stored in this table** (see `T_Email_Secrets`, encrypted). **PasswordSet** says whether the Hub has one; set or change the password on the Hub's Email page. A mailbox added here sends nothing until its password is set there |
| `T_Email_Settings` | the mail-server settings from the Email page: sending on/off (`enabled`), provider, host, port, TLS, user, from and reply-to addresses, and the test redirect address (`dev_redirect`) |
| `T_Hub_Settings` | the addresses the Hub puts in its links: `public_app_url` (the worker app address in emails and QR codes), `admin_link_url` (the address managers' approval links open, e.g. one that works away from the shop) and `followup_public_url` (the page customers answer follow-ups on). A fourth row, `hours_display`, chooses how hours are shown: `decimal` (8.27, the default) or `hhmm` (8:16). Change one here and the Hub uses it within a minute; the Dashboard fields write here too |
| `T_Email_Outbox` | every email the Hub has queued, with who it went to, the subject and wording, **Status** (queued / sending / sent / failed / discarded), how many attempts, the next attempt, when it was sent and the last error. Check what went out here. To cancel a waiting email set its Status to `discarded`; to send a failed one again set it to `queued`. Times are UTC. The Hub does the actual sending from its own working copy (a shared Access file cannot safely hand each email to exactly one sender), and keeps the two in step within a minute |
| `T_Email_Secrets` | the mailbox passwords, **encrypted**. Windows locks them to the Hub PC and its account, so the values here are unreadable scrambled text to anyone else - you can see that a password is stored but cannot read or type one here. Set or change a password on the Hub's Email page. Because they are locked to the Hub PC, a copy of the database restored on another PC keeps them but cannot use them until the passwords are entered again |
| `T_Followup_Schedules` | one row per quote with a follow-up schedule: who is reminded, how often (weekly / bi-weekly / monthly / quarterly), how many reminders at most and how many sent, when the next one is due, the last one sent, and **Status** (active / paused / stopped). Change the next due date, pause a quote (Status = paused) or stop it right here and the Hub follows within a minute. **Times are UTC** (Chicago time + 5 or 6 hours). Starts empty - the Hub fills it with the schedules it is running |
| `T_Followup_Settings` | the reminder settings: master on/off, sending window (start/end hour, days, time zone), default copy address and subject format |
| `T_Followup_SendLog` | the reminder sent log: one row for every follow-up email the Hub queued, with the quote, the recipient, when it was due and sent, and its **Status** (queued / sent / failed) and the error if it failed. Written by the Hub as reminders go out; times are UTC. Starts empty - the Hub copies its existing log up once |
| `T_Contacts` | `Joining Date` and the new `Previous Service Years` (credit for earlier work) |
| `T_Timeoff_logs` | every day of time off, with `Request_ID` grouping the days of one request |
| `T_ContactDocAttachments` | documents attached to a contact: `Contact_ID`, `FileName`, `FilePath` (full path of the saved file, under the "Contact Doc Attachements" folder listed in `T_Directory`), `DateAdded`, `AddedBy`. Starts empty; filled by the Hub's Contacts page |

Relationships are enforced: a log row must point at a real contact and use a listed type, and a
contact that has time off logged cannot be deleted.

`T_Contacts` gets two new columns for workers: **`Joining Date`** and **`Probation Days`**
(the number of days the probation period lasts; leave empty if not applicable).

`upgrade_database.py` creates all of this, fills the two lookup tables, sets the Joining Date of the
six people in the tracker and imports their 61 logged absences (two rows have no PTO Type in the
tracker and are imported with the type left empty). The imported history is marked **Approved**; the tracker did not record approval dates, so those are left empty. The structure alone is in `manual_changes.sql`.

**Then link the new tables into your front-end** (`DBMS.accdb`), or they will not show in its navigation pane: run `link_timeoff_tables.ps1`, or in Access use External Data > New Data Source > From Database > Access > *Link to the data source*.

---

## 7. Invoices (the Invoices page)

New tables, nothing of yours is touched. Run `upgrade_database.bat` (or let the Manager's **Update now** do it) rather than typing these by hand; the full column list is in `manual_changes.sql`, section 9.

- `T_Invoices`: one row per invoice, deposit, final, invoice or quote. Status is `Pending`, `Paid Partial`, `Paid in Full` or `Void`. `Issued_On` is the day the PDF was made: an invoice with a date there is locked until it is reopened on the card. `Revision` is 2, 3 ... when the owner changed a printed, paid or void invoice (blank is the original).
- `T_InvoiceLines`: the lines of each invoice.
- `T_InvoicePayments`: payments received, tied to an invoice, with the payment method (never a card or bank number).
- `T_ShippingPackages`: the crates and packages of a job, with freight class and NMFC number.
- Pick lists `T_Invoice_ShipVia`, `T_Invoice_ShipTerms`, `T_Invoice_PaymentMethod`, `T_Invoice_ProductType`, `T_Shipping_PackageType`: filled once from your Invoice Table Format workbook; you can edit them in Access.
- Invoice rules `T_Invoice_Types`, `T_Invoice_Statuses`, `T_Invoice_StatusFlow`, `T_Freight_Generic`, `T_Freight_Class_Rows`, `T_NMFC_Items`, `T_Invoice_FieldHelp`, and five settings `invoice_default_ship_via`, `invoice_deposit_percent`, `invoice_over_length`, `invoice_extreme_length`, `invoice_quote_validity`: the invoice types, statuses, freight classes and help texts, filled once; edit them in Access and the Hub follows within a minute. If you rename a type or status, change the same word on the invoices already saved.
- `T_Freight_Terms` gets FOBO, FOBD, FP, FC and TPB if they are missing, `T_Directory` gets the `Invoice Documents` folder, and `T_Hub_Settings` gets the invoice settings (card fee, freight mark-up, company header).

## What the Hub will write from now on

The Hub writes timesheets and clock punches into Access as they happen. Please do not delete or restructure these tables:
- `T_TimeSheetList`
- `T_TimeSheetDetails`
- `T_TimeSheetClocking`
- `T_EmployeeClocking`

Notes on how the Hub uses them:
- Hub-filed clock rows in `T_EmployeeClocking` use your existing format (time of day, and worked time as a fraction of a day), so your existing forms keep working.
- If a job or a service item used on a timesheet does not exist yet, the Hub adds it automatically (as a Job-Location contact or a service item).

## Easier option

With the update itself, nothing has to be run by hand: `AccessHub-Manager.exe` > **Update now** stops the Hub, upgrades the database (backup first, put back if anything fails) and starts the Hub again. Close Access on every PC first.

If you would rather not run these yourself, send us the current `DBMS_be.accdb`. We apply all of the above to a copy and return it ready to use, with your data unchanged.
