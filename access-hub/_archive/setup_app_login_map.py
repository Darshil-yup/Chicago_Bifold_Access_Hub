import sys
from access_bridge_test import get_connection, list_tables

TABLE_NAME = "T_AppLoginMap"
DEFAULT_SEED_USERS = ["Frank", "James", "Emmanual", "Darshil"]

def create_app_login_map_table() -> bool:
    """
    Creates the T_AppLoginMap table in the MS Access database if it does not already exist.
    Columns:
      - ID (AUTOINCREMENT, Primary Key)
      - AppUsername (VARCHAR/Text)
      - AccessUserID (INTEGER/Long, Nullable)
      - Notes (VARCHAR/Text, Nullable)
    """
    existing_tables = list_tables()
    if TABLE_NAME in existing_tables:
        print(f"[INFO] Table '{TABLE_NAME}' already exists.")
        return False

    conn = get_connection()
    try:
        cursor = conn.cursor()
        create_sql = f"""
        CREATE TABLE [{TABLE_NAME}] (
            [ID] AUTOINCREMENT CONSTRAINT PK_{TABLE_NAME} PRIMARY KEY,
            [AppUsername] VARCHAR(100),
            [AccessUserID] INTEGER,
            [Notes] VARCHAR(255)
        )
        """
        cursor.execute(create_sql)
        print(f"[SUCCESS] Table '{TABLE_NAME}' created successfully.")
        return True
    except Exception as e:
        print(f"[ERROR] Failed to create table '{TABLE_NAME}': {e}", file=sys.stderr)
        raise
    finally:
        conn.close()

def seed_app_login_map(usernames: list = None) -> int:
    """
    Seeds initial app usernames into T_AppLoginMap with AccessUserID=NULL if not already present.
    """
    if usernames is None:
        usernames = DEFAULT_SEED_USERS

    conn = get_connection()
    inserted_count = 0
    try:
        cursor = conn.cursor()
        for username in usernames:
            cursor.execute(f"SELECT ID, AccessUserID FROM [{TABLE_NAME}] WHERE [AppUsername] = ?", (username,))
            row = cursor.fetchone()
            if row:
                print(f"[INFO] AppUsername '{username}' already exists in '{TABLE_NAME}' (ID={row[0]}, AccessUserID={row[1]}).")
            else:
                cursor.execute(
                    f"INSERT INTO [{TABLE_NAME}] ([AppUsername], [AccessUserID], [Notes]) VALUES (?, NULL, ?)",
                    (username, "Seeded from Employee list")
                )
                inserted_count += 1
                print(f"[SUCCESS] Seeded AppUsername '{username}' into '{TABLE_NAME}'.")

        # Display full table content
        cursor.execute(f"SELECT [ID], [AppUsername], [AccessUserID], [Notes] FROM [{TABLE_NAME}] ORDER BY [ID]")
        rows = cursor.fetchall()
        print("\n========================================")
        print(f"Current rows in [{TABLE_NAME}]:")
        print("========================================")
        print("ID | AppUsername | AccessUserID | Notes")
        print("-" * 50)
        for r in rows:
            print(f"{r[0]} | {r[1]} | {r[2] if r[2] is not None else 'NULL'} | {r[3] or ''}")
        print("========================================\n")
        return inserted_count
    except Exception as e:
        print(f"[ERROR] Failed to seed table '{TABLE_NAME}': {e}", file=sys.stderr)
        raise
    finally:
        conn.close()

if __name__ == "__main__":
    print("Setting up T_AppLoginMap in Access...")
    create_app_login_map_table()
    seed_app_login_map()
