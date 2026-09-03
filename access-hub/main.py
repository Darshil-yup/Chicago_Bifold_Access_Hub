import json
import logging
import sys
import threading
import time
from datetime import datetime, timezone
from typing import List, Optional
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from contextlib import asynccontextmanager

import config
from database import init_db, get_db_connection
from schemas import TransactionCreate, TransactionResponse, HeartbeatRequest
from sync_preview import preview_transaction
from sync_runner import sync_all_pending
from access_bridge_test import is_access_file_locked, get_connection as get_access_connection
from mirror.routes import router as mirror_router
from mirror.refresh import refresh_all

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("hub")

_mirror_thread: Optional[threading.Thread] = None


def _mirror_refresh_loop():
    """Initial mirror refresh, then repeat every MIRROR_REFRESH_SECONDS. Daemon."""
    interval = max(30, config.MIRROR_REFRESH_SECONDS)
    while True:
        try:
            result = refresh_all()
            if result.get("errors"):
                log.warning("mirror refresh had errors: %s", result["errors"])
            else:
                log.info("mirror refreshed: parts=%s projects=%s",
                         result.get("parts"), result.get("projects"))
        except Exception as e:  # noqa: BLE001 - never let the loop die
            log.warning("mirror refresh loop error: %s", e)
        time.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize DB on application startup
    init_db()
    global _mirror_thread
    if config.MIRROR_REFRESH_SECONDS > 0 and _mirror_thread is None:
        _mirror_thread = threading.Thread(
            target=_mirror_refresh_loop, name="mirror-refresh", daemon=True
        )
        _mirror_thread.start()
    yield

app = FastAPI(
    title="Access Hub - Pending Transaction Queue",
    description="Standalone microservice for durably storing pending transactions prior to sync.",
    version="1.0.0",
    lifespan=lifespan
)

# CORS — allow_origins=["*"] is acceptable here because the hub is a local-network
# dev tool that never faces the public internet. Narrow to specific origins (e.g.
# the Expo dev server URL) if this service is ever exposed beyond the LAN.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(mirror_router)

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
LAST_SYNC_RESULTS = None


def format_row_to_response(row) -> TransactionResponse:
    """Helper to convert sqlite3.Row to TransactionResponse schema."""
    raw_payload = row["payload"]
    try:
        parsed_payload = json.loads(raw_payload)
    except Exception:
        parsed_payload = raw_payload

    client_txn_id = row["client_txn_id"] if "client_txn_id" in row.keys() else None

    return TransactionResponse(
        id=row["id"],
        transaction_type=row["transaction_type"],
        payload=parsed_payload,
        employee_name=row["employee_name"],
        created_at=str(row["created_at"]),
        synced=bool(row["synced"]),
        synced_at=str(row["synced_at"]) if row["synced_at"] else None,
        client_txn_id=client_txn_id
    )

@app.post("/api/queue", response_model=TransactionResponse, status_code=201)
def enqueue_transaction(item: TransactionCreate, response: Response):
    """
    Inserts a new transaction into the pending queue.
    If client_txn_id is provided and already exists, returns the existing record with HTTP 200 (idempotent).
    """
    conn = get_db_connection()
    try:
        # Idempotency check: if client_txn_id already exists, return existing row with 200 OK
        if item.client_txn_id:
            cursor = conn.execute(
                "SELECT * FROM pending_transactions WHERE client_txn_id = ?",
                (item.client_txn_id,)
            )
            existing_row = cursor.fetchone()
            if existing_row is not None:
                response.status_code = status.HTTP_200_OK
                return format_row_to_response(existing_row)

        payload_str = item.payload if isinstance(item.payload, str) else json.dumps(item.payload)
        created_at = datetime.now(timezone.utc).isoformat()

        with conn:
            cursor = conn.execute(
                """
                INSERT INTO pending_transactions (
                    transaction_type, payload, employee_name, created_at, synced, client_txn_id
                ) VALUES (?, ?, ?, ?, 0, ?)
                """,
                (item.transaction_type, payload_str, item.employee_name, created_at, item.client_txn_id)
            )
            row_id = cursor.lastrowid
            
        # Fetch inserted row
        cursor = conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (row_id,))
        row = cursor.fetchone()
        return format_row_to_response(row)
    finally:
        conn.close()

