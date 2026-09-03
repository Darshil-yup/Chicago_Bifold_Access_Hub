import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT * FROM T_PurchasingDocs WHERE ID = 2733")
cols = [c[0] for c in cur.description]
print(dict(zip(cols, cur.fetchone())))
conn.close()
