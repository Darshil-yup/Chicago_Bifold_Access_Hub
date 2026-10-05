"""
GET /api/projects/{project_number}/parts — the project part list the MTO,
Receiving and Requisition screens use to pre-fill a form.

Replaces the last endpoint still served by the legacy Render/Google-Sheets
backend. That version read four worksheets which stopped receiving writes when
Phase 2 moved submissions to the Hub, so it had quietly degraded to returning
almost nothing: the Sheets hold 30 MTO / 9 receiving / 29 requisition rows
against 2,894 transactions synced into Access. Workers were opening the part
picker and seeing an empty list.

Shape is unchanged so the frontend only swaps its base URL.

A note on requisitions
----------------------
This Access database has no requisition table — `write_mto_transaction`
records a requisition as an MTO document that is already fulfilled
(Pulled_Qty == Requested_Qty, Doc_Status "Closed", Pulled_Date set). So MTO and
requisition are genuinely the same rows here and cannot be cleanly separated.
What we do:

  * `mto_required` / `mto_pulled` — the most recent detail line for the part on
    this project, whatever kind of document it came from. That is the project's
    current material line, which is what the MTO screen wants.
  * `requisition_qty` — the most recent Pulled_Qty from a document that looks
    fulfilled. Best effort, and only ever a pre-fill the user can edit.

"Most recent" is by detail-row ID rather than date: ID is an Access COUNTER, so
it is monotonic and never NULL, whereas Request_Date is frequently NULL on
older rows and would sort them misleadingly.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Depends

from access_bridge_test import get_connection
from mirror.store import mirror_store
from resolvers import resolve_project_id

logger = logging.getLogger("hub.projects")
import worker_auth

router = APIRouter(prefix="/api/projects", tags=["projects"],
    dependencies=[Depends(worker_auth.current_worker)],
)


def _fetch_mto_lines(conn, project_id: int) -> list[tuple]:
    """(cbf_part_no, requested_qty, pulled_qty, is_fulfilled) in ascending ID order."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT p.CBFPartNumber, d.Requested_Qty, d.Pulled_Qty, h.Doc_Status, h.Pulled_Date
        FROM ((T_MTODocDetails d
            INNER JOIN T_MTODocs h ON d.MTODoc_ID = h.ID)
            INNER JOIN T_Parts p ON d.Part_ID = p.ID)
        WHERE h.Project_ID = ?
        ORDER BY d.ID
        """,
        (project_id,),
    )
    out = []
    for cbf, req, pulled, status, pulled_date in cur.fetchall():
        fulfilled = str(status or "").strip().lower() == "closed" and pulled_date is not None
        out.append(((cbf or "").strip(), req, pulled, fulfilled))
    return out


def _fetch_receiving_lines(conn, project_id: int) -> list[tuple]:
    """(cbf_part_no, qty) in ascending ID order."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT p.CBFPartNumber, d.Qty
        FROM ((T_PurchaseDocDetails d
            INNER JOIN T_PurchasingDocs h ON d.PurchDoc_ID = h.ID)
            INNER JOIN T_Parts p ON d.Part_ID = p.ID)
        WHERE h.Project_ID = ?
        ORDER BY d.ID
        """,
        (project_id,),
    )
    return [((cbf or "").strip(), qty) for cbf, qty in cur.fetchall()]


def _as_int(v) -> int:
    if v is None:
        return 0
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return 0


def build_project_parts(mto_lines, receiving_lines, store) -> list[dict]:
    """
    Reduce raw Access lines to one row per part, latest wins, enriched from the
    read mirror. Pure — the Access queries are the caller's problem, so this is
    testable without a database.
    """
    parts: dict[str, dict] = {}

    def slot(cbf: str) -> dict:
        if cbf not in parts:
            parts[cbf] = {
                "cbf_part_no": cbf,
                "vendor_part_no": "",
                "finish": "",
                "part_description": "",
                "mto_required": 0,
                "mto_pulled": 0,
                "receiving_qty": 0,
                "requisition_qty": 0,
            }
        return parts[cbf]

    # Strip here as well as in the fetchers: this is a pure function and should
    # not assume its caller cleaned the data. Access holds plenty of
    # whitespace-only strings that are not None and would otherwise become a
    # blank row in the picker.
    for cbf, req, pulled, fulfilled in mto_lines:
        cbf = (cbf or "").strip()
        if not cbf:
            continue
        row = slot(cbf)
        row["mto_required"] = _as_int(req)
        row["mto_pulled"] = _as_int(pulled)
        if fulfilled:
            row["requisition_qty"] = _as_int(pulled)

    for cbf, qty in receiving_lines:
        cbf = (cbf or "").strip()
        if not cbf:
            continue
        slot(cbf)["receiving_qty"] = _as_int(qty)

    # Descriptions come from the mirror rather than a second Access round-trip:
    # it is already flattened (vendor/finish/type resolved from their FK tables)
    # and served from local SQLite.
    for cbf, row in parts.items():
        detail = store.get_part(cbf) or {}
        row["vendor_part_no"] = detail.get("vendor_part_no", "") or ""
        row["finish"] = detail.get("finish", "") or ""
        row["part_description"] = detail.get("part_description", "") or ""

    return sorted(parts.values(), key=lambda r: r["cbf_part_no"])


@router.get("/{project_number}/parts")
def get_project_parts(project_number: str):
    """Every part seen on this project, with the latest quantity of each kind."""
    project_id = resolve_project_id(project_number)
    if project_id is None:
        raise HTTPException(status_code=404, detail=f"Unknown project '{project_number}'.")

    conn = get_connection()
    try:
        mto_lines = _fetch_mto_lines(conn, project_id)
        receiving_lines = _fetch_receiving_lines(conn, project_id)
    finally:
        conn.close()

    return build_project_parts(mto_lines, receiving_lines, mirror_store())
