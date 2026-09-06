import os
import sys
import argparse
from pathlib import Path

# Try importing python-dotenv
try:
    from dotenv import load_dotenv
    # Load .env file if present in access-hub directory or parent
    env_path = Path(__file__).parent / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path)
    else:
        load_dotenv()
except ImportError:
    pass

# Try importing pyodbc
try:
    import pyodbc
    HAS_PYODBC = True
except ImportError:
    HAS_PYODBC = False

DRIVER_NAME = "Microsoft Access Driver (*.mdb, *.accdb)"


class AccessUnavailable(RuntimeError):
    """
    Access cannot be reached right now: share unmounted, path wrong, driver
    missing, file locked exclusively.

    This used to be `sys.exit(1)`, which is fine for a one-off script and
    actively dangerous inside a long-lived server. sys.exit raises SystemExit,
    a BaseException, so `except Exception` does not catch it — a momentary Z:
    blip killed the auto-sync and mirror-refresh threads outright and the queue
    then stopped draining silently, with /health still reporting healthy.
    A normal exception lets callers retry on the next tick.
    """


def check_environment():
    """Raises AccessUnavailable if pyodbc or the ACE driver is missing."""
    if not HAS_PYODBC:
        raise AccessUnavailable(
            "The 'pyodbc' package is not installed. Run: pip install pyodbc python-dotenv"
        )

    available_drivers = pyodbc.drivers()
    if DRIVER_NAME not in available_drivers:
        raise AccessUnavailable(
            f"ODBC driver '{DRIVER_NAME}' not found (have: {', '.join(available_drivers) or 'none'}). "
            "Install the 64-bit Microsoft Access Database Engine Redistributable: "
            "https://www.microsoft.com/en-us/download/details.aspx?id=54920"
        )


def get_connection():
    """
    Returns a pyodbc connection to the Access database.

    Raises AccessUnavailable rather than exiting — see the class docstring.
    Callers in request handlers turn this into a 500; the background loops
    log it and try again on the next tick.
    """
    check_environment()

    db_path = os.getenv("ACCESS_DB_PATH")
    if not db_path:
        raise AccessUnavailable(
            "ACCESS_DB_PATH is not set. Point it at the .accdb in the environment or a .env file."
        )

    db_file = Path(db_path)
    if not db_file.exists():
        raise AccessUnavailable(
            # ASCII only: hub.log is written in the console codepage (cp1252),
            # where an em-dash comes out as a replacement character.
            f"Access database not found at {db_path} - is the share mounted for this account?"
        )

    conn_str = f"Driver={{{DRIVER_NAME}}};DBQ={db_file.resolve()};"
    try:
        return pyodbc.connect(conn_str, autocommit=True)
    except pyodbc.Error as e:
        raise AccessUnavailable(f"Could not open {db_path}: {e}") from e

def list_tables():
    """Lists all user tables in the connected MS Access database."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        tables = []
        for row in cursor.tables(tableType='TABLE'):
            tname = row.table_name
            if not tname.startswith("MSys") and not tname.startswith("~"):
                tables.append(tname)

        print("\n========================================")
        print(f"User Tables in MS Access Database ({len(tables)} found):")
        print("========================================")
        if not tables:
            print("  (No user tables found)")
        for idx, tbl in enumerate(tables, 1):
            print(f"  {idx}. {tbl}")
        print("========================================\n")
        return tables
    finally:
        conn.close()

def read_sample_rows(table_name: str, limit: int = 5):
    """Reads and displays the first few rows of a given table with column headers."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        query = f"SELECT TOP {limit} * FROM [{table_name}]"
        cursor.execute(query)
        
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchall()

        print("\n========================================")
        print(f"Sample Rows from Table: [{table_name}] (Limit {limit}):")
        print("========================================")
        print("Columns:", " | ".join(columns))
        print("-" * 50)
        
        if not rows:
            print("  (Table is currently empty)")
        else:
            for r_idx, row in enumerate(rows, 1):
                row_values = [str(val) if val is not None else "NULL" for val in row]
                print(f"Row {r_idx}:", " | ".join(row_values))
        print("========================================\n")
        return columns, rows
    except pyodbc.Error as e:
        print(f"[ERROR] Failed to query table [{table_name}]: {e}")
        sys.exit(1)
    finally:
        conn.close()

