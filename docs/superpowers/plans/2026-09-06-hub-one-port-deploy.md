# Hub One-Port Deploy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the Access Hub serve the worker PWA from the same origin on one port, add a QR-code onboarding panel to the dashboard, and wrap first-time setup into one idempotent PowerShell installer.

**Architecture:** The Hub (FastAPI/uvicorn) gains a last-registered catch-all route that serves the built app from `deploy/webroot/` (committed), with an `index.html` SPA fallback for deep links; all existing `/api/*`, `/dashboard*`, `/health`, `/static/*` routes keep winning because they are registered earlier. The frontend's API client switches its default base URL to `''` (relative) so it calls its own origin. A new `deploy/install.ps1` does preflight → venv → config prompt → NSSM service → start/verify; a new `deploy/build-web.ps1` builds the app locally and stages it into `deploy/webroot/`.

**Tech Stack:** Python 3.10+, FastAPI, Starlette `FileResponse`, `segno` (pure-Python QR), pytest + `fastapi.testclient`; Expo (React Native web, static export); Windows PowerShell 5.1, NSSM.

**Spec:** `docs/superpowers/specs/2026-09-06-hub-one-port-deploy-design.md`

## Global Constraints

- Hub runs single-process only: `uvicorn ... --workers 1`. Never add workers.
- The catch-all app-serving route MUST be the last route registered in `access-hub/main.py`. Every explicit route stays above it.
- App-serving routes MUST never shadow API/console routes: paths under `api/`, `static/`, `dashboard`, and exact `health` / `favicon.ico` / `openapi.json` / `docs` / `redoc` must not fall back to `index.html`.
- Path-traversal guard on every file served from `WEBROOT`: resolve the candidate and confirm it is inside `WEBROOT` before returning it.
- `deploy/webroot/` is git-tracked. `inventory/frontend/dist/` stays in `.gitignore` — never un-ignore it.
- New Python dependency pinned exactly: `segno==1.6.1`.
- Windows scripts are Windows PowerShell 5.1: no `&&`/`||`, no ternary, no `??`; use `; if ($?) { }`. Batch files stay CRLF (enforced by `.gitattributes`).
- Do not auto-download or execute any binary in the installer. Missing prerequisites are reported with links and commands, never fetched.
- Tests run from `access-hub/`: `cd access-hub && python -m pytest`.
- The hermetic suite must stay green: `cd access-hub && python -m pytest -q` (access-marked tests excluded by default).

---

### Task 1: Hub serves the built app at `/`

**Files:**
- Modify: `access-hub/main.py` (imports near line 1-16; replace `root()` at lines 160-163; add module constants after line 157; add catch-all as the final route at end of file, currently ends at the `/api/sync-all` handler near line 841)
- Create: `deploy/webroot/.gitkeep`
- Create: `deploy/webroot/index.html` (placeholder, replaced by `build-web.ps1`)
- Create: `deploy/webroot/manifest.json` (placeholder, replaced by `build-web.ps1`)
- Test: `access-hub/test_app_serving.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces:
  - Module-level in `main.py`: `WEBROOT: pathlib.Path` (resolved), `_WEBROOT_INDEX: pathlib.Path`, `_resolve_app_url(request: fastapi.Request) -> str` (used by Task 3 and Task 4), `_asset_response(path: pathlib.Path) -> fastapi.responses.FileResponse`, `_safe_webroot_file(rel_path: str) -> pathlib.Path | None`.
  - Behaviour: `GET /` → app shell or a 503 text page; `GET /{any non-reserved path}` → a real file under `WEBROOT` or `index.html`.

- [ ] **Step 1: Write the failing test**

Create `access-hub/test_app_serving.py`:

```python
"""
Guards for serving the built worker app (deploy/webroot) from the Hub.

The Hub must serve the app at "/" without ever shadowing an API or console
route, and unknown client-side paths must fall back to index.html so deep
links and hard refreshes work.
"""
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)

WEBROOT = Path(__file__).resolve().parent.parent / "deploy" / "webroot"
_HAS_REAL_BUILD = (WEBROOT / "_expo").is_dir()


def test_root_serves_the_app_shell():
    r = client.get("/")
    assert r.status_code == 200
    assert 'rel="manifest"' in r.text


def test_manifest_is_served_from_webroot():
    r = client.get("/manifest.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")


def test_unknown_deep_link_falls_back_to_index_html():
    r = client.get("/transactions/some-client-route")
    assert r.status_code == 200
    assert 'rel="manifest"' in r.text  # it's the SPA shell, not a 404


def test_api_404_stays_json_not_html():
    r = client.get("/api/queue/definitely-not-a-real-id")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert "rel=\"manifest\"" not in r.text


def test_dashboard_route_is_not_the_app_shell():
    # /dashboard renders the console (or redirects to its login), never webroot/index.html
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code in (200, 303)
    if r.status_code == 200:
        assert "Operations console" in r.text or "Transaction queue" in r.text


def test_health_still_works():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] in {"ok", "attention", "degraded"}


def test_path_traversal_never_serves_repo_files():
    # A normalised path that isn't in webroot is fine to answer with the SPA
    # shell (200) — that's client-side routing. What must NEVER happen is the
    # real file's contents leaking out.
    for attempt in ("/%2e%2e/%2e%2e/config.py", "/..%2f..%2fconfig.py", "/static/../../main.py"):
        r = client.get(attempt)
        assert "get_db_connection" not in r.text  # a token only the real source has
        assert "DASHBOARD_PASSWORD" not in r.text


def test_catch_all_is_the_last_route():
    # The catch-all must be registered last so explicit routes win.
    paths = [getattr(r, "path", None) for r in app.routes]
    assert paths[-1] == "/{full_path:path}", f"last route is {paths[-1]!r}, expected the catch-all"


