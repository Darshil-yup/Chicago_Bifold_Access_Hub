import sqlite3
conn = sqlite3.connect("pending_transactions.db")
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM pending_transactions WHERE synced=0 AND payload LIKE ?", ("%LOAD_TEST%",))
print("Still queued after exclusive-lock failure:", cur.fetchone()[0])
conn.close()
