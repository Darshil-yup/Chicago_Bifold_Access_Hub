import sqlite3, json
conn = sqlite3.connect("pending_transactions.db")
cur = conn.cursor()
cur.execute("SELECT id, transaction_type, employee_name, payload FROM pending_transactions WHERE id = 21")
row = cur.fetchone()
if row:
    print("ID:", row[0])
    print("Type:", row[1])
    print("Employee:", row[2])
    print("Payload:")
    print(json.dumps(json.loads(row[3]), indent=2))
else:
    print("Row not found")
conn.close()
