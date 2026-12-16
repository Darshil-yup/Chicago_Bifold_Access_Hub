# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for AccessHub-Manager.exe: one file, windowed, not elevated (asInvoker)."""
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent.parent
MGR = ROOT / "deploy" / "manager"
ICON = ROOT / "deploy" / "installer" / "assets" / "hub.ico"
if not ICON.exists():
    raise SystemExit(f"manager.spec: icon missing: {ICON}")

a = Analysis(
    [str(MGR / "run_manager.py")],
    pathex=[str(MGR), str(ROOT / "deploy" / "installer"), str(ROOT / "deploy" / "database-changes"), str(ROOT / "access-hub"), str(ROOT / "access-hub" / "tools"), str(ROOT)],
    datas=[(str(MGR / "hub_manager" / "ui"), "hub_manager/ui")],
    hiddenimports=["pyodbc", "webview", "webview.platforms.edgechromium", "hub_update.orchestrator", "hub_update.service", "hub_update.paths", "hub_update.version",
                   "merge_databases", "merge_history", "upgrade_database", "timeoff_seed_data", "add_invoice_tables_to_access", "invoice_defaults", "sync_writer", "resolvers", "config", "Timesheet.weeks", "Timesheet.import_workbook", "openpyxl", "tkinter"],
    excludes=[],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="AccessHub-Manager", console=False, onefile=True, uac_admin=False,
          icon=str(ICON))
