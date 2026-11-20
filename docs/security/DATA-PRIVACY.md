# Data privacy and personal-data inventory

| | |
|---|---|
| **Status** | Current — verified against the code on 2026-11-20 (through `464b8c1`) |
| **Audience** | The owner, the client's legal/HR contact, a security or procurement reviewer |
| **Companion docs** | [Security](SECURITY.md) · [Access control and roles](ACCESS-CONTROL-AND-ROLES.md) · [Data architecture](../architecture/DATA-ARCHITECTURE.md) · [Integrations](../architecture/INTEGRATIONS-AND-DEPENDENCIES.md) · [Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md) |
| **What this is not** | An engineering inventory of what personal data the system holds, where, who can reach it and how long it stays. It is **not legal advice**, and no compliance with any statute is claimed. The client's counsel decides which laws apply. |

---

## 1. Who the data is about

| Data subject | Relationship | Main systems |
|---|---|---|
| **Employees and shop workers** | Employer / worker | Hub, Timesheet app, Access |
| **Customers and prospects** | Quotes and follow-ups | Hub, hosted follow-up page, mail provider, Access |
| **Vendors and other contacts** | Suppliers, job-site contacts | Hub Contacts module, Access |
| **Administrators** | The owner and anyone with console access | Hub, `hub.env` |

## 2. What is held, and where

