"""
Customer answers to a quote follow-up email.

Each follow-up email carries one signed link per answer ("Remind me in 1 week", "Project is on
hold", "Please do not follow up again", ...). The customer lands on a small page, optionally
gives a reason, and this module records the answer, applies its effect to the reminder
schedule and writes it back to the inquiry in Access (Customer_Response_A/B/Date, plus the
inquiry status for answers that settle the quote). The full history stays in the Hub's own
`quote_responses` table and is shown on the dashboard.
"""
from __future__ import annotations

import datetime
import logging
from typing import Any, Optional

from mailer import reminder_store
from mailer.action_token import generate_action_token, verify_action_token
from mailer.reminder_store import get_connection

logger = logging.getLogger("hub.mailer.responses")

TOKEN_PURPOSE = "quote-response"
TOKEN_HOURS = 24 * 120  # a customer may open an old email weeks later

# Reasons offered under "bought elsewhere" / "awarded to another contractor" (company template).
REASONS_SUPPLIER = ["Quality", "Cost", "Lead Time", "Product/Design", "Other"]
REASONS_CONTRACTOR = ["Quality", "Cost", "Lead Time", "Installation", "Other"]

# key -> (label, effect, reasons, ask_note)
#   effect: remind:<days> | stop | pause | dnc | keep
OPTIONS: dict[int, dict[str, Any]] = {
    1: {"label": "Remind me in 1 week", "effect": "remind:7"},
    2: {"label": "Remind me in 1 month", "effect": "remind:30"},
    3: {"label": "Remind me in 3 months", "effect": "remind:90"},
    4: {"label": "Project is on hold / cancelled", "effect": "stop", "note": True},
    5: {"label": "Product was purchased from another supplier", "effect": "stop",
        "reasons": REASONS_SUPPLIER, "note": True},
    6: {"label": "Project was awarded to another contractor", "effect": "stop",
        "reasons": REASONS_CONTRACTOR, "note": True},
    7: {"label": "Please do not follow up again", "effect": "dnc", "note": True},
    8: {"label": "Quote needs to be revised", "effect": "pause", "note": True},
    9: {"label": "Still evaluating options / decision pending", "effect": "keep"},
}

# Inquiry_Status ids in T_InquiryStatus that an answer moves a quote to.
DNC_OPTION = 7  # "Please do not follow up again"
STATUS_QUOTE_SUBMITTED = 5
STATUS_PROJECT_CANCELLED = 11
STATUS_PROJECT_LOST = 12
# option -> new status. Only applied while the quote is still "Quote Submitted", so a late
# answer can never drag an inquiry back from Deposit Received, Drawing Approved, etc.
# Agreed with the client: remind-later and revision requests leave the quote "Quote Submitted";
# on hold / cancelled and unsubscribe -> Project Cancelled; bought elsewhere -> Project Lost.
OPTION_STATUS = {
    4: STATUS_PROJECT_CANCELLED,
    5: STATUS_PROJECT_LOST,
    6: STATUS_PROJECT_LOST,
    7: STATUS_PROJECT_CANCELLED,
}

THANKS = {
    "remind": "Thank you. We will check in with you again then.",
    "stop": "Thank you for letting us know. We will not send further follow-ups for this quote.",
    "pause": "Thank you. Our team will review your request and send you a revised quote.",
    "dnc": "You have been unsubscribed. We will not send you any more follow-up emails.",
    "keep": "Thank you. No action is needed from you; we will follow up at a later time.",
}


