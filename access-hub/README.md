# Access Hub — Pending Transaction Queue

A lightweight, standalone FastAPI service with durable SQLite storage for queuing offline inventory transactions (`requisition`, `receiving`, `mto`, `inventory`).

---

## Features

```mermaid
stateDiagram-v2
    [*] --> Pending: POST /api/queue
    Pending --> Ready: validated and resolved
    Pending --> NeedsReview: unresolved part / project
    NeedsReview --> Ready: owner fixes in dashboard
    Ready --> Synced: auto-sync writes to Access
    Ready --> Pending: Access locked, retry
    Synced --> [*]
```

- **Durable Storage**: Built-in SQLite database (`pending_transactions.db`) created automatically on startup.
- **RESTful API & Owner Web UI**:
  - `GET /dashboard`: Owner-facing management dashboard with status preview badges and sync trigger.
  - `POST /api/sync-all`: Batch synchronization of ready queue items to Microsoft Access.
  - `POST /api/queue`: Enqueue a new pending transaction.
  - `GET /api/queue?synced=false`: Fetch unsynced (or synced) transactions, sorted most recent first.
  - `PATCH /api/queue/{id}/mark-synced`: Mark a transaction as synced with timestamp.


---

## Setup & Running Instructions

### 1. Requirements
Ensure Python 3.9+ is installed.

### 2. Install Dependencies
```bash
cd access-hub
pip install -r requirements.txt
```

### 3. Run the Server
```bash
uvicorn main:app --reload --port 8000
```
The interactive API documentation (Swagger UI) will be available at [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs).

---

## Example Usage

### 1. Add a Pending Transaction (`POST /api/queue`)
```bash
curl -X POST "http://127.0.0.1:8000/api/queue" \
     -H "Content-Type: application/json" \
     -d '{
           "transaction_type": "requisition",
           "employee_name": "Jane Smith",
           "payload": {
             "item_code": "BOLT-M8",
             "quantity": 50,
             "project": "PRJ-2026"
           }
         }'
```

### 2. List Unsynced Transactions (`GET /api/queue?synced=false`)
```bash
curl -X GET "http://127.0.0.1:8000/api/queue?synced=false"
```

### 3. Mark Transaction as Synced (`PATCH /api/queue/{id}/mark-synced`)
```bash
curl -X PATCH "http://127.0.0.1:8000/api/queue/1/mark-synced"
```

---

## Running Tests
```bash
pytest test_main.py
```

---

## Standalone MS Access Bridge Diagnostic (`access_bridge_test.py`)

An isolated proof-of-concept script for verifying direct read/write operations with a Microsoft Access database (`.accdb` / `.mdb`).

### Usage

1. Configure `.env` with your Access database path:
   ```bash
   cp .env.example .env
   # Edit .env and set ACCESS_DB_PATH=C:/path/to/your/database.accdb
   ```

2. List user tables in Access database:
   ```bash
   python access_bridge_test.py --list-tables
   ```

3. Read sample rows from a specific table:
   ```bash
   python access_bridge_test.py --read-table "YourTableName"
   ```

4. Perform a test write (requires `--confirm-write` flag):
   ```bash
   python access_bridge_test.py --read-table "YourTableName" --confirm-write
   ```

---

## Access Table ID Resolvers (`resolvers.py`)

Look up Access IDs from human-readable values using pyodbc:

- `resolve_part_id(cbf_part_number: str) -> Optional[int]`: Looks up `T_Parts.ID` by `CBFPartNumber`.
- `resolve_user_id(username: str) -> Optional[int]`: Looks up `T_AppUsers.UserID` by `UserName`.
- `resolve_project_id(project_identifier: Union[str, int]) -> Optional[int]`: Looks up `T_ProjectManagement.ID` by project ID or Inquiry ID.

---

## Dry-Run Sync Preview Tool (`sync_preview.py`)

Simulate resolution and target table mapping for pending transactions without writing to Access:

```bash
# Preview single payload from CLI
python sync_preview.py --transaction-type mto --payload "{'part': 'CBF-101GL-DB', 'employee': 'Sunil', 'project': '1', 'qty': 5}"

# Preview all unsynced items from SQLite pending queue
python sync_preview.py --preview-all
```

---

## Atomic MS Access Sync Writer (`sync_writer.py` & `test_sync_writer.py`)

Performs atomic write transactions to Microsoft Access tables:
- **MTO / Requisition**: `T_MTODocs` and `T_MTODocDetails`
- **Receiving**: `T_PurchasingDocs` and `T_PurchaseDocDetails`
- **Inventory Log**: `T_InventoryLog`

### Run Test Suite
```bash
python test_sync_writer.py
```

Tests verify:
- **Tests A & E & H (Happy Paths)**: Atomic insert of records with primary key generation and cleanup.
- **Tests B & F & I (Safety Aborts)**: Pre-validation stops execution without touching Access if foreign keys or mandatory fields are unresolved.
- **Tests C & G & J (Rollbacks)**: Failures during write cleanly rollback uncommitted transactions.
- **Test D (Crash Simulation)**: Header-only orphan simulation for recovery detection.


---

## Sync Runner (`sync_runner.py` & `test_sync_runner.py`)

Integrates the local SQLite pending queue with the Access writer:

```bash
# Sync all pending unsynced transactions
python sync_runner.py --sync-all

# Sync a specific pending transaction by SQLite queue ID
python sync_runner.py --sync-one 1

# Run integration tests
python test_sync_runner.py
```





