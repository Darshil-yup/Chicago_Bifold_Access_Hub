# Inquiry Module — Problem Definition, Current Resources and Requirements

Status: **draft for discussion** · Written 2026-10-07 · Nothing here is built yet

This document defines the problem the Inquiry module has to solve, lists everything
that already exists and can be reused, and states what the software must do. It is
the input to the next step (a phase spec and plan). Where something is unknown it is
marked **Open** and collected in section 10.

Sources: the 2026-10-06 client meeting notes, answers given by the owner on 2026-10-07,
a read-only scan of a copy of the production database (`production/DBMS_be.accdb`,
copied 2026-09-30), and the current Access Hub code (v1.3.0).

---

## 1. Summary

The client sells made-to-order bifold doors. Every sales enquiry is recorded as an
**inquiry** in the Access database and gets a number such as `2026-0929-02`. A quote is
then produced **outside** the Hub (from a spreadsheet or other software) and sent to the
customer. After that, nothing reminds anyone to follow up. Customers who have not replied,
and customers who owe a deposit or an invoice, are chased by memory.

The Inquiry module will:

1. Show the inquiries stored in Access in the Hub dashboard (list, search, filter, detail).
2. Let the **admin** switch on automatic **follow-up reminders** for an inquiry and choose how
   often they repeat (weekly, bi-weekly, monthly, quarterly). The Hub emails the **customer**
   from a company mailbox (or one of several mailboxes) on that schedule until a stop
   condition is met.
3. Do the same for **invoice reminders** (for example after two weeks or three months).
4. Later, create and update inquiries from the Hub.

It reuses the Hub's queue, Access mirror, email outbox and update mechanism. It does **not**
change the Access database structure.

---

## 2. Where this comes from

| Source | What it says |
|---|---|
| Meeting 2026-10-06, 00:18:39 | Invoice reminder functionality: automatic reminders configurable for timelines such as two weeks or three months. |
| Meeting 2026-10-06, 00:25:25 | Inquiry process: add new quote numbers; set reminder frequency to weekly, bi-weekly, monthly or quarterly; email subject should combine the inquiry number with the project name or customer name; the inquiry table structure includes contact ID, inquiry source (for example Facebook or the website), inquiry status and payment supporting information, plus sheet, user and extra modules. |
| Access screenshots | `T_Contacts` table (4,653 rows), `F_Inquiry_List` form (From/To filters, wild search, an **Open** link per row), and the three lookup tables `T_Inquiry`, `T_InquirySource`, `T_InquiryStatus`. |
| Owner answers, 2026-10-07 | See section 4. |

---

## 3. The problem

### 3.1 What is wrong today

| # | Problem | Effect |
|---|---|---|
| P1 | Follow-up after a quote is manual and depends on whoever remembers. | Quotes go cold; revenue is lost without anyone noticing. |
| P2 | Overdue invoices and unpaid deposits are chased manually. | Late payment; time spent looking things up. |
| P3 | Inquiries can only be seen and searched in the Access desktop application. | Staff away from the office PC, or without Access, cannot see the pipeline. |
| P4 | There is no record of which reminder was sent to whom and when. | Customers get duplicate, late or no follow-up; no accountability. |
| P5 | Emails written by hand are inconsistent (subject lines, content). | Customers cannot tell which quote or project an email refers to. |

### 3.2 Goals

1. An admin can see every inquiry in the Hub and find one quickly.
2. An admin can turn on a recurring follow-up for an inquiry in a few clicks and can stop it at any time.
3. The customer receives a clear, consistent email whose subject identifies the inquiry.
4. The same machinery sends invoice reminders.
5. Every reminder is logged and visible, and nothing is ever sent twice by mistake.
6. A reminder problem never affects timesheets, inventory sync or logins.

### 3.3 Non-goals (this module)

- **Generating quotes.** Quotes are produced by a different module, spreadsheet or software.
  This module only refers to them by the inquiry number.
- Replacing the Access forms. The office keeps using Access; the Hub complements it.
- Inbound email handling (replies, tracking opens, automatic detection that a customer answered).
- Marketing or bulk mail.
- Changing the Access database structure.

---

## 4. Decisions already made

