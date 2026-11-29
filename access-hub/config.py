"""
Central configuration for the Access Hub.

Everything env-driven with sane local-dev defaults. Load order for a .env file:
access-hub/.env first, then the repo-root .env (repo root wins nothing it does
not set). Import this module early; it calls load_dotenv() on import.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HUB_DIR = Path(__file__).resolve().parent
REPO_ROOT = HUB_DIR.parent

# The Timesheet package lives at the repo root, but uvicorn puts access-hub/ on
# sys.path, not its parent. main.py used to add this itself, which meant
# anything importing Timesheet without going through main.py -- sync_writer
# under pytest, the CLI sync tools, the migration scripts -- failed with
# ModuleNotFoundError. config is imported by all of them, so it belongs here.
# append, never insert(0): the repo root holds .venv, dist, .git and large
# assets, so putting it first makes every import in the process scan it before
# site-packages, and lets directories like inventory/ shadow real modules.
# Appended, it is consulted only for names nothing else provides - i.e.
# Timesheet - and costs nothing for anything else.
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

try:
    from dotenv import load_dotenv

    for _candidate in (HUB_DIR / ".env", REPO_ROOT / ".env"):
        if _candidate.exists():
            load_dotenv(_candidate, override=False)
except ImportError:  # dotenv optional; real env vars still work
    pass


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip())
    except (ValueError, AttributeError):
        return default


# ─────────────────────────────────────────────────────────────
# MS Access — the system of record
# ─────────────────────────────────────────────────────────────
ACCESS_DB_PATH: str | None = os.getenv("ACCESS_DB_PATH")
# The finish list the Access forms use is linked from a separate file; the Parts module reads it read-only.
DNM_DB_PATH: str = os.getenv("DNM_DB_PATH") or (
    os.path.join(os.path.dirname(ACCESS_DB_PATH), "DnM DB.accdb") if ACCESS_DB_PATH else r"Z:\Database\DnM DB.accdb")
ACCESS_ODBC_DRIVER: str = os.getenv(
    "ACCESS_ODBC_DRIVER", "Microsoft Access Driver (*.mdb, *.accdb)"
)

# ─────────────────────────────────────────────────────────────
# Pending-queue DB (durable transaction queue — SQLite)
# ─────────────────────────────────────────────────────────────
QUEUE_DB_PATH: str = os.getenv(
    "DB_PATH", str(HUB_DIR / "pending_transactions.db")
)

# ─────────────────────────────────────────────────────────────
# Read mirror (fast local copy of parts/projects the app reads from)
# Phase 1. SQLite by default — zero-ops, rebuildable from Access anytime.
# Set MIRROR_DB_URL to a postgresql:// URL to use Postgres instead.
# ─────────────────────────────────────────────────────────────
MIRROR_DB_URL: str = os.getenv(
    "MIRROR_DB_URL", f"sqlite:///{(HUB_DIR / 'mirror.db').as_posix()}"
)
MIRROR_REFRESH_SECONDS: int = _int("MIRROR_REFRESH_SECONDS", 600)  # 10 min
MIRROR_STALE_SECONDS: int = _int("MIRROR_STALE_SECONDS", 3600)  # served-but-warn threshold

# ── Part images ──────────────────────────────────────────────────────────────
# Confirmed from the live schema:
#   * T_Parts.PartPicture   — a bare filename (Access Hyperlink field), often empty
#   * T_PartDocAttachments  — (CBFPartNumber, FileName, FilePath) child rows;
#                             FilePath like  Z:\Database\Documnts\Part\<CBF>\<file>
# So images are files on the company share, referenced by the DB — not blobs.
IMAGE_CACHE_DIR: str = os.getenv("IMAGE_CACHE_DIR", str(HUB_DIR / "image_cache"))
# Flat folder of "<CBFPartNumber>.jpg" primary part pictures (per the client).
PART_IMAGE_BASE_DIR: str = os.getenv(
    "PART_IMAGE_BASE_DIR", r"Z:\Database\Part Images"
)
# T_PartDocAttachments FilePaths live under here (secondary source).
PART_DOC_BASE_DIR: str = os.getenv(
    "PART_DOC_BASE_DIR", r"Z:\Database\Documnts\Part"
)
# Contact documents live in the folder T_Directory lists as "Contact Doc Attachements"; set this to override it (blank = use T_Directory).
CONTACT_DOC_BASE_DIR: str = os.getenv("CONTACT_DOC_BASE_DIR", "")
IMAGE_CACHE_TTL_SECONDS: int = _int("IMAGE_CACHE_TTL_SECONDS", 86_400)

# ── Projects: which ones are "active" (shown in the app dropdown by default) ──
# T_ProjectManagement.Project_Status is an int code into T_ProjectStatus (1..20:
# Estimating .. Shipped). Active = released for fabrication through ready-to-ship,
# i.e. codes 7..18 — this is the ~23 jobs a warehouse worker logs parts against.
# Everything else stays in the mirror (status='close') so the app can still
# show it behind a "show all" toggle.
#   mode "status_range" (default) — Project_Status between MIN and MAX
#   mode "status_in"              — Project_Status name in PROJECT_OPEN_STATUSES
#   mode "all"                    — every project is 'open'
PROJECT_OPEN_MODE: str = os.getenv("PROJECT_OPEN_MODE", "status_range")
PROJECT_ACTIVE_STATUS_MIN: int = _int("PROJECT_ACTIVE_STATUS_MIN", 7)
PROJECT_ACTIVE_STATUS_MAX: int = _int("PROJECT_ACTIVE_STATUS_MAX", 18)
PROJECT_OPEN_STATUSES: set[str] = {
    s.strip().lower()
    for s in os.getenv("PROJECT_OPEN_STATUSES", "").split(",")
    if s.strip()
}

# ─────────────────────────────────────────────────────────────
# Automatic sync scheduler (Phase 3)
# ─────────────────────────────────────────────────────────────
AUTO_SYNC_ENABLED: bool = _bool("AUTO_SYNC_ENABLED", False)  # opt-in until Phase 3
AUTO_SYNC_SECONDS: int = _int("AUTO_SYNC_SECONDS", 15)
SYNC_MAX_ATTEMPTS: int = _int("SYNC_MAX_ATTEMPTS", 8)  # then -> needs_review

# Timesheet + clock write-through. Access is the system of record for hours and
# punches: every save is queued (durable) AND pushed to Access immediately in a
# background thread, so the worker never waits on, or sees, an Access problem.
# Anything Access could not take stays queued and the auto-sync retries it.
# Off only for tests / a deliberately Access-less dev box.
TS_WRITE_THROUGH: bool = _bool("TS_WRITE_THROUGH", True)

# A timesheet line naming a job or service item that Access does not have is, by default,
# parked for a person to fix (needs_review) - jobs and service items come from Access, and a
# typo must never become a permanent contact in the client's database. Set TS_AUTO_PROVISION=1
# only if the client explicitly wants the Hub to create them on the fly.
TS_AUTO_PROVISION: bool = _bool("TS_AUTO_PROVISION", False)

# ─────────────────────────────────────────────────────────────
# Dashboard auth (Phase 4)
# ─────────────────────────────────────────────────────────────
DASHBOARD_PASSWORD: str | None = os.getenv("DASHBOARD_PASSWORD")
DASHBOARD_IP_ALLOWLIST: list[str] = [
    ip.strip() for ip in os.getenv("DASHBOARD_IP_ALLOWLIST", "").split(",") if ip.strip()
]
# Key for signing the dashboard session cookie. Explicit env var wins; otherwise a random key kept in
# hub_session.key beside the queue database (when a password is set); otherwise random per run.
def _persistent_secret(folder: Path) -> str:
    """A random signing key kept in a small file beside the queue database: created once, so it survives restarts, and unrelated to
    the password, so a captured cookie cannot be used to guess the password offline. "" when the folder cannot be written."""
    f = Path(folder) / "hub_session.key"
    try:
        if f.is_file():
            v = f.read_text(encoding="utf-8").strip()
            if len(v) >= 32:
                return v
        v = os.urandom(32).hex()
        f.write_text(v, encoding="utf-8")
        return v
    except OSError:
        return ""


_secret_env = os.getenv("DASHBOARD_SECRET") or ""
_secret_file = "" if _secret_env or not DASHBOARD_PASSWORD else _persistent_secret(Path(QUEUE_DB_PATH).parent)
DASHBOARD_SECRET: str = _secret_env or _secret_file or os.urandom(24).hex()
# True when the key is the same after a restart (explicit, or the key file): the e-mail password fallback encryption needs that.
DASHBOARD_SECRET_STABLE: bool = bool(_secret_env or _secret_file)
# What the key used to be (derived from the password). Only so e-mail action links sent before the change keep working for their 7 days.
DASHBOARD_SECRET_LEGACY: str = f"cbf-hub::{DASHBOARD_PASSWORD}" if DASHBOARD_PASSWORD and not _secret_env else ""
DASHBOARD_SESSION_HOURS: int = _int("DASHBOARD_SESSION_HOURS", 12)

# Customer follow-up page hosted on Netlify (followup/site). Answer links are signed with
# FOLLOWUP_SECRET - a dedicated key, so the host holds nothing that opens the dashboard.
# The Hub never accepts inbound traffic from customers: it PULLS stored answers from the
# site with FOLLOWUP_PULL_KEY (see mailer/followup_pull.py). Both are blank until set up.
FOLLOWUP_SECRET: str = os.getenv("FOLLOWUP_SECRET", "").strip()
FOLLOWUP_PULL_KEY: str = os.getenv("FOLLOWUP_PULL_KEY", "").strip()
FOLLOWUP_PULL_SECONDS: int = _int("FOLLOWUP_PULL_SECONDS", 60)

# Absolute URL a worker device should open to reach this app (trailing slash
# optional). Used for the dashboard onboarding QR. When unset, the QR falls
# back to whatever Host the operator used to reach the dashboard.
PUBLIC_APP_URL: str = os.getenv("PUBLIC_APP_URL", "").strip()

# ─────────────────────────────────────────────────────────────
# Mobile-app user auth (Hub-owned; replaces the Sheets backend)
# ─────────────────────────────────────────────────────────────
# Secret the old Render/Sheets server used for its unsalted HMAC PIN hashes.
# Only needed to verify not-yet-migrated accounts on first login, after which
# they are rewritten as pbkdf2_sha256. Must match the old server's PIN_SECRET
# or every un-migrated user is locked out at cutover.
LEGACY_PIN_SECRET: str = os.getenv("LEGACY_PIN_SECRET", "chicago-bifold-default-secret")

# Online-guessing limits for the 4-digit PIN keyspace.
QUEUE_STALE_MINUTES: int = _int("QUEUE_STALE_MINUTES", 30)   # /health says "attention" when the oldest waiting row is older than this
LOGIN_MAX_ATTEMPTS: int = _int("LOGIN_MAX_ATTEMPTS", 5)
LOGIN_LOCKOUT_MINUTES: int = _int("LOGIN_LOCKOUT_MINUTES", 15)

# How long a device may re-use its cached offline verifier before it must
# reach the Hub again. 0 disables offline login entirely.
OFFLINE_LOGIN_DAYS: int = _int("OFFLINE_LOGIN_DAYS", 14)

# ─────────────────────────────────────────────────────────────
# CORS
# ─────────────────────────────────────────────────────────────
CORS_ALLOW_ORIGINS: list[str] = [
    o.strip() for o in os.getenv("CORS_ALLOW_ORIGINS", "*").split(",") if o.strip()
] or ["*"]

# ─────────────────────────────────────────────────────────────
# Logging (Phase 5)
# ─────────────────────────────────────────────────────────────
LOG_DIR: str = os.getenv("LOG_DIR", str(HUB_DIR / "logs"))
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_TO_FILE: bool = _bool("LOG_TO_FILE", True)
LOG_MAX_BYTES: int = _int("LOG_MAX_BYTES", 5_000_000)
LOG_BACKUP_COUNT: int = _int("LOG_BACKUP_COUNT", 10)

# ─────────────────────────────────────────────────────────────
# Email alerts & outbox (Phase 1)
# ─────────────────────────────────────────────────────────────
EMAIL_ENABLED: bool = _bool("EMAIL_ENABLED", False)
EMAIL_PROVIDER: str = os.getenv("EMAIL_PROVIDER", "smtp").strip().lower()
# Public address of the customer follow-up page (a tunnel or domain). The dashboard setting wins.
FOLLOWUP_PUBLIC_URL: str = os.getenv("FOLLOWUP_PUBLIC_URL", "").strip()
EMAIL_DEV_REDIRECT: str = os.getenv("EMAIL_DEV_REDIRECT", "").strip()
EMAIL_FROM: str = os.getenv("EMAIL_FROM", "hub@chicagobifold.com").strip()
EMAIL_REPLY_TO: str = os.getenv("EMAIL_REPLY_TO", "").strip()
EMAIL_SMTP_HOST: str = os.getenv("EMAIL_SMTP_HOST", "localhost").strip()
EMAIL_SMTP_PORT: int = _int("EMAIL_SMTP_PORT", 587)
EMAIL_SMTP_TLS: bool = _bool("EMAIL_SMTP_TLS", True)
EMAIL_SMTP_USER: str = os.getenv("EMAIL_SMTP_USER", "").strip()
EMAIL_SMTP_PASS: str = os.getenv("EMAIL_SMTP_PASS", "").strip()
EMAIL_CHECK_INTERVAL_SECONDS: int = _int("EMAIL_CHECK_INTERVAL_SECONDS", 5)


def summary() -> dict:
    """Non-secret snapshot for /health and startup logging."""
    return {
        "access_db_set": bool(ACCESS_DB_PATH),
        "queue_db": QUEUE_DB_PATH,
        "mirror_db_url": MIRROR_DB_URL,
        "mirror_refresh_seconds": MIRROR_REFRESH_SECONDS,
        "part_image_base_dir": PART_IMAGE_BASE_DIR,
        "part_doc_base_dir": PART_DOC_BASE_DIR,
        "project_open_mode": PROJECT_OPEN_MODE,
        "auto_sync_enabled": AUTO_SYNC_ENABLED,
        "dashboard_auth": bool(DASHBOARD_PASSWORD) or bool(DASHBOARD_IP_ALLOWLIST),
        "email_enabled": EMAIL_ENABLED,
        "email_provider": EMAIL_PROVIDER,
    }


# ─────────────────────────────────────────────────────────────
# Worker-app sessions (see worker_auth.py)
# ─────────────────────────────────────────────────────────────
# Whether the worker-facing write endpoints REQUIRE a session token.
#
# Default False, deliberately: the shop floor runs a built Expo bundle whose
# source is not in this repo, and it does not send a token yet. Turning this
# on before that bundle is rebuilt locks every worker out of requisition,
# receiving, MTO and inventory mid-shift. Until it is on, the Hub must stay on
# the shop LAN — those endpoints accept unauthenticated writes.
REQUIRE_WORKER_AUTH: bool = _bool("REQUIRE_WORKER_AUTH", False)

