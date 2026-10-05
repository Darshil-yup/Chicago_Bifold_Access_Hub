"""
Entry point for the installed Chicago BiFold Access Hub executable.

Layered on top of access-hub/main.py rather than replacing it: this file's job
is to (1) discover where the running .exe puts its resources, (2) load the
customer's configuration from a well-known ProgramData path, (3) tell uvicorn
where to serve. Everything past that is the same FastAPI app the dev server
serves; no code paths are duplicated.

Runs both as a normal Python script (during dev / testing) and as a frozen
PyInstaller executable in production.
"""
from __future__ import annotations

import argparse
import ctypes
import logging
import os
import sys
from pathlib import Path


# ── path discovery ────────────────────────────────────────────────────────

def _bundle_root() -> Path:
    """
    Directory where the running executable's resources live.

    Frozen: PyInstaller unpacks --collect-* trees under `sys._MEIPASS`. Non-
    frozen: the repo root two levels up from this file. Consumers use this to
    find bundled `access-hub/` and `Timesheet/` sources.
    """
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent.parent


def _data_root() -> Path:
    """
    Where the Hub keeps its writable state (SQLite queues, logs, hub.env).

    Deliberately outside Program Files: on Windows the installed .exe lives
    under HKLM-guarded Program Files, and a Windows service running as
    LocalSystem cannot open a SQLite file there for write. `%ProgramData%\\
    Chicago BiFold Hub` is world-readable-writable-by-installer-choice and
    survives a reinstall so the queue is not lost.
    """
    override = os.getenv("HUB_DATA_DIR")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        # Must match the installer's HubName ("Chicago BiFold Access Hub") so a
        # service launched without --config-dir finds the wizard's hub.env.
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Chicago BiFold Access Hub"
    # Dev: keep it next to the source so a `python launcher.py` does not spill
    # SQLite files into an unrelated location.
    return Path(__file__).resolve().parent / "_dev_data"


# ── config loading ─────────────────────────────────────────────────────────

def _load_env_file(path: Path) -> dict[str, str]:
    """
    Read `KEY=VALUE` lines into a dict. Blank lines and `#` comments ignored.
    Quotes around values are stripped so the wizard can safely round-trip a
    Windows path that contains a space.
    """
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        out[k.strip()] = v
    return out


def _apply_env(env: dict[str, str]) -> None:
    """
    Set every KEY that is not already in the environment. An env var set by
    the installer or the service manager wins over the file, so a customer
    can override without editing hub.env by hand.
    """
    for k, v in env.items():
        os.environ.setdefault(k, v)


# ── main ──────────────────────────────────────────────────────────────────

def _prepare_import_path() -> None:
    """Point sys.path at the bundled sources so `import config` etc. resolves."""
    root = _bundle_root()
    for sub in ("access-hub", ""):  # "" so the Timesheet package resolves as a top-level
        candidate = root / sub if sub else root
        p = str(candidate)
        if p not in sys.path:
            sys.path.insert(0, p)


def _ensure_data_dir() -> Path:
    d = _data_root()
    d.mkdir(parents=True, exist_ok=True)
    (d / "logs").mkdir(exist_ok=True)
    return d


def _seed_timesheet_db(data_dir: Path) -> None:
    """
    Seed the customer's timesheet.db from the bundled roster when it is missing
    or empty. The employees/jobs/PINs originate from a one-time workbook import;
    the bundled DB is that import's result, so a fresh install starts with a
    populated timesheet instead of an empty employee dropdown.

    Only seeds when the target is absent OR has zero employees, so it never
    overwrites a Hub that workers have already been using.

    History back-fill: an install seeded by an EARLIER build got only the
    roster (employees/jobs), because the bundled DB then carried no history. If
    such a DB has a roster but zero timesheet lines, the historical entries and
    clock punches from the (now history-bearing) bundled seed are copied in
    without touching the live roster, PIN changes, or anything workers have
    logged since. That heals a blank Timesheet tab on an existing install the
    same way a fresh install already comes with history.
    """
    dst = data_dir / "timesheet.db"
    seed = _bundle_root() / "Timesheet" / "timesheet.db"
    if not seed.exists():
        return
    log = logging.getLogger("hub")
    needs_seed = not dst.exists()
    if dst.exists():
        try:
            import sqlite3
            conn = sqlite3.connect(str(dst))
            try:
                n = conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
            finally:
                conn.close()
            needs_seed = (n == 0)
        except Exception:
            needs_seed = False  # unknown/newer schema — never clobber real data
    if needs_seed:
        import shutil
        try:
            shutil.copyfile(seed, dst)
            log.info("seeded timesheet.db from bundled roster")
            return
        except OSError as exc:  # pragma: no cover - environment dependent
            log.warning("could not seed timesheet.db: %s", exc)
            return

    _backfill_timesheet_history(dst, seed, log)


def _backfill_timesheet_history(dst: Path, seed: Path, log) -> None:
    """
    Copy historical entries + clock punches from the bundled seed into an
    existing install. Uses INSERT OR IGNORE keyed by primary keys so it
    safely merges missing history without overwriting or duplicating live data.
    """
    import sqlite3
    try:
        conn = sqlite3.connect(str(dst))
    except Exception as exc:  # pragma: no cover - environment dependent
        log.warning("history back-fill: cannot open timesheet.db: %s", exc)
        return
    try:
        conn.execute("ATTACH DATABASE ? AS seed", (str(seed),))
        seed_entries = conn.execute("SELECT COUNT(*) FROM seed.entries").fetchone()[0]
        if seed_entries == 0:
            return  # nothing to back-fill from
        with conn:
            # Reference rows first (INSERT OR IGNORE keeps any the roster seed
            # already wrote), then the history keyed by its own primary keys so
            # a partial prior copy cannot duplicate.
            for tbl in ("jobs", "service_items", "projects", "entries", "clock_events"):
                conn.execute(f"INSERT OR IGNORE INTO {tbl} SELECT * FROM seed.{tbl}")
            n_e = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            n_c = conn.execute("SELECT COUNT(*) FROM clock_events").fetchone()[0]
        log.info("back-filled timesheet history: %d entries, %d clock punches", n_e, n_c)
    except Exception as exc:  # pragma: no cover - environment dependent
        log.warning("history back-fill skipped: %s", exc)
    finally:
        try:
            conn.execute("DETACH DATABASE seed")
        except Exception:
            pass
        conn.close()


