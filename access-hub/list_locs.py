import pyodbc, os
from dotenv import load_dotenv
load_dotenv()
conn = pyodbc.connect(r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + os.getenv("ACCESS_DB_PATH"))
cur = conn.cursor()
cur.execute("SELECT TOP 20 ID, Rack, [Level], Bin FROM T_StorageLocation WHERE Rack IN ('SK','SM','SL')")
for r in cur.fetchall():
    print(r)
conn.close()
