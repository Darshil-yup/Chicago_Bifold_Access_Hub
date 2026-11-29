from __future__ import annotations
import argparse
import ctypes
import sys
from pathlib import Path

from hub_update.orchestrator import apply_module
from hub_update.paths import InstallLayout


def _showbox(kind: str, title: str, msg: str) -> None:
    if sys.platform != "win32":
        print(f"[{kind.upper()}] {title}: {msg}", file=sys.stderr); return
    flags = {"info": 0x40, "warn": 0x30, "error": 0x10}.get(kind, 0)
    ctypes.windll.user32.MessageBoxW(None, msg, title, flags | 0x0)


def main(argv: list[str] | None = None, layout: InstallLayout | None = None, notify=None) -> int:
    notify = notify or _showbox
    ap = argparse.ArgumentParser(prog="hub-update", description="Apply a Chicago BiFold Hub update module (.hubpkg).")
    ap.add_argument("package", help="Path to the .hubpkg update module.")
    ap.add_argument("--install-root", help="Override the install directory (testing).")
    ap.add_argument("--data-root", help="Override the ProgramData directory (testing).")
    args = ap.parse_args(argv)

    if layout is None:
        if args.install_root and args.data_root:
            layout = InstallLayout(Path(args.install_root), Path(args.data_root))
        else:
            layout = InstallLayout.default()

    res = apply_module(Path(args.package), layout)
    kind = "info" if res.ok else ("warn" if res.rolled_back else "error")
    notify(kind, "Chicago BiFold Hub Update", res.message)
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
