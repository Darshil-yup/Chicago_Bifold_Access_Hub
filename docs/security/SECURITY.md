# Security

| | |
|---|---|
| **Status** | Current — verified against the code on 2026-11-20 (through `464b8c1`). Supersedes the 2026-10-08 assessment: S-0 is partly mitigated, S-11 is reduced, and S-17 to S-22 are new. |
| **Audience** | Engineers, the owner/administrator, anyone reviewing the system for a client |
| **Companion docs** | [Access control and roles](ACCESS-CONTROL-AND-ROLES.md) · [Data privacy](DATA-PRIVACY.md) · [Architecture](../architecture/ARCHITECTURE.md) · [Integrations](../architecture/INTEGRATIONS-AND-DEPENDENCIES.md) · [API reference](../api/API-REFERENCE.md) · [Configuration](../operations/CONFIGURATION-REFERENCE.md) · [Roadmap](../ROADMAP.md) |
| **Certification** | None claimed. This is an engineering assessment, not an audit or attestation. |

---

## 1. Posture in one paragraph

The Hub is designed for a **trusted shop LAN**, and it still has **no inbound path from the internet**. One component does live on the internet: the **hosted customer follow-up page**
([ADR-0014](../architecture/adr/0014-hosted-follow-up-page-with-outbound-pull.md)), which the Hub reaches only by calling out to it. Its strong points are the write path (validated, queued, idempotent, single-writer),
worker-app PIN storage (salted PBKDF2 with lockout), the email subsystem (encrypted secrets, header-injection hardening, signed purpose-bound links), the public page's hardening, and an
updater that verifies and rolls back. Its weak points have two sources. First, authentication on the **worker-facing API is issued but not yet enforced**
([ADR-0010](../architecture/adr/0010-staged-enforcement-of-worker-auth.md)), so the LAN boundary does work the application does not yet do for itself. Second, since 1.6.22 the Hub's
**configuration and records live in Access** ([ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)) and **timesheet PINs are kept in clear text and shared with Access**
([ADR-0015](../architecture/adr/0015-owner-visible-timesheet-pins-shared-with-access.md)), so the Access file's permissions and the Hub PC's data folder are now part of the security perimeter.
Read [section 7](#7-known-gaps-and-accepted-risks) before putting the Hub anywhere a stranger can reach port 8000.

## 2. Assets and trust boundaries

```mermaid
flowchart LR
    subgraph Untrusted["Untrusted"]
        NET["Anything that can reach port 8000<br/>(guest Wi-Fi, other VLANs, a stranger on the LAN)"]
        CUST["Customers and the open internet"]
    end
    subgraph Hosted["Third party - Netlify"]
        PAGE["Hosted follow-up page<br/>FOLLOWUP_SECRET, FOLLOWUP_PULL_KEY<br/>holds answers transiently"]
    end
    subgraph Trusted["Shop LAN"]
        DEV["Worker devices"]
        ADM["Owner browser"]
    end
    subgraph HubPC["Hub PC - trust boundary"]
        API["Hub API :8000"]
        ENV["hub.env<br/>dashboard password, follow-up keys"]
        DBS[("queue / mirror / timesheet DBs<br/>PIN copies, cached settings")]
    end
    ACC[("Access<br/>records, settings, PINs, email, roles")]
    SMTP["Mail provider"]

    NET -. "reachable if firewall / network allows" .-> API
    CUST --> PAGE
    API -->|"outbound pull, Bearer key"| PAGE
    DEV --> API
    ADM --> API
    API --> DBS
    API <--> ACC
    API --> SMTP
```

| Asset | Why it matters | Where |
|---|---|---|
| Access business data (inventory, MTO, receiving, hours, punches) | The system of record; falsified rows reach payroll and purchasing | `DBMS_be.accdb` |
| Pending transactions | Work not yet in Access | `pending_transactions.db` |
| PIN hashes | Account takeover | `T_AppUsers.PinHash`, `timesheet.db` `pin_hash` |
| **PINs in clear text** (timesheet staff) | Account takeover; the client's Access forms also use them | `timesheet.db` `pin`, Access `T_Contacts.Password`, CSV/Excel exports ([S-17](#7-known-gaps-and-accepted-risks)) |
| Hub configuration and permissions | Changes who is alerted, who may edit what, and the admin-unlock hash | Access `T_Hub_Settings`, `T_Email_*`, `T_Timesheet_Access*` ([S-19](#7-known-gaps-and-accepted-risks)) |
| Follow-up secrets | Forge customer answers; read or delete pending answers | `hub.env` and the Netlify environment (`FOLLOWUP_SECRET`, `FOLLOWUP_PULL_KEY`) |
| Contact documents | Customer files | The Access share, folder `Contact` per contact id |
| Dashboard password and signing secrets | Full owner control | `hub.env`, process environment |
| SMTP credentials | Send mail as the company | Access `T_Email_Secrets` (DPAPI-encrypted for the Hub PC) |
| Customer names, emails, quote answers | Personal data | Access, `mirror.db`, the hosted page (transiently) — see [Data privacy](DATA-PRIVACY.md) |
| Update packages | Code that runs elevated | `.hubpkg` files |

## 3. Authentication and authorisation

The full actor table, the role x resource permission matrix, the weekly sign-off rules and the lock-out settings are in
**[Access control and roles](ACCESS-CONTROL-AND-ROLES.md)**. Per-endpoint auth classes: [API reference](../api/API-REFERENCE.md). Token formats and lifetimes: [ADR-0005](../architecture/adr/0005-stateless-signed-tokens-for-sessions.md).

In brief: the **owner** has a single console login; **workers** sign in with a name and 4-digit PIN (the worker app against `T_AppUsers`, the timesheet against `timesheet.db`); the timesheet then applies a
*role x resource x permission* table (Employee, Supervisor, Accountant, Sales, Data Entry, Admin) held in Access and editable per worker; **email recipients** and **customers** act only through signed,
purpose-bound links.

Scoping is enforced on the server on every request: a worker is pinned to their own record unless their access level allows others', and the role is re-read from `timesheet.db` on each call rather than
trusted from the token (except an `admin` token).

## 4. Controls in place

| Area | Control | Evidence |
|---|---|---|
| PIN storage | PBKDF2-SHA256, 200 000 iterations, per-user salt; silent upgrade of legacy hashes | `hub_auth.py`, `test_hub_auth.py` |
| Brute force | Lockout: 5 failures → 15 min (app users); 5 → 10 min by default for timesheet staff, now **editable on the dashboard** (`ts_lock_max_failures`, `ts_lock_minutes`) and releasable by the owner; separate counters per store; also on admin unlock and PIN change | `login_throttle.py`, `Timesheet/auth.py`, `admin_unlock_routes.py`, `test_login_throttle.py` |
| Enumeration | Identical error for unknown name and wrong PIN; disabled state revealed only after a correct PIN | `auth_routes.py`, `Timesheet/routes.py` |
| Fail closed | Empty PIN or absent hash never matches | `hub_auth.verify_pin` |
| Token integrity | HMAC-SHA256, constant-time comparison, expiry checked | `worker_auth.py`, `dashboard_auth.py`, `Timesheet/auth.py` |
| Session hygiene | Console cookie `HttpOnly`, `SameSite=Lax`; `no-store` on `/dashboard`; timesheet token in `sessionStorage` only; clock terminal retains nothing and clears its fields | `main.py`, `timesheet.html` |
| Input validation | Pydantic models on every body; payload must be a JSON object; hours bounded (0–24/day); open-redirect guard on `next=` | `schemas.py`, `Timesheet/timesheets.py`, `main._safe_next` |
| SQL | Parameterised queries throughout; the one dynamic identifier (`supersede_field`) is checked against an allow-list | `database.py` |
| Email | CR/LF stripped from headers; recipient validation; DPAPI-encrypted secrets; write-only password API; test-mode redirect | `mailer/security.py`, `smtp_provider.py` |
| Signed links | HMAC-SHA256 token binds the id, expiry and a **purpose** (`quote-response`, `time-off`) so a token for one use cannot be replayed on another; verified in constant time | `mailer/action_token.py`, `followup/site/lib/shared.mjs` |
| Public follow-up page | 8 000-byte body cap; honeypot; allow-listed reasons only; 1 000-char note; 10-minute duplicate window; POST-only recording (mail scanners cannot unsubscribe anyone); `X-Frame-Options: DENY`, `nosniff`, `no-referrer`, `noindex`, strict CSP, `no-store`; the Hub pulls outbound and never accepts customer traffic | `followup/site/`, `quote_response_routes.py`, `followup_pull.py` |
| Contact documents | Owner session only; extension allow-list; 25 MB limit; path-traversal checks; inline viewing limited to pdf/png/jpg/gif/txt/csv | `contact_documents.py`, `contact_routes.py` |
| Exports | PIN and password columns omitted from PDF; XLSX stores text as strings (never formulas); PDF capped at 1 500 rows, Excel at 200 000 | `export_formats.py` |
| Exactly-once customer answers | An answer's id is recorded before it is acknowledged, so a lost acknowledgement cannot apply it twice | `followup_pull.py` |
| Data minimisation | `/health` has no personal data; employee list on the sign-in screen is console-only; the Hub makes no analytics or telemetry calls | `main.health`, `auth_routes.list_employees` |
| Write integrity | Pre-validation before any Access write; atomic header+detail; rollback; idempotency | `sync_writer.py`, `sync_runner.py` |
| Supply chain (delivery) | Update packages hash-verified; no downgrade; snapshot + rollback; installer checks the ACE redistributable's size and Microsoft signature | `hub_update/`, `build.ps1 -RequireDriver` |
| Secrets in git | `.env`, `*.db`, `production/`, `dist/`, `build/` ignored | `.gitignore` |
| Test isolation | Tests cannot touch the dev or live Access file | `conftest.py` |
| Database upgrade safety | Preview by default; refuses while the file is open; backup beside the file; verify; restore on failure; idempotent | `deploy/database-changes/upgrade_database.py`, `hub-db-upgrade.exe` |
| Data merge safety | Copies only rows the main database lacks; preview, typed `YES`, backup, re-check, never overwrites or deletes | `deploy/database-changes/merge_databases.py` |

## 5. Threat model (STRIDE, scoped to the Hub)

| # | Threat | Category | Likelihood on a trusted LAN | Mitigation today | Residual |
|---|---|---|---|---|---|
| T1 | A device on the LAN forges a requisition/inventory change | Spoofing / Tampering | Medium | Token is issued; **not enforced** | **High** until `REQUIRE_WORKER_AUTH=1` (S-1) |
| T2 | Guessing the owner's console password | Spoofing | Medium | Minimum 6 characters at setup | **High** — no lockout (S-5) |
| T3 | Guessing a worker's 4-digit PIN | Spoofing | Medium | Lockout per name | Medium — per-name, not per-source (S-12) |
| T4 | Sniffing PINs/tokens on Wi-Fi | Information disclosure | Low–Medium | None by default | Medium — plain HTTP (S-9) |
| T5 | Using the known default timesheet admin password | Elevation of privilege | **High** if unchanged | None | **High** (S-0) |
| T6 | A tampered update package | Tampering | Low | Hash check | Medium — integrity only (S-13) |
| T7 | A stolen worker phone | Information disclosure | Medium | Offline verifier is salted and expires | Low–Medium (S-14) |
| T8 | Someone forwards an approval email | Repudiation / EoP | Low | 7-day expiry, signed | Low–Medium (S-10) |
| T9 | Hub PC failure or disk loss | Denial of service | Medium | Durable queue; device outbox | Medium — backup gaps (S-11) |
| T10 | Access file corrupted by a rogue writer | Tampering / DoS | Low | Single writer; share permissions | Low |
| T11 | Mail outage blocks work | DoS | Medium | Fail-soft notify; durable outbox | Low |
| T12 | Repudiation — "I never changed that" | Repudiation | Medium | Queue rows keep employee, time and payload; sync log; email log | Low–Medium — not tamper-evident |
| T13 | A local user on the Hub PC edits `hub.env` or the databases | Tampering / Elevation | Low on a dedicated PC | None — folder is `users-modify` | Medium (S-16) |
| T14 | Someone with the Access file (or a saved export) reads every worker's PIN | Information disclosure | Medium | Folder and share permissions; PDF omits PINs | **Medium–High** (S-17) |
| T15 | A signed-in worker learns which 4-digit PINs are in use | Information disclosure | Medium | None | Low–Medium (S-18) |
| T16 | A person who can edit Access tables changes alert recipients, access levels, lock-out rules or the admin-unlock hash | Tampering / EoP | Low–Medium | Share and file permissions only | Medium (S-19) |
| T17 | A CSV export opened in Excel runs a formula typed by a worker or customer | Tampering | Low | XLSX is safe; CSV is not guarded | Low–Medium (S-20) |
| T18 | `FOLLOWUP_SECRET` or `FOLLOWUP_PULL_KEY` leaks, or the Netlify account is taken over | Spoofing / Info disclosure | Low | Dedicated keys; answers held only until collected; signed links | Medium (S-21) |
| T19 | A forwarded quote email changes a quote's follow-up schedule | Spoofing | Low–Medium | Link bound to one inquiry id; 120-day expiry | Low–Medium (S-21) |
| T20 | A malicious file is uploaded as a contact document | Tampering | Low | Owner-only; allow-list; size limit; path safety | Low (S-22) |

## 6. Secrets management

| Secret | Stored | Set by | Rotation |
|---|---|---|---|
| Dashboard password | `hub.env` (`DASHBOARD_PASSWORD`) | First-run wizard | Re-run the wizard (Start menu). **Also invalidates every console cookie and, when no other secret is set, every worker token** — they are signed from it. |
| Dashboard signing secret | `DASHBOARD_SECRET` env, else a random key file `hub_session.key` beside the queue database (when a password is set), else random per start | optional | Change the env value; sessions end. |
| Worker-token secret | `HUB_SECRET`/`SECRET_KEY` if present in config, else the dashboard password, else a built-in string | — | Follows the dashboard password. |
| Timesheet token key | `timesheet.db` `settings.session_secret` (minted on first use) | automatic | Delete the row; every timesheet session ends. |
| Timesheet admin-unlock password | Hash in Access `T_Hub_Settings` (`ts_admin_password_hash`) and `timesheet.db` `settings.admin_password_hash` | Dashboard (new), else the importer (`--admin-password`), else the workbook's cell, else a built-in default | Set a new one on the dashboard; **the shipped seed still carries the default** — see S-0. |
| Per-user PINs | App users: PBKDF2 hash in `T_AppUsers`. Timesheet staff: PBKDF2 hash **and a clear-text copy** in `timesheet.db`, mirrored to Access `T_Contacts.Password` | Admin (console) / user | Console "reset PIN"; user "change PIN". See S-17. |
| SMTP password | Access `T_Email_Secrets`, DPAPI-encrypted for the Hub PC | Email page | Re-enter on the Email page. Unreadable if the Windows account or PC changes. |
| `FOLLOWUP_SECRET` | `hub.env` and the Netlify environment (must match) | *Access Hub Manager → Follow-up keys*, or `Set-FollowupKeys.bat` | Change both sides together; **links already emailed stop verifying** (they live up to 120 days). |
| `FOLLOWUP_PULL_KEY` | `hub.env` and the Netlify environment (must match) | as above | Change both sides together; the Hub stops collecting until they match. |
| ACE / Access share account | Windows service account (`nssm ObjectName`) | Installer wizard | Re-run the wizard. |

## 7. Known gaps and accepted risks

Ordered by severity. Each has an identifier used elsewhere in these docs. The fix column is what would close it; the
[Roadmap](../ROADMAP.md) tracks them as work items.

| ID | Severity | Gap | Evidence | Fix |
|---|---|---|---|---|
| **S-0** | **High** — *partly mitigated* | **The shipped timesheet seed carries the workbook's known default for the admin-unlock password.** The owner can now set a new one on the dashboard (`admin_unlock_routes.py`, stored as a hash in Access `T_Hub_Settings`), but the bundled installer seed (`deploy/installer/seed/timesheet.db`) still verifies against the original default (re-checked read-only on 2026-11-20), nothing in the installer or wizard prompts for a change, and the value is documented in this repository. Until changed, anyone who can sign in as a timesheet worker can unlock admin. | Hash check of the seed; `Timesheet/import_workbook.py`; `admin_unlock_routes.py` | Generate a random value per install (or require one in the wizard) and show it once; until then **change it on every client**. |
| **S-1** | **High** (trusted LAN: accepted) | **Worker API writes are not authenticated.** While `REQUIRE_WORKER_AUTH` is off, anyone reaching port 8000 can `POST /api/queue` (committed to Access by auto-sync) and `POST /api/inventory/update_row`. | `worker_auth.current_worker`; ADR-0010 | Confirm the deployed bundle sends the token, decide the offline-replay/expired-token behaviour, set `REQUIRE_WORKER_AUTH=1`. |
| **S-2** | Medium | `PATCH /api/queue/{id}/mark-synced` and `POST /api/heartbeat` have **no auth dependency**. `mark-synced` sets the legacy `synced` flag without changing `status`; the sync worker selects on `status`, so the row is still written, but the flag and status then disagree and `?synced=true` lists the row as done. | `main.py`; `sync_runner` selects `status = 'pending'` | Require the console session (or remove — the sync path no longer needs it). |
| **S-3** | Medium | **The installer opens TCP 8000 on all network profiles** (`profile=any`), contradicting `NETWORK_SETUP.md` and the PowerShell path, which restrict to Domain and Private. On a laptop or a PC that lands on a Public profile the Hub is exposed more widely than documented. | `AccessHub.iss` firewall `Run` entry vs `deploy/install.ps1` | Use `profile=domain,private`, or scope `remoteip=localsubnet`. |
| **S-4** | Medium | **Built-in fallback secrets.** Worker and action tokens fall back to a hard-coded string when no password/secret is configured; `LEGACY_PIN_SECRET` defaults to a published value; the email-secret dev fallback is a fixed key. The wizard forces a dashboard password, so the fallback is a developer/misconfiguration path, not the normal one. | `worker_auth._secret`, `mailer/action_token._secret`, `config.LEGACY_PIN_SECRET` | Refuse to start (or generate and persist a random secret) when none is configured. |
| **S-5** | Medium | **No lockout on the console password.** The owner branch of `/login` checks `password_ok` with no throttle, unlike every PIN path. The owner username is a constant in code (`OWNER_USERNAME`), so only the password is unknown. | `main.unified_login_submit` | Apply `login_throttle` to the owner branch; make the username configurable. |
| **S-6** | Low–Medium | `CORS_ALLOW_ORIGINS` defaults to `*`. Credentials stay off, so a hostile page cannot ride a cookie, but it does not restrict which origins may call the API. | `config.py` | Set the Hub's own origin in `hub.env`. |
| **S-7** | Low–Medium | Disabling a **worker** does not end a token already issued (≤ 12 h); timesheet users are re-checked per request. | `worker_auth.read_token` | Check `IsDisabled` in `current_worker`, or shorten the lifetime. |
| **S-8** | Low | **Tokens in URLs:** the worker-token `?token=` fallback, the timesheet export endpoints (`export.csv`, `export.iif`, `export/render` accept `?token=`), and the one-time `?login_token=` redirect can appear in browser history and access logs. | `worker_auth._bearer`, `Timesheet/routes.export_timesheets_csv`, `main.unified_login_submit` | Prefer headers; use a short-lived download ticket for CSV. |
| **S-9** | Medium | **No TLS by default.** PINs and tokens cross the LAN in clear text. The runbook documents terminating TLS with a reverse proxy, which also makes the PWA installable. | `docs/RUNBOOK.md` §HTTPS | Document a supported default (Caddy) and set `PUBLIC_APP_URL` to `https://`. |
| **S-10** | Low–Medium | An approve/decline email link is a **bearer credential for 7 days**. | `mailer/action_token.py` | Shorter lifetime; one-time use recorded server-side. |
| **S-11** | Low–Medium (was Medium) | **`backup.ps1` still copies almost nothing on an installer install.** It copies the queue DB, mirror and logs from the repo layout (not ProgramData) and omits `timesheet.db` and `hub.env`. Since 1.6.22 most configuration, the outbox, schedules, sign-off, time off and PINs are recorded in Access ([ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)), so a Hub-PC loss costs far less — but `hub.env` (dashboard password, follow-up keys), the pending queue and timesheet change requests are still Hub-only. | `deploy/backup.ps1` | See [Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md). |
| **S-12** | Low–Medium | Lockout is **per name**, not per source address (its limits are now owner-editable). A single client can try one PIN against every name. | `login_throttle.py` | Add a per-IP counter. |
| **S-13** | Low–Medium | `.hubpkg` integrity, not authenticity — hashes live in the same file. | `hub_update/verify.py` | Sign the manifest. |
| **S-14** | Low | Device-side data (outbox, offline verifier) is not encrypted at rest. | `outbox.ts`, `auth_routes._offline_block` | Platform secure storage for the verifier. |
| **S-15** | Low | Runtime dependencies are floating (`>=`) and `pytest`/`psutil` are in the runtime `requirements.txt`; no automated vulnerability scan. | `access-hub/requirements.txt` | Lock file; split dev dependencies; add `pip-audit` to CI. |
| **S-16** | Medium | **The data directory is writable by every local user.** (Re-verified 2026-11-20: `AccessHub.iss` `[Dirs]` is unchanged.) The installer creates `C:\ProgramData\Chicago BiFold Access Hub\` and `logs\` with `Permissions: users-modify`. Any local account (or malware running as one) can read the dashboard password in `hub.env`, edit `pending_transactions.db` / `timesheet.db`, or replace `hub.env` to redirect the Hub to a different database. On a dedicated Hub PC with only administrators logging on this is low risk; on a shared PC it is not. | `AccessHub.iss` `[Dirs]` | Grant Modify to Administrators, SYSTEM and the service account only; keep `users-read` on `logs\` if staff need to read them. |
| **S-17** | **Medium–High** | **Timesheet PINs are stored and exposed in clear text.** `timesheet.db` keeps a `pin` column beside `pin_hash`; the Hub mirrors it to Access `T_Contacts.Password` every minute; the console's *Timesheet Worker Access & PIN* table shows it; and the CSV and Excel exports of the workers list (`PIN`) and the users list (`Password/PIN`) include it (only PDF omits it). Anyone who can read the Access file, the Hub's data folder (S-16) or a saved export learns every worker's PIN, so the PBKDF2 hash no longer protects what it was chosen to protect. Built deliberately — the client's Access forms use `T_Contacts.Password` and the owner reads PINs back to workers — see [ADR-0015](../architecture/adr/0015-owner-visible-timesheet-pins-shared-with-access.md). | `Timesheet/db.py`, `Timesheet/routes.py`, `employees_access.py`, `console_routes.py`, `golden_exports/employees.csv` | Owner's decision (ADR-0015 lists the options): stop storing `pin`; show it once at set/reset; omit PIN columns from CSV/Excel; restrict the Access file and data folder meanwhile. |
| **S-18** | Low–Medium | **PIN-uniqueness oracle.** Changing a PIN to one another worker already has returns HTTP 409 "already in use by someone else". A signed-in worker can therefore probe which 4-digit PINs are in use, cutting the search space for an attack on a named person. | `Timesheet/routes.py` change-pin | Drop the uniqueness rule, or return the same response either way. |
| **S-19** | Medium | **Editing the Access file changes Hub behaviour.** Alert recipients, follow-up schedules, mailboxes, timesheet access levels and per-worker overrides, the lock-out limits and the admin-unlock hash are recorded in Access tables the Hub re-reads about once a minute. Anyone with write access to those tables can give themselves rights or reset the admin unlock. The Access share's permissions are now part of the Hub's security perimeter. | [ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md); `access_perms.py`, `email_access.py` | Restrict write access to the `T_Hub_*`, `T_Email_*`, `T_Followup_*` and `T_Timesheet_Access*` tables to the Hub's service account and an administrator; consider a change log or signed-row check. |
| **S-20** | Low–Medium | **CSV formula injection.** CSV bytes are held stable by design, with no guard, so a cell starting `=`, `+`, `-` or `@` (timesheet notes, job names, customer text) becomes a formula when opened in Excel. XLSX is safe. | [ADR-0016](../architecture/adr/0016-one-export-engine-with-byte-stable-csv.md); `export_formats.py` | Prefix risky cells with `'` in CSV (changes bytes — agree with consumers first), or steer people to Excel exports. |
| **S-21** | Medium | **The follow-up page adds a third party and two shared secrets.** `FOLLOWUP_SECRET` (forge a valid answer for any inquiry id) and `FOLLOWUP_PULL_KEY` (read and delete pending answers) live in `hub.env` and the Netlify environment. Links stay valid **120 days** and bind to an inquiry, not a recipient, so a forwarded email can change a quote's schedule. The answer function has no per-address rate limit (body cap, honeypot and duplicate window only). Whoever owns the Netlify account and DNS controls the page; no second owner is documented. | [ADR-0014](../architecture/adr/0014-hosted-follow-up-page-with-outbound-pull.md); `followup/site/` | Document account ownership and recovery; shorten the link lifetime; add a rate limit; rotate the keys on any staff change. |
| **S-22** | Low | **Contact documents are files on the Access share.** Uploads are owner-only with an extension allow-list, a 25 MB limit and path-traversal checks, but the files sit on the share where every Access user can read them, and a document's content is not scanned. | `contact_documents.py`; `T_Directory` | Restrict the folder; consider content scanning if documents come from customers. |

## 8. Go-live hardening checklist

Do these on every client install, in this order.

- [ ] **Change the timesheet admin-unlock password** (S-0): dashboard → Users → admin unlock. The shipped seed carries a known default.
- [ ] Set a strong `DASHBOARD_PASSWORD` (the wizard enforces only 6 characters). Prefer a passphrase.
- [ ] Confirm the Hub PC's network profile is **Private** or **Domain**, and tighten the firewall rule to match (S-3).
- [ ] Put the Hub on a network segment workers' guests cannot reach; do not publish port 8000 to the internet.
- [ ] Set `DASHBOARD_IP_ALLOWLIST` to the owner's PC if the console is only used from one place.
- [ ] Set `CORS_ALLOW_ORIGINS` to the Hub's own URL (S-6).
- [ ] Reserve the Hub PC's IP and put TLS in front if phones will install the PWA (S-9).
- [ ] Decide on `REQUIRE_WORKER_AUTH` (S-1). Watch `hub.log` for `UNAUTHENTICATED worker request` warnings for a week; when they stop, enable it.
- [ ] Ensure `timesheet.db` is in the backup (S-11).
- [ ] Restrict `C:\ProgramData\Chicago BiFold Access Hub\` to Administrators and the service account (S-16).
- [ ] Give each timesheet employee a new PIN; the imported ones came from the workbook and were never secret.
- [ ] Treat `T_Contacts.Password`, the Access file and every workers/users export as **PIN-bearing** (S-17): restrict the Access file, never email an export.
- [ ] Restrict write access to the `T_Hub_*`, `T_Email_*`, `T_Followup_*` and `T_Timesheet_Access*` tables (S-19).
- [ ] If the follow-up page is used: record who owns the Netlify account and the DNS name, keep `FOLLOWUP_SECRET` and `FOLLOWUP_PULL_KEY` somewhere other than the Hub PC, and confirm both sides match (S-21).
- [ ] If email is enabled: use an app-specific/service mailbox, confirm SPF/DKIM, and clear the test-mode redirect.

## 9. Incident response (security)

1. **Contain:** stop the service (`nssm stop ChicagoAccessHub`) or block TCP 8000 at the firewall. The queue and device outboxes keep work safe; nothing is lost by a short outage.
2. **Preserve:** copy `C:\ProgramData\Chicago BiFold Access Hub\` (databases and `logs\`) before changing anything.
3. **Assess:** `hub.log` records unauthenticated writes, failed logins and sync activity. Compare `pending_transactions` rows (employee, time, payload) with expected activity. Run **Timesheets → Reconcile** to compare hours with Access.
4. **Rotate:** dashboard password (invalidates console and, by default, worker tokens); timesheet admin-unlock password; timesheet session key (delete the setting row); SMTP password; **both follow-up keys** (this invalidates links already emailed); reset affected PINs from the console — and, because PINs are mirrored, check `T_Contacts.Password` in Access.
5. **Recover:** restore Access from the file-server backup if rows were falsified; discard forged `pending` rows in the console *before* sync runs them.
6. **Review:** record what happened and open a Roadmap item.

## 10. Reporting a vulnerability

Report privately to the maintainer; do not open a public issue. See the repository's root [`SECURITY.md`](../../SECURITY.md).