| # | Decision | Source |
|---|---|---|
| D1 | Reminders are sent by the **admin**, from the admin's mail or the **company mail**, to the **customers' email addresses**. | Owner |
| D2 | Quotes are **a different module**, generated from another spreadsheet or software. | Owner |
| D3 | The admin decides on the **Hub dashboard** which inquiries get reminders and the rules. | Owner |
| D4 | The sender will be the company mail, and **there may be several different mails**. | Owner |
| D5 | Build order: list/search/detail first, then reminders, then creating inquiries. | Owner agreed |
| D6 | **Invoice reminders are part of this module.** | Owner |

Consequences:
- D1 and D4 mean the Hub needs **more than one sender mailbox** (today it has exactly one).
- D2 means an inquiry number is the only link between the Hub and a quote; quote content and amounts are not available in the Hub.
- D3 means reminders are **opt-in per inquiry**, never applied automatically to existing records.
- D6 means a data source for invoices is needed (section 5.3).

---

## 5. Current resources

### 5.1 The Access database — inquiry data

Backend file: `DBMS_be.accdb` (about 277 MB). Linked tables used by this module:

| Table | Rows | Purpose |
|---|---|---|
| `T_Inquiry` | 3,213 | One row per sales inquiry. |
| `T_InquirySource` | 13 | Lookup: where the inquiry came from. |
| `T_InquiryStatus` | 10 | Lookup: where the inquiry is in the sales process. |
| `T_Contacts` | 4,653 | Customers, job sites, vendors, employees (one table, split by `Contact Type`). |
| `T_CustomerRole` | 4 | Lookup: Architect, Building Owner/Tenant, General Contractor, Glazing Contractor. |
| `T_ProjectType` | 4 | Lookup: Restaurant/Bar, Auto Showroom, Commercial (Other), Residential. |
| `T_ProjectManagement` | 373 | One row per inquiry that became a project (371 inquiries). |
| `T_ProjectStatus` | 20 | Lookup: Estimating … Pending Final Payment … Shipped. |
| `T_PaymentTerms` | 20 | Lookup: PIA, Net 7/10/30/60/90, COD, and others. |
| `InquiryDrawingStatus` | 3 | Lookup: Submittal to be Submitted, Pending Approval, Approved. |
| `T_Directory` | 6 | Folder paths. Inquiry attachments: `Z:\Database\Documnts\Inquiry`. |

**`T_Inquiry` columns**

| Column | Type | Meaning / notes |
|---|---|---|
| `Inquiry_ID` | autonumber | Primary key. |
| `Inquiry_Number` | text | Business number, format `YYYY-MMDD-NN` (NN counts up within the day). Used as the quote reference. |
| `Customer_ID` | integer | Foreign key to `T_Contacts.ID` (the customer contact). |
| `Project_ID` | integer | Foreign key to `T_Contacts.ID` (the **job site** contact), not to `T_ProjectManagement`. |
| `Shipping_Address_Same`, `Shipping_ID` | bit, integer | Shipping contact; `0` means same as job site. |
| `Source` | text | Holds the **ID** of a `T_InquirySource` row as text. |
| `Inquiry_Date`, `Inquiry_Time` | date, binary | When the inquiry arrived. |
| `Contact_Persons_Role` | text | Holds the ID of a `T_CustomerRole` row (1 to 4). |
| `Project_Type` | text | Holds the ID of a `T_ProjectType` row. |
| `Project_Info`, `Project_Details` | text, memo | Free text built by the Access form, for example `(1) Bifold Door / R.O.: 192"x96" / Panel Configuration…`. |
| `Inquiry_Status` | integer | Foreign key to `T_InquiryStatus.ID`. |
| `Recorded_By` | text | Mixed: names (Brian, Ryan, Sunil) and numeric IDs. |
| `Documents` | memo | Attachment reference; non-null on every row. |
| `DateCreated`, `DateModified`, `CreatedBy`, `ModifiedBy` | audit columns | |
| `ProductType` | memo | |

**Inquiry statuses**

