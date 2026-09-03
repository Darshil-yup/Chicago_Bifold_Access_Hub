import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT TOP 1 * FROM T_MTODocs ORDER BY ID DESC")
cols = [c[0] for c in cur.description]
row = cur.fetchone()
print(dict(zip(cols, row)))
cur.execute("SELECT * FROM T_MTODocDetails WHERE MTODoc_ID = ?", (row.ID,))
print("Details:")
for r in cur.fetchall():
    print(r)
conn.close()
