"""
Collects customer answers from the hosted follow-up page (followup/site on Netlify).

The Hub PC is never reachable from the internet. Customers answer on the hosted page, which
stores the answer; this module calls out to that page every minute, applies each answer exactly
as if it had arrived directly (mailer.quote_response.record_response), then tells the page to
delete what it handed over.

Safe to run with nothing configured: it does nothing until a page address and FOLLOWUP_PULL_KEY
are both set. An answer is applied at most once even if the acknowledgement is lost, because its
id is remembered locally before the page is told to forget it.
"""
from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from typing import Any, Optional

import config
from mailer import quote_response
from mailer.reminder_store import get_connection

logger = logging.getLogger("hub.mailer.pull")

PULL_PATH = "/.netlify/functions/pull"
TIMEOUT_SECONDS = 20
LAST_RESULT_KEY = "followup_pull_last"

_stop = threading.Event()


def _init_table(db_path: Optional[str] = None) -> None:
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS followup_pulled ("
                "answer_id TEXT PRIMARY KEY, pulled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
            )
    finally:
        conn.close()


def _page_url() -> str:
    try:
        from database import get_setting
        return (get_setting("followup_public_url") or "").strip().rstrip("/")
    except Exception:
        return ""


def _call(url: str, method: str, body: Optional[dict] = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Authorization": f"Bearer {config.FOLLOWUP_PULL_KEY}", "Content-Type": "application/json",
                 "User-Agent": "ChicagoBiFoldHub/1"},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:  # noqa: S310 - https URL from settings
        return json.loads(resp.read().decode("utf-8") or "{}")


def _inquiry_number(inquiry_id: int) -> str:
    try:
        from mirror.store import mirror_store
        return (mirror_store().get_inquiry(str(inquiry_id)) or {}).get("inquiry_number", "")
    except Exception:
        return ""


def pull_once(db_path: Optional[str] = None) -> dict:
    """One collection pass. Returns {"checked": bool, "applied": n, "error": str|None}."""
    base = _page_url()
    if not base or not config.FOLLOWUP_PULL_KEY:
        return {"checked": False, "applied": 0, "error": None}
    if not base.lower().startswith("https://"):
        return {"checked": False, "applied": 0, "error": "follow-up page address must start with https://"}

    _init_table(db_path)
    try:
        batch = _call(base + PULL_PATH, "GET").get("answers", [])
    except urllib.error.HTTPError as exc:
        return {"checked": True, "applied": 0,
                "error": "page rejected the pull key" if exc.code == 401 else f"page returned HTTP {exc.code}"}
    except Exception as exc:  # noqa: BLE001 - network trouble must never crash the loop
        return {"checked": True, "applied": 0, "error": f"could not reach the page: {exc}"}

    applied = 0
    done_ids: list[str] = []
    conn = get_connection(db_path)
    try:
        for ans in batch:
            aid = str(ans.get("id") or "")
            if not aid:
                continue
            seen = conn.execute("SELECT 1 FROM followup_pulled WHERE answer_id = ?", (aid,)).fetchone()
            if not seen:
                try:
                    inquiry_id = int(ans["inquiry_id"])
                    quote_response.record_response(
                        inquiry_id, int(ans["option"]),
                        reasons=[str(r) for r in ans.get("reasons") or []],
                        note=str(ans.get("note") or ""),
                        inquiry_number=_inquiry_number(inquiry_id),
                        db_path=db_path,
                    )
                    applied += 1
                except (KeyError, TypeError, ValueError) as exc:
                    # Malformed or unknown answer: it can never succeed, so do not loop on it.
                    logger.warning("dropping unusable answer %s: %s", aid, exc)
                except Exception:  # noqa: BLE001 - transient (database busy): retry next pass
                    logger.exception("could not apply answer %s; will retry", aid)
                    continue
                with conn:
                    conn.execute("INSERT OR IGNORE INTO followup_pulled (answer_id) VALUES (?)", (aid,))
            done_ids.append(aid)
    finally:
        conn.close()

    if done_ids:
        try:
            _call(base + PULL_PATH, "POST", {"ack": done_ids})
        except Exception as exc:  # noqa: BLE001 - harmless: already remembered, deleted next time
            logger.warning("could not acknowledge %d answers: %s", len(done_ids), exc)
    if applied:
        logger.info("collected %d customer answer(s) from the follow-up page", applied)
    return {"checked": True, "applied": applied, "error": None}


def _remember(result: dict) -> None:
    try:
        from datetime import datetime, timezone
        from database import set_setting
        set_setting(LAST_RESULT_KEY, json.dumps({**result, "at": datetime.now(timezone.utc).isoformat()}))
    except Exception:  # noqa: BLE001
        pass


def last_result() -> dict[str, Any]:
    try:
        from database import get_setting
        return json.loads(get_setting(LAST_RESULT_KEY) or "{}")
    except Exception:
        return {}


def followup_pull_loop() -> None:
    interval = max(15, int(config.FOLLOWUP_PULL_SECONDS))
    while not _stop.is_set():
        try:
            result = pull_once()
            if result["checked"]:
                _remember(result)
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, KeyboardInterrupt):
                raise
            logger.warning("follow-up pull loop error (%s): %s", type(exc).__name__, exc)
        _stop.wait(interval)


def stop_followup_pull() -> None:
    _stop.set()