| ID | Status | Meaning for reminders (proposed) |
|---|---|---|
| 1 | To be Contacted | Before a quote. No reminder. |
| 2 | Pending Information | Before a quote. No reminder. |
| 3 | Ready to Quote | Before a quote. No reminder. |
| 4 | Quote Progressing | Before a quote. No reminder. |
| **5** | **Quote Submitted** | **The only status where a follow-up makes sense.** |
| 6 | Deposit Received | Stop reminders. |
| 7 | Drawing Approved | Stop reminders. |
| 8 | Dep. & Drg. Apr. Rcvd. | Stop reminders. |
| 9 | Not Required | Stop reminders. |
| 10 | Project Cancelled | Stop reminders. |

**Inquiry sources (13):** Chicago BiFold Web, Email to Mike / Ryan / Brian / Sunil, Call to BiFold General Voicemail / Ryan / Brian / Sunil, Referral, Facebook, Google, Cold Call.

### 5.2 Data profile (measured)

| Measure | Result |
|---|---|
| Inquiries by year | 2020: 15, 2021: 576, 2022: 572, 2023: 550, 2024: 733, 2025: 379, 2026 (to 28 Sep): 388 |
| Last 12 months | 463 inquiries, about **39 a month** (low 20, high 69) |
| Latest inquiry | `2026-0929-02`, dated 2026-09-24 |
| By status | Quote Submitted **2,899 (90%)**, no status 119, Quote Progressing 48, Pending Information 38, Ready to Quote 36, Not Required 33, Dep. & Drg. Apr. Rcvd. 29, Deposit Received 11 |
| Quotes submitted in the last 90 days | 75 |
| Inquiries that became projects | 371 of 3,213 |
| Distinct customers behind inquiries | 1,376, of which **1,300 (94%) have an email address** |
| Customers on inquiries in the last 90 days | 76 of 83 have an email |
| Email coverage by contact type | Glazing Contractor 622/659, General Contractor 253/276, Building Owner/Tenant 276/308, Architect 150/152, **Job-Location only 54/3,089** |
| Broken links | 8 inquiries point to a missing customer; 17 to a missing job site |
| Duplicate inquiry numbers | 16, all old placeholder numbers (for example `2013-0502-99`) |
| Inquiries with no status | 119 (all from 2021-03 to 2021-09) |

What this means:
- **90% of inquiries are "Quote Submitted" and almost all are old.** A rule such as "remind everyone with a submitted quote" would email thousands of customers. Reminders must be **opt-in per inquiry**.
- Email addresses belong to the **customer** contact, which is the right recipient. Job-site contacts almost never have one.
- Volume is small (about 40 inquiries a month), so reminder email volume will be well under any mailbox limit.

### 5.3 What Access does not have (gaps)

| Gap | Consequence |
|---|---|
| No field for reminder frequency, next due date, last sent, count sent or stop reason. | The Hub must store reminder state in **its own database**. |
| **No invoice data at all.** There are no invoice, receivable, amount-due or due-date columns anywhere in the database. The only money fields are part prices and purchase-document prices. | Invoice reminders cannot be driven from Access. Invoices come from another spreadsheet or software; a way to get them into the Hub is **Open** (section 10). |
| `T_ProjectManagement` has `Deposit Payment Receipt Date` and `Final Payment Receipt Date`, but only 30 and 2 of 373 projects have them filled in. | Payment tracking in Access is not reliable enough to use as the invoice source. |
| Lookup values stored as text IDs and mixed values in `Recorded_By`. | Anything the Hub writes back must follow exactly what the Access forms write, or the Access screens will misread it. |
| The Access forms (`F_Inquiry_List` and others) and their VBA cannot be read over ODBC. | The exact rules the forms apply when creating an inquiry (number generation, `Project_Info` format) must be confirmed before the Hub writes inquiries. |

### 5.4 The Access Hub — what already exists

The Hub is a FastAPI service running as a Windows service on one office PC (port 8000), with a single dashboard page, a worker web app for phones, and SQLite stores next to it.

