import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
for tbl, col in [("T_MTODocs", "Notes"), ("T_PurchasingDocs", "Notes")]:
    cur.execute("SELECT ID, " + col + " FROM " + tbl + " WHERE " + col + " LIKE '%TEST%' OR " + col + " LIKE '%Access Hub%'")
    rows = cur.fetchall()
    print(tbl, "->", len(rows), "test-marked rows")
    for r in rows:
        print("   ", r)
conn.close()
