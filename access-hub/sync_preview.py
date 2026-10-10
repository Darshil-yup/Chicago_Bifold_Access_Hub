import json
import sys
import re
import ast
import argparse
from typing import Dict, Any, List, Optional, Union

import config
from database import get_db_connection
from resolvers import (
    resolve_part_id,
    resolve_user_id,
    resolve_employee_id,
    resolve_employee_contact_id,
    resolve_job_contact_id,
    resolve_service_item_id,
    resolve_project_id,
    resolve_location_id,
)

TARGET_TABLE_MAP = {
    "mto": "T_MTODocDetails",
    "receiving": "T_PurchaseDocDetails",
    # 'requisition' is routed through write_mto_transaction() by sync_runner, so it
    # lands in the MTO tables — not the purchasing tables.
    "requisition": "T_MTODocDetails",
    "inventory": "T_InventoryLog",
    "timesheet": "T_TimeSheetDetails",
}

def parse_payload_string(payload: str) -> dict:
    """Robustly parses payload string into a dictionary across different OS shell quote styles."""
    if not isinstance(payload, str):
        return payload or {}
    
    # 1. Try standard JSON parsing. JSON's top level may legitimately be a
    #    string, list or number, and every caller here indexes the result like
    #    a dict — one such row used to raise AttributeError out of the whole
    #    dashboard handler, blanking the entire queue view over a single
    #    malformed payload. Only a JSON object is accepted as a payload.
    try:
        val = json.loads(payload)
        if isinstance(val, dict):
            return val
    except Exception:
        pass

    # 2. Try ast.literal_eval
    try:
        val = ast.literal_eval(payload)
        if isinstance(val, dict):
            return val
    except Exception:
        pass

    # 3. Fallback: Parse key-value pairs from shell string (e.g. {part: CBF-101, employee: Sunil})
    pairs = re.findall(r'(\w+)\s*:\s*([^,}]+)', payload)
    if pairs:
        result = {}
        for k, v in pairs:
            v_clean = v.strip().strip('"').strip("'")
            result[k.strip()] = v_clean
        return result

    return {"raw_string": payload}

