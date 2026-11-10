"""
Console management endpoints for the Email Service in Chicago BiFold Access Hub.
All routes require dashboard session authentication (require_dashboard).
Password and credentials are strictly write-only and never exposed over the API.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import base64
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

import config
import dashboard_auth
from mailer import email_store, reminder_store, security
from mailer.notify import VIEW_ONLY_EVENTS, active_dev_redirect
from mailer.provider import EmailMessage
from mailer.sender import get_active_provider
from mailer.smtp_provider import SMTPEmailProvider
from mailer.templates import render_event

logger = logging.getLogger("hub.email_routes")

from mailer.notify import email_base_url  # noqa: E402

router = APIRouter(
    prefix="/api/email",
    tags=["email"],
    dependencies=[Depends(dashboard_auth.require_dashboard)],
)


# ── Schemas ──────────────────────────────────────────────────────────────────

class EmailSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=False)
    provider: str = Field(default="smtp", max_length=32)
    host: str = Field(default="localhost", max_length=255)
    port: int = Field(default=587, ge=1, le=65535)
    tls: bool = Field(default=True)
    user: str = Field(default="", max_length=255)
    password: Optional[str] = Field(default=None, max_length=255)  # None or blank = keep existing
    from_address: str = Field(default="hub@chicagobifold.com", max_length=255)
    reply_to: Optional[str] = Field(default="", max_length=255)
    dev_redirect: Optional[str] = Field(default="", max_length=255)
    company_holidays: Optional[str] = Field(default=None, max_length=250)    # extra days the company is closed (YYYY-MM-DD, comma separated)


class RuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    recipients: str = Field(default="", max_length=1000)
    mode: str = Field(default="instant", pattern="^(instant|digest)$")
    view_only_recipients: Optional[str] = Field(default=None, max_length=1000)


class SendTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: str = Field(min_length=3, max_length=255)


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payload: dict[str, Any] = Field(default_factory=dict)


class SenderProfileCreateOrUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=100)
    display_name: Optional[str] = Field(default="", max_length=100)
    from_address: str = Field(min_length=3, max_length=255)
    reply_to: Optional[str] = Field(default="", max_length=255)
    smtp_host: str = Field(min_length=1, max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: str = Field(default="starttls", pattern="^(starttls|ssl|none)$")
    smtp_username: Optional[str] = Field(default="", max_length=255)
    password: Optional[str] = Field(default=None, max_length=255)
    daily_cap: Optional[int] = Field(default=0, ge=0)
    is_default: Optional[bool] = Field(default=False)
    enabled: Optional[bool] = Field(default=True)


class MessageTemplateCreateOrUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(default="quote_followup", max_length=50)
    name: str = Field(min_length=1, max_length=100)
    subject: str = Field(min_length=1, max_length=255)
    body_text: str = Field(min_length=1, max_length=20000)
    body_html: Optional[str] = Field(default=None, max_length=200000)
    is_default: Optional[bool] = Field(default=False)


class TemplatePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_id: Optional[int] = None
    subject: Optional[str] = None
    body_text: Optional[str] = None
    body_html: Optional[str] = None
    inquiry_ref: Optional[str] = None


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/status")
def get_email_status():
    """Summary of email system health, outbox counts, and last delivery/error."""
    st = email_store.get_email_status()
    enabled_setting = email_store.get_setting("enabled")
    if enabled_setting is not None:
        is_enabled = enabled_setting.lower() in ("1", "true", "yes", "on")
    else:
        is_enabled = bool(config.EMAIL_ENABLED)

    provider_name = email_store.get_setting("provider") or config.EMAIL_PROVIDER

    return {
        "enabled": is_enabled,
        "provider": provider_name,
        "password_configured": email_store.has_secret("smtp_password") or bool(config.EMAIL_SMTP_PASS),
        "password_unreadable": email_store.secret_unreadable("smtp_password"),
        "dev_redirect": active_dev_redirect(),
        **st,
    }


@router.get("/mode")
def get_email_mode():
    """
    Tiny read the dashboard polls on every page: is test mode on (all mail redirected to one address), and is
    email enabled at all. In test mode customers and staff do NOT receive alerts, so every page must say so.
    """
    from mailer.notify import is_email_globally_enabled
    return {"test_redirect": active_dev_redirect(), "email_enabled": is_email_globally_enabled()}


@router.get("/settings")
def get_email_settings():
    """Return non-secret email configuration. Password is reported strictly as configured or not."""
    enabled_val = email_store.get_setting("enabled")
    enabled = enabled_val.lower() in ("1", "true", "yes") if enabled_val is not None else config.EMAIL_ENABLED

    return {
        "enabled": enabled,
        "provider": email_store.get_setting("provider") or config.EMAIL_PROVIDER,
        "host": email_store.get_setting("smtp_host") or config.EMAIL_SMTP_HOST,
        "port": int(email_store.get_setting("smtp_port") or config.EMAIL_SMTP_PORT),
        "tls": (
            email_store.get_setting("smtp_tls").lower() in ("1", "true", "yes")
            if email_store.get_setting("smtp_tls") is not None
            else config.EMAIL_SMTP_TLS
        ),
        "user": email_store.get_setting("smtp_user") or config.EMAIL_SMTP_USER,
        "from_address": email_store.get_setting("from_address") or config.EMAIL_FROM,
        "reply_to": email_store.get_setting("reply_to") or config.EMAIL_REPLY_TO,
        "dev_redirect": active_dev_redirect(),
        "company_holidays": email_store.get_setting("company_holidays") or "",
        "password_set": email_store.has_secret("smtp_password") or bool(config.EMAIL_SMTP_PASS),
        "password_unreadable": email_store.secret_unreadable("smtp_password"),
    }


@router.put("/settings")
def save_email_settings(body: EmailSettingsUpdate):
    """Save email configuration. Blank password preserves existing credential."""
    if body.from_address and not security.is_valid_email(body.from_address):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid From address: {body.from_address!r}",
        )

    provider = body.provider.strip().lower()
    if provider not in ("smtp", "console"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown provider: {body.provider!r}",
        )
    if provider == "smtp" and body.enabled and not body.host.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="SMTP host is required before email can be enabled",
        )
    if body.reply_to and not security.is_valid_email(body.reply_to):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid Reply-To address: {body.reply_to!r}",
        )

    if body.dev_redirect and not security.is_valid_email(body.dev_redirect):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid dev redirect address: {body.dev_redirect!r}",
        )

    if body.company_holidays is not None:
        from datetime import date as _date
        days = [p.strip() for p in body.company_holidays.replace(";", ",").split(",") if p.strip()]
        for d in days:
            try:
                _date.fromisoformat(d)
            except ValueError:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                    detail=f"Company holidays: '{d}' is not a date (use YYYY-MM-DD, separated by commas).")
        email_store.set_setting("company_holidays", ", ".join(days))

    email_store.set_setting("enabled", "1" if body.enabled else "0")
    email_store.set_setting("provider", body.provider.strip().lower())
    email_store.set_setting("smtp_host", body.host.strip())
    email_store.set_setting("smtp_port", str(body.port))
    email_store.set_setting("smtp_tls", "1" if body.tls else "0")
    email_store.set_setting("smtp_user", body.user.strip())
    email_store.set_setting("from_address", body.from_address.strip())
    email_store.set_setting("reply_to", (body.reply_to or "").strip())
    email_store.set_setting("dev_redirect", (body.dev_redirect or "").strip())

    if body.password is not None and body.password.strip():
        email_store.set_secret("smtp_password", body.password.strip())

    logger.info("Email settings updated by admin (enabled=%s, host=%s)", body.enabled, body.host)
    return {"success": True, "message": "Email settings saved successfully"}


@router.post("/test")
def send_test_email(body: SendTestRequest):
    """Send an immediate test email to verify credentials and SMTP connectivity."""
    to_addr = body.to.strip()
    if not security.is_valid_email(to_addr):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid email address: {to_addr!r}",
        )

    subject, body_text, body_html = render_event(
        "test_message",
        {"to": to_addr},
        app_url=email_base_url(),
    )

    msg = EmailMessage(
        to=[to_addr],
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        event="test_message",
    )

    provider = get_active_provider()
    result = provider.send(msg)

    if result.success:
        return {"success": True, "message": f"Test email sent successfully to {to_addr}"}
    return {
        "success": False,
        "error": result.error or "Failed to deliver test email",
    }


@router.get("/rules")
def list_email_rules():
    """List event notification rules."""
    return email_store.get_rules()


@router.put("/rules/{event}")
def update_email_rule(event: str, body: RuleUpdate):
    """Update notification preferences and recipients for a specific event."""
    rule = email_store.get_rule(event)
    if not rule:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown event rule: {event!r}",
        )

    if body.view_only_recipients and event not in VIEW_ONLY_EVENTS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A view-only copy is only available for customer quote answers.",
        )
    for field_value in (body.recipients, body.view_only_recipients):
        if field_value:
            # Validate all provided addresses
            parsed = security.parse_recipients(field_value)
            raw_parts = [p.strip() for p in field_value.replace(";", ",").split(",") if p.strip()]
            if len(parsed) != len(raw_parts):
                invalid = [p for p in raw_parts if not security.is_valid_email(p)]
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Invalid email address(es) found: {', '.join(invalid)}",
                )

    email_store.set_rule(
        event=event,
        enabled=body.enabled,
        recipients=body.recipients,
        mode=body.mode,
        view_only_recipients=body.view_only_recipients,
    )
    logger.info("Updated email rule for %r (enabled=%s, recipients=%s)", event, body.enabled, body.recipients)
    return {"success": True, "event": event}


@router.get("/templates/{event}")
def get_template_info(event: str):
    """Get sample data and description for an event template."""
    samples = {
        "pin_reset_requested": {"name": "Frank Davis", "note": "Locked out of terminal"},
        "change_request_submitted": {"worker": "Frank Davis", "requester": "Frank Davis", "week_start": "2026-09-27", "reason": "Missing 2 hours Friday"},
        "change_request_decided": {"worker": "Frank Davis", "decision": "approved", "reviewer": "Admin", "week_start": "2026-09-27"},
        "queue_needs_review": {"row_id": 42, "transaction_type": "receiving", "employee_name": "Bob", "error": "Unknown Part Number"},
        "time_off_changed": {"worker": "Frank Davis", "by": "Admin", "what": "edited", "was": "approved", "type": "P.T.O.", "hours": 6,
                             "days": [{"date": "2026-11-12", "hours": 6}], "before": {"type": "P.T.O.", "hours": 8, "days": [{"date": "2026-11-12", "hours": 8}]}},
        "hub_degraded": {"reason": "MS Access file lock timed out"},
        "hub_recovered": {},
        "test_message": {"to": "admin@chicagobifold.com"},
    }
    sample = samples.get(event, {"message": f"Sample payload for {event}"})
    subject, body_text, body_html = render_event(event, sample, app_url="http://hub.chicago.lan")
    return {
        "event": event,
        "sample_payload": sample,
        "preview": {
            "subject": subject,
            "body_text": body_text,
            "body_html": body_html,
        },
    }


@router.post("/templates/{event}/preview")
def preview_template(event: str, body: PreviewRequest):
    """Render a live preview of an event template using provided or sample parameters."""
    subject, body_text, body_html = render_event(
        event,
        body.payload,
        app_url=email_base_url() or "http://hub.chicago.lan",
    )
    return {
        "subject": subject,
        "body_text": body_text,
        "body_html": body_html,
    }


@router.get("/outbox")
def list_outbox(
    status: Optional[str] = Query(default=None),
    event: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=0, le=100000, description="Page size; 0 = every row"),
    offset: int = Query(default=0, ge=0),
):
    """View outbound delivery history and queue state, newest first, a page at a time."""
    return email_store.get_outbox(status=status, event=event, limit=limit, offset=offset)


@router.post("/outbox/{outbox_id}/retry")
def retry_outbox_message(outbox_id: int):
    """Requeue a failed outbox row for immediate retry."""
    ok = email_store.requeue_message(outbox_id)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Outbox message #{outbox_id} not found",
        )
    return {"success": True, "id": outbox_id, "status": "queued"}


@router.delete("/outbox/{outbox_id}")
def discard_outbox_message(outbox_id: int):
    """Discard a failed or pending outbox message."""
    ok = email_store.discard_message(outbox_id)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Outbox message #{outbox_id} not found",
        )
    return {"success": True, "id": outbox_id, "status": "discarded"}


# ── Sender Profiles Endpoints (Multi-Mailbox) ────────────────────────────────

@router.get("/profiles")
def list_sender_profiles():
    """List all configured sender profiles."""
    return reminder_store.get_sender_profiles()


@router.post("/profiles")
def create_sender_profile(body: SenderProfileCreateOrUpdate):
    """Create a new sender profile with optional encrypted password."""
    if not security.is_valid_email(body.from_address):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid From address: {body.from_address!r}",
        )
    if body.reply_to and not security.is_valid_email(body.reply_to):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid Reply-To address: {body.reply_to!r}",
        )

    data = body.model_dump(exclude={"password"})
    pid = reminder_store.save_sender_profile(data, password=body.password)
    return {"success": True, "id": pid, "message": "Sender profile created"}


@router.get("/profiles/{profile_id}")
def get_sender_profile_detail(profile_id: int):
    """Fetch details for a specific sender profile."""
    p = reminder_store.get_sender_profile(profile_id)
    if not p:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Sender profile #{profile_id} not found",
        )
    return p


@router.put("/profiles/{profile_id}")
def update_sender_profile(profile_id: int, body: SenderProfileCreateOrUpdate):
    """Update an existing sender profile."""
    p = reminder_store.get_sender_profile(profile_id)
    if not p:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Sender profile #{profile_id} not found",
        )
    if not security.is_valid_email(body.from_address):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid From address: {body.from_address!r}",
        )
    if body.reply_to and not security.is_valid_email(body.reply_to):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid Reply-To address: {body.reply_to!r}",
        )

    data = body.model_dump(exclude={"password"})
    data["id"] = profile_id
    reminder_store.save_sender_profile(data, password=body.password)
    return {"success": True, "id": profile_id, "message": "Sender profile updated"}


@router.delete("/profiles/{profile_id}")
def delete_sender_profile_endpoint(profile_id: int):
    """Delete a sender profile."""
    ok = reminder_store.delete_sender_profile(profile_id)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Sender profile #{profile_id} not found",
        )
    return {"success": True, "id": profile_id}


@router.post("/profiles/{profile_id}/default")
def set_default_profile_endpoint(profile_id: int):
    """Set a profile as the primary default sender."""
    ok = reminder_store.set_default_sender_profile(profile_id)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Sender profile #{profile_id} not found",
        )
    return {"success": True, "id": profile_id}


@router.post("/profiles/{profile_id}/test")
def test_sender_profile(profile_id: int, body: SendTestRequest):
    """Send an immediate test message from this specific sender profile (Requirement C3)."""
    p = reminder_store.get_sender_profile(profile_id)
    if not p:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Sender profile #{profile_id} not found",
        )

    to_addr = body.to.strip()
    if not security.is_valid_email(to_addr):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid email address: {to_addr!r}",
        )

    import mailer.sender as sender_module
    if sender_module._test_provider is not None:
        provider = sender_module._test_provider
    else:
        password = reminder_store.get_sender_profile_password(profile_id) or ""
        sec = str(p.get("smtp_security") or "starttls").lower()
        port = int(p.get("smtp_port") or 587)
        use_tls = (sec == "starttls") or (port != 465 and sec != "none")

        provider = SMTPEmailProvider(
            host=p.get("smtp_host", "localhost"),
            port=port,
            use_tls=use_tls,
            username=p.get("smtp_username", ""),
            password=password,
            default_from=p.get("from_address", ""),
            default_reply_to=p.get("reply_to", ""),
        )

    msg = EmailMessage(
        to=[to_addr],
        subject=f"Access Hub Test from {p['label']}",
        body_text=f"This is a test message from Chicago BiFold sender profile '{p['label']}' ({p['from_address']}).",
        from_address=p.get("from_address"),
        reply_to=p.get("reply_to"),
        event="test_message",
    )

    result = provider.send(msg)
    if result.success:
        return {"success": True, "message": f"Test email sent successfully to {to_addr} via {p['label']}"}
    return {
        "success": False,
        "error": result.error or "Failed to deliver test email from profile",
    }


# ── Message Templates Endpoints ──────────────────────────────────────────────

@router.get("/message-templates")
def list_message_templates(kind: Optional[str] = Query(default=None)):
    """List editable message templates."""
    return reminder_store.get_templates(kind=kind)


@router.post("/message-templates")
def create_message_template(body: MessageTemplateCreateOrUpdate):
    """Create a new message template."""
    tid = reminder_store.save_template(body.model_dump())
    return {"success": True, "id": tid, "message": "Template created"}


@router.get("/message-templates/{template_id}")
def get_message_template(template_id: int):
    """Fetch template details."""
    tmpl = reminder_store.get_template(template_id)
    if not tmpl:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template #{template_id} not found",
        )
    return tmpl


@router.put("/message-templates/{template_id}")
def update_message_template(template_id: int, body: MessageTemplateCreateOrUpdate):
    """Update a message template."""
    tmpl = reminder_store.get_template(template_id)
    if not tmpl:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template #{template_id} not found",
        )
    data = body.model_dump()
    data["id"] = template_id
    reminder_store.save_template(data)
    return {"success": True, "id": template_id, "message": "Template updated"}


@router.delete("/message-templates/{template_id}")
def delete_message_template_endpoint(template_id: int):
    """Delete a message template."""
    ok = reminder_store.delete_template(template_id)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Template #{template_id} not found",
        )
    f = _original_file(template_id)
    if f is not None:
        try:
            f.unlink()
        except OSError:
            pass
    import oft_import
    oft_import.delete_images(template_id)
    return {"success": True, "id": template_id}


# ── Upload a template made elsewhere (Outlook .oft / .msg, .html, .txt) and view it ─────────────────────

def _templates_folder() -> Path:
    from Timesheet import db as tdb
    return Path(tdb.DB_PATH).resolve().parent / "mail-templates"


def _original_file(template_id: int) -> Optional[Path]:
    d = _templates_folder()
    return next(iter(sorted(d.glob(f"{int(template_id)}.*"))), None) if d.is_dir() else None   # "<id>.<ext>"; the pictures are "<id>-img<n>.<ext>"


class TemplateImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    data: str = Field(min_length=1, description="the file, base64 encoded")
    name: Optional[str] = Field(default=None, max_length=100)
    kind: str = Field(default="quote_followup", max_length=50)
    save: bool = Field(default=False, description="false = only read the file and show what it holds")


@router.post("/message-templates/import")
def import_message_template(body: TemplateImportRequest):
    """
    Read an uploaded mail template (Outlook .oft or .msg, .html, .txt) and show what it holds. With save=true it is also kept as a message
    template (subject, text and HTML body) and the original file is stored, so it can be viewed or downloaded later exactly as it was made.
    Pictures inside the file are kept with the template and go out inside the e-mails.
    """
    import oft_import
    try:
        raw = base64.b64decode(body.data, validate=False)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=422, detail="The file could not be read (it was not sent correctly).")
    try:
        got = oft_import.parse_template_file(body.filename, raw)
    except oft_import.TemplateFileError as e:
        raise HTTPException(status_code=422, detail=str(e))
    clean = oft_import.clean_html(got["html"] or "", keep_images=body.save)
    text = (got["text"] or "").strip() or oft_import._html_to_text(clean)
    subject = (got["subject"] or "").strip() or Path(body.filename).stem
    out = {
        "subject": subject[:255], "body_text": text[:20000], "body_html": clean[:200000] or None, "kind": got["kind"],
        "images": [{"name": i["name"], "mime": i["mime"], "bytes": len(i["data"])} for i in got["images"]],
        "preview_html": oft_import.inline_images(got["html"] or clean, got["images"]),
        "text_empty": not text,
    }
    if not body.save:
        return out
    name = (body.name or "").strip() or Path(body.filename).stem[:100]
    if not text and not clean:
        raise HTTPException(status_code=422, detail="There is no message text in this file to save.")
    tid = reminder_store.save_template({"kind": body.kind, "name": name, "subject": out["subject"],
                                        "body_text": text or " ", "body_html": out["body_html"], "is_default": False})
    d = _templates_folder()
    d.mkdir(parents=True, exist_ok=True)
    ext = re.sub(r"[^a-z0-9]", "", Path(body.filename).suffix.lower()) or "bin"
    (d / f"{int(tid)}.{ext}").write_bytes(raw)
    if got["images"]:                      # the pictures go out with the e-mail: kept as files, referenced by cid
        with_pics = oft_import.store_images(tid, clean, got["images"])
        reminder_store.save_template({"id": tid, "kind": body.kind, "name": name, "subject": out["subject"],
                                      "body_text": text or " ", "body_html": with_pics, "is_default": False})
        out["body_html"] = with_pics[:200000]
    out.update(id=tid, saved=True)
    return out


@router.get("/message-templates/{template_id}/view", response_class=HTMLResponse)
def view_message_template(template_id: int):
    """The template as it was made: the uploaded file with its pictures, else the saved HTML or text, on a plain page."""
    import oft_import
    tmpl = reminder_store.get_template(template_id)
    if not tmpl:
        raise HTTPException(status_code=404, detail=f"Template #{template_id} not found")
    page = None
    f = _original_file(template_id)
    if f is not None:
        try:
            got = oft_import.parse_template_file(f.name, f.read_bytes())
            page = oft_import.inline_images(got["html"] or oft_import._text_to_html(got["text"]), got["images"])
        except Exception:  # noqa: BLE001 - fall back to what was saved
            page = None
    if page is None:
        page = tmpl.get("body_html") or oft_import._text_to_html(tmpl.get("body_text") or "")
    if not re.search(r"(?i)<html", page):
        page = f"<!doctype html><html><head><meta charset='utf-8'><title>{_h(tmpl.get('name'))}</title></head><body style='font-family:Segoe UI,Arial,sans-serif;max-width:720px;margin:24px auto;padding:0 16px'>{page}</body></html>"
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


@router.get("/message-templates/{template_id}/original")
def download_original_template(template_id: int):
    f = _original_file(template_id)
    if f is None:
        raise HTTPException(status_code=404, detail="No uploaded file is kept for this template.")
    return FileResponse(f, filename=f.name, media_type="application/octet-stream")


def _h(v) -> str:
    import html
    return html.escape(str(v or ""))


@router.post("/message-templates/preview")
def preview_message_template(body: TemplatePreviewRequest):
    """Live preview a template rendered with sample or actual inquiry tokens (Requirement B5)."""
    from mirror.store import mirror_store

    subject_template = body.subject or ""
    body_text_template = body.body_text or ""
    body_html_template = body.body_html

    if body.template_id:
        tmpl = reminder_store.get_template(body.template_id)
        if tmpl:
            subject_template = body.subject or tmpl["subject"]
            body_text_template = body.body_text or tmpl["body_text"]
            body_html_template = body.body_html or tmpl.get("body_html")

    # Build context: from actual inquiry if ref provided, otherwise rich sample data
    context = {
        "customer_name": "Midwest Architectural Glazing",
        "contact_person": "Alex Morgan",
        "customer_company": "Midwest Architectural Glazing LLC",
        "inquiry_number": "2026-0929-02",
        "project_name": "Fuji Restaurant & Lounge (Midway III)",
        "project_info": "(1) BiFold Door / R.O.: 192\"x96\" / 2 Panels Exterior",
        "quote_date": "2026-09-24",
        "sender_name": "Sunil / Chicago BiFold",
        "sender_email": "quotes@chicagobifold.com",
        "recorded_by": "Ryan",
    }

    if body.inquiry_ref:
        m_store = mirror_store()
        inq = m_store.get_inquiry(body.inquiry_ref)
        if inq:
            context.update({
                "customer_name": inq.get("customer_name") or inq.get("customer_company") or "Valued Customer",
                "contact_person": inq.get("customer_name") or "",
                "customer_company": inq.get("customer_company") or "",
                "inquiry_number": inq.get("inquiry_number", ""),
                "project_name": inq.get("job_site_name") or inq.get("project_info") or "Project",
                "project_info": inq.get("project_info") or "",
                "quote_date": inq.get("inquiry_date") or "",
                "recorded_by": inq.get("recorded_by") or "",
            })

    rendered_subject = reminder_store.render_template_tokens(subject_template, context)
    rendered_body_text = reminder_store.render_template_tokens(body_text_template, context)
    rendered_body_html = (
        reminder_store.render_template_tokens(body_html_template, context)
        if body_html_template
        else None
    )

    return {
        "subject": rendered_subject,
        "body_text": rendered_body_text,
        "body_html": rendered_body_html,
        "context": context,
    }

