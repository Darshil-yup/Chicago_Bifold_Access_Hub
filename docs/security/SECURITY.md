# Security

| | |
|---|---|
| **Status** | Current — verified against the code on 2026-10-08 |
| **Audience** | Engineers, the owner/administrator, anyone reviewing the system for a client |
| **Companion docs** | [Architecture](../architecture/ARCHITECTURE.md) · [API reference](../api/API-REFERENCE.md) · [Configuration](../operations/CONFIGURATION-REFERENCE.md) · [Roadmap](../ROADMAP.md) |
| **Certification** | None claimed. This is an engineering assessment, not an audit or attestation. |

---

## 1. Posture in one paragraph

The Hub is designed for a **trusted shop LAN**, not the internet. Its strong points are the write path (validated, queued,
idempotent, single-writer), PIN storage (salted PBKDF2 with lockout), the email subsystem (encrypted secrets, header-injection
hardening, signed one-time links) and an updater that verifies and rolls back. Its weak points are all consequences of one
decision: authentication on the **worker-facing API is issued but not yet enforced** ([ADR-0010](../architecture/adr/0010-staged-enforcement-of-worker-auth.md)),
so the LAN boundary is doing work the application does not yet do for itself. Read [§7](#7-known-gaps-and-accepted-risks)
before putting the Hub anywhere a stranger can reach port 8000.

## 2. Assets and trust boundaries

```mermaid
flowchart LR
    subgraph Untrusted["Untrusted"]
        NET["Anything that can reach port 8000<br/>(guest Wi-Fi, other VLANs, a stranger on the LAN)"]
    end
    subgraph Trusted["Shop LAN"]
        DEV["Worker devices"]
        ADM["Owner browser"]
    end
    subgraph HubPC["Hub PC - trust boundary"]
        API["Hub API :8000"]
        ENV["hub.env<br/>dashboard password"]
        DBS[("queue / mirror / timesheet DBs<br/>PIN hashes, SMTP secret")]
    end
    ACC[("Access<br/>business record")]
    SMTP["Mail provider"]

    NET -. "reachable if firewall / network allows" .-> API
    DEV --> API
    ADM --> API
    API --> DBS
    API --> ACC
    API --> SMTP
```

| Asset | Why it matters | Where |
|---|---|---|
| Access business data (inventory, MTO, receiving, hours, punches) | The system of record; falsified rows reach payroll and purchasing | `DBMS_be.accdb` |
| Pending transactions | Work not yet in Access | `pending_transactions.db` |
| PIN hashes | Account takeover | `T_AppUsers`, `timesheet.db` |
| Dashboard password and signing secrets | Full owner control | `hub.env`, process environment |
| SMTP credentials | Send mail as the company | `email_secrets` (DPAPI-encrypted) |
| Customer names and emails | Personal data | Access, `mirror.db` |
| Update packages | Code that runs elevated | `.hubpkg` files |

## 3. Authentication and authorisation

Full per-endpoint matrix: [API reference](../api/API-REFERENCE.md). Token formats and lifetimes: [ADR-0005](../architecture/adr/0005-stateless-signed-tokens-for-sessions.md).

| Actor | Authenticates with | Can |
|---|---|---|
| Owner | fixed username + `DASHBOARD_PASSWORD` (or request IP on `DASHBOARD_IP_ALLOWLIST`) | Everything in the console: queue triage, sync, users, timesheets, inquiries, email |
| Worker (app) | name + PIN against `T_AppUsers` | Submit transactions, read parts/projects, view/edit past inventory *(enforcement pending — §7, S-1)* |
| Timesheet employee | name + PIN against `timesheet.db` | Own current week; clock; request changes |
| Timesheet elevated (manager, payroll, accountant) | as above, role from `timesheet.db` | Read any employee's week; reports; CSV export |
| Timesheet admin | employee + the shared admin password | Edit past weeks; recall banked hours |
| Email recipient | a signed link | Decide one specific worker request, once |

Scoping is enforced on the server on every request: an employee is pinned to their own record whatever the request names;
role is re-read from `timesheet.db` on each call rather than trusted from the token (except an `admin` token).

## 4. Controls in place

| Area | Control | Evidence |
|---|---|---|
| PIN storage | PBKDF2-SHA256, 200 000 iterations, per-user salt; silent upgrade of legacy hashes | `hub_auth.py`, `test_hub_auth.py` |
| Brute force | Lockout: 5 failures → 15 min (app users), → 10 min (timesheet); separate counters per store; also on admin unlock and PIN change | `login_throttle.py`, `Timesheet/auth.py`, `test_login_throttle.py` |
| Enumeration | Identical error for unknown name and wrong PIN; disabled state revealed only after a correct PIN | `auth_routes.py`, `Timesheet/routes.py` |
| Fail closed | Empty PIN or absent hash never matches | `hub_auth.verify_pin` |
| Token integrity | HMAC-SHA256, constant-time comparison, expiry checked | `worker_auth.py`, `dashboard_auth.py`, `Timesheet/auth.py` |
| Session hygiene | Console cookie `HttpOnly`, `SameSite=Lax`; `no-store` on `/dashboard`; timesheet token in `sessionStorage` only; clock terminal retains nothing and clears its fields | `main.py`, `timesheet.html` |
| Input validation | Pydantic models on every body; payload must be a JSON object; hours bounded (0–24/day); open-redirect guard on `next=` | `schemas.py`, `Timesheet/timesheets.py`, `main._safe_next` |
| SQL | Parameterised queries throughout; the one dynamic identifier (`supersede_field`) is checked against an allow-list | `database.py` |
| Email | CR/LF stripped from headers; recipient validation; DPAPI-encrypted secrets; write-only password API; test-mode redirect | `mailer/security.py`, `smtp_provider.py` |
| Signed links | HMAC token binds the request id and expiry; single purpose | `mailer/action_token.py` |
| Data minimisation | `/health` has no personal data; employee list on the sign-in screen is console-only | `main.health`, `auth_routes.list_employees` |
| Write integrity | Pre-validation before any Access write; atomic header+detail; rollback; idempotency | `sync_writer.py`, `sync_runner.py` |
| Supply chain (delivery) | Update packages hash-verified; no downgrade; snapshot + rollback; installer checks the ACE redistributable's size and Microsoft signature | `hub_update/`, `build.ps1 -RequireDriver` |
| Secrets in git | `.env`, `*.db`, `production/`, `dist/`, `build/` ignored | `.gitignore` |
| Test isolation | Tests cannot touch the dev or live Access file | `conftest.py` |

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

## 6. Secrets management

| Secret | Stored | Set by | Rotation |
|---|---|---|---|
| Dashboard password | `hub.env` (`DASHBOARD_PASSWORD`) | First-run wizard | Re-run the wizard (Start menu). **Also invalidates every console cookie and, when no other secret is set, every worker token** — they are signed from it. |
| Dashboard signing secret | `DASHBOARD_SECRET` env, else derived from the password, else random per start | optional | Change the env value; sessions end. |
| Worker-token secret | `HUB_SECRET`/`SECRET_KEY` if present in config, else the dashboard password, else a built-in string | — | Follows the dashboard password. |
| Timesheet token key | `timesheet.db` `settings.session_secret` (minted on first use) | automatic | Delete the row; every timesheet session ends. |
| Timesheet admin password | `timesheet.db` `settings.admin_password_hash` | Importer (`--admin-password`), else the workbook's cell, else a built-in default | **No UI or API** — see S-0. |
| Per-user PINs | PBKDF2 hashes | Admin (console) / user | Console "reset PIN"; user "change PIN". |
| SMTP password | `email_secrets`, DPAPI | Email page | Re-enter on the Email page. Tied to the Windows account running the service. |
| ACE / Access share account | Windows service account (`nssm ObjectName`) | Installer wizard | Re-run the wizard. |

## 7. Known gaps and accepted risks

Ordered by severity. Each has an identifier used elsewhere in these docs. The fix column is what would close it; the
[Roadmap](../ROADMAP.md) tracks them as work items.

| ID | Severity | Gap | Evidence | Fix |
|---|---|---|---|---|
| **S-0** | **High** | **The timesheet admin password is a known default.** The bundled installer seed (`deploy/installer/seed/timesheet.db`) and the development `timesheet.db` both store an admin hash that verifies against the workbook's original password, which is documented in `Timesheet/README.md` and in `import_workbook.py`. Nothing in the installer, API or console can change it — only re-running the importer with `--admin-password`. Any client installed from this seed has a publicly known admin unlock. | Verified by hashing the known default against both files (read-only check, 2026-10-08); `Timesheet/routes.py` admin unlock; no change endpoint exists | Generate a random admin password per install in `_seed_timesheet_db`, show it once in the wizard; add a "change admin password" action to the console. **Until then, change it by hand on every client.** |
| **S-1** | **High** (trusted LAN: accepted) | **Worker API writes are not authenticated.** While `REQUIRE_WORKER_AUTH` is off, anyone reaching port 8000 can `POST /api/queue` (committed to Access by auto-sync) and `POST /api/inventory/update_row`. | `worker_auth.current_worker`; ADR-0010 | Confirm the deployed bundle sends the token, decide the offline-replay/expired-token behaviour, set `REQUIRE_WORKER_AUTH=1`. |
| **S-2** | Medium | `PATCH /api/queue/{id}/mark-synced` and `POST /api/heartbeat` have **no auth dependency**. `mark-synced` sets the legacy `synced` flag without changing `status`; the sync worker selects on `status`, so the row is still written, but the flag and status then disagree and `?synced=true` lists the row as done. | `main.py`; `sync_runner` selects `status = 'pending'` | Require the console session (or remove — the sync path no longer needs it). |
| **S-3** | Medium | **The installer opens TCP 8000 on all network profiles** (`profile=any`), contradicting `NETWORK_SETUP.md` and the PowerShell path, which restrict to Domain and Private. On a laptop or a PC that lands on a Public profile the Hub is exposed more widely than documented. | `AccessHub.iss` firewall `Run` entry vs `deploy/install.ps1` | Use `profile=domain,private`, or scope `remoteip=localsubnet`. |
| **S-4** | Medium | **Built-in fallback secrets.** Worker and action tokens fall back to a hard-coded string when no password/secret is configured; `LEGACY_PIN_SECRET` defaults to a published value; the email-secret dev fallback is a fixed key. The wizard forces a dashboard password, so the fallback is a developer/misconfiguration path, not the normal one. | `worker_auth._secret`, `mailer/action_token._secret`, `config.LEGACY_PIN_SECRET` | Refuse to start (or generate and persist a random secret) when none is configured. |
| **S-5** | Medium | **No lockout on the console password.** The owner branch of `/login` checks `password_ok` with no throttle, unlike every PIN path. The owner username is a constant in code (`OWNER_USERNAME`), so only the password is unknown. | `main.unified_login_submit` | Apply `login_throttle` to the owner branch; make the username configurable. |
| **S-6** | Low–Medium | `CORS_ALLOW_ORIGINS` defaults to `*`. Credentials stay off, so a hostile page cannot ride a cookie, but it does not restrict which origins may call the API. | `config.py` | Set the Hub's own origin in `hub.env`. |
| **S-7** | Low–Medium | Disabling a **worker** does not end a token already issued (≤ 12 h); timesheet users are re-checked per request. | `worker_auth.read_token` | Check `IsDisabled` in `current_worker`, or shorten the lifetime. |
| **S-8** | Low | **Tokens in URLs:** the worker-token `?token=` fallback, `/api/timesheet/export.csv?token=`, and the one-time `?login_token=` redirect can appear in browser history and access logs. | `worker_auth._bearer`, `Timesheet/routes.export_timesheets_csv`, `main.unified_login_submit` | Prefer headers; use a short-lived download ticket for CSV. |
| **S-9** | Medium | **No TLS by default.** PINs and tokens cross the LAN in clear text. The runbook documents terminating TLS with a reverse proxy, which also makes the PWA installable. | `docs/RUNBOOK.md` §HTTPS | Document a supported default (Caddy) and set `PUBLIC_APP_URL` to `https://`. |
| **S-10** | Low–Medium | An approve/decline email link is a **bearer credential for 7 days**. | `mailer/action_token.py` | Shorter lifetime; one-time use recorded server-side. |
| **S-11** | Medium | **Backups do not cover everything.** `deploy/backup.ps1` copies the queue DB, mirror and logs but **not `timesheet.db`**, and targets the repo layout, not the installer's ProgramData folder. | `deploy/backup.ps1` | See [Backup and DR](../operations/BACKUP-AND-DISASTER-RECOVERY.md). |
| **S-12** | Low–Medium | Lockout is **per name**, not per source address. A single client can try one PIN against every name. | `login_throttle.py` | Add a per-IP counter. |
| **S-13** | Low–Medium | `.hubpkg` integrity, not authenticity — hashes live in the same file. | `hub_update/verify.py` | Sign the manifest. |
| **S-14** | Low | Device-side data (outbox, offline verifier) is not encrypted at rest. | `outbox.ts`, `auth_routes._offline_block` | Platform secure storage for the verifier. |
| **S-15** | Low | Runtime dependencies are floating (`>=`) and `pytest`/`psutil` are in the runtime `requirements.txt`; no automated vulnerability scan. | `access-hub/requirements.txt` | Lock file; split dev dependencies; add `pip-audit` to CI. |
| **S-16** | Medium | **The data directory is writable by every local user.** The installer creates `C:\ProgramData\Chicago BiFold Access Hub\` and `logs\` with `Permissions: users-modify`. Any local account (or malware running as one) can read the dashboard password in `hub.env`, edit `pending_transactions.db` / `timesheet.db`, or replace `hub.env` to redirect the Hub to a different database. On a dedicated Hub PC with only administrators logging on this is low risk; on a shared PC it is not. | `AccessHub.iss` `[Dirs]` | Grant Modify to Administrators, SYSTEM and the service account only; keep `users-read` on `logs\` if staff need to read them. |

## 8. Go-live hardening checklist

Do these on every client install, in this order.

- [ ] **Change the timesheet admin password** (S-0). Re-run the importer with `--admin-password`, or set a new hash in `timesheet.db` `settings`.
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
- [ ] If email is enabled: use an app-specific/service mailbox, confirm SPF/DKIM, and clear the test-mode redirect.

## 9. Incident response (security)

1. **Contain:** stop the service (`nssm stop ChicagoAccessHub`) or block TCP 8000 at the firewall. The queue and device outboxes keep work safe; nothing is lost by a short outage.
2. **Preserve:** copy `C:\ProgramData\Chicago BiFold Access Hub\` (databases and `logs\`) before changing anything.
3. **Assess:** `hub.log` records unauthenticated writes, failed logins and sync activity. Compare `pending_transactions` rows (employee, time, payload) with expected activity. Run **Timesheets → Reconcile** to compare hours with Access.
4. **Rotate:** dashboard password (invalidates console and, by default, worker tokens); timesheet admin password; timesheet session key (delete the setting row); SMTP password; reset affected PINs from the console.
5. **Recover:** restore Access from the file-server backup if rows were falsified; discard forged `pending` rows in the console *before* sync runs them.
6. **Review:** record what happened and open a Roadmap item.

## 10. Reporting a vulnerability

Report privately to the maintainer; do not open a public issue. See the repository's root [`SECURITY.md`](../../SECURITY.md).
