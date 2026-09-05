import sys
import time
from datetime import datetime
from typing import Dict, Any, List, Optional

from access_bridge_test import get_connection
from resolvers import resolve_part_id, resolve_user_id, resolve_project_id, resolve_location_id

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
