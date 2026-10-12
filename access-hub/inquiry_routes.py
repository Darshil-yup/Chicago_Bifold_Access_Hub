"""
Inquiry routes for Chicago BiFold Access Hub.
Serves inquiry pipeline data, search, filtering, detail, and CSV export from the local MirrorStore.
Requires dashboard session authentication (require_dashboard).
"""
from __future__ import annotations

import csv
import io
import logging
import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field

import dashboard_auth
from mailer import quote_response, reminder_scheduler, reminder_store, security
from mirror.store import mirror_store

logger = logging.getLogger("hub.inquiry_routes")

router = APIRouter(
    prefix="/api/inquiries",
    tags=["inquiries"],
    dependencies=[Depends(dashboard_auth.require_dashboard)],
)


# ── Schemas ──────────────────────────────────────────────────────────────────

class ReminderSeriesUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    frequency: str = Field(default="bi-weekly", pattern="^(weekly|bi-weekly|monthly|quarterly)$")
    sender_profile_id: Optional[int] = None
    template_id: Optional[int] = None
    recipient_email: Optional[str] = None
    max_count: int = Field(default=5, ge=0)
    first_due: Optional[str] = None
    enabled: bool = True


class BulkReminderEnableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inquiry_ids: list[int] = Field(min_length=1)
    frequency: str = Field(default="bi-weekly", pattern="^(weekly|bi-weekly|monthly|quarterly)$")
    sender_profile_id: Optional[int] = None
    max_count: int = Field(default=5, ge=0)


class BulkReminderActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inquiry_ids: list[int] = Field(min_length=1, max_length=500)
    action: str = Field(pattern="^(stop|pause|resume)$")


class DoNotContactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255)
    customer_id: Optional[int] = None
    reason: Optional[str] = ""


class ReminderSettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    master_enabled: Optional[bool] = None
    window_start_hour: Optional[int] = Field(default=None, ge=0, le=23)
    window_end_hour: Optional[int] = Field(default=None, ge=0, le=24)
    window_days: Optional[str] = None
    default_cc: Optional[str] = None
    subject_format: Optional[str] = None


@router.get("")
def list_inquiries(
    q: Optional[str] = Query(default="", description="Search text"),
    status: Optional[str] = Query(default="", description="Status name or status ID"),
    source: Optional[str] = Query(default="", description="Source name or source ID"),
    has_email: Optional[str] = Query(default="", description="1/with_email or 0/missing_email"),
    year: Optional[str] = Query(default="", description="Four-digit year of the inquiry date"),
    dnc: Optional[str] = Query(default="exclude", description="exclude (default) | only | all"),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    """Return paginated inquiries from the local mirror with search and filters."""
    store = mirror_store()
    return store.get_inquiries(
        q=q or "",
        status=status or "",
        source=source or "",
        has_email=has_email or "",
        year=year or "",
        dnc=dnc or "exclude",
        limit=limit,
        offset=offset,
    )


@router.get("/ids")
def list_inquiry_ids(
    q: Optional[str] = "",
    status: Optional[str] = "",
    source: Optional[str] = "",
    has_email: Optional[str] = "",
    year: Optional[str] = "",
    dnc: Optional[str] = "exclude",
):
    """Every inquiry id matching the filters (no paging) - backs "select all N matching" in the quotes table."""
    res = mirror_store().get_inquiries(
        q=q or "", status=status or "", source=source or "", has_email=has_email or "",
        year=year or "", dnc=dnc or "exclude", limit=5000, offset=0,
    )
    return {"total": res.get("total", 0),
            "ids": [it["inquiry_id"] for it in res.get("items", []) if it.get("inquiry_id") is not None]}


_INQ_REFRESH_LOCK = threading.Lock()
_inq_refreshed_at = 0.0
INQ_REFRESH_MIN_SECONDS = 20.0


@router.post("/refresh")
def refresh_inquiries_now(force: bool = False):
    """
    Re-read T_Inquiry (statuses, customers) from Access so the quotes page shows
    live data instead of waiting for the 10-minute mirror cycle. Throttled so
    several open browsers cannot hammer the live .accdb: within
    INQ_REFRESH_MIN_SECONDS of the last refresh this is a no-op.
    """
    global _inq_refreshed_at
    from mirror.refresh import refresh_inquiries

    with _INQ_REFRESH_LOCK:
        age = time.monotonic() - _inq_refreshed_at
        if not force and _inq_refreshed_at and age < INQ_REFRESH_MIN_SECONDS:
            return {"refreshed": False, "age_seconds": round(age, 1)}
        try:
            count = refresh_inquiries()
        except Exception as exc:
            logger.warning("inquiry refresh failed: %s", exc)
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                                detail=f"Could not read Access: {exc}")
        _inq_refreshed_at = time.monotonic()
        return {"refreshed": True, "count": count, "age_seconds": 0.0}


