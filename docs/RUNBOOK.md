# Access Hub — Operations Runbook

The Hub is the one process that reads and writes the company MS Access database.
Worker devices talk to it over the LAN; nothing else touches Access directly.

- Repo: https://github.com/Darshil-yup/Chicago_Hub-Server
- Code: `access-hub/`  · Deploy helpers: `deploy/`

> **Status (2026-11-20).** Client installs now use the packaged installer (`AccessHub-Setup-<ver>.exe`), which runs the Hub as the
> service `ChicagoAccessHub` with its data under `C:/ProgramData/Chicago BiFold Access Hub/`. The PowerShell path described in §2
> (`deploy/install.ps1`, `run-hub.bat`) is the **development / legacy** route, and paths such as `access-hub/pending_transactions.db`
> below mean *that folder* on an installer install. For the current procedures see
> [Deployment and release](release/DEPLOYMENT-AND-RELEASE.md), [Monitoring](operations/MONITORING-AND-ALERTING.md),
> [Backup and DR](operations/BACKUP-AND-DISASTER-RECOVERY.md) and [Configuration](operations/CONFIGURATION-REFERENCE.md).
> **Three things to do on every site:** poll `/health` from outside (the "degraded" email depends on it); back up the **Access database** (it now holds the Hub's records as well as the business data) plus `hub.env`; and change the timesheet admin-unlock password.
> New since this runbook was written: the quote follow-up page ([Go-live checklist](GO-LIVE-CHECKLIST.md) Part 4), the Access Hub Manager, contacts, time off and weekly sign-off — see the [Functional overview](product/FUNCTIONAL-OVERVIEW.md).

---

## 1. What runs where

```mermaid
flowchart LR
    D[Worker devices<br/>phones, tablets, PCs] -->|HTTP :8000| H
    subgraph HUBPC[Hub PC - one process]
      H[Hub API + dashboard]
      Q[(pending_transactions.db<br/>durable queue)]
      M[(mirror.db<br/>disposable read cache)]
      H --- Q
      H --- M
    end
    H ==>|ODBC, single writer| A[(DBMS_be.accdb<br/>file server)]
    H -.-> L[logs/hub.log]
```

| Piece | Where | Notes |
|---|---|---|
| Hub API + dashboard | one always-on office PC, port **8000** | `deploy/run-hub.bat` |
| Pending queue & Email outbox | `access-hub/pending_transactions.db` (SQLite) | durable; survives restarts; stores sync queue, email outbox, rules & secrets |
| Read mirror | `access-hub/mirror.db` (SQLite/WAL) | disposable; rebuilt from Access |
| Image cache | `access-hub/image_cache/` | disposable |
| Logs | `access-hub/logs/hub.log` (rotating, 5 MB × 10) | |
| MS Access DB | company file server (`Z:\Database\DBMS_be.accdb`) | backed up by whoever backs up that server |

**Single process only.** Run with `--workers 1`. Multiple workers = duplicate
mirror-refresh and auto-sync loops racing each other.

---

## 2. First-time deploy

On the Hub PC (an always-on office PC on the client LAN):

1. Install the prerequisites the installer checks for:
   - **64-bit Python 3.10+** (tick "Add to PATH").
   - **Microsoft Access Database Engine 2016 (x64)** — https://www.microsoft.com/en-us/download/details.aspx?id=54920
     (with 32-bit Office present: `AccessDatabaseEngine_X64.exe /quiet`).
   - **NSSM** — put `win64/nssm.exe` at `deploy/vendor/nssm.exe` (see
     `deploy/vendor/README.md`) or `nssm` on PATH.
2. Give the PC a **static / DHCP-reserved IP** on the router. The onboarding
   QR and any installed PWAs point at this address.
3. From the repo root, in an **elevated** PowerShell (the installer registers a
   service and refuses to run unelevated):

       .\deploy\install.ps1

   It runs a preflight, creates `.venv`, installs dependencies, prompts for
   the dashboard password + Access DB path + part-image folder + public app URL
   (it detects and offers the LAN IP), registers and starts the
   `ChicagoAccessHub` service, and prints the app and console URLs.

   **Mapped drives.** If `ACCESS_DB_PATH` or the image folders sit on a mapped
   letter (`Z:\...`), the installer rewrites them to their UNC form and asks for
   a **service account** with rights on the share. This is not optional
   polish: a service runs without the interactive user's drive mappings, and as
   `LocalSystem` it reaches the network as the *computer* account, which most
   file servers do not grant. Symptom if skipped: the service starts, `/health`
   never goes green, and `hub.log` shows the `.accdb` cannot be opened.

   Re-run any time to update dependencies or restart the service;
   `-Reconfigure` re-prompts for config (including the service account),
   `-CheckOnly` just runs the preflight.
   (`deploy\install-service.ps1` still works for a service-only install, but
   `install.ps1` is the recommended path.)
4. Open `http://<hub-ip>:8000/dashboard`, confirm health is green.
5. Schedule `deploy\backup.ps1` daily (Task Scheduler, ~02:00).
6. **Onboard worker devices:** on the same Wi-Fi, open
   `http://<hub-ip>:8000/` on each phone (or scan the QR on the dashboard
   under "Add a worker device"), then Add to Home Screen.

### Updating the worker app

The built app lives in `deploy/webroot/` (committed). To ship a new build,
on a **dev machine with Node 20+**:

    .\deploy\build-web.ps1
    git add deploy/webroot && git commit -m "chore(deploy): rebuild worker web bundle"

Then on the Hub PC: `git pull` and restart the service
(`nssm restart ChicagoAccessHub`). The Hub PC never needs Node.

### HTTPS

The app installs as a real standalone PWA only over HTTPS (service workers
need a secure context). On plain HTTP over a LAN IP, "Add to Home Screen"
makes a browser bookmark, not an app. Terminate TLS with a reverse proxy
(Caddy / nginx) in front of port 8000, or run uvicorn with
`--ssl-keyfile/--ssl-certfile`. Because the app and API are now one origin,
one certificate covers both. Set `PUBLIC_APP_URL` to the `https://` URL so
the onboarding QR matches.

---

## 3. Daily / at-a-glance

- **Dashboard** `http://<hub-ip>:8000/dashboard` — queue, per-row Retry/Discard/Edit,
  sync history, health pills, Email alerts & settings.
- **`GET /health`** (no auth) — JSON for monitoring:
  - `status`: `ok` | `attention` (rows in needs_review) | `degraded` (Access unreachable)
  - `queue`: counts by status · `access.reachable` / `access.locked` · `mirror.stale` · `last_sync`
- **`GET /api/email/status`** (dashboard auth) — JSON for email alerting health:
  - `enabled`, `provider`, `queued`, `failed`, `last_success_at`, `last_error`

---

## 4. Playbooks

### Queue is growing / nothing syncing
1. `/health` → `access.reachable`? If false: the `Z:` share/DB path is down. Fix the
   mount; the auto-sync loop resumes on its own.
2. `access.locked` true for a long time? Someone has the DB open exclusively in the
   Access app. Ask them to close it (shared open is fine).
3. `auto_sync.enabled` false? **Turn it on with the dashboard toggle**, not the env var.
   `AUTO_SYNC_ENABLED` in `run-hub.bat` is only a first-run default: once the toggle has
   been used, the value is stored in the Hub database and `get_auto_sync_settings()`
   reads that in preference to the environment, so editing the `.bat` and restarting
   will appear to do nothing. Or hit **Sync now** for a one-off drain.
4. Check `logs/hub.log` for `[LOCK RETRY]` / `write_error`.

### A row is stuck in "needs review"
It has bad data (unknown part / project / employee) or hit the retry cap (8).
On the dashboard: **Edit** the payload (fix the project number / part / name) → it
requeues as `pending`; or **Discard** if it's junk. Discard is soft — the row stays
in the table, never syncs.

### Someone new needs to use the app / has forgotten their PIN
Dashboard → **App users**.

- **Add user** — name, role, 4-digit PIN. The name must match exactly what the
  worker types on the login screen. This creates a `T_AppUsers` row, which is
  what both the login *and* the sync resolver read, so the account works for
  signing in and for their submissions landing correctly.
- **Reset PIN** — sets a new PIN without needing the old one, and clears any
  lockout in the same step.

Notes:
- This does **not** create a desktop Access account. The desktop `Password`
  column is left alone; these are mobile-app logins only.
- There is no delete. `UserID` is referenced by transaction history in Access,
  so removing a row would orphan it — retire people in Access instead.
- Five wrong PINs locks an account for 15 minutes (`LOGIN_MAX_ATTEMPTS`,
  `LOGIN_LOCKOUT_MINUTES`). A PIN reset clears it immediately.

### Hub PC rebooted
The service is `SERVICE_AUTO_START` and restarts on crash. Confirm with
`Get-Service ChicagoAccessHub`. The queue is durable; unsynced rows drain once it's up.
Devices buffer transactions locally while the Hub is unreachable and flush on reconnect.

### Mirror is stale / parts list looks wrong in the app
`POST /api/mirror/refresh` (or wait for the 10-min cycle). If parts still look wrong,
the mapping in `access-hub/mirror/refresh.py` may need updating after an Access schema
change — see the `TODO(schema)` markers.

### Restore from backup
Stop the service. Restore **both** `pending_transactions.db` and `timesheet.db` (the latter holds timesheet PINs and change requests and
is not in the stock `backup.ps1`; see [Backup and DR](operations/BACKUP-AND-DISASTER-RECOVERY.md)). Copy `pending_transactions.db` from a `D:\HubBackups\<stamp>\` folder
back into `access-hub/`. `mirror.db` can just be deleted — it rebuilds from Access.
Start the service.

### Email alerts failing or stuck in outbox
1. **Check Email tab in Dashboard** (`http://<hub-ip>:8000/dashboard#email`):
   - Look at the KPI tiles: is **Failed** > 0 or **Queued** growing?
   - Check the **Outbox & Delivery Log** table at the bottom of the Email tab.
   - Use **Send test email** to test the connection in real time with verbose error output.
2. **Common SMTP error codes**:
   - `535 Authentication failed`: Invalid `EMAIL_SMTP_USER` or `EMAIL_SMTP_PASS`. For Office 365 or Gmail, an App Password is required if 2FA/MFA is enabled.
   - `Connection refused` / `Timeout`: Port 587 or 465 is blocked on the firewall or outbound router. Verify outbound traffic to your SMTP server host.
   - `STARTTLS required` or `SSL: WRONG_VERSION_NUMBER`: Check your port and TLS toggle. Port 587 uses STARTTLS (`TLS=true`). Port 465 uses direct SSL/TLS (`TLS=true`). Port 25 is typically unencrypted or blocked by ISPs.
3. **Re-trying failed emails**:
   - From the delivery log table, click **Retry** on any `failed` message. The retry count will reset and the background drain worker will attempt delivery immediately.
   - If an email has bad recipients or is obsolete, click **Discard** to permanently mark it discarded.
4. **Dev redirect safety mode**:
   - On the **Email** tab, fill in **Send everything to** under *Test mode* (or set `EMAIL_DEV_REDIRECT=dev@chicagobifold.com` in `.env`). While it is set, every alert goes only to that one address and a banner shows at the top of the Email tab. The page setting wins over `.env`; clearing it and saving turns test mode off. Clear it before going live.
5. **Fail-soft principle**:
   - The mailer runs asynchronously in the background. If the mail server goes down, punches, sync, and logins continue without interruption. Outbox messages are queued with exponential backoff (1m, 5m, 30m, 2h).

### Worker notification alerts & One-click Email Decisions
When a worker submits a timesheet change request or requests a PIN reset:
1. The admin receives an immediate email with:
   - Worker name, week starting date, job / service item, and worker's reason.
   - Complete proposed diff (e.g. Wednesday: 8.0h -> 10.0h (+2.0h), Total: 40.0h -> 42.0h).
2. The email includes direct action links:
   - **[ ✓ Accept Request ]** and **[ ✕ Decline Request ]**.
   - Review in Operations Console link (`/dashboard#notifications?req=ID`).
3. Clicking **Accept** or **Decline** in the email securely opens the review card (`/notifications/decide?id=...&token=...`) on the Hub:
   - Signed with an HMAC-SHA256 action token valid for 7 days (or verified by active console session).
   - Protects against automated anti-virus link scanners by displaying a clear 1-click confirmation screen with an optional Admin Note.
   - For PIN resets, approving immediately generates and displays a temporary 4-digit PIN for the admin to hand to the worker.

---

## 5. Maintenance

- **Access compact & repair** — monthly, or if writes slow down / the file bloats.
  Do it in the Access app with everyone out (Database Tools → Compact and Repair).
- **Log review** — `logs/hub.log`; `hub.log.1`..`.10` are rotations.
- **Queue retention** — the queue table never shrinks on its own (`discard` is
  soft, `synced` rows are kept). The dashboard re-counts every row on a 4 s poll,
  so let it grow unbounded and the console gets slower. Prune quarterly:

  ```
  python access-hub\queue_maintenance.py                    # dry run, always
  python access-hub\queue_maintenance.py --apply --vacuum
  ```

  Defaults: delete `synced` older than 90 days, `discarded` older than 30 days.
  **`pending` and `needs_review` are never deleted at any age** — they are
  transactions Access has not accepted yet. Safe to run while the Hub is up.
- **Load check** — `python access-hub/tools/loadtest.py --url http://<hub-ip>:8000 --devices 40`
  against a Hub started with a throwaway `DB_PATH`. Watch p95 enqueue latency and the
  error count.

---

## 6. Key settings (`deploy/run-hub.bat` env)

| Var | Default | |
|---|---|---|
| `ACCESS_DB_PATH` | — | path to the `.accdb` (required) |
| `DASHBOARD_PASSWORD` | — | unset = open dashboard + warning banner |
| `AUTO_SYNC_ENABLED` | `0` | **first-run default only** — once the dashboard toggle is used, the stored value wins and this is ignored |
| `AUTO_SYNC_SECONDS` | `15` | queue drain interval (same: dashboard value wins) |
| `SYNC_MAX_ATTEMPTS` | `8` | transient failures before a row → needs_review |
| `MIRROR_REFRESH_SECONDS` | `600` | `0` disables the background refresh |
| `PART_IMAGE_BASE_DIR` | `Z:\Database\Documnts\Part` | |
| `DASHBOARD_IP_ALLOWLIST` | — | comma list of IPs that skip the login |
| `PUBLIC_APP_URL` | — | absolute URL workers open to reach the app; used for the dashboard onboarding QR. Unset = derived from the Host used to reach the dashboard |
| `WEBROOT_DIR` | `deploy/webroot` | folder of the built worker app the Hub serves at `/`; absent folder = `/` returns a 503 and the API/console still run |
| `LEGACY_PIN_SECRET` | `chicago-bifold-default-secret` | must match the old Render server's `PIN_SECRET`, or un-migrated users cannot log in |
| `LOGIN_MAX_ATTEMPTS` | `5` | wrong PINs before an app account locks |
| `LOGIN_LOCKOUT_MINUTES` | `15` | how long that lock lasts |
| `OFFLINE_LOGIN_DAYS` | `14` | offline-verifier lifetime (client side not wired up yet) |
| `LOG_DIR` / `LOG_LEVEL` | `access-hub/logs` / `INFO` | |
| `CORS_ALLOW_ORIGINS` | `*` | comma list to narrow |
| `EMAIL_ENABLED` | `0` | Outbound email alerting (UI setting in console overrides env) |
| `EMAIL_PROVIDER` | `smtp` | Mail provider: `smtp` \| `console` \| `fake` |
| `EMAIL_FROM` | `hub@chicagobifold.com` | Envelope and From header sender address |
| `EMAIL_REPLY_TO` | — | Optional Reply-To header |
| `EMAIL_SMTP_HOST` | `localhost` | Outbound mail server hostname / IP |
| `EMAIL_SMTP_PORT` | `587` | `587` (STARTTLS) or `465` (SSL) |
| `EMAIL_SMTP_TLS` | `1` | Enable TLS/SSL encryption |
| `EMAIL_SMTP_USER` | — | SMTP username / mailbox account |
| `EMAIL_SMTP_PASS` | — | SMTP password / app password (never logged or exposed in API) |
| `EMAIL_DEV_REDIRECT` | — | Reroute all outbound alert emails to this address for safe testing |
| `EMAIL_CHECK_INTERVAL_SECONDS` | `5` | Polling frequency for background outbox drain worker |
