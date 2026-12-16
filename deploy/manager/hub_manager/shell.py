"""The program around the pieces: elevation, the window, the fallback, and the command line (--apply, --screen, --selftest)."""
from __future__ import annotations

import argparse
import ctypes
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from hub_manager import __version__


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _shell_execute(exe: str, params: str) -> int:
    return int(ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1))


def stage_self() -> Path:
    """A local copy of this exe next to the staged update (an elevated process cannot open the exe on a mapped drive such as Z:)."""
    if not getattr(sys, "frozen", False):
        return Path(sys.executable)
    from hub_manager import paths
    dest = paths.stage_dir()
    try:
        dest.mkdir(parents=True, exist_ok=True)
        out = dest / Path(sys.executable).name
        shutil.copy2(sys.executable, out)
    except OSError as e:
        raise RuntimeError(f"This program could not be copied to {dest} for the administrator restart: {e}") from e
    return out


def relaunch_elevated(args: list, exe: Optional[str] = None) -> bool:
    """Start this program again with administrator rights (one UAC prompt). The caller closes its own window afterwards.
    exe: the program to start instead of this one (a local copy, so that it does not live on a mapped drive)."""
    exe = str(exe) if exe else sys.executable
    if getattr(sys, "frozen", False):
        params = subprocess.list2cmdline(list(args))
    else:
        params = subprocess.list2cmdline([str(Path(__file__).resolve().parents[1] / "run_manager.py"), *args])
    return _shell_execute(exe, params) > 32


def _registry_version() -> Optional[str]:
    try:
        import winreg
        guid = r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        for hive, path in ((winreg.HKEY_LOCAL_MACHINE, guid), (winreg.HKEY_CURRENT_USER, guid.replace("WOW6432Node\\", ""))):
            try:
                with winreg.OpenKey(hive, path) as k:
                    return str(winreg.QueryValueEx(k, "pv")[0])
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        pass
    return None


def webview2_installed(reader: Optional[Callable[[], Optional[str]]] = None) -> bool:
    v = (reader or _registry_version)()
    return bool(v) and v != "0.0.0.0"


def base_folder() -> Path:
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]


def ui_folder() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    return (Path(bundle) / "hub_manager" / "ui") if bundle else Path(__file__).resolve().parent / "ui"


def parse_args(argv):
    ap = argparse.ArgumentParser(prog="AccessHub-Manager")
    ap.add_argument("--apply", help="apply this update package straight away (used for the elevated restart)")
    ap.add_argument("--screen", choices=("update", "merge", "keys"), help="open on this screen")
    ap.add_argument("--selftest", action="store_true", help="check that the program's parts are present, then exit")
    return ap.parse_args(argv)


def selftest() -> int:
    result = {"version": __version__, "ui_assets": all((ui_folder() / n).is_file() for n in ("index.html", "app.css", "app.js", "logo.png"))}
    for key, mod in (("hub_update", "hub_update.orchestrator"), ("merge_engine", "merge_databases"), ("db_upgrade", "upgrade_database"), ("db_invoice_tables", "add_invoice_tables_to_access"), ("db_timeoff_seed", "timeoff_seed_data"), ("pyodbc", "pyodbc"), ("webview", "webview")):
        try:
            __import__(mod)
            result[key] = True
        except Exception as e:  # noqa: BLE001
            result[key] = False
            result[key + "_error"] = str(e)
    try:
        __import__("tkinter")
        result["tkinter"] = True        # the fallback window needs it; not fatal
    except Exception as e:  # noqa: BLE001
        result["tkinter"] = False
        result["tkinter_error"] = str(e)
    result["webview2"] = webview2_installed()
    print(json.dumps(result))
    return 0 if all(result[k] for k in ("ui_assets", "hub_update", "merge_engine", "db_upgrade", "db_invoice_tables", "db_timeoff_seed")) else 1