@app.get("/api/queue", response_model=List[TransactionResponse])
def get_queued_transactions(synced: bool = Query(default=False, description="Filter by synced status")):
    """
    Lists transactions filtered by synced status (defaults to unsynced), ordered most recent first.
    """
    synced_int = 1 if synced else 0
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            """
            SELECT * FROM pending_transactions 
            WHERE synced = ? 
            ORDER BY created_at DESC, id DESC
            """,
            (synced_int,)
        )
        rows = cursor.fetchall()
        return [format_row_to_response(row) for row in rows]
    finally:
        conn.close()

@app.patch("/api/queue/{item_id}/mark-synced", response_model=TransactionResponse)
def mark_transaction_synced(item_id: int):
    """
    Marks a transaction as synced (synced=true) and records synced_at timestamp.
    """
    synced_at = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE pending_transactions
                SET synced = 1, synced_at = ?
                WHERE id = ?
                """,
                (synced_at, item_id)
            )
            if cursor.rowcount == 0:
                raise HTTPException(status_code=404, detail=f"Transaction with id {item_id} not found.")

        cursor = conn.execute("SELECT * FROM pending_transactions WHERE id = ?", (item_id,))
        row = cursor.fetchone()
        return format_row_to_response(row)
    finally:
        conn.close()

def summarize_payload(payload_raw: str, ttype: str) -> str:
    """Creates a concise human-readable summary of the payload."""
    try:
        payload = json.loads(payload_raw) if isinstance(payload_raw, str) else payload_raw
    except Exception:
        return str(payload_raw)[:60]

    if not isinstance(payload, dict):
        return str(payload)[:60]

    parts = []
    part = payload.get("part") or payload.get("cbf_part_number") or payload.get("cbf_part_no") or payload.get("item_code")
    if part:
        parts.append(f"Part: {part}")

    qty = payload.get("quantity") or payload.get("qty")
    if qty is not None:
        parts.append(f"Qty: {qty}")

    price = payload.get("unit_price") or payload.get("price")
    if price is not None:
        parts.append(f"${price}")

    rack = payload.get("rack")
    level = payload.get("level")
    bin_ = payload.get("bin") or payload.get("bin_")
    if rack or level or bin_:
        parts.append(f"Loc: {rack or '?'}-{level or '?'}-{bin_ or '?'}")

    if not parts:
        return json.dumps(payload)[:60]
    return ", ".join(parts)

def fetch_dashboard_data_dict() -> dict:
    """
    Fetches unsynced transactions from SQLite and resolves preview status using
    a single shared MS Access connection. Returns structured dashboard state.
    """
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            """
            SELECT * FROM pending_transactions 
            WHERE synced = 0 
            ORDER BY created_at DESC, id DESC
            """
        )
        rows = cursor.fetchall()

        items = []
        ready_count = 0
        attention_count = 0

        # Open ONE shared Access connection for the entire dashboard preview batch
        access_conn = None
        if rows:
            try:
                access_conn = get_access_connection()
            except Exception as conn_err:
                print(f"[DASHBOARD] Could not open shared Access connection: {conn_err}", file=sys.stderr)
                access_conn = None

        try:
            for row in rows:
                ttype = row["transaction_type"]
                emp_name = row["employee_name"]
                raw_payload = row["payload"]
                created_str = str(row["created_at"])
                
                # Format created date for display
                try:
                    dt = datetime.fromisoformat(created_str.replace("Z", "+00:00"))
                    created_formatted = dt.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    created_formatted = created_str

                # Run dry-run preview using shared connection
                try:
                    preview = preview_transaction(ttype, raw_payload, employee_name=emp_name, shared_conn=access_conn)
                except Exception as prev_err:
                    print(f"[DASHBOARD] Preview error on row #{row['id']} with shared connection: {prev_err}. Retrying standalone...", file=sys.stderr)
                    preview = preview_transaction(ttype, raw_payload, employee_name=emp_name)

                if preview["would_succeed"]:
                    ready_count += 1
                else:
                    attention_count += 1

                items.append({
                    "id": row["id"],
                    "transaction_type": ttype,
                    "employee_name": emp_name,
                    "created_at_formatted": created_formatted,
                    "payload_summary": summarize_payload(raw_payload, ttype),
                    "preview": preview
                })
        finally:
            if access_conn:
                try:
                    access_conn.close()
                except Exception:
                    pass

        lock_info = is_access_file_locked()

        # Query all employees that have ever checked in to presence
        presence_cursor = conn.execute(
            "SELECT employee_name, last_seen FROM user_presence ORDER BY last_seen DESC"
        )
        presence_rows = presence_cursor.fetchall()
        now = datetime.now(timezone.utc)
        connected_users = []
        for prow in presence_rows:
            emp = prow["employee_name"]
            last_seen_str = str(prow["last_seen"])
            is_online = False
            try:
                dt = datetime.fromisoformat(last_seen_str.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                age_seconds = (now - dt).total_seconds()
                is_online = age_seconds <= 45
            except Exception:
                pass

            connected_users.append({
                "employee_name": emp,
                "last_seen": last_seen_str,
                "online": is_online
            })

        return {
            "items": items,
            "total_pending": len(items),
            "ready_count": ready_count,
            "attention_count": attention_count,
            "lock_info": lock_info,
            "connected_users": connected_users
        }
    finally:
        conn.close()

@app.post("/api/heartbeat")
def record_heartbeat(req: HeartbeatRequest):
    """
    Lightweight presence heartbeat endpoint for worker app.
    Upserts employee last_seen timestamp in SQLite.
    """
    employee = req.employee_name.strip()
    if not employee:
        raise HTTPException(status_code=400, detail="employee_name cannot be empty")

    now_iso = datetime.now(timezone.utc).isoformat()
    conn = get_db_connection()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO user_presence (employee_name, last_seen)
                VALUES (?, ?)
                ON CONFLICT(employee_name) DO UPDATE SET last_seen = excluded.last_seen
                """,
                (employee, now_iso)
            )
        return {"status": "ok", "employee_name": employee, "last_seen": now_iso}
    finally:
        conn.close()

