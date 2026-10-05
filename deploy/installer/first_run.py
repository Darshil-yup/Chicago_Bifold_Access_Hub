"""
First-time setup GUI for the installed Access Hub.

A tkinter wizard, because it ships with every Python and needs no extra
runtime for the customer. What it collects:

  1. Path to `DBMS_be.accdb` — file picker with a live "is this reachable?"
     check. A Windows service cannot see a mapped drive letter (Z:), so a
     drive-letter path is auto-rewritten to its UNC (\\server\share\...) form,
     and the customer can paste a UNC directly if the drive is not visible to
     the elevated installer.
  2. A dashboard admin password — mandatory. Empty means the console is
     unprotected, so the launcher refuses to start without one.
  3. A network-share login (optional) — only relevant when the database is on
     a UNC path. A service running as LocalSystem reaches the network as the
     *computer* account, which most file servers do not grant; entering a
     Windows account that can read/write the share makes the service run as
     that account instead. Left blank, the service stays LocalSystem (correct
     when the share grants the computer account, or the DB is on a local disk).
  4. A confirmation that the Microsoft Access ODBC driver is installed —
     detected via `pyodbc.drivers()`.

Output: `hub.env` in the passed data directory, KEY=VALUE style, and — when a
network-share login is given — an `nssm set <service> ObjectName` call so the
Windows service runs as that account. Return code 0 means setup completed;
1 means the user cancelled.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


# The MS Access ODBC driver name pattern. Both the 32-bit and 64-bit engines
# register under names like "Microsoft Access Driver (*.mdb, *.accdb)".
_ACCESS_DRIVER_RE = re.compile(r"microsoft access driver.*accdb", re.IGNORECASE)
_ODBC_DOWNLOAD_URL = "https://www.microsoft.com/en-us/download/details.aspx?id=54920"

# The Windows service name the installer registers (AccessHub.iss HubServiceName).
_SERVICE_NAME = "ChicagoAccessHub"


def _access_driver_installed() -> bool:
    """
    True when a 64-bit MS Access ODBC driver is registered with the current
    process. pyodbc is bundled with the exe, so on a customer's machine this
    only returns False when the *driver itself* is missing, not the wheel.
    """
    try:
        import pyodbc
    except Exception:
        return False
    return any(_ACCESS_DRIVER_RE.search(d) for d in pyodbc.drivers())


def _mapped_drive_to_unc(path: str) -> str | None:
    """
    If `path` starts with a mapped network drive letter (e.g. Z:\\Database\\x),
    return its UNC form (\\\\server\\share\\Database\\x). Returns None when the
    path is not a drive-letter path, the drive is not a network mapping, or the
    mapping is not visible to this process (an elevated process does not see
    drives the interactive user mapped, unless EnableLinkedConnections is set).
    """
    if os.name != "nt":
        return None
    if len(path) < 2 or path[1] != ":":
        return None
    drive = path[:2]  # "Z:"
    try:
        import ctypes
        from ctypes import wintypes

        mpr = ctypes.WinDLL("mpr")
        # Explicit prototype: without argtypes, ctypes marshals the Python str
        # wrong for the wide (W) API and the call fails / returns nothing.
        mpr.WNetGetConnectionW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        mpr.WNetGetConnectionW.restype = wintypes.DWORD

        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        rc = mpr.WNetGetConnectionW(drive, buf, ctypes.byref(size))
        if rc == 234:  # ERROR_MORE_DATA — retry with the size it asked for
            buf = ctypes.create_unicode_buffer(size.value)
            rc = mpr.WNetGetConnectionW(drive, buf, ctypes.byref(size))
        if rc == 0 and buf.value:  # NO_ERROR
            return buf.value.rstrip("\\") + path[2:]
    except Exception:
        return None
    return None


def _drive_type(path: str) -> int:
    """
    GetDriveType of the drive `path` sits on. Win32 codes: 2 removable,
    3 DRIVE_FIXED (local disk), 4 DRIVE_REMOTE (network mapping); 0/1 when it
    cannot be determined / the drive is not present in this session. Used to
    tell a genuine network drive (which a service cannot see, and which needs a
    UNC + service account) from a plain local disk that happens to be lettered
    D:..Z:.
    """
    if os.name != "nt" or len(path) < 2 or path[1] != ":":
        return 0
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetDriveTypeW(path[:2] + "\\"))
    except Exception:
        return 0


def _lan_ip() -> str:
    """
    The Hub PC's LAN IPv4 that worker phones should hit — the address of the
    interface used for the default route. Opening a UDP socket to a public IP
    (no packets are actually sent) makes the OS pick that interface, so this
    ignores VirtualBox/host-only adapters (e.g. 192.168.56.x) and returns the
    real Wi-Fi/Ethernet address. Empty string if it cannot be determined.
    """
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return ""
    finally:
        s.close()


def _write_env(path: Path, values: dict[str, str]) -> None:
    """
    Write hub.env in KEY=VALUE lines. Values are quoted with double quotes so
    a Windows path with a space round-trips through the launcher's loader.
    """
    lines = ["# Chicago BiFold Access Hub — configuration",
             "# Written by the first-run wizard. Re-run 'Access Hub Setup'",
             "# from the Start menu to change any of these.",
             ""]
    for k, v in values.items():
        v_esc = v.replace('"', '\\"')
        lines.append(f'{k}="{v_esc}"')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class _Wizard:
    """
    Two-panel tkinter dialog. The first panel is the actual form; the second
    is a driver-missing screen with the download link.
    """

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.exit_code = 1  # cancelled unless we make it to _save()

        self.root = tk.Tk()
        self.root.title("Chicago BiFold Access Hub — First-time setup")
        self.root.minsize(580, 470)
        self.root.protocol("WM_DELETE_WINDOW", self._on_cancel)

        style = ttk.Style(self.root)
        try:
            style.theme_use("vista" if os.name == "nt" else style.theme_use())
        except tk.TclError:
            pass

        self._body = ttk.Frame(self.root, padding=(24, 20, 24, 20))
        self._body.pack(fill="both", expand=True)
        self._render()

    # ── panels ───────────────────────────────────────────────────────────

    def _render(self) -> None:
        for child in self._body.winfo_children():
            child.destroy()

        if not _access_driver_installed():
            self._render_driver_missing()
        else:
            self._render_form()

    def _render_driver_missing(self) -> None:
        ttk.Label(self._body,
                  text="Missing prerequisite",
                  font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(self._body,
                  text=("The Microsoft Access Database Engine 2016 (64-bit) is not "
                        "installed on this PC.\n\nThe Hub cannot open .accdb files "
                        "without it. Install it, then click Recheck below."),
                  wraplength=500,
                  justify="left",
                  font=("Segoe UI", 10)).pack(anchor="w", pady=(10, 14))

        link = ttk.Label(self._body,
                         text=_ODBC_DOWNLOAD_URL,
                         foreground="#004485",
                         cursor="hand2",
                         font=("Segoe UI", 10, "underline"))
        link.pack(anchor="w")
        link.bind("<Button-1>", lambda _e: self._open_url(_ODBC_DOWNLOAD_URL))

        footer = ttk.Frame(self._body)
        footer.pack(side="bottom", fill="x", pady=(20, 0))
        ttk.Button(footer, text="Cancel", command=self._on_cancel).pack(side="right")
        ttk.Button(footer, text="Recheck",
                   command=self._render).pack(side="right", padx=(0, 8))

    def _render_form(self) -> None:
        ttk.Label(self._body,
                  text="Chicago BiFold Access Hub",
                  font=("Segoe UI", 15, "bold")).pack(anchor="w")
        ttk.Label(self._body,
                  text="Point the Hub at your Access database and set an "
                       "administrator password for the operations console.",
                  font=("Segoe UI", 10),
                  foreground="#5a6b84",
                  wraplength=520,
                  justify="left").pack(anchor="w", pady=(4, 16))

        # ── DB path row ────────────────────────────────────────────────
        ttk.Label(self._body, text="Access database (.accdb)",
                  font=("Segoe UI", 9, "bold")).pack(anchor="w")
        db_row = ttk.Frame(self._body)
        db_row.pack(fill="x", pady=(4, 2))
        self.db_var = tk.StringVar(value=self._detect_default_db_path())
        ttk.Entry(db_row, textvariable=self.db_var, width=48).pack(
            side="left", fill="x", expand=True)
        ttk.Button(db_row, text="Browse…", command=self._pick_db).pack(side="left", padx=(6, 0))

        self.db_hint = ttk.Label(self._body, text="", foreground="#5a6b84",
                                 font=("Segoe UI", 9), wraplength=520, justify="left")
        self.db_hint.pack(anchor="w", pady=(0, 12))
        self.db_var.trace_add("write", lambda *_a: self._refresh_db_hint())
        self._refresh_db_hint()

        # ── password rows ──────────────────────────────────────────────
        ttk.Label(self._body, text="Dashboard admin password",
                  font=("Segoe UI", 9, "bold")).pack(anchor="w")
        self.pw_var = tk.StringVar()
        ttk.Entry(self._body, textvariable=self.pw_var, show="•",
                  width=48).pack(anchor="w", fill="x", pady=(4, 2))

        ttk.Label(self._body, text="Confirm password",
                  font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(8, 0))
        self.pw2_var = tk.StringVar()
        ttk.Entry(self._body, textvariable=self.pw2_var, show="•",
                  width=48).pack(anchor="w", fill="x", pady=(4, 2))

        # ── network-share login (optional) ─────────────────────────────
        ttk.Separator(self._body, orient="horizontal").pack(fill="x", pady=(14, 10))
        ttk.Label(self._body, text="Network share login (only if the database is on a share)",
                  font=("Segoe UI", 9, "bold")).pack(anchor="w")
        ttk.Label(self._body,
                  text=("If the database is on a network share, the Hub service must "
                        "run as a Windows account that can reach it — e.g. "
                        "DOMAIN\\\\hubservice or .\\\\hubuser. Leave blank to run as this "
                        "computer (correct for a local database, or a share open to "
                        "the computer account)."),
                  wraplength=520, justify="left",
                  foreground="#5a6b84", font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 6))
        acct_row = ttk.Frame(self._body)
        acct_row.pack(fill="x")
        ttk.Label(acct_row, text="Account", width=9).pack(side="left")
        self.acct_var = tk.StringVar()
        ttk.Entry(acct_row, textvariable=self.acct_var, width=28).pack(
            side="left", fill="x", expand=True)
        pass_row = ttk.Frame(self._body)
        pass_row.pack(fill="x", pady=(4, 0))
        ttk.Label(pass_row, text="Password", width=9).pack(side="left")
        self.acct_pw_var = tk.StringVar()
        ttk.Entry(pass_row, textvariable=self.acct_pw_var, show="•", width=28).pack(
            side="left", fill="x", expand=True)

        # ── worker app address (for the onboarding QR / phones) ────────
        ttk.Separator(self._body, orient="horizontal").pack(fill="x", pady=(14, 10))
        ttk.Label(self._body, text="Worker app address (what phones and the QR code open)",
                  font=("Segoe UI", 9, "bold")).pack(anchor="w")
        ip = _lan_ip()
        self.app_url_var = tk.StringVar(
            value=(f"http://{ip}:8000" if ip else "http://localhost:8000"))
        ttk.Entry(self._body, textvariable=self.app_url_var, width=48).pack(
            anchor="w", fill="x", pady=(4, 2))
        ttk.Label(self._body,
                  text=("Auto-detected from this PC's network. Workers scan the "
                        "dashboard QR or type this address. Change it only if you "
                        "reserved a fixed IP or hostname for the Hub PC."),
                  wraplength=520, justify="left",
                  foreground="#5a6b84", font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))

        # ── footer ─────────────────────────────────────────────────────
        footer = ttk.Frame(self._body)
        footer.pack(side="bottom", fill="x", pady=(20, 0))
        ttk.Button(footer, text="Cancel", command=self._on_cancel).pack(side="right")
        self.save_btn = ttk.Button(footer, text="Save and continue",
                                   command=self._on_save)
        self.save_btn.pack(side="right", padx=(0, 8))

    # ── helpers ──────────────────────────────────────────────────────────

    def _open_url(self, url: str) -> None:
        try:
            if os.name == "nt":
                os.startfile(url)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", url])
        except Exception:
            messagebox.showinfo("Access Hub", f"Open this URL in a browser:\n\n{url}")

    def _detect_default_db_path(self) -> str:
        for guess in (r"Z:\Database\DBMS_be.accdb",
                      r"C:\CBF\DBMS_be.accdb",
                      r"C:\ProgramData\Chicago BiFold Hub\DBMS_be.accdb"):
            if Path(guess).exists():
                return guess
        return ""

    def _pick_db(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Select the Access database",
            filetypes=[("Access database", "*.accdb"), ("All files", "*.*")],
        )
        if chosen:
            self.db_var.set(chosen)

    @staticmethod
    def _is_drive_letter(path: str) -> bool:
        return (len(path) >= 2 and path[1] == ":"
                and path[0].upper() in "DEFGHIJKLMNOPQRSTUVWXYZ")

    def _refresh_db_hint(self) -> None:
        path = self.db_var.get().strip()
        if not path:
            self.db_hint.config(text="Choose the .accdb file the Hub should read and write.",
                                foreground="#5a6b84")
            return
        if path.startswith("\\\\"):
            self.db_hint.config(
                text="Network (UNC) path — good. A service can reach this if the "
                     "account below has rights to the share.",
                foreground="#046C4E")
            return
        if self._is_drive_letter(path):
            dt = _drive_type(path)
            if dt == 4:  # DRIVE_REMOTE
                unc = _mapped_drive_to_unc(path)
                if unc:
                    self.db_hint.config(
                        text=f"Network drive — will be saved as its UNC path:\n{unc}",
                        foreground="#B54708")
                else:
                    self.db_hint.config(
                        text="Network drive. A service cannot use the drive letter; on "
                             "save you'll be asked for the \\\\server\\share\\... path.",
                        foreground="#B54708")
                return
            if dt == 3:  # DRIVE_FIXED — local disk
                if Path(path).exists():
                    self.db_hint.config(text="Local disk — reachable.", foreground="#046C4E")
                else:
                    self.db_hint.config(text="Local disk, but the file was not found. "
                                             "Check the path or click Browse.",
                                        foreground="#B42318")
                return
            # Drive not present in this session (often a network mapping the
            # elevated installer cannot see).
            self.db_hint.config(
                text="Drive not visible here. If it is a network share you'll be "
                     "asked for the \\\\server\\share\\... path on save.",
                foreground="#B54708")
            return
        if not Path(path).exists():
            self.db_hint.config(text="File not found. Check the path or click Browse.",
                                foreground="#B42318")
            return
        self.db_hint.config(text="Local path — reachable.", foreground="#046C4E")

    def _resolve_db_path(self, db_path: str) -> str | None:
        """
        Return the path to store for ACCESS_DB_PATH: UNC for a network share,
        as-is for a local disk / UNC, or None if the user cancels the UNC
        prompt. A drive letter is ONLY treated as a network share when the OS
        says so (DRIVE_REMOTE) — a local disk lettered D:..Z: is stored as-is.
        """
        if db_path.startswith("\\\\") or not self._is_drive_letter(db_path):
            return db_path  # UNC or local C:\ — store as-is
        dt = _drive_type(db_path)
        if dt == 3:  # DRIVE_FIXED — a local disk, even if lettered D:..Z:
            return db_path
        if dt == 4:  # DRIVE_REMOTE — a network mapping; store its UNC
            unc = _mapped_drive_to_unc(db_path)
            if unc:
                return unc
            return self._prompt_unc(db_path)
        # Drive not present in this (possibly elevated) session. If the path is
        # reachable here, treat it as local; otherwise it is very likely a
        # network mapping the service will not see — ask for the UNC.
        if Path(db_path).exists():
            return db_path
        return self._prompt_unc(db_path)

    def _prompt_unc(self, db_path: str) -> str | None:
        """Ask for a \\\\server\\share\\... path; return it or None."""
        prompt = tk.Toplevel(self.root)
        prompt.title("Network path needed")
        prompt.transient(self.root)
        prompt.grab_set()
        ttk.Label(prompt, padding=16, wraplength=440, justify="left",
                  text=(f"{db_path[:2]} is a mapped drive, which a Windows service "
                        "cannot use. Enter the full network path to the database, "
                        "e.g. \\\\server\\Database\\DBMS_be.accdb")).pack(anchor="w")
        var = tk.StringVar(value="")
        ttk.Entry(prompt, textvariable=var, width=52).pack(fill="x", padx=16)
        result: dict[str, str | None] = {"val": None}

        def _ok() -> None:
            result["val"] = var.get().strip()
            prompt.destroy()

        def _cancel() -> None:
            result["val"] = None
            prompt.destroy()

        btns = ttk.Frame(prompt, padding=(16, 12))
        btns.pack(fill="x")
        ttk.Button(btns, text="Cancel", command=_cancel).pack(side="right")
        ttk.Button(btns, text="OK", command=_ok).pack(side="right", padx=(0, 8))
        self.root.wait_window(prompt)
        val = (result["val"] or "").strip()
        # Must be a real \\server\share\... path, never a bare "\\".
        if not val.startswith("\\\\") or val.strip("\\").strip() == "":
            if val:  # user typed something unusable (e.g. left the "\\" default)
                messagebox.showerror(
                    "Access Hub",
                    "Enter the full network path, e.g. "
                    "\\\\server\\Database\\DBMS_be.accdb")
            return None
        return val

    def _set_service_account(self, user: str, password: str) -> tuple[bool, str]:
        """Run `nssm set <service> ObjectName user password` (frozen exe only)."""
        nssm = Path(sys.executable).parent / "nssm.exe"
        if not nssm.exists():
            return False, f"nssm.exe not found next to the app ({nssm})."
        try:
            r = subprocess.run(
                [str(nssm), "set", _SERVICE_NAME, "ObjectName", user, password],
                capture_output=True, text=True, timeout=30,
            )
        except Exception as e:  # pragma: no cover - environment dependent
            return False, str(e)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout or f"nssm exit {r.returncode}").strip()
        return True, ""

    def _offer_db_upgrade(self, db_path: str) -> None:
        """
        If the chosen database predates the Hub's schema (PIN columns, fractional
        timesheet hours, ...), offer the one-time upgrade right here so the
        customer never has to find and run a separate tool. The upgrade makes its
        own backup first and restores it automatically on any failure. Never
        fatal: any problem leaves setup finished and points at the Start-menu
        shortcut instead.
        """
        exe = Path(sys.executable).parent / "hub-db-upgrade.exe"
        if not exe.exists():
            return  # dev run / older bundle
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        # Timesheet workers must point at Employee rows in THIS database. The
        # upgrade tool re-links any that point elsewhere (a customer's job site,
        # say) -- but only if it can see the timesheet roster, which on a fresh
        # install is seeded by the Hub's first start, i.e. after this wizard. So
        # lay the bundled roster down now (never over an existing one).
        ts_db = self.data_dir / "timesheet.db"
        if not ts_db.exists():
            seed = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "Timesheet" / "timesheet.db"
            try:
                if seed.exists():
                    self.data_dir.mkdir(parents=True, exist_ok=True)
                    import shutil
                    shutil.copyfile(seed, ts_db)
            except OSError:
                pass
        ts_args = ["--timesheet-db", str(ts_db)] if ts_db.exists() else []

        def _run(args: list[str]) -> tuple[int, str]:
            proc = subprocess.Popen([str(exe), *args], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True,
                                    creationflags=no_window)
            out_parts: list[str] = []
            import threading
            t = threading.Thread(target=lambda: out_parts.append(proc.communicate()[0] or ""))
            t.start()
            while t.is_alive():
                self.root.update()
                t.join(0.1)
            return proc.returncode, "".join(out_parts)

        self.root.config(cursor="watch")
        try:
            code, out = _run(["--db", db_path, *ts_args])
        except OSError:
            return
        finally:
            self.root.config(cursor="")

        if code == 0:
            return  # already up to date
        if code != 3:
            tail = "\n".join(out.strip().splitlines()[-4:])
            messagebox.showinfo(
                "Access Hub",
                "Setup could not check the database for the Hub upgrade right now "
                "(it may be open on another PC).\n\n"
                f"{tail}\n\n"
                "The Hub will still install. Close Access on every PC, then run "
                "\"Upgrade Access database\" from the Start menu.")
            return

        if not messagebox.askyesno(
            "Access Hub",
            "This database needs a one-time upgrade for the Hub (PIN storage, "
            "fractional timesheet hours, a clean timesheet list).\n\n"
            "- A backup copy is made first, next to the database.\n"
            "- If anything fails, it is restored automatically.\n"
            "- No existing data is removed.\n\n"
            "Close Access on every PC, then choose Yes to upgrade now.\n"
            "(Choose No to do it later from the Start menu.)"):
            return

        self.root.config(cursor="watch")
        try:
            code, out = _run(["--db", db_path, "--apply", "--yes", *ts_args])
        except OSError as e:
            messagebox.showerror("Access Hub", f"Could not start the upgrade: {e}")
            return
        finally:
            self.root.config(cursor="")
        if code == 0:
            messagebox.showinfo("Access Hub", "The database was upgraded successfully.")
        else:
            tail = "\n".join(out.strip().splitlines()[-6:])
            messagebox.showwarning(
                "Access Hub",
                "The upgrade did not complete. Your database was left unchanged "
                "(restored from the backup).\n\n"
                f"{tail}\n\n"
                "The Hub will still install. Run \"Upgrade Access database\" from "
                "the Start menu once Access is closed on every PC.")

    def _on_save(self) -> None:
        db_path = self.db_var.get().strip()
        pw = self.pw_var.get()
        pw2 = self.pw2_var.get()
        acct = self.acct_var.get().strip()
        acct_pw = self.acct_pw_var.get()

        if not db_path:
            messagebox.showerror("Access Hub", "Choose the Access database file.")
            return
        stored_db = self._resolve_db_path(db_path)
        if stored_db is None:
            return  # user cancelled the UNC prompt
        if len(pw) < 6:
            messagebox.showerror("Access Hub",
                                 "The dashboard password must be at least 6 characters.")
            return
        if pw != pw2:
            messagebox.showerror("Access Hub", "The password entries do not match.")
            return
        if acct and not acct_pw:
            messagebox.showerror("Access Hub",
                                 f"Enter the password for the network account {acct}.")
            return

        # A network share with no account keeps LocalSystem — warn once, since
        # that only works if the share grants the computer account.
        if stored_db.startswith("\\\\") and not acct:
            if not messagebox.askyesno(
                "Access Hub",
                "The database is on a network share but no share login was given, "
                "so the Hub will run as this computer (LocalSystem).\n\n"
                "That works only if the share grants access to the computer "
                "account. If the dashboard later shows 'Access unreachable', "
                "re-run setup from the Start menu and enter a share login.\n\n"
                "Continue without a share login?",
            ):
                return

        env_values = {
            "ACCESS_DB_PATH": stored_db,
            "DASHBOARD_PASSWORD": pw,
            "AUTO_SYNC_ENABLED": "1",
            "AUTO_SYNC_SECONDS": "15",
            "MIRROR_REFRESH_SECONDS": "60",
            "LOG_LEVEL": "INFO",
        }
        # The address the onboarding QR encodes and phones open. Pinning it
        # avoids the QR inheriting "localhost" (unreachable from a phone) when
        # the admin opens the dashboard on the PC itself.
        app_url = self.app_url_var.get().strip().rstrip("/")
        if app_url and "localhost" not in app_url and "127.0.0.1" not in app_url:
            env_values["PUBLIC_APP_URL"] = app_url

        self.data_dir.mkdir(parents=True, exist_ok=True)
        _write_env(self.data_dir / "hub.env", env_values)

        if acct:
            ok, err = self._set_service_account(acct, acct_pw)
            if not ok:
                messagebox.showerror(
                    "Access Hub",
                    "Saved the settings, but could not set the service account:\n\n"
                    f"{err}\n\nCheck the account format (DOMAIN\\user or .\\user) and "
                    "password, then click Save and continue again.")
                return

        self._offer_db_upgrade(stored_db)

        self.exit_code = 0
        self.root.destroy()

    def _on_cancel(self) -> None:
        if messagebox.askyesno(
            "Access Hub",
            "Cancel first-time setup? The Hub will not start until you run it again.",
        ):
            self.exit_code = 1
            self.root.destroy()

    def show(self) -> int:
        self.root.mainloop()
        return self.exit_code


def run_wizard(data_dir: Path) -> int:
    """Entry point invoked by launcher.py. Returns 0 on save, 1 on cancel."""
    return _Wizard(Path(data_dir)).show()


def _fetch_health(url: str, timeout_s: float) -> dict | None:
    """Poll the Hub's /health until it answers 200, or None on timeout."""
    import json
    import time
    import urllib.request

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=4) as r:
                if getattr(r, "status", 200) == 200:
                    return json.loads(r.read().decode("utf-8"))
        except Exception:
            pass
        time.sleep(1.5)
    return None