def preview_transaction(
    transaction_type: str,
    payload: Union[dict, str],
    employee_name: Optional[str] = None,
    shared_conn=None
) -> dict:
    """
    Simulates resolution for a pending transaction without writing to Access.
    Returns a structured dictionary indicating resolved/unresolved fields and success status.

    shared_conn: optional caller-owned pyodbc connection. If provided, it is passed
                 to every resolve_*() call to eliminate per-resolver connection overhead.
    """
    if isinstance(payload, str):
        payload_dict = parse_payload_string(payload)
    else:
        payload_dict = payload or {}

    ttype_lower = (transaction_type or "").lower().strip()
    target_table = TARGET_TABLE_MAP.get(ttype_lower, f"T_{ttype_lower.capitalize()}")

    # Extract inputs from payload
    part_input = (
        payload_dict.get("part")
        or payload_dict.get("cbf_part_number")
        or payload_dict.get("cbf_part_no")
        or payload_dict.get("item_code")
        or payload_dict.get("part_no")
    )

    employee_input = (
        payload_dict.get("employee")
        or payload_dict.get("employee_name")
        or payload_dict.get("user")
        or payload_dict.get("created_by")
        or employee_name
    )

    project_input = (
        payload_dict.get("project")
        or payload_dict.get("project_id")
        or payload_dict.get("inquiry_id")
    )

    location_input = (
        payload_dict.get("location")
        or payload_dict.get("location_id")
        or payload_dict.get("rack")
    )

    resolved_fields: Dict[str, Dict[str, Any]] = {}
    unresolved_fields: List[str] = []
    # Plain-sentence version of unresolved_fields, for the console. Populated
    # by the timesheet branch; other types fall back to the stored last_error.
    blockers: List[str] = []

    # Resolution logic based on transaction_type
    if ttype_lower in ("mto", "requisition"):
        # Employee resolution (required)
        resolved_user = resolve_user_id(employee_input, conn=shared_conn) if employee_input else None
        resolved_fields["user_id"] = {"input": employee_input, "resolved": resolved_user}
        if resolved_user is None:
            unresolved_fields.append("user_id")

        # Project resolution (required)
        resolved_proj = resolve_project_id(project_input, conn=shared_conn) if project_input is not None else None
        resolved_fields["project_id"] = {"input": project_input, "resolved": resolved_proj}
        if resolved_proj is None:
            unresolved_fields.append("project_id")

        # Items resolution
        raw_items = payload_dict.get("items")
        if raw_items is None or not isinstance(raw_items, list):
            if part_input:
                raw_items = [{"part": part_input}]
            else:
                raw_items = []

        if not raw_items:
            unresolved_fields.append("items")
        else:
            for idx, item in enumerate(raw_items):
                item_part = (
                    item.get("part")
                    or item.get("cbf_part_number")
                    or item.get("cbf_part_no")
                    or item.get("item_code")
                    or item.get("part_no")
                ) if isinstance(item, dict) else str(item)

                resolved_item_part = resolve_part_id(item_part, conn=shared_conn) if item_part else None
                key = f"item_{idx}_part_id"
                resolved_fields[key] = {"input": item_part, "resolved": resolved_item_part}
                if resolved_item_part is None:
                    unresolved_fields.append(key)

            # If single item and top-level part was provided, also map part_id for backwards compatibility
            if len(raw_items) == 1 and part_input and "part_id" not in resolved_fields:
                resolved_fields["part_id"] = resolved_fields["item_0_part_id"]

    elif ttype_lower == "receiving":
        # DocType resolution (defaults to 6 - Vendor Packing List)
        doc_type_raw = payload_dict.get("doc_type_id") or payload_dict.get("doctype_id") or payload_dict.get("doc_type")
        doc_type_id = 6
        if doc_type_raw is not None:
            try:
                doc_type_id = int(doc_type_raw)
            except (ValueError, TypeError):
                pass
        resolved_fields["doc_type_id"] = {"input": doc_type_raw if doc_type_raw is not None else "default(6)", "resolved": doc_type_id}

        # Employee resolution
        resolved_user = resolve_user_id(employee_input, conn=shared_conn) if employee_input else None
        resolved_fields["user_id"] = {"input": employee_input, "resolved": resolved_user}
        if resolved_user is None:
            unresolved_fields.append("user_id")

        # Project resolution (if specified)
        if project_input is not None:
            resolved_proj = resolve_project_id(project_input, conn=shared_conn)
            resolved_fields["project_id"] = {"input": project_input, "resolved": resolved_proj}
            if resolved_proj is None:
                unresolved_fields.append("project_id")

        # Items resolution
        raw_items = payload_dict.get("items")
        if raw_items is None or not isinstance(raw_items, list):
            if part_input:
                raw_items = [{"part": part_input}]
            else:
                raw_items = []

        if not raw_items:
            unresolved_fields.append("items")
        else:
            for idx, item in enumerate(raw_items):
                item_part = (
                    item.get("part")
                    or item.get("cbf_part_number")
                    or item.get("cbf_part_no")
                    or item.get("item_code")
                    or item.get("part_no")
                ) if isinstance(item, dict) else str(item)

                resolved_item_part = resolve_part_id(item_part, conn=shared_conn) if item_part else None
                key = f"item_{idx}_part_id"
                resolved_fields[key] = {"input": item_part, "resolved": resolved_item_part}
                if resolved_item_part is None:
                    unresolved_fields.append(key)

            # If single item and top-level part was provided, also map part_id for backwards compatibility
            if len(raw_items) == 1 and part_input and "part_id" not in resolved_fields:
                resolved_fields["part_id"] = resolved_fields["item_0_part_id"]

    elif ttype_lower == "inventory":
        # Part resolution
        resolved_part = resolve_part_id(part_input, conn=shared_conn) if part_input else None
        resolved_fields["part_id"] = {"input": part_input, "resolved": resolved_part}
        if resolved_part is None:
            unresolved_fields.append("part_id")

        # Employee resolution
        resolved_user = resolve_user_id(employee_input, conn=shared_conn) if employee_input else None
        resolved_fields["user_id"] = {"input": employee_input, "resolved": resolved_user}
        if resolved_user is None:
            unresolved_fields.append("user_id")

        # Location resolution
        rack = payload_dict.get("rack") or payload_dict.get("location_rack")
        level = payload_dict.get("level") or payload_dict.get("location_level")
        bin_ = payload_dict.get("bin") or payload_dict.get("bin_") or payload_dict.get("location_bin")
        loc = payload_dict.get("location")
        if isinstance(loc, dict):
            if rack is None:
                rack = loc.get("rack")
            if level is None:
                level = loc.get("level")
            if bin_ is None:
                bin_ = loc.get("bin") or loc.get("bin_")

        if rack is not None and level is not None and bin_ is not None:
            resolved_loc = resolve_location_id(rack, level, bin_, conn=shared_conn)
            resolved_fields["location_id"] = {"input": {"rack": rack, "level": level, "bin": bin_}, "resolved": resolved_loc}
            if resolved_loc is None:
                unresolved_fields.append("location_id")
        elif loc is not None:
            resolved_fields["location_id"] = {"input": loc, "resolved": None}
            unresolved_fields.append("location_id")
    elif ttype_lower == "timesheet":
        # Mirrors write_timesheet_transaction. Without this branch a timesheet
        # fell through to the generic fallback below, which resolves the
        # employee with resolve_user_id (T_AppUsers) — the wrong directory
        # entirely. The console then told the owner the problem was "user_id"
        # while the real sync was failing on the contact link, the job or the
        # service item. A preview that disagrees with the writer is worse than
        # no preview: it sends someone to fix the wrong thing.
        entries = payload_dict.get("entries")
        entries = entries if isinstance(entries, list) else []

        contact_id = payload_dict.get("employee_contact_id")
        if contact_id is None and employee_input:
            # Same lookup the writer uses, mapping included — a preview
            # that resolves the employee differently is worse than none.
            contact_id = resolve_employee_contact_id(str(employee_input), conn=shared_conn)
        resolved_fields["employee_contact_id"] = {
            "input": employee_input, "resolved": contact_id,
        }
        if contact_id is None:
            unresolved_fields.append("employee_contact_id")
            # Field names are what the console matches on; this is what it
            # shows the owner. Worded like the sync's own failure summary so a
            # re-checked row does not appear to describe a different problem
            # from the one the last attempt reported.
            blockers.append(
                f"{employee_input or 'This employee'} is not linked to a person "
                "in the Access contact list, so their hours cannot be filed yet"
            )

        for idx, entry in enumerate(entries, start=1):
            if not isinstance(entry, dict):
                continue
            job = entry.get("job") or entry.get("project") or entry.get("job_name")
            item = entry.get("service_item") or entry.get("item")

            job_id = resolve_job_contact_id(job, conn=shared_conn) if job else None
            resolved_fields[f"line {idx} job"] = {"input": job, "resolved": job_id}
            if job_id is None and job and config.TS_AUTO_PROVISION:
                resolved_fields[f"line {idx} job"]["note"] = "will be created in Access"
            elif job_id is None:
                unresolved_fields.append(f"line {idx} job")
                blockers.append(f"line {idx}: job '{job}' is not in the Access job list")

            item_id = resolve_service_item_id(str(item), conn=shared_conn) if item else None
            resolved_fields[f"line {idx} service item"] = {"input": item, "resolved": item_id}
            if item_id is None and item and config.TS_AUTO_PROVISION:
                resolved_fields[f"line {idx} service item"]["note"] = "will be created in Access"
            elif item_id is None:
                unresolved_fields.append(f"line {idx} service item")
                blockers.append(
                    f"line {idx}: service item '{item}' does not exist in the "
                    "Access timesheet list"
                )

    else:
        # Generic fallback resolution
        if part_input is not None:
            res = resolve_part_id(part_input, conn=shared_conn)
            resolved_fields["part_id"] = {"input": part_input, "resolved": res}
            if res is None:
                unresolved_fields.append("part_id")
        if employee_input is not None:
            res = resolve_user_id(employee_input, conn=shared_conn)
            resolved_fields["user_id"] = {"input": employee_input, "resolved": res}
            if res is None:
                unresolved_fields.append("user_id")

    would_succeed = len(unresolved_fields) == 0

    return {
        "transaction_type": transaction_type,
        "target_table": target_table,
        "resolved_fields": resolved_fields,
        "unresolved_fields": unresolved_fields,
        "blockers": blockers,
        "would_succeed": would_succeed,
        "raw_payload": payload_dict
    }

