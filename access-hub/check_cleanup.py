import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT ID, Notes FROM T_MTODocs WHERE ID IN (334, 335)")
for row in cur.fetchall():
    print(row)
conn.close()
