"""The dashboard's PTO tab: history of past time-off requests (approved, declined, revoked, waiting)."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import dashboard_auth
from main import app
import timeoff_access
import timeoff_testkit as kit

client = TestClient(app)
URL = "/api/dashboard/pto/requests-history"
NOW = datetime(2026, 10, 1, 9, 0, 0)


@pytest.fixture(autouse=True)
def seeded():
    kit.use_tracker_backend()
    app.dependency_overrides[dashboard_auth.require_dashboard] = lambda: {"allowed": True}
    yield
    app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)
    kit.release()


def _world():
    """ids: 1 James approved 2025, 2 Joyce declined 2026-03, 3 James revoked 2026-05, 4 Frank waiting 2026-11, 5 Joyce approved 2026-07."""
    b = timeoff_access.get_backend()
    r1 = b.create_request(kit.JAMES, "pto", [("2025-12-22", 8), ("2025-12-23", 8)], "Holiday", "James Dick")
    b.set_request_status(r1, "approved", "Boss", NOW)
    r2 = b.create_request(kit.JOYCE, "sick", [("2026-03-10", 8)], "Flu", "Joyce Mielcarek")
    b.set_request_status(r2, "declined", "Boss", NOW)
    r3 = b.create_request(kit.JAMES, "pto", [("2026-05-04", 8)], "Trip", "James Dick")
    b.set_request_status(r3, "approved", "Boss", NOW)
    b.revoke_days(r3, ["2026-05-04"], "James Dick", NOW, "plans changed")
    b.create_request(kit.FRANK, "pto", [("2026-11-16", 4)], "Dentist", "Frank Trevino")
    r5 = b.create_request(kit.JOYCE, "pto", [("2026-07-06", 8)], "Beach", "Joyce Mielcarek")
    b.set_request_status(r5, "approved", "Boss", NOW)
    timeoff_access.sync_cache()


def _ids(**params):
    d = client.get(URL, params=params).json()
    return [i["id"] for i in d["items"]]


def test_newest_first_with_all_the_columns():
    _world()
    d = client.get(URL).json()
    assert [i["id"] for i in d["items"]] == [4, 5, 3, 2, 1]          # newest FIRST DAY first, not newest id
    assert d["total"] == 5 and d["page"] == 1 and d["page_size"] == 50
    one = next(i for i in d["items"] if i["id"] == 1)
    assert one["employee"] == "James Dick" and one["type"] == "P.T.O." and one["status"] == "approved"
    assert one["first_day"] == "2025-12-22" and one["last_day"] == "2025-12-23" and one["hours"] == 16
    assert one["reason"] == "Holiday" and one["decided_by"] == "Boss" and one["created_at"]
    assert {"note", "decided_at", "revoked_hours", "days"} <= set(one)
    rev = next(i for i in d["items"] if i["id"] == 3)
    assert rev["status"] == "revoked" and "revoked" in rev["note"]


def test_filter_by_status():
    _world()
    assert _ids(status="approved") == [5, 1]
    assert _ids(status="declined") == [2]
    assert _ids(status="revoked") == [3]
    assert _ids(status="pending") == [4]
    assert _ids(status="all") == [4, 5, 3, 2, 1]


def test_bad_status_is_rejected():
    assert client.get(URL, params={"status": "bogus"}).status_code == 422


def test_filter_by_employee_substring_case_insensitive():
    _world()
    assert _ids(employee="jOyC") == [5, 2]
    assert _ids(employee="nobody") == []


def test_exact_employee_filter_is_not_a_substring_match():
    _world()
    assert _ids(employee_exact="Joyce Mielcarek") == [5, 2]
    assert _ids(employee_exact="joyce mielcarek") == [5, 2]           # case-insensitive
    assert _ids(employee_exact="Joyce") == []                         # exact, so a first name alone matches nothing
    assert _ids(employee_exact="James Dick", status="approved") == [1]
    assert _ids(employee_exact="Nobody") == []


def test_exact_filter_combines_with_dates_and_status():
    _world()
    assert _ids(employee_exact="James Dick", date_from="2026-01-01") == [3]
    assert _ids(employee_exact="Joyce Mielcarek", status="declined", year=2026) == [2]


def test_filter_by_year_and_date_range():
    _world()
    assert _ids(year=2025) == [1]
    assert _ids(year=2026) == [4, 5, 3, 2]
    assert _ids(date_from="2026-05-01", date_to="2026-07-31") == [5, 3]
    assert _ids(date_from="2026-07-01") == [4, 5]
    assert _ids(year=2025, date_from="2026-03-01", date_to="2026-03-31") == [2]      # explicit dates win over year
    assert client.get(URL, params={"date_from": "garbage"}).status_code == 422


def test_sorted_by_first_day_even_when_ids_are_out_of_order():
    """An importer adds old history AFTER 2026 requests, so old days get HIGHER ids: they must still list below current ones."""
    b = timeoff_access.get_backend()
    new = b.create_request(kit.JAMES, "pto", [("2026-10-05", 8)], "Now", "James Dick")             # lower id, recent day
    old = b.create_request(kit.JAMES, "pto", [("2019-03-04", 8)], "Imported", "James Dick")        # higher id, old day
    same_a = b.create_request(kit.JOYCE, "pto", [("2026-10-05", 8)], "Same day", "Joyce Mielcarek")  # same day as `new`, higher id
    for r in (new, old, same_a):
        b.set_request_status(r, "approved", "Boss", NOW)
    timeoff_access.sync_cache()
    assert old > new
    assert _ids() == [same_a, new, old]                               # ties on the day fall back to the higher id first
    assert _ids(page=1, page_size=1) == [same_a]


def test_paging():
    _world()
    d = client.get(URL, params={"page": 2, "page_size": 2}).json()
    assert [i["id"] for i in d["items"]] == [3, 2] and d["total"] == 5 and d["page"] == 2 and d["page_size"] == 2
    assert _ids(page=3, page_size=2) == [1]
    assert _ids(page=9, page_size=2) == []
    assert client.get(URL, params={"page": 0}).status_code == 422
    assert client.get(URL, params={"page_size": 201}).status_code == 422


def test_waiting_only_world_still_works():
    b = timeoff_access.get_backend()
    b.create_request(kit.JAMES, "pto", [("2026-10-19", 4)], "Dentist", "James Dick")
    timeoff_access.sync_cache()
    d = client.get(URL).json()
    assert d["total"] == 1 and d["items"][0]["status"] == "pending" and d["items"][0]["decided_by"] == ""


def test_empty_world():
    d = client.get(URL).json()
    assert d["items"] == [] and d["total"] == 0


def test_needs_the_dashboard_login(monkeypatch):
    app.dependency_overrides.pop(dashboard_auth.require_dashboard, None)
    monkeypatch.setattr(dashboard_auth, "auth_state", lambda request: {"allowed": False, "unprotected": False})
    assert client.get(URL).status_code in (401, 403)


# ── the dashboard's Timesheets > Time-off requests view ──────────────────────

TOR_IDS = ["ts-view-timeoff", "tor-worker", "tor-from", "tor-to", "tor-status", "tor-clear", "torTable", "tor-rows",
           "tor-empty", "tor-prev", "tor-next", "tor-page", "tor-count"]


@pytest.fixture(scope="module")
def dashboard_page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


@pytest.mark.parametrize("element_id", TOR_IDS)
def test_time_off_requests_view_ids_are_in_the_page(dashboard_page, element_id):
    assert f'id="{element_id}"' in dashboard_page


def test_time_off_requests_chip_is_next_to_pto_in_the_chip_bar(dashboard_page):
    bar = dashboard_page[dashboard_page.index('class="toolbar ts-views"'):]
    bar = bar[:bar.index("</div>")]
    assert 'data-ts-view="timeoff">Time-off requests</button>' in bar
    assert bar.index('data-ts-view="pto"') < bar.index('data-ts-view="timeoff"') < bar.index('data-ts-view="handbook"')


def test_time_off_requests_view_is_wired_to_the_history_endpoint_and_the_decide_handler(dashboard_page):
    assert '"timeoff", "handbook"' in dashboard_page                                  # switchTsView hides/shows it with the others
    assert 'if (view === "timeoff") loadTimeoffRequests();' in dashboard_page
    assert "employee_exact" in dashboard_page and "/api/dashboard/pto/requests-history?" in dashboard_page
    assert "timeoff: loadTimeoffRequests" in dashboard_page                           # the 20 second live refresh
    for col in ("Worker", "Type", "Days", "Hours", "Status", "Asked on", "Decided by", "Reason"):
        assert f"<th>{col}</th>" in dashboard_page or f'<th style="text-align:right;">{col}</th>' in dashboard_page, col
    assert "Clear filters" in dashboard_page
    # Approve/Decline reuse the PTO tab's endpoints through its document-level [data-pto-decide] handler
    assert 'btn.setAttribute("data-pto-decide", b[0])' in dashboard_page and "/api/dashboard/pto/requests/" in dashboard_page
