import json as _json
import sys
from pathlib import Path as _Path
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


import os as _os
_overlay = _os.environ.get("HUB_RESOURCES_DIR", "").strip()
_candidate = _Path(_overlay) / "service_item_aliases.json" if _overlay else None
_ALIAS_FILE = _candidate if (_candidate and _candidate.exists()) else _Path(__file__).resolve().parent / "service_item_aliases.json"
_alias_cache: dict = {"mtime": None, "map": {}}


def _service_item_aliases() -> dict:
    """
    Workbook service-item name -> Access name, from service_item_aliases.json.

    Re-read whenever the file changes so an owner can correct a mapping and see
    it take effect on the next sync without restarting the Hub — the client
    explicitly wants to adjust this kind of thing himself.

    A broken or missing file is not fatal: the aliases simply do not apply and
    the affected lines fail the way they did before, with a message naming the
    item. Losing a translation must never take the Hub down.
    """
    try:
        mtime = _ALIAS_FILE.stat().st_mtime
    except OSError:
        return {}
    if _alias_cache["mtime"] == mtime:
        return _alias_cache["map"]
    try:
        raw = _json.loads(_ALIAS_FILE.read_text(encoding="utf-8"))
        merged = {}
        for section in ("certain", "review"):
            for k, v in (raw.get(section) or {}).items():
                if isinstance(k, str) and isinstance(v, str):
                    merged[k.strip().lower()] = v
        _alias_cache.update({"mtime": mtime, "map": merged})
    except Exception as e:  # noqa: BLE001
        print(f"[WARN] service_item_aliases.json unusable ({e}); aliases disabled",
              file=sys.stderr)
        _alias_cache.update({"mtime": mtime, "map": {}})
    return _alias_cache["map"]


def resolve_service_item_id(service_item: str, conn=None,
                             auto_provision: bool = False) -> Optional[int]:
    """
    Looks up T_TimeSheetServiceItems.ID by ServiceItem name.
    Returns None if no match is found.

    The table doubles as the picker's display list, so it contains separator
    rows like '------Fabrication-----' that are headings rather than real
    service items. Those resolve like anything else if asked for by name; it is
    the caller's job not to offer them as choices. Matching is exact on the
    trimmed name — these come from a dropdown, not free text.

    auto_provision: when True and the item is not found, it is created in
                   T_TimeSheetServiceItems automatically. Use during sync so
                   that new service items added in the timesheet are reflected
                   in Access without manual intervention.

    conn: optional shared pyodbc connection. If provided it is used directly
          and NOT closed here (caller owns the lifecycle).
    """
    if not service_item or not isinstance(service_item, str):
        return None

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        name = service_item.strip()
        cursor.execute(
            "SELECT TOP 1 ID FROM T_TimeSheetServiceItems WHERE ServiceItem = ?", (name,)
        )
        row = cursor.fetchone()
        if row is None:
            # Only after an exact miss: a name Access already knows always wins
            # over a translation, so adding the item in Access supersedes the
            # alias without anyone having to remove it here.
            alias = _service_item_aliases().get(name.lower())
            if alias:
                cursor.execute(
                    "SELECT TOP 1 ID FROM T_TimeSheetServiceItems WHERE ServiceItem = ?",
                    (alias,),
                )
                row = cursor.fetchone()
        if row is not None:
            return int(row[0]) if row[0] is not None else None
        if auto_provision:
            return provision_service_item(name, conn=conn)
        return None
    except Exception as e:
        print(f"[DEBUG] resolve_service_item_id error for '{service_item}': {e}", file=sys.stderr)
        return None
    finally:
        if _own_conn:
            conn.close()


