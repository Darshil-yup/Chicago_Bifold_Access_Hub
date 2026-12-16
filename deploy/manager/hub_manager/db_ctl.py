"""Database step of an update: bring the Access database up to what the new Hub needs while the Hub is stopped.
It runs the same engine as Database Changes\\upgrade_database.bat (backup first, restored on failure), so nothing has to be run by hand."""
from __future__ import annotations

import contextlib
import io
from pathlib import Path
from typing import Optional

from hub_manager import paths


def access_path(layout) -> Optional[Path]:
    """ACCESS_DB_PATH from the Hub's hub.env (a mapped drive turned into its network path: an administrator window does not see Z:)."""
    from hub_update.orchestrator import _parse_env_file
    value = _parse_env_file(Path(layout.data_root) / "hub.env").get("ACCESS_DB_PATH", "").strip()
    return Path(paths.to_unc(value)) if value else None


def _engine(db: Path, report_dir: Path, *flags: str) -> tuple[int, str]:
    import upgrade_database as ud
    ud.LOG.clear()          # the engine keeps its report in a module list; start each run clean
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = ud.main(["--db", str(db), "--report-dir", str(report_dir), *flags])
    return int(code or 0), buf.getvalue()


def _why(text: str, default: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip().startswith(("STOP:", "FAILED:", "NOT restored:"))]
    return lines[-1] if lines else default


def upgrade(layout) -> str:
    """Preview, then apply only when something is pending. Returns one line for the update window; raises RuntimeError when the database
    could not be brought up to date (the engine has put the database back), so the update is rolled back instead of starting a Hub that cannot work."""
    db = access_path(layout)
    if db is None:
        return "The Access database path (ACCESS_DB_PATH in hub.env) was not found, so the database was not checked. Run Database Changes\\upgrade_database.bat once."
    if not db.exists():
        return f"The Access database could not be reached ({db}), so it was not checked. Run Database Changes\\upgrade_database.bat once."
    reports = Path(layout.history_log).parent / "database-reports"
    code, text = _engine(db, reports)
    if code == 0:
        return "The Access database was already up to date."
    if code != 3:
        raise RuntimeError(_why(text, "The Access database could not be checked.") + " Then run the update again.")
    code, text = _engine(db, reports, "--apply", "--yes")
    if code != 0:
        raise RuntimeError(_why(text, "The Access database upgrade failed; the database was put back as it was.") + " Then run the update again.")
    done = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("Done.")]
    return "The Access database was upgraded. " + (done[-1] if done else "")
