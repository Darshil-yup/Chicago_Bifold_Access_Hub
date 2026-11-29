"""
Follow-up reminder scheduler loop and dispatch engine for Chicago BiFold Access Hub.
Periodically checks active reminder series, evaluates stop rules against the Access mirror,
verifies business hours sending windows in America/Chicago, enforces exactly-once per due date,
and enqueues rendered emails to the outbox.
"""
from __future__ import annotations

import datetime
import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional

import config
from mailer import email_store, reminder_store, sender
from mailer.notify import active_dev_redirect, is_email_globally_enabled
from mailer.timezone import is_within_business_window
from mirror.store import mirror_store

logger = logging.getLogger("hub.mailer.scheduler")

_scheduler_stop_event = threading.Event()



def greeting_name(inq: dict, fallback: str = "") -> str:
    """Who the email greets: the contact person's first name, else the customer's name as saved."""
    extra = {}
    try:
        extra = json.loads(inq.get("extra_json") or "{}")
    except (TypeError, ValueError):
        pass
    first = (inq.get("contact_first_name") or extra.get("contact_first_name") or "").strip()
    return first or (inq.get("customer_name") or "").strip() or fallback or "Valued Customer"


def _compose_body(body_text_raw, body_html_raw, context, inquiry_id, subject):
    """Fill the template tokens and wrap the result in the branded layout with answer buttons."""
    from mailer import followup_email

    text = reminder_store.render_template_tokens(body_text_raw or "", context)
    custom_html = (
        reminder_store.render_template_tokens(body_html_raw, context) if body_html_raw else None
    )
    return followup_email.build(
        text, context, base_url=followup_email.followup_base_url(), inquiry_id=inquiry_id,
        subject=subject, custom_html=custom_html,
    )

_held_logged: Optional[str] = None


def is_sending_window_open(db_path: Optional[str] = None, test_dt: Optional[datetime.datetime] = None) -> bool:
    """
    Checks if the sending window is open based on reminder_settings and client timezone (Chicago).
    """
    if not reminder_store.is_master_enabled(db_path=db_path):
        return False

    start_str = reminder_store.get_reminder_setting("window_start_hour", default="8", db_path=db_path)
    end_str = reminder_store.get_reminder_setting("window_end_hour", default="17", db_path=db_path)
    days_str = reminder_store.get_reminder_setting("window_days", default="0,1,2,3,4", db_path=db_path)

    start_hour = int(start_str) if start_str and start_str.isdigit() else 8
    end_hour = int(end_str) if end_str and end_str.isdigit() else 17

    try:
        allowed_days = [int(d.strip()) for d in days_str.split(",") if d.strip().isdigit()]
    except Exception:
        allowed_days = [0, 1, 2, 3, 4]

    return is_within_business_window(
        dt=test_dt,
        start_hour=start_hour,
        end_hour=end_hour,
        allowed_days=allowed_days,
    )


