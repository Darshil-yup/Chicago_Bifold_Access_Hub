"""
Compare timesheet.db with MS Access for timesheet hours and clock punches.

    python tools/reconcile_timesheets.py                       # since the Access cutover
    python tools/reconcile_timesheets.py --since 2026-09-01
    python tools/reconcile_timesheets.py --employee Chris --json

Read-only on both sides. Exit code 0 = they agree, 1 = differences found,
2 = could not run (Access unreachable).
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import timesheet_reconcile as rec  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since"); ap.add_argument("--until"); ap.add_argument("--employee")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        report = rec.reconcile(
            date.fromisoformat(a.since) if a.since else None,
            date.fromisoformat(a.until) if a.until else None,
            a.employee,
        )
    except Exception as e:  # noqa: BLE001
        print(f"Could not compare: {e}")
        return 2
    print(json.dumps(report, indent=2, default=str) if a.json else rec.format_report(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