@router.get("/filters")
def get_filters():
    """Return distinct statuses, sources, and summary KPI metrics."""
    store = mirror_store()
    return store.get_inquiry_filters()


@router.get("/export/csv")
def export_inquiries_csv(
    q: Optional[str] = Query(default=""),
    status: Optional[str] = Query(default=""),
    source: Optional[str] = Query(default=""),
    has_email: Optional[str] = Query(default=""),
    year: Optional[str] = Query(default=""),
    dnc: Optional[str] = Query(default="exclude"),
):
    """Export filtered inquiries to CSV format. Empty values are left blank, never written as 0 or None."""
    store = mirror_store()
    # Fetch all matching rows up to 10,000 for export
    res = store.get_inquiries(
        q=q or "",
        status=status or "",
        source=source or "",
        has_email=has_email or "",
        year=year or "",
        dnc=dnc or "exclude",
        limit=10000,
        offset=0,
    )
    items = res.get("items", [])

    def cell(v):
        return "" if v is None else v

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Inquiry #",
        "Date",
        "Status",
        "Source",
        "Customer Name",
        "Customer Company",
        "Customer Email",
        "Customer Phone",
        "Job Site Name",
        "Job Site Address",
        "Role",
        "Project Type",
        "Project Info",
        "Recorded By",
        "Do Not Contact",
    ])

    for row in items:
        writer.writerow([cell(v) for v in (
            row.get("inquiry_number"),
            row.get("inquiry_date"),
            row.get("status_name"),
            row.get("source_name"),
            row.get("customer_name"),
            row.get("customer_company"),
            row.get("customer_email"),
            row.get("customer_phone"),
            row.get("job_site_name"),
            row.get("job_site_address"),
            row.get("role_name"),
            row.get("project_type_name"),
            row.get("project_info"),
            row.get("recorded_by"),
            1 if row.get("do_not_contact") else None,
        )])

    csv_content = output.getvalue()
    return Response(
        content=csv_content,
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="inquiries_export.csv"',
            "Cache-Control": "no-cache",
        },
    )


# ── Global Reminder Summary, Settings & Bulk Actions ─────────────────────────

@router.get("/reminders/summary")
def get_reminders_summary():
    """Summary KPI metrics, due soon items, and recent logs (Requirement B15)."""
    return reminder_store.get_reminder_summary()


@router.get("/reminders/settings")
def get_reminder_settings_endpoint():
    """Get global reminder engine settings including sending window and master switch."""
    return reminder_store.get_all_reminder_settings()


@router.put("/reminders/settings")
def update_reminder_settings_endpoint(body: ReminderSettingsUpdateRequest):
    """Update global reminder settings (Requirement F3, B11, B12)."""
    if body.master_enabled is not None:
        reminder_store.set_reminder_setting("master_enabled", "1" if body.master_enabled else "0")
    if body.window_start_hour is not None:
        reminder_store.set_reminder_setting("window_start_hour", str(body.window_start_hour))
    if body.window_end_hour is not None:
        reminder_store.set_reminder_setting("window_end_hour", str(body.window_end_hour))
    if body.window_days is not None:
        reminder_store.set_reminder_setting("window_days", body.window_days)
    if body.default_cc is not None:
        reminder_store.set_reminder_setting("default_cc", body.default_cc.strip())
    if body.subject_format is not None:
        reminder_store.set_reminder_setting("subject_format", body.subject_format.strip())
    return {"success": True, "settings": reminder_store.get_all_reminder_settings()}


