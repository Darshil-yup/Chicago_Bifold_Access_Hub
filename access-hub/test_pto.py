"""The worker PTO page: balances come from Access (T_Timeoff_*), through the Hub's cache, and match the PTO Tracker."""
from datetime import date

import pytest

import timeoff_access
import timeoff_testkit as kit
from Timesheet import db as tdb, pto

TODAY = date(2026, 10, 13)   # the day the workbook was captured


@pytest.fixture(autouse=True)
def access():
    kit.use_tracker_backend()
    yield
    kit.release()


@pytest.mark.parametrize("name,available,used,remaining", [
    ("Frank Trevino", 31.96, 31.96, 0.0),      # workbook: AA3 31.96, AB3 31.96, AC3 0
    ("Joyce Mielcarek", 4.57, 4.0, 0.57),      # AA4 4.565, AB4 4, AC4 0.565
    ("James Dick", 23.86, 15.5, 8.36),
])
def test_pto_balances_match_the_workbook(name, available, used, remaining):
    b = pto.balances(name, TODAY)
    assert b["pto"]["available"] == pytest.approx(available, abs=0.01)
    assert b["pto"]["used"] == pytest.approx(used, abs=0.01)
    assert b["pto"]["remaining"] == pytest.approx(remaining, abs=0.01)


def test_sick_leave_and_authorized_absence_match():
    joyce = pto.balances("Joyce Mielcarek", TODAY)
    assert (joyce["sick"]["allowed"], joyce["sick"]["used"], joyce["sick"]["remaining"]) == (16, 11, 5)
    # name match ignores case; the 31 Dec 2025 day is last year's by the calendar, so it is not in 2026's total
    assert pto.balances("frank trevino", TODAY)["authorized_absence"]["used"] == 0.0
    assert pto.balances("James Dick", TODAY)["authorized_absence"]["used"] == pytest.approx(14.0)


def test_new_hire_is_not_yet_eligible_for_pto():
    b = pto.balances("Jordan Ferrel", TODAY)
    assert b["pto"]["yearly_entitlement"] == 0 and not b["eligibility"]["pto"]["eligible"]
    assert b["eligibility"]["pto"]["from"] == "2028-01-01"
    assert b["eligibility"]["sick"]["eligible"] and b["sick"]["allowed"] == 16


def test_person_not_in_access_has_no_page():
    assert pto.balances("Someone Else", TODAY) is None


def test_an_approved_day_added_in_access_counts_at_once_after_a_refresh():
    backend = timeoff_access.get_backend()
    backend.logs.append({"access_id": 999, "contact_id": kit.JAMES, "absence": "Approved", "type": "PTO", "day": "2026-10-16",
                         "hours": 2.0, "notes": "", "status": "approved", "request_id": None, "approved_by": "", "approval_date": None})
    assert pto.balances("James Dick", TODAY)["pto"]["used"] == pytest.approx(15.5)        # cache not refreshed yet
    timeoff_access.sync_cache()
    assert pto.balances("James Dick", TODAY)["pto"]["used"] == pytest.approx(17.5)


def test_manager_and_worker_see_the_same_hours_when_the_roster_name_differs_from_the_login():
    """Timesheet hours are stored under the login name; the manager's tab looks the person up by the Access roster name."""
    kit.add_login("Jim D", contact_id=kit.JAMES)          # James Dick's login is "Jim D"; the roster says "James Dick"
    c = tdb.get_connection()
    with c:   # Wed 14 Oct 2026: 6 h worked, after the 13 Oct "counted from" date
        c.execute("INSERT INTO entries (id,employee,job,service_item,notes,sun,mon,tue,wed,thu,fri,sat,total,week_start,week_no,year,status,created_at,updated_at) "
                  "VALUES ('b','Jim D','Some Job','Fab','',0,0,0,6,0,0,0,6,'2026-10-11',42,2026,'','x','x')")
    c.close()
    worker = pto.balances("Jim D", TODAY)["pto"]
    manager = pto.balances("James Dick", TODAY)["pto"]
    assert worker["hours_worked"] == pytest.approx(1560.0)
    assert manager == worker


