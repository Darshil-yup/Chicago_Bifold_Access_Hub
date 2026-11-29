"""
Retention for `pending_transactions`.

The queue table is durable by design — nothing is ever deleted by the sync
path, and `discard` is soft (the row stays, flagged, so the ops console can
still show what was thrown away). That is the right default, but it means the
table only ever grows: on the dev box it reached 3,069 rows (3,021 synced +
48 discarded) inside three weeks, and every one of them is re-read by the
dashboard's counts-by-status query on a 4-second poll.

This module prunes rows that are finished with, and nothing else.

Safety rules, in order of importance:

  1. `pending` and `needs_review` rows are NEVER deleted, at any age, by any
     flag. They represent work that has not reached Access yet — pending is
     un-synced, needs_review is un-synced AND waiting on a human. Deleting
     either loses a real transaction. The SQL filters on an explicit status
     allow-list rather than "not pending" so a future status added to
     QUEUE_STATUSES cannot silently become purgeable.
  2. Dry run is the default. `purge()` reports what it would delete and
     changes nothing unless `apply=True`.
  3. Age is measured from when the row finished (`synced_at`), falling back to
     `created_at` for rows that predate that column or were discarded without
     ever syncing.

CLI:

    python queue_maintenance.py                 # dry run, default retention
    python queue_maintenance.py --apply
    python queue_maintenance.py --synced-days 30 --discarded-days 7 --apply
    python queue_maintenance.py --apply --vacuum
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone

from database import get_db_connection, init_db

# Statuses this module is allowed to delete. Deliberately an allow-list.
PURGEABLE = ("synced", "discarded")

# Statuses that must survive regardless of age — asserted in tests.
PROTECTED = ("pending", "needs_review", "draft")

DEFAULT_SYNCED_DAYS = 90
DEFAULT_DISCARDED_DAYS = 30


def _parse_ts(raw) -> datetime | None:
    """
    Rows carry mixed timestamp shapes: isoformat with an offset from the API
    path ('2026-08-21T15:13:44.087339+00:00') and SQLite's datetime('now')
    from older/test inserts ('2026-08-21 15:13:44'). Normalise both to aware
    UTC; anything unparseable returns None and is treated as "too new to
    touch" by the caller.
    """
    if not raw:
        return None
    text = str(raw).strip()
    try:
        dt = datetime.fromisoformat(text.replace(" ", "T"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def purge(
    synced_days: int = DEFAULT_SYNCED_DAYS,
    discarded_days: int = DEFAULT_DISCARDED_DAYS,
    apply: bool = False,
    vacuum: bool = False,
    now: datetime | None = None,
) -> dict:
    """
    Delete finished queue rows older than the given retention windows.

    Returns a report dict:
        {"synced": n, "discarded": n, "total": n, "applied": bool,
         "kept": {status: count, ...}}
    where the counts are the rows deleted (or, on a dry run, the rows that
    *would* be deleted).
    """
    init_db()
    now = now or datetime.now(timezone.utc)
    cutoffs = {
        "synced": now - timedelta(days=synced_days),
        "discarded": now - timedelta(days=discarded_days),
    }

    conn = get_db_connection()
    try:
        placeholders = ",".join("?" for _ in PURGEABLE)
        rows = conn.execute(
            f"SELECT id, status, synced_at, created_at FROM pending_transactions "
            f"WHERE status IN ({placeholders})",
            PURGEABLE,
        ).fetchall()

        doomed: list[int] = []
        per_status = {s: 0 for s in PURGEABLE}
        for row in rows:
            finished = _parse_ts(row["synced_at"]) or _parse_ts(row["created_at"])
            if finished is None:
                continue  # unparseable timestamp -> leave it alone
            if finished < cutoffs[row["status"]]:
                doomed.append(row["id"])
                per_status[row["status"]] += 1

        if apply and doomed:
            with conn:
                # chunk so a large backlog cannot blow SQLITE_MAX_VARIABLE_NUMBER
                for i in range(0, len(doomed), 500):
                    chunk = doomed[i:i + 500]
                    conn.execute(
                        f"DELETE FROM pending_transactions "
                        f"WHERE id IN ({','.join('?' for _ in chunk)})",
                        chunk,
                    )
            if vacuum:
                conn.execute("VACUUM")

        kept = {
            r["status"]: r["n"]
            for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM pending_transactions GROUP BY status"
            )
        }
    finally:
        conn.close()

    return {
        "synced": per_status["synced"],
        "discarded": per_status["discarded"],
        "total": len(doomed),
        "applied": bool(apply),
        "kept": kept,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--synced-days", type=int, default=DEFAULT_SYNCED_DAYS,
                    help=f"delete synced rows older than N days (default {DEFAULT_SYNCED_DAYS})")
    ap.add_argument("--discarded-days", type=int, default=DEFAULT_DISCARDED_DAYS,
                    help=f"delete discarded rows older than N days (default {DEFAULT_DISCARDED_DAYS})")
    ap.add_argument("--apply", action="store_true", help="actually delete (default is a dry run)")
    ap.add_argument("--vacuum", action="store_true", help="VACUUM afterwards to reclaim file size")
    args = ap.parse_args(argv)

    report = purge(
        synced_days=args.synced_days,
        discarded_days=args.discarded_days,
        apply=args.apply,
        vacuum=args.vacuum,
    )

    verb = "Deleted" if report["applied"] else "Would delete"
    print(f"{verb} {report['total']} row(s): "
          f"{report['synced']} synced (>{args.synced_days}d), "
          f"{report['discarded']} discarded (>{args.discarded_days}d)")
    print("Remaining by status: " + (
        ", ".join(f"{k}={v}" for k, v in sorted(report["kept"].items())) or "(empty)"))
    if not report["applied"]:
        # ASCII only: the Hub PC's console is cp437/cp1252, not UTF-8.
        print("\nDry run - nothing was changed. Re-run with --apply to delete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
