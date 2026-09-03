import sqlite3, json
conn = sqlite3.connect("pending_transactions.db")
cur = conn.cursor()
cur.execute("SELECT payload FROM pending_transactions WHERE id = 23")
row = cur.fetchone()
print(json.dumps(json.loads(row[0]), indent=2))
conn.close()
