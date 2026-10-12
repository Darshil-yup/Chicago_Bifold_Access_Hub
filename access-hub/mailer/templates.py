"""
Templates and rendering logic for outbound Chicago BiFold email notifications.
Includes responsive, branded HTML templates and clean plain-text fallbacks.
"""
from __future__ import annotations

import html
from datetime import datetime
from typing import Any, Dict, Tuple


def wrap_html_email(
    title: str,
    body_content: str,
    app_url: str = "",
    show_button: bool = True,
    button_text: str = "Open Access Hub",
) -> str:
    """
    Wraps email content in a responsive, branded HTML container matching
    the Chicago BiFold console styling.
    """
    safe_title = html.escape(title)
    app_link = html.escape(app_url) if app_url else ""
    button_html = ""
    if app_link and show_button:
        button_html = f"""
        <div style="margin-top:24px; text-align:center;">
            <a href="{app_link}" style="display:inline-block; background-color:#b91c1c; color:#ffffff; font-weight:600; font-size:14px; text-decoration:none; padding:10px 22px; border-radius:6px;">
                {html.escape(button_text)}
            </a>
        </div>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{safe_title}</title>
</head>
<body style="margin:0; padding:0; background-color:#f1f5f9; font-family:-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color:#0f172a; line-height:1.5;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9; padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" style="max-width:580px; background-color:#ffffff; border-radius:8px; overflow:hidden; box-shadow:0 1px 3px rgba(0,0,0,0.1); border:1px solid #e2e8f0;" cellspacing="0" cellpadding="0">
          <!-- Header Bar -->
          <tr>
            <td style="background-color:#0f172a; border-bottom:4px solid #b91c1c; padding:16px 24px;">
              <span style="font-size:16px; font-weight:800; color:#ef4444; letter-spacing:-0.02em;">
                CHICAGO <span style="color:#ffffff;">BIFOLD</span>
              </span>
              <span style="font-size:12px; color:#94a3b8; margin-left:8px; font-weight:500;">
                Access Hub Alerts
              </span>
            </td>
          </tr>
          <!-- Body Content -->
          <tr>
            <td style="padding:28px 24px;">
              <h2 style="margin:0 0 16px; font-size:18px; font-weight:700; color:#0f172a; letter-spacing:-0.01em;">
                {safe_title}
              </h2>
              <div style="font-size:14px; color:#334155; line-height:1.6;">
                {body_content}
              </div>
              {button_html}
            </td>
          </tr>
          <!-- Footer -->
          <tr>
            <td style="background-color:#f8fafc; border-top:1px solid #e2e8f0; padding:14px 24px; font-size:11px; color:#64748b; text-align:center;">
              Sent automatically by Chicago BiFold Access Hub &bull; Do not reply directly to this automated alert.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


def _resolve_base_url(app_url: str = "") -> str:
    """Returns absolute base URL with trailing slash."""
    if app_url:
        return app_url.rstrip("/") + "/"
    try:
        from database import get_setting
        stored = (get_setting("public_app_url") or "").strip()
        if stored:
            return stored.rstrip("/") + "/"
    except Exception:
        pass
    try:
        import config
        if getattr(config, "PUBLIC_APP_URL", ""):
            return config.PUBLIC_APP_URL.rstrip("/") + "/"
    except Exception:
        pass
    return "http://localhost:8000/"


_DAY_KEYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
_DAY_LABELS = {
    "sun": "Sunday",
    "mon": "Monday",
    "tue": "Tuesday",
    "wed": "Wednesday",
    "thu": "Thursday",
    "fri": "Friday",
    "sat": "Saturday",
}


def _format_diff_table_html(changes: dict, current: dict | None, action: str | None = None) -> str:
    """Renders HTML comparison diff for change requests."""
    action_str = action or (changes.get("action") if isinstance(changes, dict) else None) or "edit"
    action = str(action_str).lower()
    changes = changes or {}
    current = current or {}

    rows = []

    if action == "add":
        rows.append(
            '<tr><td colspan="3" style="padding:6px 10px; background:#e0f2fe; color:#0369a1; font-weight:700; font-size:12px; border-radius:4px;">'
            '+ New Timesheet Line'
            '</td></tr>'
        )
        if changes.get("job"):
            rows.append(f'<tr><td style="padding:6px 10px; color:#64748b;">Job</td><td colspan="2" style="padding:6px 10px; font-weight:600;">{html.escape(str(changes["job"]))}</td></tr>')
        if changes.get("service_item"):
            rows.append(f'<tr><td style="padding:6px 10px; color:#64748b;">Item</td><td colspan="2" style="padding:6px 10px; font-weight:600;">{html.escape(str(changes["service_item"]))}</td></tr>')
        for d in _DAY_KEYS:
            h = float(changes.get(d) or 0)
            if h > 0:
                rows.append(f'<tr><td style="padding:6px 10px; color:#64748b;">{_DAY_LABELS[d]}</td><td colspan="2" style="padding:6px 10px; font-weight:700; color:#0f172a;">{h:.1f}h</td></tr>')
        if changes.get("notes"):
            rows.append(f'<tr><td style="padding:6px 10px; color:#64748b;">Notes</td><td colspan="2" style="padding:6px 10px; font-style:italic;">"{html.escape(str(changes["notes"]))}"</td></tr>')

    elif action == "delete":
        rows.append(
            '<tr><td colspan="3" style="padding:6px 10px; background:#fee2e2; color:#b91c1c; font-weight:700; font-size:12px; border-radius:4px;">'
            '&times; Line Deletion Requested'
            '</td></tr>'
        )
        if current.get("job"):
            rows.append(f'<tr><td style="padding:6px 10px; color:#64748b;">Job</td><td colspan="2" style="padding:6px 10px; text-decoration:line-through; color:#ef4444;">{html.escape(str(current["job"]))}</td></tr>')
        if current.get("service_item"):
            rows.append(f'<tr><td style="padding:6px 10px; color:#64748b;">Item</td><td colspan="2" style="padding:6px 10px; text-decoration:line-through; color:#ef4444;">{html.escape(str(current["service_item"]))}</td></tr>')

    else:
        # Edit diff
        if changes.get("job") and changes["job"] != current.get("job"):
            rows.append(
                f'<tr><td style="padding:6px 10px; color:#64748b;">Job</td>'
                f'<td style="padding:6px 10px; color:#64748b;">{html.escape(str(current.get("job") or "—"))}</td>'
                f'<td style="padding:6px 10px; font-weight:700; color:#0f172a;">{html.escape(str(changes["job"]))}</td></tr>'
            )
        if changes.get("service_item") and changes["service_item"] != current.get("service_item"):
            rows.append(
                f'<tr><td style="padding:6px 10px; color:#64748b;">Service Item</td>'
                f'<td style="padding:6px 10px; color:#64748b;">{html.escape(str(current.get("service_item") or "—"))}</td>'
                f'<td style="padding:6px 10px; font-weight:700; color:#0f172a;">{html.escape(str(changes["service_item"]))}</td></tr>'
            )

        was_tot = 0.0
        new_tot = 0.0
        for d in _DAY_KEYS:
            was_h = float(current.get(d) or 0) if current else 0.0
            new_h = float(changes.get(d)) if d in changes else was_h
            was_tot += was_h
            new_tot += new_h
            if d in changes or was_h != new_h:
                diff = new_h - was_h
                diff_badge = f'<span style="color:#16a34a; font-weight:700;">+{diff:.1f}h</span>' if diff > 0 else (
                    f'<span style="color:#dc2626; font-weight:700;">{diff:.1f}h</span>' if diff < 0 else '<span style="color:#94a3b8;">no change</span>'
                )
                rows.append(
                    f'<tr><td style="padding:6px 10px; color:#64748b;">{_DAY_LABELS[d]}</td>'
                    f'<td style="padding:6px 10px; color:#64748b;">{was_h:.1f}h</td>'
                    f'<td style="padding:6px 10px; font-weight:700; color:#0f172a;">{new_h:.1f}h &nbsp; {diff_badge}</td></tr>'
                )

        diff_tot = new_tot - was_tot
        diff_tot_badge = f'<span style="color:#16a34a; font-weight:700;">+{diff_tot:.1f}h</span>' if diff_tot > 0 else (
            f'<span style="color:#dc2626; font-weight:700;">{diff_tot:.1f}h</span>' if diff_tot < 0 else '<span style="color:#94a3b8;">no change</span>'
        )
        rows.append(
            f'<tr style="border-top:1px solid #cbd5e1; font-weight:700; background:#f8fafc;">'
            f'<td style="padding:6px 10px; color:#0f172a;">Total Hours</td>'
            f'<td style="padding:6px 10px; color:#64748b;">{was_tot:.1f}h</td>'
            f'<td style="padding:6px 10px; color:#0f172a;">{new_tot:.1f}h &nbsp; {diff_tot_badge}</td></tr>'
        )

        if changes.get("notes") and changes["notes"] != current.get("notes"):
            rows.append(
                f'<tr><td style="padding:6px 10px; color:#64748b;">Notes</td>'
                f'<td style="padding:6px 10px; color:#64748b; font-style:italic;">"{html.escape(str(current.get("notes") or ""))}"</td>'
                f'<td style="padding:6px 10px; font-weight:600; color:#0f172a; font-style:italic;">"{html.escape(str(changes["notes"]))}"</td></tr>'
            )

    if not rows:
        return '<p style="color:#64748b; font-size:12px; margin:4px 0;">(No detailed day changes provided)</p>'

    return (
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin:10px 0; border:1px solid #e2e8f0; border-radius:6px; font-size:13px; border-collapse:collapse;">'
        '<tr style="background:#f1f5f9; border-bottom:1px solid #cbd5e1; text-align:left; color:#475569; font-size:11px; text-transform:uppercase;">'
        '<th style="padding:6px 10px;">Item / Day</th><th style="padding:6px 10px;">Before</th><th style="padding:6px 10px;">Proposed</th></tr>'
        + "".join(rows) +
        '</table>'
    )


def _format_diff_table_text(changes: dict, current: dict | None, action: str | None = None) -> str:
    """Renders plain text comparison diff for change requests."""
    action_str = action or (changes.get("action") if isinstance(changes, dict) else None) or "edit"
    action = str(action_str).lower()
    changes = changes or {}
    current = current or {}
    lines = []

    if action == "add":
        lines.append("+ NEW TIMESHEET LINE:")
        if changes.get("job"):
            lines.append(f"  Job: {changes['job']}")
        if changes.get("service_item"):
            lines.append(f"  Item: {changes['service_item']}")
        for d in _DAY_KEYS:
            h = float(changes.get(d) or 0)
            if h > 0:
                lines.append(f"  {_DAY_LABELS[d]}: {h:.1f}h")
        if changes.get("notes"):
            lines.append(f"  Notes: {changes['notes']}")
    elif action == "delete":
        lines.append("x LINE DELETION REQUESTED:")
        if current.get("job"):
            lines.append(f"  Job to delete: {current['job']}")
    else:
        was_tot = sum(float(current.get(d) or 0) for d in _DAY_KEYS) if current else 0.0
        new_tot = was_tot
        for d in _DAY_KEYS:
            was_h = float(current.get(d) or 0) if current else 0.0
            new_h = float(changes.get(d)) if d in changes else was_h
            if d in changes or was_h != new_h:
                diff = new_h - was_h
                sign = f"+{diff:.1f}h" if diff > 0 else f"{diff:.1f}h"
                lines.append(f"  {_DAY_LABELS[d]}: {was_h:.1f}h -> {new_h:.1f}h ({sign})")
            new_tot += (new_h - was_h)
        if was_tot != new_tot or lines:
            diff_tot = new_tot - was_tot
            sign = f"+{diff_tot:.1f}h" if diff_tot > 0 else f"{diff_tot:.1f}h"
            lines.append(f"  Total Hours: {was_tot:.1f}h -> {new_tot:.1f}h ({sign})")

    return "\n".join(lines) if lines else "(No specific day changes recorded)"


def render_event(
    event: str,
    payload: dict[str, Any],
    app_url: str = "",
) -> tuple[str, str, str]:
    """
    Renders (subject, body_text, body_html) for a given event and payload.
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    base_url = _resolve_base_url(app_url)

    if event == "pin_reset_requested":
        name = payload.get("name", "Unknown Worker")
        note = payload.get("note", "Requested from sign-in screen")
        req_id = payload.get("req_id")
        subject = f"[Chicago BiFold] PIN Reset Requested: {name}"

        token = ""
        approve_url = ""
        decline_url = ""
        console_url = f"{base_url}dashboard#notifications"
        if req_id is not None:
            try:
                from mailer.action_token import generate_action_token
                token = generate_action_token(int(req_id))
                approve_url = f"{base_url}notifications/decide?id={req_id}&action=approve&token={token}"
                decline_url = f"{base_url}notifications/decide?id={req_id}&action=decline&token={token}"
                console_url = f"{base_url}dashboard#notifications?req={req_id}"
            except Exception:
                pass

        action_links_text = ""
        action_buttons_html = ""
        if approve_url:
            action_links_text = (
                f"\nACTIONS (Accept/Decline):\n"
                f"- To Approve and issue temporary PIN:\n  {approve_url}\n\n"
                f"- To Decline this request:\n  {decline_url}\n\n"
                f"- Or review in Hub Console:\n  {console_url}\n"
            )
            action_buttons_html = f"""
            <div style="margin:26px 0 12px; text-align:center;">
                <a href="{approve_url}" style="display:inline-block; background-color:#16a34a; color:#ffffff; font-weight:700; font-size:14px; text-decoration:none; padding:12px 22px; border-radius:6px; margin:0 6px 8px 0; box-shadow:0 1px 2px rgba(0,0,0,0.1);">
                    &#10003; Reset PIN &amp; Issue Temp PIN
                </a>
                <a href="{decline_url}" style="display:inline-block; background-color:#dc2626; color:#ffffff; font-weight:700; font-size:14px; text-decoration:none; padding:12px 22px; border-radius:6px; margin:0 6px 8px 0; box-shadow:0 1px 2px rgba(0,0,0,0.1);">
                    &#10005; Decline Request
                </a>
            </div>
            <div style="text-align:center; margin-bottom:4px;">
                <a href="{console_url}" style="font-size:12px; color:#64748b; text-decoration:underline;">
                    Review in Operations Console &rarr;
                </a>
            </div>
            """
        else:
            action_buttons_html = f"""
            <div style="margin-top:20px; text-align:center;">
                <a href="{console_url}" style="display:inline-block; background-color:#b91c1c; color:#ffffff; font-weight:600; font-size:14px; text-decoration:none; padding:10px 22px; border-radius:6px;">
                    Open Hub Console Users
                </a>
            </div>
            """

        body_text = (
            f"Worker PIN Reset Request\n\n"
            f"Worker: {name}\n"
            f"Note: {note}\n"
            f"Requested At: {now_str}\n"
            f"Status: Worker cannot sign in to the mobile app.\n\n"
            f"Effect: Approving issues a new temporary PIN and requires them to choose a PIN on next sign-in.\n"
            f"{action_links_text}"
        )

        body_html = wrap_html_email(
            title=f"PIN Reset Requested for {html.escape(name)}",
            body_content=f"""
            <p><strong>{html.escape(name)}</strong> has requested a PIN reset from the mobile app sign-in screen.</p>
            <div style="background:#f8fafc; border-left:3px solid #b91c1c; padding:12px 14px; margin:16px 0; border-radius:0 4px 4px 0;">
              <strong>Note from worker:</strong><br>
              <span style="color:#475569;">{html.escape(str(note))}</span>
            </div>
            <p style="margin-top:10px; font-size:13px; color:#64748b;">
              Requested at {now_str}. Approving grants a temporary 4-digit PIN and requires them to choose their own on next sign-in.
            </p>
            {action_buttons_html}
            """,
            app_url=base_url,
            show_button=False,
        )

    elif event == "change_request_submitted":
        worker = payload.get("worker", payload.get("employee", "Unknown Worker"))
        requester = payload.get("requester", worker)
        week = payload.get("week_start", "N/A")
        reason = payload.get("reason", "No reason provided")
        req_id = payload.get("req_id")
        changes = payload.get("changes", {})
        current = payload.get("current")
        action = payload.get("action")
        job = payload.get("job") or (changes.get("job") if isinstance(changes, dict) else "") or (current.get("job") if isinstance(current, dict) else "")
        service_item = payload.get("service_item") or (changes.get("service_item") if isinstance(changes, dict) else "") or (current.get("service_item") if isinstance(current, dict) else "")

        subject = f"[Chicago BiFold] Timesheet Change Request: {worker}"

        diff_html = _format_diff_table_html(changes, current, action)
        diff_text = _format_diff_table_text(changes, current, action)

        token = ""
        approve_url = ""
        decline_url = ""
        console_url = f"{base_url}dashboard#notifications"
        if req_id is not None:
            try:
                from mailer.action_token import generate_action_token
                token = generate_action_token(int(req_id))
                approve_url = f"{base_url}notifications/decide?id={req_id}&action=approve&token={token}"
                decline_url = f"{base_url}notifications/decide?id={req_id}&action=decline&token={token}"
                console_url = f"{base_url}dashboard#notifications?req={req_id}"
            except Exception:
                pass

        action_links_text = ""
        action_buttons_html = ""
        if approve_url:
            action_links_text = (
                f"\nACTIONS (Accept/Decline):\n"
                f"- To Accept and apply changes:\n  {approve_url}\n\n"
                f"- To Decline this request:\n  {decline_url}\n\n"
                f"- Or review in Hub Console:\n  {console_url}\n"
            )
            action_buttons_html = f"""
            <div style="margin:26px 0 12px; text-align:center;">
                <a href="{approve_url}" style="display:inline-block; background-color:#16a34a; color:#ffffff; font-weight:700; font-size:14px; text-decoration:none; padding:12px 24px; border-radius:6px; margin:0 6px 8px 0; box-shadow:0 1px 2px rgba(0,0,0,0.1);">
                    &#10003; Accept Request
                </a>
                <a href="{decline_url}" style="display:inline-block; background-color:#dc2626; color:#ffffff; font-weight:700; font-size:14px; text-decoration:none; padding:12px 24px; border-radius:6px; margin:0 6px 8px 0; box-shadow:0 1px 2px rgba(0,0,0,0.1);">
                    &#10005; Decline Request
                </a>
            </div>
            <div style="text-align:center; margin-bottom:4px;">
                <a href="{console_url}" style="font-size:12px; color:#64748b; text-decoration:underline;">
                    Review in Operations Console &rarr;
                </a>
            </div>
            """
        else:
            action_buttons_html = f"""
            <div style="margin-top:20px; text-align:center;">
                <a href="{console_url}" style="display:inline-block; background-color:#0284c7; color:#ffffff; font-weight:600; font-size:14px; text-decoration:none; padding:10px 22px; border-radius:6px;">
                    Review in Operations Console
                </a>
            </div>
            """

        job_info_html = ""
        if job or service_item:
            job_info_html = f'<p style="margin:6px 0; font-size:13px; color:#475569;"><strong>Job / Item:</strong> {html.escape(str(job))} {("— " + html.escape(str(service_item))) if service_item else ""}</p>'

        body_text = (
            f"Timesheet Change Request Submitted\n\n"
            f"Worker: {worker}\n"
            f"Submitted By: {requester}\n"
            f"Week Starting: {week}\n"
            f"{f'Job / Item: {job} — {service_item}' if (job or service_item) else ''}\n"
            f"Reason: {reason}\n"
            f"Submitted At: {now_str}\n\n"
            f"PROPOSED CHANGES:\n"
            f"{diff_text}\n"
            f"{action_links_text}"
        )

        body_html = wrap_html_email(
            title=f"Timesheet Change Request: {html.escape(worker)}",
            body_content=f"""
            <p>A timesheet change request was submitted for <strong>{html.escape(worker)}</strong> (Week of {html.escape(week)}).</p>
            {job_info_html}
            <div style="background:#f8fafc; border-left:3px solid #0284c7; padding:10px 14px; margin:14px 0; border-radius:0 4px 4px 0;">
              <strong>Submitted by:</strong> {html.escape(requester)}<br>
              <strong>Reason from worker:</strong> {html.escape(str(reason))}
            </div>
            <h4 style="margin:16px 0 8px; font-size:13px; text-transform:uppercase; letter-spacing:0.04em; color:#475569;">Proposed Changes:</h4>
            {diff_html}
            <p style="margin-top:12px; font-size:12px; color:#64748b;">
              Submitted at {now_str}. Approving writes changes to the timesheet and re-queues the week for Access sync.
            </p>
            {action_buttons_html}
            """,
            app_url=base_url,
            show_button=False,
        )

    elif event == "change_request_decided":
        worker = payload.get("worker", payload.get("employee", "Worker"))
        decision = payload.get("decision", "reviewed").upper()
        reviewer = payload.get("reviewer", "Supervisor")
        week = payload.get("week_start", "N/A")
        subject = f"[Chicago BiFold] Timesheet Request {decision}: {worker}"

        body_text = (
            f"Timesheet Change Request Decision\n\n"
            f"Worker: {worker}\n"
            f"Week Starting: {week}\n"
            f"Status: {decision}\n"
            f"Reviewed By: {reviewer}\n"
            f"Reviewed At: {now_str}\n"
        )

        badge_color = "#16a34a" if decision.lower() == "approved" else "#dc2626"
        body_html = wrap_html_email(
            title=f"Timesheet Request {html.escape(decision)}",
            body_content=f"""
            <p>The timesheet change request for <strong>{html.escape(worker)}</strong> (Week of {html.escape(week)}) has been marked as:</p>
            <p style="margin:14px 0;"><span style="display:inline-block; padding:4px 10px; border-radius:4px; font-weight:700; color:#fff; background-color:{badge_color};">{html.escape(decision)}</span></p>
            <p style="font-size:13px; color:#64748b;">Reviewed by {html.escape(reviewer)} at {now_str}.</p>
            """,
            app_url=app_url,
        )

    elif event == "queue_needs_review":
        row_id = payload.get("row_id", payload.get("id", "?"))
        txn_type = payload.get("transaction_type", "transaction")
        worker = payload.get("employee_name", "Unknown")
        error_msg = payload.get("error", "Max retry attempts exceeded")
        subject = f"[Chicago BiFold ALERT] Queue item needs review (ID: #{row_id})"

        body_text = (
            f"Pending Queue Transaction Parked for Review\n\n"
            f"Transaction ID: #{row_id}\n"
            f"Type: {txn_type}\n"
            f"Worker: {worker}\n"
            f"Error: {error_msg}\n"
            f"Time: {now_str}\n\n"
            f"Action Required:\n"
            f"Open Access Hub -> Queue tab to inspect the error, fix the row, or re-run sync."
        )

        body_html = wrap_html_email(
            title=f"Queue Item #{row_id} Needs Review",
            body_content=f"""
            <p>A pending transaction could not be synced into MS Access and has been marked as <strong>needs_review</strong>.</p>
            <table style="width:100%; border-collapse:collapse; margin:14px 0; font-size:13px;">
              <tr><td style="padding:6px 0; color:#64748b; width:120px;"><strong>Transaction:</strong></td><td>#{row_id} ({html.escape(str(txn_type))})</td></tr>
              <tr><td style="padding:6px 0; color:#64748b;"><strong>Worker:</strong></td><td>{html.escape(str(worker))}</td></tr>
              <tr><td style="padding:6px 0; color:#64748b;"><strong>Error:</strong></td><td style="color:#b91c1c; font-family:monospace;">{html.escape(str(error_msg))}</td></tr>
            </table>
            <p style="font-size:13px; color:#64748b;">Parked at {now_str}. Open the <strong>Queue</strong> tab on the Hub console to retry or discard.</p>
            """,
            app_url=app_url,
        )

    elif event == "customer_quote_response":
        # view_only = the copy for a partner: the answer itself, with no customer contact
        # details and no link or button into the Hub.
        view_only = bool(payload.get("view_only"))
        ref = payload.get("inquiry_number", "?")
        answer = payload.get("answer", "")
        who = payload.get("customer_email") or "the customer"
        cust_name = payload.get("customer_name", "")
        project = payload.get("project_name", "")
        note = payload.get("note", "")
        subject = f"[Chicago BiFold] Customer replied to quote {ref}: {answer}"

        body_text = (
            "A customer answered a quote follow-up.\n\n"
            f"Quote: {ref}\n"
            + (f"Project: {project}\n" if project else "")
            + (f"Customer: {cust_name}\n" if cust_name else "")
            + ("" if view_only else f"Email: {who}\n")
            + f"Answer: {answer}\n"
            + (f"Note: {note}\n" if note else "")
            + f"Time: {now_str}\n"
            + ("" if view_only else "\nOpen Access Hub -> Quotes to see the full history.")
        )
        note_row = (
            f'<tr><td style="padding:6px 0; color:#64748b;"><strong>Note:</strong></td>'
            f'<td>{html.escape(str(note))}</td></tr>' if note else ""
        )
        def _row(label, value):
            return (f'<tr><td style="padding:6px 0; color:#64748b;"><strong>{label}:</strong></td>'
                    f'<td>{html.escape(str(value))}</td></tr>' if value else "")
        email_row = "" if view_only else (
            f'<tr><td style="padding:6px 0; color:#64748b;"><strong>Email:</strong></td>'
            f'<td>{html.escape(str(who))}</td></tr>'
        )
        body_html = wrap_html_email(
            title=f"Customer replied to quote {ref}",
            body_content=f"""
            <p>A customer answered a quote follow-up email.</p>
            <table style="width:100%; border-collapse:collapse; margin:14px 0; font-size:13px;">
              <tr><td style="padding:6px 0; color:#64748b; width:120px;"><strong>Quote:</strong></td><td>{html.escape(str(ref))}</td></tr>
              {_row("Project", project)}
              {_row("Customer", cust_name)}
              {email_row}
              <tr><td style="padding:6px 0; color:#64748b;"><strong>Answer:</strong></td><td><strong>{html.escape(str(answer))}</strong></td></tr>
              {note_row}
            </table>
            <p style="font-size:13px; color:#64748b;">Received {now_str}.</p>
            """,
            app_url="" if view_only else app_url,
            show_button=not view_only,
        )

    elif event == "hub_degraded":
        reason = payload.get("reason", "Access database unreachable or locked")
        subject = "[Chicago BiFold ALERT] Access Hub status DEGRADED"

        body_text = (
            f"Access Hub Health Alert: DEGRADED\n\n"
            f"The Hub service has detected a system issue.\n"
            f"Reason: {reason}\n"
            f"Timestamp: {now_str}\n\n"
            f"Please check the Hub PC and ensure the MS Access database file is accessible."
        )

        body_html = wrap_html_email(
            title="Access Hub Status: DEGRADED",
            body_content=f"""
            <p style="color:#b91c1c; font-weight:600;">The Access Hub service has entered a degraded state.</p>
            <div style="background:#fef2f2; border-left:3px solid #b91c1c; padding:10px 14px; margin:14px 0; border-radius:0 4px 4px 0;">
              <strong>Diagnostic details:</strong><br>
              <span style="color:#991b1b; font-size:13px;">{html.escape(str(reason))}</span>
            </div>
            <p style="font-size:13px; color:#64748b;">Detected at {now_str}. Offline transactions continue to be safely queued locally.</p>
            """,
            app_url=app_url,
        )

    elif event == "hub_recovered":
        subject = "[Chicago BiFold] Access Hub Recovered to OK"

        body_text = (
            f"Access Hub Health Recovery\n\n"
            f"The Hub service has recovered and is now operating normally (OK).\n"
            f"Timestamp: {now_str}\n"
        )

        body_html = wrap_html_email(
            title="Access Hub Status: Recovered (OK)",
            body_content=f"""
            <p style="color:#16a34a; font-weight:600;">The Access Hub health status has returned to OK.</p>
            <p style="font-size:13px; color:#64748b;">The MS Access database is reachable and normal background synchronization has resumed ({now_str}).</p>
            """,
            app_url=app_url,
        )

    elif event == "test_message":
        test_to = payload.get("to", "recipient")
        subject = "[Chicago BiFold] Test Email from Access Hub"

        body_text = (
            f"Access Hub Test Email\n\n"
            f"This is a diagnostic test email sent from the Access Hub console.\n"
            f"Recipient: {test_to}\n"
            f"Timestamp: {now_str}\n\n"
            f"If you received this message, your outbound email settings are working correctly!"
        )

        body_html = wrap_html_email(
            title="Test Email Connection Successful",
            body_content=f"""
            <p>This is a test notification dispatched from the Chicago BiFold Access Hub.</p>
            <div style="background:#f0fdf4; border:1px solid #bbf7d0; color:#166534; padding:12px; border-radius:6px; margin:14px 0;">
              <strong>Connection Verified!</strong> Outbound email routing and credentials are functioning properly.
            </div>
            <p style="font-size:12px; color:#64748b;">Dispatched at {now_str} to {html.escape(str(test_to))}.</p>
            """,
            app_url=app_url,
        )

    else:
        # Generic fallback for any custom or future events
        custom_subj = payload.get("subject", f"[Chicago BiFold] Alert: {event}")
        custom_text = payload.get("message", payload.get("text", f"Event triggered: {event} at {now_str}"))
        subject = custom_subj
        body_text = f"{event}\n\n{custom_text}\n\nTime: {now_str}"
        body_html = wrap_html_email(
            title=f"Notification: {html.escape(event)}",
            body_content=f"<p>{html.escape(str(custom_text))}</p><p style='font-size:12px; color:#64748b;'>{now_str}</p>",
            app_url=app_url,
        )

    return subject, body_text, body_html
