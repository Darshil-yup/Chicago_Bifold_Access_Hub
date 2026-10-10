"""Hosted follow-up page: signed links, and the Hub collecting answers from it."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import config
import mirror.store
from mailer import email_store, followup_pull, quote_response, reminder_store
from mirror.store import MirrorStore

SITE = Path(__file__).resolve().parent.parent / "followup" / "site"
INQ = {
    "inquiry_id": 3314, "inquiry_number": "2026-1008-01", "customer_id": 5063, "customer_name": "Test Customer",
    "customer_email": "cust@example.com", "status_id": 5, "inquiry_status": 5, "status_name": "Quote Submitted",
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = str(tmp_path / "q.db")
    monkeypatch.setattr("config.QUEUE_DB_PATH", db)
    monkeypatch.setattr(config, "FOLLOWUP_PULL_KEY", "pull-key")
    monkeypatch.setattr(config, "FOLLOWUP_SECRET", "link-secret")
    monkeypatch.setattr(followup_pull, "_page_url", lambda: "https://followup.example.com")
    reminder_store.init_reminder_db(db_path=db)
    email_store.init_email_db(db_path=db)
    m = MirrorStore(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    monkeypatch.setattr(mirror.store, "_singleton", m)
    m.replace_inquiries([INQ])
    return db


def _series(db):
    return reminder_store.save_followup_series(inquiry_id=3314, data={
        "inquiry_number": "2026-1008-01", "customer_id": 5063, "customer_name": "Test Customer",
        "recipient_email": "cust@example.com", "frequency": "weekly", "max_count": 0, "first_due": None,
    }, db_path=db)


class FakePage:
    """Stands in for the Netlify function: serves a list of answers, records acknowledgements."""

    def __init__(self, answers):
        self.answers, self.acked, self.calls = list(answers), [], []

    def __call__(self, url, method, body=None):
        self.calls.append((method, url))
        if method == "GET":
            return {"answers": [a for a in self.answers if a["id"] not in self.acked]}
        self.acked += body["ack"]
        return {"ok": True}


def test_links_use_the_dedicated_key_when_set(env):
    token = quote_response.make_token(3314)
    assert quote_response.verify_token(token) == 3314
    config.FOLLOWUP_SECRET = "someone-elses-key"
    assert quote_response.verify_token(token) is None


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_a_token_minted_here_verifies_in_the_hosted_function(env):
    token = quote_response.make_token(3314)
    script = (
        "import {verifyToken} from './lib/shared.mjs';"
        "const r=verifyToken(process.argv[1],'link-secret');"
        "const bad=verifyToken(process.argv[1],'wrong');"
        "console.log(JSON.stringify([r,bad.error]));"
    )
    out = subprocess.run(["node", "--input-type=module", "-e", script, token], cwd=SITE,
                         capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [{"id": 3314}, "invalid"]


def test_options_json_matches_the_hubs_answers():
    sys.path.insert(0, str(SITE.parent))
    import build_site
    assert json.loads((SITE / "options.json").read_text(encoding="utf-8")) == build_site.build(), \
        "run: python followup\\build_site.py"


def test_pull_applies_answers_acknowledges_and_never_repeats(env, monkeypatch):
    _series(env)
    page = FakePage([{"id": "ans-1", "inquiry_id": 3314, "option": 7, "reasons": [], "note": "stop please", "at": 1}])
    monkeypatch.setattr(followup_pull, "_call", page)
    assert followup_pull.pull_once(db_path=env) == {"checked": True, "applied": 1, "error": None}
    assert page.acked == ["ans-1"]
    saved = quote_response.list_responses(3314, db_path=env)
    assert len(saved) == 1 and saved[0]["option_key"] == 7
    assert reminder_store.is_do_not_contact("cust@example.com", 5063, db_path=env)

    # The acknowledgement was lost: the page hands the same answer over again.
    page.acked.clear()
    assert followup_pull.pull_once(db_path=env)["applied"] == 0
    assert len(quote_response.list_responses(3314, db_path=env)) == 1
    assert page.acked == ["ans-1"]


def test_pull_drops_an_answer_that_can_never_work(env, monkeypatch):
    page = FakePage([{"id": "ans-9", "inquiry_id": 3314, "option": 99, "reasons": [], "note": "", "at": 1}])
    monkeypatch.setattr(followup_pull, "_call", page)
    assert followup_pull.pull_once(db_path=env)["applied"] == 0
    assert page.acked == ["ans-9"]                       # removed so it cannot loop forever


def test_pull_keeps_an_answer_it_could_not_store_for_next_time(env, monkeypatch):
    page = FakePage([{"id": "ans-2", "inquiry_id": 3314, "option": 1, "reasons": [], "note": "", "at": 1}])
    monkeypatch.setattr(followup_pull, "_call", page)

    def busy(*a, **k):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(quote_response, "record_response", busy)
    assert followup_pull.pull_once(db_path=env)["applied"] == 0
    assert page.acked == []                              # still on the page, retried next pass


def test_pull_does_nothing_until_configured(env, monkeypatch):
    monkeypatch.setattr(followup_pull, "_call", lambda *a, **k: pytest.fail("must not call out"))
    monkeypatch.setattr(config, "FOLLOWUP_PULL_KEY", "")
    assert followup_pull.pull_once(db_path=env)["checked"] is False
    monkeypatch.setattr(config, "FOLLOWUP_PULL_KEY", "k")
    monkeypatch.setattr(followup_pull, "_page_url", lambda: "")
    assert followup_pull.pull_once(db_path=env)["checked"] is False


def test_pull_refuses_a_plain_http_page(env, monkeypatch):
    monkeypatch.setattr(followup_pull, "_call", lambda *a, **k: pytest.fail("must not call out"))
    monkeypatch.setattr(followup_pull, "_page_url", lambda: "http://followup.example.com")
    assert "https" in followup_pull.pull_once(db_path=env)["error"]


def test_pull_reports_a_wrong_key_and_network_failure(env, monkeypatch):
    import urllib.error

    def unauthorized(*a, **k):
        raise urllib.error.HTTPError("u", 401, "no", {}, None)
    monkeypatch.setattr(followup_pull, "_call", unauthorized)
    assert "pull key" in followup_pull.pull_once(db_path=env)["error"]

    def down(*a, **k):
        raise OSError("timed out")
    monkeypatch.setattr(followup_pull, "_call", down)
    assert "could not reach" in followup_pull.pull_once(db_path=env)["error"]
