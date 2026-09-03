from sync_runner import sync_one_pending
import sqlite3, json

conn = sqlite3.connect("pending_transactions.db")
cur = conn.cursor()
cur.execute("SELECT id, transaction_type, employee_name, payload FROM pending_transactions WHERE id = 23")
row = cur.fetchone()
conn.close()

row_dict = {
    "id": row[0],
    "transaction_type": row[1],
    "employee_name": row[2],
    "payload": row[3],
}
result = sync_one_pending(row_dict)
print(json.dumps(result, indent=2, default=str))