def _should_allow_retry(result) -> bool:
    """True when nothing is running after update_start (cancelled admin prompt, refusal, error): let the user try again."""
    return not (isinstance(result, dict) and (result.get("started") or result.get("relaunched")))


def _result_text(result) -> str:
    """What the fallback window logs for an update_start result: its message, or the raw value when there is none."""
    if isinstance(result, dict) and result.get("message"):
        return str(result["message"])
    return str(result)


def _fallback_update(folder: Path, auto_apply: Optional[str]) -> int:
    """A plain window that can still run the update when WebView2 is not available."""
    import queue
    import tkinter as tk
    from tkinter import messagebox, scrolledtext
    from hub_manager.api import Api
    root = tk.Tk(); root.title("Chicago BiFold Access Hub - Update"); root.geometry("620x420")
    log = scrolledtext.ScrolledText(root, state="disabled", font=("Consolas", 10)); log.pack(fill="both", expand=True, padx=10, pady=10)
    events: "queue.Queue[dict]" = queue.Queue()
    started = {"v": False}

    def add(text: str):
        log.configure(state="normal"); log.insert("end", text + "\n"); log.configure(state="disabled"); log.see("end")

    def handle(e: dict):
        if e.get("final"):
            r = e["result"]; add(r["message"]); messagebox.showinfo("Update", r["message"]) if r["ok"] else messagebox.showerror("Update", r["message"])
        else:
            add(f"{e['step']}: {e['state']} {e.get('detail', '')}")

    def poll():
        try:
            while True:
                ev = events.get_nowait()
                try:
                    handle(ev)
                except Exception:  # noqa: BLE001  (one bad event must not stop the queue)
                    pass
        except queue.Empty:
            pass
        root.after(100, poll)

    api = Api(folder, events.put)  # worker thread only puts; the Tk thread drains
    st = api.get_state()
    add(f"Installed {st.get('installed')}; update {((st.get('package') or {}).get('version'))}. {st.get('blocker') or ''}")
    button = tk.Button(root, text="Update now", state="normal" if st.get("can_update") else "disabled")
    button.pack(pady=6)

    def start():
        if started["v"]:
            return
        started["v"] = True
        button.configure(state="disabled")
        try:
            r = api.update_start(auto_apply)
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "message": f"The update could not start: {e}"}
        add(_result_text(r))
        if isinstance(r, dict) and r.get("relaunched"):
            root.after(500, root.destroy)
        elif _should_allow_retry(r):
            started["v"] = False
            button.configure(state="normal")

    button.configure(command=start)
    root.after(100, poll)
    if auto_apply and st.get("can_update"):
        root.after(300, start)
    root.mainloop()
    return 0


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.selftest:
        return selftest()
    folder = base_folder()
    if not webview2_installed():
        return _fallback_update(folder, args.apply)
    try:
        import webview
        from hub_manager.api import Api
        holder: dict = {}
        started = {"v": False}

        def emit(event: dict) -> None:
            try:
                w = holder.get("w")
                if w is not None:
                    w.evaluate_js(f"window.onManagerEvent({json.dumps(event)})")
            except Exception:  # noqa: BLE001  (a closed window must not kill the update thread)
                pass

        api = Api(folder, emit)
        start = "update" if args.apply else (args.screen or "update")
        window = webview.create_window("Chicago BiFold Access Hub Manager", str(ui_folder() / "index.html"), js_api=api, width=1040, height=720, min_size=(860, 600))
        holder["w"] = window
        api._window_closer = window.destroy

        def on_loaded():
            window.evaluate_js(f"window.startScreen({json.dumps(start)})")
            if args.apply and is_admin() and not started["v"]:
                started["v"] = True
                try:
                    r = api.update_start(apply_path=args.apply)
                except Exception:  # noqa: BLE001
                    r = None
                if _should_allow_retry(r):
                    started["v"] = False

        window.events.loaded += on_loaded
        webview.start(gui="edgechromium")
    except Exception:  # noqa: BLE001
        return _fallback_update(folder, args.apply)
    return 0