| Capability | State | Where |
|---|---|---|
| Durable **write queue** to Access: rows are saved locally, then written to Access by one worker, with retry and a "needs review" parking state. Types today: MTO, receiving, inventory, timesheet. | Shipped | `sync_runner.py`, `sync_writer.py`, `pending_transactions` |
| **Read mirror** of Access in local SQLite, refreshed every 60 s (parts and projects today). Inquiries are read by `mirror/refresh.py` only to derive project numbers; they are not mirrored as inquiries. | Shipped | `mirror/store.py`, `mirror/refresh.py` |
| **Resolvers** that turn names/numbers into Access IDs (including looking up `T_Inquiry` by number). | Shipped | `resolvers.py` |
| **Email**: outbox, sender loop, retry with backoff (1 min, 5 min, 30 min, 2 h, then failed), de-duplication, test mode, encrypted password, delivery log, Email tab in the dashboard. | Shipped (v1.3.0) | `mailer/`, `email_routes.py` |
| One-click **Approve/Decline** links in alert emails, signed and time-limited. | Shipped | `mailer/action_token.py`, `notification_decision_routes.py` |
| Dashboard with tabs: Overview, Queue, Timesheets, Clock, Inventory, Users, Email, Notifications. Plain HTML and JavaScript, one template. | Shipped | `templates/dashboard.html`, `_hubnav.html`, `static/hub.css` |
| Dashboard sign-in: owner username `sunil` plus the dashboard password; timesheet employees sign in with name and PIN. | Shipped | `main.py`, `dashboard_auth.py` |
| Background loops started with the app (mirror refresh, auto-sync, email sender). | Shipped | `main.py` lifespan |
| Settings stored in the Hub database and changed live from the dashboard. | Shipped pattern | auto-sync, worker app URL, email settings |
| Installer, silent Access-driver install, health check after install, **update packages** (`.hubpkg`) with snapshot and automatic rollback. | Shipped | `deploy/installer/` |
| Test suite (565 tests) and a packaged-app smoke test; tests never touch the dev Access database. | Shipped | `access-hub/test_*.py` |

### 5.5 The email module — what it can and cannot do today

Can:
- Queue an email from anywhere with `notify(event, payload)`; it never raises into the caller.
- Send through one SMTP account (port 465 SSL or 587 STARTTLS), retry failures, suppress duplicates for a time window, redirect everything to a test address.
- Store the SMTP password encrypted (Windows DPAPI).
- Show settings, per-alert recipients, a template preview and the delivery log in the Email tab.

Cannot (and the Inquiry module needs):
- **Several sender mailboxes.** There is exactly one SMTP configuration.
- **Choose a sender per message.**
- **Customer-facing templates the admin can edit.** Templates are written in code (`mailer/templates.py`); the page only previews them.
- **Per-recipient data.** Rules carry a fixed recipient list; a reminder needs the customer's address taken from the inquiry.
- **A scheduler.** Nothing runs "every week at 9 am"; the loops only poll. A persisted "last run" is needed so a restart never resends.
- "Digest" mode is selectable on the page but has not been verified.

### 5.6 Environment and infrastructure

| Item | Detail |
|---|---|
| Hub host | One Windows PC at the client, Windows service `ChicagoAccessHub`, data in `C:\ProgramData\Chicago BiFold Access Hub`. |
| Database location | Shared drive on a file server (for example `\\CBFS5\Public\Database\...`), opened by the Hub through a service account with a network share login. |
| Access desktop | Staff keep Access open all day in shared mode; the Hub retries when a sync meets a lock. |
| Mail | Client domain `chicagobifold.com`; mailbox `hr@chicagobifold.com` on SiteGround (GrowBig plan), SMTP `mail.chicagobifold.com`, port 465. SiteGround limits outgoing mail (about 500 per hour; confirm the current figure with SiteGround). |
| Updates | No automatic update. The client receives an update package and an administrator runs `Apply-Update.bat`. |
| Customers | United States. Reminder email to customers is commercial email (see section 8). |

---

## 6. Requirements

Priority: **M** = must have, **S** = should have, **C** = could have.
Phase numbers refer to section 7.

### 6.1 Functional requirements

#### A. Inquiry list, search and detail (Phase 1)

| ID | Requirement | Pri |
|---|---|---|
| A1 | A new **Inquiries** tab in the dashboard lists inquiries from Access, newest first, with number, date, customer, project/site, status, source and whether reminders are on. | M |
| A2 | Search by inquiry number, customer name, company, project text. Filter by status, source, date range and "reminders on". | M |
| A3 | A detail view shows the full inquiry: customer contact (name, company, email, phone), job site, role, project type, details, status, source, recorded by, dates. | M |
| A4 | Lookup IDs are shown as names (source, status, role, project type). | M |
| A5 | Data comes from a local mirror refreshed on a schedule, so the tab works while Access is busy or locked. The tab shows when the data was last refreshed. | M |
| A6 | Export the current list to CSV. | C |
| A7 | Records with a broken customer or job-site link are shown, flagged, and cannot have reminders turned on. | S |