def dispatch_due_reminders(
    db_path: Optional[str] = None,
    force: bool = False,
    now_dt: Optional[datetime.datetime] = None,
) -> dict[str, Any]:
    """
    Checks and dispatches due reminder series.
    force=True bypasses the business hours sending window check (e.g. for testing).
    Enforces exactly-once per due date and auto-stops series when inquiry status leaves 'Quote Submitted'.
    """
    if not reminder_store.is_master_enabled(db_path=db_path):
        return {"checked": 0, "dispatched": 0, "stopped": 0, "skipped": 0, "reason": "Master switch disabled"}

    # Email switched off on the Email tab: leave every schedule exactly as it is, so nothing is
    # counted as sent, and nothing piles up in the outbox to burst out when email comes back.
    if not is_email_globally_enabled(db_path=db_path):
        return {"checked": 0, "dispatched": 0, "stopped": 0, "skipped": 0, "reason": "Email sending is switched off"}

    if not force and not is_sending_window_open(db_path=db_path, test_dt=now_dt):
        return {"checked": 0, "dispatched": 0, "stopped": 0, "skipped": 0, "reason": "Outside business hours sending window"}

    # Buttons the hosted page would refuse: hold every schedule as it is until the key is in hub.env.
    from mailer import followup_email
    problem = followup_email.link_setup_problem()
    global _held_logged
    if problem:
        if _held_logged != problem:                  # the loop ticks every minute: say it once, not forever
            logger.warning("follow-up emails held: %s", problem)
            _held_logged = problem
        return {"checked": 0, "dispatched": 0, "stopped": 0, "skipped": 0, "reason": problem}
    _held_logged = None

    conn = reminder_store.get_connection(db_path)
    dispatched = 0
    stopped = 0
    skipped = 0

    now = now_dt or datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is not None:
        now = now.astimezone(datetime.timezone.utc)
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")

    try:
        # Fetch active series whose next_due has arrived
        rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT * FROM followup_series
                WHERE status = 'active'
                  AND next_due IS NOT NULL
                  AND next_due <= ?
                ORDER BY next_due ASC
                LIMIT 50
                """,
                (now_str,),
            ).fetchall()
        ]
    finally:
        conn.close()

    if not rows:
        return {"checked": 0, "dispatched": 0, "stopped": 0, "skipped": 0, "reason": "No due items"}

    m_store = mirror_store()
    default_profile = reminder_store.get_default_sender_profile(db_path=db_path)
    default_tmpl = reminder_store.get_default_template("quote_followup", db_path=db_path)
    default_cc = reminder_store.get_reminder_setting("default_cc", default="", db_path=db_path)

    for series in rows:
        series_id = series["id"]
        inquiry_id = series["inquiry_id"]
        inquiry_num = series["inquiry_number"]
        recipient_email = series["recipient_email"]

        # 1. Check Mirror data and stop rules
        mirror_inq = m_store.get_inquiry(str(inquiry_num) or str(inquiry_id))
        if not mirror_inq:
            # The local copy of Access may be empty or being rebuilt. That is not a reason to end
            # a customer's follow-ups: wait, say why, and try again on the next tick.
            reminder_store.set_series_note(
                series_id, "Waiting: this inquiry is not in the local copy of Access yet", db_path=db_path
            )
            skipped += 1
            continue

        # Requirement B6: Stop rule when status leaves 'Quote Submitted' (ID 5)
        inq_status_id = mirror_inq.get("status_id") if mirror_inq.get("status_id") is not None else mirror_inq.get("inquiry_status")
        try:
            status_int = int(inq_status_id) if inq_status_id is not None else 0
        except (ValueError, TypeError):
            status_int = 0

        if status_int != 5:
            status_name = mirror_inq.get("status_name") or f"Status {inq_status_id}"
            stop_reason = f"Status changed to {status_name}"
            reminder_store.stop_followup_series(
                str(inquiry_id), reason=stop_reason, db_path=db_path
            )
            reminder_store.record_reminder_log(
                series_id, inquiry_id, inquiry_num, recipient_email,
                series.get("sender_profile_id"), None, series.get("next_due"),
                status="stopped", notes=stop_reason, db_path=db_path,
            )
            stopped += 1
            logger.info("Stopped series #%d for %s: %s", series_id, inquiry_num, stop_reason)
            continue

        # 2. Check Do Not Contact list (Requirement B13)
        if reminder_store.is_do_not_contact(recipient_email, series.get("customer_id"), db_path=db_path):
            reminder_store.stop_followup_series(
                str(inquiry_id), reason="Customer flagged on Do Not Contact list", db_path=db_path
            )
            reminder_store.record_reminder_log(
                series_id, inquiry_id, inquiry_num, recipient_email,
                series.get("sender_profile_id"), None, series.get("next_due"),
                status="stopped", notes="Recipient on Do Not Contact list", db_path=db_path,
            )
            stopped += 1
            continue

        # 3. Check Max Count limit (Requirement B7)
        max_count = int(series.get("max_count") or 0)
        sent_count = int(series.get("sent_count") or 0)
        if max_count > 0 and sent_count >= max_count:
            comp_reason = f"Completed all {max_count} scheduled reminders"
            with reminder_store.get_connection(db_path) as c_up:
                c_up.execute(
                    """
                    UPDATE followup_series SET
                        status = 'completed', stop_reason = ?, next_due = NULL, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (comp_reason, series_id),
                )
            reminder_store.record_reminder_log(
                series_id, inquiry_id, inquiry_num, recipient_email,
                series.get("sender_profile_id"), None, series.get("next_due"),
                status="stopped", notes=comp_reason, db_path=db_path,
            )
            stopped += 1
            continue

        # 4. Resolve sender profile and message template
        if series.get("sender_profile_id"):
            profile = reminder_store.get_sender_profile(series["sender_profile_id"], db_path=db_path)
            if not profile or not profile.get("enabled"):
                # Never send as a different mailbox than the admin chose. Pause and say why.
                reason = "Sender mailbox is disabled or missing. Choose another mailbox, then resume."
                reminder_store.pause_followup_series(inquiry_num, reason=reason, db_path=db_path)
                reminder_store.record_reminder_log(
                    series_id, inquiry_id, inquiry_num, recipient_email,
                    series.get("sender_profile_id"), None, series.get("next_due"),
                    status="stopped", notes=reason, db_path=db_path,
                )
                skipped += 1
                continue
        else:
            profile = default_profile

        tmpl = None
        if series.get("template_id"):
            tmpl = reminder_store.get_template(series["template_id"], db_path=db_path)
        if not tmpl:
            tmpl = default_tmpl

        # 5. Build template context tokens (Requirement B5)
        context = {
            "customer_name": greeting_name(mirror_inq, series.get("customer_name") or ""),
            "contact_person": mirror_inq.get("customer_name") or series.get("customer_name") or "",
            "customer_company": mirror_inq.get("customer_company") or "",
            "inquiry_number": inquiry_num,
            "project_name": mirror_inq.get("job_site_name") or mirror_inq.get("project_info") or "your project",
            "project_info": mirror_inq.get("project_info") or "",
            "quote_date": mirror_inq.get("inquiry_date") or "",
            "sender_name": profile.get("display_name", "Chicago BiFold") if profile else "Chicago BiFold",
            "sender_email": profile.get("from_address", "") if profile else "",
            "recorded_by": mirror_inq.get("recorded_by") or "",
        }

        subj_raw = tmpl.get("subject") if tmpl else "Follow-up: Quote #{inquiry_number} – {project_name}"
        body_text_raw = tmpl.get("body_text") if tmpl else ""
        body_html_raw = tmpl.get("body_html") if tmpl else None

        rendered_subject = reminder_store.render_template_tokens(subj_raw, context)
        rendered_body_text, rendered_body_html = _compose_body(
            body_text_raw, body_html_raw, context, series["inquiry_id"], rendered_subject
        )

        # Test mode override (Requirement F4)
        dev_redirect = active_dev_redirect(db_path=db_path)
        # Several addresses may be stored (comma separated); any one on the Do Not Contact list is left out.
        sendable = reminder_store.allowed_recipients(recipient_email, series.get("customer_id"), db_path=db_path)
        if not sendable and not dev_redirect:
            reason = "No valid recipient address is left to email"
            reminder_store.stop_followup_series(str(inquiry_id), reason=reason, db_path=db_path)
            reminder_store.record_reminder_log(
                series_id, inquiry_id, inquiry_num, recipient_email, series.get("sender_profile_id"), None, series.get("next_due"),
                status="stopped", notes=reason, db_path=db_path,
            )
            stopped += 1
            continue
        target_to = dev_redirect if dev_redirect else ", ".join(sendable)

        profile_id = profile["id"] if profile else None
        from_addr = profile.get("from_address") if profile else None
        reply_to = profile.get("reply_to") if profile else None

        # Dedupe key: exactly once per due date (Requirement N3 & B10)
        dedupe_key = f"reminder_{series_id}_{series.get('next_due')}"

        # 6. Atomic Enqueue and Schedule Advance
        enqueue_res = email_store.enqueue_email(
            event="quote_followup",
            to_recipients=target_to,
            subject=rendered_subject,
            body_text=rendered_body_text,
            body_html=rendered_body_html,
            dedupe_key=dedupe_key,
            dedupe_window_seconds=86400 * 30,  # 30-day deduplication window
            sender_profile_id=profile_id,
            from_address=from_addr,
            reply_to=reply_to,
            cc_recipients=default_cc,
            db_path=db_path,
        )

        outbox_id = enqueue_res.get("id")

        new_sent_count = sent_count + 1
        if max_count > 0 and new_sent_count >= max_count:
            next_status = "completed"
            stop_rsn = f"Completed all {max_count} scheduled reminders"
            next_due_str = None
        else:
            next_status = "active"
            stop_rsn = None
            try:
                cur_due_dt = datetime.datetime.fromisoformat(series["next_due"])
            except Exception:
                cur_due_dt = now
            if now.tzinfo is None:
                now = now.replace(tzinfo=datetime.timezone.utc)
            next_due_dt = reminder_store.next_due_after(cur_due_dt, series.get("frequency", "weekly"), now)
            next_due_str = next_due_dt.strftime("%Y-%m-%d %H:%M:%S")

        with reminder_store.get_connection(db_path) as update_conn:
            update_conn.execute(
                """
                UPDATE followup_series SET
                    sent_count = ?, last_sent_at = ?, next_due = ?,
                    status = ?, stop_reason = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (new_sent_count, now_str, next_due_str, next_status, stop_rsn, series_id),
            )

        # Record in reminder_log
        reminder_store.record_reminder_log(
            series_id=series_id,
            inquiry_id=inquiry_id,
            inquiry_number=inquiry_num,
            recipient_email=recipient_email,
            sender_profile_id=profile_id,
            outbox_id=outbox_id,
            due_at=series.get("next_due"),
            status="queued" if enqueue_res.get("enqueued") else "skipped",
            notes="Enqueued to outbox" if enqueue_res.get("enqueued") else "Duplicate deduplication hit",
            db_path=db_path,
        )

        dispatched += 1
        logger.info(
            "Dispatched reminder for inquiry %s (#%d) to %s (outbox_id=%s)",
            inquiry_num, series_id, target_to, outbox_id,
        )

    return {
        "checked": len(rows),
        "dispatched": dispatched,
        "stopped": stopped,
        "skipped": skipped,
        "reason": "OK",
    }


def send_now_reminder(inquiry_ref: str, db_path: Optional[str] = None) -> dict[str, Any]:
    """
    Immediately sends one quote follow-up for an inquiry (Requirement B8).

    It is a one-off: it never creates a schedule, and never revives a paused, stopped or
    completed one. Only an ACTIVE series counts it and moves its next due date. Bypasses the
    sending window, but not the stop rules, the do-not-contact list or the email on/off switch.
    """
    if not is_email_globally_enabled(db_path=db_path):
        raise ValueError("Email alerts are switched off. Turn them on in the Email tab first.")

    from mailer import followup_email
    problem = followup_email.link_setup_problem()
    if problem:
        raise ValueError(problem)

    m_store = mirror_store()
    inq = m_store.get_inquiry(inquiry_ref)
    if not inq:
        raise ValueError(f"Inquiry '{inquiry_ref}' not found in local mirror.")

    inq_status_id = inq.get("status_id") if inq.get("status_id") is not None else inq.get("inquiry_status")
    try:
        status_int = int(inq_status_id) if inq_status_id is not None else 0
    except (ValueError, TypeError):
        status_int = 0

    if status_int != 5:
        raise ValueError(
            f"Reminders can only be sent for 'Quote Submitted' status. Current status: {inq.get('status_name')}"
        )

    recipient_email = inq.get("customer_email")
    if not recipient_email:
        raise ValueError("Customer does not have an email address.")

    if reminder_store.is_do_not_contact(recipient_email, inq.get("customer_id"), db_path=db_path):
        raise ValueError(f"Recipient {recipient_email} is on the Do Not Contact list.")

    series = reminder_store.get_followup_series_by_ref(inquiry_ref, db_path=db_path)
    tracked = series if series and series.get("status") == "active" else None
    now = datetime.datetime.now(datetime.timezone.utc)
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    inquiry_id = inq["inquiry_id"]
    inquiry_num = inq["inquiry_number"]

    chosen_profile_id = series.get("sender_profile_id") if series else None
    if chosen_profile_id:
        profile = reminder_store.get_sender_profile(chosen_profile_id, db_path=db_path)
        if not profile or not profile.get("enabled"):
            raise ValueError(
                "The mailbox chosen for this inquiry is disabled or missing. Choose another mailbox first."
            )
    else:
        profile = reminder_store.get_default_sender_profile(db_path=db_path)

    tmpl = None
    if series and series.get("template_id"):
        tmpl = reminder_store.get_template(series["template_id"], db_path=db_path)
    if not tmpl:
        tmpl = reminder_store.get_default_template("quote_followup", db_path=db_path)

    default_cc = reminder_store.get_reminder_setting("default_cc", default="", db_path=db_path)

    context = {
        "customer_name": greeting_name(inq),
        "contact_person": inq.get("customer_name") or "",
        "customer_company": inq.get("customer_company") or "",
        "inquiry_number": inquiry_num,
        "project_name": inq.get("job_site_name") or inq.get("project_info") or "your project",
        "project_info": inq.get("project_info") or "",
        "quote_date": inq.get("inquiry_date") or "",
        "sender_name": profile.get("display_name", "Chicago BiFold") if profile else "Chicago BiFold",
        "sender_email": profile.get("from_address", "") if profile else "",
        "recorded_by": inq.get("recorded_by") or "",
    }

    rendered_subject = reminder_store.render_template_tokens(
        tmpl.get("subject", "Follow-up: Quote #{inquiry_number}"), context
    )
    rendered_body_text, rendered_body_html = _compose_body(
        tmpl.get("body_text", ""), tmpl.get("body_html") if tmpl else None,
        context, inquiry_id, rendered_subject,
    )

    dev_redirect = active_dev_redirect(db_path=db_path)
    sendable_now = reminder_store.allowed_recipients(recipient_email, inq.get("customer_id"), db_path=db_path)
    if not sendable_now and not dev_redirect:
        raise ValueError("The customer has no valid email address to send to.")
    target_to = dev_redirect if dev_redirect else ", ".join(sendable_now)

    profile_id = profile["id"] if profile else None
    from_addr = profile.get("from_address") if profile else None
    reply_to = profile.get("reply_to") if profile else None

    dedupe_key = f"reminder_now_{inquiry_id}_{int(now.timestamp())}"
    enqueue_res = email_store.enqueue_email(
        event="quote_followup",
        to_recipients=target_to,
        subject=rendered_subject,
        body_text=rendered_body_text,
        body_html=rendered_body_html,
        dedupe_key=dedupe_key,
        sender_profile_id=profile_id,
        from_address=from_addr,
        reply_to=reply_to,
        cc_recipients=default_cc,
        db_path=db_path,
    )
    outbox_id = enqueue_res.get("id")

    sent_count = None
    next_due_str = None
    if tracked:
        sent_count = int(tracked.get("sent_count") or 0) + 1
        max_count = int(tracked.get("max_count") or 0)
        if max_count > 0 and sent_count >= max_count:
            next_status = "completed"
            stop_rsn = f"Completed all {max_count} scheduled reminders"
        else:
            next_status = "active"
            stop_rsn = None
            next_due_dt = reminder_store.calculate_next_due(now, tracked.get("frequency", "weekly"))
            next_due_str = next_due_dt.strftime("%Y-%m-%d %H:%M:%S")

        conn = reminder_store.get_connection(db_path)
        try:
            with conn:
                conn.execute(
                    """
                    UPDATE followup_series SET
                        sent_count = ?, last_sent_at = ?, next_due = ?,
                        status = ?, stop_reason = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (sent_count, now_str, next_due_str, next_status, stop_rsn, tracked["id"]),
                )
        finally:
            conn.close()

    reminder_store.record_reminder_log(
        series_id=series["id"] if series else None,
        inquiry_id=inquiry_id,
        inquiry_number=inquiry_num,
        recipient_email=recipient_email,
        sender_profile_id=profile_id,
        outbox_id=outbox_id,
        due_at=now_str,
        status="queued",
        notes="Sent once via Send Now" + ("" if tracked else " (no schedule changed)"),
        db_path=db_path,
    )

    # Immediately attempt delivery from outbox
    delivery_res = sender.send_pending_emails(limit=5, db_path=db_path)

    return {
        "success": True,
        "one_off": tracked is None,
        "outbox_id": outbox_id,
        "sent_count": sent_count,
        "next_due": next_due_str,
        "delivery": delivery_res,
    }


