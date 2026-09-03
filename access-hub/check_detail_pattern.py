import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT TOP 5 d.PurchDoc_ID, p.DocType_ID, d.Part_ID, d.Qty, d.PartStatus FROM T_PurchaseDocDetails d INNER JOIN T_PurchasingDocs p ON d.PurchDoc_ID = p.ID ORDER BY d.ID DESC")
for row in cur.fetchall():
    print(row)
conn.close()