#### B. Quote follow-up reminders (Phase 2)

| ID | Requirement | Pri |
|---|---|---|
| B1 | The admin can turn follow-up reminders **on or off for one inquiry** from the dashboard. Default is **off** for every inquiry, including all existing ones. | M |
| B2 | When turning reminders on the admin chooses the frequency: **weekly, bi-weekly, monthly or quarterly**, the first send date, and the sender mailbox. | M |
| B3 | Reminders are sent **to the customer's email address** on the inquiry. If the customer has no email the admin is told when turning them on and cannot enable them until one is chosen or entered. | M |
| B4 | The **subject** identifies the inquiry: inquiry number plus project name or customer name (admin chooses which in settings). Example: `2026-0929-02 – Fuji (Midway III Construction)`. | M |
| B5 | The message text comes from a **template the admin can edit** in the dashboard, with placeholders (customer name, inquiry number, project name, sender name, quote date). A live preview shows the result. | M |
| B6 | **Stop rules.** A reminder series stops automatically when the inquiry status leaves "Quote Submitted" (Deposit Received, Drawing Approved, Not Required, Project Cancelled) and when the admin switches it off. The stop reason is recorded. | M |
| B7 | Optional limit: stop after a chosen number of reminders. | S |
| B8 | The admin can **pause**, **resume**, **change frequency**, and **send now** for one inquiry. | M |
| B9 | A **bulk** action turns reminders on for a selected set of inquiries (for example the 75 quotes submitted in the last 90 days) with one frequency and sender. Nothing is bulk-enabled by default. | S |
| B10 | A reminder is never sent twice for the same due date, including after the Hub restarts or the update is applied. | M |
| B11 | Sending happens in a defined **window** (business days, set hours, time zone of the client, Chicago) so reminders do not go out at night or on weekends. The admin can change the window. | S |
| B12 | Optional **copy** (cc or bcc) of every reminder to an internal address so the admin has a record in their mailbox. | S |
| B13 | A **"do not contact"** flag per customer contact stops all reminders to them. | S |
| B14 | Per inquiry, a history shows every reminder: when, to whom, from which mailbox, result. | M |
| B15 | A dashboard view lists reminders **due soon**, **sent today**, **failed** and **stopped**. | M |

#### C. Sender mailboxes (Phase 2)

| ID | Requirement | Pri |
|---|---|---|
| C1 | The admin can define **several sender profiles**. Each has: label, display name, from address, reply-to, SMTP host, port, security, username, password (stored encrypted), optional daily cap, enabled flag. | M |
| C2 | One profile is the **default**. Each reminder series uses a chosen profile, falling back to the default. | M |
| C3 | Each profile has a **Send test email** button that shows the exact server error if it fails. | M |
| C4 | Passwords are write-only and never shown or logged. | M |
| C5 | The existing alert emails (PIN reset, change requests, health) keep working and keep using their own sender profile. | M |
| C6 | Sending as "the admin" from a personal mailbox is supported only by adding that mailbox as a profile with its own credentials. The simpler option, sending from a company mailbox with the admin as reply-to, is also available. See section 9 for the trade-off. | S |

#### D. Invoice reminders (Phase 3)

| ID | Requirement | Pri |
|---|---|---|
| D1 | The Hub holds a list of **invoices to chase**: invoice number, customer contact, related inquiry/project number (optional), amount, invoice date, due date, status (open, paid, cancelled). | M |
| D2 | Invoices get into the Hub by an agreed route (see section 10, question Q2): CSV/Excel import, manual entry in the dashboard, or a link to the other software. | M |
| D3 | The admin sets reminder rules per invoice or as a default: for example a first reminder two weeks after the invoice date and repeats such as monthly or quarterly, up to a maximum count. Timelines "two weeks" and "three months" from the meeting are both supported. | M |
| D4 | Same sending, template, sender, window, history and stop-rule machinery as quote follow-ups. Reminders stop when the invoice is marked paid or cancelled. | M |
| D5 | Marking an invoice **paid** is a single click and records who and when. | M |
| D6 | Invoice emails have their own editable template and subject (invoice number plus project or customer name). | M |
| D7 | A view lists overdue invoices by age. | S |