def test_write(table_name: str):
    """Inserts an obviously fake test row into the specified table."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        # Inspect columns of table
        cursor.execute(f"SELECT TOP 1 * FROM [{table_name}]")
        columns_info = cursor.description
        if not columns_info:
            print(f"[ERROR] Could not inspect columns for table [{table_name}]")
            return

        column_names = [col[0] for col in columns_info]
        print(f"Inspecting columns for [{table_name}]: {column_names}")

        # Find first text/varchar/char column to put 'TEST_DELETE_ME'
        # Or construct insert statement using first suitable text column
        target_col = column_names[0]
        # Avoid inserting into AutoNumber / ID if name ends with ID / Auto
        for col in column_names:
            col_lower = col.lower()
            if col_lower not in ('id', 'autonumber', 'counter') and not col_lower.endswith('_id'):
                target_col = col
                break

        test_val = "TEST_DELETE_ME"
        query = f"INSERT INTO [{table_name}] ([{target_col}]) VALUES (?)"
        print(f"Executing: INSERT INTO [{table_name}] ([{target_col}]) VALUES ('{test_val}')")

        cursor.execute(query, (test_val,))
        conn.commit()
        print(f"[SUCCESS] Inserted test row into [{table_name}]. Target Column: [{target_col}], Value: '{test_val}'")
        print("Please verify this row in Microsoft Access and manually delete it after testing.")

    except pyodbc.Error as e:
        print(f"[ERROR] Write test failed for table [{table_name}]: {e}")
        sys.exit(1)
    finally:
        conn.close()

def is_access_file_locked(db_path_override: str = None) -> dict:
    """
    Checks whether a Microsoft Access lock file (.laccdb or .ldb) exists for the database.
    Attempts to read logged-in machine and user names from the lock file if readable.
    Returns:
        {
            "locked": bool,
            "lock_file": str or None,
            "users": list of str
        }
    """
    db_path = db_path_override or os.getenv("ACCESS_DB_PATH")
    if not db_path:
        return {"locked": False, "lock_file": None, "users": []}

    db_file = Path(db_path)
    # Check possible lock file locations and extensions (.laccdb for accdb, .ldb for mdb)
    candidates = [
        db_file.with_suffix(".laccdb"),
        db_file.with_suffix(".ldb"),
        db_file.parent / (db_file.stem + ".laccdb"),
        db_file.parent / (db_file.stem + ".ldb"),
    ]

    lock_file = None
    for cand in candidates:
        if cand.exists():
            lock_file = cand
            break

    if not lock_file:
        return {"locked": False, "lock_file": None, "users": []}

    users = []
    try:
        # Each entry in .laccdb is 64 bytes: 32 bytes computer name + 32 bytes user name
        with open(lock_file, "rb") as f:
            data = f.read()
            for i in range(0, len(data), 64):
                chunk = data[i:i + 64]
                if len(chunk) < 64:
                    continue
                comp = chunk[:32].decode("latin-1", errors="ignore").replace("\x00", "").strip()
                usr = chunk[32:].decode("latin-1", errors="ignore").replace("\x00", "").strip()
                if comp or usr:
                    if comp and usr and comp != usr:
                        label = f"{usr} ({comp})"
                    else:
                        label = usr or comp
                    if label and label not in users:
                        users.append(label)
    except Exception:
        # Fail gracefully if file is locked or cannot be parsed
        pass

    return {
        "locked": True,
        "lock_file": str(lock_file.resolve()),
        "users": users
    }

def main():
    parser = argparse.ArgumentParser(
        description="Standalone MS Access Database (.accdb) Bridge Diagnostic Tool"
    )
    parser.add_argument(
        "--list-tables", 
        action="store_true", 
        help="List all user tables in the MS Access database"
    )
    parser.add_argument(
        "--read-table", 
        type=str, 
        metavar="TABLE_NAME", 
        help="Read and print sample rows from specified table"
    )
    parser.add_argument(
        "--confirm-write", 
        action="store_true", 
        help="Confirm insertion of a test row ('TEST_DELETE_ME') when paired with --read-table"
    )
    parser.add_argument(
        "--check-lock",
        action="store_true",
        help="Check whether an Access lock file (.laccdb) exists and display active users"
    )

    args = parser.parse_args()

    if not any([args.list_tables, args.read_table, args.check_lock]):
        parser.print_help()
        sys.exit(0)

    if args.check_lock:
        info = is_access_file_locked()
        print("\n========================================")
        print("Access Database Lock Status:")
        print("========================================")
        print(f"Locked:    {info['locked']}")
        print(f"Lock File: {info['lock_file']}")
        print(f"Users:     {', '.join(info['users']) if info['users'] else 'None detected / unreadable'}")
        print("========================================\n")

    if args.list_tables:
        list_tables()

    if args.read_table:
        read_sample_rows(args.read_table)
        if args.confirm_write:
            test_write(args.read_table)


if __name__ == "__main__":
    main()