def _prepare_config(data_dir: Path) -> None:
    """
    Load `hub.env` if it exists and point the log directory and SQLite files
    at the writable data directory. Missing hub.env falls through to whatever
    the underlying config.py inherits from process env, which is what the dev
    launcher relies on.
    """
    env = _load_env_file(data_dir / "hub.env")
    _apply_env(env)

    # Every SQLite path the Hub writes to lives under the data dir. Point them
    # there explicitly so a fresh install works before any first-run wizard has
    # touched hub.env.
    #
    # IMPORTANT: these keys must be the exact names the app reads, or the
    # frozen exe silently falls back to a path inside its read-only bundle and
    # crashes at startup with "unable to open database file":
    #   * queue DB  -> DB_PATH        (database.py, config.QUEUE_DB_PATH)
    #   * mirror    -> MIRROR_DB_URL   (config.MIRROR_DB_URL, a sqlite:/// URL)
    #   * timesheet -> TIMESHEET_DB_PATH (Timesheet/db.py)
    defaults = {
        "LOG_DIR": str(data_dir / "logs"),
        "DB_PATH": str(data_dir / "pending_transactions.db"),
        "MIRROR_DB_URL": f"sqlite:///{(data_dir / 'mirror.db').as_posix()}",
        "TIMESHEET_DB_PATH": str(data_dir / "timesheet.db"),
    }
    install_dir = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
    if (install_dir / "resources").exists():
        defaults["HUB_RESOURCES_DIR"] = str(install_dir / "resources")
    if (install_dir / "webroot").exists():
        defaults["WEBROOT_DIR"] = str(install_dir / "webroot")
    for k, v in defaults.items():
        os.environ.setdefault(k, v)


def _first_run_needed(data_dir: Path) -> bool:
    """
    True when the customer has not yet supplied a dashboard password. That is
    the one thing the Hub cannot boot safely without, so it is the trigger for
    the wizard.
    """
    if os.environ.get("DASHBOARD_PASSWORD"):
        return False
    env_file = data_dir / "hub.env"
    if not env_file.exists():
        return True
    return not _load_env_file(env_file).get("DASHBOARD_PASSWORD")


def _run_first_run_wizard(data_dir: Path) -> int:
    """
    Show the graphical wizard, blocking until the customer closes it. Exit
    code 0 means hub.env was written and we can proceed to start the Hub.
    """
    # Imported here rather than at module scope so a headless service run --
    # which will never call this -- does not pay tkinter's startup cost.
    from first_run import run_wizard  # type: ignore
    return run_wizard(data_dir)


def _run_uvicorn() -> None:
    """
    Hand off to uvicorn.run with the same knobs the dev launcher passes.
    Single-worker is deliberate: the mirror-refresh loop, auto-sync loop, and
    SQLite queue are per-process, and a second worker would race them.
    """
    import uvicorn
    host = os.environ.get("HUB_BIND_HOST", "0.0.0.0")
    port = int(os.environ.get("HUB_PORT", "8000"))
    uvicorn.run("main:app", host=host, port=port, workers=1, log_level="info")


def _showbox(kind: str, title: str, msg: str) -> None:
    """
    Windows MessageBox without touching tkinter. Used when the wizard cannot
    even start (e.g. the customer double-clicked while the service is running).
    kind: "info", "warn", "error".
    """
    if sys.platform != "win32":
        print(f"[{kind.upper()}] {title}: {msg}", file=sys.stderr)
        return
    flags = {"info": 0x40, "warn": 0x30, "error": 0x10}.get(kind, 0)
    ctypes.windll.user32.MessageBoxW(None, msg, title, flags | 0x0)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="access-hub", add_help=True)
    ap.add_argument("--wizard", action="store_true",
                    help="Force the first-run wizard even if hub.env is populated.")
    ap.add_argument("--config-dir", help="Override the ProgramData location for hub.env.")
    args = ap.parse_args(argv)

    if args.config_dir:
        os.environ["HUB_DATA_DIR"] = args.config_dir

    data_dir = _ensure_data_dir()
    _prepare_import_path()
    _prepare_config(data_dir)
    _seed_timesheet_db(data_dir)

    if args.wizard or _first_run_needed(data_dir):
        rc = _run_first_run_wizard(data_dir)
        if rc != 0:
            _showbox("warn", "Access Hub",
                     "First-time setup was not completed. The Hub will not start.\n\n"
                     "Run the setup shortcut from the Start menu to try again.")
            return rc
        # Reload hub.env now that the wizard wrote it.
        _apply_env(_load_env_file(data_dir / "hub.env"))

    # A last sanity check before uvicorn touches Access: without this the
    # dashboard would open in a state where the console banner warns
    # "unprotected", and we would rather refuse to boot than serve that.
    if not os.environ.get("DASHBOARD_PASSWORD"):
        _showbox("error", "Access Hub",
                 "DASHBOARD_PASSWORD is not set. Re-run first-time setup.")
        return 2

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    _run_uvicorn()
    return 0


if __name__ == "__main__":
    sys.exit(main())