#### E. Creating and updating inquiries (Phase 4)

| ID | Requirement | Pri |
|---|---|---|
| E1 | Create a new inquiry from the Hub: customer (search existing contact), job site, source, role, project type, details, status. | S |
| E2 | The Hub assigns the next inquiry number in the form `YYYY-MMDD-NN`, safely when two people create inquiries at the same time. | S |
| E3 | Change an inquiry's status from the Hub. | S |
| E4 | All writes to Access go through the existing write queue, with retry, "needs review" parking and an audit trail. | S |
| E5 | What the Hub writes must match exactly what the Access forms write (ID-as-text fields, `Recorded_By`, `Project_Info` layout). This needs the form behaviour confirmed first. | S |

#### F. Administration and audit (all phases)

| ID | Requirement | Pri |
|---|---|---|
| F1 | Only a signed-in dashboard admin can see inquiries or change reminder settings. | M |
| F2 | Every change (reminder on/off, frequency change, send now, status change) is logged with who and when. | M |
| F3 | A single master switch **pauses all reminders** immediately (without losing the schedule). | M |
| F4 | Test mode: all reminder emails go to one test address instead of customers. A banner shows while it is on. (Reuses the existing test-mode setting.) | M |

### 6.2 Non-functional requirements

| ID | Requirement |
|---|---|
| N1 | **Fail soft.** If email, Access or the file server is down, timesheets, inventory sync and logins continue unaffected. Undelivered reminders are retried and visible. |
| N2 | **No Access schema changes.** Reminder state, sender profiles, templates and invoices live in the Hub's own SQLite database. |
| N3 | **Exactly-once per due date.** Reminder due dates are stored and marked sent in the same step as queuing the email; a restart cannot duplicate or skip one. |
| N4 | **Single writer.** One scheduler thread, like the existing loops. |
| N5 | **Security.** Mailbox passwords encrypted at rest, never returned by any API, never logged. Admin-only access. Recipient addresses come only from stored contacts or admin entry; no inquiry text can change recipients or headers. |
| N6 | **Performance.** The Inquiries tab loads 3,000+ rows quickly from the mirror (search results in under one second on the Hub PC). Access is never queried per page view. |
| N7 | **Deliverability.** Mail goes out within the provider's limits and respects a configurable daily cap per sender. SPF and DKIM are enabled on the client's domain. |
| N8 | **Time handling.** All schedules use the client's local time zone (US Central) and handle daylight saving changes. |
| N9 | **Reversibility.** Everything can be switched off from the dashboard without removing data. |
| N10 | **Upgrade safe.** Installing the new version over an existing one keeps all reminder data and settings; delivered as an update package with rollback. |
| N11 | **Tested.** New code ships with automated tests, and the packaged app is smoke-tested the way v1.3.0 was (a build that passes unit tests can still fail when packaged). |
| N12 | **Usable.** Same look and behaviour as the existing dashboard tabs; works at phone width; errors shown in plain language beside the control. |

### 6.3 Data the Hub needs to store (sketch, not final)

All in the Hub's SQLite database next to the email tables.

| Table | Purpose | Key fields |
|---|---|---|
| `inquiry_mirror` | Local read copy of inquiries joined to customer and lookup names. | inquiry_id, number, date, status_id/name, source, customer_id/name/email, site name/address, project info, refreshed_at |
| `contact_mirror` (or joined into the above) | Customer emails and names for recipient lookup. | contact_id, name, company, email, type |
| `followup_series` | One reminder series per inquiry. | id, inquiry_id, enabled, frequency, first_due, next_due, sender_profile_id, template_id, max_count, sent_count, stop_reason, created_by, updated_at |
| `reminder_log` | One row per reminder due and what happened. | id, series or invoice id, due_at, outbox_id, status, error |
| `sender_profiles` | Mailboxes the Hub can send from. | id, label, display name, from, reply_to, host, port, security, username, secret ref, daily_cap, is_default, enabled |
| `message_templates` | Admin-editable subject and body per kind (quote follow-up, invoice reminder). | id, kind, name, subject, body_text, body_html |
| `invoices` | Items to chase (Phase 3). | id, invoice_no, contact_id, inquiry_number, amount, invoice_date, due_date, status, paid_at, paid_by |
| `invoice_series` | Reminder rule for an invoice. | id, invoice_id, rule (offsets or frequency), next_due, sent_count, stop_reason |
| `do_not_contact` | Contacts excluded from reminders. | contact_id, reason, added_by, added_at |
| `reminder_settings` | Master switch, sending window, time zone, default cc, subject style. | key, value |

