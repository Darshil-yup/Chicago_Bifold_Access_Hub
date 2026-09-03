import pyodbc, os
from dotenv import load_dotenv

load_dotenv()
conn = pyodbc.connect(r'DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=' + os.getenv('ACCESS_DB_PATH'))
cur = conn.cursor()

dup_ids = [44, 299, 47, 296, 56, 298, 69, 301, 138, 270, 146, 297, 182, 379, 459, 486, 19, 64]

for loc_id in dup_ids:
    cur.execute('SELECT COUNT(*) FROM T_InventoryLog WHERE Location_ID = ?', (loc_id,))
    count = cur.fetchone()[0]
    print(f'Location_ID {loc_id}: used in {count} T_InventoryLog row(s)')

conn.close()
