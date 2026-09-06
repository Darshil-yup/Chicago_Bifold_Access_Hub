# Hub one-port deploy — design

**Date:** 2026-09-06
**Branch:** `refactor/access-gateway`
**Status:** approved, pending implementation plan

## Problem

Deploying to a client today is a multi-step manual job across two artefacts:
the Hub (`access-hub/`, configured by hand per `docs/RUNBOOK.md` §2) and the
worker app (`inventory/frontend/`, a separate Expo web build hosted somewhere
on the LAN with the Hub URL compiled in). There is no single installer, the
Hub does not serve the app, and a worker who "adds to home screen" over plain
HTTP gets a browser bookmark, not an installed PWA.

This design makes the Hub serve the worker app from the **same origin on one
port**, adds a **QR-code onboarding** panel to the dashboard, and wraps
first-time setup into **one idempotent PowerShell installer**.

### Explicitly out of scope

- The app's remaining calls to the old Render/Sheets server (login,
  change-PIN, the four home-screen counts, project parts). Cutting those is
  separate, larger work tracked in `docs/DEPLOY-READINESS.md` §1. After this
  change deployment is one script + one QR, but the app still needs internet
  and that Render server alive until the auth migration lands.
- HTTPS/TLS termination. Still a deploy-time concern (`RUNBOOK.md` §2). The
  PWA installs as a real standalone app only over HTTPS; nothing here changes
  that, but same-origin serving removes the CORS obstacle to putting a single
  TLS proxy in front of one port.
- Multi-tenancy. Each client is a separate Hub instance against its own
  `.accdb`.

## Chosen approach — app at root `/`

The Hub serves `deploy/webroot/` (the built app, committed) as a catch-all
registered after every API route. `GET /` → worker app, `/dashboard` → ops
console, `/api/*` → API, `/health` → health. Expo's static export already
emits absolute `/…` asset paths, so it works with no export base-url flag and
no manifest scope surgery. `lib/api.ts` switches its default base URL to `''`
(relative), so the app calls its own origin.

Rejected: serving under `/app/` (needs `expo export --base-url /app`, manifest
`scope`/`start_url` changes, a `/`→`/app/` redirect, and a rebuild if the base
ever changes) and a second static-server port (adds a service to babysit and
a CORS surface; already ruled out).

`/` currently 307-redirects to `/dashboard` (`main.py:160`). That becomes
"bare host → worker app"; operators navigate to `/dashboard` explicitly.

## Components

### 1. Frontend — relative Hub URL

| File | Change |
|---|---|
| `inventory/frontend/lib/api.ts` | Line 7: default `HUB_BASE_URL` from `'http://localhost:8000'` → `''`. Keeps `process.env.EXPO_PUBLIC_HUB_URL` override. `${HUB_BASE_URL}${path}` with an empty base yields `/api/...`, resolved against the page origin. `partImageUrl()` likewise returns a relative `/api/parts/...` (valid in `<img src>`). |
| `inventory/frontend/.env` | Add `EXPO_PUBLIC_HUB_URL=http://localhost:8000` so `expo start` (dev server on :8081) still reaches a locally-run Hub. Document that production leaves it unset. |
| `inventory/frontend/public/manifest.json` | Add `"id": "/"`. `start_url` and `scope` stay `"/"`. |

Service worker (`public/service-worker.js`) already treats `url.pathname.startsWith('/api')` as a network-only API call — the "belt-and-braces for a future same-origin reverse-proxy setup" the comment mentions. No change. Its cross-origin heuristic simply stops firing; the `/api` and `/hub/` path checks and the "JSON accept but not `.json`" check remain and are sufficient to keep API traffic out of the cache.

### 2. Hub — serve the app (`access-hub/main.py`)

