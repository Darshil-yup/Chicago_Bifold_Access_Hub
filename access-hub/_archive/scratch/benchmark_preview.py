import time
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from database import get_db_connection
from access_bridge_test import get_connection as get_access_connection
from sync_preview import preview_transaction
from fastapi.testclient import TestClient
from main import app

# Grab 10 transaction rows from SQLite
conn = get_db_connection()
rows = conn.execute("SELECT * FROM pending_transactions ORDER BY id DESC LIMIT 10").fetchall()
conn.close()

print(f"Benchmarking with {len(rows)} transactions:")
for r in rows:
    print(f"  ID #{r['id']} ({r['transaction_type']})")

# 1. PER-CALL (Before: shared_conn=None)
t0 = time.perf_counter()
for r in rows:
    _ = preview_transaction(r['transaction_type'], r['payload'], r['employee_name'], shared_conn=None)
t_per_call = time.perf_counter() - t0

# 2. SHARED-CONNECTION (After: shared_conn=access_conn)
t0 = time.perf_counter()
shared = get_access_connection()
for r in rows:
    _ = preview_transaction(r['transaction_type'], r['payload'], r['employee_name'], shared_conn=shared)
shared.close()
t_shared = time.perf_counter() - t0

# 3. FASTAPI /dashboard ENDPOINT TEST
client = TestClient(app)
t0 = time.perf_counter()
res = client.get("/dashboard")
t_endpoint = time.perf_counter() - t0

print("\n================ BENCHMARK RESULTS ================")
print(f"Before (Per-call connections, 10 rows):  {t_per_call*1000:7.1f} ms  ({t_per_call:.3f} s)")
print(f"After  (Shared connection, 10 rows):     {t_shared*1000:7.1f} ms  ({t_shared:.3f} s)")
print(f"Latency Reduction:                       {(t_per_call - t_shared)*1000:7.1f} ms saved ({((t_per_call - t_shared) / t_per_call)*100:.1f}%)")
print(f"Speedup:                                 {t_per_call / t_shared:5.1f}x faster")
print(f"Live /dashboard HTTP render:             {t_endpoint*1000:7.1f} ms  (Status: {res.status_code})")
print("===================================================\n")
