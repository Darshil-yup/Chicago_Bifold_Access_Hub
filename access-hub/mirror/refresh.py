"""
mirror.refresh — pull the parts catalogue and project list out of MS Access
(read-only) and load them into the local MirrorStore.

Runs as: a one-shot at startup, then on a timer (config.MIRROR_REFRESH_SECONDS),
and on demand from the dashboard.

Verified against the live schema (access_schema.json), 2026-09-03
--------------------------------------------------------------
T_Parts (1547 rows)
    CBFPartNumber   text      — the key the app uses
    PartType_ID     -> T_PartType.ID -> Part_Type            (Crate/Extrusion/...)
    Finish_ID       -> MetalFinishes.MetalFinishID -> ShortCode / Description
    Vendor_ID       -> T_Contacts.ID (rows where [Contact Type]='Vendor') -> Company
    VendorPartNumber, PartDescription, Discontinued ('Yes'/'No')
    PartPicture     text filename (often empty)

    NOTE: the ACE ODBC driver returns PartType_ID and Vendor_ID as raw
    little-endian bytes in a `str`, not ints. _coerce_fk() handles that.
    We resolve the lookups in Python (3 tiny tables) rather than JOIN, because
    CLng() casts inside a JOIN blow up on NULL FKs.

Projects
    Number  = T_Inquiry.Inquiry_Number   (e.g. "2024-0820-03")
    Name    = T_Inquiry.Project_Info
    Status  = T_ProjectStatus.Status via T_ProjectManagement.Project_Status
              (NULL for ~85% of rows — see config.PROJECT_OPEN_MODE)
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import config
import job_sync
from mirror.store import MirrorStore, mirror_store

log = logging.getLogger("hub.mirror.refresh")

ConnFactory = Callable[[], Any]

# ── SQL ─────────────────────────────────────────────────────────────────────
PARTS_SQL = (
    "SELECT CBFPartNumber, PartType_ID, Finish_ID, Vendor_ID, VendorPartNumber, "
    "PartDescription, Discontinued, PartPicture FROM T_Parts"
)
PART_TYPE_SQL = "SELECT ID, Part_Type FROM T_PartType"
FINISH_SQL = "SELECT MetalFinishID, ShortCode, Description FROM MetalFinishes"
VENDOR_SQL = "SELECT ID, Company FROM T_Contacts WHERE [Contact Type] = 'Vendor'"

PROJECTS_SQL = (
    "SELECT i.Inquiry_Number, i.Project_Info, i.Customer_ID, i.Inquiry_Date, "
    "pm.Project_Status, ps.Status "
    "FROM ((T_ProjectManagement pm "
    "INNER JOIN T_Inquiry i ON pm.Inquiry_ID = i.Inquiry_ID) "
    "LEFT JOIN T_ProjectStatus ps ON pm.Project_Status = ps.ID) "
    "WHERE i.Inquiry_Number IS NOT NULL"
)
CUSTOMER_SQL = (
    "SELECT ID, Company FROM T_Contacts "
    "WHERE [Contact Type] LIKE 'Customer%' OR [Contact Type] = 'Job-Location'"
)

INQUIRIES_SQL = (
    "SELECT Inquiry_ID, Inquiry_Number, Customer_ID, Project_ID, "
    "Shipping_Address_Same, Shipping_ID, Source, Inquiry_Date, "
    "Contact_Persons_Role, Project_Type, Project_Info, Project_Details, "
    "Inquiry_Status, Recorded_By, DateCreated, DateModified "
    "FROM T_Inquiry"
)
# Do_Not_Contact is a 1.6.3 column the client's database may not have yet: the refresh tries the
# query with it and falls back to the old one, so an older database keeps working.
INQUIRIES_SQL_DNC = INQUIRIES_SQL.replace("DateModified FROM", "DateModified, Do_Not_Contact FROM")
INQUIRY_STATUS_SQL = "SELECT ID, Inquiry_Status FROM T_InquiryStatus"
INQUIRY_SOURCE_SQL = "SELECT ID, Source FROM T_InquirySource"
CUSTOMER_ROLE_SQL = "SELECT ID, Role FROM T_CustomerRole"
PROJECT_TYPE_SQL = "SELECT ID, Project_Type FROM T_ProjectType"
ALL_CONTACTS_SQL = (
    "SELECT ID, [Contact Type], Company, [First Name], [Last Name], "
    "[E-mail Address], [Business Phone], [Mobile Phone-1], "
    "[Address-1], [Address-2], City, State, ZIP "
    "FROM T_Contacts"
)


def _coerce_fk(value: Any) -> Optional[int]:
    """ACE ODBC hands some Number columns back as raw LE bytes in a str."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
    elif isinstance(value, str):
        raw = value.encode("latin-1", errors="ignore")
    else:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    if not raw or len(raw) > 8:
        return None
    n = int.from_bytes(raw, "little")
    return n or None


