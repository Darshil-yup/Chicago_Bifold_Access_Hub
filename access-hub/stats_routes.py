"""
Home-screen activity counts.

The app has always called GET /api/{type}/today-count, but the Sheets backend
never implemented them -- the frontend wraps the four calls in
Promise.allSettled with a `?? 0` fallback, so the tiles have been showing a
hard zero for every user since launch. Implemented here for real.

Counted from the Hub's own queue rather than from Access:
  - it is what the app submitted today, which is what the tile claims;
  - it is a local SQLite read, so the home screen costs nothing on the .accdb
    and still works while Access is locked or unreachable;
  - a row that has not synced yet is still work the user did today, so
    `pending` and `needs_review` count. Only `discarded` is excluded.

"Today" is the operator's local day, not UTC -- a 7pm CST submission must not
land on tomorrow's tile.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from fastapi import APIRouter, HTTPException, Depends

from database import get_db_connection

import worker_auth

router = APIRouter(prefix="/api", tags=["stats"],
    dependencies=[Depends(worker_auth.current_worker)],
)

# The transaction_type values the queue stores, and the URL segment each is
# reached by. Kept explicit so an unknown type 404s instead of returning 0,
# which would look like "no activity" rather than "you asked for nonsense".
COUNTABLE_TYPES = ("receiving", "inventory", "mto", "requisition")

EXCLUDED_STATUSES = ("discarded",)


def _local_day_bounds(now: datetime | None = None) -> tuple[datetime, datetime]:
    """[start, end) of the current local day, as aware UTC instants."""
    now = now or datetime.now()
    local_midnight = datetime.combine(now.date(), time.min).astimezone()
    return (
        local_midnight.astimezone(timezone.utc),
        (local_midnight + timedelta(days=1)).astimezone(timezone.utc),
    )


def _parse(raw) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace(" ", "T"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def count_today(transaction_type: str, now: datetime | None = None) -> int:
    start, end = _local_day_bounds(now)
    placeholders = ",".join("?" for _ in EXCLUDED_STATUSES)
    conn = get_db_connection()
    try:
        # Coarse SQL window first (string compare is unreliable across the two
        # timestamp shapes in this table), then filter exactly in Python.
        rows = conn.execute(
            f"SELECT created_at FROM pending_transactions "
            f"WHERE transaction_type = ? AND created_at >= ? "
            f"AND status NOT IN ({placeholders})",
            (transaction_type, (start - timedelta(days=2)).isoformat(), *EXCLUDED_STATUSES),
        ).fetchall()
    finally:
        conn.close()

    return sum(1 for r in rows if (ts := _parse(r["created_at"])) and start <= ts < end)


@router.get("/{transaction_type}/today-count")
def today_count(transaction_type: str):
    if transaction_type not in COUNTABLE_TYPES:
        raise HTTPException(status_code=404, detail=f"Unknown transaction type '{transaction_type}'.")
    return {"count": count_today(transaction_type)}
