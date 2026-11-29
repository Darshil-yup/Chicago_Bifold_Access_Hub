import os
import sys
from pathlib import Path
from access_bridge_test import get_connection

def grant_developer_access():
    """
    Finds all entries in T_AppLoginMap where AccessUserID is NULL.
    For each, creates a corresponding row in T_AppUsers (Access='Developer'),
    retrieves the generated UserID, and updates T_AppLoginMap.AccessUserID.
    Runs each update in a transactional unit.
    """
    conn = get_connection()
    conn.autocommit = False

    processed_rows = []

    try:
        cursor = conn.cursor()

        # Fetch all rows with NULL AccessUserID
        cursor.execute("SELECT [ID], [AppUsername] FROM [T_AppLoginMap] WHERE [AccessUserID] IS NULL")
        pending_mappings = cursor.fetchall()

        if not pending_mappings:
            print("[INFO] No pending unmapped users found in T_AppLoginMap.")
        else:
            print(f"[INFO] Found {len(pending_mappings)} unmapped user(s) in T_AppLoginMap.")

            for map_id, app_username in pending_mappings:
                try:
                    # Check if user already exists in T_AppUsers
                    cursor.execute("SELECT [UserID], [Access] FROM [T_AppUsers] WHERE [UserName] = ?", (app_username.strip(),))
                    existing_user = cursor.fetchone()

                    if existing_user:
                        user_id = int(existing_user[0])
                        access_level = existing_user[1] or "Developer"
                        print(f"  [FOUND] '{app_username}' already exists in T_AppUsers with UserID={user_id}. Linking...")
                    else:
                        # Insert new user into T_AppUsers
                        # Note: Access-side password is a placeholder since the app uses Google Sheets/Render auth.
                        cursor.execute(
                            "INSERT INTO [T_AppUsers] ([UserName], [Password], [Access]) VALUES (?, ?, ?)",
                            (app_username.strip(), "TEMP1234", "Developer")
                        )
                        cursor.execute("SELECT @@IDENTITY")
                        identity_row = cursor.fetchone()
                        if not identity_row or identity_row[0] is None:
                            raise RuntimeError(f"Failed to retrieve auto-generated UserID for '{app_username}'.")
                        
                        user_id = int(identity_row[0])
                        access_level = "Developer"
                        print(f"  [CREATED] Inserted '{app_username}' into T_AppUsers -> UserID={user_id}.")

                    # Update T_AppLoginMap
                    cursor.execute(
                        "UPDATE [T_AppLoginMap] SET [AccessUserID] = ? WHERE [ID] = ?",
                        (user_id, map_id)
                    )

                    conn.commit()
                    processed_rows.append({
                        "app_username": app_username,
                        "user_id": user_id,
                        "access": access_level,
                        "status": "Linked"
                    })
                except Exception as row_err:
                    conn.rollback()
                    print(f"  [ERROR] Failed processing '{app_username}': {row_err}", file=sys.stderr)

        # Print final status of all mappings in T_AppLoginMap
        cursor.execute(
            """
            SELECT m.[ID], m.[AppUsername], m.[AccessUserID], u.[Access]
            FROM [T_AppLoginMap] m
            LEFT JOIN [T_AppUsers] u ON m.[AccessUserID] = u.[UserID]
            ORDER BY m.[ID]
            """
        )
        all_mappings = cursor.fetchall()

        print("\n========================================================")
        print("T_AppLoginMap -> T_AppUsers Mapping Summary:")
        print("========================================================")
        print(f"{'AppUsername':<15} | {'UserID':<8} | {'Access Level':<15} | {'Status'}")
        print("-" * 56)
        for row in all_mappings:
            m_id, uname, uid, uaccess = row[0], row[1], row[2], row[3]
            uid_str = str(uid) if uid is not None else "NULL"
            acc_str = str(uaccess) if uaccess is not None else "(None)"
            status = "Mapped" if uid is not None else "Unmapped"
            print(f"{uname:<15} | {uid_str:<8} | {acc_str:<15} | {status}")
        print("========================================================\n")

    except Exception as e:
        conn.rollback()
        print(f"[FATAL] grant_developer_access failed: {e}", file=sys.stderr)
        raise
    finally:
        conn.close()

if __name__ == "__main__":
    grant_developer_access()