def _coerce_id(value: Any) -> Optional[int]:
    """Coerce int, byte string, or numeric string to int ID."""
    if value is None or value == "":
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        v = value.strip()
        if v.isdigit():
            return int(v)
    return _coerce_fk(value)


def _rows_as_dicts(cursor) -> list[dict]:
    cols = [d[0] for d in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


def _truthy(v) -> int:
    """Access flag as 1/0: accepts 1/0, Yes/No (-1/True) and text."""
    if v is None:
        return 0
    if isinstance(v, str):
        return 1 if v.strip().lower() in ("1", "-1", "true", "yes", "y") else 0
    try:
        return 1 if int(v) != 0 else 0
    except (TypeError, ValueError):
        return 0


def _default_conn_factory():
    from access_bridge_test import get_connection  # lazy: no driver needed to import
    return get_connection()


def _scan_image_folder() -> Optional[set[str]]:
    """
    Lowercased filename stems of the flat Part Images folder (one SMB listdir).
    Returns None if the folder is unreachable — callers then fall back to the
    PartPicture column alone.
    """
    import os
    base = config.PART_IMAGE_BASE_DIR
    try:
        stems = set()
        for name in os.listdir(base):
            stem, ext = os.path.splitext(name)
            if ext.lower() in (".jpg", ".jpeg", ".png"):
                stems.add(stem.lower())
        log.info("mirror: image folder scan — %d files in %s", len(stems), base)
        return stems
    except OSError as e:
        log.info("mirror: image folder not scannable (%s) — using PartPicture only", e)
        return None


# ── parts ──────────────────────────────────────────────────────────────────
def _load_lookups(cur) -> dict[str, dict]:
    cur.execute(PART_TYPE_SQL)
    part_types = {r[0]: (r[1] or "") for r in cur.fetchall()}

    cur.execute(FINISH_SQL)
    finishes: dict[int, str] = {}
    finish_desc: dict[int, str] = {}
    for r in cur.fetchall():
        finishes[r[0]] = r[1] or ""
        finish_desc[r[0]] = r[2] or ""

    cur.execute(VENDOR_SQL)
    vendors = {_coerce_fk(r[0]): (r[1] or "") for r in cur.fetchall()}

    return {
        "part_type": part_types,
        "finish": finishes,
        "finish_desc": finish_desc,
        "vendor": vendors,
    }


def refresh_parts(
    store: Optional[MirrorStore] = None,
    conn_factory: Optional[ConnFactory] = None,
) -> int:
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        lk = _load_lookups(cur)
        cur.execute(PARTS_SQL)
        src = _rows_as_dicts(cur)

        image_stems = _scan_image_folder()  # set of "<cbf>".lower(), or None

        rows = []
        for r in src:
            cbf = (r.get("CBFPartNumber") or "").strip()
            if not cbf:
                continue
            pic = (r.get("PartPicture") or "").strip()
            fin_id = _coerce_fk(r.get("Finish_ID"))
            vendor_part_no = (r.get("VendorPartNumber") or "").strip()
            # has_image: a file in the flat folder named after the CBF number or,
            # failing that, the vendor part number (covers ~1.5% more real matches
            # measured against the client's folder) — else a PartPicture value.
            if image_stems is None:
                has_image = bool(pic)
            else:
                has_image = (
                    cbf.lower() in image_stems
                    or (bool(vendor_part_no) and vendor_part_no.lower() in image_stems)
                    or bool(pic)
                )
            rows.append({
                "cbf_part_no": cbf,
                "part_type": lk["part_type"].get(_coerce_fk(r.get("PartType_ID")), ""),
                "vendor": lk["vendor"].get(_coerce_fk(r.get("Vendor_ID")), ""),
                "vendor_part_no": vendor_part_no,
                "finish": lk["finish"].get(fin_id, ""),
                "finish_description": lk["finish_desc"].get(fin_id, ""),
                "part_description": (r.get("PartDescription") or "").strip(),
                "discontinued": str(r.get("Discontinued") or "").strip().lower() == "yes",
                "image_ref": f"partpicture:{pic}" if pic else None,
                "has_image": has_image,
            })

        count = store.replace_parts(rows)
        log.info("mirror: parts refreshed (%d rows)", count)
        return count
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ── projects ───────────────────────────────────────────────────────────────
def _project_is_open(status_code: Optional[int], status_text: str) -> bool:
    mode = config.PROJECT_OPEN_MODE
    if mode == "status_range":
        return (
            status_code is not None
            and config.PROJECT_ACTIVE_STATUS_MIN <= status_code <= config.PROJECT_ACTIVE_STATUS_MAX
        )
    if mode == "status_in":
        return status_text.strip().lower() in config.PROJECT_OPEN_STATUSES
    return True  # "all"


def refresh_projects(
    store: Optional[MirrorStore] = None,
    conn_factory: Optional[ConnFactory] = None,
) -> int:
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        try:
            cur.execute(CUSTOMER_SQL)
            customers = {_coerce_fk(r[0]): (r[1] or "").strip() for r in cur.fetchall()}
        except Exception as e:  # noqa: BLE001 - name is a nicety, not required
            log.warning("mirror: customer lookup failed (%s); project names will be sparse", e)
            customers = {}

        cur.execute(PROJECTS_SQL)
        src = _rows_as_dicts(cur)

        # An Inquiry_Number can have several T_ProjectManagement rows. Collapse to
        # one project per number; it is "open" if ANY of its rows is active, and
        # we keep the first non-empty name we see.
        by_num: dict[str, dict] = {}
        for r in src:
            num = (r.get("Inquiry_Number") or "").strip()
            if not num:
                continue
            status_text = (r.get("Status") or "").strip()
            status_code = _coerce_fk(r.get("Project_Status"))
            is_open_row = _project_is_open(status_code, status_text)
            name = (r.get("Project_Info") or "").strip() \
                or customers.get(_coerce_fk(r.get("Customer_ID")), "")

            entry = by_num.get(num)
            if entry is None:
                by_num[num] = {
                    "project_number": num,
                    "project_name": name,
                    "status": "open" if is_open_row else "close",
                    "access_status": status_text or (f"code {status_code}" if status_code else ""),
                }
            else:
                if is_open_row:
                    entry["status"] = "open"
                    if status_text:
                        entry["access_status"] = status_text
                if not entry["project_name"] and name:
                    entry["project_name"] = name

        rows = list(by_num.values())
        count = store.replace_projects(rows)
        open_ct = sum(1 for x in rows if x["status"] == "open")
        log.info("mirror: projects refreshed (%d total, %d active)", count, open_ct)
        return count
    finally:
        try:
            conn.close()
        except Exception:
            pass


def refresh_inquiries(
    store: Optional[MirrorStore] = None,
    conn_factory: Optional[ConnFactory] = None,
) -> int:
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()

        # 1. Lookups
        cur.execute(INQUIRY_STATUS_SQL)
        status_map = {_coerce_id(r[0]): (r[1] or "").strip() for r in cur.fetchall()}

        cur.execute(INQUIRY_SOURCE_SQL)
        source_map = {_coerce_id(r[0]): (r[1] or "").strip() for r in cur.fetchall()}

        cur.execute(CUSTOMER_ROLE_SQL)
        role_map = {_coerce_id(r[0]): (r[1] or "").strip() for r in cur.fetchall()}

        cur.execute(PROJECT_TYPE_SQL)
        proj_type_map = {_coerce_id(r[0]): (r[1] or "").strip() for r in cur.fetchall()}

        # 2. Contacts map
        cur.execute(ALL_CONTACTS_SQL)
        contact_src = _rows_as_dicts(cur)
        contacts_by_id: dict[int, dict] = {}
        for c in contact_src:
            cid = _coerce_id(c.get("ID"))
            if cid is not None:
                first = (c.get("First Name") or "").strip()
                last = (c.get("Last Name") or "").strip()
                contact_name = f"{first} {last}".strip()
                company = (c.get("Company") or "").strip()
                email = (c.get("E-mail Address") or "").strip()
                phone = (c.get("Business Phone") or c.get("Mobile Phone-1") or "").strip()

                addr_parts = [
                    (c.get("Address-1") or "").strip(),
                    (c.get("Address-2") or "").strip(),
                    (c.get("City") or "").strip(),
                    (c.get("State") or "").strip(),
                    (c.get("ZIP") or "").strip(),
                ]
                address = ", ".join(p for p in addr_parts if p)

                contacts_by_id[cid] = {
                    "company": company,
                    "contact_name": contact_name,
                    "display_name": company or contact_name or f"Contact #{cid}",
                    "email": email,
                    "phone": phone,
                    "address": address,
                }

        # 3. Inquiries
        try:
            cur.execute(INQUIRIES_SQL_DNC)
        except Exception:  # noqa: BLE001 - column not added yet
            cur.execute(INQUIRIES_SQL)
        inq_src = _rows_as_dicts(cur)

        rows = []
        for r in inq_src:
            inq_id = _coerce_id(r.get("Inquiry_ID"))
            if inq_id is None:
                continue

            cust_id = _coerce_id(r.get("Customer_ID"))
            proj_site_id = _coerce_id(r.get("Project_ID"))

            cust = contacts_by_id.get(cust_id) if cust_id else None
            site = contacts_by_id.get(proj_site_id) if proj_site_id else None

            is_broken = False
            if cust_id is not None and cust_id not in contacts_by_id:
                is_broken = True

            status_id = _coerce_id(r.get("Inquiry_Status"))
            source_id = _coerce_id(r.get("Source"))
            role_id = _coerce_id(r.get("Contact_Persons_Role"))
            pt_id = _coerce_id(r.get("Project_Type"))

            inq_date = r.get("Inquiry_Date")
            date_str = ""
            if inq_date is not None:
                if hasattr(inq_date, "strftime"):
                    date_str = inq_date.strftime("%Y-%m-%d")
                else:
                    date_str = str(inq_date)[:10]

            rows.append({
                "inquiry_id": inq_id,
                "inquiry_number": (r.get("Inquiry_Number") or "").strip(),
                "inquiry_date": date_str,
                "customer_id": cust_id,
                "customer_name": cust["display_name"] if cust else "",
                "customer_company": cust["company"] if cust else "",
                "customer_email": cust["email"] if cust else "",
                "customer_phone": cust["phone"] if cust else "",
                "project_id": proj_site_id,
                "job_site_name": site["display_name"] if site else "",
                "job_site_address": site["address"] if site else "",
                "status_id": status_id,
                "status_name": status_map.get(status_id, ""),
                "source_id": source_id,
                "source_name": source_map.get(source_id, ""),
                "role_id": role_id,
                "role_name": role_map.get(role_id, ""),
                "project_type_id": pt_id,
                "project_type_name": proj_type_map.get(pt_id, ""),
                "project_info": (r.get("Project_Info") or "").strip(),
                "project_details": (r.get("Project_Details") or "").strip(),
                "recorded_by": str(r.get("Recorded_By") or "").strip(),
                "has_customer_email": bool(cust and cust.get("email")),
                "is_broken_link": is_broken,
                "do_not_contact": _truthy(r.get("Do_Not_Contact")),
            })

        count = store.replace_inquiries(rows)
        # Keep Access's own lookup lists (in ID order) so the console's status / source filters
        # read exactly like T_InquiryStatus / T_InquirySource, including entries nobody uses yet.
        store.set_meta("inquiry_status_lookup",
                       [{"id": k, "name": v} for k, v in sorted(status_map.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)) if k is not None])
        store.set_meta("inquiry_source_lookup",
                       [{"id": k, "name": v} for k, v in sorted(source_map.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)) if k is not None])
        log.info("mirror: inquiries refreshed (%d total)", count)
        return count
    finally:
        try:
            conn.close()
        except Exception:
            pass


