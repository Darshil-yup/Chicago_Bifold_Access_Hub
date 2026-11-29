"""
hub-db-upgrade.exe -- the customer-facing front end for the Access database upgrade.

The real work (backup -> apply -> verify -> automatic rollback) lives in
deploy/database-changes/upgrade_database.py and is bundled unchanged. This wrapper
exists because the customer's PC has no Python and must never be told to open a
terminal: it finds the database from the Hub's own config, offers a Preview first,
and -- for Apply -- stops the Hub service while the file is changed and starts it
again afterwards (the Hub caches the table layout per process, so it has to be
restarted to pick up new columns anyway).

    hub-db-upgrade.exe                          interactive (what the Start-menu shortcut runs)
    hub-db-upgrade.exe --db <path>              preview only
    hub-db-upgrade.exe --db <path> --apply      apply (asks to type YES unless --yes)
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import upgrade_database as up

# The env override exists so tests can exercise the stop/start logic against a
# stand-in name instead of a customer's real service.
SERVICE = os.environ.get("HUB_SERVICE_NAME", "ChicagoAccessHub")
APP_NAME = "Chicago BiFold Access Hub"


def _data_dir() -> Path:
    override = os.environ.get("HUB_DATA_DIR", "").strip()
    if override:
        return Path(override)
    return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / APP_NAME


def _db_from_hub_env() -> str:
    """The database the installed Hub is configured for, or '' if unknown."""
    try:
        for line in (_data_dir() / "hub.env").read_text(encoding="utf-8-sig").splitlines():
            if line.strip().startswith("ACCESS_DB_PATH="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _sc(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sc.exe", *args], capture_output=True, text=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _service_state() -> str:
    """'RUNNING' / 'STOPPED' / ... or '' when the service is not installed."""
    out = _sc("query", SERVICE).stdout
    for line in out.splitlines():
        if "STATE" in line:
            return line.split()[-1].upper()
    return ""


def _wait_state(want: str, seconds: int) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if _service_state() == want:
            return True
        time.sleep(1)
    return _service_state() == want


def _pause() -> None:
    if sys.stdin and sys.stdin.isatty():
        try:
            input("\nPress Enter to close this window...")
        except EOFError:
            pass


def _run_apply(db: str, extra: list[str]) -> int:
    """Stop the Hub, upgrade (with its own backup + rollback), start the Hub again."""
    was_running = _service_state() == "RUNNING"
    if was_running:
        print("\nStopping the Hub service so nothing is using the database...")
        _sc("stop", SERVICE)
        if not _wait_state("STOPPED", 45):
            print("The Hub service did not stop in time. Nothing was changed.")
            return 2
    try:
        return up.main(["--db", db, "--apply", "--yes", *extra])
    finally:
        if was_running:
            print("\nStarting the Hub service again...")
            _sc("start", SERVICE)
            if _wait_state("RUNNING", 45):
                print("The Hub is running.")
            else:
                print("The Hub service did not report RUNNING - start it from Services "
                      f"('{APP_NAME}') or restart this PC.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="path to DBMS_be.accdb (default: the Hub's configured database)")
    ap.add_argument("--apply", action="store_true", help="apply the changes (default: preview only)")
    ap.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    ap.add_argument("--timesheet-db", help="the Hub's timesheet.db, to fix worker -> contact mapping")
    a = ap.parse_args(argv)

    report_dir = str(_data_dir() / "db-upgrade-reports")
    extra = ["--report-dir", report_dir]
    if a.timesheet_db:
        extra += ["--timesheet-db", a.timesheet_db]

    # ---- scripted -------------------------------------------------------
    if a.db:
        if a.apply:
            if not a.yes and input("Type YES to modify the database: ").strip() != "YES":
                print("Cancelled - nothing changed.")
                return 2
            return _run_apply(a.db, extra)
        return up.main(["--db", a.db, *extra])

    # ---- interactive ----------------------------------------------------
    print()
    print(f"  {APP_NAME} - database upgrade")
    print("  " + "-" * 46)
    print("  * close Access on every PC before you apply")
    print("  * a backup is made automatically before any change")
    print("  * if anything fails, the database is restored for you")
    print()
    default = _db_from_hub_env()
    prompt = "  Database file" + (f" [{default}]" if default else " (e.g. C:\\Database\\DBMS_be.accdb)") + ": "
    db = input(prompt).strip().strip('"') or default
    if not db or not os.path.exists(db):
        print(f"\n  File not found: {db or '(nothing entered)'}")
        _pause()
        return 2

    print("\n  [1] Preview - shows what would change, changes nothing")
    print("  [2] Apply the changes")
    choice = input("  Choose 1 or 2 [1]: ").strip() or "1"
    print()
    if choice == "2":
        code = _run_apply(db, extra)
    else:
        code = up.main(["--db", db, *extra])
        if code == 3:
            print("\n  Changes are pending. Run this again and choose 2 to apply them.")
    print(f"\n  A report was saved in: {report_dir}")
    _pause()
    return 0 if code == 3 else code


if __name__ == "__main__":
    raise SystemExit(main())
