import sys
import time
from datetime import date, datetime, timedelta
from typing import Dict, Any, List, Optional

import config  # noqa: F401 - puts the repo root on sys.path for Timesheet
from access_bridge_test import get_connection
from resolvers import (
    resolve_part_id, resolve_user_id, resolve_project_id, resolve_location_id,
    resolve_service_item_id, resolve_employee_id, resolve_employee_contact_id,
    resolve_job_contact_id,
)

MAX_LOCK_RETRIES = 3
RETRY_BACKOFF_SECONDS = 2.0


def parse_recording_date(raw: Any) -> datetime:
    """
    Parses a recording-date value into a midnight-normalized datetime.
    Accepts a datetime, an ISO 'YYYY-MM-DD' string (used by tests and direct
    API callers), or 'DD/MM/YYYY' (what the worker app's date picker actually
    sends via Date.toLocaleDateString('en-GB')). Previously only the ISO
    format was accepted, so every real submission from the app silently fell
    back to "today" instead of the date the user picked.
    Falls back to today at midnight if the value is missing or unparsable.
    """
    if isinstance(raw, datetime):
        return date_only(raw)
    if raw:
        date_str = str(raw).strip()[:10]
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(date_str, fmt)
            except ValueError:
                continue
    return date_only(datetime.now())


def date_only(dt: datetime) -> datetime:
    """
    Strips the time component off a business/document date.

    Every date column the client's own Access forms filter on is stored
    date-only in this database — verified against the live data: of the
    timestamped values in T_MTODocs.Request_Date, T_MTODocDetails.Request_Date
    and T_PurchasingDocs.Created_Date, zero belong to client-entered rows;
    they were all written by the Hub or by test suites. T_MTODocs.Pulled_Date
    (269 rows) and T_InventoryLog.Inventory_Date (12,728 rows) have never held
    a time at all. A time component breaks Access's date filters on those
    columns, which is what this normalisation exists to prevent.

    Audit columns (DateCreated / DateModified) deliberately keep the full
    timestamp — the client's own rows carry a time there too.
    """
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def is_duplicate_key_error(exc: Exception) -> bool:
    """Access refused an insert because the new row's AutoNumber ID is already used (error -1605 / SQLSTATE 23000)."""
    msg = str(exc)
    return "23000" in msg or "-1605" in msg or "duplicate values in the index" in msg.lower()


def reseed_autonumbers(conn, tables) -> None:
    """
    Move each table's AutoNumber counter past its highest ID. A table whose rows were copied in with their own IDs (a merge, an
    import, a compact of an old copy) can have a counter BEHIND its rows: every insert then collides with a row that is already
    there until the counter has climbed past them, and a worker's save fails for no visible reason.
    """
    for t in tables:
        cur = conn.cursor()
        try:
            top = cur.execute(f"SELECT MAX(ID) FROM {t}").fetchone()[0] or 0
            cur.execute(f"ALTER TABLE {t} ALTER COLUMN ID COUNTER({int(top) + 1}, 1)")
            conn.commit()
        except Exception:  # noqa: BLE001 - best effort; the caller retries once and reports if it still fails
            try:
                conn.rollback()
            except Exception:
                pass
        finally:
            try:
                cur.close()
            except Exception:
                pass


def is_access_lock_error(exc: Exception) -> bool:
    """Checks whether an exception indicates an Access file or record locking/contention error."""
    msg = str(exc).lower()
    lock_keywords = [
        "locked",
        "lock",
        "file already in use",
        "already in use",
        "in use by another user",
        "exclusively",
        "contention",
        "busy",
        "deadlock",
        "3045", "3008", "3186", "3187", "3188", "3197", "3218", "3260", "3261", "3262"
    ]
    return any(kw in msg for kw in lock_keywords)


def _restore_autocommit(conn) -> None:
    """Safely restores autocommit=True on a shared connection after a write phase."""
    try:
        conn.autocommit = True
    except Exception:
        pass


