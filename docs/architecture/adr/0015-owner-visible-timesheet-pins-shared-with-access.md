# ADR-0015: Timesheet PINs are owner-visible and shared with Access, alongside the hash

| | |
|---|---|
| **Status** | Accepted as implemented — **narrows** the PIN-storage guarantee in [ADR-0006](0006-pbkdf2-pins-with-lockout-as-the-primary-defence.md) for timesheet staff; flagged as a security gap ([S-17](../../security/SECURITY.md#7-known-gaps-and-accepted-risks)) |
| **Date** | 2026-11-07 (landed in `d03033b`) |
| **Relates to** | [ADR-0006](0006-pbkdf2-pins-with-lockout-as-the-primary-defence.md), [ADR-0013](0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md) |

This record documents what the code does and the reason the code gives. It is **not** a recommendation to keep it; the trade-off is spelled out so the owner can decide.

## Context

[ADR-0006](0006-pbkdf2-pins-with-lockout-as-the-primary-defence.md) chose PBKDF2 hashing for PINs so that a leaked database does not hand over the PINs. That held for the worker app's
`T_AppUsers.PinHash` and held for the timesheet at the time.

Since then two client needs pulled the other way:

1. **One person, one PIN, one place.** The client's own Access forms authenticate people against `T_Contacts.Password`, and the client asked for the timesheet PIN and the
   Access PIN to be the same thing, kept in step in both directions ([`employees_access.py`](../../../access-hub/employees_access.py): "a change made in one never reached the other").
2. **The owner needs to read a PIN back to a worker** who has forgotten it, and to see who has which access, on the dashboard's *Users → Timesheet Worker Access & PIN* table.

## Decision (as built)

- `timesheet.db` `employees` keeps **both** `pin_hash` (PBKDF2, used to verify a sign-in) **and** `pin` (the 4-digit value in clear).
- When a worker changes their PIN, or an admin sets one, both columns are written (`Timesheet/routes.py` change-pin; `console_routes.py` employees endpoints).
- `employees_access.py` agrees the PIN with Access `T_Contacts.Password` **in both directions**, once a minute. Only a 4-digit value is ever taken from Access's `Password` field; other shapes the old Access forms use (for example `FT1234`) are left untouched. Whichever side *changed* since the last agreement wins; if both changed, Access wins.
- A new PIN is refused if another worker already has it (HTTP 409 "already in use by someone else").
- The console employees list returns the clear PIN, and the CSV/Excel exports include a `PIN` column (the PDF export omits PIN and password columns).
- Sign-in still verifies against the hash, and lock-out still applies (5 failures / 10 minutes by default, now editable on the dashboard).

## Consequences

**Positive** — one PIN across the timesheet and the client's Access forms; the owner can help a worker without a reset flow; a Hub-PC loss does not lose PINs (they are in Access).

**Negative / accepted**
- **PINs exist in clear text in three places**: `timesheet.db`, Access `T_Contacts.Password`, and any CSV/Excel export of the employees or users list. Anyone with read access to the Access file, to the Hub's data folder (which the installer makes writable by every local user — [S-16](../../security/SECURITY.md#7-known-gaps-and-accepted-risks)), or to a saved export learns every worker's PIN. The PBKDF2 hash no longer protects the value it was chosen to protect.
- **The "already in use" refusal is a PIN-guessing oracle.** A signed-in worker can try values and learn which 4-digit PINs belong to *someone*, cutting the space an attacker must search for that person from 10 000 toward the number of distinct PINs in use.
- The admin-unlock password is a separate secret and **is** stored only as a hash.
- A four-digit PIN shared with the Access front-end inherits whatever that front-end's users can see.

## Options the owner could choose between (not decided here)

| Option | Effect |
|---|---|
| Keep as is, restrict the folder and the Access file permissions, never email exports | Cheapest; relies on perimeter controls ([Security checklist](../../security/SECURITY.md#8-go-live-hardening-checklist)). |
| Stop storing `pin` in the Hub; keep the hash only; show the PIN once at set/reset time | Removes one clear-text copy and the console/export exposure; the owner can no longer read a forgotten PIN back, only reset it. |
| Also stop writing `T_Contacts.Password` from the Hub | Removes the Access copy; the client's Access forms and the timesheet would no longer share a PIN. |
| Drop the uniqueness rule | Removes the oracle; two workers may then share a PIN, which the name-plus-PIN sign-in tolerates. |

## Evidence

`Timesheet/db.py` (`employees.pin`, `pin_hash`), `Timesheet/routes.py` (`/auth/change-pin`), `access-hub/employees_access.py`, `console_routes.py` (`/api/dashboard/employees`),
`access-hub/golden_exports/employees.csv` and `users.csv` (the exported columns); `test_admin_user_routes.py`, `test_console_admin.py`.