@pytest.mark.skipif(not _HAS_REAL_BUILD, reason="no real expo build staged in deploy/webroot")
def test_hashed_assets_get_immutable_cache():
    # find one hashed asset from the built index.html
    idx = client.get("/").text
    m = re.search(r'/_expo/[^"\']+', idx)
    assert m, "no /_expo/ asset referenced by index.html"
    r = client.get(m.group(0))
    assert r.status_code == 200
    assert "immutable" in r.headers.get("cache-control", "")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd access-hub && python -m pytest test_app_serving.py -q`
Expected: FAIL — `test_root_serves_the_app_shell` gets a 307 redirect to `/dashboard` (current `root()` behaviour); `test_catch_all_is_the_last_route` fails (no such route); others error or fail.

- [ ] **Step 3: Add the placeholder webroot**

Create `deploy/webroot/.gitkeep` (empty file).

Create `deploy/webroot/index.html`:

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="manifest" href="/manifest.json">
  <title>Chicago BiFold Inventory</title>
</head>
<body>
  <p>The worker app has not been built yet. On a dev machine run
     <code>deploy/build-web.ps1</code>, commit <code>deploy/webroot/</code>,
     and redeploy. The API is at <code>/api</code>, the console at
     <code>/dashboard</code>.</p>
</body>
</html>
```

Create `deploy/webroot/manifest.json` (placeholder mirroring `inventory/frontend/public/manifest.json`):

```json
{
  "name": "Chicago BiFold Inventory",
  "short_name": "CBF Inventory",
  "id": "/",
  "start_url": "/",
  "scope": "/",
  "display": "standalone",
  "orientation": "portrait",
  "background_color": "#00305E",
  "theme_color": "#00305E",
  "icons": []
}
```

- [ ] **Step 4: Implement the serving code in `main.py`**

Add `import os` to the top import block (after `import logging`).

Add `PlainTextResponse` to the responses import:

```python
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
```

After `_STARTED_AT = datetime.now(timezone.utc)` (near line 157) add:

```python
# ── Serving the built worker app (deploy/webroot) ──────────────────────────
# One origin, one port: the Hub serves the PWA so workers just open its URL.
# deploy/webroot/ is produced by deploy/build-web.ps1 and committed.
WEBROOT = Path(
    os.environ.get("WEBROOT_DIR", "")
    or (Path(__file__).resolve().parent.parent / "deploy" / "webroot")
).resolve()
_WEBROOT_INDEX = WEBROOT / "index.html"

# GET paths that belong to the API / console. These never fall back to the
# SPA shell — they 404 as themselves so callers see a real error.
_RESERVED_PREFIXES = ("api/", "static/", "dashboard")
_RESERVED_EXACT = {"health", "favicon.ico", "openapi.json", "docs", "redoc"}
_IMMUTABLE_PREFIXES = ("_expo/",)


def _asset_response(path: Path) -> FileResponse:
    """FileResponse with a cache policy: hashed bundles forever, HTML never."""
    rel = path.relative_to(WEBROOT).as_posix()
    if rel.startswith(_IMMUTABLE_PREFIXES):
        cache = "public, max-age=31536000, immutable"
    elif rel == "manifest.json" or rel.endswith(".html"):
        cache = "no-cache"
    else:
        cache = "public, max-age=3600"
    return FileResponse(path, headers={"Cache-Control": cache})


def _safe_webroot_file(rel_path: str) -> Optional[Path]:
    """An existing regular file inside WEBROOT for rel_path, or None (blocks ..)."""
    if not rel_path:
        return None
    candidate = (WEBROOT / rel_path).resolve()
    try:
        candidate.relative_to(WEBROOT)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _resolve_app_url(request: Request) -> str:
    """The URL a worker device should open — trailing slash, no path."""
    if config.PUBLIC_APP_URL:
        return config.PUBLIC_APP_URL.rstrip("/") + "/"
    host = request.headers.get("host")
    if host:
        scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
        return f"{scheme}://{host}/"
    return "http://localhost:8000/"
```

> `Optional` is already imported (`from typing import List, Optional`). `config.PUBLIC_APP_URL` is added in Task 3 — until then this reference does not execute at import time (it is inside a function), but Task 3 runs before any code path calls `_resolve_app_url`. If implementing strictly in order, add `PUBLIC_APP_URL = ""` to `config.py` now as a one-liner and let Task 3 flesh out the comment.

Replace the current `root()` (lines 160-163):

```python
@app.get("/", include_in_schema=False)
def root():
    """Bare host -> the worker app. The ops console is at /dashboard."""
    if _WEBROOT_INDEX.is_file():
        return _asset_response(_WEBROOT_INDEX)
    return PlainTextResponse(
        "Worker app not built. Run deploy/build-web.ps1 and redeploy.\n"
        "API is at /api, console at /dashboard.\n",
        status_code=503,
    )
```

At the very end of `main.py` (after the last existing handler) add the catch-all — it must be the final `@app.get` in the file:

```python
# ── MUST BE LAST ──────────────────────────────────────────────────────────
# Everything not matched above: serve a real file from deploy/webroot, else
# the SPA shell so client-side routes and hard refreshes resolve.
@app.get("/{full_path:path}", include_in_schema=False)
def spa_catch_all(full_path: str):
    norm = full_path.lstrip("/")
    if norm in _RESERVED_EXACT or norm.startswith(_RESERVED_PREFIXES):
        raise HTTPException(status_code=404)
    hit = _safe_webroot_file(norm)
    if hit is not None:
        return _asset_response(hit)
    if _WEBROOT_INDEX.is_file():
        return _asset_response(_WEBROOT_INDEX)
    raise HTTPException(status_code=404)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `cd access-hub && python -m pytest test_app_serving.py -q`
Expected: PASS (the `test_hashed_assets_get_immutable_cache` case is skipped until a real build is staged).

- [ ] **Step 6: Run the full hermetic suite for regressions**

Run: `cd access-hub && python -m pytest -q`
Expected: all previously-passing tests still pass; `test_health.py`, `test_dashboard_template.py`, `test_main.py` unaffected.

- [ ] **Step 7: Commit**

```bash
git add access-hub/main.py access-hub/test_app_serving.py deploy/webroot/
git commit -m "feat(hub): serve the worker app from deploy/webroot at /