def stop_reminder_scheduler() -> None:
    """Signals the scheduler thread to stop."""
    _scheduler_stop_event.set()


def remind_pending_time_off(now: Optional[datetime.datetime] = None) -> int:
    """
    One email a day listing time-off requests that have waited more than a day for a decision, with
    Approve / Decline links. Returns how many requests were listed (0 = nothing sent). Fail-soft.
    """
    import timeoff_requests
    from Timesheet import db as tdb
    from mailer.action_token import generate_action_token
    from mailer.notify import email_base_url, notify
    now = now or datetime.datetime.now()
    conn = tdb.get_connection()
    try:
        pending = timeoff_requests.waiting(conn)       # from the Access time-off log (Status = Pending)
    finally:
        conn.close()
    base = email_base_url().rstrip("/")
    items = []
    for g in pending:
        try:
            created = datetime.datetime.fromisoformat(str(g["created_at"])[:19])
        except ValueError:
            continue
        waited = now - created
        if waited < datetime.timedelta(hours=24):
            continue
        item = {"worker": g["employee"], "type": g["item"], "hours": g["total"], "date": g["first_day"],
                "waiting_days": max(1, waited.days)}
        if base:
            tok = generate_action_token(int(g["request_id"]), purpose="time-off")
            item["approve_url"] = f"{base}/notifications/time-off?id={g['request_id']}&action=approve&token={tok}"
            item["decline_url"] = f"{base}/notifications/time-off?id={g['request_id']}&action=decline&token={tok}"
        items.append(item)
    if not items:
        return 0
    sent = notify("time_off_pending_reminder", {"items": items},
                  dedupe_key=f"time_off_pending:{now.date().isoformat()}", dedupe_window_seconds=86400)
    return len(items) if sent else 0


