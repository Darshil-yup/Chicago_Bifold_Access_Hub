"""
Branded quote follow-up email.

The template text an admin edits stays plain text. This module wraps it in the company layout
(logo, colours), adds one button per answer, and a footer with an unsubscribe link. A template
that supplies its own HTML is sent as written, with only the tokens filled in.
"""
from __future__ import annotations

import html
import os
import re
import sys
from pathlib import Path
from typing import Optional

import config
from mailer import quote_response

LOGO_CID = "cb-logo"
NAVY = "#1f3b63"
RED = "#b3202a"

FONT = "font-family:'Segoe UI',Helvetica,Arial,sans-serif;"

CONTACT_PHONE = "(708) 532-4365"
CONTACT_EMAIL = "Info@chicagobifold.com"
CONTACT_SITE = "https://www.chicagobifold.com/"

_FALLBACK_LAYOUT = (
    '<html><body style="font-family:Arial,sans-serif;"><img src="cid:cb-logo" alt="Chicago BiFold" width="200">'
    "{{BEFORE}}<table>{{OPTIONS}}</table>{{AFTER}}<p>{{UNSUBSCRIBE}}</p></body></html>"
)

_REMIND_KEYS = (1, 2, 3)
_STATUS_KEYS = (8, 9, 4, 5, 6)
# What the customer reads on each button. The stored answer keeps its own label (quote_response.OPTIONS).
BUTTON_LABELS = {
    8: "Update my quote",
    9: "Still deciding",
    4: "On hold or cancelled",
    5: "Bought from another supplier",
    6: "Chose another contractor",
}


def logo_path() -> Optional[Path]:
    """The company logo: beside the source, in the packaged bundle, or in an update overlay."""
    candidates: list[Path] = []
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        candidates.append(Path(overlay) / "static" / "logo.png")
    here = Path(__file__).resolve().parent.parent
    candidates += [here / "static" / "logo.png", here / "access-hub" / "static" / "logo.png"]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "access-hub" / "static" / "logo.png")
    return next((c for c in candidates if c.is_file()), None)


def layout_path() -> Optional[Path]:
    """followup/email_layout.html: beside the source tree, in the packaged bundle, or an update overlay."""
    candidates: list[Path] = []
    overlay = os.environ.get("HUB_RESOURCES_DIR", "").strip()
    if overlay:
        candidates.append(Path(overlay) / "followup" / "email_layout.html")
    root = Path(__file__).resolve().parent.parent.parent
    candidates.append(root / "followup" / "email_layout.html")
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "followup" / "email_layout.html")
    return next((c for c in candidates if c.is_file()), None)


def load_layout() -> str:
    """The editable layout, without its explanatory comment; the built-in copy if the file is missing."""
    path = layout_path()
    if path is not None:
        try:
            return re.sub(r"<!--.*?-->\s*", "", path.read_text(encoding="utf-8"), count=1, flags=re.S)
        except OSError:
            pass
    return _FALLBACK_LAYOUT


def hosted_page_url() -> str:
    """The hosted answer page address saved on the Users tab (blank when the Hub serves the page itself)."""
    try:
        from database import get_setting
        return (get_setting("followup_public_url") or "").strip().rstrip("/")
    except Exception:
        return ""


def link_setup_problem() -> Optional[str]:
    """
    Why a follow-up email must not go out right now, or None. With a hosted page the links are checked by the page
    with FOLLOWUP_SECRET; links signed with the Hub's own key are refused there ("link not valid"), and the Hub could
    not collect the answers either. Better to hold the email than send buttons that cannot work.
    """
    if hosted_page_url() and not config.FOLLOWUP_SECRET:
        return ("The follow-up page address is set but FOLLOWUP_SECRET is missing from hub.env, so the buttons in the email "
                "would show \"link not valid\". Add FOLLOWUP_SECRET and FOLLOWUP_PULL_KEY to hub.env and restart the Hub.")
    return None


def followup_base_url() -> str:
    """
    Where the buttons in a follow-up email point: the dashboard setting (the tunnel address),
    then FOLLOWUP_PUBLIC_URL, then the general email link address.
    """
    v = hosted_page_url()
    if v:
        return v
    env = (getattr(config, "FOLLOWUP_PUBLIC_URL", "") or "").strip()
    if env:
        return env.rstrip("/")
    from mailer.notify import email_base_url
    return email_base_url()


def _paragraphs(text: str) -> str:
    out = []
    for block in (text or "").strip().replace("\r\n", "\n").split("\n\n"):
        block = block.strip()
        if block:
            out.append(
                '<p style="margin:0 0 14px;font-size:15px;line-height:1.6;color:#334155;">'
                + html.escape(block).replace("\n", "<br>") + "</p>"
            )
    return "".join(out)