### 6.4 Integration points

| With | How |
|---|---|
| Access (read) | Extend the existing mirror refresh to include inquiries, their lookups and customer contact details. Same 60-second cycle and failure handling. |
| Access (write, Phase 4) | New transaction type through the existing queue and `sync_writer.py`. |
| Email | Reminders go through the existing outbox so retry, de-duplication, test mode and the delivery log are reused. The outbox needs a sender-profile field and per-message recipients. |
| Dashboard | New **Inquiries** tab (list and detail), **Reminders** panel, **Sender mailboxes** panel, **Invoices** tab; nav entry and polling follow the existing pattern. |
| Installer and updates | Delivered as a new version through `.hubpkg`; new tables are created at startup with `CREATE TABLE IF NOT EXISTS`, like the email tables. |
| Other quote/invoice software | Only through the inquiry number and the invoice import route chosen in Q2. |

---

## 7. Proposed phasing

| Phase | Delivers | Done when |
|---|---|---|
| **1. See the pipeline** | Inquiry mirror, Inquiries tab (list, search, filters, detail), customer email shown. | An admin finds any inquiry in under 10 seconds and sees the customer's email; the tab works with Access locked; tests and packaged smoke test pass. |
| **2. Quote follow-ups and sender mailboxes** | Sender profiles, editable template, scheduler, per-inquiry reminders with frequency, stop rules, history, master switch, test mode, due/sent/failed view. | A reminder switched on for a test inquiry is delivered on schedule from the chosen mailbox, is not duplicated after a restart, and stops when the status changes. |
| **3. Invoice reminders** | Invoice import or entry, invoice rules, paid/cancel, templates, overdue view. | An imported invoice produces the agreed reminders and stops when marked paid. |
| **4. Create and update inquiries** | New inquiry form, number generation, status change, queued write to Access. | An inquiry created in the Hub appears correctly in the Access `F_Inquiry_List` form, with a unique number. |

Each phase is shippable on its own as an update package.

---

## 8. Risks and constraints

| Risk | Impact | Mitigation |
|---|---|---|
| Existing 2,899 "Quote Submitted" inquiries get emailed by mistake. | Customers annoyed, reputation damage. | Reminders **off by default**; opt-in only; bulk action limited and previewed; test mode; master switch. |
| Wrong or missing customer email (6% of customers have none). | Reminder not delivered or sent to the wrong person. | Show the address when enabling; block when absent; show failures prominently. |
| Duplicate sends after a restart or update. | Customer gets the same email twice. | Due date stored and marked in one step (N3); tests that restart mid-run. |
| Several sender mailboxes means several stored passwords. | Larger credential exposure. | Encrypt each; write-only; prefer company mailboxes with reply-to over personal ones (see section 9). |
| US commercial email rules (CAN-SPAM) apply to follow-ups to customers. | Legal exposure if ignored. | Accurate From and subject, a physical address and a simple way to opt out in the template, honour "do not contact". To be confirmed with the client; this is not legal advice. |
| Mailbox sending limits and spam filtering. | Reminders blocked or junked. | Daily cap per sender, SPF/DKIM on the domain, sending window, plain text first. |
| Writing inquiries back to Access (Phase 4) can corrupt how the Access forms display data. | Bad data in the system of record. | Last phase; confirm form behaviour first; queue with review; test on a copy. |
| Invoice data lives outside the Hub. | Reminders based on stale or wrong data. | Agree the import route and update frequency (Q2); show "as of" date; paid is one click. |
| One dashboard login today. | Cannot tell which admin changed what. | Log the action with the signed-in user; per-person admin accounts depend on the held unified-login work. |
| Hub PC is a single point of failure. | Reminders stop if it is off. | Existing health signals; a "reminders overdue" warning when the scheduler has not run. |
| Shared database on a network drive. | Mirror refresh can fail when the share is unreachable. | Mirror keeps the last good copy and shows its age; reminders use the mirror and skip safely if it is very stale. |

