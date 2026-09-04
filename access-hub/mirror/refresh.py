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
from typing import Any, Callable, Optional

import config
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


def _rows_as_dicts(cursor) -> list[dict]:
    cols = [d[0] for d in cursor.description]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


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


def refresh_all(store: Optional[MirrorStore] = None) -> dict:
    """Refresh both. Each half is independent; one failing does not block the other."""
    store = store or mirror_store()
    result: dict[str, Any] = {"parts": None, "projects": None, "errors": []}
    for stage, fn in (("parts", refresh_parts), ("projects", refresh_projects)):
        try:
            result[stage] = fn(store)
        except Exception as e:  # noqa: BLE001 - batch must continue
            log.warning("mirror: %s refresh failed: %s", stage, e)
            result["errors"].append({"stage": stage, "error": str(e)})
    store.set_meta("last_refresh_result", result)
    return result