def write_mto_transaction(
    payload: Dict[str, Any],
    force_detail_fail: bool = False,
    shared_conn=None
) -> Dict[str, Any]:
    """
    Writes an MTO transaction atomically into MS Access tables T_MTODocs and T_MTODocDetails.
    Supports single or multiple line items per document.

    shared_conn: optional caller-owned pyodbc connection.
      - If provided: the connection is used directly and is NOT closed here.
        The caller owns its lifecycle.  After the write phase (commit or rollback)
        autocommit is restored to True so the connection is clean for the next
        transaction.  Lock-error retries reuse the same connection (rollback
        leaves it valid); a fresh connection cannot be opened on retry since the
        caller controls the lifecycle.
      - If None (default): a new connection is opened here and closed in the
        finally block — original behaviour, unchanged.

    Workflow:
    1. Opens / borrows one connection for the entire transaction.
    2. Resolves user_id and project_id (shared conn, autocommit=True).
    3. Resolves part_id for each item in payload["items"] (shared conn).
    4. Aborts immediately without touching Access if ANY required field is unresolved.
    5. Switches connection to autocommit=False for the write phase.
    6. Inserts 1 header into T_MTODocs, retrieves @@IDENTITY.
    7. Inserts 1 detail row per item into T_MTODocDetails using the header ID.
    8. Commits if all inserts succeed; rolls back and verifies rollback on failure.
    9. Retries with 2-second backoff up to 3 times on Access lock/contention errors.
    """
    user_input = (
        payload.get("employee")
        or payload.get("employee_name")
        or payload.get("user")
        or payload.get("created_by")
    )
    project_input = (
        payload.get("project")
        or payload.get("project_id")
        or payload.get("inquiry_id")
    )
    # doc_kind distinguishes a requisition (parts physically pulled now, so
    # Pulled_Qty == Requested_Qty and the doc is Closed) from an MTO (a future
    # requirement, Pulled_Qty defaults to 0, doc stays Open). Both write to
    # T_MTODocs / T_MTODocDetails — this Access DB has no separate table.
    doc_kind = str(
        payload.get("doc_kind") or payload.get("transaction_type") or "mto"
    ).strip().lower()
    is_requisition = doc_kind == "requisition"
    notes = payload.get("notes") or (
        "Requisition from Access Hub" if is_requisition else "Sync from Access Hub"
    )
    doc_status = "Closed" if is_requisition else "Open"

    raw_items = payload.get("items")
    if raw_items is None or not isinstance(raw_items, list):
        single_part = (
            payload.get("part")
            or payload.get("cbf_part_number")
            or payload.get("cbf_part_no")
            or payload.get("item_code")
            or payload.get("part_no")
        )
        single_qty = payload.get("qty") or payload.get("quantity") or payload.get("requested_qty") or 1
        raw_items = [{"part": single_part, "qty": single_qty}] if single_part else []

    # ── Open / borrow connection ─────────────────────────────────────────────
    _own_conn = shared_conn is None
    conn = get_connection() if _own_conn else shared_conn

    try:
        user_id    = resolve_user_id(user_input, conn=conn)       if user_input        else None
        project_id = resolve_project_id(project_input, conn=conn) if project_input is not None else None

        unresolved = []
        if user_id is None:
            unresolved.append({"field": "user_id", "input": user_input})
        if project_id is None:
            unresolved.append({"field": "project_id", "input": project_input})
        if not raw_items:
            unresolved.append({"field": "items", "input": None, "detail": "No items provided in payload"})

        resolved_items = []
        for idx, item in enumerate(raw_items, 1):
            item_part_input = (
                item.get("part")
                or item.get("cbf_part_number")
                or item.get("cbf_part_no")
                or item.get("item_code")
                or item.get("part_no")
            )
            item_qty = item.get("qty") or item.get("quantity") or item.get("requested_qty") or 1
            try:
                item_qty = float(item_qty)
            except (ValueError, TypeError):
                item_qty = 1.0

            # Pulled qty: explicit if given; else full qty for a requisition, 0 for MTO.
            _pulled_raw = item.get("pulled_qty", item.get("pulled_quantity"))
            if _pulled_raw is None:
                item_pulled = item_qty if is_requisition else 0.0
            else:
                try:
                    item_pulled = float(_pulled_raw)
                except (ValueError, TypeError):
                    item_pulled = item_qty if is_requisition else 0.0

            item_part_id = resolve_part_id(item_part_input, conn=conn) if item_part_input else None
            if item_part_id is None:
                unresolved.append({"field": "part_id", "input": item_part_input, "item_index": idx})
            else:
                resolved_items.append({
                    "part_id": item_part_id,
                    "qty": item_qty,
                    "pulled_qty": item_pulled,
                    "item_no": item.get("item_no") or idx,
                    "notes": item.get("notes") or notes
                })

        if unresolved:
            return {"success": False, "reason": "unresolved_fields", "details": unresolved}

        # ── Write phase ──────────────────────────────────────────────────────
        for attempt in range(1, MAX_LOCK_RETRIES + 1):
            now = datetime.now()
            # Document dates are date-only so the client's Access filters work;
            # DateCreated keeps the full timestamp as an audit trail.
            doc_date = date_only(now)
            # A requisition asserts the parts were pulled now (Doc_Status Closed,
            # Pulled_Qty == Requested_Qty), so it carries a pull date too. A plain
            # MTO is a future requirement and leaves it blank until it's pulled.
            pulled_date = doc_date if is_requisition else None
            created_by_str = str(user_input)

            conn.autocommit = False
            mto_doc_id = None
            detail_ids = []

            try:
                cursor = conn.cursor()

                insert_header_sql = """
                    INSERT INTO T_MTODocs (
                        Project_ID, RequestedBy_ID, PulledBy_ID, Request_Date, Pulled_Date,
                        Notes, Doc_Status, DateCreated, CreatedBy
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """
                cursor.execute(
                    insert_header_sql,
                    (project_id, user_id, user_id, doc_date, pulled_date,
                     notes, doc_status, now, created_by_str)
                )
                cursor.execute("SELECT @@IDENTITY")
                identity_row = cursor.fetchone()
                if not identity_row or identity_row[0] is None:
                    raise RuntimeError("Failed to retrieve @@IDENTITY after T_MTODocs insert.")
                mto_doc_id = int(identity_row[0])

                if force_detail_fail:
                    raise RuntimeError("Simulated failure during detail insert.")

                insert_detail_sql = """
                    INSERT INTO T_MTODocDetails (
                        MTODoc_ID, Item_No, Part_ID, Requested_Qty, Pulled_Qty,
                        RequestedBy_ID, PulledBy_ID, Request_Date, Pulled_Date, Notes,
                        DateCreated, CreatedBy
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """
                for item in resolved_items:
                    cursor.execute(
                        insert_detail_sql,
                        (
                            mto_doc_id, item["item_no"], item["part_id"],
                            item["qty"], item["pulled_qty"],
                            user_id, user_id, doc_date, pulled_date, item["notes"],
                            now, created_by_str
                        )
                    )
                    cursor.execute("SELECT @@IDENTITY")
                    det_identity = cursor.fetchone()
                    if det_identity and det_identity[0] is not None:
                        detail_ids.append(int(det_identity[0]))

                conn.commit()
                return {"success": True, "mto_doc_id": mto_doc_id, "detail_ids": detail_ids}

            except Exception as e:
                conn.rollback()

                rollback_verified = True
                if mto_doc_id:
                    try:
                        verify_cur = conn.cursor()
                        verify_cur.execute("SELECT ID FROM T_MTODocs WHERE ID = ?", (mto_doc_id,))
                        if verify_cur.fetchone() is not None:
                            rollback_verified = False
                        verify_cur.execute("SELECT ID FROM T_MTODocDetails WHERE MTODoc_ID = ?", (mto_doc_id,))
                        if verify_cur.fetchone() is not None:
                            rollback_verified = False
                    except Exception:
                        rollback_verified = False

                if is_access_lock_error(e) and attempt < MAX_LOCK_RETRIES:
                    if _own_conn:
                        # Own connection: close and reopen for clean retry
                        conn.close()
                        conn = get_connection()
                    # Shared connection: rollback already done, connection still valid
                    print(
                        f"[LOCK RETRY] MTO write attempt {attempt}/{MAX_LOCK_RETRIES} failed: {e}. "
                        f"Retrying in {RETRY_BACKOFF_SECONDS}s...",
                        file=sys.stderr
                    )
                    time.sleep(RETRY_BACKOFF_SECONDS)
                    continue

                return {
                    "success": False,
                    "reason": "write_error",
                    "error": str(e),
                    "rollback_verified": rollback_verified
                }

    finally:
        if _own_conn:
            try:
                conn.close()
            except Exception:
                pass
        else:
            # Restore autocommit so the shared connection is clean for the next transaction
            _restore_autocommit(conn)