# TODO: Add authentication to this dashboard
@app.get("/dashboard", response_class=HTMLResponse)
def get_dashboard(request: Request):
    """
    Owner-facing web UI showing pending transactions, ID resolution status badges, 
    summary metrics, and one-click sync execution.
    """
    global LAST_SYNC_RESULTS
    data = fetch_dashboard_data_dict()
    sync_results = LAST_SYNC_RESULTS
    LAST_SYNC_RESULTS = None  # Consume flash results
    data["sync_results"] = sync_results

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context=data
    )

@app.get("/api/dashboard-data")
def get_dashboard_data():
    """
    Returns live dashboard state (pending transactions, preview ID status, summary counts, lock status)
    as JSON for real-time polling updates.
    """
    return fetch_dashboard_data_dict()

@app.post("/api/sync-all")
def trigger_sync_all(request: Request):
    """
    Triggers batch synchronization of all ready transactions in the SQLite queue.
    Redirects back to the dashboard with results or returns JSON if requested.
    """
    global LAST_SYNC_RESULTS
    results = sync_all_pending()
    LAST_SYNC_RESULTS = results

    accept_header = request.headers.get("accept", "")
    if "application/json" in accept_header and "text/html" not in accept_header:
        return results

    return RedirectResponse(url="/dashboard", status_code=303)