# ---------------------------------------------------------------------------
# Service-item type inference map — used when auto-provisioning a new entry.
# Keys are lowercase substrings; first match wins.  The 'Type' column in
# T_TimeSheetServiceItems is purely cosmetic (drives no Access logic we rely
# on) but keeping it consistent with existing rows avoids confusing the owner.
# ---------------------------------------------------------------------------
_SERVICE_ITEM_TYPE_HINTS: list = [
    # Fabrication shop work
    (("cnc", "cut", "drill", "mill", "fab", "assembly", "weld", "grind",
      "layout", "mach", "glazing", "crating", "testing", "vinyl",
      "packaging", "loading", "unloading", "material", "bend", "prep",
      "paint", "sand", "shearing", "press"), "FAB"),
    # Overhead / shop support
    (("overhead", "shop work", "shop", "inventory", "clean", "yard",
      "maint", "vehicle", "truck", "delivery", "sweep",
      "miscellaneous", "misc"), "OHD"),
    # Time off / absences
    (("training", "sick", "vacation", "leave", "absence", "paid time",
      "unpaid", "time off", "break", "pto", "holiday"), "TOF"),
    # Administration
    (("admin", "accounting", "cold call", "office", "hr", "payroll",
      "draw", "design", "estimat", "billing", "filing", "meeting"), "ADM"),
]


def _infer_service_item_type(name: str) -> str:
    """Return the best-guess Type code for a new service item, defaulting to 'FAB'."""
    lower = name.lower()
    for keywords, code in _SERVICE_ITEM_TYPE_HINTS:
        if any(k in lower for k in keywords):
            return code
    return "FAB"


def provision_service_item(name: str, conn=None) -> Optional[int]:
    """
    Creates a new row in T_TimeSheetServiceItems for *name* and returns its ID.

    Called automatically by resolve_service_item_id(auto_provision=True) when
    the timesheet references a service item that does not yet exist in Access.
    After this call the item is available in Access's own timesheet form too,
    so it propagates naturally without any manual Access editing.

    Returns the new ID, or None if the insert fails.
    """
    if not name or not isinstance(name, str):
        return None
    name = name.strip()[:255]
    if not name:
        return None

    item_type = _infer_service_item_type(name)

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO T_TimeSheetServiceItems (ServiceItem, Type) VALUES (?, ?)",
            (name, item_type),
        )
        conn.commit()
        cursor.execute(
            "SELECT TOP 1 ID FROM T_TimeSheetServiceItems WHERE ServiceItem = ?", (name,)
        )
        row = cursor.fetchone()
        new_id = int(row[0]) if row and row[0] is not None else None
        print(
            f"[AUTO-PROVISION] Created service item '{name}' (Type={item_type}) "
            f"in Access T_TimeSheetServiceItems -> ID {new_id}",
            file=sys.stderr,
        )
        return new_id
    except Exception as e:
        print(
            f"[DEBUG] provision_service_item failed for '{name}': {e}", file=sys.stderr
        )
        return None
    finally:
        if _own_conn:
            conn.close()


def _normalise_name(*parts) -> str:
    """Collapse name parts to a single lowercase space-separated string."""
    return " ".join(" ".join(str(p or "") for p in parts).split()).lower()


def resolve_employee_id(full_name: str, conn=None) -> Optional[int]:
    """
    Looks up T_Contacts.ID by a display name like 'Hector I Hernandez'.

    The timesheet tables' Employee_ID points at T_Contacts, NOT at
    T_AppUsers.UserID — T_AppUsers holds only a handful of logins (1 'Brian',
    2 'Developer') while the timesheet rows carry contact IDs in the 2000s.
    Using resolve_user_id here would silently file hours against the wrong
    person, so this is deliberately a separate function.

    Matching is done in Python rather than SQL: candidates are narrowed by
    surname, then First/Middle/Last are normalised and compared. Access's `&`
    concatenation leaves a double space when Middle Name is empty, which an
    exact SQL comparison would miss.

    Returns None if there is no match, or if the surname is ambiguous and no
    candidate matches in full.
    """
    if not full_name or not isinstance(full_name, str):
        return None
    tokens = full_name.split()
    if not tokens:
        return None
    surname = tokens[-1]
    wanted = _normalise_name(full_name)

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT ID, [First Name], [Middle Name], [Last Name] "
            "FROM T_Contacts WHERE [Last Name] = ?",
            (surname.strip(),),
        )
        rows = cursor.fetchall()
        for row in rows:
            if _normalise_name(row[1], row[2], row[3]) == wanted:
                return int(row[0])
        # Fall back to first+last when the caller omitted a middle initial.
        for row in rows:
            if _normalise_name(row[1], row[3]) == wanted:
                return int(row[0])
        return None
    except Exception as e:
        print(f"[DEBUG] resolve_employee_id error for '{full_name}': {e}", file=sys.stderr)
        return None
    finally:
        if _own_conn:
            conn.close()