---

## 9. Design choice to confirm: whose mailbox sends

The owner said reminders are sent "from his mail or company mail", and that there may be several mails.

| Option | How it works | Good | Bad |
|---|---|---|---|
| **A. Company mailbox, admin as reply-to** | A shared mailbox such as `quotes@chicagobifold.com` sends; the admin's address is the reply-to. | One password to protect; replies reach the admin; simple. | Customer sees the company address, not the person. |
| **B. Each person's own mailbox** | Each admin's mailbox is added as a sender profile with its own credentials. | Looks personal; the sent mail may also appear in that person's own mailbox depending on the provider. | One stored password per person; breaks when they change it; more to secure. |
| **C. Mix** | A few company mailboxes plus personal ones where needed. | Flexible. | Most to configure. |

Recommendation: build sender profiles so that A, B and C are all possible, and start with A.

---

## 10. Open questions

| # | Question | Needed for |
|---|---|---|
| Q1 | Which mailboxes will be used, and who owns each (company mailbox names, any personal ones)? | Phase 2 |
| **Q2** | **Where do invoices come from** (which spreadsheet or software), what fields does it have (invoice number, customer, amount, dates), and how should they reach the Hub: import a file, type them in, or something else? How often do they change? | **Phase 3** |
| Q3 | Who are the "admins" who can set reminders: only the owner (`sunil`), or several people? Does the action need to be attributed to each person? | Phase 2 |
| Q4 | Wording of the follow-up email and the invoice reminder (the client's own text), and the signature block. | Phase 2 and 3 |
| Q5 | Subject: inquiry number plus project name, or plus customer name, or both? One setting or per message? | Phase 2 |
| Q6 | Sending window: which days and hours, and which time zone is "local" for each customer? | Phase 2 |
| Q7 | Should reminders also go to a second contact on the same inquiry, or only the customer? Should the admin always be copied? | Phase 2 |
| Q8 | Maximum number of reminders per quote and per invoice, and what happens after the last one (notify the admin)? | Phase 2 and 3 |
| Q9 | Does the physical address and an opt-out line already appear on the client's outgoing quote emails? What should the reminder footer contain? | Phase 2 |
| Q10 | Should existing "Quote Submitted" inquiries from the last 90 days be offered for bulk enabling, or none at all? | Phase 2 |
| Q11 | Quote documents: should a reminder attach or link the quote file, or only refer to the inquiry number? (Quotes come from outside the Hub.) | Phase 2 |
| Q12 | Phase 4: how exactly do the Access forms number a new inquiry and build `Project_Info`? Can someone share the form logic or a few worked examples? | Phase 4 |
| Q13 | Are the old inquiries with no status (119, all from 2021) or broken customer links to be cleaned up in Access, or just flagged in the Hub? | Phase 1 |
| Q14 | Is a Hub setup per customer location expected (more than one client site), or one Hub for this client only? | Design |

---

## 11. Assumptions made in this document

1. The inquiry number is the quote reference; the quote itself lives elsewhere.
2. A reminder is a message to the **customer contact** on the inquiry (`Customer_ID`), not to the job-site contact.
3. "Quote Submitted" (status 5) is the only status where a quote follow-up is meaningful.
4. The Hub PC can reach the mail server on the chosen SMTP port and stays on during business hours.
5. Reminder and invoice data can be kept in the Hub database without being written back to Access.
6. Volume stays small: about 40 new inquiries a month; a few dozen active reminder series at a time.

---

## 12. Appendix — sizing

| Item | Estimate |
|---|---|
| New inquiries | about 40 a month |
| Active quote follow-ups | 50 to 100 at a time if switched on for everything recent |
| Reminder emails at weekly frequency | 50 to 100 a week, roughly 10 to 20 a day |
| Mailbox limit (SiteGround GrowBig) | about 500 an hour: more than 25 times the peak need |
| Mirror size | about 3,200 inquiries and 4,700 contacts: a few MB, refreshed in seconds |