def simulate_crash_after_header(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    TEST-ONLY function: inserts a header into T_MTODocs and commits immediately,
    leaving no detail rows (simulating a process crash before details are written).
    Returns the orphaned header's ID.
    """
    part_input = (
        payload.get("part")
        or payload.get("cbf_part_number")
        or payload.get("cbf_part_no")
        or payload.get("item_code")
    )
    user_input = (
        payload.get("employee")
        or payload.get("employee_name")
        or payload.get("user")
    )
    project_input = (
        payload.get("project")
        or payload.get("project_id")
    )

    user_id = resolve_user_id(user_input) if user_input else None
    project_id = resolve_project_id(project_input) if project_input is not None else None

    if user_id is None or project_id is None:
        return {
            "success": False,
            "reason": "unresolved_fields",
            "details": [{"user_id": user_id, "project_id": project_id}]
        }

    now = datetime.now()
    created_by_str = str(user_input)
    conn = get_connection()
    conn.autocommit = False

    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO T_MTODocs (
                Project_ID, RequestedBy_ID, PulledBy_ID, Request_Date,
                Notes, Doc_Status, DateCreated, CreatedBy
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (project_id, user_id, user_id, date_only(now), "TEST CRASH HEADER", "Open", now, created_by_str)
        )
        cursor.execute("SELECT @@IDENTITY")
        mto_doc_id = int(cursor.fetchone()[0])
        conn.commit()
        return {"success": True, "orphaned_header_id": mto_doc_id}
    finally:
        conn.close()


def delete_mto_transaction(mto_doc_id: int) -> bool:
    """Helper to clean up a test MTO transaction from Access."""
    if not mto_doc_id:
        return False
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM T_MTODocDetails WHERE MTODoc_ID = ?", (mto_doc_id,))
        cursor.execute("DELETE FROM T_MTODocs WHERE ID = ?", (mto_doc_id,))
        conn.commit()
        return True
    except Exception as e:
        print(f"[ERROR] Failed to delete test MTO ID {mto_doc_id}: {e}", file=sys.stderr)
        return False
    finally:
        conn.close()


def write_receiving_transaction(
    payload: Dict[str, Any],
    force_detail_fail: bool = False,
    shared_conn=None
) -> Dict[str, Any]:
    """
    Writes a receiving/purchasing transaction atomically into MS Access tables
    T_PurchasingDocs and T_PurchaseDocDetails.

    shared_conn: optional caller-owned pyodbc connection (see write_mto_transaction
    for the full contract).  When None, opens and closes its own connection.

    Workflow:
    1. Opens / borrows one connection.
    2. Resolves user_id, project_id, and part_id for each item (shared conn, autocommit=True).
    3. Defaults doc_type_id to 6 (Vendor Packing List) if omitted.
    4. Aborts if any required field is unresolved.
    5. Switches to autocommit=False, inserts header + detail(s), commits.
    6. Rolls back and verifies on failure; retries on lock errors.
    """
    part_input = (
        payload.get("part")
        or payload.get("cbf_part_number")
        or payload.get("cbf_part_no")
        or payload.get("item_code")
        or payload.get("part_no")
    )
    user_input = (
        payload.get("employee")
        or payload.get("employee_name")
        or payload.get("user")
        or payload.get("created_by")
    )
    project_input = (
        payload.get("project")
        or payload.get("project_id")
        or payload.get("inquiry_id")
    )

    doc_type_raw = payload.get("doc_type_id") or payload.get("doctype_id") or payload.get("doc_type")
    doc_type_id = None
    if doc_type_raw is not None:
        try:
            doc_type_id = int(doc_type_raw)
        except (ValueError, TypeError):
            pass
    else:
        doc_type_id = 6  # Vendor Packing List

    doc_no   = payload.get("doc_no") or payload.get("po_no") or payload.get("ref_po") or f"RCV-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    ref_po   = payload.get("ref_po") or payload.get("po_no")
    notes    = payload.get("notes") or "Sync receiving from Access Hub"

    raw_items = payload.get("items")
    if raw_items is None or not isinstance(raw_items, list):
        single_part = (
            payload.get("part")
            or payload.get("cbf_part_number")
            or payload.get("cbf_part_no")
            or payload.get("item_code")
            or payload.get("part_no")
        )
        single_qty = payload.get("qty") or payload.get("quantity") or 1
        single_unit_price = payload.get("unit_price") or payload.get("price") or 0.0
        single_ext_price  = payload.get("ext_price")
        raw_items = [{"part": single_part, "qty": single_qty, "unit_price": single_unit_price, "ext_price": single_ext_price}] if single_part else []

    # ── Open / borrow connection ─────────────────────────────────────────────
    _own_conn = shared_conn is None
    conn = get_connection() if _own_conn else shared_conn

    try:
        user_id    = resolve_user_id(user_input, conn=conn)       if user_input        else None
        project_id = resolve_project_id(project_input, conn=conn) if project_input is not None else None

        unresolved = []
        if user_id is None:
            unresolved.append({"field": "user_id", "input": user_input})
        if project_input is not None and project_id is None:
            unresolved.append({"field": "project_id", "input": project_input})
        if doc_type_id is None:
            unresolved.append({"field": "doc_type_id", "input": doc_type_raw})

        resolved_items = []
        if not raw_items:
            unresolved.append({"field": "items", "input": "No items provided in payload"})
        else:
            for idx, item in enumerate(raw_items):
                item_part = (
                    item.get("part") or item.get("cbf_part_number") or item.get("cbf_part_no")
                    or item.get("item_code") or item.get("part_no")
                ) if isinstance(item, dict) else str(item)

                item_part_id = resolve_part_id(item_part, conn=conn) if item_part else None
                if item_part_id is None:
                    unresolved.append({"field": f"item_{idx}_part_id", "input": item_part, "item_index": idx})

                item_qty, u_price, e_price = 1.0, 0.0, 0.0
                if isinstance(item, dict):
                    try:
                        item_qty = float(item.get("qty") or item.get("quantity") or 1)
                    except (ValueError, TypeError):
                        item_qty = 1.0
                    try:
                        u_price = float(item.get("unit_price") or item.get("price") or 0.0)
                    except (ValueError, TypeError):
                        u_price = 0.0
                    e_val = item.get("ext_price")
                    e_price = float(e_val) if e_val is not None else item_qty * u_price

                resolved_items.append({
                    "item_no": idx + 1,
                    "part_id": item_part_id,
                    "qty": item_qty,
                    "unit_price": u_price,
                    "ext_price": e_price
                })

        if unresolved:
            return {"success": False, "reason": "unresolved_fields", "details": unresolved}

        # ── Write phase ──────────────────────────────────────────────────────
        for attempt in range(1, MAX_LOCK_RETRIES + 1):
            now = datetime.now()
            # Created_Date is the document date the client filters on -> date-only;
            # DateCreated stays a full timestamp as the audit trail.
            doc_date = date_only(now)
            created_by_str = str(user_input)

            conn.autocommit = False
            purchdoc_id = None
            detail_ids  = []

            try:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO T_PurchasingDocs (
                        DocType_ID, Doc_No, RefPO, Project_ID, CreatedBy_ID,
                        Created_Date, Notes, DocStatus, DateCreated, CreatedBy
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (doc_type_id, doc_no, ref_po, project_id, user_id, doc_date, notes, "Open", now, created_by_str)
                )
                cursor.execute("SELECT @@IDENTITY")
                identity_row = cursor.fetchone()
                if not identity_row or identity_row[0] is None:
                    raise RuntimeError("Failed to retrieve @@IDENTITY after T_PurchasingDocs insert.")
                purchdoc_id = int(identity_row[0])

                if force_detail_fail:
                    raise RuntimeError("Simulated failure during receiving detail insert.")

                for item_data in resolved_items:
                    cursor.execute(
                        """
                        INSERT INTO T_PurchaseDocDetails (
                            PurchDoc_ID, Item_No, Part_ID, Qty, Unit_Price, Ext_Price,
                            PartStatus, DateCreated, CreatedBy
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            purchdoc_id, item_data["item_no"], item_data["part_id"],
                            item_data["qty"], item_data["unit_price"], item_data["ext_price"],
                            "Open", now, created_by_str
                        )
                    )
                    cursor.execute("SELECT @@IDENTITY")
                    det_identity = cursor.fetchone()
                    if det_identity and det_identity[0] is not None:
                        detail_ids.append(int(det_identity[0]))

                conn.commit()
                return {"success": True, "purchdoc_id": purchdoc_id, "detail_ids": detail_ids}

            except Exception as e:
                conn.rollback()

                rollback_verified = True
                if purchdoc_id:
                    try:
                        verify_cur = conn.cursor()
                        verify_cur.execute("SELECT ID FROM T_PurchasingDocs WHERE ID = ?", (purchdoc_id,))
                        if verify_cur.fetchone() is not None:
                            rollback_verified = False
                    except Exception:
                        rollback_verified = False

                if is_access_lock_error(e) and attempt < MAX_LOCK_RETRIES:
                    if _own_conn:
                        conn.close()
                        conn = get_connection()
                    print(
                        f"[LOCK RETRY] Receiving write attempt {attempt}/{MAX_LOCK_RETRIES} failed: {e}. "
                        f"Retrying in {RETRY_BACKOFF_SECONDS}s...",
                        file=sys.stderr
                    )
                    time.sleep(RETRY_BACKOFF_SECONDS)
                    continue

                return {
                    "success": False,
                    "reason": "write_error",
                    "error": str(e),
                    "rollback_verified": rollback_verified
                }

    finally:
        if _own_conn:
            try:
                conn.close()
            except Exception:
                pass
        else:
            _restore_autocommit(conn)


