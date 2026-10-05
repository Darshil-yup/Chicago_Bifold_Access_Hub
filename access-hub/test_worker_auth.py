"""
Worker-session tokens, and the endpoints they guard.

These are regression tests for a real security audit. Before the fix the
worker-facing API required no credential of any kind, because
`POST /api/auth/login` returned `{"success": true, "name": ..., "role": ...}`
and issued nothing the client could present later.

Two of the holes were demonstrated against a copy of the client's live
database:

  * an anonymous POST to /api/inventory/update_row rewrote a real physical
    inventory count in T_InventoryLog (quantity 3 -> 4242);
  * an anonymous POST to /api/queue enqueued a requisition that the sync
    runner would have written into Access as genuine.

The conftest pins REQUIRE_WORKER_AUTH off for the functional suite, so these
tests turn it on explicitly for the cases that need it.
"""
import pytest
from fastapi.testclient import TestClient

import config
import worker_auth


@pytest.fixture()
def client():
    import main
    return TestClient(main.app)


@pytest.fixture()
def enforced(monkeypatch):
    """Worker sessions required, as they will be once the app sends its token."""
    monkeypatch.setattr(config, "REQUIRE_WORKER_AUTH", True)


def _hdr(name="Sunil", role="worker"):
    return {"Authorization": f"Bearer {worker_auth.make_token(name, role)}"}


# ── the token itself ────────────────────────────────────────────────────

class TestToken:
    def test_round_trips(self):
        who = worker_auth.read_token(worker_auth.make_token("Sunil", "worker"))
        assert who == {"name": "Sunil", "role": "worker"}

    def test_round_trips_a_name_containing_the_separator(self):
        # A worker called "Frank T." has a dot in their name; the token must
        # still parse, or enforcing worker auth would lock them out entirely.
        who = worker_auth.read_token(worker_auth.make_token("Frank T.", "worker"))
        assert who == {"name": "Frank T.", "role": "worker"}

    def test_rejects_tampering(self):
        token = worker_auth.make_token("Sunil", "worker")
        name, role, expiry, mac = token.split(".")
        # Escalate the role, keep the original signature.
        forged = f"{name}.admin.{expiry}.{mac}"
        assert worker_auth.read_token(forged) is None

    def test_rejects_expired(self):
        # make_token clamps to at least an hour, so sign a past expiry by hand
        # — the point is that read_token checks it, not that make_token can
        # produce one.
        import time
        payload = f"Sunil.worker.{int(time.time()) - 60}"
        expired = f"{payload}.{worker_auth._mac(payload)}"
        assert worker_auth.read_token(expired) is None

    def test_rejects_malformed(self):
        for bad in (None, "", "garbage", "a.b.c", "a.b.c.d.e"):
            assert worker_auth.read_token(bad) is None


# ── the endpoints ───────────────────────────────────────────────────────

# (method, path, json) — every one of these reaches the company Access
# database or exposes its contents.
GUARDED = [
    ("post", "/api/inventory/update_row", {
        "employee_name": "Sunil", "cbf_part_number": "CBF-101GL-DB",
        "rack": "A", "level": "1", "bin": "-", "quantity": 1,
        "original_date": "04/09/2026",
    }),
    ("post", "/api/queue", {
        "transaction_type": "requisition", "employee_name": "Sunil",
        "payload": {"employee": "Sunil", "project": "1",
                    "items": [{"part": "CBF-101GL-DB", "qty": 1}]},
    }),
    ("get", "/api/inventory/dates", None),
    ("get", "/api/requisition/today-count", None),
    ("get", "/api/projects/1/parts", None),
]


class TestWorkerEndpointsAreGuarded:
    @pytest.mark.parametrize("method,path,body", GUARDED,
                             ids=[f"{m.upper()} {p}" for m, p, _ in GUARDED])
    def test_anonymous_is_refused(self, client, enforced, method, path, body):
        r = getattr(client, method)(path, json=body) if body else getattr(client, method)(path)
        assert r.status_code == 401, f"{method.upper()} {path} answered {r.status_code} to an anonymous caller"

    @pytest.mark.parametrize("method,path,body", GUARDED,
                             ids=[f"{m.upper()} {p}" for m, p, _ in GUARDED])
    def test_a_valid_session_is_not_refused(self, client, enforced, method, path, body):
        kwargs = {"headers": _hdr()}
        if body:
            kwargs["json"] = body
        r = getattr(client, method)(path, **kwargs)
        # Not asserting success: without a live Access DB these may 404/422/500
        # on the data. What matters is that authorisation is no longer the
        # thing stopping them.
        assert r.status_code != 401, f"{method.upper()} {path} refused a valid worker session"


class TestOwnerOnlyEndpoints:
    """
    Neither is referenced by the built worker app, so both are owner-only
    outright rather than staged behind REQUIRE_WORKER_AUTH.
    """

    @pytest.fixture(autouse=True)
    def _dashboard_protected(self, monkeypatch):
        # With no DASHBOARD_PASSWORD the console is deliberately "unprotected"
        # (red banner), and require_dashboard allows everyone — which is how
        # the conftest leaves it. Production cannot start that way:
        # deploy/run-hub.bat refuses an empty password. Set one so these tests
        # exercise the guard rather than the unprotected fallback.
        monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "s3cret")

    def test_queue_listing_needs_the_owner(self, client):
        # /api/queue returned every queued transaction with full payloads —
        # timesheet hours, requisition contents, employee names.
        assert client.get("/api/queue").status_code == 401

    def test_employee_list_needs_the_owner(self, client):
        assert client.get("/api/employees").status_code == 401

    def test_a_worker_session_does_not_unlock_them(self, client, enforced):
        # A worker token must not be mistaken for owner authority.
        for path in ("/api/queue", "/api/employees"):
            assert client.get(path, headers=_hdr()).status_code == 401, path


class TestRolloutFlag:
    def test_disabled_lets_the_current_app_through(self, client, monkeypatch):
        """
        The shop floor runs a built bundle that does not send a token yet.
        With enforcement off those calls must still work, or a deploy would
        stop every worker mid-shift.
        """
        monkeypatch.setattr(config, "REQUIRE_WORKER_AUTH", False)
        assert client.get("/api/requisition/today-count").status_code != 401