| Category | Data | Subjects | Held in | Visible to |
|---|---|---|---|---|
| **Identity** | Name; login name; 4-digit PIN (hash **and clear text** for timesheet staff — [S-17](SECURITY.md#7-known-gaps-and-accepted-risks)) | Employees | Access `T_AppUsers`, `T_Contacts`; `timesheet.db` | Owner (console), anyone with the Access file |
| **Work time** | Hours by day, job, service item, notes; weekly sign-off; clock-in/out times | Employees | Access `T_TimeSheet*`, `T_EmployeeClocking`, `T_Timesheet_Weeks`; `timesheet.db` | The worker; others per [role](ACCESS-CONTROL-AND-ROLES.md) |
| **Leave** | PTO and sick days, requests, approvals, balances, reasons | Employees | Access `T_Timeoff_*`; `timesheet.db` | The worker; managers |
| **Employment details** | Joining date, probation days, previous service years (drive PTO accrual); access level and per-worker overrides | Employees | Access `T_Contacts`, `T_Timesheet_Access*` | Owner; managers |
| **Contact details** | Name, company, job title, business/direct/mobile phone, fax, email, web page, postal address, ZIP, country | Customers, vendors, employees | Access `T_Contacts`; `mirror.db` (contacts table) | Owner (Contacts module) |
| **Commercial / financial** | Tax status, payment terms, credit limit, notes | Customers, vendors | Access `T_Contacts` | Owner |
| **Documents about a person** | Files attached to a contact (25 MB limit, allow-listed types) | Customers, vendors | Access share, `Contact` folder per contact id; row in `T_ContactDocAttachments` | Owner; anyone with share access |
| **Quotes and enquiries** | Inquiry number, project details, job-site address, status, source, role | Customers | Access `T_Inquiry` (+ lookups); `mirror.db` | Owner |
| **Follow-up answers** | Chosen option, reasons, free-text note (up to 1 000 characters), time, inquiry id; `Customer_Response_A/B/Date`; `Do_Not_Contact` | Customers | Hosted page (transiently), Access `T_Inquiry`, `T_Followup_*` | Owner |
| **Communications** | Email recipients, subjects and bodies; send log; sender profiles | Customers, employees | Access `T_Email_Outbox`, `T_Followup_SendLog`; queue DB | Owner; the mail provider |
| **Credentials and secrets** | Dashboard password; SMTP password; follow-up keys | Administrators | `hub.env`; Access `T_Email_Secrets` (DPAPI) | Hub PC administrators |
| **Operational records** | Queue rows (employee name, time, payload); sync log; `hub.log` | Employees | Queue DB; `logs\` | Hub PC administrators |
| **Device-side data** | Pending submissions; offline sign-in verifier | Employees | The phone (AsyncStorage) | The device holder |

No biometric data, government identifiers, payment-card data or health data are collected. **Leave reasons and sick-leave records can be sensitive** and are held with the same protections as hours.

## 3. Who else receives personal data

| Recipient | What | Why | Notes |
|---|---|---|---|
| **Mail provider** | Recipient addresses, subjects, bodies of every email | Delivering alerts and follow-ups | Chosen by the client; the Hub stores no copy beyond the outbox. |
| **Netlify** (hosted follow-up page) | Inquiry id, chosen option, reasons, free-text note, timestamp; hashed duplicate-detection keys | Letting a customer answer without exposing the Hub | Answers are deleted when the Hub acknowledges them. **The `dup-<hash>` records the page writes to suppress double-clicks are not deleted** by the code (`answer.mjs`); they hold a hash of the answer, not the answer. The hosting region is not recorded in the repository. |
| **Google Maps** | The contact's address, in a URL the *user's browser* opens | A convenience button | The Hub itself sends nothing. |
| **QuickBooks** | Employee names and hours | Payroll, by a person importing a file | No live connection. |
| **Microsoft (Access, Windows)** | None by the Hub | — | The Hub makes no telemetry or analytics calls. |

## 4. Purposes (as built)

Operating the shop (inventory and requisitions), recording and paying working time, administering leave, quoting and following up with customers, and keeping the company's contact records.
There is no profiling, advertising, resale or analytics use in the code.

## 5. Retention

| Data | Retention today | Mechanism |
|---|---|---|
| Access business and timesheet records | Per the client's own policy; the Hub never deletes them | Access |
| Queue rows | `synced` > 90 days and `discarded` > 30 days *can* be purged; `pending` and `needs_review` are never purged. **Nothing schedules the purge** ([Roadmap R-9](../ROADMAP.md)) | `queue_maintenance.py` |
| Email outbox and send log | **No automatic retention** found in the code; rows accumulate in Access | — |
| Customer answers on Netlify | Deleted on acknowledgement; `dup-<hash>` records persist | `pull.mjs` |
| `hub.log` | Rotating, 5 MB × 10 files | `logging_setup.py` |
| Service output logs | Rotated at 10 MB | NSSM |
| Update backups | Per-version snapshot folders under `updates\`; pruned by the updater | `hub_update` |
| Database-upgrade and merge backups | Left beside the database by design; **not pruned** | `upgrade_database.py`, `merge_databases.py` |
| Device outbox | Until acknowledged by the Hub | `outbox.ts` |
| Deactivated workers | Kept (history stays with the person); signing in is disabled | `employees_access.py` |

## 6. Handling a request about a person

The Hub has **no built-in "export everything about this person" or "erase this person" function.** What the code does provide:

| Need | What exists | Limit |
|---|---|---|
| Find a customer's or worker's records | Contacts search; inquiry search; timesheet and clock exports (CSV/Excel/PDF) | Spread over several tables; no single report |
| Stop contacting a customer | *Please do not follow up again* answer, `Do_Not_Contact` flag on the inquiry, and the do-not-contact list (`/api/inquiries/do-not-contact`) | Applies to reminders; it is a suppression list, not erasure |
| Deactivate a worker | Contacts / employee deactivate; sign-in disabled | History is retained |
| Delete a contact | A hard delete is **refused while any of about 37 places still reference it** (orders, follow-ups, time off, weekly timesheets, documents…) | Deliberate, to protect the record; a referenced contact can only be deactivated |
| Delete a document | Contacts card → Documents → delete | Removes the file and its row |

A request that needs erasure therefore becomes a **manual task for the owner** across Access, `timesheet.db`, `mirror.db` (rebuilds from Access), the outbox and any exports already made. Document the procedure with the client's counsel before relying on it.

## 7. Safeguards and gaps

| Safeguard | Where described |
|---|---|
| Access limited by role, enforced server-side | [Access control and roles](ACCESS-CONTROL-AND-ROLES.md) |
| Secrets encrypted or hashed where the design allows | [Security §4, §6](SECURITY.md#4-controls-in-place) |
| Customer-facing page separate from the Hub; no inbound traffic to the shop | [ADR-0014](../architecture/adr/0014-hosted-follow-up-page-with-outbound-pull.md) |
| Unsubscribe is honoured and POST-only (a mail scanner cannot unsubscribe anyone) | [ADR-0014](../architecture/adr/0014-hosted-follow-up-page-with-outbound-pull.md) |
| Test mode redirects every outbound email to one address until go-live | [Runbook](../RUNBOOK.md), [Go-live checklist](../GO-LIVE-CHECKLIST.md) |

| Gap | Effect | Ref |
|---|---|---|
| Clear-text PINs in Access, the Hub's database and exports | Anyone with those files learns every PIN | [S-17](SECURITY.md#7-known-gaps-and-accepted-risks) |
| The Hub's data folder is writable by every local user | Local users can read the dashboard password and edit data | [S-16](SECURITY.md#7-known-gaps-and-accepted-risks) |
| No encryption in transit on the LAN by default | Names and PINs cross the LAN in clear | [S-9](SECURITY.md#7-known-gaps-and-accepted-risks) |
| No retention schedule for the outbox, merge or upgrade backups | Personal data accumulates indefinitely | This document |
| No person-level export or erase | Requests are manual | §6 |
| Device storage is unencrypted | A lost phone carries unsent entries and the offline verifier | [S-14](SECURITY.md#7-known-gaps-and-accepted-risks) |
| Third-party hosting region and account ownership not recorded | Cannot answer "where is the data?" for Netlify | [S-21](SECURITY.md#7-known-gaps-and-accepted-risks) |

## 8. Questions for the client's counsel

1. Which employment and consumer-privacy laws apply to the workers' time, leave and PIN data, and to customers' contact details?
2. Do the quote follow-up emails count as commercial email, and does the current unsubscribe wording and sender identification meet the rules for them?
3. What retention period applies to timesheets, leave records, customer contact data and email logs?
4. Is a data-processing agreement needed with Netlify and with the mail provider, and in which region may the data be held?
5. What is the procedure, owner and deadline for a person's access or deletion request?