def test_changing_a_balance_in_access_changes_the_page():
    backend = timeoff_access.get_backend()
    for b in backend.balances:
        if b["contact_id"] == kit.JAMES:
            b["beginning"] = 10.0                     # the client edits the carried-forward hours in Access
    timeoff_access.sync_cache()
    b = pto.balances("James Dick", TODAY)
    assert b["pto"]["carry_over"] == 10 and b["pto"]["remaining"] == pytest.approx(10 + 23.31 - 15.5, abs=0.01)


def test_hours_worked_after_the_counted_from_date_raise_the_earned_pto():
    c = tdb.get_connection()
    with c:   # Wed 14 Oct 2026: 6 h worked, after the 13 Oct "counted from" date
        c.execute("INSERT INTO entries (id,employee,job,service_item,notes,sun,mon,tue,wed,thu,fri,sat,total,week_start,week_no,year,status,created_at,updated_at) "
                  "VALUES ('b','James Dick','Some Job','Fab','',0,0,0,6,0,0,0,6,'2026-10-11',42,2026,'','x','x')")
    c.close()
    assert pto.balances("James Dick", TODAY)["pto"]["hours_worked"] == pytest.approx(1560.0)


def test_the_rules_come_from_the_policy_table():
    backend = timeoff_access.get_backend()
    backend.policy = {"Sick_Hours_Per_Year": {"value": 24.0, "text": None}, "PTO_Hours_Per_Year_Of_Service": {"value": 12.0, "text": None}}
    timeoff_access.sync_cache()
    james = pto.balances("James Dick", TODAY)
    assert james["sick"]["allowed"] == 24 and james["pto"]["yearly_entitlement"] == 36        # 3 full years x 12


@pytest.mark.parametrize("login,full", [
    ("Emanuel", "Emanuel H Ivy"), ("Joyce", "Joyce Mielcarek"), ("Chris", "Christopher Lentowski"),
    ("James", "James Dick"), ("Frank T.", "Frank Trevino"),
])
def test_short_timesheet_logins_find_their_person(login, full):
    assert pto.balances(login, TODAY)["employee"] == full


def test_a_login_linked_to_a_contact_in_access_is_found_even_if_the_names_differ():
    kit.add_login("Jordon", contact_id=kit.JORDAN)                      # employees.contact_id -> T_Contacts.ID
    assert pto.balances("Jordon", TODAY)["employee"] == "Jordan Ferrel"


def test_unknown_or_ambiguous_login_gets_nothing():
    assert pto.balances("Sergio", TODAY) is None
    assert pto.balances("Jo", TODAY) is None            # too short to guess
    c = tdb.get_connection()
    with c:
        c.execute("INSERT INTO pto_staff (name_key, contact_id, name, hire_date) VALUES ('joyce other', 2000, 'Joyce Other', '2020-01-01')")
    c.close()
    assert pto.balances("Joyce", TODAY) is None         # two Joyces: do not guess


def test_nothing_is_loaded_when_access_has_no_time_off_tables():
    class NoTables:
        def read_snapshot(self):
            raise timeoff_access.TimeOffUnavailable("no tables")
    timeoff_access.set_backend(NoTables())
    assert timeoff_access.sync_cache() is None                         # the cache is left as it was
    assert pto.balances("James Dick", TODAY) is not None


def test_pto_endpoint_pins_a_worker_to_themselves():
    from fastapi.testclient import TestClient
    from main import app
    from Timesheet import auth
    kit.add_login("James Dick")
    kit.add_login("Frank Trevino")
    client = TestClient(app)
    h = {"Authorization": "Bearer " + auth.make_token("James Dick", "employee")}
    assert client.get("/api/timesheet/pto", headers=h).json()["employee"] == "James Dick"
    assert client.get("/api/timesheet/pto?employee=Frank Trevino", headers=h).status_code == 403
    assert client.get("/api/timesheet/pto").status_code == 401