@router.post("/reminders/bulk")
def bulk_enable_reminders(body: BulkReminderEnableRequest):
    """
    Bulk-enable follow-up reminders for a selected list of inquiry IDs (Requirement B9).
    Filters out inquiries missing emails, not in 'Quote Submitted' status, or on the DNC list.
    """
    store = mirror_store()
    enabled_count = 0
    skipped_count = 0
    errors: list[str] = []

    for inq_id in body.inquiry_ids:
        inq = store.get_inquiry(str(inq_id))
        if not inq:
            skipped_count += 1
            errors.append(f"Inquiry #{inq_id} not found in mirror")
            continue

        st_id = inq.get("status_id") if inq.get("status_id") is not None else inq.get("inquiry_status")
        try:
            st_int = int(st_id) if st_id is not None else 0
        except (ValueError, TypeError):
            st_int = 0

        if st_int != 5:
            skipped_count += 1
            errors.append(f"Inquiry #{inq_id} ({inq.get('inquiry_number')}) is not 'Quote Submitted'")
            continue

        email = inq.get("customer_email")
        if not email or not security.is_valid_email(email):
            skipped_count += 1
            errors.append(f"Inquiry #{inq_id} customer has no email address")
            continue

        if reminder_store.is_do_not_contact(email, inq.get("customer_id")):
            skipped_count += 1
            errors.append(f"Customer email for #{inq_id} is on the Do Not Contact list")
            continue

        try:
            reminder_store.save_followup_series(
                inquiry_id=inq["inquiry_id"],
                data={
                    "inquiry_number": inq["inquiry_number"],
                    "customer_id": inq.get("customer_id"),
                    "customer_name": inq.get("customer_name") or "",
                    "recipient_email": email,
                    "frequency": body.frequency,
                    "sender_profile_id": body.sender_profile_id,
                    "max_count": body.max_count,
                    "enabled": True,
                },
            )
            enabled_count += 1
        except Exception as e:
            skipped_count += 1
            errors.append(f"Inquiry #{inq_id} error: {e}")

    return {
        "success": True,
        "enabled_count": enabled_count,
        "skipped_count": skipped_count,
        "errors": errors,
    }


@router.post("/reminders/bulk-action")
def bulk_reminder_action(body: BulkReminderActionRequest):
    """
    Disable (stop), pause or resume follow-up reminders for many selected quotes at once.
    Quotes with no schedule are skipped rather than failing the batch.
    """
    store = mirror_store()
    done = 0
    skipped = 0
    errors: list[str] = []
    for inq_id in body.inquiry_ids:
        inq = store.get_inquiry(str(inq_id))
        if not inq:
            skipped += 1
            errors.append(f"Inquiry #{inq_id} not found in mirror")
            continue
        ref = inq.get("inquiry_number") or str(inq_id)
        try:
            if body.action == "stop":
                series = reminder_store.stop_followup_series(ref, reason="Disabled by admin (bulk)")
            elif body.action == "pause":
                series = reminder_store.pause_followup_series(ref)
            else:
                series = reminder_store.resume_followup_series(ref)
        except Exception as e:
            skipped += 1
            errors.append(f"{ref}: {e}")
            continue
        if series:
            done += 1
        else:
            skipped += 1
            errors.append(f"{ref} has no reminder schedule")
    return {"success": True, "action": body.action, "done_count": done,
            "skipped_count": skipped, "errors": errors}


# ── Do Not Contact Endpoints ─────────────────────────────────────────────────

@router.get("/do-not-contact")
def list_do_not_contact():
    """List contacts excluded from quote reminders (Requirement B13)."""
    return reminder_store.get_do_not_contact_list()


@router.post("/do-not-contact")
def add_do_not_contact_endpoint(body: DoNotContactRequest):
    """Flag a customer email as Do Not Contact and stop any active series."""
    if not security.is_valid_email(body.email):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid email: {body.email!r}",
        )
    res = reminder_store.add_do_not_contact(
        email=body.email,
        customer_id=body.customer_id,
        reason=body.reason or "",
    )
    return {"success": True, "entry": res}


@router.delete("/do-not-contact/{email}")
def remove_do_not_contact_endpoint(email: str):
    """Remove an email from the Do Not Contact exclusion list."""
    ok = reminder_store.remove_do_not_contact(email)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Email '{email}' not found in Do Not Contact list",
        )
    return {"success": True, "email": email}


# ── Per-Inquiry Reminder Endpoints ───────────────────────────────────────────

@router.get("/{inquiry_ref}")
def get_inquiry_detail(inquiry_ref: str):
    """Fetch full detail for a single inquiry by number or ID."""
    store = mirror_store()
    item = store.get_inquiry(inquiry_ref)
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Inquiry '{inquiry_ref}' not found.",
        )
    return item


class InquiryDncRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: List[int] = Field(min_length=1, max_length=5000)
    dnc: bool = True


