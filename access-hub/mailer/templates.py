"""
Templates and rendering logic for outbound Chicago BiFold email notifications.
Includes responsive, branded HTML templates and clean plain-text fallbacks.
"""
from __future__ import annotations

import html
from datetime import datetime

from Timesheet.hoursfmt import hours_text as _hm
from urllib.parse import quote_plus
from typing import Any, Dict, Tuple


def local_stamp(moment: datetime | None = None) -> str:
    """
    A wall-clock time with the UTC offset of the Hub PC, e.g. "2026-11-05 00:07:46 (UTC+05:30)".
    The Hub PC's time zone is whatever Windows says, and the people reading these emails may be elsewhere
    (the developer in India, the owner in Chicago), so a bare time is ambiguous.
    """
    moment = moment or datetime.now()
    if moment.tzinfo is None:
        moment = moment.astimezone()                          # a naive value is the PC's local time
    offset = moment.utcoffset()
    minutes = int(offset.total_seconds() // 60) if offset is not None else 0
    sign = "+" if minutes >= 0 else "-"
    hh, mm = divmod(abs(minutes), 60)
    return f"{moment.strftime('%Y-%m-%d %H:%M:%S')} (UTC{sign}{hh:02d}:{mm:02d})"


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


# The diff table is written for a white email. On the dark approval page the same colours are swapped for
# light-on-dark ones, so every label and value stays readable.
_DARK_SWAPS = (
    ("color:#64748b", "color:#a8b3c7"), ("color:#0f172a", "color:#f8fafc"), ("color:#475569", "color:#cbd5e1"),
    ("color:#94a3b8", "color:#cbd5e1"), ("background:#f1f5f9", "background:#1e293b"), ("background:#f8fafc", "background:#1e293b"),
    ("background:#e0f2fe; color:#0369a1", "background:#0c4a6e; color:#bae6fd"),
    ("background:#fee2e2; color:#b91c1c", "background:#7f1d1d; color:#fecaca"),
    ("border:1px solid #e2e8f0", "border:1px solid #334155"), ("border-bottom:1px solid #cbd5e1", "border-bottom:1px solid #334155"),
    ("border-top:1px solid #cbd5e1", "border-top:1px solid #334155"),
    ("color:#16a34a", "color:#4ade80"), ("color:#dc2626", "color:#f87171"), ("color:#ef4444", "color:#f87171"),
)


def _day_label(d: str, week_start: str | None) -> str:
    """'Wednesday', or 'Wednesday, Oct 14' when the week is known."""
    label = _DAY_LABELS[d]
    if week_start:
        try:
            from datetime import date, timedelta
            day = date.fromisoformat(str(week_start)[:10]) + timedelta(days=_DAY_KEYS.index(d))
            return f"{label}, {day.strftime('%b')} {day.day}"
        except (ValueError, TypeError):
            pass
    return label


def _format_diff_table_html(changes: dict, current: dict | None, action: str | None = None,
                            dark: bool = False, week_start: str | None = None) -> str:
    """Renders HTML comparison diff for change requests (dark=True for the approval page)."""
    out = _format_diff_table_light(changes, current, action, week_start)
    if dark:
        for a, b in _DARK_SWAPS:
            out = out.replace(a, b)
    return out


def _format_diff_table_light(changes: dict, current: dict | None, action: str | None = None,
                             week_start: str | None = None) -> str:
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
                rows.append(f'<tr><td style="padding:6px 10px; color:#64748b;">{_day_label(d, week_start)}</td><td colspan="2" style="padding:6px 10px; font-weight:700; color:#0f172a;">{_hm(h)} h</td></tr>')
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
                diff_badge = f'<span style="color:#16a34a; font-weight:700;">+{_hm(diff)} h</span>' if diff > 0 else (
                    f'<span style="color:#dc2626; font-weight:700;">{_hm(diff)} h</span>' if diff < 0 else '<span style="color:#94a3b8;">no change</span>'
                )
                rows.append(
                    f'<tr><td style="padding:6px 10px; color:#64748b;">{_DAY_LABELS[d]}</td>'
                    f'<td style="padding:6px 10px; color:#64748b;">{_hm(was_h)} h</td>'
                    f'<td style="padding:6px 10px; font-weight:700; color:#0f172a;">{_hm(new_h)} h &nbsp; {diff_badge}</td></tr>'
                )

        diff_tot = new_tot - was_tot
        diff_tot_badge = f'<span style="color:#16a34a; font-weight:700;">+{_hm(diff_tot)} h</span>' if diff_tot > 0 else (
            f'<span style="color:#dc2626; font-weight:700;">{_hm(diff_tot)} h</span>' if diff_tot < 0 else '<span style="color:#94a3b8;">no change</span>'
        )
        rows.append(
            f'<tr style="border-top:1px solid #cbd5e1; font-weight:700; background:#f8fafc;">'
            f'<td style="padding:6px 10px; color:#0f172a;">Total Hours</td>'
            f'<td style="padding:6px 10px; color:#64748b;">{_hm(was_tot)} h</td>'
            f'<td style="padding:6px 10px; color:#0f172a;">{_hm(new_tot)} h &nbsp; {diff_tot_badge}</td></tr>'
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
                lines.append(f"  {_DAY_LABELS[d]}: {_hm(h)} h")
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
                sign = f"+{_hm(diff)} h" if diff > 0 else f"{_hm(diff)} h"
                lines.append(f"  {_DAY_LABELS[d]}: {_hm(was_h)} h -> {_hm(new_h)} h ({sign})")
            new_tot += (new_h - was_h)
        if was_tot != new_tot or lines:
            diff_tot = new_tot - was_tot
            sign = f"+{_hm(diff_tot)} h" if diff_tot > 0 else f"{_hm(diff_tot)} h"
            lines.append(f"  Total Hours: {_hm(was_tot)} h -> {_hm(new_tot)} h ({sign})")

    return "\n".join(lines) if lines else "(No specific day changes recorded)"


_DAY_PAIRS = (("sun", "Sun"), ("mon", "Mon"), ("tue", "Tue"), ("wed", "Wed"), ("thu", "Thu"), ("fri", "Fri"), ("sat", "Sat"))


def _render_timesheet_week(event: str, payload: dict[str, Any], base_url: str, app_url: str) -> tuple[str, str, str]:
    """Weekly timesheet emails: submitted (a notice, nothing to approve), reopened/locked (owner's copy), missing (daily reminder)."""
    base = base_url.rstrip("/")
    open_link = f"{base}/timesheet"
    if event == "timesheet_week_submitted":
        worker = str(payload.get("worker", "A worker"))
        label = str(payload.get("week_label", payload.get("week_start", "")))
        total = _hm(payload.get("total_hours"))
        by = str(payload.get("submitted_by", worker))
        behalf = bool(payload.get("on_behalf"))
        daily = payload.get("daily") or {}
        days_html = "".join(
            f'<td style="padding:6px 10px;text-align:center;{"color:#94a3b8;" if not daily.get(k) else "font-weight:700;"}">{_hm(daily.get(k) or 0) if daily.get(k) else "–"}</td>'
            for k, _l in _DAY_PAIRS)
        head_html = "".join(f'<th style="padding:6px 10px;">{l}</th>' for _k, l in _DAY_PAIRS)
        subject = f"[Chicago BiFold] Timesheet submitted: {worker}, week of {payload.get('week_start')} ({total} h)"
        body_text = (f"{worker} submitted their timesheet for {label} ({total} h)"
                     + (f", entered by {by}" if behalf else "") + ".\n\n"
                     + f"The week is now locked. If it needs a correction, reopen it in the timesheet app: {open_link}")
        body_html = wrap_html_email(
            title=f"Timesheet submitted: {html.escape(worker)}",
            body_content=f"""
            <p><b>{html.escape(worker)}</b> submitted their timesheet for <b>{html.escape(label)}</b>{f' (entered by {html.escape(by)})' if behalf else ''}.</p>
            <table style="width:100%;border-collapse:collapse;font-size:13px;margin:12px 0;border:1px solid #e2e8f0;">
              <tr style="background:#f1f5f9;color:#475569;font-size:11px;text-transform:uppercase;">{head_html}<th style="padding:6px 10px;">Total</th></tr>
              <tr>{days_html}<td style="padding:6px 10px;text-align:center;font-weight:800;">{total} h</td></tr>
            </table>
            <p style="font-size:12px;color:#64748b;">Submitting locks the week; nothing needs approving. If it needs a correction, reopen it in the timesheet app.</p>
            """,
            app_url=open_link, button_text="Open the timesheet",
        )
        return subject, body_text, body_html

    if event == "timesheet_week_decided":
        worker = str(payload.get("worker", "A worker"))
        label = str(payload.get("week_label", payload.get("week_start", "")))
        decision = str(payload.get("decision", "updated"))
        by = str(payload.get("by", ""))
        note = str(payload.get("note") or "")
        total = _hm(payload.get("total_hours"))
        verb = {"unlocked": "reopened", "locked": "locked again"}.get(decision, decision)
        colour = {"approved": "#16a34a", "returned": "#b45309", "unlocked": "#b45309", "locked": "#475569"}.get(decision, "#475569")
        subject = f"[Chicago BiFold] Timesheet {decision}: {worker}, week of {payload.get('week_start')}"
        body_text = f"{worker}'s timesheet for {label} ({total} h) was {verb} by {by}." + (f"\nNote: {note}" if note else "") + f"\n\n{open_link}"
        body_html = wrap_html_email(
            title=f"Timesheet {html.escape(decision)}: {html.escape(worker)}",
            body_content=f"""
            <p><b>{html.escape(worker)}</b>&rsquo;s timesheet for <b>{html.escape(label)}</b> ({total} h) was
               <b style="color:{colour};">{html.escape(verb)}</b> by <b>{html.escape(by)}</b>.</p>
            {f'<p style="background:#fff7ed;border-left:3px solid #b45309;padding:8px 12px;">{html.escape(note)}</p>' if note else ''}
            <p style="font-size:12px;color:#64748b;">This is a copy for the owner.</p>
            """,
            app_url=open_link, button_text="Open the timesheet",
        )
        return subject, body_text, body_html

    items = payload.get("items") or []
    subject = f"[Chicago BiFold] {len(items)} timesheet{'s' if len(items) != 1 else ''} not submitted"
    lines = [f"{it.get('worker')}: week of {it.get('week_start')}, {_hm(it.get('total_hours'))} h, {it.get('status')}" for it in items]
    rows = "".join(
        f'<tr><td style="padding:6px 10px;"><b>{html.escape(str(it.get("worker")))}</b></td>'
        f'<td style="padding:6px 10px;">{html.escape(str(it.get("week_start")))}</td>'
        f'<td style="padding:6px 10px;text-align:right;">{_hm(it.get("total_hours"))} h</td>'
        f'<td style="padding:6px 10px;">{html.escape(str(it.get("status")))}</td></tr>' for it in items)
    body_text = "These workers have hours on a week but have not submitted their timesheet:\n\n" + "\n".join(lines) + f"\n\nOpen the timesheet app: {open_link}"
    body_html = wrap_html_email(
        title="Timesheets not submitted",
        body_content=f"""
        <p>These workers have hours on a week but have not submitted their timesheet. You can submit for them in the timesheet app.</p>
        <table style="width:100%;border-collapse:collapse;font-size:13px;margin:12px 0;">
          <tr style="background:#f1f5f9;color:#475569;font-size:11px;text-transform:uppercase;text-align:left;">
            <th style="padding:6px 10px;">Worker</th><th style="padding:6px 10px;">Week of</th><th style="padding:6px 10px;text-align:right;">Hours</th><th style="padding:6px 10px;">State</th></tr>
          {rows}
        </table>
        <p style="font-size:12px;color:#64748b;">One reminder a day is sent until each week is submitted.</p>
        """,
        app_url=open_link, button_text="Open the timesheet",
    )
    return subject, body_text, body_html


def render_event(
    event: str,
    payload: dict[str, Any],
    app_url: str = "",
) -> tuple[str, str, str]:
    """
    Renders (subject, body_text, body_html) for a given event and payload.
    """
    now_str = local_stamp()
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

        is_time_off = payload.get("kind") == "time_off"
        subject = ((f"[Chicago BiFold] Time off request edited: {worker}" if payload.get("edited_from") else f"[Chicago BiFold] Time off request: {worker}")
                   if is_time_off else f"[Chicago BiFold] Timesheet Change Request: {worker}")

        diff_html = _format_diff_table_html(changes, current, action, week_start=week)
        diff_text = _format_diff_table_text(changes, current, action)

        token = ""
        approve_url = ""
        decline_url = ""
        console_url = f"{base_url}dashboard#notifications"
        if req_id is not None:
            try:
                from mailer.action_token import generate_action_token
                if is_time_off:     # the request lives in Access; its links have their own page and token purpose
                    token = generate_action_token(int(req_id), purpose="time-off")
                    page = "notifications/time-off"
                else:
                    token = generate_action_token(int(req_id))
                    page = "notifications/decide"
                approve_url = f"{base_url}{page}?id={req_id}&action=approve&token={token}"
                decline_url = f"{base_url}{page}?id={req_id}&action=decline&token={token}"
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

        # Time-off requests also show what the worker has left, and flag anything the handbook would query.
        extra_text = ""
        extra_html = ""
        if is_time_off:
            item = payload.get("time_off_item", "")
            hours = payload.get("requested_hours")
            pto_left = payload.get("pto_remaining")
            sick_left = payload.get("sick_remaining")
            warnings = [str(w) for w in (payload.get("warnings") or [])]
            edited = payload.get("edited_from") or None
            if edited:
                was = str(edited.get("was") or "waiting")
                how = {"pending": "It replaces request #%s, which was still waiting; that email link no longer works. Use this one.",
                       "approved": "It replaces request #%s, which was already APPROVED. That approval has been revoked and its hours are off the timesheet until this new request is approved.",
                       "declined": "It replaces request #%s, which was DECLINED. This one needs a new decision."}.get(was, "It replaces request #%s.") % edited.get("request_id")
                warnings.insert(0, "The worker edited this request. " + how)
            elif payload.get("replaces"):
                warnings.insert(0, f"The worker corrected this request: it replaces request #{payload['replaces']}, whose email link no longer works. Use this one.")
            lines = [f"Type: {item}", f"Hours requested: {_hm(hours)} h" if hours is not None else ""]
            if pto_left is not None:
                lines.append(f"PTO available now: {_hm(pto_left)} h")
            if sick_left is not None:
                lines.append(f"Sick leave left: {_hm(sick_left)} h")
            extra_text = "\n".join(x for x in lines if x) + "\n" + "".join(f"WARNING: {w}\n" for w in warnings) + "\n"
            rows = "".join(
                f'<tr><td style="padding:3px 14px 3px 0;color:#64748b;">{html.escape(k)}</td><td><strong>{html.escape(v)}</strong></td></tr>'
                for k, v in (
                    ("Type", str(item)),
                    ("Hours requested", f"{_hm(hours)} h" if hours is not None else ""),
                    ("PTO available now", f"{_hm(pto_left)} h" if pto_left is not None else ""),
                    ("Sick leave left", f"{_hm(sick_left)} h" if sick_left is not None else ""),
                ) if v
            )
            warn_html = "".join(
                f'<div style="background:#fef3c7;border:1px solid #fcd34d;color:#92400e;padding:8px 12px;border-radius:6px;margin:8px 0;font-size:13px;">{html.escape(w)}</div>'
                for w in warnings
            )
            before_html = ""
            if payload.get("edited_from"):
                ef = payload["edited_from"]
                was_days = "".join(f'<li>{html.escape(str(d.get("date")))}: {_hm(d.get("hours"))} h</li>' for d in (ef.get("days") or []))
                before_html = (f'<div style="background:#f1f5f9;border-left:3px solid #64748b;padding:8px 12px;margin:10px 0;font-size:13px;">'
                               f'<b>Changed from</b> request #{html.escape(str(ef.get("request_id")))} ({html.escape(str(ef.get("was") or ""))}, '
                               f'{html.escape(str(ef.get("type") or ""))}, {_hm(ef.get("hours"))} h):<ul style="margin:6px 0 0 18px;padding:0;">{was_days}</ul></div>')
                extra_text += "CHANGED FROM request #%s (%s, %s, %s h):\n%s\n\n" % (
                    ef.get("request_id"), ef.get("was"), ef.get("type"), _hm(ef.get("hours")),
                    "\n".join("  %s: %s h" % (d.get("date"), _hm(d.get("hours"))) for d in (ef.get("days") or [])))
            extra_html = f'<table style="font-size:13px;margin:10px 0;">{rows}</table>{before_html}{warn_html}'

        body_text = (
            ("Time Off Request Submitted\n\n" if is_time_off else "Timesheet Change Request Submitted\n\n") +
            extra_text +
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
            title=(f"Time off request: {html.escape(worker)}" if is_time_off
                   else f"Timesheet Change Request: {html.escape(worker)}"),
            body_content=f"""
            <p>{"Time off was requested by" if is_time_off else "A timesheet change request was submitted for"} <strong>{html.escape(worker)}</strong> (Week of {html.escape(week)}).</p>
            {extra_html}
            {job_info_html}
            <div style="background:#f8fafc; border-left:3px solid #0284c7; padding:10px 14px; margin:14px 0; border-radius:0 4px 4px 0;">
              <strong>Submitted by:</strong> {html.escape(requester)}<br>
              <strong>Reason from worker:</strong> {html.escape(str(reason))}
            </div>
            <h4 style="margin:16px 0 8px; font-size:13px; text-transform:uppercase; letter-spacing:0.04em; color:#475569;">Proposed Changes:</h4>
            {diff_html}
            <p style="margin-top:12px; font-size:12px; color:#64748b;">
              Submitted at {now_str}. {"Approving adds the time off to the worker's timesheet and PTO totals." if is_time_off else "Approving writes changes to the timesheet and re-queues the week for Access sync."}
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
        # The button opens this very quote on the dashboard's Quotes page (after sign-in if needed).
        quote_link = f"{base_url.rstrip('/')}/dashboard?quote={quote_plus(str(ref))}"

        body_text = (
            "A customer answered a quote follow-up.\n\n"
            f"Quote: {ref}\n"
            + (f"Project: {project}\n" if project else "")
            + (f"Customer: {cust_name}\n" if cust_name else "")
            + ("" if view_only else f"Email: {who}\n")
            + f"Answer: {answer}\n"
            + (f"Note: {note}\n" if note else "")
            + f"Time: {now_str}\n"
            + ("" if view_only else f"\nOpen this quote on the dashboard: {quote_link}")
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
            app_url="" if view_only else quote_link,
            show_button=not view_only,
            button_text="Open this quote",
        )

    elif event == "time_off_pending_reminder":
        items = payload.get("items") or []
        subject = f"[Chicago BiFold] {len(items)} time-off request{'s' if len(items) != 1 else ''} waiting for a decision"
        lines = []
        rows_html = ""
        for it in items:
            line = (f"{it.get('worker')}: {it.get('type')} {_hm(it.get('hours'))} h, {it.get('date')} "
                    f"(asked {it.get('waiting_days')} day(s) ago)")
            lines.append(line)
            buttons = ""
            if it.get("approve_url"):
                buttons = (f'<a href="{html.escape(it["approve_url"])}" style="color:#16a34a;font-weight:700;">Approve</a>'
                           f' &nbsp;|&nbsp; <a href="{html.escape(it["decline_url"])}" style="color:#dc2626;font-weight:700;">Decline</a>')
                lines.append(f"  Approve: {it['approve_url']}\n  Decline: {it['decline_url']}")
            rows_html += (
                f'<tr><td style="padding:6px 10px;"><b>{html.escape(str(it.get("worker")))}</b></td>'
                f'<td style="padding:6px 10px;">{html.escape(str(it.get("type")))}</td>'
                f'<td style="padding:6px 10px;">{html.escape(str(it.get("date")))}</td>'
                f'<td style="padding:6px 10px;text-align:right;">{_hm(it.get("hours"))} h</td>'
                f'<td style="padding:6px 10px;">{buttons}</td></tr>')
        body_text = ("These time-off requests have been waiting for a decision for a day or more:\n\n"
                     + "\n".join(lines) + f"\n\nOr open the Hub: {base_url}dashboard#notifications")
        body_html = wrap_html_email(
            title="Time-off requests waiting for a decision",
            body_content=f"""
            <p>These requests have been waiting for a day or more. The worker is still waiting to hear.</p>
            <table style="width:100%;border-collapse:collapse;font-size:13px;margin:12px 0;">
              <tr style="background:#f1f5f9;color:#475569;font-size:11px;text-transform:uppercase;text-align:left;">
                <th style="padding:6px 10px;">Worker</th><th style="padding:6px 10px;">Type</th><th style="padding:6px 10px;">Date</th>
                <th style="padding:6px 10px;text-align:right;">Hours</th><th style="padding:6px 10px;">Decide</th></tr>
              {rows_html}
            </table>
            <p style="font-size:12px;color:#64748b;">One reminder a day is sent until each request is decided.</p>
            """,
            app_url=f"{base_url.rstrip('/')}/dashboard#notifications", button_text="Open the requests",
        )

    elif event == "time_off_revoked":
        worker = str(payload.get("worker", "A worker"))
        kind = str(payload.get("type", "time off"))
        days = payload.get("days") or []
        total = _hm(payload.get("hours"))
        reason = str(payload.get("reason") or "")
        approver = str(payload.get("approved_by") or "")
        approved_on = str(payload.get("approved_on") or "")
        left = payload.get("pto_remaining")
        was = str(payload.get("was") or "approved")
        what = {"approved": "approved time off", "pending": "a time-off request that was still waiting",
                "declined": "a declined time-off request"}.get(was, "time off")
        tail = ("The hours are back in their balance and have been taken off their timesheet. Nothing needs approving."
                if was == "approved" else "It was not on their timesheet, so nothing else changes. Nothing needs approving.")
        subject = f"[Chicago BiFold] Time off revoked: {worker}, {kind} {total} h"
        day_lines = "\n".join(f"  {d.get('date')}: {_hm(d.get('hours'))} h" for d in days)
        body_text = (f"{worker} has revoked {what} ({kind}, {total} h).\n\n{day_lines}\n\n"
                     + (f"Reason: {reason}\n" if reason else "")
                     + (f"It was approved by {approver}" + (f" on {approved_on}" if approved_on else "") + ".\n" if approver and was == "approved" else "")
                     + tail + "\n"
                     + (f"PTO available now: {_hm(left)} h\n" if left is not None else "")
                     + f"\nOpen the Hub: {base_url.rstrip('/')}/dashboard")
        rows_html = "".join(
            f'<tr><td style="padding:6px 10px;">{html.escape(str(d.get("date")))}</td>'
            f'<td style="padding:6px 10px;text-align:right;font-weight:700;">{_hm(d.get("hours"))} h</td></tr>' for d in days)
        body_html = wrap_html_email(
            title=f"Time off revoked: {html.escape(worker)}",
            body_content=f"""
            <p><b>{html.escape(worker)}</b> has <b style="color:#b45309;">revoked</b> {html.escape(what)}
               (<b>{html.escape(kind)}</b>, {total} h). Nothing needs approving.</p>
            <table style="width:100%;border-collapse:collapse;font-size:13px;margin:12px 0;border:1px solid #e2e8f0;">
              <tr style="background:#f1f5f9;color:#475569;font-size:11px;text-transform:uppercase;text-align:left;">
                <th style="padding:6px 10px;">Day</th><th style="padding:6px 10px;text-align:right;">Hours given back</th></tr>
              {rows_html}
            </table>
            {f'<p style="background:#fff7ed;border-left:3px solid #b45309;padding:8px 12px;">Reason: {html.escape(reason)}</p>' if reason else ''}
            <p style="font-size:13px;color:#475569;">{('It was approved by ' + html.escape(approver) + (' on ' + html.escape(approved_on) if approved_on else '') + '. ') if approver and was == 'approved' else ''}
               {html.escape(tail)}
               {('PTO available now: <b>' + _hm(left) + ' h</b>.') if left is not None else ''}</p>
            """,
            app_url=f"{base_url.rstrip('/')}/dashboard", button_text="Open the Hub",
        )

    elif event == "time_off_changed":
        worker = str(payload.get("worker", "A worker"))
        by = str(payload.get("by") or "A manager")
        what = str(payload.get("what") or "edited")
        was = str(payload.get("was") or "approved")
        kind = str(payload.get("type", "time off"))
        days = payload.get("days") or []
        total = _hm(payload.get("hours"))
        reason = str(payload.get("reason") or "")
        left = payload.get("pto_remaining")
        before = payload.get("before") or {}
        verb = "revoked" if what == "revoked" else "changed"
        subject = f"[Chicago BiFold] Time off {verb} by {by}: {worker}, {kind}"
        state = {"approved": "approved", "pending": "still waiting for a decision", "declined": "declined"}.get(was, was)
        day_lines = "\n".join(f"  {d.get('date')}: {_hm(d.get('hours'))} h" for d in days)
        before_text = ""
        if what != "revoked" and before:
            before_text = (f"Before: {before.get('type', '')}, {_hm(before.get('hours'))} h\n"
                           + "\n".join(f"  {d.get('date')}: {_hm(d.get('hours'))} h" for d in (before.get("days") or [])) + "\n\n")
        effect = ("Their request was revoked: the days are given back" + (", the hours are off their timesheet and back in their balance." if was == "approved" else "; nothing was on their timesheet.")
                  if what == "revoked" else
                  "The decision is unchanged: it is still " + state + (" and the hours on their timesheet were moved to match." if was == "approved" else "."))
        body_text = (f"{by} {verb} {worker}'s time-off request ({kind}, {total} h, {state}).\n\n"
                     + before_text + (f"{'Revoked' if what == 'revoked' else 'Now'}:\n{day_lines}\n\n")
                     + (f"Reason: {reason}\n" if reason else "") + effect + "\n"
                     + (f"PTO available now: {_hm(left)} h\n" if left is not None else "")
                     + f"\nOpen the Hub: {base_url.rstrip('/')}/timesheet")
        rows_html = "".join(
            f'<tr><td style="padding:6px 10px;">{html.escape(str(d.get("date")))}</td>'
            f'<td style="padding:6px 10px;text-align:right;font-weight:700;">{_hm(d.get("hours"))} h</td></tr>' for d in days)
        before_html = ""
        if what != "revoked" and before:
            before_rows = "".join(f'<li>{html.escape(str(d.get("date")))}: {_hm(d.get("hours"))} h</li>' for d in (before.get("days") or []))
            before_html = (f'<div style="background:#f1f5f9;border-left:3px solid #64748b;padding:8px 12px;margin:10px 0;font-size:13px;">'
                           f'<b>Before</b> ({html.escape(str(before.get("type", "")))}, {_hm(before.get("hours"))} h):'
                           f'<ul style="margin:6px 0 0 18px;padding:0;">{before_rows}</ul></div>')
        body_html = wrap_html_email(
            title=f"Time off {verb}: {html.escape(worker)}",
            body_content=f"""
            <p><b>{html.escape(by)}</b> has <b style="color:#b45309;">{verb}</b> {html.escape(worker)}'s time-off request
               (<b>{html.escape(kind)}</b>, {total} h, {html.escape(state)}).</p>
            {before_html}
            <table style="width:100%;border-collapse:collapse;font-size:13px;margin:12px 0;border:1px solid #e2e8f0;">
              <tr style="background:#f1f5f9;color:#475569;font-size:11px;text-transform:uppercase;text-align:left;">
                <th style="padding:6px 10px;">Day</th><th style="padding:6px 10px;text-align:right;">{'Hours given back' if what == 'revoked' else 'Hours now'}</th></tr>
              {rows_html}
            </table>
            {f'<p style="background:#fff7ed;border-left:3px solid #b45309;padding:8px 12px;">Reason: {html.escape(reason)}</p>' if reason else ''}
            <p style="font-size:13px;color:#475569;">{html.escape(effect)}
               {('PTO available now: <b>' + _hm(left) + ' h</b>.') if left is not None else ''}</p>
            """,
            app_url=f"{base_url.rstrip('/')}/timesheet", button_text="Open the timesheet",
        )

    elif event in ("timesheet_week_submitted", "timesheet_week_decided", "timesheet_missing_submission"):
        subject, body_text, body_html = _render_timesheet_week(event, payload, base_url, app_url)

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
