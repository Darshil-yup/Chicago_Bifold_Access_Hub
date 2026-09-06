# Access Hub — Operations Runbook

The Hub is the one process that reads and writes the company MS Access database.
Worker devices talk to it over the LAN; nothing else touches Access directly.

- Repo: https://github.com/Darshil-yup/Chicago_Hub-Server
- Code: `access-hub/`  · Deploy helpers: `deploy/`

---

## 1. What runs where

| Piece | Where | Notes |
|---|---|---|
| Hub API + dashboard | one always-on office PC, port **8000** | `deploy/run-hub.bat` |
| Pending queue | `access-hub/pending_transactions.db` (SQLite) | durable; survives restarts |
| Read mirror | `access-hub/mirror.db` (SQLite/WAL) | disposable; rebuilt from Access |
| Image cache | `access-hub/image_cache/` | disposable |
| Logs | `access-hub/logs/hub.log` (rotating, 5 MB × 10) | |
| MS Access DB | company file server (`Z:\Database\DBMS_be.accdb`) | backed up by whoever backs up that server |

**Single process only.** Run with `--workers 1`. Multiple workers = duplicate
mirror-refresh and auto-sync loops racing each other.

---

## 2. First-time deploy

1. On the Hub PC: install Python 3.10+, the **64-bit** *Microsoft Access Database Engine*
   (must match the Python bitness), and `pip install -r access-hub/requirements.txt`.
2. Give the PC a **static / DHCP-reserved IP** on the router. The mobile app is
   built with the Hub's address baked in — if it changes, every device breaks.
3. Edit `deploy/run-hub.bat`:
   - `ACCESS_DB_PATH` → the real `.accdb` path
   - `DASHBOARD_PASSWORD` → a real password (leaving it unset = open dashboard + red banner)
   - `PART_IMAGE_BASE_DIR` → the part-image share folder
4. Test in a console: run `deploy\run-hub.bat`, open `http://<hub-ip>:8000/dashboard`.
5. Install as a service (elevated PowerShell, NSSM on PATH):
   `powershell -File deploy\install-service.ps1` then `nssm start ChicagoAccessHub`.
6. Schedule `deploy\backup.ps1` daily (Task Scheduler, ~02:00).
7. Point the mobile app's `EXPO_PUBLIC_HUB_URL` at `http://<hub-ip>:8000` and rebuild.

### HTTPS
The app talks plain HTTP on the LAN. If the app is ever served to browsers over
HTTPS, the Hub must be HTTPS too (mixed-content is blocked). Terminate TLS with a
reverse proxy (Caddy / nginx) in front of port 8000, or run uvicorn with
`--ssl-keyfile/--ssl-certfile`.

---

## 3. Daily / at-a-glance

- **Dashboard** `http://<hub-ip>:8000/dashboard` — queue, per-row Retry/Discard/Edit,
  sync history, health pills.
- **`GET /health`** (no auth) — JSON for monitoring:
  - `status`: `ok` | `attention` (rows in needs_review) | `degraded` (Access unreachable)
  - `queue`: counts by status · `access.reachable` / `access.locked` · `mirror.stale` · `last_sync`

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
Stop the service. Copy `pending_transactions.db` from a `D:\HubBackups\<stamp>\` folder
back into `access-hub/`. `mirror.db` can just be deleted — it rebuilds from Access.
Start the service.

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
| `LEGACY_PIN_SECRET` | `chicago-bifold-default-secret` | must match the old Render server's `PIN_SECRET`, or un-migrated users cannot log in |
| `LOGIN_MAX_ATTEMPTS` | `5` | wrong PINs before an app account locks |
| `LOGIN_LOCKOUT_MINUTES` | `15` | how long that lock lasts |
| `OFFLINE_LOGIN_DAYS` | `14` | offline-verifier lifetime (client side not wired up yet) |
| `LOG_DIR` / `LOG_LEVEL` | `access-hub/logs` / `INFO` | |
| `CORS_ALLOW_ORIGINS` | `*` | comma list to narrow |