@router.post("/dnc")
def set_inquiries_dnc(body: InquiryDncRequest):
    """
    Put quotes on, or take them off, the Do Not Contact page. The flag lives in Access
    (T_Inquiry.Do_Not_Contact, 1 or 0), so it is written there first. Marking a quote also stops its
    follow-up reminders, so nothing more is sent to that customer about it.
    """
    import datetime
    import config

    if not (config.ACCESS_DB_PATH and config.TS_WRITE_THROUGH):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Writing to Access is turned off on this Hub, so Do Not Contact cannot be saved.")
    store = mirror_store()
    items = [store.get_inquiry(i) for i in dict.fromkeys(body.ids)]
    items = [it for it in items if it]
    if not items:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="None of those quotes were found.")

    flag = 1 if body.dnc else 0
    now = datetime.datetime.now().replace(microsecond=0)
    try:
        from access_bridge_test import get_connection
        conn = get_connection()
        try:
            cur = conn.cursor()
            for it in items:
                cur.execute(
                    "UPDATE T_Inquiry SET Do_Not_Contact = ?, DateModified = ?, ModifiedBy = ? WHERE Inquiry_ID = ?",
                    (flag, now, "Hub dashboard", int(it["inquiry_id"])),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - tell the user, change nothing
        logger.warning("could not write Do_Not_Contact: %s", exc)
        text = str(exc)
        if "Do_Not_Contact" in text or "Too few parameters" in text:
            detail = ("T_Inquiry has no Do_Not_Contact column yet. Add it with the Database Changes tool "
                      "(or in Access: a Number field named Do_Not_Contact), then try again.")
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail=f"Could not write to Access (is the database busy?): {exc}")

    store.set_inquiry_dnc([it["inquiry_id"] for it in items], body.dnc)
    if body.dnc:
        for it in items:
            try:
                reminder_store.stop_followup_series(
                    it.get("inquiry_number") or str(it["inquiry_id"]), reason="Marked Do Not Contact")
            except Exception:  # noqa: BLE001 - no schedule is fine
                pass
    logger.info("Do Not Contact %s for %d quote(s)", "set" if body.dnc else "cleared", len(items))
    return {"success": True, "changed": len(items), "dnc": body.dnc}


class InquiryStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status_id: int = Field(ge=1)


@router.put("/{inquiry_ref}/status")
def set_inquiry_status(inquiry_ref: str, body: InquiryStatusRequest):
    """
    Change a quote's status. The status lives in Access (T_Inquiry.Inquiry_Status), so it is
    written there first; the Hub only reports success once Access has the new value. Leaving
    "Quote Submitted" stops the quote's follow-up reminders.
    """
    import datetime
    import config

    store = mirror_store()
    item = store.get_inquiry(inquiry_ref)
    if not item:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Inquiry '{inquiry_ref}' not found.")

    lookup = {e["id"]: e["name"] for e in (store.get_meta("inquiry_status_lookup") or [])}
    if body.status_id not in lookup:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="That status is not in Access's status list.")
    new_name = lookup[body.status_id]

    old_id = item.get("status_id")
    if old_id is not None and int(old_id) == body.status_id:
        return {"success": True, "changed": False, "status_id": body.status_id, "status_name": new_name}

    if not (config.ACCESS_DB_PATH and config.TS_WRITE_THROUGH):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Writing to Access is turned off on this Hub, so the status cannot be changed.")
    try:
        from access_bridge_test import get_connection
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE T_Inquiry SET Inquiry_Status = ?, DateModified = ?, ModifiedBy = ? WHERE Inquiry_ID = ?",
                (body.status_id, datetime.datetime.now().replace(microsecond=0), "Hub dashboard",
                 int(item["inquiry_id"])),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - tell the user, change nothing
        logger.warning("could not write status for inquiry %s: %s", inquiry_ref, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY,
                            detail=f"Could not write to Access (is the database busy?): {exc}")

    store.set_inquiry_status(item["inquiry_id"], body.status_id, new_name)
    if body.status_id != 5:
        try:
            reminder_store.stop_followup_series(
                item.get("inquiry_number") or str(item["inquiry_id"]),
                reason=f"Status changed to {new_name}",
            )
        except Exception:  # noqa: BLE001 - no schedule is fine
            pass
    logger.info("Inquiry %s status -> %s (%s)", item.get("inquiry_number"), new_name, body.status_id)
    return {"success": True, "changed": True, "status_id": body.status_id, "status_name": new_name}