def delete_purchasing_transaction(purchdoc_id: int) -> bool:
    """Helper to clean up a test purchasing/receiving transaction from Access."""
    if not purchdoc_id:
        return False
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM T_PurchaseDocDetails WHERE PurchDoc_ID = ?", (purchdoc_id,))
        cursor.execute("DELETE FROM T_PurchasingDocs WHERE ID = ?", (purchdoc_id,))
        conn.commit()
        return True
    except Exception as e:
        print(f"[ERROR] Failed to delete test Purchasing Doc ID {purchdoc_id}: {e}", file=sys.stderr)
        return False
    finally:
        conn.close()


def write_inventory_transaction(
    payload: Dict[str, Any],
    force_fail: bool = False,
    shared_conn=None
) -> Dict[str, Any]:
    """
    Writes an inventory log transaction directly into MS Access table T_InventoryLog.

    shared_conn: optional caller-owned pyodbc connection (see write_mto_transaction
    for the full contract).  When None, opens and closes its own connection.

    Workflow:
    1. Opens / borrows one connection.
    2. Resolves part_id, user_id, location_id (shared conn, autocommit=True).
    3. Normalises Inventory_Date to midnight (00:00:00) from recording_date or today.
    4. Aborts if any required field is unresolved.
    5. Switches to autocommit=False, inserts row, retrieves @@IDENTITY, commits.
    6. Rolls back and verifies on failure; retries on lock errors.
    """
    part_input = (
        payload.get("part")
        or payload.get("cbf_part_number")
        or payload.get("cbf_part_no")
        or payload.get("item_code")
        or payload.get("part_no")
    )
    user_input = (
        payload.get("employee")
        or payload.get("employee_name")
        or payload.get("user")
        or payload.get("created_by")
    )

    rack  = payload.get("rack")  or payload.get("location_rack")
    level = payload.get("level") or payload.get("location_level")
    bin_  = payload.get("bin")   or payload.get("bin_") or payload.get("location_bin")
    loc   = payload.get("location")
    if isinstance(loc, dict):
        rack  = rack  or loc.get("rack")
        level = level or loc.get("level")
        bin_  = bin_  or loc.get("bin") or loc.get("bin_")

    qty = 0.0
    try:
        qty = float(payload.get("quantity") or payload.get("qty") or 0)
    except (ValueError, TypeError):
        qty = 0.0

    length = 0.0
    try:
        length = float(payload.get("length") or 0)
    except (ValueError, TypeError):
        length = 0.0

    status_raw = payload.get("status")
    status          = status_raw if status_raw is not None else None
    location_status = payload.get("location_status") or payload.get("loc_status") or "Active"

    # Inventory_Date: recording_date normalised to midnight (00:00:00)
    inventory_date = parse_recording_date(payload.get("recording_date"))

    created_by_str = str(user_input)

    # ── Open / borrow connection ─────────────────────────────────────────────
    _own_conn = shared_conn is None
    conn = get_connection() if _own_conn else shared_conn

    try:
        part_id     = resolve_part_id(part_input, conn=conn)   if part_input else None
        user_id     = resolve_user_id(user_input, conn=conn)   if user_input else None
        location_id = None
        if rack is not None and level is not None and bin_ is not None:
            location_id = resolve_location_id(rack, level, bin_, conn=conn)

        unresolved = []
        if part_id is None:
            unresolved.append({"field": "part_id", "input": part_input})
        if user_id is None:
            unresolved.append({"field": "user_id", "input": user_input})
        if location_id is None:
            unresolved.append({"field": "location_id", "input": {"rack": rack, "level": level, "bin": bin_}})

        if unresolved:
            return {"success": False, "reason": "unresolved_fields", "details": unresolved}

        # ── Write phase ──────────────────────────────────────────────────────
        for attempt in range(1, MAX_LOCK_RETRIES + 1):
            now = datetime.now()

            conn.autocommit = False
            inventory_log_id = None

            try:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO T_InventoryLog (
                        Inventory_Date, Part_ID, Location_ID, Length, Quantity,
                        Location_Status, DateCreated, CreatedBy, Status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (inventory_date, part_id, location_id, length, qty,
                     location_status, now, created_by_str, status)
                )
                cursor.execute("SELECT @@IDENTITY")
                identity_row = cursor.fetchone()
                if not identity_row or identity_row[0] is None:
                    raise RuntimeError("Failed to retrieve @@IDENTITY after T_InventoryLog insert.")
                inventory_log_id = int(identity_row[0])

                if force_fail:
                    raise RuntimeError("Simulated failure during inventory write.")

                conn.commit()
                return {"success": True, "inventory_log_id": inventory_log_id}

            except Exception as e:
                conn.rollback()

                rollback_verified = True
                if inventory_log_id:
                    try:
                        verify_cur = conn.cursor()
                        verify_cur.execute("SELECT ID FROM T_InventoryLog WHERE ID = ?", (inventory_log_id,))
                        if verify_cur.fetchone() is not None:
                            rollback_verified = False
                    except Exception:
                        rollback_verified = False

                if is_access_lock_error(e) and attempt < MAX_LOCK_RETRIES:
                    if _own_conn:
                        conn.close()
                        conn = get_connection()
                    print(
                        f"[LOCK RETRY] Inventory write attempt {attempt}/{MAX_LOCK_RETRIES} failed: {e}. "
                        f"Retrying in {RETRY_BACKOFF_SECONDS}s...",
                        file=sys.stderr
                    )
                    time.sleep(RETRY_BACKOFF_SECONDS)
                    continue

                return {
                    "success": False,
                    "reason": "write_error",
                    "error": str(e),
                    "rollback_verified": rollback_verified
                }

    finally:
        if _own_conn:
            try:
                conn.close()
            except Exception:
                pass
        else:
            _restore_autocommit(conn)


