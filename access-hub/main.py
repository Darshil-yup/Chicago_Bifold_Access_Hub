import hashlib
import gzip
import json
import re
import logging
import os
import sys
import threading
import time
from datetime import datetime, timezone
from io import BytesIO
from typing import List, Optional
from pathlib import Path
from urllib.parse import quote
from urllib.parse import quote as _url_quote
from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from contextlib import asynccontextmanager

import segno

import config
import dashboard_auth
import module_access
import login_throttle
import worker_auth
from logging_setup import configure_logging
from database import init_db, get_db_connection, get_setting, set_setting
from schemas import (
    TransactionCreate, TransactionResponse, TransactionUpdate, HeartbeatRequest,
    AutoSyncSettings, AppUrlSetting,
)
from sync_preview import preview_transaction
from sync_runner import sync_all_pending, get_auto_sync_settings, set_auto_sync_settings
from access_bridge_test import is_access_file_locked, probe_access_share, get_connection as get_access_connection
# The timesheet module lives in the repo root's Timesheet/ package (it replaces
# the CBF Timesheet workbook and owns its own SQLite file), so the repo root
# has to be importable — access-hub/ is what is on sys.path when uvicorn starts.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mirror.routes import router as mirror_router
from mirror.refresh import refresh_all
from mirror.store import mirror_store
from inventory_routes import router as inventory_router
from inventory_drafts import router as inventory_drafts_router
from handbook_routes import router as handbook_router
from admin_unlock_routes import router as admin_unlock_router
from auth_routes import router as auth_router
from stats_routes import router as stats_router
from admin_user_routes import router as admin_user_router
from project_routes import router as project_router
from console_routes import router as console_router
from Timesheet.routes import router as timesheet_router  # noqa: E402
from Timesheet.db import init_db as init_timesheet_db  # noqa: E402
from Timesheet.routes import login as timesheet_login, LoginRequest as TimesheetLoginRequest  # noqa: E402
from mailer.email_store import init_email_db
from mailer.sender import email_sender_loop, stop_sender_loop
from mailer.reminder_store import init_reminder_db
from mailer.reminder_scheduler import reminder_scheduler_loop, stop_reminder_scheduler
from mailer.followup_pull import followup_pull_loop, stop_followup_pull, last_result as followup_pull_last
from email_routes import router as email_router
from job_routes import router as job_router
from contact_routes import router as contact_router
from part_routes import router as part_router
from purchasing_routes import router as purchasing_router
from mto_routes import router as mto_router
from invoice_routes import router as invoice_router
from pto_routes import router as pto_router
from quote_response_routes import router as quote_response_router
from notification_decision_routes import router as notification_decision_router
from inquiry_routes import router as inquiry_router



def _resource_path(name: str) -> Path:
    """
    Resolve a bundled resource dir/file (templates, static, JSON) preferring a
    loose overlay under HUB_RESOURCES_DIR so update modules can patch these
    without shipping a new exe. Falls back to the frozen bundle location.
    """
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        candidate = Path(overlay) / name
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / name


configure_logging()
log = logging.getLogger("hub")

_mirror_thread: Optional[threading.Thread] = None
_autosync_thread: Optional[threading.Thread] = None
_email_thread: Optional[threading.Thread] = None
_reminder_thread: Optional[threading.Thread] = None
_followup_pull_thread: Optional[threading.Thread] = None



def _mirror_refresh_loop():
    """Initial mirror refresh, then repeat every MIRROR_REFRESH_SECONDS. Daemon."""
    interval = max(30, config.MIRROR_REFRESH_SECONDS)
    while True:
        try:
            result = refresh_all()
            if result.get("errors"):
                log.warning("mirror refresh had errors: %s", result["errors"])
            else:
                log.info("mirror refreshed: parts=%s projects=%s",
                         result.get("parts"), result.get("projects"))
        except BaseException as e:  # noqa: BLE001
            # BaseException, not Exception: sys.exit() inside a helper raises
            # SystemExit, which `except Exception` misses -- that silently
            # killed this thread on any Access blip, and the queue then stopped
            # draining with /health still reporting healthy.
            if isinstance(e, KeyboardInterrupt):
                raise
            log.warning("mirror refresh loop error (%s): %s", type(e).__name__, e)
        time.sleep(interval)


def _purge_finished_queue_rows():
    """Synced and discarded rows only (see queue_maintenance); pending and needs_review rows are never touched."""
    try:
        from queue_maintenance import purge
        res = purge(apply=True, vacuum=True)
        if res["total"]:
            log.info("queue cleanup: removed %s finished row(s)", res["total"])
    except Exception:  # noqa: BLE001 - a busy file just waits for tomorrow
        log.warning("queue cleanup skipped", exc_info=True)


