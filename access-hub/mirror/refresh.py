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
import os
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import config
import job_sync
from mirror.images import has_picture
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
# Recipient_Email / Duplicate_Of are the columns behind "copy this quote for another recipient"; an older database lacks them.
INQUIRIES_SQL_DUP = INQUIRIES_SQL.replace("DateModified FROM", "DateModified, Do_Not_Contact, Recipient_Email, Duplicate_Of FROM")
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
CONTACTS_SQL = (
    "SELECT ID, [Contact Type], Company, [First Name], [Middle Name], [Last Name], [Job Title], [Cert Contractor], [Business Phone], "
    "Extension, [Direct Phone-1], [Direct Phone-2], [Mobile Phone-1], [Mobile Phone-2], [Fax Number], [E-mail Address], [Web Page], "
    "[Address-1], [Address-2], City, State, ZIP, Country, [Tax Status], [Payment Terms], [Credit Limit], Notes, "
    "Active, DateCreated, DateModified, CreatedBy, ModifiedBy FROM T_Contacts"
)
CONTACT_TYPES_SQL = "SELECT [Type] FROM T_ContactType ORDER BY [Type]"
CONTACT_STATES_SQL = "SELECT [State Name], [USPS Abbreviation] FROM T_USStates ORDER BY [State Name]"
CONTACT_TERMS_SQL = "SELECT ID, [Payment Term] FROM T_PaymentTerms ORDER BY ID"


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
    Lowercased filename stems of the flat Part Images folder (one SMB listdir), and the same stems with spaces, dashes and
    underscores taken out (so 'CBF 101-GL' finds 'cbf101gl.jpg').
    Returns None if the folder is unreachable — callers then fall back to the
    PartPicture column alone.
    """
    import os
    from mirror.images import norm_name
    base = config.PART_IMAGE_BASE_DIR
    try:
        stems = set()
        for name in os.listdir(base):
            stem, ext = os.path.splitext(name)
            if ext.lower() in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"):
                stems.add(stem.lower())
                stems.add(norm_name(stem))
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
            has_image = has_picture(cbf, vendor_part_no, pic, image_stems)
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
                    "first_name": first,
                    "display_name": company or contact_name or f"Contact #{cid}",
                    "email": email,
                    "phone": phone,
                    "address": address,
                }

        # 3. Inquiries
        for sql in (INQUIRIES_SQL_DUP, INQUIRIES_SQL_DNC, INQUIRIES_SQL):
            try:
                cur.execute(sql)
                break
            except Exception:  # noqa: BLE001 - those columns are not added yet: try the older shape
                if sql is INQUIRIES_SQL:
                    raise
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

            override = str(r.get("Recipient_Email") or "").strip()      # a copy made for another recipient names who it goes to
            rows.append({
                "inquiry_id": inq_id,
                "inquiry_number": (r.get("Inquiry_Number") or "").strip(),
                "inquiry_date": date_str,
                "customer_id": cust_id,
                "customer_name": cust["display_name"] if cust else "",
                "customer_company": cust["company"] if cust else "",
                "contact_first_name": cust["first_name"] if cust else "",
                "contact_name": cust["contact_name"] if cust else "",
                "customer_email": override or (cust["email"] if cust else ""),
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
                "has_customer_email": bool(override or (cust and cust.get("email"))),
                "is_broken_link": is_broken,
                "do_not_contact": _truthy(r.get("Do_Not_Contact")),
                "duplicate_of": _coerce_id(r.get("Duplicate_Of")),
                "recipient_override": override,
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


def refresh_finishes(store: Optional[MirrorStore] = None, reader: Optional[Callable] = None) -> Optional[dict]:
    """Copy the finish list from DnM DB.accdb (read-only). A file that cannot be opened keeps the last good list; returns None then."""
    import parts_access
    store = store or mirror_store()
    try:
        rows = (reader or (lambda: parts_access.read_finishes(config.DNM_DB_PATH)))()
    except Exception as e:  # noqa: BLE001 - the Parts page still works from the last copy
        store.set_meta("finishes_error", str(e)[:200])
        log.info("mirror: finishes not refreshed (%s)", e)
        return None
    n = store.replace_finishes(rows)
    store.set_meta("finishes_error", "")
    store.set_meta("finishes_synced_at", datetime.now(timezone.utc).isoformat())
    return {"finishes": n}


def refresh_part_cards(store: Optional[MirrorStore] = None, conn_factory: Optional[ConnFactory] = None) -> dict:
    """Copy every part (names resolved, purchase price worked out) and the lookup lists into the mirror for the Parts screen."""
    import parts_access
    import parts_rules
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        rows = parts_access.read_all_rows(cur)
        prices = parts_access.invoice_prices(cur)
        look = {"types": [], "vendors": [], "uoms": []}
        prev = store.get_meta("part_lookups") or {}
        for key, sql in (("types", "SELECT ID, Part_Type FROM T_PartType ORDER BY Part_Type"),
                         ("vendors", "SELECT ID, Company FROM T_Contacts WHERE [Contact Type] = 'Vendor' ORDER BY Company"),
                         ("uoms", "SELECT ID, UOM FROM T_UOM ORDER BY UOM")):
            try:
                cur.execute(sql)
                look[key] = [{"id": int(r[0]), "name": (r[1] or "").strip()} for r in cur.fetchall()]
            except Exception as e:  # noqa: BLE001 - keep the last good list
                look[key] = list(prev.get(key) or [])
                log.info("mirror: part lookup %s skipped (%s)", key, e)
        names = {}
        try:
            cur.execute("SELECT ID, Company FROM T_Contacts")
            names = {int(r[0]): (r[1] or "").strip() for r in cur.fetchall()}
        except Exception as e:  # noqa: BLE001
            log.info("mirror: contact names for parts skipped (%s)", e)
    finally:
        conn.close()
    types = {t["id"]: t["name"] for t in look["types"]}
    uoms = {u["id"]: u["name"] for u in look["uoms"]}
    fin = {f["id"]: f for f in store.get_finishes()}
    stems = _scan_image_folder()
    for r in rows:
        f = fin.get(r.get("finish_id"))
        r["part_type"] = types.get(r.get("part_type_id"), "")
        r["vendor"] = names.get(r.get("vendor_id"), "")
        r["manufacturer"] = names.get(r.get("manufacturer_id"), "")
        r["price_uom"] = uoms.get(r.get("price_uom_id"), "")
        r["finish"] = (f or {}).get("color") or (f or {}).get("description") or ""
        r["finish_code"] = (f or {}).get("code") or ""
        r["purchase_price"] = parts_rules.list_price(prices.get(r["id"]), r.get("effective_purchase_price"))
        r["has_image"] = has_picture((r.get("cbf_part_no") or "").strip(), (r.get("vendor_part_no") or "").strip(), r.get("part_picture") or "", stems)
    n = store.replace_part_cards(rows)
    store.set_meta("part_lookups", look)
    store.set_meta("part_contact_names", {str(k): v for k, v in names.items()})
    store.set_meta("parts_synced_at", datetime.now(timezone.utc).isoformat())
    return {"part_cards": n}


def refresh_purchase_docs(store: Optional[MirrorStore] = None, conn_factory: Optional[ConnFactory] = None) -> dict:
    """Copy every purchase document header (names, line count and total worked out) and the purchasing lookup lists into the mirror
    for the Purchasing screen. Lines are not copied: the card reads them live from Access."""
    import purchasing_access
    import purchasing_rules
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        rows = purchasing_access.read_all_docs(cur)
        totals = purchasing_access.read_totals(cur)
        look = purchasing_access.read_lookups(cur, store.get_meta("purchasing_lookups") or {})
        try:
            cur.execute(purchasing_access.CONTACT_NAMES_SQL)
            names = {str(int(r[0])): (r[1] or "").strip() for r in cur.fetchall()}
        except Exception as e:  # noqa: BLE001 - keep the last good names
            names = store.get_meta("purchasing_contact_names") or {}
            log.info("mirror: contact names for purchasing skipped (%s)", e)
        try:
            attach = purchasing_access.read_attachment_counts(cur)
        except Exception as e:  # noqa: BLE001 - keep the last good counts
            attach = None
            log.info("mirror: attachment counts for purchasing skipped (%s)", e)
        try:
            lines = purchasing_access.read_all_lines(cur)
        except Exception as e:  # noqa: BLE001 - keep the last good Item list
            lines = None
            log.info("mirror: purchase lines for the Item list skipped (%s)", e)
    finally:
        conn.close()
    maps = purchasing_rules.name_maps(look, names)
    out = []
    for r in rows:
        n, total = totals.get(r["id"], (0, 0.0))
        out.append({**purchasing_rules.with_names(r, maps), "line_count": n, "total": total})
    count = store.replace_purchase_docs(out)
    if lines is not None:
        by_id, parts = {r["id"]: r for r in out}, store.part_names()
        uoms = {u["id"]: u["name"] for u in look.get("uoms", [])}
        store.replace_purchase_items([purchasing_rules.item_row(ln, by_id[ln["doc_id"]], parts.get(ln.get("part_id")), uoms)
                                      for ln in lines if ln.get("doc_id") in by_id])
    store.set_meta("purchasing_lookups", look)
    store.set_meta("purchasing_contact_names", names)
    if attach is not None:
        store.set_meta("purchase_attach_counts", {str(k): v for k, v in attach.items()})
    store.set_meta("purchasing_synced_at", datetime.now(timezone.utc).isoformat())
    return {"purchase_docs": count}


def refresh_invoices(store: Optional[MirrorStore] = None, conn_factory: Optional[ConnFactory] = None) -> dict:
    """Copy every invoice header (customer and job names, the job's outstanding balance) and the invoice lookup lists and settings into
    the mirror for the Invoice screen. Lines and payments are not copied: the card reads them live. Before the tables tool has run on
    the back end the lists and settings are still copied and 'invoice_tables_missing' names the missing tables (the page explains it)."""
    import invoice_access
    import invoice_rules
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        missing = invoice_access.missing_tables(conn)
        cur = conn.cursor()
        look = invoice_access.read_lookups(cur, store.get_meta("invoice_lookups") or {})
        cfg = invoice_access.read_settings_rows(cur) or store.get_meta("invoice_settings") or {}   # a failed read returns {}: keep the last
        rows, paid = [], {}
        if not missing:
            rows = invoice_access.read_all_invoices(cur)
            paid = invoice_access.read_payment_totals(cur)
    finally:
        conn.close()
    store.set_meta("invoice_lookups", look)
    store.set_meta("invoice_settings", cfg)
    import invoice_packages
    invoice_rules.use(look, invoice_rules.settings(cfg))           # the types, statuses and freight rules the client edits in Access
    invoice_packages.use(look, invoice_rules.settings(cfg))
    store.set_meta("invoice_tables_missing", missing)
    store.set_meta("invoice_received", {str(k): str(v) for k, v in paid.items()})
    if missing:
        store.set_meta("invoices_synced_at", datetime.now(timezone.utc).isoformat())
        return {"invoices": None, "missing": missing}
    maps = invoice_rules.name_maps(look)
    by_job: dict = {}
    for r in rows:
        by_job.setdefault(r.get("inquiry_id"), []).append(r)
    out = []
    for job, items in by_job.items():
        bal = float(invoice_rules.job_balance(items, paid.get(job, 0))["outstanding"])
        out += [{**invoice_rules.with_names(r, maps), "balance": bal} for r in items]
    count = store.replace_invoices(out)
    store.set_meta("invoices_synced_at", datetime.now(timezone.utc).isoformat())
    return {"invoices": count}


def refresh_contacts(
    store: Optional[MirrorStore] = None,
    conn_factory: Optional[ConnFactory] = None,
) -> dict:
    """Copy every contact (never Password, ProfilePicture or Documents) and the lookup lists into the mirror for the Contacts screen."""
    import contacts_rules
    store = store or mirror_store()
    conn = (conn_factory or _default_conn_factory)()
    try:
        cur = conn.cursor()
        cur.execute(CONTACTS_SQL)
        raw = _rows_as_dicts(cur)
        prev = store.get_meta("contacts_lookups") or {}
        look = {"types": [], "states": [], "payment_terms": []}
        for key, sql, make in (("types", CONTACT_TYPES_SQL, lambda r: r[0]),
                               ("states", CONTACT_STATES_SQL, lambda r: {"name": r[0], "abbr": r[1]}),
                               ("payment_terms", CONTACT_TERMS_SQL, lambda r: {"id": int(r[0]), "name": r[1]})):
            try:
                cur.execute(sql)
                look[key] = [make(r) for r in cur.fetchall()]
            except Exception as e:  # noqa: BLE001 - a failing lookup keeps its last good list; it must not stop the contacts copy
                look[key] = list(prev.get(key) or [])
                log.info("mirror: contact lookup %s skipped, kept the previous list (%s)", key, e)
    finally:
        conn.close()
    rows = []
    for r in raw:
        row = {k: r.get(contacts_rules.COLUMN_OF[k]) for k in contacts_rules.KEYS}
        row["id"] = int(r["ID"])
        row["active"] = bool(r["Active"]) if r.get("Active") is not None else True
        for k, col in (("date_created", "DateCreated"), ("date_modified", "DateModified")):
            v = r.get(col)
            row[k] = v.replace(microsecond=0).isoformat() if hasattr(v, "isoformat") else (str(v) if v else None)
        row["created_by"], row["modified_by"] = r.get("CreatedBy"), r.get("ModifiedBy")
        for k in contacts_rules.KEYS:
            if isinstance(row[k], str):
                row[k] = row[k].strip() or None
        if row.get("credit_limit") is not None:  # Access Currency arrives as Decimal, which sqlite cannot bind
            row["credit_limit"] = float(row["credit_limit"])
        rows.append(row)
    n = store.replace_contacts(rows)
    store.set_meta("contacts_lookups", look)
    store.set_meta("contacts_synced_at", datetime.now(timezone.utc).isoformat())
    return {"contacts": n}



def refresh_board(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Keep the Project Release Status board in step with Access (Q_JobList + every T_ProjectManagement row). None = no Access."""
    import board_sync
    return board_sync.sync()


def refresh_service_items(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Add to Access any service item the worker pick list offers that Access lacks, and requeue weeks parked on it."""
    import service_items_access
    return service_items_access.sync()


def refresh_timeoff(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Keep the Hub's time-off cache current with Access (T_Timeoff_logs / _Balances / _Policy). None = no Access."""
    import timeoff_access
    return timeoff_access.sync_cache()


def refresh_email_settings(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Keep the Hub's copy of the alert rules and follow-up templates current with Access (T_Email_*). None = no Access."""
    import email_access
    return email_access.sync_cache()


def refresh_followups(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Keep the Hub's copy of the follow-up schedules and settings current with Access (T_Followup_*). None = no Access."""
    import followup_access
    return followup_access.sync_cache()


def refresh_outbox(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Keep the Hub's outbox in step with Access (T_Email_Outbox). None = no Access."""
    import outbox_access
    return outbox_access.sync_cache()


def refresh_weeks(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Keep the Hub's copy of the weekly sign-off current with Access (T_Timesheet_Weeks). None = no Access."""
    import weeks_access
    return weeks_access.sync_cache()


def refresh_clock(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Bring clock punches made or changed in Access into the Hub's clock log (T_TimeSheetClocking / T_EmployeeClocking). None = no Access."""
    import clock_access
    return clock_access.sync_cache()


def refresh_workers(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Keep the timesheet workers' PIN and active flag in step with their contacts in Access, both ways. None = no Access."""
    import employees_access
    return employees_access.sync_cache()


def refresh_entries(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Bring timesheet lines typed or changed directly in Access (the last 10 weeks) into the Hub. None = no Access."""
    import entries_access
    return entries_access.sync_cache()


def refresh_access_levels(store: Optional[MirrorStore] = None) -> Optional[dict]:
    """Keep the Hub's copy of the timesheet access levels current with Access. None = no Access."""
    import access_perms
    return access_perms.sync_cache()


def refresh_all(store: Optional[MirrorStore] = None) -> dict:
    """Refresh parts, projects, inquiries and the timesheet job list. Each stage is independent; one failing does not block the others."""
    store = store or mirror_store()
    result: dict[str, Any] = {"parts": None, "projects": None, "inquiries": None, "jobs": None, "board": None, "service_items": None, "timeoff": None, "email": None, "followups": None, "outbox": None, "weeks": None, "access": None, "clock": None, "workers": None, "entries": None, "contacts": None, "part_cards": None, "finishes": None, "purchasing": None, "invoices": None, "errors": []}
    stages = (("parts", refresh_parts), ("finishes", refresh_finishes), ("part_cards", refresh_part_cards), ("purchasing", refresh_purchase_docs),
              ("invoices", refresh_invoices), ("projects", refresh_projects),
              ("inquiries", refresh_inquiries), ("jobs", refresh_jobs), ("board", refresh_board), ("service_items", refresh_service_items), ("timeoff", refresh_timeoff),
              ("email", refresh_email_settings), ("followups", refresh_followups), ("outbox", refresh_outbox), ("weeks", refresh_weeks), ("access", refresh_access_levels), ("workers", refresh_workers), ("clock", refresh_clock), ("entries", refresh_entries), ("contacts", refresh_contacts))
    for stage, fn in stages:
        try:
            result[stage] = fn(store)
        except Exception as e:  # noqa: BLE001 - batch must continue
            log.warning("mirror: %s refresh failed: %s", stage, e)
            result["errors"].append({"stage": stage, "error": str(e)})
    store.set_meta("last_refresh_result", result)
    return result
