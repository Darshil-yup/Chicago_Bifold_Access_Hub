# Configuration reference

| | |
|---|---|
| **Status** | Current — every variable below is read by the code as of 2026-10-08 |
| **Audience** | Operators and engineers |
| **Source of truth** | `access-hub/config.py` (and the launcher for installer-only variables) |

---

## 1. How configuration is layered

Highest precedence first:

1. **Runtime settings** stored in the queue database and edited live in the console — a small set only: auto-sync on/off and interval, worker-app URL, admin email-link URL, and every email setting (enabled, rules, test-mode redirect, sender profiles). They win over the matching environment values and need no restart.
2. **Process environment** (including variables set on the Windows service by the installer).
3. **`hub.env`** — `C:\ProgramData\Chicago BiFold Access Hub\hub.env`, written by the first-run wizard as `KEY="value"` lines. The launcher loads it with *set-if-absent* semantics, so a real environment variable beats the file.
4. **`.env` files** (development): `access-hub/.env`, then the repo-root `.env`; `load_dotenv(override=False)`.
5. **Defaults** in `config.py`.

> **Installed values differ from code defaults.** The wizard writes `AUTO_SYNC_ENABLED=1`, `AUTO_SYNC_SECONDS=15`,
> `MIRROR_REFRESH_SECONDS=60` and `LOG_LEVEL=INFO` into `hub.env`. The "Default" column below is the **code** default;
> the "Installed" column shows what a wizard-configured Hub actually runs with.

Changing a value in `hub.env` needs a service restart (`nssm restart ChicagoAccessHub`) unless it appears in layer 1.

## 2. Core