def preview_all_pending():
    """
    Pulls all unsynced rows from the SQLite pending queue and runs preview_transaction on each.
    Uses ONE shared Access connection across all rows to avoid connection churn.
    Prints a detailed summary report.
    """
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "SELECT * FROM pending_transactions "
            "WHERE status IN ('pending', 'needs_review') "
            "ORDER BY created_at DESC, id DESC"
        )
        rows = cursor.fetchall()

        print("\n==================================================")
        print(f"DRY-RUN SYNC PREVIEW REPORT ({len(rows)} Unsynced Pending Transactions)")
        print("==================================================\n")

        if not rows:
            print("No pending unsynced transactions found in SQLite queue.")
            print("==================================================\n")
            return

        total_count = len(rows)
        succeed_count = 0
        failed_count = 0
        previews = []

        # Open ONE shared Access connection for the batch
        access_conn = None
        try:
            from access_bridge_test import get_connection as get_access_connection
            access_conn = get_access_connection()
        except Exception as e:
            print(f"[PREVIEW] Warning: Could not open shared Access connection: {e}", file=sys.stderr)
            access_conn = None

        try:
            for row in rows:
                row_id = row["id"]
                ttype = row["transaction_type"]
                emp_name = row["employee_name"]
                raw_payload = row["payload"]

                preview = preview_transaction(ttype, raw_payload, employee_name=emp_name, shared_conn=access_conn)
                preview["queue_id"] = row_id
                previews.append(preview)

                if preview["would_succeed"]:
                    succeed_count += 1
                else:
                    failed_count += 1
        finally:
            if access_conn:
                try:
                    access_conn.close()
                except Exception:
                    pass

        # Summary Header
        print(f"Total Unsynced Transactions: {total_count}")
        print(f"Would Succeed:               {succeed_count}")
        print(f"Unresolved / Would Fail:    {failed_count}")
        print("-" * 50)

        # Detailed Breakdown
        for prev in previews:
            qid = prev["queue_id"]
            ttype = prev["transaction_type"]
            table = prev["target_table"]
            status_str = "[WOULD SUCCEED]" if prev["would_succeed"] else "[UNRESOLVED FIELDS]"

            print(f"Queue ID #{qid} | Type: {ttype} -> Target Table: [{table}] | Status: {status_str}")
            print(f"  Resolved Fields:")
            for fname, valinfo in prev["resolved_fields"].items():
                print(f"    - {fname}: Input='{valinfo['input']}' => Resolved ID={valinfo['resolved']}")
            
            if prev["unresolved_fields"]:
                print(f"  Unresolved Fields: {', '.join(prev['unresolved_fields'])}")
            print("-" * 50)

        print("==================================================\n")

    finally:
        conn.close()

def main():
    parser = argparse.ArgumentParser(
        description="Dry-Run Sync Preview Tool for Access Hub Pending Transactions"
    )
    parser.add_argument(
        "--transaction-type",
        type=str,
        help="Transaction type: 'mto', 'receiving', 'requisition', or 'inventory'"
    )
    parser.add_argument(
        "--payload",
        type=str,
        help="JSON payload string to preview"
    )
    parser.add_argument(
        "--employee-name",
        type=str,
        help="Optional employee name if not present in payload"
    )
    parser.add_argument(
        "--preview-all",
        action="store_true",
        help="Pull and preview all unsynced transactions from the SQLite pending queue"
    )

    args = parser.parse_args()

    if args.preview_all:
        preview_all_pending()
        return

    if args.transaction_type and args.payload:
        result = preview_transaction(
            transaction_type=args.transaction_type,
            payload=args.payload,
            employee_name=args.employee_name
        )
        print(json.dumps(result, indent=2))
        return

    parser.print_help()

if __name__ == "__main__":
    main()