def _auto_sync_loop():
    """
    Drain the pending queue into Access on a timer. Daemon; ticks every second
    and re-reads the on/off flag and interval each tick, so a change made on
    the dashboard (GET/PUT /api/settings/auto-sync) takes effect within ~1s
    without restarting the Hub — no fixed interval is captured at startup.

    Only 'pending' rows are touched (sync_all_pending filters on status), so
    'needs_review' / 'discarded' rows sit untouched until an owner acts.
    """
    elapsed = 0
    ticks = 0
    while True:
        time.sleep(1)
        elapsed += 1
        ticks += 1
        if ticks % 86400 == 120:                  # two minutes after start, then once a day
            _purge_finished_queue_rows()
        try:
            enabled, interval = get_auto_sync_settings()
        except BaseException as e:  # noqa: BLE001 - see _mirror_refresh_loop
            if isinstance(e, KeyboardInterrupt):
                raise
            log.warning("auto-sync: could not read settings (%s): %s", type(e).__name__, e)
            continue
        if elapsed < interval:
            continue
        elapsed = 0
        if not enabled:
            continue
        try:
            res = sync_all_pending(trigger="auto")
            if res.get("total_processed"):
                log.info("auto-sync: processed=%s ok=%s failed=%s",
                         res["total_processed"], res["succeeded"], res["failed"])
        except BaseException as e:  # noqa: BLE001 - see _mirror_refresh_loop
            if isinstance(e, KeyboardInterrupt):
                raise
            log.warning("auto-sync loop error (%s): %s", type(e).__name__, e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize DB on application startup
    init_db()
    # The timesheet module owns a separate SQLite file; same deal.
    init_timesheet_db()
    try:
        import timeoff_access
        timeoff_access.sync_cache()          # PTO comes from Access (T_Timeoff_*); nothing is loaded from a file
    except Exception:  # noqa: BLE001 - the PTO page is optional; never block startup
        log.exception("time-off data not read from Access at startup")
    init_email_db()
    try:
        from mailer.email_store import requeue_interrupted
        requeue_interrupted()
    except Exception:  # noqa: BLE001 - never block startup
        log.exception("could not queue interrupted e-mails again")
    init_reminder_db()
    try:
        import email_access
        email_access.sync_cache()            # alert rules and follow-up templates live in Access (T_Email_*)
    except Exception:  # noqa: BLE001 - the Hub keeps working from its last copy
        log.exception("email settings not read from Access at startup")
    try:
        import access_perms
        access_perms.sync_cache()            # who may see / change what (T_Timesheet_AccessRoles / _AccessUsers)
    except Exception:  # noqa: BLE001
        log.exception("access levels not read from Access at startup")
    try:
        import weeks_access
        weeks_access.sync_cache()            # weekly sign-off (submit / approve / lock) is recorded in Access (T_Timesheet_Weeks)
    except Exception:  # noqa: BLE001
        log.exception("weekly sign-off not read from Access at startup")
    try:
        import outbox_access
        outbox_access.sync_cache()           # the email outbox is recorded in Access (T_Email_Outbox)
    except Exception:  # noqa: BLE001
        log.exception("email outbox not read from Access at startup")
    try:
        import followup_access
        followup_access.sync_cache()         # follow-up schedules and settings live in Access (T_Followup_*)
    except Exception:  # noqa: BLE001
        log.exception("follow-up schedules not read from Access at startup")
    global _mirror_thread, _autosync_thread, _email_thread, _reminder_thread, _followup_pull_thread
    if config.MIRROR_REFRESH_SECONDS > 0 and _mirror_thread is None:
        _mirror_thread = threading.Thread(
            target=_mirror_refresh_loop, name="mirror-refresh", daemon=True
        )
        _mirror_thread.start()
    # Always running; the loop itself checks the (dashboard-editable) enabled
    # flag every tick, so turning auto-sync on/off never needs a restart.
    if _autosync_thread is None:
        _autosync_thread = threading.Thread(
            target=_auto_sync_loop, name="auto-sync", daemon=True
        )
        _autosync_thread.start()
    if _email_thread is None:
        _email_thread = threading.Thread(
            target=email_sender_loop, name="email-sender", daemon=True
        )
        _email_thread.start()
    if _reminder_thread is None:
        _reminder_thread = threading.Thread(
            target=reminder_scheduler_loop, name="reminder-scheduler", daemon=True
        )
        _reminder_thread.start()
    if _followup_pull_thread is None:
        # Idle until a hosted follow-up page address and FOLLOWUP_PULL_KEY are both set.
        _followup_pull_thread = threading.Thread(
            target=followup_pull_loop, name="followup-pull", daemon=True
        )
        _followup_pull_thread.start()
    yield
    stop_followup_pull()
    stop_reminder_scheduler()
    stop_sender_loop()


app = FastAPI(
    title="Access Hub - Pending Transaction Queue",
    description="Standalone microservice for durably storing pending transactions prior to sync.",
    version="1.0.0",
    lifespan=lifespan
)

@app.exception_handler(__import__("email_access").EmailConfigUnavailable)
async def _email_settings_unavailable(request: Request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=503, content={"detail": f"The email setting was not saved because Access could not be updated: {exc}"})


@app.exception_handler(__import__("mailer.security", fromlist=["SecretStoreUnavailable"]).SecretStoreUnavailable)
async def _secret_store_unavailable(request: Request, exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=503, content={"detail": f"The password was not saved. {exc}"})


# CORS — defaults to "*" (LAN tool). Set CORS_ALLOW_ORIGINS to a comma list to
# narrow it if the Hub is ever reachable beyond the LAN. Credentials stay off
# (the app sends none), which keeps "*" a valid configuration.
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ALLOW_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Compress JSON responses — /api/parts is ~290 KB uncompressed, ~40 KB gzipped,
# which matters a lot on the first load over mobile Wi-Fi.
app.add_middleware(GZipMiddleware, minimum_size=1024)


@app.middleware("http")
async def hide_prices(request: Request, call_next):
    """Workers without the Prices permission get no money on the module pages: PDFs and exports are refused, JSON has its money
    fields blanked. The owner and workers with the permission pass untouched."""
    path = request.url.path
    if not module_access.PRICE_PATHS.match(path) or not module_access.hidden_prices(request):
        return await call_next(request)
    if module_access.PRICE_BLOCKED.search(path):
        return JSONResponse({"detail": "Prices are hidden for your access level."}, status_code=403)
    resp = await call_next(request)
    if "application/json" not in resp.headers.get("content-type", ""):
        return resp
    body = b"".join([chunk async for chunk in resp.body_iterator])
    if resp.headers.get("content-encoding") == "gzip":      # this middleware sits outside the GZip one
        body = gzip.decompress(body)
    try:
        out = json.dumps(module_access.scrub(json.loads(body))).encode()
    except ValueError:
        out = body
    headers = {k: v for k, v in resp.headers.items() if k.lower() not in ("content-length", "content-encoding")}
    return Response(content=out, status_code=resp.status_code, headers=headers, media_type="application/json")

app.include_router(mirror_router)
app.include_router(inventory_drafts_router)
app.include_router(handbook_router)
app.include_router(admin_unlock_router)
app.include_router(inventory_router)
app.include_router(auth_router)
app.include_router(stats_router)
app.include_router(admin_user_router)
app.include_router(project_router)
app.include_router(console_router)
app.include_router(timesheet_router)
app.include_router(email_router)
app.include_router(notification_decision_router)
app.include_router(inquiry_router)
app.include_router(job_router)
app.include_router(contact_router)
app.include_router(part_router)
app.include_router(purchasing_router)
app.include_router(mto_router)
app.include_router(invoice_router)
app.include_router(pto_router)
app.include_router(quote_response_router)


class LayeredStaticFiles(StaticFiles):
    """
    Serves static assets preferring loose files under HUB_RESOURCES_DIR/static
    while falling back to the bundled static directory so assets like logo.png
    are never lost if an overlay only provides specific files (like hub.css).
    """
    def __init__(self, directories: list[Path], **kwargs):
        self.dirs = [str(d) for d in directories if Path(d).exists()]
        super().__init__(directory=self.dirs[0] if self.dirs else None, check_dir=False, **kwargs)
        self.all_directories = self.dirs

    async def get_response(self, path: str, scope):
        # Stylesheets and scripts change with every update. Sent without a cache rule, a browser kept its old hub.css for days
        # after an update, and the new page markup drawn with the old styles broke (the sidebar pin turned into a white box, then
        # a giant icon). no-cache makes it ask each time; an unchanged file costs only a 304.
        resp = await super().get_response(path, scope)
        if path.endswith((".css", ".js")):
            resp.headers["Cache-Control"] = "no-cache"
        return resp


def _template_dirs() -> list[str]:
    dirs = []
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        cand = Path(overlay) / "templates"
        if cand.exists():
            dirs.append(str(cand))
    bundle_dir = Path(__file__).resolve().parent / "templates"
    if bundle_dir.exists():
        dirs.append(str(bundle_dir))
    return dirs or [str(bundle_dir)]


def _static_dirs() -> list[Path]:
    dirs = []
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        cand = Path(overlay) / "static"
        if cand.exists():
            dirs.append(cand)
    bundle_dir = Path(__file__).resolve().parent / "static"
    if bundle_dir.exists():
        dirs.append(bundle_dir)
    return dirs


STATIC_DIR = _resource_path("static")
# Brand assets (the Chicago BiFold wordmark, favicon). Long cache: these
# change roughly never, and the console re-polls every 4 seconds.
app.mount("/static", LayeredStaticFiles(_static_dirs()), name="static")

templates = Jinja2Templates(directory=_template_dirs())
from Timesheet import hoursfmt as _hoursfmt  # noqa: E402
templates.env.globals["hours_display"] = _hoursfmt.mode      # 'decimal' or 'hhmm' (Access: T_Hub_Settings)

# Cache-bust the shared stylesheet by its own modification time. /static is
# served with a long cache because the brand assets never change, which meant
# an edit to hub.css kept rendering from the browser's cached copy — the fix
# looked like it had not been applied. The mtime changes only when the file
# does, so this keeps the long cache for everything else.
try:
    _static = _resource_path("static")
    templates.env.globals["hub_css_v"] = str(int(max(
        (_static / n).stat().st_mtime for n in ("hub.css", "hub-polish.css", "hub-industrial.css", "fonts.css", "hub-motion.js", "parts.js", "invoice_math.js", "invoices.js", "purchasing.js")
    )))
except OSError:
    templates.env.globals["hub_css_v"] = "0"

LAST_SYNC_RESULTS = None
_STARTED_AT = datetime.now(timezone.utc)
_last_health_status: Optional[str] = None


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
_RESERVED_PREFIXES = ("api/", "static/", "dashboard", "timesheet", "notifications")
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


def _stored_app_url() -> str:
    """Dashboard-editable worker URL from the settings store, or '' if unset."""
    try:
        return (get_setting("public_app_url") or "").strip()
    except Exception:
        return ""


def _resolve_app_url(request: Request) -> str:
    """
    The URL a worker device should open — trailing slash, no path. Precedence:
    the dashboard-editable setting, then PUBLIC_APP_URL from hub.env, then the
    Host header of this request, then localhost. The dashboard setting wins so
    an admin can correct the address in the UI without editing files.
    """
    stored = _stored_app_url()
    if stored:
        return stored.rstrip("/") + "/"
    if config.PUBLIC_APP_URL:
        return config.PUBLIC_APP_URL.rstrip("/") + "/"
    host = request.headers.get("host")
    if host:
        scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
        return f"{scheme}://{host}/"
    return "http://localhost:8000/"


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


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Browsers ask for this unprompted; serve the mark rather than 404 on every tab."""
    return FileResponse(STATIC_DIR / "logo.png", media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/health")
def health():
    """
    Unauthenticated liveness + summary for monitoring. No PII (no user names).
    'degraded' when Access is unreachable or the queue has needs_review rows.
    """
    conn = get_db_connection()
    try:
        counts = {r["status"]: r["c"] for r in conn.execute(
            "SELECT status, COUNT(*) AS c FROM pending_transactions GROUP BY status"
        )}
        last = conn.execute(
            "SELECT ran_at, trigger, processed, succeeded, failed "
            "FROM sync_log WHERE processed > 0 ORDER BY id DESC LIMIT 1"
        ).fetchone()
        oldest = conn.execute("SELECT MIN(created_at) FROM pending_transactions WHERE status = 'pending'").fetchone()[0]
    finally:
        conn.close()
    try:    # minutes the oldest waiting row has waited: a thread that is alive but cannot reach Access shows up here
        oldest_pending_min = int((datetime.now(timezone.utc) - datetime.fromisoformat(str(oldest).replace(" ", "T")).replace(
            tzinfo=timezone.utc)).total_seconds() // 60) if oldest else 0
    except ValueError:
        oldest_pending_min = 0

    access_reachable = bool(config.ACCESS_DB_PATH) and Path(config.ACCESS_DB_PATH).exists()
    try:
        locked = bool(is_access_file_locked().get("locked"))
    except Exception:
        locked = None
    # Beyond "the file is there": can THIS service account actually open it and
    # create the lock file? On a network share that is the usual failure.
    share = probe_access_share() if access_reachable else {}
    try:
        mfresh = mirror_store().freshness()
        mirror = {
            "parts_count": mfresh.get("parts_count"),
            "parts_age_seconds": mfresh.get("parts_age_seconds"),
            "stale": bool(mfresh.get("parts_stale") or mfresh.get("projects_stale")),
        }
    except Exception:
        mirror = None

    needs_review = counts.get("needs_review", 0)
    auto_enabled, auto_interval = get_auto_sync_settings()

    # Whether the daemons are actually RUNNING, not just configured on. These
    # used to be unreported, so a dead auto-sync thread looked identical to a
    # healthy one: "enabled: true" came from the settings row while nothing was
    # draining the queue.
    workers_alive = {
        "auto_sync": bool(_autosync_thread and _autosync_thread.is_alive()),
        "mirror_refresh": bool(_mirror_thread and _mirror_thread.is_alive()),
    }
    # A configured-on but dead sync worker is the failure that hides best:
    # nothing reaches Access and every other signal still looks fine.
    sync_worker_down = auto_enabled and not workers_alive["auto_sync"]

    status_str = "ok"
    if not access_reachable or sync_worker_down or (access_reachable and not share.get("can_open", True)):
        status_str = "degraded"
    elif needs_review or oldest_pending_min >= config.QUEUE_STALE_MINUTES:
        status_str = "attention"

    global _last_health_status
    if "_last_health_status" not in globals():
        _last_health_status = None

    if _last_health_status is not None:
        if status_str == "degraded" and _last_health_status != "degraded":
            try:
                from mailer import notify
                notify(
                    "hub_degraded",
                    {
                        "reason": f"Access reachable={access_reachable}, can_open={share.get('can_open')}, sync_worker_down={sync_worker_down}"
                    },
                    dedupe_key="health:degraded",
                    dedupe_window_seconds=1800,
                )
            except Exception:
                pass
        elif status_str == "ok" and _last_health_status == "degraded":
            try:
                from mailer import notify
                notify("hub_recovered", {}, dedupe_key="health:recovered", dedupe_window_seconds=1800)
            except Exception:
                pass

    _last_health_status = status_str

    return {
        "status": status_str,

        "time": datetime.now(timezone.utc).isoformat(),
        "uptime_seconds": int((datetime.now(timezone.utc) - _STARTED_AT).total_seconds()),
        "queue": {
            "pending": counts.get("pending", 0),
            "oldest_pending_minutes": max(0, oldest_pending_min),
            "needs_review": needs_review,
            "synced": counts.get("synced", 0),
            "discarded": counts.get("discarded", 0),
        },
        "access": {
            "reachable": access_reachable, "locked": locked,
            "path_kind": share.get("path_kind"),
            "can_open": share.get("can_open"),
            "folder_writable": share.get("folder_writable"),
            "error": share.get("error"),
        },
        "mirror": mirror,
        "auto_sync": {
            "enabled": auto_enabled,
            "interval_seconds": auto_interval,
            "worker_alive": workers_alive["auto_sync"],
        },
        "workers": workers_alive,
        "last_sync": dict(last) if last else None,
    }


def format_row_to_response(row) -> TransactionResponse:
    """Helper to convert sqlite3.Row to TransactionResponse schema."""
    raw_payload = row["payload"]
    try:
        parsed_payload = json.loads(raw_payload)
    except Exception:
        parsed_payload = raw_payload

    keys = row.keys()
    _get = lambda k, d=None: row[k] if k in keys else d  # noqa: E731

    return TransactionResponse(
        id=row["id"],
        transaction_type=row["transaction_type"],
        payload=parsed_payload,
        employee_name=row["employee_name"],
        created_at=str(row["created_at"]),
        synced=bool(row["synced"]),
        synced_at=str(row["synced_at"]) if row["synced_at"] else None,
        client_txn_id=_get("client_txn_id"),
        status=_get("status", "pending") or "pending",
        attempts=_get("attempts", 0) or 0,
        last_error=_get("last_error"),
        last_attempt_at=str(_get("last_attempt_at")) if _get("last_attempt_at") else None,
    )

@app.post("/api/queue", response_model=TransactionResponse, status_code=201)
def enqueue_transaction(
    item: TransactionCreate,
    response: Response,
    # Anything enqueued here is written into the company Access database by the
    # sync runner, so an unauthenticated POST was a way to forge a requisition,
    # MTO or inventory movement and have the Hub commit it for real. Staged
    # behind REQUIRE_WORKER_AUTH because the built worker app replays offline
    # transactions through this endpoint and does not send a token yet.
    _worker: dict = Depends(worker_auth.current_worker),
):
    """
    Inserts a new transaction into the pending queue.
    If client_txn_id is provided and already exists, returns the existing record with HTTP 200 (idempotent).
    """
    conn = get_db_connection()
    try:
        # Idempotency check: if client_txn_id already exists, return existing row with 200 OK
        if item.client_txn_id:
            cursor = conn.execute(
                "SELECT * FROM pending_transactions WHERE client_txn_id = ?",
                (item.client_txn_id,)
            )
            existing_row = cursor.fetchone()
            if existing_row is not None:
                response.status_code = status.HTTP_200_OK
                return format_row_to_response(existing_row)

        payload_str = item.payload if isinstance(item.payload, str) else json.dumps(item.payload)
        created_at = datetime.now(timezone.utc).isoformat()
        if item.hold and str(getattr(item.transaction_type, "value", item.transaction_type)) != "inventory":
            raise HTTPException(status_code=422, detail="Only an inventory count can be saved for review.")
        start_status = "draft" if item.hold else "pending"

        with conn:
            cursor = conn.execute(
                """
                INSERT INTO pending_transactions (
                    transaction_type, payload, employee_name, created_at, synced, client_txn_id, status
                ) VALUES (?, ?, ?, ?, 0, ?, ?)
                """,
                (item.transaction_type, payload_str, item.employee_name, created_at, item.client_txn_id, start_status)
            )
            row_id = cursor.lastrowid
            
        # Fetch inserted row
        cursor = conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (row_id,))
        row = cursor.fetchone()
        return format_row_to_response(row)
    finally:
        conn.close()

@app.get("/api/queue", response_model=List[TransactionResponse])
def get_queued_transactions(
    _auth: dict = Depends(dashboard_auth.require_dashboard),
    synced: bool = Query(default=False, description="Legacy filter: synced true/false"),
    status: Optional[str] = Query(
        default=None,
        description="Filter by lifecycle status (pending|synced|needs_review|discarded). "
        "Overrides `synced` when given.",
    ),
):
    """Lists queue rows, most recent first. `status` (if given) wins over `synced`."""
    conn = get_db_connection()
    try:
        if status is not None:
            where, params = "status = ?", (status,)
        else:
            where, params = "synced = ?", (1 if synced else 0,)
        cursor = conn.execute(
            f"SELECT * FROM pending_transactions WHERE {where} "
            "ORDER BY created_at DESC, id DESC",
            params,
        )
        return [format_row_to_response(row) for row in cursor.fetchall()]
    finally:
        conn.close()

@app.patch("/api/queue/{item_id}/mark-synced", response_model=TransactionResponse)
def mark_transaction_synced(item_id: int, _auth: dict = Depends(dashboard_auth.require_dashboard)):
    """
    Marks a transaction as synced (synced=true) and records synced_at timestamp.
    """
    synced_at = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE pending_transactions
                SET synced = 1, synced_at = ?
                WHERE id = ?
                """,
                (synced_at, item_id)
            )
            if cursor.rowcount == 0:
                raise HTTPException(status_code=404, detail=f"Transaction with id {item_id} not found.")

        cursor = conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (item_id,))
        row = cursor.fetchone()
        return format_row_to_response(row)
    finally:
        conn.close()


