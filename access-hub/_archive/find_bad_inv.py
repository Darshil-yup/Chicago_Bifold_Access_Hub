import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT ID, Inventory_Date, Part_ID, Location_ID, Quantity, CreatedBy FROM T_InventoryLog WHERE Inventory_Date >= #2026-01-01#")
rows = cur.fetchall()
print(len(rows), "rows dated 2026 or later:")
for r in rows:
    print("   ", r)
conn.close()