@router.get("/{inquiry_ref}/reminder")
def get_inquiry_reminder_status(inquiry_ref: str):
    """Fetch reminder schedule, history, sender profiles and templates for one inquiry."""
    store = mirror_store()
    item = store.get_inquiry(inquiry_ref)
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Inquiry '{inquiry_ref}' not found.",
        )

    series = reminder_store.get_followup_series_by_ref(inquiry_ref)
    logs = reminder_store.get_reminder_logs(inquiry_id=item["inquiry_id"], limit=30)
    profiles = reminder_store.get_sender_profiles(enabled_only=True)
    templates = reminder_store.get_templates(kind="quote_followup")
    is_dnc = False
    if item.get("customer_email"):
        is_dnc = reminder_store.is_do_not_contact(item["customer_email"], item.get("customer_id"))

    return {
        "inquiry": item,
        "series": series,
        "logs": logs,
        "available_profiles": profiles,
        "available_templates": templates,
        "is_do_not_contact": is_dnc,
        "responses": quote_response.list_responses(item["inquiry_id"]),
    }


@router.post("/{inquiry_ref}/reminder")
def save_inquiry_reminder_schedule(inquiry_ref: str, body: ReminderSeriesUpdateRequest):
    """Turn on or configure automated follow-up reminders for an inquiry (Requirements B1, B2, B3, B6)."""
    store = mirror_store()
    item = store.get_inquiry(inquiry_ref)
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Inquiry '{inquiry_ref}' not found.",
        )

    # Recipient email validation
    recipient = (body.recipient_email or item.get("customer_email") or "").strip().lower()
    if not recipient or not security.is_valid_email(recipient):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Customer has no valid email address. Reminders cannot be enabled without a recipient address.",
        )

    # Status validation: Only Quote Submitted (ID 5)
    st_id = item.get("status_id") if item.get("status_id") is not None else item.get("inquiry_status")
    try:
        st_int = int(st_id) if st_id is not None else 0
    except (ValueError, TypeError):
        st_int = 0

    if st_int != 5:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Reminders can only be enabled for inquiries in 'Quote Submitted' status (current: {item.get('status_name')}).",
        )

    # DNC validation
    if reminder_store.is_do_not_contact(recipient, item.get("customer_id")):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Recipient {recipient} is on the Do Not Contact list.",
        )

    try:
        series = reminder_store.save_followup_series(
            inquiry_id=item["inquiry_id"],
            data={
                "inquiry_number": item["inquiry_number"],
                "customer_id": item.get("customer_id"),
                "customer_name": item.get("customer_name") or "",
                "recipient_email": recipient,
                "frequency": body.frequency,
                "sender_profile_id": body.sender_profile_id,
                "template_id": body.template_id,
                "max_count": body.max_count,
                "first_due": body.first_due,
                "enabled": body.enabled,
            },
        )
        return {"success": True, "series": series}
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.post("/{inquiry_ref}/reminder/pause")
def pause_inquiry_reminder(inquiry_ref: str):
    """Pause reminder schedule for an inquiry without losing configured frequency (Requirement B8)."""
    series = reminder_store.pause_followup_series(inquiry_ref)
    if not series:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No reminder schedule found for inquiry '{inquiry_ref}'.",
        )
    return {"success": True, "series": series}


@router.post("/{inquiry_ref}/reminder/resume")
def resume_inquiry_reminder(inquiry_ref: str):
    """Resume a paused reminder schedule for an inquiry (Requirement B8)."""
    series = reminder_store.resume_followup_series(inquiry_ref)
    if not series:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No reminder schedule found for inquiry '{inquiry_ref}'.",
        )
    return {"success": True, "series": series}


@router.post("/{inquiry_ref}/reminder/stop")
def stop_inquiry_reminder(inquiry_ref: str):
    """Turn off reminders for an inquiry (Requirement B1, B6)."""
    series = reminder_store.stop_followup_series(inquiry_ref, reason="Disabled by admin")
    if not series:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No reminder schedule found for inquiry '{inquiry_ref}'.",
        )
    return {"success": True, "series": series}


@router.post("/{inquiry_ref}/reminder/send-now")
def send_now_inquiry_reminder(inquiry_ref: str):
    """Immediately send one quote follow-up reminder for an inquiry (Requirement B8)."""
    try:
        res = reminder_scheduler.send_now_reminder(inquiry_ref)
        return res
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )
    except Exception as e:
        logger.exception("Send-now failed for %s", inquiry_ref)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to dispatch reminder: {e}",
        )
