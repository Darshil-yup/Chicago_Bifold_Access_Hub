"""
Keep the worker pick list and Access's service-item list in step.

Workers choose a service item from the Hub's own list (timesheet.db `service_items`, loaded from the
workbook). Access can only file a line whose service item is in T_TimeSheetServiceItems, so an item the
Hub offers but Access lacks (e.g. "Training") parks every week that uses it in needs_review - the worker
saw nothing wrong, and the owner had to chase it.

This module closes that gap permanently: on every refresh, each item the Hub offers that Access does not
have (by name, or through service_item_aliases.json) is added to T_TimeSheetServiceItems - nothing there is
ever renamed or deleted - and the weeks parked only because of it are put back in the queue to be filed.
Access stays the record: the Hub only fills in what is missing, exactly as migration 004 did by hand.
"""
from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger("hub.service_items_access")

# The Hub's job types (from the workbook) -> the Type codes Access uses for the same group.
ACCESS_TYPE = {"FAB": "FAB", "DMA": "FAB", "OVHD": "OHD", "OHD": "OHD", "ADM": "ADM", "PTO": "TOF", "TOF": "TOF"}

_recent: set = set()          # added a moment ago: Access can show an older list for a few seconds


def _key(name) -> str:
    return " ".join(str(name or "").split()).lower()


def missing_items(hub_items: list, access_names, aliases: dict) -> list:
    """[(name, access_type)] for Hub items that Access cannot resolve by name or alias."""
    have = {_key(n) for n in access_names}
    out, seen = [], set()
    for typ, item in hub_items:
        k = _key(item)
        if not k or k in have or k in seen or k in _recent:
            continue
        target = aliases.get(k)
        if target and _key(target) in have:
            continue
        seen.add(k)
        out.append((" ".join(str(item).split())[:255], ACCESS_TYPE.get(str(typ).upper(), "FAB")))
    return out


def requeue_parked_weeks(hub_queue_conn=None) -> int:
    """Put back in the queue the timesheet weeks that parked only on a service item Access did not have."""
    own = hub_queue_conn is None
    if own:
        from database import get_db_connection
        hub_queue_conn = get_db_connection()
    try:
        with hub_queue_conn:
            cur = hub_queue_conn.execute(
                "UPDATE pending_transactions SET status = 'pending', attempts = 0, last_error = NULL "
                "WHERE status = 'needs_review' AND transaction_type = 'timesheet' "
                "AND last_error LIKE '%service item%'")
            return cur.rowcount or 0
    finally:
        if own:
            hub_queue_conn.close()


def sync(access_conn=None, hub_conn=None, queue_conn=None, aliases: Optional[dict] = None) -> Optional[dict]:
    """Add what Access lacks. Returns what happened, or None when Access cannot be read (nothing is changed then)."""
    own_access = access_conn is None
    own_hub = hub_conn is None
    try:
        if own_access:
            import config
            if not config.ACCESS_DB_PATH or not config.TS_WRITE_THROUGH:
                return None
            from access_bridge_test import get_connection
            access_conn = get_connection()
        if own_hub:
            from Timesheet import db as tdb
            hub_conn = tdb.get_connection()
        if aliases is None:
            from resolvers import _service_item_aliases
            aliases = _service_item_aliases()
        hub_items = [(r[0], r[1]) for r in hub_conn.execute("SELECT type, item FROM service_items")]
        cur = access_conn.cursor()
        access_names = [r[0] for r in cur.execute("SELECT ServiceItem FROM T_TimeSheetServiceItems").fetchall()]
        if not access_names:
            return None                    # an empty answer is a bad read, not a reason to write
        todo = missing_items(hub_items, access_names, aliases)
        for name, typ in todo:
            cur.execute("INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES (?, ?)", (name, typ))
            _recent.add(_key(name))
        if todo:
            access_conn.commit()
            logger.info("service items added to Access: %s", ", ".join(n for n, _ in todo))
        requeued = requeue_parked_weeks(queue_conn) if todo else 0
        return {"added": [n for n, _ in todo], "requeued": requeued}
    except Exception as e:  # noqa: BLE001 - Access busy/unreachable: try again on the next refresh
        logger.info("service-item sync skipped: %s", e)
        return None
    finally:
        if own_access and access_conn is not None:
            try:
                access_conn.close()
            except Exception:  # noqa: BLE001
                pass
        if own_hub and hub_conn is not None:
            hub_conn.close()
