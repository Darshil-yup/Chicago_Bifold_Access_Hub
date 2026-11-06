"""Lists are paged for the screen, never cut off: the quote ids, the CSV, the "enable for all" list and the email log reach every row."""
import pytest
from fastapi.testclient import TestClient

import config
import dashboard_auth
from main import app
from mailer import email_store
from mirror.store import mirror_store

client = TestClient(app)
N = 10_050                           # more than the old caps (5,000 ids, 10,000 CSV rows, 250 bulk)


def _quote(i):
    return {"inquiry_id": i, "inquiry_number": f"2026-{i:06d}", "inquiry_date": "2026-01-01", "customer_id": 1, "customer_name": "Acme",
            "customer_company": "Acme", "customer_email": "a@acme.com", "status_id": 5, "status_name": "Quote Submitted",
            "project_info": "x", "is_broken_link": False}


@pytest.fixture(autouse=True)
def seed(tmp_path, monkeypatch):
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"user": "admin"}
    monkeypatch.setattr(config, "MIRROR_DB_URL", f"sqlite:///{(tmp_path / 'mirror.db').as_posix()}")
    import mirror.store as ms
    ms._singleton = None
    store = mirror_store()
    store.replace_inquiries([_quote(i) for i in range(1, N + 1)])
    yield store
    store.close()
    ms._singleton = None
    app.dependency_overrides.clear()


def test_every_matching_quote_id_comes_back():
    body = client.get("/api/inquiries/ids").json()
    assert body["total"] == N and len(body["ids"]) == N


def test_the_csv_has_every_row():
    r = client.get("/api/inquiries/export/csv")
    assert r.status_code == 200 and len(r.text.strip().splitlines()) == N + 1          # header + every quote


def test_limit_zero_lists_every_quote_and_a_page_size_still_pages():
    assert len(client.get("/api/inquiries", params={"limit": 0}).json()["items"]) == N
    page = client.get("/api/inquiries", params={"limit": 50, "offset": 100}).json()
    assert len(page["items"]) == 50 and page["total"] == N


def test_the_email_log_pages_and_can_return_everything():
    email_store.init_email_db()
    c = email_store.get_connection()
    with c:
        c.execute("DELETE FROM email_outbox WHERE subject LIKE 'ZZ cap test %'")
        for i in range(130):
            c.execute("INSERT INTO email_outbox (event, to_recipients, subject, body_text, status) VALUES ('test', 'a@x.com', ?, 'b', 'sent')", (f"ZZ cap test {i}",))
    c.close()
    try:
        everything = [r for r in client.get("/api/email/outbox", params={"limit": 0}).json() if r["subject"].startswith("ZZ cap test")]
        assert len(everything) == 130
        first = client.get("/api/email/outbox", params={"limit": 50}).json()
        second = client.get("/api/email/outbox", params={"limit": 50, "offset": 50}).json()
        assert len(first) == 50 and len(second) == 50 and not ({r["id"] for r in first} & {r["id"] for r in second})
    finally:
        c = email_store.get_connection()
        with c:
            c.execute("DELETE FROM email_outbox WHERE subject LIKE 'ZZ cap test %'")
        c.close()
