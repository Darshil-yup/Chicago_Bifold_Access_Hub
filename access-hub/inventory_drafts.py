"""
Inventory counts saved for review.

A worker walking the racks with a phone can note every count and NOT send it yet ("Save for review"). Those lines wait in the
Hub's queue with status `draft` - the same table every submission goes through, so nothing new is stored and nothing reaches
Access - until the worker (on the phone, or signed in to the same app on a computer) has looked them over, corrected what is wrong
and submitted them. Submitting turns each draft into an ordinary pending transaction, which the usual sync then writes to
T_InventoryLog.

Each draft is one counted line: {part, rack, level, bin, quantity, recording_date, employee}.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

import worker_auth
from database import get_db_connection
from mirror.store import mirror_store

logger = logging.getLogger("hub.inventory_drafts")

router = APIRouter(prefix="/api/inventory/drafts", tags=["inventory-drafts"], dependencies=[Depends(worker_auth.current_worker)])


class DraftEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    part: Optional[str] = Field(default=None, min_length=1, max_length=60)
    rack: Optional[str] = Field(default=None, min_length=1, max_length=20)
    level: Optional[str] = Field(default=None, min_length=1, max_length=20)
    bin: Optional[str] = Field(default=None, min_length=1, max_length=20)
    quantity: Optional[float] = Field(default=None, gt=0, le=1_000_000)
    recording_date: Optional[str] = Field(default=None, max_length=10)


class SubmitDrafts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: Optional[list[int]] = None          # None = every draft of this worker
    rack: Optional[str] = None               # submit just one rack's drafts


def _me(worker: dict, employee: Optional[str]) -> str:
    """Whose drafts: the signed-in worker's. (With worker sign-in not yet enforced, the app names the worker.)"""
    name = (worker or {}).get("name") or (employee or "").strip()
    if not name:
        raise HTTPException(status_code=401, detail="Sign in again to see your saved counts.")
    return name


def _row(r, parts: dict) -> dict:
    try:
        p = json.loads(r["payload"])
    except Exception:  # noqa: BLE001
        p = {}
    part = str(p.get("part") or "")
    meta = parts.get(part) or {}
    return {"id": r["id"], "employee": r["employee_name"], "part": part, "description": meta.get("part_description", ""),
            "rack": str(p.get("rack") or ""), "level": str(p.get("level") or ""), "bin": str(p.get("bin") or ""),
            "quantity": p.get("quantity"), "recording_date": p.get("recording_date") or "", "saved_at": r["created_at"]}


def _own_draft(conn, draft_id: int, name: str):
    row = conn.execute("SELECT * FROM pending_transactions WHERE id = ? AND status = 'draft' AND transaction_type = 'inventory'",
                       (draft_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="That saved count was not found (it may already have been submitted).")
    if (row["employee_name"] or "").strip().lower() != name.strip().lower():
        raise HTTPException(status_code=403, detail="That saved count belongs to someone else.")
    return row


@router.get("")
def list_drafts(employee: Optional[str] = Query(default=None), worker: dict = Depends(worker_auth.current_worker)):
    """The signed-in worker's saved counts, oldest first, with each part's description."""
    name = _me(worker, employee)
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT * FROM pending_transactions WHERE status = 'draft' AND transaction_type = 'inventory' "
                            "AND lower(employee_name) = lower(?) ORDER BY id", (name,)).fetchall()
    finally:
        conn.close()
    parts = {}
    try:
        parts = {p["cbf_part_no"]: p for p in mirror_store().get_parts()}
    except Exception:  # noqa: BLE001 - descriptions are a nicety
        pass
    items = [_row(r, parts) for r in rows]
    return {"employee": name, "count": len(items), "items": items}


@router.patch("/{draft_id}")
def edit_draft(draft_id: int, body: DraftEdit, employee: Optional[str] = Query(default=None), worker: dict = Depends(worker_auth.current_worker)):
    """Correct a saved count before it is submitted (part, location, quantity or date)."""
    name = _me(worker, employee)
    fields = body.model_dump(exclude_none=True)
    if not fields:
        raise HTTPException(status_code=422, detail="Nothing to change.")
    if "part" in fields:
        try:
            known = mirror_store().get_part(fields["part"])
        except Exception:  # noqa: BLE001
            known = {"ok": 1}
        if not known:
            raise HTTPException(status_code=422, detail=f"Part '{fields['part']}' is not in the parts list.")
    if "recording_date" in fields:
        try:
            datetime.strptime(fields["recording_date"], "%d/%m/%Y")
        except ValueError:
            raise HTTPException(status_code=422, detail="The date must be DD/MM/YYYY.")
    conn = get_db_connection()
    try:
        row = _own_draft(conn, draft_id, name)
        payload = json.loads(row["payload"])
        payload.update(fields)
        with conn:
            conn.execute("UPDATE pending_transactions SET payload = ? WHERE id = ?", (json.dumps(payload), draft_id))
        return {"ok": True, "id": draft_id, "item": _row(conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (draft_id,)).fetchone(), {})}
    finally:
        conn.close()


@router.delete("/{draft_id}")
def delete_draft(draft_id: int, employee: Optional[str] = Query(default=None), worker: dict = Depends(worker_auth.current_worker)):
    """Throw away a saved count (it never reached Access)."""
    name = _me(worker, employee)
    conn = get_db_connection()
    try:
        _own_draft(conn, draft_id, name)
        with conn:
            conn.execute("DELETE FROM pending_transactions WHERE id = ? AND status = 'draft'", (draft_id,))
        return {"ok": True, "id": draft_id}
    finally:
        conn.close()


@router.post("/submit")
def submit_drafts(body: SubmitDrafts, employee: Optional[str] = Query(default=None), worker: dict = Depends(worker_auth.current_worker)):
    """Send the reviewed counts on: each becomes an ordinary pending transaction, and the usual sync writes it to Access."""
    name = _me(worker, employee)
    conn = get_db_connection()
    try:
        rows = conn.execute("SELECT id, payload FROM pending_transactions WHERE status = 'draft' AND transaction_type = 'inventory' "
                            "AND lower(employee_name) = lower(?)", (name,)).fetchall()
        wanted = set(body.ids) if body.ids is not None else None
        ids = []
        for r in rows:
            if wanted is not None and r["id"] not in wanted:
                continue
            if body.rack is not None:
                try:
                    if str(json.loads(r["payload"]).get("rack") or "") != str(body.rack):
                        continue
                except Exception:  # noqa: BLE001
                    continue
            ids.append(r["id"])
        if not ids:
            return {"ok": True, "submitted": 0, "left": len(rows)}
        with conn:
            conn.executemany("UPDATE pending_transactions SET status = 'pending', attempts = 0, last_error = NULL WHERE id = ? AND status = 'draft'",
                             [(i,) for i in ids])
        logger.info("%s submitted %d reviewed inventory count(s)", name, len(ids))
        return {"ok": True, "submitted": len(ids), "left": len(rows) - len(ids)}
    finally:
        conn.close()