The bare host now returns the PWA shell instead of redirecting to
/dashboard. A last-registered catch-all serves real files from
deploy/webroot and falls back to index.html for client-side routes;
api/, static/, dashboard, and health never fall through.

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"
```

---

### Task 2: Frontend uses a relative Hub URL

**Files:**
- Modify: `inventory/frontend/lib/api.ts:7`
- Modify: `inventory/frontend/public/manifest.json`
- Test: none automated (no frontend harness in this repo — `docs/DEPLOY-READINESS.md` notes the gap); verify with the node one-liner in Step 3.

**Interfaces:**
- Consumes: nothing.
- Produces: `HUB_BASE_URL` exported from `lib/api.ts` is `''` when `EXPO_PUBLIC_HUB_URL` is unset; unchanged when it is set.

- [ ] **Step 1: Change the default base URL**

In `inventory/frontend/lib/api.ts`, line 7 currently:

```ts
const HUB_BASE_URL = process.env.EXPO_PUBLIC_HUB_URL || 'http://localhost:8000';
```

Replace with:

```ts
// Empty default = same-origin: in production the Hub serves this app, so
// requests go to its own origin (`/api/...`). Dev overrides via
// EXPO_PUBLIC_HUB_URL in inventory/frontend/.env to point at a running Hub.
const HUB_BASE_URL = process.env.EXPO_PUBLIC_HUB_URL ?? '';
```

Note: `?? ''` not `|| ''` so an explicit empty string in the environment is honoured. `${HUB_BASE_URL}${path}` with an empty base yields `/api/...`, which `fetch` resolves against the page origin. `partImageUrl()` returns a relative `/api/parts/...` string, valid in `<img src>`.

Do NOT edit `inventory/frontend/.env` — it already sets `EXPO_PUBLIC_HUB_URL` for dev.

- [ ] **Step 2: Add a stable manifest id**

In `inventory/frontend/public/manifest.json`, add `"id": "/"` immediately after the `"short_name"` line. Leave `start_url` and `scope` as `"/"` (add `"scope": "/"` if absent). Result head:

```json
{
  "name": "Chicago BiFold Inventory",
  "short_name": "CBF Inventory",
  "id": "/",
  "start_url": "/",
  "scope": "/",
  "display": "standalone",
```

- [ ] **Step 3: Verify the resolution logic**

Run (from repo root, no build needed):

```bash
node -e "process.env.EXPO_PUBLIC_HUB_URL=''; const s=require('fs').readFileSync('inventory/frontend/lib/api.ts','utf8'); console.log(/\?\?\s*''/.test(s) ? 'relative-default OK' : 'FAIL')"
```

Expected: `relative-default OK`.

Confirm the manifest is valid JSON:

```bash
node -e "JSON.parse(require('fs').readFileSync('inventory/frontend/public/manifest.json','utf8')); console.log('manifest OK')"
```

Expected: `manifest OK`.

- [ ] **Step 4: Commit**

```bash
git add inventory/frontend/lib/api.ts inventory/frontend/public/manifest.json
git commit -m "feat(frontend): default to a same-origin Hub URL

With the Hub serving the app, the API is on the same origin. Default
HUB_BASE_URL to '' (relative); dev keeps its EXPO_PUBLIC_HUB_URL
override. Add a stable manifest id.

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"
```

---

### Task 3: QR onboarding endpoint + `PUBLIC_APP_URL` config

**Files:**
- Modify: `access-hub/requirements.txt`
- Modify: `access-hub/config.py` (near the `DASHBOARD_PASSWORD` block, ~line 111)
- Modify: `access-hub/main.py` (add the `/dashboard/qr.svg` route near the other `/dashboard*` routes, ~line 730, BEFORE the catch-all)
- Test: `access-hub/test_dashboard_template.py` (extend)

**Interfaces:**
- Consumes: `_resolve_app_url` from Task 1; `dashboard_auth.auth_state` (existing).
- Produces: `GET /dashboard/qr.svg` → `image/svg+xml` when authed, `303` to login otherwise. `config.PUBLIC_APP_URL: str`.

- [ ] **Step 1: Write the failing tests**

Append to `access-hub/test_dashboard_template.py`:

```python
# ── worker-device onboarding QR ───────────────────────────────────────────
def test_qr_redirects_to_login_without_auth(monkeypatch):
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    r = client.get("/dashboard/qr.svg", follow_redirects=False)
    assert r.status_code == 303
    assert "/dashboard/login" in r.headers["location"]


def test_qr_svg_is_served_when_allowed(monkeypatch):
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "")   # unprotected -> allowed
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    r = client.get("/dashboard/qr.svg")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in r.content


def test_qr_encodes_public_app_url_when_set(monkeypatch):
    import config
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "")
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://hub.example.com")
    r = client.get("/dashboard/qr.svg")
    assert r.status_code == 200
    # segno SVG embeds the payload only as modules, so just assert it renders;
    # URL selection is covered by test_resolve_app_url below.
    assert b"<svg" in r.content
```

Also add a direct unit test for URL resolution (new file `access-hub/test_app_url.py`):

```python
from types import SimpleNamespace

import pytest

import config
import main


def _req(host="hub.local:8000", scheme="http", xfp=None):
    headers = {"host": host}
    if xfp:
        headers["x-forwarded-proto"] = xfp
    return SimpleNamespace(headers=headers, url=SimpleNamespace(scheme=scheme))


