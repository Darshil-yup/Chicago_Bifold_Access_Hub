"""
Public page a customer reaches from a quote follow-up email.

GET shows the choice (and asks for a reason where it helps); POST records it. The link is
signed (see mailer.quote_response), so there is no login. Recording needs a POST on purpose:
mail scanners open every link in an email, and a GET must never unsubscribe anyone.
"""
from __future__ import annotations

import html
import logging
from typing import Optional

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from mailer import quote_response
from mirror.store import mirror_store

logger = logging.getLogger("hub.mailer.responses")
router = APIRouter(tags=["quote_response"])

_NAVY, _RED = "#1f3b63", "#b3202a"


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>{html.escape(title)}</title>
<style>
 body{{margin:0;background:#eef2f7;font-family:'Segoe UI',Helvetica,Arial,sans-serif;color:#334155;}}
 .card{{max-width:560px;margin:28px auto;background:#fff;border-radius:12px;overflow:hidden;
        box-shadow:0 2px 8px rgba(15,23,42,.08);}}
 .bar{{height:6px;background:{_RED};}}
 .in{{padding:24px 28px 28px;}}
 img.logo{{width:190px;max-width:60%;height:auto;display:block;margin:0 0 18px;}}
 h1{{font-size:20px;color:{_NAVY};margin:0 0 6px;}}
 p{{line-height:1.6;margin:0 0 14px;font-size:15px;}}
 .sub{{color:#64748b;font-size:13px;}}
 label.opt{{display:flex;gap:10px;align-items:center;padding:8px 0;font-size:15px;}}
 textarea{{width:100%;box-sizing:border-box;min-height:90px;border:1px solid #c7d2e0;border-radius:6px;
          padding:10px;font:inherit;}}
 button,a.btn{{display:inline-block;background:{_NAVY};color:#fff;border:0;border-radius:6px;padding:11px 20px;
        font-size:15px;font-weight:600;cursor:pointer;text-decoration:none;margin-top:6px;}}
 a.alt{{display:block;margin:0 0 8px;padding:11px 14px;border:1px solid #c7d2e0;border-radius:6px;
        color:{_NAVY};font-weight:600;text-decoration:none;font-size:14px;}}
 .foot{{background:{_NAVY};color:#c7d2e0;font-size:12px;padding:14px 28px;}}
 .foot a{{color:#fff;}}
</style></head><body>
<div class="card"><div class="bar"></div><div class="in">
<img class="logo" src="/static/logo.png" alt="Chicago BiFold">
{body}
</div>
<div class="foot">Chicago BiFold &middot; (708) 532-4365 &middot;
 <a href="mailto:Info@chicagobifold.com">Info@chicagobifold.com</a></div></div>
</body></html>"""
    return HTMLResponse(doc, status_code=status, headers={"Cache-Control": "no-store"})


def _bad_link() -> HTMLResponse:
    return _page(
        "Link not valid",
        "<h1>This link is no longer valid</h1>"
        "<p>It may have expired or been copied incompletely. Please reply to the email, or call us at "
        "(708) 532-4365, and we will help you.</p>",
        status=400,
    )


def _inquiry_label(inquiry_id: int) -> str:
    try:
        inq = mirror_store().get_inquiry(str(inquiry_id)) or {}
    except Exception:
        inq = {}
    name = inq.get("job_site_name") or inq.get("project_info") or ""
    num = inq.get("inquiry_number") or ""
    return f"Quote #{num}" + (f" · {name}" if name else "") if num else "your quote"


def _choice_list(token: str) -> str:
    links = "".join(
        f'<a class="alt" href="/notifications/quote/{html.escape(token)}?o={k}">{html.escape(v["label"])}</a>'
        for k, v in quote_response.OPTIONS.items()
    )
    return "<h1>Where does your project stand?</h1><p class='sub'>Pick the answer that fits.</p>" + links


@router.get("/notifications/quote/{token}", response_class=HTMLResponse)
def quote_response_page(token: str, o: Optional[int] = None):
    inquiry_id = quote_response.verify_token(token)
    if inquiry_id is None:
        return _bad_link()
    label = html.escape(_inquiry_label(inquiry_id))
    opt = quote_response.OPTIONS.get(o) if o else None
    if not opt:
        return _page("Quote follow-up", f"<p class='sub'>{label}</p>" + _choice_list(token))

    fields = ""
    if opt.get("reasons"):
        boxes = "".join(
            f'<label class="opt"><input type="checkbox" name="reason" value="{html.escape(r)}"> {html.escape(r)}</label>'
            for r in opt["reasons"]
        )
        fields += f"<p>If you are comfortable sharing the reason, it helps us improve:</p>{boxes}"
    if opt.get("note"):
        prompt = {
            7: "Anything you'd like to tell us? (optional)",
            8: "What has changed? Dimensions, quantities, schedule... (optional)",
        }.get(o, "Anything else you'd like to add? (optional)")
        fields += f'<p style="margin-top:12px">{html.escape(prompt)}</p><textarea name="note" maxlength="1000"></textarea>'

    body = (
        f"<p class='sub'>{label}</p><h1>{html.escape(opt['label'])}</h1>"
        f'<form method="post" action="/notifications/quote/{html.escape(token)}">'
        f'<input type="hidden" name="option" value="{int(o)}">{fields}'
        f'<button type="submit">Confirm</button></form>'
        f'<p class="sub" style="margin-top:16px"><a href="/notifications/quote/{html.escape(token)}">Choose a different answer</a></p>'
    )
    return _page("Quote follow-up", body)


@router.post("/notifications/quote/{token}", response_class=HTMLResponse)
async def quote_response_submit(token: str, request: Request):
    inquiry_id = quote_response.verify_token(token)
    if inquiry_id is None:
        return _bad_link()
    form = await request.form()
    try:
        key = int(form.get("option") or 0)
        result = quote_response.record_response(
            inquiry_id,
            key,
            reasons=[str(v) for v in form.getlist("reason")],
            note=str(form.get("note") or ""),
            inquiry_number=(mirror_store().get_inquiry(str(inquiry_id)) or {}).get("inquiry_number", ""),
        )
    except ValueError:
        return _bad_link()
    except Exception:
        logger.exception("Could not record quote response for inquiry %s", inquiry_id)
        return _page(
            "Something went wrong",
            "<h1>Sorry, something went wrong</h1><p>Please reply to the email or call (708) 532-4365.</p>",
            status=500,
        )
    return _page("Thank you", f"<h1>Thank you</h1><p>{html.escape(result['message'])}</p>")
