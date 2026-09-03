import pyodbc, os, sys
from dotenv import load_dotenv
load_dotenv()
confirm = "--confirm" in sys.argv
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"), autocommit=True)
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM T_InventoryLog WHERE Inventory_Date >= #2026-01-01#")
count = cur.fetchone()[0]
print("Rows matching (2026+):", count)
if confirm:
    cur.execute("DELETE FROM T_InventoryLog WHERE Inventory_Date >= #2026-01-01#")
    cur.execute("SELECT COUNT(*) FROM T_InventoryLog WHERE Inventory_Date >= #2026-01-01#")
    print("Remaining after delete:", cur.fetchone()[0])
else:
    print("DRY RUN - add --confirm to actually delete")
conn.close()