- New module constant: `WEBROOT = Path(os.environ.get("WEBROOT_DIR", Path(__file__).parent.parent / "deploy" / "webroot"))`.
- Replace the `@app.get("/")` redirect (`main.py:160-163`) with app-serving:
  - If `WEBROOT / "index.html"` does not exist: keep a `/` handler that returns a plain 503/text ("worker app not built; run deploy/build-web.ps1") and log a warning at startup. The Hub still boots and serves the API + dashboard.
  - If it exists:
    - `@app.get("/")` → `FileResponse(WEBROOT / "index.html")`.
    - A catch-all `@app.get("/{full_path:path}", include_in_schema=False)` registered **last**, after `app.include_router(...)` calls and after the `/static` mount: if a file at `WEBROOT / full_path` exists and is inside `WEBROOT` (path-traversal guard via `os.path.realpath` prefix check), return it with an appropriate media type; otherwise return `WEBROOT / "index.html"` (SPA fallback) — but only for `GET`/`HEAD` and only when `full_path` does not start with `api/`, `dashboard`, `health`, `static/`, `favicon.ico` (those are real routes and must 404/behave normally, never fall back to HTML).
  - Rationale for a hand-rolled catch-all rather than `app.mount("/", StaticFiles(html=True))`: `StaticFiles` 404s unknown paths, breaking client-side deep links and hard refreshes; and a mount at `/` is greedy in ways that are easy to get wrong relative to the existing routes. An explicit last-registered route is easier to reason about and to test.
- Cache headers: hashed assets under `/_expo/…` get `Cache-Control: public, max-age=31536000, immutable`; `index.html` and `manifest.json` get `no-cache` so app updates land immediately.
- `import os` already present? confirm; add if not.

Route-precedence note: FastAPI/Starlette match routes in registration order. All
routers and the `/static` mount are registered by `main.py:153`; the catch-all
must be the last `@app.get` in the file. A test locks this in.

### 3. QR onboarding

- **Dependency:** add `segno` to `access-hub/requirements.txt` (pure-Python,
  no C extension, ~30 KB wheel).
- **Endpoint:** `GET /dashboard/qr.svg`, behind the existing dashboard-auth
  dependency used by `GET /dashboard` (`dashboard_auth.py`). Returns
  `image/svg+xml`. The encoded URL is resolved as:
  1. `config.PUBLIC_APP_URL` if set (installer writes this into
     `hub.local.bat` when the operator supplies it);
  2. else reconstructed from the request: `f"{request.url.scheme}://{request.headers['host']}/"` — i.e. whatever the operator typed to reach the dashboard, minus the `/dashboard` path.
- **Config:** add `PUBLIC_APP_URL = os.environ.get("PUBLIC_APP_URL", "")` to
  `access-hub/config.py`, surfaced in the key-settings table in `RUNBOOK.md`.
- **Dashboard panel** (`templates/dashboard.html`): a new panel styled with
  the existing `panel--users` idiom — heading "Add a worker device", the
  `<img src="/dashboard/qr.svg">`, the resolved URL rendered as selectable
  text, and one line: "Same Wi-Fi as this PC. Open the link or scan, then
  Add to Home Screen." The template already has the bootstrap JSON block; the
  URL text can be injected server-side into the render context or read from a
  tiny `/api/dashboard-data` addition — server-side render context is simpler
  and needs no JS.
- Test guards: `test_dashboard_template.py` gains the panel's presence; a new
  test hits `/dashboard/qr.svg` with and without auth.

### 4. Installer — `deploy/install.ps1`

Single entry point, idempotent, safe to re-run. Parameters:
`-CheckOnly` (preflight only, no changes), `-Reconfigure` (re-prompt for
config even if `hub.local.bat` exists), `-ServiceName` (default
`ChicagoAccessHub`).

Phases:

1. **Preflight** — prints a pass/fail table, exits 1 on any failure with
   exact remediation text (microsoft.com URLs, commands):
   - Python on PATH, `>=3.10`, and 64-bit (`python -c "import struct,sys;print(struct.calcsize('P')*8,sys.version_info[:2])"`).
   - Access driver present: `python -c "import pyodbc;assert any('Microsoft Access Driver' in d for d in pyodbc.drivers())"`. This is the real test that the Access Database Engine is installed at the right bitness — more meaningful than checking for the MSI.
   - NSSM available: `deploy/vendor/nssm.exe` (bundled, committed, public domain) or `nssm` on PATH.