| Variable | Code default | Installed | Purpose |
|---|---|---|---|
| `ACCESS_DB_PATH` | unset | wizard prompt (UNC or local path) | The `.accdb`. **Never a mapped drive letter** for a service. Unset ⇒ `/health` is `degraded`. |
| `ACCESS_ODBC_DRIVER` | `Microsoft Access Driver (*.mdb, *.accdb)` | same | ODBC driver name. |
| `DB_PATH` | `access-hub/pending_transactions.db` | `…\ProgramData\…\pending_transactions.db` | Queue database (also holds settings, email, reminders). |
| `MIRROR_DB_URL` | `sqlite:///access-hub/mirror.db` | ProgramData path | Mirror database. **Only `sqlite:` URLs work** — a `postgresql://` value is documented in `config.py` but not implemented ([ADR-0003](../architecture/adr/0003-local-read-mirror-in-sqlite.md)). |
| `TIMESHEET_DB_PATH` | `Timesheet/timesheet.db` | ProgramData path | Timesheet working copy. |
| `LOG_DIR` | `access-hub/logs` | ProgramData `logs\` | Log directory. |

## 3. Mirror and projects

| Variable | Default | Installed | Purpose |
|---|---|---|---|
| `MIRROR_REFRESH_SECONDS` | `600` | `60` | Refresh interval; floor 30 s; `0` disables the background refresh. |
| `MIRROR_STALE_SECONDS` | `3600` | — | Age after which `/health` flags the mirror stale. |
| `PROJECT_OPEN_MODE` | `status_range` | — | `status_range` · `status_in` · `all` — which projects the app shows as open. |
| `PROJECT_ACTIVE_STATUS_MIN` / `_MAX` | `7` / `18` | — | `Project_Status` range treated as active. |
| `PROJECT_OPEN_STATUSES` | empty | — | Comma list of status names for `status_in` mode. |
| `PART_IMAGE_BASE_DIR` | `Z:\Database\Part Images` | — | Flat folder of `<CBFPartNumber>.jpg`. |
| `PART_DOC_BASE_DIR` | `Z:\Database\Documnts\Part` | — | Root of `T_PartDocAttachments` paths. Use a UNC path for a service. |
| `IMAGE_CACHE_DIR` | `access-hub/image_cache` | — | Image cache. |
| `IMAGE_CACHE_TTL_SECONDS` | `86400` | — | Cache lifetime. |

## 4. Sync and timesheet write-through

| Variable | Default | Installed | Purpose |
|---|---|---|---|
| `AUTO_SYNC_ENABLED` | `0` | `1` | First-run default only; once changed in the console the stored setting wins. |
| `AUTO_SYNC_SECONDS` | `15` | `15` | Drain interval; bounds 5–3600. |
| `SYNC_MAX_ATTEMPTS` | `8` | — | Transient failures before a row moves to `needs_review`. |
| `TS_WRITE_THROUGH` | `1` | — | Push timesheet/clock saves to Access immediately. Leave on in production; tests force it off. |
| `TS_AUTO_PROVISION` | `0` | — | `1` lets the timesheet writer create a job (Job-Location contact) or service item in Access when a line names one Access does not have. Off by default: such lines are parked for review so a typo never becomes a permanent record. |
| `FOLLOWUP_SECRET` | blank | — | Signs the answer links in quote follow-up emails; must equal the hosted follow-up page's value. Set together with `FOLLOWUP_PULL_KEY`. |
| `FOLLOWUP_PULL_KEY` | blank | — | Lets the Hub collect customer answers from the hosted follow-up page. |
| `FOLLOWUP_PULL_SECONDS` | `60` | — | How often the Hub collects answers (minimum 15). |

## 5. Authentication

| Variable | Default | Purpose |
|---|---|---|
| `DASHBOARD_PASSWORD` | unset | Console password. **Unset ⇒ console is open** and shows a red banner. The wizard requires one (minimum 6 characters). |
| `DASHBOARD_IP_ALLOWLIST` | empty | Comma list of client IPs that skip the login. |
| `DASHBOARD_SECRET` | derived from the password; else random per start | Signs console cookies (and, via fallback, other tokens). |
| `DASHBOARD_SESSION_HOURS` | `12` | Console session length. |
| `REQUIRE_WORKER_AUTH` | `0` | `1` makes worker-API writes require a valid token — see [ADR-0010](../architecture/adr/0010-staged-enforcement-of-worker-auth.md). |
| `LOGIN_MAX_ATTEMPTS` | `5` | App-user failures before lockout. |
| `LOGIN_LOCKOUT_MINUTES` | `15` | App-user lockout length. (Timesheet lockout is fixed at 5 failures / 10 min in `Timesheet/auth.py`.) |
| `OFFLINE_LOGIN_DAYS` | `14` | Life of the offline sign-in verifier cached on a device; `0` disables. |
| `LEGACY_PIN_SECRET` | built-in string | Must equal the retired server's `PIN_SECRET` until every account has migrated off the legacy hash. |
| `HUB_SECRET`, `SECRET_KEY` | unset | Optional dedicated signing secrets read by `worker_auth` and `mailer/action_token`; if absent they fall back to the dashboard password, then a built-in string ([Security S-4](../security/SECURITY.md#7-known-gaps-and-accepted-risks)). |

## 6. Network and serving

| Variable | Default | Purpose |
|---|---|---|
| `PUBLIC_APP_URL` | empty | URL phones open and the onboarding QR encodes. The wizard fills it with the PC's LAN IPv4; also editable on the dashboard (stored setting wins). Must not be `localhost`. |
| `CORS_ALLOW_ORIGINS` | `*` | Comma list. Narrow it to the Hub's own origin. |
| `HUB_BIND_HOST` | `0.0.0.0` | Listen address (packaged launcher). |
| `HUB_PORT` | `8000` | Listen port (packaged launcher). |
| `WEBROOT_DIR` | `deploy/webroot` | Where the worker web bundle is served from. Installer sets `{app}\webroot`. |
| `HUB_RESOURCES_DIR` | unset | Overlay directory for templates/static/aliases (update modules). Installer sets `{app}\resources`. |
| `HUB_DATA_DIR` | `%ProgramData%\Chicago BiFold Access Hub` | Writable state directory. Passed as an environment value because a path with spaces does not survive being a CLI argument. |

## 7. Logging

| Variable | Default | Purpose |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Python logging level. |
| `LOG_TO_FILE` | `1` | Write `hub.log`. |
| `LOG_MAX_BYTES` | `5000000` | Rotate at this size. |
| `LOG_BACKUP_COUNT` | `10` | Rotated files kept. |

Service stdout/stderr are separate: `logs\service-stdout.log` and `service-stderr.log`, rotated by NSSM at 10 MB.

## 8. Email

All of these are defaults; the Email page edits them live and the stored value wins. SMTP password is write-only through the UI
and stored DPAPI-encrypted.

| Variable | Default | Purpose |
|---|---|---|
| `EMAIL_ENABLED` | `0` | Master switch. |
| `EMAIL_PROVIDER` | `smtp` | `smtp` · `console` (log only) · `fake` (tests). |
| `EMAIL_FROM` | `hub@chicagobifold.com` | Sender address. |
| `EMAIL_REPLY_TO` | empty | Reply-To. |
| `EMAIL_SMTP_HOST` / `_PORT` / `_TLS` | `localhost` / `587` / `1` | 587 = STARTTLS, 465 = SSL. Avoid 25. |
| `EMAIL_SMTP_USER` / `_PASS` | empty | Credentials. Prefer an app-specific mailbox. |
| `EMAIL_DEV_REDIRECT` | empty | While set, **all** outbound mail goes only to this address. Clear before go-live. |
| `EMAIL_CHECK_INTERVAL_SECONDS` | `5` | Outbox drain interval. |

Reminder behaviour (business-hours window, days, per-sender caps, master switch) is stored in `reminder_settings` and edited in
the console; defaults are 08:00–17:00 `America/Chicago`, Monday–Friday.

## 9. Test and tooling variables

| Variable | Purpose |
|---|---|
| `HUB_TEST_ACCESS_DB` | Access copy the suite may write to (wins over everything). |
| `HUB_DEV_ACCESS_DB` | Dev copy location; default `D:\HubDev\DBMS_be.dev.accdb`. |
| `HUB_ALLOW_PROD_ACCESS_TESTS` | `1` opts out of the production-database guard. **Do not set this.** |
| `HUB_MANUAL_TESTS` | `1` enables deliberately-manual load tests. |
| `HUB_SERVICE_NAME` | Service name used by `hub-db-upgrade.exe` (default `ChicagoAccessHub`). |

## 10. Example `hub.env` (as written by the wizard)

```ini
ACCESS_DB_PATH="\\SERVER\Database\DBMS_be.accdb"
DASHBOARD_PASSWORD="<chosen at install>"
AUTO_SYNC_ENABLED="1"
AUTO_SYNC_SECONDS="15"
MIRROR_REFRESH_SECONDS="60"
LOG_LEVEL="INFO"
PUBLIC_APP_URL="http://192.168.1.50:8000"
```

`hub.env` contains the dashboard password in plain text. The installer creates the data folder and its `logs\` subfolder with
`Permissions: users-modify` (`AccessHub.iss`, `[Dirs]`), so **any local Windows user can read or change `hub.env` and the
databases**. See [Security S-16](../security/SECURITY.md#7-known-gaps-and-accepted-risks). Restrict the folder to Administrators
and the service account, and never commit the file.