def reminder_scheduler_loop() -> None:
    """
    Background worker loop started in FastAPI lifespan.
    Ticks every 60 seconds to check and dispatch due quote reminders.
    """
    interval = 60
    logger.info("Reminder scheduler loop started (interval: %ds)", interval)

    while not _scheduler_stop_event.is_set():
        try:
            res = dispatch_due_reminders()
            if res.get("dispatched", 0) > 0 or res.get("stopped", 0) > 0:
                logger.info(
                    "Reminder scheduler tick: %d dispatched, %d stopped",
                    res.get("dispatched"),
                    res.get("stopped"),
                )
        except BaseException as e:
            if isinstance(e, KeyboardInterrupt):
                break
            logger.warning("reminder_scheduler_loop caught error (%s): %s", type(e).__name__, e)

        try:
            remind_pending_time_off()      # once a day at most (deduplicated), never blocks the quote reminders
        except Exception as e:  # noqa: BLE001
            logger.warning("time-off reminder failed (%s): %s", type(e).__name__, e)

        try:
            remind_missing_timesheets()    # the owner hears once a day who has not submitted their week
        except Exception as e:  # noqa: BLE001
            logger.warning("missing-timesheet reminder failed (%s): %s", type(e).__name__, e)

        _scheduler_stop_event.wait(timeout=interval)

    logger.info("Reminder scheduler loop stopped")


