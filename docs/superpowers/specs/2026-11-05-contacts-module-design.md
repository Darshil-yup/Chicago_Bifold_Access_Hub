# Contacts module — design

Date: 2026-11-05. Status: approved in chat; access section corrected 2026-11-05. Source-only; no update package until asked.

## Goal

Show the whole Access contact list (`T_Contacts`) in the Hub and let the owner add, edit, deactivate, restore and (when safe) delete contacts. Access stays the system of record.

## What the scan of Access found (dev copy, read-only)

- `T_Contacts`: 3,406 rows, 35 columns: ID, Contact Type, Company, First/Middle/Last Name, Job Title, Cert Contractor, Business Phone, Extension, Direct Phone-1/2, Mobile Phone-1/2, Fax Number, E-mail Address, Web Page, Address-1/2, City, State, ZIP, Country, Tax Status, Payment Terms (integer, points at `T_PaymentTerms`), Credit Limit, Notes, ProfilePicture, Documents, DateCreated, DateModified, Active, CreatedBy, ModifiedBy, Password.
- Lookups: `T_ContactType` (19 types), `T_CustomerRole` (4), `T_USStates` (50), `T_Zip` (42,724: Zip, Primary_City, State, County), `T_PaymentTerms` (20).
- Mix by type: Job-Location 2,237; Customer-Glazing Contractor 515; General Contractor 212; Building Owner/Tenant 160; Architect 123; Vendor 81; Employee 25; Manufacturer 20; Job-Shipping 13; Company-Shipping 7; Customer 5; Company-Billing 4; None 4. 2,358 rows have no email.
- The table is shared: timesheet `Employee_ID` and `Project_ID` point at it, the mirror reads vendors from it, `employees_access.py` stores sign-in PINs in `Password` and syncs `Active`, and `resolvers.py` auto-inserts minimal Job-Location rows.

## Decisions (made with the owner)

1. **Delete** = set `Active` false. A real delete is allowed only when nothing references the contact, and asks for confirmation.
2. **Access:** owner only, as a tab on the owner dashboard (shared dashboard password, same as Inquiries, Jobs and PTO). The dashboard has no per-person accounts, so there is no office/admin split; the owner sees everything, including credit limit and Employee contacts. Timesheet workers and mobile-app tokens get 401. Corrected 2026-11-05 after finding the dashboard has only the owner login.
3. **First version:** address checks (ZIP fills city/state), duplicate warning, required fields by type, CSV export. Left out: profile picture, documents, Google Maps lookup, links to quotes and jobs.
4. **Storage:** Approach 1. Read from a mirror copy refreshed about every minute; write straight to Access, then re-read the row. If Access is unreachable the save fails; nothing is queued.

## Data

The mirror gets a `contacts` table with every `T_Contacts` column except `Password`, `ProfilePicture` and `Documents`, plus copies of the type list, payment terms and states. `T_Zip` stays in Access and is queried one ZIP at a time.

## Files (all new unless noted, in `access-hub/`)

- `contacts_access.py`: all Access work, in the style of `employees_access.py`: insert, update, deactivate, restore, referenced check, duplicate check, ZIP lookup.
- `contact_routes.py`: endpoints under `/api/dashboard/contacts`, behind `dashboard_auth.require_dashboard`.
- `mirror/` (modified): the new table and its refresh step.
- Navigation and a Contacts tab in the dashboard (modified).
- Nothing in the timesheet code changes.

## Endpoints

| Method and path | Purpose |
|---|---|
| `GET /api/dashboard/contacts` | List with search, type, state, active filter, paging, sorting |
| `GET /api/dashboard/contacts/{id}` | One contact, never the password |
| `POST /api/dashboard/contacts` | Add |
| `PUT /api/dashboard/contacts/{id}` | Edit |
| `POST /api/dashboard/contacts/{id}/deactivate`, `/restore` | Soft delete and undo |
| `DELETE /api/dashboard/contacts/{id}` | Real delete; 409 when referenced |
| `GET /api/dashboard/contacts/lookup/zip/{zip}` | City and state from `T_Zip` |
| `GET /api/dashboard/contacts/export/csv` | CSV of the current filters |
| `GET /api/dashboard/contacts/meta` | Types, states, payment terms for the form |

## Server rules

- **Required fields:** customer or vendor needs a company name; a person needs a first or last name. Job-Location rows may stay minimal.
- **Duplicates:** same company name and type, or same email, returns 409 with the matches. `force=true` saves anyway.
- **Conflicts:** an edit sends back the `DateModified` it loaded. The save is refused if the row changed since; the message names who changed it.
- **Employee contacts:** visible to the owner. The Hub never edits the PIN here. Deactivating an Employee contact that is an active timesheet worker needs a confirmation, because the existing sync will lock that worker out.
- **Stamping:** every write sets `DateModified` and `ModifiedBy` ("Hub (owner)"); new rows also set `DateCreated` and `CreatedBy`.
- **Referenced check:** looks at timesheet entries and job links, quotes and inquiries, purchase documents, vendor lists and Employee contacts. If any lookup fails or Access is unreachable, the answer is "referenced" and the hard delete is refused.
- **Writes are narrow:** only `INSERT` and `UPDATE` on named columns of `T_Contacts`, plus the guarded `DELETE`. `Password`, `ProfilePicture` and `Documents` are never touched.
- After a write the single writer connection re-reads the row (see memory: Access read-cache gotcha).

## Screen

A Contacts tab on the owner dashboard.

- List: search over company, name, email, phone and city; filters for type (grouped), state and Active/Inactive/All (default Active); columns Company, Name, Type, Phone, Email, City/State, Active; paging, sorting, "last synced" time, Export CSV, Add contact.
- Clicking a row opens a side panel with groups: Identity, Phones, Email and web, Address, Business, Notes. Read first, Edit switches to a form. Deactivate and Restore buttons. "Delete permanently" appears only when nothing references the contact; otherwise a note says why.
- ZIP of five digits fills city and state; an unknown ZIP is a soft warning. State is a dropdown. Phone and email get shape checks, not a forced format.
- Duplicate dialog lists matches with "Open existing" and "Save anyway". Conflict dialog names who changed the row.

## Safety and testing

- Tests never touch a real Access file: they follow the existing conftest rule (paths at `D:\HubDev`, write-through off). Unit tests use a fake Access backend; a few integration cases use the dev copy only.
- Unit tests: required fields, duplicates, conflict check, ZIP lookup, CSV (no password column), dashboard gate (no session gets 401), referenced check failing safe.
- Route tests go through the real FastAPI app. A refresh test checks the mirror copies the right columns and none of the excluded ones.
- Full Hub and Timesheet suites run before reporting.
- No writes to the live `Z:` database while building.

## Rollout

Source-only. No database change is needed because `T_Contacts` already has every column. Release notes and the update package wait until the owner asks.

## Open items to flag when built (not decided here)

- Whether to add a Contacts row to the client's access-level sheet.
- Whether the 4 contacts with type "None" should be fixed in Access.
