"""
Who may open the dashboard's module pages (Contacts, Invoices, Parts, Purchasing, Quotes) besides the owner.

The owner (dashboard password) is unrestricted. An employee who signs in with name + PIN also gets a second cookie holding their
Timesheet session token; here that token is turned back into the employee and checked against the client's "Access Permission
Level" workbook (Timesheet/access.py): View opens a page and lets it read, Create lets it change anything. Everything else on the
dashboard (queue, sync, users, email, reminders) keeps requiring the owner session (dashboard_auth.require_dashboard).
"""
from __future__ import annotations

import re

from fastapi import HTTPException, Request

import dashboard_auth

EMP_COOKIE = "cbf_hub_emp"
SAFE = {"GET", "HEAD", "OPTIONS"}
# A shared PC keeps its browser open after a worker closes the Timesheet tab, so the cookie must run out soon; every Timesheet and
# dashboard page load renews it.
EMP_COOKIE_AGE = 2 * 3600


def remember(resp, token: str) -> None:
    resp.set_cookie(EMP_COOKIE, token, max_age=EMP_COOKIE_AGE, httponly=True, samesite="lax")

# page (the hash in /dashboard#...) -> workbook resource
MODULES = {"contacts": "Contacts", "invoices": "Invoice", "parts": "PartsList", "purchasing": "PurchaseDocuments", "inquiries": "InquiryList"}


def person(request: Request) -> dict | None:
    """The signed-in employee behind the employee cookie, or None (no cookie, expired, deactivated)."""
    token = request.cookies.get(EMP_COOKIE)
    if not token:
        return None
    from Timesheet import routes as ts
    try:
        return ts.user_from_token(token)
    except HTTPException:
        return None


def _can(user: dict, resource: str, permission: str) -> bool:
    from Timesheet import access, db as tdb
    conn = tdb.get_connection()
    try:
        return access.can(conn, user["name"], user.get("role"), resource, permission, others=False)
    finally:
        conn.close()


def allowed_pages(user: dict) -> list[str]:
    """The module pages this employee may open, in menu order."""
    return [page for page, res in MODULES.items() if _can(user, res, "View")]


def read_only_pages(user: dict, pages: list[str]) -> list[str]:
    """Of `pages`, those this employee may view but not change (the page hides its add / edit / delete buttons)."""
    return [p for p in pages if not _can(user, MODULES[p], "Create")]


def guard(resource: str, *, owner_only=None):
    """Dependency for a module router. `owner_only(request)` (optional) names the paths an employee never reaches."""
    def dep(request: Request) -> dict:
        if dashboard_auth.auth_state(request)["allowed"]:
            return {"owner": True}
        user = person(request)
        if user is None:
            raise HTTPException(status_code=401, detail="Dashboard login required.")
        if owner_only is not None and owner_only(request):
            raise HTTPException(status_code=403, detail="Only the owner can do this.")
        if not _can(user, resource, "View" if request.method in SAFE else "Create"):
            raise HTTPException(status_code=403, detail="Your access level does not allow this. Ask the admin.")
        return {"owner": False, "user": user}
    dep.__name__ = f"guard_{resource}"
    return dep


# Quotes: an employee reads the list and the quote; the reminder e-mails, do-not-contact list, refresh and any write other than
# duplicating a quote or changing its status stay with the owner.
_INQ_OPEN = re.compile(r"^/api/inquiries(/ids|/filters|/export/csv|/[^/]+)?$")
_INQ_WRITE = re.compile(r"^/api/inquiries/[^/]+/(duplicate|status)$")
_INQ_OWNER = {"/api/inquiries/refresh", "/api/inquiries/dnc", "/api/inquiries/do-not-contact"}


def inquiry_owner_only(request: Request) -> bool:
    path = request.url.path.rstrip("/") or "/"
    if request.method in SAFE:
        return not _INQ_OPEN.match(path) or path in _INQ_OWNER or path.endswith(("/reminders", "/reminders/summary", "/reminders/settings"))
    return not _INQ_WRITE.match(path)


# ── prices ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# The client's rule: Employee, Supervisor and Manager see no price in any module. "Prices / View" in the access card turns it on
# or off for a role or one worker; the owner always sees prices. A worker without it gets every money field of the module APIs
# blanked (null), and the PDF / export routes (which are all prices) refused.
PRICE_KEY = re.compile(r"(?<![a-z])(prices?|costs?|amounts?|subtotals?|balance|margin|markup|freight|discount|deposit|tax|taxes|totals?|grand)(?![a-z])", re.I)
PRICE_PATHS = re.compile(r"^/api/(dashboard/(contacts|invoices|parts|purchasing)|inquiries)(/|$)")
PRICE_BLOCKED = re.compile(r"/(pdf|export|print|price-list|prices?)(/|$)|\.(pdf|csv)$", re.I)


def can_see_prices(user: dict) -> bool:
    return _can(user, "Prices", "View")


def hidden_prices(request: Request) -> bool:
    """True when this request comes from a signed-in worker (not the owner) who may not see prices."""
    if dashboard_auth.auth_state(request)["allowed"]:
        return False
    user = person(request)
    return user is not None and not can_see_prices(user)


def scrub(o):
    """Copy of a decoded JSON value with every money field set to null."""
    if isinstance(o, list):
        return [scrub(x) for x in o]
    if not isinstance(o, dict):
        return o
    paged = "page_size" in o or "page" in o
    return {k: (o[k] if (paged and k in ("total", "counts")) else (None if PRICE_KEY.search(k) and not isinstance(o[k], (dict, list)) else scrub(o[k])))
            for k in o}
