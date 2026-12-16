"""Everything the window can ask for. Each public method returns a dict with ok; an exception becomes {ok: False, message, details}."""
from __future__ import annotations

import functools
import os
import subprocess
import threading
import traceback
from pathlib import Path
from typing import Callable, Optional

from hub_manager import db_ctl, envfile, merge_ctl, paths, update_ctl


def _safe(fn):
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        try:
            return fn(self, *a, **kw)
        except Exception as e:  # noqa: BLE001 - the page shows the message; the trace is behind "Copy details"
            return {"ok": False, "message": str(e) or e.__class__.__name__, "details": traceback.format_exc()}
    return wrapper


def _last_line(text: str, default: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1] if lines else default


class Api:
    def __init__(self, folder: Path, emit: Callable[[dict], None], layout=None, admin: Optional[Callable[[], bool]] = None,
                 relaunch: Optional[Callable[..., bool]] = None, stager: Optional[Callable[[], Path]] = None):
        from hub_update.paths import InstallLayout
        self._folder = Path(folder)
        self._emit = emit
        self._layout = layout or InstallLayout.default()
        if admin is None or relaunch is None or stager is None:
            from hub_manager import shell  # imported only when a default is needed
            admin = admin or shell.is_admin
            relaunch = relaunch or shell.relaunch_elevated
            stager = stager or shell.stage_self
        self._admin = admin
        self._relaunch = relaunch
        self._stager = stager      # copies this exe to a local folder before the elevated restart (an elevated process cannot see Z:)
        self._window_closer: Optional[Callable[[], None]] = None      # set by the shell once the window exists
        self._update_lock = threading.Lock()

    @_safe
    def close_app(self):
        """Close the window (used once an elevated copy has taken over)."""
        if self._window_closer is None:
            return {"ok": True, "closed": False}
        self._window_closer()
        return {"ok": True}

    # ── state ──
    @_safe
    def get_state(self):
        from hub_update.version import read_installed
        installed = read_installed(self._layout.version_file)
        pkg = update_ctl.find_package(self._folder)
        info = update_ctl.read_package_info(pkg) if pkg else None
        blocker = update_ctl.check_can_update(info, installed) if info else "No update file (.hubpkg) was found next to this program."
        return {"ok": True, "installed": installed, "is_admin": bool(self._admin()), "can_update": blocker is None, "blocker": blocker,
                "package": None if not info else {"version": info.version, "description": info.description, "checksum_ok": info.checksum_ok, "name": info.path.name}}

    @_safe
    def relaunch_for_keys(self):
        return {"ok": True, "relaunched": bool(self._relaunch(["--screen", "keys"], exe=str(self._stager())))}

    # ── update ──
    @_safe
    def update_start(self, apply_path: Optional[str] = None):
        if not self._admin():
            pkg = update_ctl.find_package(self._folder)
            if not pkg:
                return {"ok": False, "message": "No update file (.hubpkg) was found next to this program."}
            staged = update_ctl.stage_package(pkg, paths.stage_dir())
            if not self._relaunch(["--apply", str(staged)], exe=str(self._stager())):
                return {"ok": False, "message": "The update needs administrator rights."}
            return {"ok": True, "relaunched": True}
        pkg = Path(apply_path) if apply_path else update_ctl.find_package(self._folder)
        if not pkg:
            return {"ok": False, "message": "No update file (.hubpkg) was found."}

        if not self._update_lock.acquire(blocking=False):
            return {"ok": False, "message": "An update is already running."}

        def work():
            def ev(e):
                self._emit({"type": "update", **e})
            try:
                try:
                    notes: list = []
                    result = update_ctl.run_update(pkg, self._layout, ev, before_start=lambda: notes.append(db_ctl.upgrade(self._layout)) or notes[-1])
                    if notes:
                        result["database"] = notes[-1]
                except Exception as e:  # noqa: BLE001
                    result = {"ok": False, "message": str(e), "rolled_back": False, "from": "", "to": "", "log": str(self._layout.history_log)}
                self._emit({"type": "update", "final": True, "result": result})
            finally:
                self._update_lock.release()
        try:
            threading.Thread(target=work, daemon=True).start()
        except Exception:
            self._update_lock.release()
            raise
        return {"ok": True, "started": True}

    # ── merge ──
    def _main(self, main: Optional[str]) -> Optional[str]:
        return paths.to_unc(main) if main else None

    @_safe
    def merge_info(self, main: Optional[str] = None):
        return merge_ctl.main_info(self._folder, self._main(main))

    @_safe
    def merge_preview(self, main: Optional[str] = None, create_missing_jobs: bool = False):
        import merge_databases as md
        got = merge_ctl.run_engine(md.run, self._folder, apply=False, yes=False, only=None, skip=None, main=self._main(main), create_missing_jobs=create_missing_jobs)
        return {"ok": got["code"] == 0, **got, "rows": merge_ctl.parse_rows(got["text"]), "unlinked": merge_ctl.parse_unlinked(got["text"]),
                "mapping": merge_ctl.read_map(self._folder), "message": "" if got["code"] == 0 else got["text"].splitlines()[-1] if got["text"] else "The preview failed."}

    def _write_guard(self, main: Optional[str]) -> Optional[dict]:
        """The refusal to return before anything is written to the main database, or None when it is safe to go on."""
        info = merge_ctl.main_info(self._folder, self._main(main))
        if not info.get("ok"):
            return {"ok": False, "message": info.get("message", "The main database was not found.")}
        if info["open_in_access"]:
            return {"ok": False, "code": "open_in_access", "message": "The main database is open in Access. Close it everywhere, then try again."}
        if info["hub_running"]:
            return {"ok": False, "code": "hub_running", "message": "The Hub is running and using this database. Stop the Hub first."}
        return None

    @_safe
    def merge_apply(self, main: Optional[str] = None):
        refused = self._write_guard(main)
        if refused:
            return refused
        import merge_databases as md
        got = merge_ctl.run_engine(md.run, self._folder, apply=True, yes=True, only=None, skip=None, main=self._main(main))
        return {"ok": got["code"] == 0, **got, "rows": merge_ctl.parse_rows(got["text"]), "message": "" if got["code"] == 0 else "The merge reported a problem; read the report below."}

    @_safe
    def merge_check(self, main: Optional[str] = None):
        import merge_databases as md
        got = merge_ctl.run_engine(md.run_check, self._folder, main=self._main(main))
        return {"ok": got["code"] == 0, **got, **({} if got["code"] == 0 else {"message": _last_line(got["text"], "The check failed")})}

    @_safe
    def merge_clean(self, main: Optional[str] = None, apply: bool = False):
        if apply:
            refused = self._write_guard(main)
            if refused:
                return refused
        import merge_databases as md
        got = merge_ctl.run_engine(md.run_clean, self._folder, apply=apply, yes=True, main=self._main(main))
        return {"ok": got["code"] == 0, **got, **({} if got["code"] == 0 else {"message": _last_line(got["text"], "The check failed")})}

    @_safe
    def merge_map(self, name: str, contact_id: int):
        merge_ctl.set_mapping(self._folder, name, int(contact_id))
        return {"ok": True, "mapping": merge_ctl.read_map(self._folder)}

    @_safe
    def merge_contacts(self, main: Optional[str] = None):
        if not main:
            info = merge_ctl.main_info(self._folder, None)
            if not info.get("ok"):
                return {"ok": False, "message": info.get("message", "The main database was not found.")}
            main = info["path"]
        return {"ok": True, "contacts": merge_ctl.employee_contacts(self._main(main))}

    # ── Hub service ──
    def _restart_hub(self) -> dict:
        from hub_update import service
        nssm = self._layout.vendor("nssm.exe")
        service.stop(nssm, "ChicagoAccessHub")
        if not service.wait_stopped(nssm, "ChicagoAccessHub"):
            return {"ok": False, "stopped": False, "message": "The Hub did not stop in time, so it was not started again."}
        service.start(nssm, "ChicagoAccessHub")
        return {"ok": True, "stopped": True, "healthy": service.wait_healthy("http://localhost:8000/health", 90.0)}

    @_safe
    def _hub_service(self, action: str):
        if not self._admin():
            return {"ok": False, "needs_admin": True, "message": "This needs administrator rights."}
        from hub_update import service
        nssm = self._layout.vendor("nssm.exe")
        if action == "stop":
            service.stop(nssm, "ChicagoAccessHub")
            if not service.wait_stopped(nssm, "ChicagoAccessHub"):
                return {"ok": False, "stopped": False, "message": "The Hub did not stop in time."}
            return {"ok": True, "stopped": True}
        if action == "start":
            service.start(nssm, "ChicagoAccessHub")
            return {"ok": True, "healthy": service.wait_healthy("http://localhost:8000/health", 90.0)}
        return {"ok": False, "message": f"Unknown action {action!r}."}

    # ── follow-up keys ──
    @_safe
    def keys_status(self):
        env = envfile.find_env_file()
        return {"ok": True, "found": env is not None, "is_admin": bool(self._admin()), "keys": envfile.key_status(env) if env else {k: False for k in envfile.KEYS}}

    @_safe
    def keys_save(self, secret: str, pull: str):
        if not self._admin():
            return {"ok": False, "needs_admin": True, "message": "Saving the keys needs administrator rights."}
        env = envfile.find_env_file()
        if env is None:
            return {"ok": False, "message": "hub.env was not found. Is the Access Hub installed on this PC?"}
        bak = envfile.write_keys(env, secret, pull)
        try:
            res = self._restart_hub()
        except Exception as e:  # noqa: BLE001 - the keys ARE saved; only the restart failed
            return {"ok": True, "healthy": False, "backup_made": bool(bak),
                    "message": f"The keys are saved, but the Hub could not be restarted ({e}). Restart it from Services (ChicagoAccessHub)."}
        out = {"ok": True, "backup_made": bool(bak), "healthy": bool(res.get("healthy", False))}
        if not res.get("ok", True):
            out["message"] = "The keys are saved, but the Hub was not restarted: " + (res.get("message") or "it did not stop.")
        return out

    # ── folders ──
    @_safe
    def open_folder(self, which: str):
        target = {"reports": self._folder / "reports", "incoming": self._folder / "incoming",
                  "logs": Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Chicago BiFold Access Hub" / "logs"}.get(which)
        if target is None:
            return {"ok": False, "message": "Unknown folder."}
        target.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(target)])
        return {"ok": True}