2. **venv** — create `<repo>/.venv` if absent; `<repo>/.venv/Scripts/python -m pip install -r access-hub/requirements.txt`.
3. **Config** — if `deploy/hub.local.bat` absent (or `-Reconfigure`): prompt
   for `DASHBOARD_PASSWORD` (masked), `ACCESS_DB_PATH`, `PART_IMAGE_BASE_DIR`,
   and optional `PUBLIC_APP_URL`; write `deploy/hub.local.bat` from
   `hub.local.bat.example` with values filled. Never overwrite an existing
   file without `-Reconfigure`.
4. **Validate** — `Test-Path $ACCESS_DB_PATH` (fatal if missing),
   `Test-Path $PART_IMAGE_BASE_DIR` (warn only). Mirrors `run-hub.bat`
   preflight.
5. **Service** — register the service via NSSM pointing at
   `deploy/run-hub.bat` (which sources `hub.local.bat` and starts uvicorn),
   `AppDirectory` = repo root, stdout/stderr to `access-hub/logs/`, rotation
   5 MB, `AppExit Default Restart`, `AppRestartDelay 5000`,
   `Start SERVICE_AUTO_START`. This is the current `install-service.ps1` logic
   folded in.
6. **Start & verify** — `nssm start`, then poll
   `http://localhost:8000/health` (up to ~30 s) for JSON `status` in
   `{ok, attention}`. Print: the app URL (the `PUBLIC_APP_URL` or
   `http://<detected-LAN-IP>:8000/`), the `/dashboard` URL, and
   "open /dashboard and scan the QR to add worker devices".

`deploy/install-service.ps1` is reduced to a thin shim that calls
`install.ps1` phases 5-6, or deleted if nothing else references it (decide in
the plan; `RUNBOOK.md` currently points at it).

`deploy/run-hub.bat` — one change: prefer `%~dp0..\.venv\Scripts\python.exe`
when it exists, else fall back to bare `python`. Everything else (the FATAL
preflights) stays.

### 5. Local build step — `deploy/build-web.ps1`

Runs on the developer machine (the only place Node is required). Steps:
`cd inventory/frontend`; `npm ci`; `npx expo export --platform web`; mirror
`dist/` → `../../deploy/webroot/` with `robocopy /MIR` (so deletes propagate);
restore `deploy/webroot/.gitkeep`; print the `git add deploy/webroot/ && git
commit` reminder. `-SkipInstall` flag to skip `npm ci` on repeat runs.