# Sent reminders change the schedule (count, next due): write that to Access straight away (followup_access.py).
dispatch_due_reminders = reminder_store.flushing(dispatch_due_reminders)
send_now_reminder = reminder_store.flushing(send_now_reminder)


def remind_missing_timesheets(now: Optional[datetime.datetime] = None) -> int:
    """
    Tell the owner which workers have hours on a week but have not submitted it. A week counts as late from
    Saturday noon (Chicago) - the day after submissions open on Friday. The last two weeks are checked, and one
    email goes out a day until each is submitted. Returns how many workers were listed (0 = nothing sent). Fail-soft.
    """
    from datetime import date, timedelta
    from Timesheet import db as tdb, weekstatus, weeks
    from mailer.notify import notify
    now = now or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    local = reminder_store.get_chicago_now(now)
    this_week = weeks.week_start(local.date())
    items = []
    conn = tdb.get_connection()
    try:
        for week in (this_week, this_week - timedelta(days=7)):
            due = datetime.datetime.combine(week + timedelta(days=6), datetime.time(12, 0))      # Saturday noon
            if local.replace(tzinfo=None) < due:
                continue
            for r in weekstatus.missing(conn, week):
                items.append({"worker": r["employee"], "week_start": week.isoformat(), "total_hours": r["total_hours"], "status": r["status"]})
    finally:
        conn.close()
    if not items:
        return 0
    sent = notify("timesheet_missing_submission", {"items": items},
                  dedupe_key=f"ts_missing:{local.date().isoformat()}", dedupe_window_seconds=20 * 3600)
    return len(items) if sent else 0