def _button(url: str, label: str, primary: bool = False) -> str:
    """A full-width answer button. The colour and padding sit on the table cell, not the link: Outlook ignores
    padding and background on a link, which squeezed the buttons into one line of text."""
    bg, fg, border = (NAVY, "#ffffff", NAVY) if primary else ("#ffffff", NAVY, "#c7d2e0")
    text = f"{FONT}font-size:14px;font-weight:600;"
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 8px;">'
        f'<tr><td bgcolor="{bg}" style="background:{bg};border:1px solid {border};border-radius:6px;padding:11px 16px;{text}">'
        f'<a href="{html.escape(url)}" style="display:block;color:{fg};text-decoration:none;{text}">{html.escape(label)}</a>'
        "</td></tr></table>"
    )


def _pill(url: str, label: str) -> str:
    """One 'remind me later' chip, as a table cell (see _button)."""
    text = f"{FONT}font-size:13px;font-weight:600;"
    return (
        f'<td bgcolor="{NAVY}" style="background:{NAVY};border-radius:999px;padding:10px 16px;{text}">'
        f'<a href="{html.escape(url)}" style="color:#ffffff;text-decoration:none;{text}">{html.escape(label)}</a></td>'
    )


def _options_html(base_url: str, token: str) -> str:
    link = lambda k: quote_response.option_link(base_url, token, k)  # noqa: E731
    O = quote_response.OPTIONS
    gap = '<td width="8" style="width:8px;font-size:1px;line-height:1px;">&nbsp;</td>'
    pills = gap.join(_pill(link(k), O[k]["label"].replace("Remind me in ", "In ")) for k in _REMIND_KEYS)
    buttons = "".join(_button(link(k), BUTTON_LABELS.get(k, O[k]["label"]), primary=(k == 8)) for k in _STATUS_KEYS)
    font = FONT
    return f"""
      <tr><td style="padding:6px 32px 0;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f4f7fb" style="background:#f4f7fb;border:1px solid #dbe4f0;border-radius:10px;">
          <tr><td style="padding:20px;{font}">
            <p style="margin:0 0 4px;{font}font-size:16px;font-weight:700;color:{NAVY};">Choose one, it takes a second</p>
            <p style="margin:0 0 16px;{font}font-size:13px;color:#64748b;">Each choice is one click and tells us what to do next. No login needed.</p>
            <p style="margin:0 0 8px;{font}font-size:12px;font-weight:700;letter-spacing:1px;color:{RED};">REMIND ME LATER</p>
            <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 14px;"><tr>{pills}</tr></table>
            <p style="margin:6px 0 8px;{font}font-size:12px;font-weight:700;letter-spacing:1px;color:{RED};">OR TELL US</p>
            {buttons}
          </td></tr>
        </table>
      </td></tr>"""


def build(
    body_text: str,
    context: dict,
    *,
    base_url: str,
    inquiry_id: int,
    subject: str = "",
    custom_html: Optional[str] = None,
) -> tuple[str, str]:
    """Returns (text, html) for a follow-up. `body_text`/`custom_html` already have tokens filled."""
    has_links = bool(base_url) and bool(inquiry_id)
    token = quote_response.make_token(inquiry_id) if has_links else ""
    unsub = quote_response.option_link(base_url, token, 7) if has_links else ""

    MARK = "{response_options}"
    before, _, after = (body_text or "").partition(MARK)
    before, after = before.strip(), after.strip()
    if MARK not in (body_text or ""):
        before, after = (body_text or "").strip(), ""

    text = before
    if has_links:
        O = quote_response.OPTIONS
        lines = ["", "Choose one, it takes a second. Open the link that fits:"]
        lines += [f"  {BUTTON_LABELS.get(k) or O[k]['label']}: {quote_response.option_link(base_url, token, k)}"
                  for k in (1, 2, 3, 8, 9, 4, 5, 6)]
        text += "\n" + "\n".join(lines)
    if after:
        text += "\n\n" + after
    if has_links:
        text += f"\n\nUnsubscribe from these follow-ups: {unsub}"
    text += f"\n\nChicago BiFold | {CONTACT_PHONE} | {CONTACT_EMAIL} | {CONTACT_SITE}"

    if custom_html:
        return text, custom_html

    unsub_html = (
        f'<a href="{html.escape(unsub)}" style="color:#9fb0c8;text-decoration:underline;">Unsubscribe</a>'
        " from these follow-ups" if has_links else ""
    )
    page = load_layout()
    for key, value in {
        "SUBJECT": html.escape(subject or "Quote follow-up"),
        "BEFORE": _paragraphs(before),
        "OPTIONS": _options_html(base_url, token) if has_links else "",
        "AFTER": ('<tr><td style="padding:22px 32px 0;">' + _paragraphs(after) + "</td></tr>") if after else "",
        "UNSUBSCRIBE": unsub_html,
        "PHONE": CONTACT_PHONE,
        "EMAIL": CONTACT_EMAIL,
        "SITE": CONTACT_SITE,
    }.items():
        page = page.replace("{{" + key + "}}", value)
    return text, page