`inventory/frontend/dist/` stays in `.gitignore`. `deploy/webroot/` is
tracked. Seed `deploy/webroot/` with a `.gitkeep` and a minimal placeholder
`index.html` (`<link rel="manifest" href="/manifest.json">` + "app not built
yet") so the Hub and its tests behave before the first real build.

## Data flow

```
Worker device (same Wi-Fi)
  │  http://<hub-ip>:8000/           → deploy/webroot/index.html  (app shell)
  │  http://<hub-ip>:8000/_expo/…    → hashed JS/CSS (immutable cache)
  │  http://<hub-ip>:8000/manifest.json, /icons/*  → PWA install metadata
  │  http://<hub-ip>:8000/api/*      → existing API routers (never HTML fallback)
  ▼
Access Hub (one uvicorn process, --workers 1)
  │  /dashboard, /dashboard/qr.svg   → ops console + onboarding QR (dashboard auth)
  ▼
MS Access .accdb on the file server
```

Install-time flow: operator runs `deploy/install.ps1` on the Hub PC →
preflight → venv → config prompt → service registered + started → prints
URLs. Worker onboarding: operator opens `/dashboard`, shows a worker the QR →
worker opens it on the same Wi-Fi → Add to Home Screen.

## Error handling

| Condition | Behaviour |
|---|---|
| `deploy/webroot/index.html` missing | Hub boots; `/` and deep links return a plain 503 with "run deploy/build-web.ps1"; API + `/dashboard` unaffected. Startup logs a warning. |
| Path traversal in catch-all (`GET /../../etc`) | `realpath` prefix check → 404, never serves outside `WEBROOT`. |
| `/api/...` unknown id | Existing JSON 404 from the router; catch-all excludes the `api/` prefix so it never returns `index.html`. Locked by test. |
| `qr.svg` with no auth | Same 401/redirect as `GET /dashboard`. |
| `qr.svg` when `PUBLIC_APP_URL` unset and no `Host` header | Fall back to `http://localhost:8000/`; the panel notes "set PUBLIC_APP_URL for a shareable link". |
| Installer preflight fails | Pass/fail table + remediation, exit 1, no changes made. |
| Installer re-run | venv reused, deps upgraded, `hub.local.bat` untouched (unless `-Reconfigure`), service updated in place, restarted. |
| `pyodbc` import fails in preflight | Treated as "Access driver missing" with the download link (covers both "no pyodbc" and "no engine"). |

## Testing

New/extended (Hub, `pytest`):

- `access-hub/test_app_serving.py` (new):
  - `GET /` → 200, body contains `rel="manifest"`.
  - `GET /manifest.json` → 200, `application/json`, has `"id"`.
  - `GET /icons/icon-192.png` → 200 `image/png` (once a real build exists;
    placeholder build may skip — guard with `pytest.mark.skipif` on file
    presence).
  - `GET /nonexistent/deep/link` → 200 and is `index.html` (SPA fallback).
  - `GET /api/queue/does-not-exist` → 404 **and** `content-type` is JSON, not
    HTML (fallback exclusion).
  - `GET /dashboard` → still the console (not the app shell).
  - The catch-all is the last route: assert on `app.routes` ordering, or
    assert `/dashboard` and `/health` still resolve to their own handlers.
- `access-hub/test_dashboard_template.py` (extend):
  - "Add a worker device" panel present; `/dashboard/qr.svg` referenced.
  - `GET /dashboard/qr.svg` → 200 `image/svg+xml` with auth;
    401/redirect without (parametrized like the existing auth tests).
- `access-hub/requirements.txt` — `segno` pinned.

Manual (in the spec's companion checklist, added to `docs/MANUAL-TEST-PLAN.md`):

- `deploy/build-web.ps1` on a clean checkout produces a `deploy/webroot/`
  that the Hub serves; `/` loads the app in a browser.
- `deploy/install.ps1 -CheckOnly` on a machine missing each prereq prints the
  right remediation.
- Full `install.ps1` on a staging Windows box: service registered, `/health`
  ok, dashboard QR scans to a working app URL from a phone on the same LAN.
- Re-run `install.ps1`: no clobber, service restarts cleanly.

Frontend: no automated tests today (`DEPLOY-READINESS.md` notes the gap).
A one-line assertion that `HUB_BASE_URL` is `''` when the env var is unset can
be added if a test harness is stood up; not blocking here.

## Files

Changed: `inventory/frontend/lib/api.ts`, `inventory/frontend/public/manifest.json`,
`inventory/frontend/.env`, `access-hub/main.py`, `access-hub/config.py`,
`access-hub/requirements.txt`, `access-hub/templates/dashboard.html`,
`access-hub/test_dashboard_template.py`, `deploy/run-hub.bat`,
`docs/RUNBOOK.md`, `docs/MANUAL-TEST-PLAN.md`.

New: `deploy/install.ps1`, `deploy/build-web.ps1`, `deploy/vendor/nssm.exe`,
`deploy/webroot/.gitkeep`, `deploy/webroot/index.html` (placeholder),
`access-hub/test_app_serving.py`.

Possibly removed: `deploy/install-service.ps1` (folded into `install.ps1`;
update `RUNBOOK.md` references either way).

## Rollout

1. Land the code (Hub serving + tests, frontend URL, installer, build script).
2. Run `deploy/build-web.ps1`, commit `deploy/webroot/`.
3. Update `RUNBOOK.md` §2 to the one-command flow.
4. Dry-run `install.ps1` on a staging box against a **copy** of a client
   `.accdb` (never the live `Z:\` file), per existing test discipline.