def refresh_jobs(
    store: Optional[MirrorStore] = None,
    conn_factory: Optional[ConnFactory] = None,
) -> Optional[dict]:
    """
    Make the timesheet job list follow Access's Q_JobList (see job_sync). Returns what changed, or
    None when this database has no such query, in which case the existing list is left alone.
    """
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        try:
            cur.execute(job_sync.JOBS_SQL)
        except Exception as e:  # noqa: BLE001 - driver error types vary
            if "Q_JobList" in str(e) or "no such table" in str(e).lower():
                log.info("mirror: Access has no Q_JobList query; timesheet job list left as it is")
                return None
            raise
        rows = cur.fetchall()
    finally:
        conn.close()
    result = job_sync.apply_access_jobs(rows, state=store)
    store.set_meta("jobs_synced_at", datetime.now(timezone.utc).isoformat())
    return result


def refresh_all(store: Optional[MirrorStore] = None) -> dict:
    """Refresh parts, projects, inquiries and the timesheet job list. Each stage is independent; one failing does not block the others."""
    store = store or mirror_store()
    result: dict[str, Any] = {"parts": None, "projects": None, "inquiries": None, "jobs": None, "errors": []}
    stages = (("parts", refresh_parts), ("projects", refresh_projects),
              ("inquiries", refresh_inquiries), ("jobs", refresh_jobs))
    for stage, fn in stages:
        try:
            result[stage] = fn(store)
        except Exception as e:  # noqa: BLE001 - batch must continue
            log.warning("mirror: %s refresh failed: %s", stage, e)
            result["errors"].append({"stage": stage, "error": str(e)})
    store.set_meta("last_refresh_result", result)
    return result
