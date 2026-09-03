import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT TOP 5 ID, Inventory_Date, Part_ID, Location_ID, Quantity, CreatedBy, Status FROM T_InventoryLog ORDER BY ID DESC")
for r in cur.fetchall():
    print(r)
conn.close()