def resolve_employee_contact_id(display_name: str, conn=None) -> Optional[int]:
    """
    The contact id for a timesheet employee, preferring the owner-confirmed
    mapping over a name match.

    Workbook names are nicknames — 'Chris', 'Emanuel', 'Les' — and Access holds
    legal names, so `resolve_employee_id` cannot match a first name on its own
    and must not try: guessing here puts one person's hours on another's
    payroll. migrations/003 records the mapping once, confirmed by the owner,
    in Timesheet/timesheet.db employees.contact_id.

    Consulting it at resolve time, rather than only at enqueue time, is what
    lets an already-parked week heal. A queued payload froze
    `employee_contact_id: null` when the worker saved it; without this, linking
    the person in Access afterwards would fix nothing for the rows already in
    the queue and Retry would fail for the same reason forever.
    """
    if not display_name or not isinstance(display_name, str):
        return None

    contact_id = None
    try:
        # config puts the repo root on sys.path; importing it here keeps this
        # resolver usable from a bare script, not only from the running Hub.
        import config  # noqa: F401
        from Timesheet import db as _tdb

        tconn = _tdb.get_connection()
        try:
            row = tconn.execute(
                "SELECT contact_id FROM employees WHERE name = ? AND contact_id IS NOT NULL",
                (display_name.strip(),),
            ).fetchone()
            if row is not None:
                contact_id = row[0]
        finally:
            tconn.close()
    except Exception as e:  # noqa: BLE001
        if _os.environ.get("HUB_QUIET_RESOLVE") != "1":      # the merge tool has no Hub database beside it and passes the contact id itself
            print(f"[DEBUG] employee mapping lookup failed for '{display_name}': {e}",
                  file=sys.stderr)

    if contact_id is None:
        return resolve_employee_id(display_name, conn=conn)

    # The mapping is a local note about a remote table, so it can rot: a
    # contact can be deleted in Access long after being linked here. Filing
    # hours against an id that no longer exists would be worse than parking
    # the week, so the row is verified before it is trusted.
    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT ID FROM T_Contacts WHERE ID = ?", (int(contact_id),))
        if cursor.fetchone() is None:
            print(f"[DEBUG] mapped contact {contact_id} for '{display_name}' "
                  "no longer exists in T_Contacts", file=sys.stderr)
            return None
        return int(contact_id)
    except Exception as e:  # noqa: BLE001
        print(f"[DEBUG] resolve_employee_contact_id error for '{display_name}': {e}",
              file=sys.stderr)
        return None
    finally:
        if _own_conn:
            conn.close()


