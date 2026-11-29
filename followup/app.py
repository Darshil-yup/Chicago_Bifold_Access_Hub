"""
The customer-facing follow-up page, as its own tiny web app.

It serves ONLY what a customer needs from a quote follow-up email: the answer page (reached from
the buttons) and the logo. No dashboard, no API, no worker app. Point a tunnel (ngrok, Cloudflare)
at this app instead of at the Hub, so the Hub itself is never exposed to the internet.

It records answers through the same code and the same database as the Hub, so run it on the
same PC, with the same settings (the Hub's hub.env / .env), and the answers appear in the Hub.

    python -m uvicorn app:app --app-dir followup --host 127.0.0.1 --port 8300
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "access-hub"))

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse, PlainTextResponse  # noqa: E402

from mailer import followup_email  # noqa: E402
from mailer.reminder_store import init_reminder_db  # noqa: E402
from quote_response_routes import router  # noqa: E402

init_reminder_db()  # idempotent; makes sure the tables exist even if the Hub has not run yet

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, title="Chicago BiFold follow-up")
app.include_router(router)


@app.get("/static/logo.png", include_in_schema=False)
def logo():
    path = followup_email.logo_path()
    if path is None:
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/health", include_in_schema=False)
def health():
    return PlainTextResponse("ok")