def run_verify(health_url: str = "http://localhost:8000/health",
               timeout_s: float = 30.0) -> int:
    """
    Post-install check. Polls the running service's /health (so it reflects the
    SERVICE's real state, including whether it can open the Access database as
    its configured identity) and pops a dialog ONLY when something is wrong. A
    fully healthy install stays silent so the normal "finished" flow is not
    interrupted. Always returns 0 — this is informational, never fatal.
    """
    health = _fetch_health(health_url, timeout_s)

    title, msg, kind = None, None, "info"
    if health is None:
        title = "Hub did not start"
        msg = ("The Hub service was installed but is not responding on port 8000.\n\n"
               "Open Services, restart \"Chicago BiFold Access Hub\", and check\n"
               "%ProgramData%\\Chicago BiFold Access Hub\\logs\\service-stderr.log")
        kind = "error"
    else:
        access = health.get("access") or {}
        if access.get("reachable") is False:
            title = "Hub running, but the database is unreachable"
            msg = ("The Hub started, but it cannot open the Access database.\n\n"
                   "Most common cause on a network share: the service account\n"
                   "cannot reach \\\\server\\share, or the path is a mapped drive.\n\n"
                   "Re-run \"Access Hub Setup\" from the Start menu and enter the\n"
                   "UNC path and a share login the service can use.")
            kind = "warn"

    if title is None:
        return 0  # all healthy — stay silent

    try:
        root = tk.Tk()
        root.title("Chicago BiFold Access Hub — status")
        root.minsize(480, 200)
        frm = ttk.Frame(root, padding=(22, 18))
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=title, font=("Segoe UI", 13, "bold"),
                  foreground=("#B42318" if kind == "error" else "#B54708")).pack(anchor="w")
        ttk.Label(frm, text=msg, font=("Segoe UI", 10), justify="left",
                  wraplength=440).pack(anchor="w", pady=(10, 16))
        ttk.Button(frm, text="OK", command=root.destroy).pack(side="right")
        root.mainloop()
    except Exception:
        _cli = f"[{kind.upper()}] {title}: {msg}"
        print(_cli, file=sys.stderr)
    return 0


if __name__ == "__main__":
    if "--verify" in sys.argv[1:]:
        sys.exit(run_verify())
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd() / "_dev_config"
    sys.exit(run_wizard(target))