def test_resolve_app_url_prefers_public_app_url(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://hub.example.com/")
    assert main._resolve_app_url(_req()) == "https://hub.example.com/"


def test_resolve_app_url_falls_back_to_host_header(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "")
    assert main._resolve_app_url(_req(host="10.0.0.5:8000")) == "http://10.0.0.5:8000/"


def test_resolve_app_url_honours_forwarded_proto(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "")
    assert main._resolve_app_url(_req(xfp="https")) == "https://hub.local:8000/"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd access-hub && python -m pytest test_app_url.py test_dashboard_template.py -q -k "qr or resolve_app_url"`
Expected: FAIL — `main._resolve_app_url` exists (from Task 1) but `config.PUBLIC_APP_URL` is missing → `AttributeError`; `/dashboard/qr.svg` → 404.

- [ ] **Step 3: Add the dependency**

In `access-hub/requirements.txt`, add after the `jinja2` line:

```
segno==1.6.1  # pure-Python QR for the dashboard worker-onboarding panel
```

Install it: `cd access-hub && python -m pip install segno==1.6.1`

- [ ] **Step 4: Add the config value**

In `access-hub/config.py`, near `DASHBOARD_PASSWORD` (~line 111), add:

```python
# Absolute URL a worker device should open to reach this app (trailing slash
# optional). Used for the dashboard onboarding QR. When unset, the QR falls
# back to whatever Host the operator used to reach the dashboard.
PUBLIC_APP_URL: str = os.getenv("PUBLIC_APP_URL", "").strip()
```

- [ ] **Step 5: Add the route in `main.py`**

Add imports at the top:

```python
from io import BytesIO
import segno
```

Immediately after the `get_dashboard` handler (before `@app.get("/api/dashboard-data")`, ~line 749) add:

```python
@app.get("/dashboard/qr.svg", include_in_schema=False)
def dashboard_qr(request: Request):
    """QR for the worker-app URL, shown on the dashboard onboarding panel."""
    if not dashboard_auth.auth_state(request)["allowed"]:
        return RedirectResponse(url="/dashboard/login?next=/dashboard", status_code=303)
    qr = segno.make(_resolve_app_url(request), error="m")
    buf = BytesIO()
    qr.save(buf, kind="svg", scale=6, border=2)
    return Response(
        content=buf.getvalue(),
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )
```

`Response` is already imported (`from fastapi import ... Response`).

- [ ] **Step 6: Run the tests to verify they pass**

Run: `cd access-hub && python -m pytest test_app_url.py test_dashboard_template.py -q`
Expected: PASS.

- [ ] **Step 7: Run the full suite**

Run: `cd access-hub && python -m pytest -q`
Expected: all green. `test_dashboard_template.py::test_inline_js_parses` still passes (no JS changed yet).

- [ ] **Step 8: Commit**

```bash
git add access-hub/requirements.txt access-hub/config.py access-hub/main.py access-hub/test_dashboard_template.py access-hub/test_app_url.py
git commit -m "feat(hub): /dashboard/qr.svg for worker-device onboarding

Renders a QR (segno, pure-Python) for the worker-app URL, behind the
existing dashboard auth. URL comes from PUBLIC_APP_URL or the request
Host. Adds PUBLIC_APP_URL to config.

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"
```

---

### Task 4: "Add a worker device" dashboard panel

**Files:**
- Modify: `access-hub/main.py` (`get_dashboard`, ~line 730 — add `app_url` to the template context)
- Modify: `access-hub/templates/dashboard.html` (new panel after the `panel--users` "App users" panel, ~line 400)
- Test: `access-hub/test_dashboard_template.py` (extend)

**Interfaces:**
- Consumes: `_resolve_app_url` from Task 1; the rendered `app_url` context var.
- Produces: dashboard HTML contains an `<img src="/dashboard/qr.svg">` panel and the resolved URL text.

- [ ] **Step 1: Write the failing test**

Append to `access-hub/test_dashboard_template.py`:

```python
def test_add_device_panel_present(page):
    assert "Add a worker device" in page
    assert 'src="/dashboard/qr.svg"' in page


def test_add_device_panel_shows_a_url(page):
    # the resolved app URL is rendered as selectable text (testclient Host)
    assert re.search(r"http://testserver/?", page)
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd access-hub && python -m pytest test_dashboard_template.py -q -k add_device`
Expected: FAIL — panel not in the template.

- [ ] **Step 3: Pass `app_url` into the template context**

In `access-hub/main.py`, `get_dashboard`, after `data["auth_warning"] = state["unprotected"]` add:

```python
    data["app_url"] = _resolve_app_url(request)
```

- [ ] **Step 4: Add the panel to `dashboard.html`**

Immediately after the closing `</div>` of the `panel--users` "App users" panel (the block that ends right before the `<div class="modal-bg" id="user-modal-bg">` line, ~line 401), insert:

```html
  <div class="panel panel--users" style="margin-top:14px;">
    <h2><span>Add a worker device</span></h2>
    <div class="body">
      <p class="intro">
        On the <strong>same Wi-Fi</strong> as this PC, open this link on the
        phone (or scan the code), then use the browser&rsquo;s
        <em>Add to Home Screen</em>.
      </p>
      <div class="qr-row">
        <img src="/dashboard/qr.svg" alt="QR code for the worker app URL"
             width="150" height="150" class="qr-img">
        <code class="qr-url">{{ app_url }}</code>
      </div>
    </div>
  </div>
```

Add these rules to the `<style>` block, right after the `.panel.panel--users .empty` rule added earlier:

```css
    .qr-row { display:flex; gap:18px; align-items:center; flex-wrap:wrap; }
    .qr-img { border:1px solid var(--border); border-radius:8px; background:#fff; flex:none; }
    .qr-url { font-family:var(--mono); font-size:13px; user-select:all; word-break:break-all; color:var(--text); }
```

`var(--border)`, `var(--mono)`, `var(--text)` are all defined in `:root` — `test_css_custom_properties_are_all_defined` will pass.

- [ ] **Step 5: Run the dashboard tests**

Run: `cd access-hub && python -m pytest test_dashboard_template.py -q`
Expected: PASS, including `test_css_custom_properties_are_all_defined`, `test_no_unrendered_jinja_left_in_output`, and `test_inline_js_parses`.

- [ ] **Step 6: Visual check (optional, if a browser tool is available)**

Start the Hub (`cd access-hub && python -m uvicorn main:app --port 8199`), open `http://localhost:8199/dashboard`, confirm the panel renders with the QR image and URL aligned, matching the "App users" panel styling. Stop the server.

- [ ] **Step 7: Commit**

```bash
git add access-hub/main.py access-hub/templates/dashboard.html access-hub/test_dashboard_template.py
git commit -m "feat(hub): dashboard panel to onboard a worker device by QR

Shows the worker-app URL and a scannable QR, styled like the App users
panel.

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"
```

---

### Task 5: `deploy/build-web.ps1` — build the app and stage it

**Files:**
- Create: `deploy/build-web.ps1`
- Modify: `.gitignore` — no change needed; confirm `deploy/webroot/` is not matched by any pattern (the bare `dist/` rule does not match it).
- Test: manual (documented in Task 7's checklist). PowerShell is not unit-tested in this repo.

**Interfaces:**
- Consumes: `inventory/frontend/` (Expo project), Node 20+ on the dev machine.
- Produces: `deploy/webroot/` populated with the static export (`index.html`, `manifest.json`, `_expo/`, `icons/`, per-route `.html` files), `.gitkeep` preserved.

- [ ] **Step 1: Create the script**

Create `deploy/build-web.ps1`:

```powershell
#Requires -Version 5.1
<#
    Build the worker web app and stage it into deploy/webroot/ (git-tracked).

    Run this on a DEV machine with Node 20+ installed. The Hub PC never needs
    Node — it just serves deploy/webroot/. After running, commit the result:

        git add deploy/webroot ; git commit -m "chore(deploy): rebuild worker web bundle"

    -SkipInstall   skip "npm ci" (use when node_modules is already current)
#>
param([switch]$SkipInstall)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
$fe   = Join-Path $repo "inventory\frontend"
$web  = Join-Path $here "webroot"
$dist = Join-Path $fe "dist"

if (-not (Test-Path (Join-Path $fe "package.json"))) {
    throw "inventory/frontend not found at $fe"
}

Push-Location $fe
try {
    if (-not $SkipInstall) {
        Write-Host "==> npm ci"
        npm ci
        if (-not $?) { throw "npm ci failed" }
    }
    Write-Host "==> expo export (web, static)"
    npx expo export --platform web
    if (-not $?) { throw "expo export failed" }
}
finally {
    Pop-Location
}

if (-not (Test-Path (Join-Path $dist "index.html"))) {
    throw "expo export produced no dist/index.html at $dist"
}

Write-Host "==> staging $dist -> $web"
if (-not (Test-Path $web)) { New-Item -ItemType Directory -Path $web | Out-Null }
robocopy $dist $web /MIR /NFL /NDL /NJH /NJS /NP | Out-Null
# robocopy exit codes < 8 are success (0-7); >= 8 is a real failure
if ($LASTEXITCODE -ge 8) { throw "robocopy failed with code $LASTEXITCODE" }
$global:LASTEXITCODE = 0

New-Item -ItemType File -Force -Path (Join-Path $web ".gitkeep") | Out-Null

Write-Host ""
Write-Host "Done. Review and commit:"
Write-Host "    git add deploy/webroot"
Write-Host "    git commit -m `"chore(deploy): rebuild worker web bundle`""
```

- [ ] **Step 2: Syntax-check the script**

Run:

```bash
powershell -NoProfile -Command "[void][System.Management.Automation.Language.Parser]::ParseFile('deploy/build-web.ps1',[ref]$null,[ref]$null); Write-Host 'parse OK'"
```

Expected: `parse OK`.

- [ ] **Step 3: Run it for real (dev machine with Node)**

Run: `powershell -NoProfile -File deploy/build-web.ps1`
Expected: `deploy/webroot/` now contains `index.html`, `manifest.json`, `_expo/`, `icons/`; `.gitkeep` still present. `git status` shows the new/changed files under `deploy/webroot/`.

- [ ] **Step 4: Verify the Hub serves the real build**

Run: `cd access-hub && python -m pytest test_app_serving.py -q`
Expected: PASS, and `test_hashed_assets_get_immutable_cache` now RUNS (not skipped) and passes.

- [ ] **Step 5: Commit**

```bash
git add deploy/build-web.ps1 deploy/webroot
git commit -m "chore(deploy): build-web.ps1 + first staged worker bundle

build-web.ps1 runs expo export on a dev machine and mirrors dist/ into
deploy/webroot/ (tracked). The Hub PC needs no Node.

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"
```

---

### Task 6: `deploy/install.ps1` — one-command first-time setup

**Files:**
- Create: `deploy/install.ps1`
- Create: `deploy/vendor/README.md` (how to obtain `nssm.exe`; the binary is added out-of-band, never downloaded by a script)
- Modify: `deploy/run-hub.bat` (line 83 — prefer the venv Python)
- Test: `install.ps1 -CheckOnly` path + manual checklist (Task 7).

**Interfaces:**
- Consumes: `access-hub/requirements.txt`, `deploy/run-hub.bat`, `deploy/hub.local.bat.example`, `deploy/vendor/nssm.exe` (or `nssm` on PATH).
- Produces: a `<repo>/.venv`, a filled `deploy/hub.local.bat`, a registered+started `ChicagoAccessHub` service.

- [ ] **Step 1: Point `run-hub.bat` at the venv Python**

In `deploy/run-hub.bat`, replace the final line:

```bat
python -m uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
```

with:

```bat
set HUB_PY=python
if exist "%~dp0..\.venv\Scripts\python.exe" set HUB_PY=%~dp0..\.venv\Scripts\python.exe
"%HUB_PY%" -m uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
```

Keep CRLF line endings (the file is `text eol=crlf` in `.gitattributes`).

- [ ] **Step 2: Create `deploy/vendor/README.md`**

```markdown
# deploy/vendor

## nssm.exe

`install.ps1` registers the Hub as a Windows service using **NSSM**
(the Non-Sucking Service Manager), which is public domain.

It is **not** downloaded automatically. Get it once and drop it here:

1. Download the latest release zip from https://nssm.cc/download
2. Extract `win64/nssm.exe`
3. Place it at `deploy/vendor/nssm.exe`

Alternatively install NSSM so `nssm` is on PATH (e.g. `choco install nssm`);
`install.ps1` will use that if `deploy/vendor/nssm.exe` is absent.

`nssm.exe` is intentionally git-ignored — see `.gitignore`.
```

Add to `.gitignore` (under a new `# deploy vendor binaries` heading):

```
deploy/vendor/nssm.exe
```

- [ ] **Step 3: Create `deploy/install.ps1`**

```powershell
#Requires -Version 5.1
<#
    Access Hub — one-command first-time setup for a client Windows PC.

    Idempotent: safe to re-run to update dependencies or restart the service.

        .\deploy\install.ps1              full install / update
        .\deploy\install.ps1 -CheckOnly   preflight only, change nothing
        .\deploy\install.ps1 -Reconfigure re-prompt for config even if it exists

    Prerequisites it CHECKS (never installs): 64-bit Python 3.10+, the 64-bit
    Microsoft Access Database Engine, and NSSM. Missing ones are reported with
    download links.
#>
param(
    [switch]$CheckOnly,
    [switch]$Reconfigure,
    [string]$ServiceName = "ChicagoAccessHub"
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
$venv = Join-Path $repo ".venv"
$venvPy = Join-Path $venv "Scripts\python.exe"
$reqs = Join-Path $repo "access-hub\requirements.txt"
$localBat = Join-Path $here "hub.local.bat"
$exampleBat = Join-Path $here "hub.local.bat.example"
$runBat = Join-Path $here "run-hub.bat"
$logDir = Join-Path $repo "access-hub\logs"

function Fail($msg) { Write-Host "  [FAIL] $msg" -ForegroundColor Red }
function Ok($msg)   { Write-Host "  [ ok ] $msg" -ForegroundColor Green }
function Note($msg) { Write-Host "         $msg" -ForegroundColor DarkGray }

# ── 1. preflight ─────────────────────────────────────────────────────────
Write-Host "Preflight checks"
$problems = 0

# Python: on PATH, >= 3.10, 64-bit
$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) {
    Fail "Python not on PATH."
    Note "Install 64-bit Python 3.10+ from https://www.python.org/downloads/windows/"
    Note "Tick 'Add python.exe to PATH' in the installer."
    $problems++
} else {
    $info = & python -c "import struct,sys;print(struct.calcsize('P')*8);print('%d.%d'%sys.version_info[:2])"
    $bits = [int]$info[0]; $ver = [version]$info[1]
    if ($bits -ne 64) { Fail "Python is $bits-bit; the Access engine needs 64-bit Python."; $problems++ }
    elseif ($ver -lt [version]"3.10") { Fail "Python $ver is too old; need 3.10+."; $problems++ }
    else { Ok "Python $ver (64-bit)" }
}

# Access Database Engine, via pyodbc drivers. Use the venv python if present,
# else system python; if neither pyodbc is importable, report the engine.
$driverProbe = @'
import sys
try:
    import pyodbc
except Exception:
    print("NO_PYODBC"); sys.exit(0)
print("HAVE" if any("Microsoft Access Driver" in d for d in pyodbc.drivers()) else "NO_DRIVER")
'@
$probePy = if (Test-Path $venvPy) { $venvPy } elseif ($py) { "python" } else { $null }
if ($probePy) {
    $res = ($driverProbe | & $probePy -)
    switch -Wildcard ($res) {
        "*HAVE*"     { Ok "Access Database Engine (Microsoft Access Driver present)" }
        "*NO_DRIVER*" {
            Fail "Microsoft Access Database Engine not found (64-bit)."
            Note "Download 'Access Database Engine 2016 Redistributable' (x64) from"
            Note "https://www.microsoft.com/en-us/download/details.aspx?id=54920"
            Note "If 32-bit Office is installed, run:  AccessDatabaseEngine_X64.exe /quiet"
            $problems++
        }
        default {
            # NO_PYODBC — can't tell yet; deps step installs pyodbc, re-run resolves it
            Note "pyodbc not importable yet; will be installed with dependencies, then re-run to confirm the driver."
        }
    }
}

# NSSM
$nssm = Join-Path $here "vendor\nssm.exe"
if (-not (Test-Path $nssm)) {
    $onPath = (Get-Command nssm -ErrorAction SilentlyContinue)
    if ($onPath) { $nssm = $onPath.Source; Ok "NSSM ($nssm)" }
    else {
        Fail "NSSM not found."
        Note "See deploy/vendor/README.md — download win64/nssm.exe from https://nssm.cc/download"
        Note "and place it at deploy/vendor/nssm.exe (or put 'nssm' on PATH)."
        $problems++
    }
} else { Ok "NSSM (deploy/vendor/nssm.exe)" }

if ($problems -gt 0) {
    Write-Host ""
    Write-Host "$problems prerequisite(s) missing. Fix the above and re-run." -ForegroundColor Red
    exit 1
}
Write-Host "All prerequisites present." -ForegroundColor Green
if ($CheckOnly) { exit 0 }

# ── 2. venv + dependencies ──────────────────────────────────────────────
Write-Host ""
Write-Host "Python environment"
if (-not (Test-Path $venvPy)) {
    & python -m venv $venv
    if (-not $?) { throw "venv creation failed" }
    Ok "created .venv"
} else { Ok ".venv exists" }
& $venvPy -m pip install --upgrade pip | Out-Null
& $venvPy -m pip install -r $reqs
if (-not $?) { throw "pip install failed" }
Ok "dependencies installed"

# ── 3. config ──────────────────────────────────────────────────────────
Write-Host ""
Write-Host "Configuration"
if ((Test-Path $localBat) -and -not $Reconfigure) {
    Ok "deploy/hub.local.bat exists (use -Reconfigure to redo)"
} else {
    $pw   = Read-Host "Dashboard password (protects the ops console)" -AsSecureString
    $pwPlain = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
        [Runtime.InteropServices.Marshal]::SecureStringToBSTR($pw))
    $accdb = Read-Host "Full path to the Access .accdb (e.g. Z:\Database\DBMS_be.accdb)"
    $imgs  = Read-Host "Part-image folder (blank = Z:\Database\Part Images)"
    if (-not $imgs) { $imgs = "Z:\Database\Part Images" }
    $appUrl = Read-Host "Public app URL for the onboarding QR (blank = auto-detect from Host)"

    $lines = @(
        "@echo off",
        "REM  Machine-local secrets and overrides. NOT tracked in git.",
        "set DASHBOARD_PASSWORD=$pwPlain",
        "set ACCESS_DB_PATH=$accdb",
        "set PART_IMAGE_BASE_DIR=$imgs"
    )
    if ($appUrl) { $lines += "set PUBLIC_APP_URL=$appUrl" }
    Set-Content -Path $localBat -Value $lines -Encoding ascii
    Ok "wrote deploy/hub.local.bat"
}

# ── 4. validate paths ──────────────────────────────────────────────────
$accPath = (Select-String -Path $localBat -Pattern '^set ACCESS_DB_PATH=(.+)$').Matches.Groups[1].Value
if ($accPath -and -not (Test-Path $accPath)) {
    Write-Host "  [FATAL] ACCESS_DB_PATH not reachable: $accPath" -ForegroundColor Red
    Note "Is the share mounted for the account that will run the service?"
    exit 1
}
Ok "ACCESS_DB_PATH reachable"

# ── 5. service ─────────────────────────────────────────────────────────
Write-Host ""
Write-Host "Windows service '$ServiceName'"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$exists = & $nssm status $ServiceName 2>$null
if ($LASTEXITCODE -eq 0) {
    & $nssm stop $ServiceName confirm | Out-Null
    Ok "stopped existing service for update"
} else {
    & $nssm install $ServiceName "cmd.exe" "/c `"$runBat`""
    Ok "installed service"
}
& $nssm set $ServiceName AppDirectory   $repo            | Out-Null
& $nssm set $ServiceName DisplayName    "Chicago Bifold - Access Hub" | Out-Null
& $nssm set $ServiceName Description     "Queues worker transactions and syncs them into MS Access; serves the worker app." | Out-Null
& $nssm set $ServiceName Start          SERVICE_AUTO_START | Out-Null
& $nssm set $ServiceName AppStdout      (Join-Path $logDir "service-out.log") | Out-Null
& $nssm set $ServiceName AppStderr      (Join-Path $logDir "service-err.log") | Out-Null
& $nssm set $ServiceName AppRotateFiles 1 | Out-Null
& $nssm set $ServiceName AppRotateBytes 5000000 | Out-Null
& $nssm set $ServiceName AppExit Default Restart | Out-Null
& $nssm set $ServiceName AppRestartDelay 5000 | Out-Null

# ── 6. start + verify ─────────────────────────────────────────────────
& $nssm start $ServiceName | Out-Null
Write-Host "  waiting for /health ..."
$ok = $false
foreach ($i in 1..30) {
    Start-Sleep -Seconds 1
    try {
        $h = Invoke-RestMethod -Uri "http://localhost:8000/health" -TimeoutSec 2
        if ($h.status -in @("ok", "attention")) { $ok = $true; break }
    } catch { }
}
Write-Host ""
if ($ok) {
    $ip = (Get-NetIPAddress -AddressFamily IPv4 -PrefixOrigin Dhcp,Manual -ErrorAction SilentlyContinue |
           Where-Object { $_.IPAddress -notlike "169.*" -and $_.IPAddress -ne "127.0.0.1" } |
           Select-Object -First 1 -ExpandProperty IPAddress)
    if (-not $ip) { $ip = "<this-PC-LAN-IP>" }
    Write-Host "Access Hub is up." -ForegroundColor Green
    Write-Host "  Worker app : http://${ip}:8000/"
    Write-Host "  Console    : http://${ip}:8000/dashboard"
    Write-Host "  Onboard devices: open the console and show the QR under 'Add a worker device'."
} else {
    Write-Host "Service started but /health did not report healthy in 30s." -ForegroundColor Yellow
    Write-Host "Check access-hub\logs\service-err.log and access-hub\logs\hub.log"
    exit 1
}
```

- [ ] **Step 4: Syntax-check**

Run:

```bash
powershell -NoProfile -Command "[void][System.Management.Automation.Language.Parser]::ParseFile('deploy/install.ps1',[ref]$null,[ref]$null); Write-Host 'parse OK'"
```

Expected: `parse OK`.

- [ ] **Step 5: Run the preflight path**

Run: `powershell -NoProfile -File deploy/install.ps1 -CheckOnly`
Expected: a pass/fail table. On the dev machine it may report the Access engine or NSSM as missing — that is correct behaviour; confirm the remediation text shows the right URLs and the script exits 1 when something is missing, 0 when all present.

- [ ] **Step 6: Commit**

```bash
git add deploy/install.ps1 deploy/vendor/README.md deploy/run-hub.bat .gitignore
git commit -m "feat(deploy): install.ps1 one-command Hub setup

Idempotent installer: preflight (64-bit Python 3.10+, Access engine via
pyodbc drivers, NSSM), venv + deps, config prompt, NSSM service,
start + /health verify. Prereqs are checked and linked, never
downloaded. run-hub.bat now prefers the venv Python.

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"
```

---

### Task 7: Documentation — RUNBOOK + manual test plan

**Files:**
- Modify: `docs/RUNBOOK.md` (§2 "First-time deploy", §6 key settings table)
- Modify: `docs/MANUAL-TEST-PLAN.md` (add a deploy/onboarding section)
- Test: none (docs).

**Interfaces:** none.

- [ ] **Step 1: Rewrite RUNBOOK §2 "First-time deploy"**

Replace the numbered list under `## 2. First-time deploy` with:

```markdown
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
3. From the repo root, in PowerShell:

       .\deploy\install.ps1

   It runs a preflight, creates `.venv`, installs dependencies, prompts for
   the dashboard password + Access DB path + part-image folder (+ optional
   public app URL), registers and starts the `ChicagoAccessHub` service, and
   prints the app and console URLs.

   Re-run any time to update dependencies or restart the service;
   `-Reconfigure` re-prompts for config, `-CheckOnly` just runs the preflight.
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
```

- [ ] **Step 2: Add `PUBLIC_APP_URL` to the §6 settings table**

In the `## 6. Key settings` table, add a row (keep alphabetical-ish grouping near the dashboard rows):

```markdown
| `PUBLIC_APP_URL` | — | absolute URL workers open to reach the app; used for the dashboard onboarding QR. Unset = derived from the Host used to reach the dashboard |
```

Also update the `install-service.ps1` reference: the old step 5 ("Install as a service ... `deploy\install-service.ps1`") is replaced by `install.ps1` above. Leave `install-service.ps1` in the tree (still usable standalone) but note in §2 that `install.ps1` is the recommended path.

- [ ] **Step 3: Add a deploy section to `docs/MANUAL-TEST-PLAN.md`**

Append:

```markdown
## Deployment & worker onboarding

Run on a staging Windows PC against a **copy** of a client `.accdb` (never the
live `Z:\` file).

| # | Step | Expected |
|---|---|---|
| D1 | `deploy\install.ps1 -CheckOnly` with Python missing from PATH | Preflight prints `[FAIL] Python not on PATH`, links python.org, exits 1 |
| D2 | `deploy\install.ps1 -CheckOnly` with all prereqs present | All `[ ok ]`, exits 0, no changes made |
| D3 | `deploy\install.ps1` full run | `.venv` created, deps installed, `hub.local.bat` written, service `ChicagoAccessHub` registered + started, `/health` reported healthy, app + console URLs printed |
| D4 | Re-run `deploy\install.ps1` | `hub.local.bat` left untouched, deps re-checked, service stopped + updated + restarted, no errors |
| D5 | `deploy\install.ps1 -Reconfigure` | Re-prompts for config, rewrites `hub.local.bat` |
| D6 | Browse `http://<hub-ip>:8000/` from a desktop | Worker app shell loads (not a redirect to `/dashboard`) |
| D7 | Browse `http://<hub-ip>:8000/dashboard` | Ops console loads; "Add a worker device" panel shows a QR and the app URL |
| D8 | Scan the QR from a phone on the same Wi-Fi | Phone opens the worker app; login screen appears |
| D9 | Phone browser → Add to Home Screen (over HTTPS) | Installs as a standalone app; launching the icon opens chrome-less |
| D10 | `deploy\build-web.ps1` on a dev machine, commit, `git pull` on the Hub, `nssm restart ChicagoAccessHub` | New bundle served; `/` reflects the rebuild |
```

- [ ] **Step 4: Commit**

```bash
git add docs/RUNBOOK.md docs/MANUAL-TEST-PLAN.md
git commit -m "docs: RUNBOOK + manual test plan for one-command deploy

Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"
```

---

## Self-Review

**1. Spec coverage**

| Spec section | Task |
|---|---|
| Frontend — relative Hub URL (`api.ts`, `.env`, `manifest.json`) | Task 2 (`.env` needs no change — already sets the override; noted) |
| Hub — serve the app (`main.py`: `WEBROOT`, replace `root()`, catch-all last, cache headers, traversal guard) | Task 1 |
| App-serving skips `/api`, `/dashboard`, `/health`, `/static`, `/favicon.ico` | Task 1 (`_RESERVED_PREFIXES` / `_RESERVED_EXACT`, test `test_api_404_stays_json_not_html`) |
| QR onboarding (`segno`, `/dashboard/qr.svg`, `PUBLIC_APP_URL`, URL resolution) | Task 3 |
| Dashboard "Add a worker device" panel | Task 4 |
| Installer `deploy/install.ps1` (preflight, venv, config, validate, service, start/verify; `-CheckOnly`, `-Reconfigure`) | Task 6 |
| `run-hub.bat` prefers venv Python | Task 6 Step 1 |
| `deploy/build-web.ps1` (build, `robocopy /MIR`, restore `.gitkeep`) | Task 5 |
| `deploy/webroot/` tracked, `dist/` stays ignored, placeholder seed | Task 1 Step 3 (seed) + Task 5 (real build) |
| `deploy/vendor/nssm.exe` obtained out-of-band, not downloaded | Task 6 Step 2 (`vendor/README.md`, `.gitignore`) |
| Testing: `test_app_serving.py`, extend `test_dashboard_template.py`, `segno` pinned | Tasks 1, 3, 4 |
| Docs: RUNBOOK §2 + MANUAL-TEST-PLAN | Task 7 |
| Out of scope: Render cutover, HTTPS, multi-tenancy | Not implemented; HTTPS documented in Task 7 Step 1 |
| `install-service.ps1` folded or kept | Task 7 Step 2 — kept, RUNBOOK points at `install.ps1` |

No gaps.

**2. Placeholder scan**

No "TBD"/"TODO"/"handle edge cases" left. Every code step has literal content. The one deferred decision in the spec ("fold or keep `install-service.ps1`") is resolved here: keep it, repoint the docs.

**3. Type consistency**

- `_resolve_app_url(request: Request) -> str` — defined in Task 1, called in Task 3 (`dashboard_qr`) and Task 4 (`get_dashboard` context). Same signature everywhere.
- `_asset_response(path: Path) -> FileResponse` — defined and used only in Task 1.
- `_safe_webroot_file(rel_path: str) -> Optional[Path]` — defined and used only in Task 1.
- `config.PUBLIC_APP_URL: str` — added Task 3 Step 4, read by `_resolve_app_url` (Task 1) and tests (Task 3). Task 1's note tells the implementer to add the `""` stub early if working strictly in order.
- `WEBROOT` / `_WEBROOT_INDEX` — Task 1 only; `test_app_serving.py` recomputes the same path independently.
- Catch-all route path string `"/{full_path:path}"` — asserted verbatim in `test_catch_all_is_the_last_route`.
- `segno==1.6.1` — same pin in the constraint, Task 3 Step 3, and the commit.

Consistent.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-09-06-hub-one-port-deploy.md`.