def resolve_job_contact_id(job_name: str, conn=None,
                            auto_provision: bool = False) -> Optional[int]:
    """
    Looks up the T_Contacts.ID a timesheet job refers to.

    T_TimeSheetDetails.Project_ID does NOT point at T_ProjectManagement — it
    points at T_Contacts. Every Project_ID already stored by the Access
    timesheet form resolves there and none of them exist in
    T_ProjectManagement, and the Access form's own Job Name list (Q_JobList)
    is built from contacts too. Jobs in this database are contact rows of type
    'Job-Location': the shop's non-project buckets live there as well
    ("Overhead" 2266, "Administrative" 2267, "Time Off" 2268).

    Resolving against T_ProjectManagement instead meant every single timesheet
    week failed with "project '<name>' not found" — 0 of 24 job names used in
    real entries could ever have matched.

    'Job-Location' is preferred over any other contact type: a customer and one
    of its job sites can share a name, and hours belong to the site.

    auto_provision: when True and the job is not found in T_Contacts, a minimal
                   Job-Location contact row is created automatically. Use during
                   sync so that new jobs entered in the timesheet propagate to
                   Access without requiring manual Access editing first.
    """
    if job_name is None:
        return None

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        name = str(job_name).strip()
        if not name:
            return None

        # A caller may already hold the contact id (the console, a re-queued
        # payload, a test). Accept it, but only after confirming the row exists
        # — echoing an unchecked number back would write a Project_ID pointing
        # at nothing.
        if name.isdigit():
            cursor.execute("SELECT TOP 1 ID FROM T_Contacts WHERE ID = ?", (int(name),))
            row = cursor.fetchone()
            if row:
                return int(row[0])
            return None
        cursor.execute(
            "SELECT TOP 1 ID FROM T_Contacts WHERE Company = ? AND [Contact Type] = ?",
            (name, "Job-Location"),
        )
        row = cursor.fetchone()
        if row is None:
            cursor.execute("SELECT TOP 1 ID FROM T_Contacts WHERE Company = ?", (name,))
            row = cursor.fetchone()
        if row is not None:
            return int(row[0]) if row[0] is not None else None
        if auto_provision:
            return provision_job_contact(name, conn=conn)
        return None
    except Exception as e:
        print(f"[DEBUG] resolve_job_contact_id error for '{job_name}': {e}", file=sys.stderr)
        return None
    finally:
        if _own_conn:
            conn.close()


def provision_job_contact(job_name: str, conn=None) -> Optional[int]:
    """
    Creates a minimal Job-Location contact row in T_Contacts for *job_name*
    and returns its new ID.

    Called automatically by resolve_job_contact_id(auto_provision=True) when
    the timesheet references a job site that does not yet exist in Access.
    The row is purposely minimal — only Company, Contact Type, Active, and
    DateCreated are set; the owner can enrich it in Access at any time.
    Because Access auto-increments the ID (COUNTER/AutoNumber) and the ODBC
    driver does not return @@IDENTITY reliably, the ID is fetched with a
    follow-up SELECT immediately after the INSERT.

    Returns the new ID, or None if the insert fails.
    """
    if not job_name or not isinstance(job_name, str):
        return None
    job_name = job_name.strip()[:50]
    if not job_name:
        return None

    from datetime import datetime as _dt

    _own_conn = conn is None
    if _own_conn:
        conn = get_connection()
    try:
        cursor = conn.cursor()
        now = _dt.now()
        cursor.execute(
            "INSERT INTO T_Contacts ([Contact Type], Company, Active, DateCreated, CreatedBy) "
            "VALUES (?, ?, ?, ?, ?)",
            ("Job-Location", job_name, True, now, "AccessHub-AutoProvision"),
        )
        conn.commit()
        # Fetch the just-inserted row by Company + type (most specific safe query)
        cursor.execute(
            "SELECT TOP 1 ID FROM T_Contacts "
            "WHERE Company = ? AND [Contact Type] = ? "
            "ORDER BY ID DESC",
            (job_name, "Job-Location"),
        )
        row = cursor.fetchone()
        new_id = int(row[0]) if row and row[0] is not None else None
        print(
            f"[AUTO-PROVISION] Created job contact '{job_name}' "
            f"in Access T_Contacts (Job-Location) -> ID {new_id}",
            file=sys.stderr,
        )
        return new_id
    except Exception as e:
        print(
            f"[DEBUG] provision_job_contact failed for '{job_name}': {e}", file=sys.stderr
        )
        return None
    finally:
        if _own_conn:
            conn.close()

