import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT DocType_ID, COUNT(*) AS cnt FROM T_PurchasingDocs GROUP BY DocType_ID ORDER BY COUNT(*) DESC")
print("DocType_ID usage counts in T_PurchasingDocs:")
for row in cur.fetchall():
    print(row)
cur.execute("SELECT ID, DocType, DocTypShortCode FROM T_PurchaseDocType")
print("")
print("DocType reference:")
for row in cur.fetchall():
    print(row)
conn.close()
