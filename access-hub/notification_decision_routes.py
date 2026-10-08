"""
Routes for direct email notification Accept/Decline actions.
Allows administrators to review full details and decide worker requests
(timesheet changes and PIN resets) via cryptographically signed one-time tokens
or an active dashboard session.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Query, Depends
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, ConfigDict

import dashboard_auth
from Timesheet import db as tdb
from mailer.action_token import verify_action_token
from mailer.templates import _format_diff_table_html
from console_routes import approve_change_request, decline_change_request, ChangeRequestDecision

logger = logging.getLogger("hub.notification_decision")

router = APIRouter(tags=["notification_decision"])

def _template_dirs() -> list[str]:
    """
    Where notification_decision.html lives. Source runs keep it beside this file; the
    packaged app ships it under <bundle>/access-hub/templates (not beside the frozen
    module), and an update module can overlay it via HUB_RESOURCES_DIR.
    """
    candidates: list[Path] = []
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        candidates.append(Path(overlay) / "templates")
    here = Path(__file__).resolve().parent
    candidates += [here / "templates", here / "access-hub" / "templates"]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "access-hub" / "templates")
    dirs = [str(c) for c in candidates if c.exists()]
    return dirs or [str(here / "templates")]


templates = Jinja2Templates(directory=_template_dirs())


class NotificationDecisionBody(BaseModel):
    id: int
    action: str = Field(..., pattern="^(approve|decline)$")
    token: Optional[str] = None
    admin_note: Optional[str] = Field(default=None, max_length=1000)
    model_config = ConfigDict(extra="forbid")


def _is_authorized(request: Request, req_id: int, token: Optional[str]) -> bool:
    """True if signed token matches req_id or active dashboard admin session exists."""
    if token:
        verified_id = verify_action_token(token)
        if verified_id is not None and verified_id == req_id:
            return True
    auth = dashboard_auth.auth_state(request)
    return bool(auth.get("allowed"))


@router.get("/notifications/decide", response_class=HTMLResponse)
def review_notification_decision(
    request: Request,
    id: int = Query(..., description="Change request ID"),
    token: str = Query(default="", description="Signed action token from email"),
    action: str = Query(default="approve", description="Initial action (approve|decline)"),
):
    """
    Renders standalone review & decision card from email links.
    Validates the HMAC action token or dashboard session.
    """
    authorized = _is_authorized(request, id, token)
    if not authorized:
        return templates.TemplateResponse(
            request=request,
            name="notification_decision.html",
            context={
                "title": "Access Denied — Chicago BiFold Access Hub",
                "req_id": id,
                "err_msg": "Invalid or expired action link. Review links are valid for 7 days. Please sign in to the Operations Console.",
                "initial_action": action,
            },
        )

    conn = tdb.get_connection()
    try:
        req = conn.execute("SELECT * FROM change_requests WHERE id = ?", (id,)).fetchone()
        if req is None:
            return templates.TemplateResponse(
                request=request,
                name="notification_decision.html",
                context={
                    "title": "Request Not Found — Chicago BiFold Access Hub",
                    "req_id": id,
                    "err_msg": f"Change request #{id} does not exist.",
                    "initial_action": action,
                },
            )

        req_status = (req["status"] or "pending").lower()
        kind = (req["kind"] if "kind" in req.keys() and req["kind"] else "timesheet_edit").lower()
        worker = (req["employee"] if "employee" in req.keys() and req["employee"] else req["requester"]) or "Worker"
        requester = req["requester"] or worker
        reason = req["reason"] or ""
        week_start = req["week_start"] or ""
        created_at = (req["created_at"] or "")[:19].replace("T", " ")

        if req_status != "pending":
            return templates.TemplateResponse(
                request=request,
                name="notification_decision.html",
                context={
                    "title": f"Request #{id} Already {req_status.capitalize()}",
                    "req_id": id,
                    "kind": kind,
                    "kind_title": "PIN Reset" if kind == "pin_reset" else "Timesheet Change",
                    "req_status": req_status,
                    "already_decided": True,
                    "decided_by": req["decided_by"] or "Admin",
                    "decided_at": req["decided_at"],
                    "admin_note": req["admin_note"],
                    "worker": worker,
                    "requester": requester,
                    "week_start": week_start,
                    "reason": reason,
                    "initial_action": action,
                },
            )

        # Still pending: build diff details
        diff_html = ""
        job = ""
        service_item = ""

        if kind == "pin_reset":
            kind_title = "PIN Reset Request"
        else:
            kind_title = "Timesheet Change Request"
            changes = {}
            try:
                changes = json.loads(req["changes"] or "{}")
            except Exception:
                pass

            current_entry = None
            entry_id = req["entry_id"]
            if entry_id and not str(entry_id).startswith("new"):
                entry_row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
                if entry_row is not None:
                    current_entry = dict(entry_row)
                    job = entry_row["job"]
                    service_item = entry_row["service_item"]

            if not job and isinstance(changes, dict):
                job = changes.get("job", "")
                service_item = changes.get("service_item", "")

            action_type = changes.get("action") if isinstance(changes, dict) else None
            diff_html = _format_diff_table_html(changes, current_entry, action_type)

        return templates.TemplateResponse(
            request=request,
            name="notification_decision.html",
            context={
                "title": f"Review {kind_title} #{id}",
                "req_id": id,
                "kind": kind,
                "kind_title": kind_title,
                "req_status": "pending",
                "already_decided": False,
                "token": token,
                "worker": worker,
                "requester": requester,
                "week_start": week_start,
                "job": job,
                "service_item": service_item,
                "reason": reason,
                "created_at": created_at,
                "diff_html": diff_html,
                "initial_action": action if action in ("approve", "decline") else "approve",
            },
        )
    finally:
        conn.close()


@router.post("/api/notifications/decide")
def execute_notification_decision(
    body: NotificationDecisionBody,
    request: Request,
):
    """
    Applies the admin decision (approve/decline) for a worker notification.
    Authorized by the email action token or dashboard session.
    """
    if not _is_authorized(request, body.id, body.token):
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired review authorization. Please sign in to the Operations Console.",
        )

    decision = ChangeRequestDecision(admin_note=body.admin_note)

    if body.action == "approve":
        result = approve_change_request(body.id, decision)
        return {
            "ok": True,
            "status": "approved",
            "id": body.id,
            "temp_pin": result.get("temp_pin"),
            "name": result.get("name"),
            "result": result,
        }
    elif body.action == "decline":
        result = decline_change_request(body.id, decision)
        return {
            "ok": True,
            "status": "declined",
            "id": body.id,
            "result": result,
        }
    else:
        raise HTTPException(status_code=400, detail="Action must be 'approve' or 'decline'.")