def update_inventory_transaction(inventory_log_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Edits an existing T_InventoryLog row (used by the app's "View Past
    Inventory" editor) — resolves the new part/location the same way a fresh
    write does, then updates Part_ID, Location_ID, Quantity and CreatedBy in
    place. The row's Inventory_Date and ID are never changed by an edit.

    Returns {"success": False, "reason": "not_found"} if no row has that ID,
    or {"success": False, "reason": "unresolved_fields", "details": [...]}
    if the new part/location can't be resolved.
    """
    part_input = payload.get("part") or payload.get("cbf_part_number")
    rack = payload.get("rack")
    level = payload.get("level")
    bin_ = payload.get("bin")

    qty = 0.0
    try:
        qty = float(payload.get("quantity") or 0)
    except (ValueError, TypeError):
        qty = 0.0

    created_by = payload.get("employee") or payload.get("employee_name") or ""

    conn = get_connection()
    try:
        part_id = resolve_part_id(part_input, conn=conn) if part_input else None
        location_id = (
            resolve_location_id(rack, level, bin_, conn=conn)
            if rack is not None and level is not None and bin_ is not None
            else None
        )

        unresolved = []
        if part_id is None:
            unresolved.append({"field": "part_id", "input": part_input})
        if location_id is None:
            unresolved.append({"field": "location_id", "input": {"rack": rack, "level": level, "bin": bin_}})
        if unresolved:
            return {"success": False, "reason": "unresolved_fields", "details": unresolved}

        cursor = conn.cursor()
        cursor.execute("SELECT ID FROM T_InventoryLog WHERE ID = ?", (inventory_log_id,))
        if cursor.fetchone() is None:
            return {"success": False, "reason": "not_found"}

        cursor.execute(
            """
            UPDATE T_InventoryLog
            SET Part_ID = ?, Location_ID = ?, Quantity = ?, CreatedBy = ?
            WHERE ID = ?
            """,
            (part_id, location_id, qty, str(created_by), inventory_log_id),
        )
        conn.commit()
        return {"success": True, "inventory_log_id": inventory_log_id}
    except Exception as e:
        conn.rollback()
        return {"success": False, "reason": "write_error", "error": str(e)}
    finally:
        conn.close()


def delete_inventory_transaction(inventory_log_id: int) -> bool:
    """Helper to clean up a test inventory log row from Access."""
    if not inventory_log_id:
        return False
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM T_InventoryLog WHERE ID = ?", (inventory_log_id,))
        conn.commit()
        return True
    except Exception as e:
        print(f"[ERROR] Failed to delete test Inventory Log ID {inventory_log_id}: {e}", file=sys.stderr)
        return False
    finally:
        conn.close()


_ts_detail_optional_cols: dict | None = None


def _timesheet_detail_optional_cols(conn) -> dict:
    """
    Which of the optional T_TimeSheetDetails columns exist in the target Access
    database. Cached per process.

    Status / Paid_Hours were added to the schema for the hours-banking feature,
    but some deployments' T_TimeSheetDetails predates that and never got the
    ALTER. Hard-coding them in the INSERT makes Access reject the whole write
    with "unknown field name: 'Status'", which parks every timesheet sync. So
    the writer asks the schema what it has and only writes columns that exist --
    the same absent-means-degrade approach app_users uses for its PIN columns.
    """
    global _ts_detail_optional_cols
    if _ts_detail_optional_cols is not None:
        return _ts_detail_optional_cols
    try:
        names = {r.column_name for r in conn.cursor().columns(table="T_TimeSheetDetails")}
        _ts_detail_optional_cols = {
            "Status": "Status" in names,
            "Paid_Hours": "Paid_Hours" in names,
        }
    except Exception:
        # If we cannot introspect, assume the columns are absent: writing fewer
        # columns is always accepted, writing a non-existent one is fatal.
        _ts_detail_optional_cols = {"Status": False, "Paid_Hours": False}
    return _ts_detail_optional_cols


_audit_cols_cache: dict = {}


def _audit_columns(conn, table: str) -> set:
    """Which of DateModified / ModifiedBy / CreatedBy a table has. Missing ones are skipped, never written (an unknown field name parks the whole write)."""
    if table in _audit_cols_cache:
        return _audit_cols_cache[table]
    try:
        names = {r.column_name for r in conn.cursor().columns(table=table)}
        found = {c for c in ("DateModified", "ModifiedBy", "CreatedBy", "DateCreated") if c in names}
    except Exception:
        found = set()
    _audit_cols_cache[table] = found
    return found


def _actor_id(payload: Dict[str, Any], fallback: Optional[int], conn=None) -> Optional[int]:
    """The Access contact id of whoever made the change; the employee themself when the payload does not say."""
    raw = payload.get("actor_contact_id")
    try:
        if raw is not None:
            return int(raw)
    except (TypeError, ValueError):
        pass
    name = payload.get("actor")
    if name and conn is not None:
        try:
            found = resolve_employee_contact_id(str(name), conn=conn)
            if found is not None:
                return int(found)
        except Exception:
            pass
    return fallback if not name else None


def reset_timesheet_schema_cache() -> None:
    """Tests / a post-migration restart re-probe T_TimeSheetDetails."""
    global _ts_detail_optional_cols
    _audit_cols_cache.clear()
    _ts_detail_optional_cols = None


def write_timesheet_transaction(
    payload: Dict[str, Any],
    shared_conn=None
) -> Dict[str, Any]:
    """
    Writes one employee-week of timesheet data into T_TimeSheetList (header)
    and T_TimeSheetDetails (one row per job/service-item line).

    Upsert, not append
    ------------------
    Unlike an MTO doc, a timesheet week is edited repeatedly - a worker saves
    Monday, comes back Thursday and saves again. So the week is keyed by
    EmpID_YY_WK ('2043_23_8' = {Employee_ID}_{YY}_{WEEKNUM}) and this function
    replaces the week wholesale: the header is updated in place if it exists,
    and that key's detail rows are deleted and re-inserted inside the same
    transaction. Appending would multiply a week's hours on every save.

    Migration 002 put a UNIQUE INDEX on T_TimeSheetList(EmpID_YY_WK), so the
    header lookup finds at most one row. Run it before relying on this writer.

    The week number is Excel's WEEKNUM(d, 1), not the ISO week - see
    Timesheet.weeks. Employee_ID resolves against T_Contacts, not T_AppUsers.

    shared_conn: same contract as write_mto_transaction - a borrowed connection
    is never closed here and has autocommit restored in the finally block.
    """
    from Timesheet.weeks import week_number, week_start as sunday_of, week_days

    employee_input = (
        payload.get("employee")
        or payload.get("employee_name")
        or payload.get("user")
    )
    week_input = payload.get("week_start") or payload.get("week")
    raw_entries = payload.get("entries")

    if not employee_input:
        return {"success": False, "reason": "unresolved_fields",
                "details": ["employee is required"]}
    # An emptied week (the worker cleared every line and saved) is a real edit:
    # the payload says so explicitly with clear_week, and the week's lines are
    # deleted. Without that flag an empty list is still a malformed payload.
    clear_week = bool(payload.get("clear_week"))
    if not isinstance(raw_entries, list) or (not raw_entries and not clear_week):
        return {"success": False, "reason": "invalid_payload",
                "details": ["entries must be a non-empty list"]}

    # Deliberately NOT parse_recording_date(): that helper falls back to today
    # for anything it cannot read, which is fine for a recording timestamp but
    # not here - the week is this record's primary key, so a typo'd date would
    # silently file a worker's hours against the current week instead.
    if isinstance(week_input, datetime):
        week_day = week_input.date()
    elif isinstance(week_input, date):
        week_day = week_input
    else:
        try:
            week_day = datetime.strptime(str(week_input).strip()[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return {"success": False, "reason": "invalid_payload",
                    "details": [f"week_start {week_input!r} is not a YYYY-MM-DD date"]}

    # Normalise to the Sunday that starts the week, whatever day was supplied.
    wk_start = sunday_of(week_day)
    wk_end = wk_start + timedelta(days=6)
    wk_no = week_number(wk_start)
    day_dates = week_days(wk_start)

    _own_conn = shared_conn is None
    conn = shared_conn if shared_conn is not None else get_connection()

    try:
        # -- Resolve phase (autocommit on, nothing written) -------------------
        _restore_autocommit(conn)
        unresolved: List[str] = []

        # Prefer the mapped T_Contacts id over guessing from the display name.
        # The workbook stores nicknames ("Les", "Frank T.") while T_Contacts
        # holds legal names ("Leslie T Gibbs", "Frank C Trevino"), so name
        # resolution failed for every real employee. migrations/003 records the
        # mapping once, owner-confirmed; the name lookup stays as a fallback
        # for callers that genuinely pass a full name (the API, tests).
        employee_id = payload.get("employee_contact_id")
        if employee_id is not None:
            try:
                employee_id = int(employee_id)
            except (TypeError, ValueError):
                employee_id = None
        if employee_id is None:
            # Owner-confirmed mapping first, then the name lookup. A payload
            # queued before the person was linked carries a null id, so this is
            # what lets Retry succeed once the client links them.
            employee_id = resolve_employee_contact_id(str(employee_input), conn=conn)
        if employee_id is None:
            # Owner-facing: this string is shown verbatim in the console's
            # queue table and was quoting a developer script path at whoever
            # read it. Say what is wrong and who can fix it, not how the repo
            # is laid out.
            unresolved.append(
                f"{employee_input} is not linked to a person in the Access "
                f"contact list, so their hours cannot be filed yet"
            )

        resolved_entries = []
        for idx, entry in enumerate(raw_entries, start=1):
            job = entry.get("job") or entry.get("project") or entry.get("job_name")
            item = entry.get("service_item") or entry.get("item")

            # T_TimeSheetDetails.Project_ID is a T_Contacts id, not a
            # T_ProjectManagement id — see resolve_job_contact_id.
            # Unknown jobs / service items are created in Access only when the owner has
            # switched TS_AUTO_PROVISION on (off by default: Access is the source of truth
            # for these lists, and a typo must not become a permanent record).
            auto = bool(config.TS_AUTO_PROVISION)
            project_id = (
                resolve_job_contact_id(str(job), conn=conn, auto_provision=auto)
                if job else None
            )
            if project_id is None:
                unresolved.append(
                    f"line {idx}: job '{job}' is not in the Access job list"
                    + (" and could not be created" if auto else "")
                )

            service_item_id = (
                resolve_service_item_id(str(item), conn=conn, auto_provision=auto)
                if item else None
            )
            if service_item_id is None:
                unresolved.append(
                    f"line {idx}: service item '{item}' is not in the Access timesheet list"
                    + (" and could not be created" if auto else "")
                )

            hours = []
            for day in ("sun", "mon", "tue", "wed", "thu", "fri", "sat"):
                raw = entry.get(day, 0) or 0
                try:
                    hours.append(float(raw))
                except (TypeError, ValueError):
                    unresolved.append(f"entry {idx}: {day} value {raw!r} is not a number")
                    hours.append(0.0)

            raw_status = str(entry.get("status") or "").strip()
            if raw_status.lower() == "bank":
                status = "Bank"
            elif raw_status.lower() == "pay":
                status = "Pay"
            else:
                # Timesheet workflow statuses ('submitted', 'draft', etc.) or blanks
                # are standard hours in Access, not banked-hours modifiers.
                status = ""

            paid_hours = entry.get("paid_hours")
            if paid_hours is not None:
                try:
                    paid_hours = float(paid_hours)
                except (TypeError, ValueError):
                    unresolved.append(f"entry {idx}: paid_hours {paid_hours!r} is not a number")
                    paid_hours = None

            resolved_entries.append({
                "project_id": project_id,
                "service_item_id": service_item_id,
                "hours": hours,
                # Activity_Total is recomputed rather than trusted from the
                # payload: existing Access rows have totals that disagree with
                # their own day columns (ID 22 sums to 6 but stores 28).
                "total": round(sum(hours), 2),
                "notes": entry.get("notes") or "",
                "status": status,
                "paid_hours": paid_hours,
            })

        if unresolved:
            return {"success": False, "reason": "unresolved_fields", "details": unresolved}

        # Which optional columns the target schema actually has (see helper).
        opt_cols = _timesheet_detail_optional_cols(conn)
        has_status = opt_cols["Status"]
        has_paid = opt_cols["Paid_Hours"]

        # Refuse to silently drop banked-hours data on a schema that cannot store
        # it. A blank status (the overwhelming common case) needs no column, so
        # this only trips when someone actually banked/paid hours.
        if not has_status and any(e["status"] for e in resolved_entries):
            return {
                "success": False,
                "reason": "unresolved_fields",
                "details": [
                    "This week has Bank/Pay status lines, but the Access "
                    "T_TimeSheetDetails table has no Status column. Add a Status "
                    "(Short Text) column in Access, or clear the Bank/Pay status "
                    "on those lines."
                ],
            }

        key = f"{employee_id}_{wk_start.strftime('%y')}_{wk_no}"
        header_notes = payload.get("notes") or ""
        # CreatedBy / ModifiedBy hold the Access contact ID of the person, not a typed name: whoever first filed the week
        # is its creator for good, and whoever saved it last (the worker, or a manager editing for them) is the modifier.
        actor_id = _actor_id(payload, employee_id, conn=conn)
        who = str(actor_id) if actor_id is not None else str(payload.get("actor") or employee_id)
        detail_audit = _audit_columns(conn, "T_TimeSheetDetails")

        # -- Write phase ------------------------------------------------------
        reseeded = False
        for attempt in range(1, MAX_LOCK_RETRIES + 1):
            now = datetime.now()
            conn.autocommit = False
            detail_ids: List[int] = []

            try:
                cursor = conn.cursor()

                existing = cursor.execute(
                    "SELECT ID, CreatedBy, DateCreated FROM T_TimeSheetList WHERE EmpID_YY_WK = ?", (key,)
                ).fetchone()
                created_by, created_at = who, now

                if existing:
                    header_id = int(existing[0])
                    # The week keeps the creator and creation time it was first filed with.
                    if existing[1] not in (None, ""):
                        created_by = str(existing[1])
                    if existing[2] is not None:
                        created_at = existing[2]
                    cursor.execute(
                        "UPDATE T_TimeSheetList SET Employee_ID = ?, Wk_St_Date = ?, "
                        "Wk_End_Date = ?, Dt_Year = ?, Dt_Week = ?, Notes = ?, "
                        "DateModified = ?, ModifiedBy = ?, CreatedBy = ? WHERE ID = ?",
                        (employee_id, wk_start, wk_end, int(wk_start.strftime("%y")),
                         wk_no, header_notes, now, who, created_by, header_id),
                    )
                else:
                    cursor.execute(
                        "INSERT INTO T_TimeSheetList (EmpID_YY_WK, Employee_ID, "
                        "Wk_St_Date, Wk_End_Date, Dt_Year, Dt_Week, Notes, "
                        "DateCreated, CreatedBy) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (key, employee_id, wk_start, wk_end,
                         int(wk_start.strftime("%y")), wk_no, header_notes, now, created_by),
                    )
                    identity_row = cursor.execute("SELECT @@IDENTITY").fetchone()
                    if not identity_row or identity_row[0] is None:
                        raise RuntimeError(
                            "Failed to retrieve @@IDENTITY after T_TimeSheetList insert."
                        )
                    header_id = int(identity_row[0])

                # Replace the week's lines wholesale - see the docstring.
                cursor.execute("DELETE FROM T_TimeSheetDetails WHERE EmpID_YY_WK = ?", (key,))

                # Column list built to match the target schema: Status /
                # Paid_Hours are included only when the table actually has them,
                # so a pre-banking-feature T_TimeSheetDetails no longer rejects
                # the whole write. Column order and value order are kept in
                # lockstep as the optional columns are appended.
                detail_cols = [
                    "EmpID_YY_WK", "Employee_ID", "Project_ID", "ServiceItem_ID", "Notes",
                    "Time_Sunday", "Time_Monday", "Time_Tuesday", "Time_Wednesday",
                    "Time_Thursday", "Time_Friday", "Time_Saturday", "Activity_Total",
                    "Wk_St_Date", "Wk_End_Date", "Dt_Year", "Dt_Week",
                    "Date_Sunday", "Date_Monday", "Date_Tuesday", "Date_Wednesday",
                    "Date_Thursday", "Date_Friday", "Date_Saturday",
                ]
                if has_status:
                    detail_cols.append("Status")
                if has_paid:
                    detail_cols.append("Paid_Hours")
                detail_cols += ["DateCreated", "CreatedBy"]
                if "DateModified" in detail_audit and "ModifiedBy" in detail_audit:
                    detail_cols += ["DateModified", "ModifiedBy"]

                insert_detail_sql = (
                    "INSERT INTO T_TimeSheetDetails (" + ", ".join(detail_cols) + ") "
                    "VALUES (" + ", ".join(["?"] * len(detail_cols)) + ")"
                )
                for e in resolved_entries:
                    values = [
                        key, employee_id, e["project_id"], e["service_item_id"],
                        e["notes"],
                        e["hours"][0], e["hours"][1], e["hours"][2], e["hours"][3],
                        e["hours"][4], e["hours"][5], e["hours"][6], e["total"],
                        wk_start, wk_end, str(wk_start.strftime("%y")), wk_no,
                        day_dates[0], day_dates[1], day_dates[2], day_dates[3],
                        day_dates[4], day_dates[5], day_dates[6],
                    ]
                    if has_status:
                        values.append(e["status"])
                    if has_paid:
                        values.append(e["paid_hours"])
                    values += [created_at, created_by]
                    if "DateModified" in detail_audit and "ModifiedBy" in detail_audit:
                        values += [now, who] if existing else [None, None]       # "modified" is filled by an edit, not by the first save
                    cursor.execute(insert_detail_sql, values)
                    det_identity = cursor.execute("SELECT @@IDENTITY").fetchone()
                    if det_identity and det_identity[0] is not None:
                        detail_ids.append(int(det_identity[0]))

                conn.commit()
                # ODBC refuses to change SQL_ATTR_AUTOCOMMIT while a statement
                # handle is open (HY011), and _restore_autocommit swallows that
                # failure - which left a borrowed connection stuck mid-
                # transaction and made the NEXT call to this function fail.
                # Close the cursor before the finally block touches autocommit.
                cursor.close()
                return {
                    "success": True,
                    "timesheet_key": key,
                    "header_id": header_id,
                    "detail_ids": detail_ids,
                    "replaced": bool(existing),
                }

            except Exception as e:
                try:
                    cursor.close()
                except Exception:
                    pass
                conn.rollback()

                rollback_verified = True
                try:
                    verify_cur = conn.cursor()
                    verify_cur.execute(
                        "SELECT COUNT(*) FROM T_TimeSheetDetails WHERE EmpID_YY_WK = ?",
                        (key,),
                    )
                    # A failed replace must leave the previous rows in place, and
                    # a failed first write must leave none. Either way the count
                    # must not equal the half-written set this attempt built.
                    if detail_ids and verify_cur.fetchval() == len(detail_ids):
                        rollback_verified = False
                    verify_cur.close()
                except Exception:
                    rollback_verified = False

                if is_duplicate_key_error(e) and not reseeded and attempt < MAX_LOCK_RETRIES:
                    reseeded = True
                    reseed_autonumbers(conn, ("T_TimeSheetList", "T_TimeSheetDetails"))
                    continue

                if is_access_lock_error(e) and attempt < MAX_LOCK_RETRIES:
                    if _own_conn:
                        conn.close()
                        conn = get_connection()
                    print(
                        f"[LOCK RETRY] timesheet write attempt {attempt}/"
                        f"{MAX_LOCK_RETRIES} failed for {key}: {e}. "
                        f"Retrying in {RETRY_BACKOFF_SECONDS}s...",
                        file=sys.stderr,
                    )
                    time.sleep(RETRY_BACKOFF_SECONDS)
                    continue

                return {
                    "success": False,
                    "reason": "write_error",
                    "error": str(e),
                    "rollback_verified": rollback_verified,
                }

    finally:
        if _own_conn:
            try:
                conn.close()
            except Exception:
                pass
        else:
            _restore_autocommit(conn)


# ── clock punches ────────────────────────────────────────────────────────────

# Access stores a time-of-day as a fraction on this base date; the client's own
# T_EmployeeClocking rows (form-entered) use exactly that shape.
_ACCESS_TIME_BASE = datetime(1899, 12, 30)


def _time_of_day(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return _ACCESS_TIME_BASE.replace(hour=dt.hour, minute=dt.minute, second=dt.second)


def _parse_iso(raw: Any) -> Optional[datetime]:
    if raw in (None, ""):
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None)
    return datetime.fromisoformat(str(raw)).replace(tzinfo=None)


def write_clock_transaction(
    payload: Dict[str, Any],
    shared_conn=None,
) -> Dict[str, Any]:
    """
    Files one employee-day of clock data into Access.

    Two tables, on purpose (the client asked for both, and the Access forms read
    the second):

      T_TimeSheetClocking  the Hub's canonical punch row. Full datetimes,
                           Duration in hours (lunch already deducted).
      T_EmployeeClocking   the client's original table. Kept in ITS convention:
                           Clock-In / Clock-Out are time-of-day on the Access
                           zero date and Time_Worked is a fraction of a day, so
                           the existing Access forms and reports keep working.

    Upsert, not append: the Hub keeps one punch row per person per day (clock-in
    at 7:00, clock-out at 15:30 is the SAME row), so this replaces the day rather
    than adding another. That also makes a retry after a lock harmless.

    The employee resolves exactly like a timesheet: the owner-confirmed
    contact mapping first, then the name lookup. Never guessed.
    """
    from Timesheet.weeks import week_number, week_year

    employee_input = payload.get("employee") or payload.get("employee_name")
    if not employee_input:
        return {"success": False, "reason": "unresolved_fields",
                "details": ["employee is required"]}

    try:
        work_date = datetime.strptime(str(payload.get("work_date"))[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return {"success": False, "reason": "invalid_payload",
                "details": [f"work_date {payload.get('work_date')!r} is not a YYYY-MM-DD date"]}

    try:
        clock_in = _parse_iso(payload.get("clock_in"))
        clock_out = _parse_iso(payload.get("clock_out"))
    except ValueError as e:
        return {"success": False, "reason": "invalid_payload", "details": [str(e)]}
    delete = bool(payload.get("delete"))
    if clock_in is None and clock_out is None and not delete:
        return {"success": False, "reason": "invalid_payload",
                "details": ["a punch needs a clock_in or a clock_out"]}

    raw_duration = payload.get("duration")
    try:
        duration = None if raw_duration is None else float(raw_duration)
    except (TypeError, ValueError):
        return {"success": False, "reason": "invalid_payload",
                "details": [f"duration {raw_duration!r} is not a number"]}
    lunch = not bool(payload.get("no_lunch"))

    _own_conn = shared_conn is None
    conn = shared_conn if shared_conn is not None else get_connection()
    try:
        _restore_autocommit(conn)

        employee_id = payload.get("employee_contact_id")
        try:
            employee_id = int(employee_id) if employee_id is not None else None
        except (TypeError, ValueError):
            employee_id = None
        if employee_id is None:
            employee_id = resolve_employee_contact_id(str(employee_input), conn=conn)
        if employee_id is None:
            return {"success": False, "reason": "unresolved_fields",
                    "details": [f"{employee_input} is not linked to a person in the Access "
                                f"contact list, so their clock cannot be filed yet"]}

        day = datetime(work_date.year, work_date.month, work_date.day)
        actor_id = _actor_id(payload, employee_id, conn=conn)
        clock_audit = _audit_columns(conn, "T_TimeSheetClocking")
        iso_year, wk = week_year(work_date), week_number(work_date)
        # T_EmployeeClocking.Time_Worked is days; the Hub's duration is hours.
        time_worked = None if duration is None else duration / 24.0

        for attempt in range(1, MAX_LOCK_RETRIES + 1):
            now = datetime.now()
            conn.autocommit = False
            try:
                cur = conn.cursor()

                if delete:
                    # The day's punch was moved or removed in the Hub; take it
                    # out of both Access tables so they do not keep a stale day.
                    cur.execute("DELETE FROM T_TimeSheetClocking WHERE Employee_ID = ? AND Dt_Date = ?",
                                (employee_id, day))
                    cur.execute("DELETE FROM T_EmployeeClocking WHERE Employee_ID = ? AND Clock_Date = ?",
                                (employee_id, day))
                    conn.commit()
                    cur.close()
                    return {"success": True, "clock_id": None, "employee_id": employee_id,
                            "deleted": True}

                row = cur.execute(
                    "SELECT ID FROM T_TimeSheetClocking WHERE Employee_ID = ? AND Dt_Date = ? "
                    "ORDER BY ID", (employee_id, day)
                ).fetchone()
                replaced = bool(row)
                if row:
                    clocking_id = int(row[0])
                    cur.execute(
                        "UPDATE T_TimeSheetClocking SET Dt_Year = ?, Dt_Week = ?, Clock_In = ?, "
                        "Clock_Out = ?, Lunch = ?, Duration = ?, DateModified = ?"
                        + (", ModifiedBy = ?" if actor_id is not None and "ModifiedBy" in clock_audit else "") + " WHERE ID = ?",
                        (iso_year, wk, clock_in, clock_out, lunch, duration, now)
                        + ((actor_id,) if actor_id is not None and "ModifiedBy" in clock_audit else ()) + (clocking_id,),
                    )
                else:
                    with_ids = actor_id is not None and "CreatedBy" in clock_audit and "ModifiedBy" in clock_audit
                    cur.execute(
                        "INSERT INTO T_TimeSheetClocking (Employee_ID, Dt_Year, Dt_Week, Dt_Date, "
                        "Clock_In, Clock_Out, Lunch, Duration, DateCreated, DateModified"
                        + (", CreatedBy, ModifiedBy" if with_ids else "") + ") "
                        "VALUES (?,?,?,?,?,?,?,?,?,?" + (",?,?" if with_ids else "") + ")",
                        (employee_id, iso_year, wk, day, clock_in, clock_out, lunch,
                         duration, now, now) + ((actor_id, actor_id) if with_ids else ()),
                    )
                    clocking_id = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])

                row = cur.execute(
                    "SELECT ID FROM T_EmployeeClocking WHERE Employee_ID = ? AND Clock_Date = ? "
                    "ORDER BY ID", (employee_id, day)
                ).fetchone()
                if row:
                    emp_clock_id = int(row[0])
                    cur.execute(
                        "UPDATE T_EmployeeClocking SET [Clock-In] = ?, [Clock-Out] = ?, "
                        "Time_Worked = ? WHERE ID = ?",
                        (_time_of_day(clock_in), _time_of_day(clock_out), time_worked, emp_clock_id),
                    )
                else:
                    cur.execute(
                        "INSERT INTO T_EmployeeClocking (Employee_ID, Clock_Date, [Clock-In], "
                        "[Clock-Out], Time_Worked) VALUES (?,?,?,?,?)",
                        (employee_id, day, _time_of_day(clock_in), _time_of_day(clock_out),
                         time_worked),
                    )
                    emp_clock_id = int(cur.execute("SELECT @@IDENTITY").fetchone()[0])

                conn.commit()
                cur.close()
                return {
                    "success": True,
                    "clock_id": clocking_id,
                    "employee_clock_id": emp_clock_id,
                    "employee_id": employee_id,
                    "replaced": replaced,
                }
            except Exception as e:
                try:
                    cur.close()
                except Exception:
                    pass
                conn.rollback()
                if is_access_lock_error(e) and attempt < MAX_LOCK_RETRIES:
                    if _own_conn:
                        conn.close()
                        conn = get_connection()
                    print(f"[LOCK RETRY] clock write attempt {attempt}/{MAX_LOCK_RETRIES} "
                          f"failed for {employee_input} {work_date}: {e}. "
                          f"Retrying in {RETRY_BACKOFF_SECONDS}s...", file=sys.stderr)
                    time.sleep(RETRY_BACKOFF_SECONDS)
                    continue
                return {"success": False, "reason": "write_error", "error": str(e)}
    finally:
        if _own_conn:
            try:
                conn.close()
            except Exception:
                pass
        else:
            _restore_autocommit(conn)
