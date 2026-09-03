import sqlite3
conn = sqlite3.connect('pending_transactions.db')
conn.execute("DELETE FROM pending_transactions WHERE payload LIKE '%TEST-001%'")
conn.commit()
print('Deleted:', conn.total_changes, 'row(s)')
conn.close()
