import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT * FROM T_PurchaseDocType")
for row in cur.fetchall():
    print(row)
conn.close()
