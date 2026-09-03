import sys
from typing import Optional, Union
from access_bridge_test import get_connection

def resolve_part_id(cbf_part_number: str, conn=None) -> Optional[int]:
    """
    Looks up T_Parts.ID by CBFPartNumber.
    Returns None if no match is found.

    conn: optional shared pyodbc connection.  If provided, it is used directly
          and NOT closed by this function (caller owns the lifecycle).
          If None (default), a new connection is opened and closed here —
          preserving the original standalone-call behaviour.
    """
    if not cbf_part_number or not isinstance(cbf_part_number, str):
        return None

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT TOP 1 ID FROM T_Parts WHERE CBFPartNumber = ?", (cbf_part_number.strip(),))
        row = cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else None
    except Exception as e:
        print(f"[DEBUG] resolve_part_id error for '{cbf_part_number}': {e}", file=sys.stderr)
        return None
    finally:
        if _own_conn:
            conn.close()

def resolve_user_id(username: str, conn=None) -> Optional[int]:
    """
    Looks up T_AppUsers.UserID by UserName.
    Returns None if no match is found.

    conn: optional shared pyodbc connection.  If provided, it is used directly
          and NOT closed by this function (caller owns the lifecycle).
          If None (default), a new connection is opened and closed here.
    """
    if not username or not isinstance(username, str):
        return None

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT TOP 1 UserID FROM T_AppUsers WHERE UserName = ?", (username.strip(),))
        row = cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else None
    except Exception as e:
        print(f"[DEBUG] resolve_user_id error for '{username}': {e}", file=sys.stderr)
        return None
    finally:
        if _own_conn:
            conn.close()

def resolve_project_id(project_identifier: Union[str, int], conn=None) -> Optional[int]:
    """
    Looks up project ID by formatted project/inquiry number (e.g. "YYYY-MMDD-NN")
    or by project ID / Inquiry ID in T_ProjectManagement.
    Returns None if no match is found.

    conn: optional shared pyodbc connection.  If provided, it is used directly
          and NOT closed by this function (caller owns the lifecycle).
          If None (default), a new connection is opened and closed here.
    """
    if project_identifier is None:
        return None

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        val_str = str(project_identifier).strip()
        
        if "-" in val_str:
            cursor.execute(
                "SELECT TOP 1 Project_ID FROM T_Inquiry WHERE Inquiry_Number = ?", 
                (val_str,)
            )
            row = cursor.fetchone()
            if row and row[0] is not None:
                return int(row[0])

        if val_str.isdigit():
            pid = int(val_str)
            cursor.execute(
                "SELECT TOP 1 ID FROM T_ProjectManagement WHERE ID = ? OR Inquiry_ID = ?", 
                (pid, pid)
            )
            row = cursor.fetchone()
            if row and row[0] is not None:
                return int(row[0])

        cursor.execute("SELECT TOP 1 ID FROM T_ProjectManagement WHERE ID = ?", (val_str,))
        row = cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else None
    except Exception as e:
        print(f"[DEBUG] resolve_project_id error for '{project_identifier}': {e}", file=sys.stderr)
        return None
    finally:
        if _own_conn:
            conn.close()

def resolve_location_id(rack: str, level, bin_: str, conn=None) -> Optional[int]:
    """
    Looks up T_StorageLocation.ID by exact match on Rack, Level, and Bin.
    
    Returns:
      - the ID (int) if exactly ONE match is found
      - None if NO match is found
      - None if MULTIPLE matches are found — but in this case, log a 
        [WARNING] to stderr including the input values and the list of 
        all matching IDs, so ambiguous location data is visible rather 
        than silently resolved to an arbitrary row.

    conn: optional shared pyodbc connection.  If provided, it is used directly
          and NOT closed by this function (caller owns the lifecycle).
          If None (default), a new connection is opened and closed here.
    """
    if rack is None or level is None or bin_ is None:
        return None

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        rack_val = str(rack).strip()
        bin_val = str(bin_).strip()
        level_val = int(level) if (isinstance(level, int) or (isinstance(level, str) and level.strip().isdigit())) else level

        cursor.execute(
            "SELECT ID FROM T_StorageLocation WHERE Rack = ? AND [Level] = ? AND Bin = ?",
            (rack_val, level_val, bin_val)
        )
        rows = cursor.fetchall()

        if not rows:
            return None

        if len(rows) == 1:
            return int(rows[0][0])

        matching_ids = [int(r[0]) for r in rows if r[0] is not None]
        print(
            f"[WARNING] Ambiguous location match for Rack='{rack}', Level={level}, Bin='{bin_}': "
            f"found {len(rows)} matching IDs: {matching_ids}",
            file=sys.stderr
        )
        return None
    except Exception as e:
        print(f"[DEBUG] resolve_location_id error for Rack='{rack}', Level={level}, Bin='{bin_}': {e}", file=sys.stderr)
        return None
    finally:
        if _own_conn:
            conn.close()

def find_duplicate_locations() -> list:
    """
    Queries and prints every (Rack, Level, Bin) combination with more than 1 row
    in T_StorageLocation, along with their matching IDs.
    """
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT ID, Rack, [Level], Bin FROM T_StorageLocation ORDER BY Rack, [Level], Bin, ID")
        rows = cursor.fetchall()

        from collections import defaultdict
        grouped = defaultdict(list)
        for row in rows:
            loc_id, r, l, b = row[0], row[1], row[2], row[3]
            grouped[(r, l, b)].append(loc_id)

        duplicates = {k: v for k, v in grouped.items() if len(v) > 1}

        print("\n==================================================")
        print(f"DUPLICATE LOCATIONS REPORT IN T_StorageLocation ({len(duplicates)} duplicate sets found)")
        print("==================================================")
        if not duplicates:
            print("No duplicate (Rack, Level, Bin) combinations found.")
        else:
            for (r, l, b), ids in duplicates.items():
                print(f"Rack='{r}', Level={l}, Bin='{b}' -> Count: {len(ids)}, IDs: {ids}")
        print("==================================================\n")
        return list(duplicates.items())
    except Exception as e:
        print(f"[DEBUG] find_duplicate_locations error: {e}", file=sys.stderr)
        return []
    finally:
        conn.close()

if __name__ == "__main__":
    print("Testing Resolvers...")
    sample_part = "CBF-1188"
    sample_user = "Brian"
    sample_proj = 1

    part_id = resolve_part_id(sample_part)
    user_id = resolve_user_id(sample_user)
    proj_id = resolve_project_id(sample_proj)
    loc_id = resolve_location_id("A", 1, "-")

    print(f"resolve_part_id('{sample_part}') -> {part_id}")
    print(f"resolve_user_id('{sample_user}') -> {user_id}")
    print(f"resolve_project_id({sample_proj}) -> {proj_id}")
    print(f"resolve_location_id('A', 1, '-') -> {loc_id}")

    find_duplicate_locations()
