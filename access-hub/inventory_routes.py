"""
"View Past Inventory" endpoints — dates list, records for a date, and the
row editor. These read/write MS Access T_InventoryLog directly (a live
transactional log, not something the read-mostly mirror covers).

These replace the old versions of the same three routes that lived on the
legacy Google-Sheets-backed Render server. That server was never updated
when inventory submissions moved to the Access Hub's queue -> T_InventoryLog
pipeline, so anything counted through the new app was invisible in "View
Past Inventory": it kept showing only whatever dates happened to already be
in the old Sheet. The frontend now calls these instead (see lib/api.ts's
hubClient usage in app/transactions/inventory.tsx and
components/InventoryDateViewer.tsx).
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Depends
from pydantic import BaseModel, Field

from access_bridge_test import get_connection
from mirror.store import mirror_store
from sync_writer import parse_recording_date, write_inventory_transaction, update_inventory_transaction

import worker_auth

# Every route here reads or writes T_InventoryLog in the company Access file.
# `update_row` was reachable with NO credentials at all — an anonymous POST
# rewrote a real physical count (verified: quantity 3 -> 4242). The dependency
# is enforced once REQUIRE_WORKER_AUTH is on; until then it logs each
# unauthenticated call. See worker_auth.py for why it is staged.
router = APIRouter(
    prefix="/api/inventory",
    tags=["inventory"],
    dependencies=[Depends(worker_auth.current_worker)],
)


def _parse_ddmmyyyy(date_str: str) -> datetime:
    dt = parse_recording_date(date_str)
    # parse_recording_date() only ever falls back to "today" silently, which
    # would make a bad ?date= param quietly return today's records instead
    # of erroring — check it actually matched the given string.
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            if datetime.strptime(date_str.strip()[:10], fmt).date() == dt.date():
                return dt
        except ValueError:
            continue
    raise HTTPException(status_code=400, detail=f"Unrecognized date '{date_str}' (expected DD/MM/YYYY).")


@router.get("/dates")
def get_inventory_dates():
    """Distinct dates that have a physical count logged, most recent first."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT DISTINCT Inventory_Date FROM T_InventoryLog ORDER BY Inventory_Date DESC")
        return [row[0].strftime("%d/%m/%Y") for row in cursor.fetchall() if row[0] is not None]
    finally:
        conn.close()


@router.get("/by-date")
def get_inventory_by_date(date: str = Query(..., description="DD/MM/YYYY")):
    """All logged counts for one date, enriched with part details from the mirror."""
    target = _parse_ddmmyyyy(date)
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT il.ID, il.Quantity, sl.Rack, sl.[Level], sl.Bin, p.CBFPartNumber
            FROM (T_InventoryLog il
                INNER JOIN T_StorageLocation sl ON il.Location_ID = sl.ID)
                INNER JOIN T_Parts p ON il.Part_ID = p.ID
            WHERE il.Inventory_Date = ?
            ORDER BY il.ID
            """,
            (target,),
        )
        rows = cursor.fetchall()
    finally:
        conn.close()

    store = mirror_store()
    items = []
    for row in rows:
        log_id, qty, rack, level, bin_, cbf = row
        part = store.get_part(cbf) or {}
        items.append({
            "id": log_id,
            "cbf_part_no": cbf,
            "vendor_part_no": part.get("vendor_part_no", ""),
            "finish": part.get("finish", ""),
            "rack": str(rack) if rack is not None else "",
            "level": str(level) if level is not None else "",
            "bin": str(bin_) if bin_ is not None else "",
            "quantity": qty,
        })
    return items


@router.get("/last-location")
def get_last_location(part: str = Query(..., min_length=1, max_length=64, description="CBF part number")):
    """
    Where this part was last counted: the rack, level and bin of its newest line in T_InventoryLog. The phone app uses it to fill in
    the location of a part a worker picks, so the same place is not typed or scanned again for every count.
    """
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT TOP 1 sl.Rack, sl.[Level], sl.Bin, il.Inventory_Date
            FROM (T_InventoryLog il
                INNER JOIN T_StorageLocation sl ON il.Location_ID = sl.ID)
                INNER JOIN T_Parts p ON il.Part_ID = p.ID
            WHERE p.CBFPartNumber = ?
            ORDER BY il.Inventory_Date DESC, il.ID DESC
            """,
            (part.strip(),),
        )
        row = cursor.fetchone()
    finally:
        conn.close()
    if not row:
        return {"found": False}
    rack, level, bin_, when = row
    return {
        "found": True,
        "rack": str(rack).strip() if rack is not None else "",
        "level": str(level).strip() if level is not None else "",
        "bin": str(bin_).strip() if bin_ is not None else "",
        "date": when.strftime("%d/%m/%Y") if when is not None else "",
    }


class UpdateInventoryRowRequest(BaseModel):
    employee_name: str
    inventory_log_id: Optional[int] = None
    original_date: Optional[str] = None  # DD/MM/YYYY — only used when inventory_log_id is absent (new row)
    cbf_part_number: str
    rack: str
    level: str
    bin: str
    quantity: float = Field(ge=0)


@router.post("/update_row")
def update_inventory_row(data: UpdateInventoryRowRequest):
    """
    Edits one T_InventoryLog row (when `inventory_log_id` is given — the
    normal case, since /by-date returns it on every item) or appends a new
    one for the same date (when it's absent, i.e. a row added client-side
    via "Add Another Item" that was never loaded from Access).
    """
    payload = {
        "employee": data.employee_name,
        "part": data.cbf_part_number,
        "rack": data.rack,
        "level": data.level,
        "bin": data.bin,
        "quantity": data.quantity,
    }

    if data.inventory_log_id:
        result = update_inventory_transaction(data.inventory_log_id, payload)
        if not result["success"] and result.get("reason") == "not_found":
            raise HTTPException(status_code=404, detail="Inventory record not found.")
        if not result["success"]:
            raise HTTPException(status_code=422, detail=result)
        return {"success": True, "action": "updated"}

    payload["recording_date"] = data.original_date
    result = write_inventory_transaction(payload)
    if not result["success"]:
        raise HTTPException(status_code=422, detail=result)
    return {"success": True, "action": "appended"}
