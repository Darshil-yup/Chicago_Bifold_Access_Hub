# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for the Chicago BiFold Access Hub.

Produces one directory-form bundle at `dist/access-hub/`, containing
`access-hub.exe` and all its dependencies. Directory form (not one-file) is
deliberate:

  * cold start under a Windows service is significantly faster: one-file
    unpacks the whole embedded archive to %TEMP% on every launch, which is
    both slow and leaves stale directories behind on a crash.
  * signing individual DLLs is simpler if the customer's IT ever asks for a
    signed binary.
  * troubleshooting a missing template or broken import is one folder listing
    away.

The Inno Setup script copies the whole `dist/access-hub/` folder into
`C:\\Program Files\\Chicago BiFold Hub\\`.
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

# Repo layout: deploy/installer/hub.spec -> up two levels to the repo root.
ROOT = Path(SPECPATH).resolve().parent.parent
ACCESS_HUB = ROOT / "access-hub"
TIMESHEET = ROOT / "Timesheet"

# ── data files ────────────────────────────────────────────────────────────
# Each entry is (source, target). Target is the path inside the built bundle
# where PyInstaller will drop the file. The launcher's `_bundle_root()` picks
# these up as sys.path additions and the FastAPI app finds them by relative
# path from access-hub/main.py.
datas = [
    (str(ACCESS_HUB / "templates"),          "access-hub/templates"),
    (str(ACCESS_HUB / "static"),             "access-hub/static"),
    (str(ACCESS_HUB / "service_item_aliases.json"), "access-hub"),
    (str(ACCESS_HUB / "access_schema.json"), "access-hub"),
    (str(TIMESHEET / "templates"),           "Timesheet/templates"),
    # Seed roster: the timesheet employees/jobs/PINs come from a one-time
    # workbook import, whose result is this DB. Bundling it lets the launcher
    # seed a fresh install so the timesheet is populated out of the box (the
    # launcher only seeds when the customer's timesheet.db is missing/empty).
    (str(TIMESHEET / "timesheet.db"),        "Timesheet"),
]

# uvicorn and starlette have several optional sub-modules resolved via string
# names that PyInstaller does not see through static analysis.
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.lifespan.on",
    "email.mime.text",
    "pyodbc",
]
hiddenimports += collect_submodules("access-hub")  # gathers every top-level
                                                    # module inside access-hub/
hiddenimports += collect_submodules("Timesheet")

# Anthropic segno bundles its font glyphs; collect_all picks up their datas
# alongside code.
extra_datas, extra_binaries, extra_hidden = collect_all("segno")
datas += extra_datas
binaries = list(extra_binaries)
hiddenimports += extra_hidden

# ── analysis ──────────────────────────────────────────────────────────────
block_cipher = None

launcher_a = Analysis(
    [str(ROOT / "deploy" / "installer" / "launcher.py")],
    pathex=[str(ACCESS_HUB), str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],  # launcher itself does not import tk; wizard has its own exe
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

wizard_a = Analysis(
    [str(ROOT / "deploy" / "installer" / "first_run.py")],
    pathex=[str(ROOT / "deploy" / "installer")],
    binaries=[],
    datas=[],
    hiddenimports=["pyodbc"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

updater_a = Analysis(
    [str(ROOT / "deploy" / "installer" / "hub_update" / "__main__.py")],
    pathex=[str(ROOT / "deploy" / "installer")],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

MERGE(
    (launcher_a, "launcher", "access-hub"),
    (wizard_a,   "first_run", "hub-first-run"),
    (updater_a,  "hub_update", "hub-update"),
)

# ── launcher exe (the service target) ─────────────────────────────────────
launcher_pyz = PYZ(launcher_a.pure, launcher_a.zipped_data, cipher=block_cipher)
launcher_exe = EXE(
    launcher_pyz,
    launcher_a.scripts,
    [],
    exclude_binaries=True,
    name="access-hub",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,           # UPX trips virus scanners; the customer's IT will thank us
    console=True,        # keep a console window when run interactively -- helps first-boot diagnosis
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

# ── wizard exe (a windowed app, no console) ──────────────────────────────
wizard_pyz = PYZ(wizard_a.pure, wizard_a.zipped_data, cipher=block_cipher)
wizard_exe = EXE(
    wizard_pyz,
    wizard_a.scripts,
    [],
    exclude_binaries=True,
    name="hub-first-run",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,       # no black terminal flash on double-click
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

updater_pyz = PYZ(updater_a.pure, updater_a.zipped_data, cipher=block_cipher)
updater_exe = EXE(
    updater_pyz, updater_a.scripts, [], exclude_binaries=True,
    name="hub-update", debug=False, bootloader_ignore_signals=False,
    strip=False, upx=False, console=True, disable_windowed_traceback=False,
    argv_emulation=False, target_arch=None, codesign_identity=None,
    entitlements_file=None, icon=None,
)

coll = COLLECT(
    launcher_exe,
    launcher_a.binaries,
    launcher_a.zipfiles,
    launcher_a.datas,
    wizard_exe,
    wizard_a.binaries,
    wizard_a.zipfiles,
    wizard_a.datas,
    updater_exe,
    updater_a.binaries,
    updater_a.zipfiles,
    updater_a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="access-hub",
)