def init_response_table(db_path: Optional[str] = None) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS quote_responses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    inquiry_id INTEGER NOT NULL,
                    inquiry_number TEXT NOT NULL DEFAULT '',
                    recipient_email TEXT NOT NULL DEFAULT '',
                    option_key INTEGER NOT NULL,
                    option_label TEXT NOT NULL,
                    reasons TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    effect TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_quote_responses_inquiry
                    ON quote_responses (inquiry_id, id);
                """
            )
    finally:
        conn.close()


def _link_secret() -> Optional[str]:
    """Dedicated link key when configured (what the Netlify page verifies); else the Hub default."""
    import config
    return config.FOLLOWUP_SECRET or None


def make_token(inquiry_id: int) -> str:
    return generate_action_token(int(inquiry_id), hours=TOKEN_HOURS, purpose=TOKEN_PURPOSE,
                                 secret=_link_secret())


def verify_token(token: str) -> Optional[int]:
    return verify_action_token(token, purpose=TOKEN_PURPOSE, secret=_link_secret())


def option_link(base_url: str, token: str, key: Optional[int] = None) -> str:
    url = f"{base_url.rstrip('/')}/notifications/quote/{token}"
    return f"{url}?o={key}" if key else url


def _clip(text: Any, n: int) -> str:
    return " ".join(str(text or "").split())[:n]


def _utc_str(dt: datetime.datetime) -> str:
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _names(inquiry_id: int, series: Optional[dict]) -> dict:
    """Customer and project names for the staff alert (same sources the follow-up email uses)."""
    inq: dict = {}
    try:
        from mirror.store import mirror_store
        inq = mirror_store().get_inquiry(str(inquiry_id)) or {}
    except Exception:  # noqa: BLE001 - names are a nicety, never block the alert
        pass
    return {
        "customer_name": inq.get("customer_name") or (series or {}).get("customer_name") or "",
        "project_name": inq.get("job_site_name") or inq.get("project_info") or "",
    }


def write_to_access(inquiry_id: int, option_key: int, label: str, detail: str,
                    when: datetime.datetime) -> bool:
    """Write the answer onto the inquiry row in Access. Fail-soft: never blocks the answer.

    Customer_Response_A = what they chose, _B = their reasons/note, _Date = when. The status
    moves only for answers that settle the quote (see OPTION_STATUS).
    """
    import config
    if not (config.ACCESS_DB_PATH and config.TS_WRITE_THROUGH):
        return False
    try:
        from access_bridge_test import get_connection
        local = reminder_store.get_chicago_now(when).replace(tzinfo=None, microsecond=0)
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "UPDATE T_Inquiry SET Customer_Response_A = ?, Customer_Response_B = ?, "
                "Customer_Response_Date = ? WHERE Inquiry_ID = ?",
                (_clip(label, 255), _clip(detail, 255), local, int(inquiry_id)),
            )
            new_status = OPTION_STATUS.get(int(option_key))
            if new_status:
                cur.execute(
                    "UPDATE T_Inquiry SET Inquiry_Status = ?, DateModified = ?, ModifiedBy = ? "
                    "WHERE Inquiry_ID = ? AND Inquiry_Status = ?",
                    (new_status, local, "Customer reply", int(inquiry_id), STATUS_QUOTE_SUBMITTED),
                )
            conn.commit()
            if int(option_key) == DNC_OPTION:
                # "Please do not follow up again": take the quote off the working list. Separate
                # statement, so a database without the Do_Not_Contact column still gets the answer.
                try:
                    cur.execute("UPDATE T_Inquiry SET Do_Not_Contact = 1 WHERE Inquiry_ID = ?", (int(inquiry_id),))
                    conn.commit()
                except Exception:  # noqa: BLE001
                    logger.warning("T_Inquiry has no Do_Not_Contact column; answer saved without the flag")
        finally:
            conn.close()
        return True
    except Exception:  # noqa: BLE001 - Access busy/unreachable must not lose the answer
        logger.exception("could not write customer answer to Access for inquiry %s", inquiry_id)
        return False


def list_responses(inquiry_id: int, limit: int = 20, db_path: Optional[str] = None) -> list[dict]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM quote_responses WHERE inquiry_id = ? ORDER BY id DESC LIMIT ?",
            (int(inquiry_id), limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def record_response(
    inquiry_id: int,
    option_key: int,
    reasons: Optional[list[str]] = None,
    note: str = "",
    *,
    inquiry_number: str = "",
    recipient_email: str = "",
    now: Optional[datetime.datetime] = None,
    db_path: Optional[str] = None,
) -> dict:
    """Store the answer and apply it to the schedule. Returns {"effect", "message"}."""
    opt = OPTIONS.get(int(option_key))
    if not opt:
        raise ValueError("Unknown option.")
    now = now or datetime.datetime.now(datetime.timezone.utc)

    allowed = set(opt.get("reasons") or [])
    clean_reasons = [r for r in (reasons or []) if r in allowed][:6]
    clean_note = _clip(note, 1000) if opt.get("note") else ""
    effect = opt["effect"]
    kind = effect.split(":")[0]

    series = reminder_store.get_followup_series(int(inquiry_id), db_path=db_path)
    ref = str(inquiry_number or (series or {}).get("inquiry_number") or inquiry_id)
    email = recipient_email or (series or {}).get("recipient_email") or ""

    detail = opt["label"] + (f" ({', '.join(clean_reasons)})" if clean_reasons else "")

    if kind == "remind":
        days = int(effect.split(":")[1])
        if series:
            start_hour = reminder_store._window_start_hour(db_path)
            local = reminder_store.get_chicago_now(now)
            due = reminder_store.parse_first_due(
                (local + datetime.timedelta(days=days)).date().isoformat(), start_hour
            )
            conn = get_connection(db_path)
            try:
                with conn:
                    conn.execute(
                        "UPDATE followup_series SET status = 'active', next_due = ?, "
                        "stop_reason = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (_utc_str(due), f"Customer asked: {opt['label'].lower()}", series["id"]),
                    )
            finally:
                conn.close()
    elif kind == "stop":
        reminder_store.stop_followup_series(ref, reason=f"Customer replied: {detail}", db_path=db_path)
    elif kind == "pause":
        if series and series.get("status") == "active":
            reminder_store.pause_followup_series(
                ref, reason="Customer asked for a revised quote", db_path=db_path
            )
    elif kind == "dnc":
        # The customer may have several addresses on the quote (comma separated); the answer cannot say which one was used,
        # so every one of them is taken off the list.
        from mailer.security import parse_recipients
        for addr in parse_recipients(email):
            reminder_store.add_do_not_contact(
                addr, customer_id=(series or {}).get("customer_id"),
                reason="Unsubscribed by customer" + (f": {clean_note}" if clean_note else ""),
                added_by="customer", db_path=db_path,
            )
        reminder_store.stop_followup_series(ref, reason="Customer unsubscribed", db_path=db_path)

    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "INSERT INTO quote_responses (inquiry_id, inquiry_number, recipient_email, option_key, "
                "option_label, reasons, note, effect) VALUES (?,?,?,?,?,?,?,?)",
                (int(inquiry_id), ref, email, int(option_key), opt["label"],
                 ", ".join(clean_reasons), clean_note, effect),
            )
    finally:
        conn.close()
    logger.info("Quote response: inquiry %s -> %s", ref, detail)

    b_text = ", ".join(clean_reasons)
    if clean_note:
        b_text = f"{b_text}; {clean_note}" if b_text else clean_note
    write_to_access(int(inquiry_id), int(option_key), opt["label"], b_text, now)

    # Tell staff (recipient set on the Email page). notify() is fail-soft.
    from mailer.notify import notify
    notify(
        "customer_quote_response",
        {"inquiry_number": ref, "answer": detail, "customer_email": email, "note": clean_note,
         **_names(int(inquiry_id), series)},
        db_path=db_path,
    )
    return {"effect": kind, "message": THANKS[kind], "label": opt["label"]}
