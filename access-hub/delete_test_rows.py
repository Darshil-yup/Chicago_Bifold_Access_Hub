import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("DELETE FROM T_MTODocDetails WHERE MTODoc_ID IN (334, 335)")
detail_deleted = cur.rowcount
cur.execute("DELETE FROM T_MTODocs WHERE ID IN (334, 335)")
header_deleted = cur.rowcount
conn.commit()
print("Deleted:", detail_deleted, "detail row(s),", header_deleted, "header row(s)")
conn.close()
