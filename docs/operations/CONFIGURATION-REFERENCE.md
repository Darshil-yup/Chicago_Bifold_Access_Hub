# Configuration reference

| | |
|---|---|
| **Status** | Current — every variable below is read by the code as of 2026-11-20 (through `464b8c1`); a script compared every `os.getenv` / `_int` / `_bool` name in `access-hub/`, `Timesheet/` and `deploy/` against this file |
| **Audience** | Operators and engineers |
| **Source of truth** | `access-hub/config.py` (and the launcher for installer-only variables) |

---

## 1. How configuration is layered

Highest precedence first:

1. **Runtime settings** edited live in the console. Since 1.6.22 their **record is in Access** (`T_Hub_Settings`, `T_Email_*`, `T_Followup_*`, `T_Timesheet_Access*`; [ADR-0013](../architecture/adr/0013-access-holds-hub-records-hub-keeps-a-refreshed-copy.md)) and the Hub keeps a copy it re-reads about once a minute, so a value can also be changed *in Access*. They win over the matching environment values and need no restart. The full list is in section 11.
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
| `DNM_DB_PATH` | `DnM DB.accdb` beside the back end | — | The separate Access file that holds the finish list the Parts module reads, read-only. |
| `CONTACT_DOC_BASE_DIR` | blank | — | Where contact documents are stored. Blank = use the folder Access `T_Directory` lists as "Contact Doc Attachements" (`...\Documnts\Contact\<ContactID>\`, keep the spelling). |
| `PURCHASE_DOC_DIR_OVERRIDE` | blank | — | Where purchase document attachments are stored. Blank = the folder Access `T_Directory` lists as "Purchase Doc Attachements" (`...\Documnts\Purchase`, keep the spelling); files are `<document ID> - <file name>` in that one folder, as Access saves them. Set only for tests and the scratch Hub. |
| `VENDOR_DOC_DIR_OVERRIDE` | blank | — | Where purchase PDFs are filed. Blank = the folder `T_Directory` lists as "Vendor Documents" (`Z:\Database\Vendor`), as `<vendor>\<type folder>\<yyyymmdd> - <number> - <job>.pdf`. Set only for tests and the scratch Hub. |
| `INVOICE_DOC_DIR_OVERRIDE` | blank | — | Where invoice PDFs are filed. Blank = the folder `T_Directory` lists as "Invoice Documents" (added by `add_invoice_tables_to_access.py`, `Z:\Database\Invoice`), as `<customer>\<yyyymmdd> - <invoice no> - <project>.pdf`. Set only for tests and the scratch Hub. The invoice settings themselves (`invoice_cc_percent`, `invoice_cc_fixed`, `invoice_freight_markup`, `invoice_suggest_number`, `invoice_company_header`) live in Access `T_Hub_Settings`, not in the environment. |
| `IMAGE_CACHE_DIR` | `access-hub/image_cache` | — | Image cache. |
| `IMAGE_CACHE_TTL_SECONDS` | `86400` | — | Cache lifetime. |

## 4. Sync and timesheet write-through

| Variable | Default | Installed | Purpose |
|---|---|---|---|
| `AUTO_SYNC_ENABLED` | `0` | `1` | First-run default only; once changed in the console the stored setting wins. |
| `AUTO_SYNC_SECONDS` | `15` | `15` | Drain interval; bounds 5–3600. |
| `SYNC_MAX_ATTEMPTS` | `8` | — | Transient failures before a row moves to `needs_review`. |
| `TS_WRITE_THROUGH` | `1` | — | Push timesheet/clock saves to Access immediately. Leave on in production; tests force it off. |
| `TS_LIMIT_LOGGED_TO_CLOCKED` | `1` | — | Logged hours may not exceed clocked hours; a save that would add hours beyond the clocked time is refused (HTTP 422). `0` / `false` / `no` / `off` turns the rule off. |
| `TS_AUTO_PROVISION` | `0` | — | `1` lets the timesheet writer create a job (Job-Location contact) or service item in Access when a line names one Access does not have. Off by default: such lines are parked for review so a typo never becomes a permanent record. |
| `FOLLOWUP_SECRET` | blank | — | Signs the answer links in quote follow-up emails; must equal the hosted follow-up page's value. Set together with `FOLLOWUP_PULL_KEY`. |
| `FOLLOWUP_PULL_KEY` | blank | — | Lets the Hub collect customer answers from the hosted follow-up page. |
| `FOLLOWUP_PULL_SECONDS` | `60` | — | How often the Hub collects answers (minimum 15). |

## 5. Authentication

| Variable | Default | Purpose |
|---|---|---|
| `DASHBOARD_PASSWORD` | unset | Console password. **Unset ⇒ console is open** and shows a red banner. The wizard requires one (minimum 6 characters). |
| `DASHBOARD_IP_ALLOWLIST` | empty | Comma list of client IPs that skip the login. |
| `DASHBOARD_SECRET` | a random key kept in `hub_session.key` beside the queue database (when a password is set); else random per start | Signs console cookies (and, via fallback, other tokens) and, when Windows encryption is unavailable, locks mailbox passwords. Not derived from the password. |
| `DASHBOARD_SESSION_HOURS` | `12` | Console session length. |
| `REQUIRE_WORKER_AUTH` | `0` | `1` makes worker-API writes require a valid token — see [ADR-0010](../architecture/adr/0010-staged-enforcement-of-worker-auth.md). |
| `LOGIN_MAX_ATTEMPTS` | `5` | App-user failures before lockout. |
| `LOGIN_LOCKOUT_MINUTES` | `15` | App-user lockout length. (Timesheet staff and the admin-unlock box use `ts_lock_max_failures` / `ts_lock_minutes`, defaults 5 failures / 10 min, now **editable on the dashboard** — section 11.) |
| `OFFLINE_LOGIN_DAYS` | `14` | Life of the offline sign-in verifier cached on a device; `0` disables. |
| `LEGACY_PIN_SECRET` | built-in string | Must equal the retired server's `PIN_SECRET` until every account has migrated off the legacy hash. |
| `HUB_SECRET`, `SECRET_KEY` | unset | Optional dedicated signing secrets read by `worker_auth` and `mailer/action_token`; if absent they fall back to the dashboard password, then a built-in string ([Security S-4](../security/SECURITY.md#7-known-gaps-and-accepted-risks)). |

## 6. Network and serving

| Variable | Default | Purpose |
|---|---|---|
| `FOLLOWUP_PUBLIC_URL` | empty | Public address of the customer follow-up page (a Netlify site or a company domain). The dashboard setting (`followup_public_url`) wins. |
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
| `HUB_QUIET_RESOLVE` | `1` silences the "employee mapping lookup failed" debug line; set by the data-merge tool, which has no Hub database beside it. |

## 10. Exports

Read from `hub.env` by `Timesheet/iif.py` (QuickBooks `.IIF`); the layout was matched to the owner's own QuickBooks sample.

| Variable | Default | Values |
|---|---|---|
| `IIF_EMPLOYEE_FORMAT` | `quickbooks` | `quickbooks` writes the employee as QuickBooks lists them, `First Middle Last` taken from the employee's Access contact (First Name, Middle Name, Last Name; `Christopher J Lentowski`). A name that cannot be built from the contact is written as stored and named in the `X-IIF-Warnings` response header. `last_first` writes `Last, First` (the older sample's style); `as_stored` writes the Hub's stored name |
| `IIF_EMPLOYEE_NAMES` | empty | The QuickBooks name for a Hub name, used before anything else: `Chris=Christopher J Lentowski;Jordon=Jordan S Ferrel` (separate entries with `;` or a new line) |
| `IIF_PAYROLL_ITEM` | `Hourly` | The payroll item written on every line (the client's QuickBooks timesheet shows Payroll Item = Hourly); set it empty to leave it blank |
| `IIF_DURATION_FORMAT` | `decimal` | `decimal` (`7.5`) or `hhmm` |
| `IIF_BILLING_STATUS` | `auto` | `auto` = 1 for customer-project (FAB) jobs, else 0; or force `0` / `1` |

CSV, Excel and PDF exports have no settings; their limits are fixed in `export_formats.py` (PDF 1 500 rows, Excel 200 000 rows).

## 11. Runtime settings held in Access

Edited on the dashboard (or directly in Access), recorded in **`T_Hub_Settings`** and copied into the Hub, which re-reads them about once a minute. They win over `hub.env`.

| Key | Meaning | Edited at |
|---|---|---|
| `public_app_url` | Worker app address the QR and phones use | Dashboard, *Add a worker device* panel |
| `admin_link_url`, `admin_url_local`, `admin_url_tailscale`, `admin_url_mode` | The address used in links in admin emails: the office-Wi-Fi address, the Tailscale address, and which one is in use | Dashboard (admin link addresses; `PUT /api/settings/admin-urls`) |
| `followup_public_url` | Customer follow-up page address | Users → Customer follow-up page |
| `hours_display` | `decimal` (8.27, default) or `hhmm` (8:16) | **In Access only** — no dashboard control was found; edit the row in `T_Hub_Settings` |
| `ts_lock_max_failures`, `ts_lock_minutes` | Wrong PINs (or wrong admin-unlock attempts) before lock-out, and for how long (defaults 5 and 10) | Users → Worker timesheet lock-out |
| `ts_admin_password_hash` | PBKDF2 hash of the shared admin-unlock password (write-only) | Users → admin unlock |

Email settings (`enabled`, `provider`, `smtp_*`, `from_address`, `reply_to`, `dev_redirect`, `company_holidays`) live in `T_Email_Settings`; mailboxes in `T_Email_Mailboxes`; the mailbox passwords, encrypted for the Hub PC, in `T_Email_Secrets`; reminder
settings in `T_Followup_Settings`; auto-sync on/off and interval remain Hub-local (`app_settings`). Timesheet access levels are in `T_Timesheet_AccessRoles` / `T_Timesheet_AccessUsers` ([Access control](../security/ACCESS-CONTROL-AND-ROLES.md)).

## 12. Example `hub.env` (as written by the wizard)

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