def _load_row_or_404(conn, item_id: int):
    row = conn.execute(
        "SELECT * FROM pending_transactions WHERE id = ?", (item_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Transaction with id {item_id} not found.")
    return row


@app.post("/api/queue/{item_id}/retry", response_model=TransactionResponse)
def retry_transaction(item_id: int, _auth: dict = Depends(dashboard_auth.require_dashboard)):
    """Requeue a needs_review / discarded row: status -> pending, attempts -> 0, error cleared."""
    conn = get_db_connection()
    try:
        with conn:
            row = _load_row_or_404(conn, item_id)
            if row["status"] == "synced":
                raise HTTPException(status_code=409, detail="Already synced; nothing to retry.")
            conn.execute(
                "UPDATE pending_transactions "
                "SET status = 'pending', attempts = 0, last_error = NULL WHERE id = ?",
                (item_id,),
            )
        return format_row_to_response(_load_row_or_404(conn, item_id))
    finally:
        conn.close()


@app.post("/api/queue/{item_id}/discard", response_model=TransactionResponse)
def discard_transaction(item_id: int, _auth: dict = Depends(dashboard_auth.require_dashboard)):
    """Soft-drop a row the owner gives up on. Kept in the table, never synced."""
    conn = get_db_connection()
    try:
        with conn:
            row = _load_row_or_404(conn, item_id)
            if row["status"] == "synced":
                raise HTTPException(status_code=409, detail="Already synced; cannot discard.")
            conn.execute(
                "UPDATE pending_transactions SET status = 'discarded' WHERE id = ?",
                (item_id,),
            )
        return format_row_to_response(_load_row_or_404(conn, item_id))
    finally:
        conn.close()


@app.patch("/api/queue/{item_id}", response_model=TransactionResponse)
def update_transaction(
    item_id: int,
    patch: TransactionUpdate,
    _auth: dict = Depends(dashboard_auth.require_dashboard),
):
    """
    Fix a not-yet-synced row's data (bad project / part / employee) and requeue it.
    Any provided field replaces the old value; the row is reset to pending.
    """
    conn = get_db_connection()
    try:
        with conn:
            row = _load_row_or_404(conn, item_id)
            if row["status"] == "synced":
                raise HTTPException(status_code=409, detail="Already synced; cannot edit.")

            sets, params = [], []
            if patch.transaction_type is not None:
                sets.append("transaction_type = ?")
                params.append(patch.transaction_type)
            if patch.employee_name is not None:
                sets.append("employee_name = ?")
                params.append(patch.employee_name)
            if patch.payload is not None:
                sets.append("payload = ?")
                params.append(
                    patch.payload if isinstance(patch.payload, str) else json.dumps(patch.payload)
                )
            if not sets:
                raise HTTPException(status_code=400, detail="No fields to update.")

            sets += ["status = 'pending'", "attempts = 0", "last_error = NULL"]
            params.append(item_id)
            conn.execute(
                f"UPDATE pending_transactions SET {', '.join(sets)} WHERE id = ?", params
            )
        return format_row_to_response(_load_row_or_404(conn, item_id))
    finally:
        conn.close()


def summarize_payload(payload_raw: str, ttype: str) -> str:
    """Creates a concise human-readable summary of the payload."""
    try:
        payload = json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
    except Exception:
        return str(payload_raw)[:60]

    if not isinstance(payload, dict):
        return str(payload)[:60]

    # A timesheet week shares no keys with the part-and-quantity transactions
    # below (it carries employee / week_start / entries), so without this it
    # fell through to the raw-JSON fallback and the queue showed a wall of
    # braces. The week and the hour total are what an owner actually scans for.
    if ttype == "timesheet" or "entries" in payload:
        entries = payload.get("entries")
        entries = entries if isinstance(entries, list) else []
        hours = 0.0
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            for day in ("sun", "mon", "tue", "wed", "thu", "fri", "sat"):
                try:
                    hours += float(entry.get(day) or 0)
                except (TypeError, ValueError):
                    pass
        bits = []
        week_start = payload.get("week_start")
        if week_start:
            try:
                from Timesheet.weeks import week_number
                from datetime import date as _date

                wk = _date.fromisoformat(str(week_start)[:10])
                bits.append(f"Week {week_number(wk)} ({wk:%d %b})")
            except Exception:
                bits.append(f"Week of {week_start}")
        bits.append(f"{len(entries)} line{'' if len(entries) == 1 else 's'}")
        bits.append(f"{hours:g} h")
        return " · ".join(bits)

    parts = []
    if payload.get("project"):
        parts.append(f"Proj: {payload['project']}")

    items = payload.get("items")
    if isinstance(items, list) and items:
        first = items[0] if isinstance(items[0], dict) else {}
        p0 = first.get("part") or first.get("cbf_part_number") or first.get("cbf_part_no")
        q0 = first.get("qty") or first.get("quantity")
        label = f"{p0}" if p0 else "item"
        if q0 is not None:
            label += f" x{q0}"
        extra = f" +{len(items) - 1} more" if len(items) > 1 else ""
        parts.append(f"{label}{extra}")
        return ", ".join(parts)

    part = payload.get("part") or payload.get("cbf_part_number") or payload.get("cbf_part_no") or payload.get("item_code")
    if part:
        parts.append(f"Part: {part}")

    qty = payload.get("quantity") or payload.get("qty")
    if qty is not None:
        parts.append(f"Qty: {qty}")

    price = payload.get("unit_price") or payload.get("price")
    if price is not None:
        parts.append(f"${price}")

    rack = payload.get("rack")
    level = payload.get("level")
    bin_ = payload.get("bin") or payload.get("bin_")
    if rack or level or bin_:
        parts.append(f"Loc: {rack or '?'}-{level or '?'}-{bin_ or '?'}")

    if not parts:
        return json.dumps(payload)[:60]
    return ", ".join(parts)

# Dry-run previews are the expensive part of a dashboard poll: each pending row
# is re-resolved against Access, and the console polls every 4 seconds forever.
# Opening the ODBC connection alone costs ~500 ms, so the browser effectively
# never stopped loading and the .accdb was queried around the clock.
#
# A pending row's preview only changes when its payload is edited (the hash
# covers that) or when the Access data behind it changes — a missing part being
# added, say. The TTL covers the second case: a fix in Access shows up within a
# minute instead of being recomputed fifteen times a minute.
_PREVIEW_TTL_SECONDS = 60
_preview_cache: dict = {}


def _cached_preview(row_id: int, payload_hash: str):
    hit = _preview_cache.get(row_id)
    if hit and hit[0] == payload_hash and (time.time() - hit[1]) < _PREVIEW_TTL_SECONDS:
        return hit[2]
    return None


def _store_preview(row_id: int, payload_hash: str, preview: dict) -> None:
    _preview_cache[row_id] = (payload_hash, time.time(), preview)
    # Drop entries for rows that have left the queue so this cannot grow
    # without bound on a long-running Hub.
    if len(_preview_cache) > 500:
        cutoff = time.time() - _PREVIEW_TTL_SECONDS
        for key in [k for k, v in _preview_cache.items() if v[1] < cutoff]:
            _preview_cache.pop(key, None)


def fetch_dashboard_data_dict() -> dict:
    """
    Fetches unsynced transactions from SQLite and resolves preview status using
    a single shared MS Access connection. Returns structured dashboard state.
    """
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            """
            SELECT * FROM pending_transactions
            WHERE status IN ('pending', 'needs_review')
            ORDER BY
                CASE status WHEN 'needs_review' THEN 0 ELSE 1 END,
                created_at DESC, id DESC
            """
        )
        rows = cursor.fetchall()

        items = []
        ready_count = 0
        attention_count = 0

        # Open ONE shared Access connection for the entire dashboard preview
        # batch — but only if something actually needs one, i.e. only when some
        # row's preview is not still cached.
        #
        # needs_review rows are previewed too. Their stored last_error is a
        # record of one past attempt, and the reasons a row parks — a missing
        # contact, a missing job, an unmapped service item — are fixed in
        # Access or in service_item_aliases.json, never in the payload. So the
        # stored text goes stale the moment someone fixes the cause, and the
        # console was still telling the owner to fix things already fixed while
        # hiding which blockers genuinely remained. Re-previewing costs one
        # lookup per row against the shared connection and self-heals within
        # the 60-second preview TTL.
        def _needs_fresh_preview(r) -> bool:
            digest = hashlib.sha1(str(r["payload"]).encode("utf-8")).hexdigest()
            return _cached_preview(r["id"], digest) is None

        access_conn = None
        if any(_needs_fresh_preview(r) for r in rows):
            try:
                access_conn = get_access_connection()
            except Exception as conn_err:
                print(f"[DASHBOARD] Could not open shared Access connection: {conn_err}", file=sys.stderr)
                access_conn = None

        try:
            for row in rows:
                ttype = row["transaction_type"]
                emp_name = row["employee_name"]
                raw_payload = row["payload"]
                created_str = str(row["created_at"])
                row_status = row["status"] if "status" in row.keys() else "pending"
                attempts = row["attempts"] if "attempts" in row.keys() else 0
                last_error = row["last_error"] if "last_error" in row.keys() else None

                # Format created date for display
                try:
                    dt = datetime.fromisoformat(created_str.replace("Z", "+00:00"))
                    created_formatted = dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    created_formatted = created_str

                # Live dry-run preview, for parked rows as well as retried ones.
                digest = hashlib.sha1(str(raw_payload).encode("utf-8")).hexdigest()
                preview = _cached_preview(row["id"], digest)
                if preview is None:
                    try:
                        preview = preview_transaction(ttype, raw_payload, employee_name=emp_name, shared_conn=access_conn)
                    except Exception as prev_err:
                        print(f"[DASHBOARD] Preview error on row #{row['id']} with shared connection: {prev_err}. Retrying standalone...", file=sys.stderr)
                        try:
                            preview = preview_transaction(ttype, raw_payload, employee_name=emp_name)
                        except Exception as again:  # Access down: show the queue without a preview instead of a 500 page
                            preview = {"transaction_type": ttype, "target_table": None, "resolved_fields": {}, "unresolved_fields": [],
                                       "blockers": [f"Preview not available: {again}"], "would_succeed": False, "raw_payload": raw_payload}
                    if preview.get("target_table") is not None or not preview.get("blockers"):
                        _store_preview(row["id"], digest, preview)     # never cache the 'Access is down' placeholder

                if row_status != "pending":
                    preview = dict(preview)
                    if preview.get("would_succeed"):
                        # The cause was fixed after this row parked. Say so, and
                        # say what to do about it: nothing retries a parked row
                        # on its own, so it sits here until someone hits Retry.
                        preview["note"] = "Whatever blocked this has been fixed — press Retry to file it."
                        preview["resolved_since_failure"] = True
                    else:
                        # Prefer the freshly computed blockers over the stored
                        # text: they describe the row as it stands now.
                        blockers = preview.get("blockers") or []
                        preview["note"] = (
                            "Could not be filed in Access — " + "; ".join(blockers)
                            if blockers
                            else (last_error or "parked for review")
                        )

                if preview["would_succeed"]:
                    ready_count += 1
                else:
                    attention_count += 1

                try:
                    payload_obj = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
                except Exception:
                    payload_obj = raw_payload

                items.append({
                    "id": row["id"],
                    "transaction_type": ttype,
                    "employee_name": emp_name,
                    "created_at": created_str,          # raw ISO (UTC, has offset)
                    "created_at_formatted": created_formatted,
                    "payload_summary": summarize_payload(raw_payload, ttype),
                    "payload": payload_obj,
                    "status": row_status,
                    "attempts": attempts,
                    "last_error": last_error,
                    "preview": preview
                })
        finally:
            if access_conn:
                try:
                    access_conn.close()
                except Exception:
                    pass

        lock_info = is_access_file_locked()

        # Query all employees that have ever checked in to presence
        presence_cursor = conn.execute(
            "SELECT employee_name, last_seen FROM user_presence ORDER BY last_seen DESC"
        )
        presence_rows = presence_cursor.fetchall()
        now = datetime.now(timezone.utc)
        connected_users = []
        for prow in presence_rows:
            emp = prow["employee_name"]
            last_seen_str = str(prow["last_seen"])
            is_online = False
            try:
                dt = datetime.fromisoformat(last_seen_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age_seconds = (now - dt).total_seconds()
                is_online = age_seconds <= 45
            except Exception:
                pass

            connected_users.append({
                "employee_name": emp,
                "last_seen": last_seen_str,
                "online": is_online
            })

        # Status counts straight from the table (items[] only holds pending + needs_review)
        counts = {r["status"]: r["c"] for r in conn.execute(
            "SELECT status, COUNT(*) AS c FROM pending_transactions GROUP BY status"
        )}
        pending_ct = counts.get("pending", 0)
        review_ct = counts.get("needs_review", 0)

        history = [
            dict(r) for r in conn.execute(
                "SELECT id, ran_at, trigger, processed, succeeded, failed "
                "FROM sync_log WHERE processed > 0 ORDER BY id DESC LIMIT 8"
            )
        ]

        try:
            mirror_health = mirror_store().freshness()
        except Exception:  # noqa: BLE001
            mirror_health = None

        return {
            "items": items,
            "total_pending": len(items),
            "ready_count": ready_count,
            "attention_count": attention_count,
            "counts": {
                "pending": pending_ct,
                "needs_review": review_ct,
                "synced": counts.get("synced", 0),
                "discarded": counts.get("discarded", 0),
            },
            "lock_info": lock_info,
            "connected_users": connected_users,
            "mirror": mirror_health,
            "history": history,
            "auto_sync": dict(zip(("enabled", "interval_seconds"), get_auto_sync_settings())),
        }
    finally:
        conn.close()

@app.post("/api/heartbeat")
def record_heartbeat(req: HeartbeatRequest, _worker: dict = Depends(worker_auth.current_worker)):
    """
    Lightweight presence heartbeat endpoint for worker app.
    Upserts employee last_seen timestamp in SQLite.
    """
    employee = req.employee_name.strip()
    if not employee:
        raise HTTPException(status_code=400, detail="employee_name cannot be empty")

    now_iso = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO user_presence (employee_name, last_seen)
                VALUES (?, ?)
                ON CONFLICT(employee_name) DO UPDATE SET last_seen = excluded.last_seen
                """,
                (employee, now_iso)
            )
        return {"status": "ok", "employee_name": employee, "last_seen": now_iso}
    finally:
        conn.close()

# ─────────────────────────────────────────────────────────────
# Dashboard auth (HMAC-signed session cookie; see dashboard_auth.py)
# ─────────────────────────────────────────────────────────────
# A session cookie was briefly issued with Path=/dashboard. The console's data
# endpoints live under /api/, so such a cookie authenticates the PAGE but not
# its polls: /dashboard renders, /api/dashboard-data 401s, the console sends the
# browser to this login screen, the cookie satisfies the check here, and it
# redirects straight back to /dashboard — an unbreakable reload loop that made
# the console impossible to click or scroll.
#
# The code that set it is long reverted, but a browser that logged in during
# that window still holds it, and it will keep looping forever on its own.
# Expiring that exact path on every visit here heals those browsers: it is a
# no-op for a correct Path=/ cookie (a different cookie entry entirely), and
# for an affected one it clears the stale credential so the login form appears
# and the next sign-in issues a correct cookie.
_LEGACY_COOKIE_PATH = "/dashboard"


def _expire_legacy_cookie(resp):
    resp.delete_cookie(dashboard_auth.COOKIE_NAME, path=_LEGACY_COOKIE_PATH)
    return resp


# The Hub owner (Sunil) has no separate account record anywhere -- just the one
# shared DASHBOARD_PASSWORD. Typing this name on the unified login is what
# tells /login to check that password instead of looking the name up as a
# timesheet employee. Case-insensitive so "Sunil", "sunil", "SUNIL" all work.
OWNER_USERNAME = "sunil"


def _safe_next(value: str | None, default: str) -> str:
    """An internal path only -- never let `next` redirect off this host."""
    if value and value.startswith("/") and not value.startswith("//"):
        return value
    return default


@app.get("/login", response_class=HTMLResponse)
def unified_login_form(request: Request, next: str = "/dashboard", error: str = ""):
    target = _safe_next(next, "/dashboard")
    # No "already signed in, skip straight to /dashboard" shortcut here.
    # This is a shared shop PC: a worker signing out of the Timesheet app only
    # ever clears their own sessionStorage token, never Sunil's separate
    # dashboard cookie, so that cookie can still be sitting in the browser
    # from an earlier visit. Auto-redirecting whoever is standing at the
    # keyboard straight past the login form and into the owner console on
    # that stale cookie defeated the whole point of asking for a password --
    # the form always renders, every time, and only a correct submit (see
    # unified_login_submit below) ever reaches /dashboard.
    return _expire_legacy_cookie(templates.TemplateResponse(
        request=request, name="unified_login.html",
        context={"next": target, "error": error},
    ))


@app.post("/login")
def unified_login_submit(
    request: Request, username: str = Form(""), password: str = Form(""),
    next: str = Form("/dashboard"),
):
    target = _safe_next(next, "/dashboard")
    name = username.strip()

    if name.lower() == OWNER_USERNAME:
        # Per client address, so someone guessing from one PC cannot lock the owner out of another.
        throttle_key = f"owner@{request.client.host if request.client else '?'}"
        if login_throttle.lock_state(throttle_key)["locked"]:
            return RedirectResponse(
                url=f"/login?error=Too+many+tries.+Wait+a+few+minutes+and+try+again.&next={quote(target)}",
                status_code=303,
            )
        if not dashboard_auth.password_ok(password):
            login_throttle.record_failure(throttle_key)
            return RedirectResponse(
                url=f"/login?error=Incorrect+username+or+password.&next={quote(target)}",
                status_code=303,
            )
        login_throttle.record_success(throttle_key)
        value, max_age = dashboard_auth.make_cookie_value()
        resp = RedirectResponse(
            url=target if target.startswith("/dashboard") else "/dashboard", status_code=303
        )
        _expire_legacy_cookie(resp)
        resp.delete_cookie(module_access.EMP_COOKIE)        # the owner signing in ends any worker session in this browser
        resp.set_cookie(
            dashboard_auth.COOKIE_NAME, value,
            max_age=max_age, httponly=True, samesite="lax",
            # Path stays "/" on purpose. Scoping it to /dashboard looks tidier —
            # the cookie then never rides along on worker requests — but the
            # console's own data endpoints live under /api/ (dashboard-data,
            # queue, admin/users, sync-history), so the browser stopped sending
            # it to them and the console rendered with every panel 401ing.
            #
            # The shared-tablet worry that motivated the scoping is handled by the
            # no-store header on /dashboard plus an explicit sign-out; the cookie
            # is httponly and same-site either way, and it only exists in a
            # browser where the owner actually signed in.
        )
        return resp

    # Not the owner -- try it as a Timesheet employee's name + PIN. Calling the
    # route function directly (not over HTTP) reuses its lockout/hash checks
    # exactly rather than duplicating security-sensitive logic here.
    if not name or not password:       # a blank box is a wrong login, not a server error (the login model refuses an empty name)
        return RedirectResponse(url=f"/login?error=Incorrect+username+or+password.&next={quote(target)}", status_code=303)
    try:
        result = timesheet_login(TimesheetLoginRequest(name=name, pin=password))
    except HTTPException as exc:
        if exc.status_code == 429:
            msg = exc.detail if isinstance(exc.detail, str) else "Too many attempts. Try again shortly."
        else:
            msg = "Incorrect username or password."
        return RedirectResponse(
            url=f"/login?error={quote(msg)}&next={quote(target)}", status_code=303
        )
    # The token rides one time on the redirect URL, not a cookie: the Timesheet
    # app deliberately keeps its session in sessionStorage only (a shared shop
    # PC must not stay signed in past the tab closing). timesheet.html's boot()
    # picks this up, moves it into sessionStorage, then strips it from the URL.
    resp = RedirectResponse(url=f"/timesheet?login_token={quote(result['token'])}", status_code=303)
    # The same session token as a cookie, so the module pages (Contacts, Invoices, ...) can recognise the employee; module_access
    # checks it against their access levels. Session cookie: gone when the browser closes, like the Timesheet app's own session.
    module_access.sign_in_worker(resp, result["token"])
    return resp


@app.get("/dashboard/login", response_class=HTMLResponse, include_in_schema=False)
def dashboard_login_form(next: str = "/dashboard", error: int = 0):
    """Old bookmark/shortcut compat -- the real form now lives at /login."""
    qs = f"?next={quote(next or '/dashboard')}" + ("&error=1" if error else "")
    return _expire_legacy_cookie(RedirectResponse(url=f"/login{qs}", status_code=303))


@app.post("/dashboard/login", include_in_schema=False)
def dashboard_login_submit(next: str = Form("/dashboard")):
    """Old bookmark/shortcut compat -- back to the unified form, sign in again."""
    return RedirectResponse(url=f"/login?next={quote(next or '/dashboard')}", status_code=303)


@app.get("/dashboard/logout")
def dashboard_logout(request: Request):
    dashboard_auth.revoke(request.cookies.get(dashboard_auth.COOKIE_NAME))
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(dashboard_auth.COOKIE_NAME)
    resp.delete_cookie(module_access.EMP_COOKIE)
    _expire_legacy_cookie(resp)
    return resp


@app.get("/dashboard", response_class=HTMLResponse)
def get_dashboard(request: Request, quote: str | None = None):
    """
    Owner-facing operations console: pending + needs_review queue, per-row
    retry / discard / edit, sync history, mirror + lock health, one-click sync.
    """
    global LAST_SYNC_RESULTS
    state = dashboard_auth.auth_state(request)
    emp = module_access.worker(request)       # a worker signed in in this browser is a worker here, whatever else would open the dashboard
    if not state["allowed"] and emp is None:
        # Keep a quote link (from the customer-reply email) alive through sign-in.
        target = "/dashboard"
        if quote and re.fullmatch(r"[0-9A-Za-z._-]{1,40}", quote):
            target = f"/dashboard?quote={quote}"
        return RedirectResponse(url=f"/login?next={_url_quote(target, safe='')}", status_code=303)

    if emp is not None:
        # An employee sees only the module pages their access level allows; none of the owner's queue, sync or user data is rendered.
        pages = module_access.allowed_pages(emp)
        if not pages:
            return RedirectResponse(url="/timesheet", status_code=303)
        data = {"items": [], "total_pending": 0, "ready_count": 0, "attention_count": 0,
                "counts": {"pending": 0, "needs_review": 0, "synced": 0, "discarded": 0}, "lock_info": None,
                "connected_users": [], "mirror": None, "history": [], "auto_sync": {"enabled": False, "interval_seconds": 0},
                "sync_results": None, "auth_warning": False, "app_url": _resolve_app_url(request),
                "hub_module": "", "hub_user": emp["name"], "hub_pages": pages,
                "hub_read_only": module_access.read_only_pages(emp, pages), "hub_no_price": not module_access.can_see_prices(emp)}
    else:
        data = fetch_dashboard_data_dict()
        data["sync_results"] = LAST_SYNC_RESULTS
        LAST_SYNC_RESULTS = None  # Consume flash results
        data["auth_warning"] = state["unprotected"]
        data["app_url"] = _resolve_app_url(request)
        data["hub_module"] = "overview"
        data["hub_user"] = OWNER_USERNAME.capitalize()

    resp = templates.TemplateResponse(
        request=request, name="dashboard.html", context=data
    )
    # Without this the browser will re-display the rendered console from its
    # back/forward cache after the session ends — press Back on a worker
    # tablet and the owner's queue, users and sync controls reappear without
    # any request reaching the Hub. no-store keeps Back a real request, which
    # then redirects to the login screen.
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
    resp.headers["Pragma"] = "no-cache"
    if emp is not None:
        module_access.remember(resp, request.cookies[module_access.EMP_COOKIE])   # working on the pages keeps the short cookie alive
    return resp


_PAGE_LABELS = {"contacts": "Contacts", "invoices": "Invoices", "parts": "Parts", "purchasing": "Purchasing", "inquiries": "Quotes"}


@app.get("/api/my-pages", include_in_schema=False)
def my_pages(request: Request):
    """The dashboard pages the signed-in Timesheet worker may open, for the links in the Timesheet app. Also (re)sets the employee
    cookie from the bearer token, so a worker signed in before that cookie existed, or whose session was renewed, can follow them."""
    from Timesheet import routes as ts
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    user = ts.user_from_token(token)                    # 401 when the token is missing, invalid or the worker is deactivated
    pages = module_access.allowed_pages(user)
    resp = JSONResponse({"pages": [{"key": p, "label": _PAGE_LABELS[p], "href": f"/dashboard#{p}"} for p in pages]})
    if pages:
        if user["name"] == ts.auth.OWNER_NAME:
            module_access.remember(resp, token)
        else:
            module_access.sign_in_worker(resp, token)
    return resp


@app.get("/dashboard/qr.svg", include_in_schema=False)
def dashboard_qr(request: Request):
    """QR for the worker-app URL, shown on the dashboard onboarding panel."""
    if not dashboard_auth.auth_state(request)["allowed"]:
        return RedirectResponse(url="/login?next=/dashboard", status_code=303)
    qr = segno.make(_resolve_app_url(request), error="m")
    buf = BytesIO()
    qr.save(buf, kind="svg", scale=6, border=2)
    return Response(
        content=buf.getvalue(),
        media_type="image/svg+xml",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/dashboard-data")
def get_dashboard_data(_auth: dict = Depends(dashboard_auth.require_dashboard)):
    """Live dashboard state as JSON for polling."""
    return fetch_dashboard_data_dict()


@app.get("/api/sync-history")
def get_sync_history(
    limit: int = Query(default=25, ge=1, le=200),
    _auth: dict = Depends(dashboard_auth.require_dashboard),
):
    """Only runs that actually processed something — no-op ticks aren't logged
    going forward, and this filters out any that were logged before that changed."""
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT id, ran_at, trigger, processed, succeeded, failed "
            "FROM sync_log WHERE processed > 0 ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/sync-history/{run_id}")
def get_sync_run_detail(
    run_id: int, _auth: dict = Depends(dashboard_auth.require_dashboard)
):
    """The transactions processed in one sync run — each with its type, the
    Access-side id it was written as (mto_doc_id / purchdoc_id /
    inventory_log_id), the device idempotency key, and its final status.
    Powers the expandable row in the dashboard's 'Recent sync runs' panel."""
    conn = get_db_connection()
    try:
        run = conn.execute(
            "SELECT id, ran_at, trigger, processed, succeeded, failed "
            "FROM sync_log WHERE id = ?",
            (run_id,),
        ).fetchone()
        if run is None:
            raise HTTPException(status_code=404, detail=f"Sync run {run_id} not found.")
        rows = conn.execute(
            """
            SELECT id, transaction_type, employee_name, status, access_doc_id,
                   client_txn_id, payload, synced_at
            FROM pending_transactions
            WHERE sync_run_id = ?
            ORDER BY id
            """,
            (run_id,),
        ).fetchall()
    finally:
        conn.close()

    return {
        "run": dict(run),
        "transactions": [
            {
                "id": r["id"],
                "transaction_type": r["transaction_type"],
                "employee_name": r["employee_name"],
                "status": r["status"],
                "access_doc_id": r["access_doc_id"],
                "client_txn_id": r["client_txn_id"],
                "summary": summarize_payload(r["payload"], r["transaction_type"]),
                "synced_at": str(r["synced_at"]) if r["synced_at"] else None,
            }
            for r in rows
        ],
    }


@app.get("/api/settings/auto-sync", response_model=AutoSyncSettings)
def read_auto_sync_settings(_auth: dict = Depends(dashboard_auth.require_dashboard)):
    enabled, interval = get_auto_sync_settings()
    return AutoSyncSettings(enabled=enabled, interval_seconds=interval)


@app.put("/api/settings/auto-sync", response_model=AutoSyncSettings)
def write_auto_sync_settings(
    body: AutoSyncSettings, _auth: dict = Depends(dashboard_auth.require_dashboard)
):
    """Dashboard-editable: how often the Hub drains the queue, and whether it does
    at all. Takes effect within ~1s, no restart (see _auto_sync_loop)."""
    enabled, interval = set_auto_sync_settings(body.enabled, body.interval_seconds)
    log.info("auto-sync settings changed: enabled=%s interval=%ss", enabled, interval)
    return AutoSyncSettings(enabled=enabled, interval_seconds=interval)


@app.get("/api/settings/app-url", response_model=None)
def read_app_url_setting(_auth: dict = Depends(dashboard_auth.require_dashboard)):
    """The worker app URL currently in effect (stored setting, else hub.env).

    Returned as a plain dict, not through AppUrlSetting: that model REJECTS a
    localhost address (right for a value being saved, since phones cannot reach
    it), but a fresh install has no URL yet and falls back to localhost, so
    validating the *read* turned "not configured yet" into a 500 on the
    dashboard. `configured` lets the page say so instead.
    """
    stored = _stored_app_url() or config.PUBLIC_APP_URL
    url = (stored or "http://localhost:8000").rstrip("/")
    return {"app_url": url, "configured": bool(stored) and "localhost" not in url.lower()
            and "127.0.0.1" not in url}


@app.put("/api/settings/app-url", response_model=AppUrlSetting)
def write_app_url_setting(
    body: AppUrlSetting, _auth: dict = Depends(dashboard_auth.require_dashboard)
):
    """Dashboard-editable worker app URL (what the QR encodes and phones open).
    Takes effect immediately — no restart — because _resolve_app_url reads the
    settings store on every request."""
    set_setting("public_app_url", body.app_url)
    log.info("worker app URL changed to %s", body.app_url)
    return AppUrlSetting(app_url=body.app_url)


def _check_app_address(raw: str, label: str) -> str:
    """A worker-app address from the dashboard: http(s)://..., never localhost. Blank is allowed (the address is cleared)."""
    raw = (raw or "").strip().rstrip("/")
    if raw:
        try:
            AppUrlSetting(app_url=raw)
        except ValueError as e:
            msgs = "; ".join(str(x.get("msg", x)).replace("Value error, ", "") for x in e.errors()) \
                if hasattr(e, "errors") else str(e)
            raise HTTPException(status_code=422, detail=f"{label}: {msgs}")
    return raw


def _admin_addresses() -> dict:
    """The office-Wi-Fi address and the Tailscale address used for the links in admin emails, which is switched on, and the one in use."""
    local = (get_setting("admin_url_local") or "").strip().rstrip("/")
    tail = (get_setting("admin_url_tailscale") or "").strip().rstrip("/")
    mode = (get_setting("admin_url_mode") or "").strip().lower()
    current = (get_setting("admin_link_url") or "").strip().rstrip("/")
    if mode not in ("local", "tailscale"):
        # Before this switch there was one admin link address, meant for the Tailscale one. Keep it that way.
        if current:
            tail, mode = tail or current, "tailscale"
        else:
            mode = "local"
    return {"local": local, "tailscale": tail, "mode": mode, "active": tail if mode == "tailscale" else local}


@app.get("/api/settings/admin-urls", response_model=None)
def read_admin_urls(_auth: dict = Depends(dashboard_auth.require_dashboard)):
    """Both admin-email link addresses (office Wi-Fi and Tailscale) and which one the links in emails use right now."""
    return _admin_addresses()


@app.put("/api/settings/admin-urls", response_model=None)
def write_admin_urls(body: dict, _auth: dict = Depends(dashboard_auth.require_dashboard)):
    """
    Save the office address and/or the Tailscale address for the Approve / Decline links in admin emails, and/or switch between
    them (at the office, or away). The one switched on is used from the next email, no restart. An empty office address means the
    links use the worker app address. The worker app address itself does not change: workers use the app in the office.
    Both addresses are kept in Access.
    """
    body = body or {}
    cur = _admin_addresses()
    local = _check_app_address(body["local"], "Office address") if "local" in body else cur["local"]
    tail = _check_app_address(body["tailscale"], "Tailscale address") if "tailscale" in body else cur["tailscale"]
    mode = str(body.get("mode") or cur["mode"]).strip().lower()
    if mode not in ("local", "tailscale"):
        raise HTTPException(status_code=422, detail="mode must be 'local' or 'tailscale'.")
    if mode == "tailscale" and not tail:
        raise HTTPException(status_code=422, detail="Add the Tailscale address first.")
    set_setting("admin_url_local", local)
    set_setting("admin_url_tailscale", tail)
    set_setting("admin_url_mode", mode)
    set_setting("admin_link_url", tail if mode == "tailscale" else local)
    log.info("admin email link address is now %s (%s)", (tail if mode == "tailscale" else local) or "the worker app address", mode)
    return _admin_addresses()


@app.get("/api/settings/admin-url", response_model=None)
def read_admin_url_setting(_auth: dict = Depends(dashboard_auth.require_dashboard)):
    """The address used by links in admin emails ('' = fall back to the worker app address)."""
    return {"admin_url": (get_setting("admin_link_url") or "").strip()}


@app.put("/api/settings/admin-url", response_model=None)
def write_admin_url_setting(
    body: dict, _auth: dict = Depends(dashboard_auth.require_dashboard)
):
    """Dashboard-editable base address for admin email links (e.g. http://100.x.y.z:8000).
    Blank clears it. Takes effect on the next email, no restart."""
    raw = str((body or {}).get("admin_url", "")).strip().rstrip("/")
    if raw:
        try:
            AppUrlSetting(app_url=raw)  # same validation: http(s)://, never localhost
        except ValueError as e:
            msgs = "; ".join(str(x.get("msg", x)).replace("Value error, ", "") for x in e.errors()) \
                if hasattr(e, "errors") else str(e)
            raise HTTPException(status_code=422, detail=msgs)
    set_setting("admin_link_url", raw)
    log.info("admin email link address changed to %s", raw or "(cleared)")
    return {"admin_url": raw}


@app.get("/api/settings/followup-url", response_model=None)
def read_followup_url_setting(_auth: dict = Depends(dashboard_auth.require_dashboard)):
    """Public address of the customer follow-up page ('' = use the admin email link address)."""
    return {
        "followup_url": (get_setting("followup_public_url") or "").strip(),
        # Hosted page only: when the Hub last collected customer answers from it, and any problem.
        "pull_configured": bool(config.FOLLOWUP_PULL_KEY and config.FOLLOWUP_SECRET),
        "last_pull": followup_pull_last(),
    }


@app.put("/api/settings/followup-url", response_model=None)
def write_followup_url_setting(
    body: dict, _auth: dict = Depends(dashboard_auth.require_dashboard)
):
    """Address customers' browsers open from the follow-up email buttons (the tunnel/domain).
    Blank clears it. Takes effect on the next email, no restart."""
    raw = str((body or {}).get("followup_url", "")).strip().rstrip("/")
    if raw:
        try:
            AppUrlSetting(app_url=raw)  # http(s)://, never localhost: a customer cannot reach that
        except ValueError as e:
            msgs = "; ".join(str(x.get("msg", x)).replace("Value error, ", "") for x in e.errors()) if hasattr(e, "errors") else str(e)
            raise HTTPException(status_code=422, detail=msgs)
    set_setting("followup_public_url", raw)
    log.info("customer follow-up address changed to %s", raw or "(cleared)")
    return {"followup_url": raw}


@app.post("/api/sync-all")
def trigger_sync_all(request: Request, _auth: dict = Depends(dashboard_auth.require_dashboard)):
    """Manually drain the pending queue. Redirects to the dashboard, or returns JSON."""
    global LAST_SYNC_RESULTS
    results = sync_all_pending(trigger="manual")
    if not results.get("busy"):      # a run that did nothing because another was going must not blank the last real result
        LAST_SYNC_RESULTS = results

    accept_header = request.headers.get("accept", "")
    if "application/json" in accept_header and "text/html" not in accept_header:
        return results

    return RedirectResponse(url="/dashboard", status_code=303)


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

