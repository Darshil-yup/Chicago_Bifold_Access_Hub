"""A job or service item that is not on the worker app's lists must be refused.

Why it matters: the Access writer creates a missing job as a new contact in the
client's contact list, so an unchecked typo would put a junk record into their
company database.
"""
from datetime import date

import pytest

from Timesheet import auth, db as tdb, timesheets

WEEK = date(2026, 9, 27)  # a Sunday


@pytest.fixture()
def seeded(tmp_path, monkeypatch):
    path = str(tmp_path / "timesheet.db")
    monkeypatch.setattr(tdb, "DB_PATH", path)
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    with conn:
        conn.execute("INSERT INTO employees (emp_id, name, pin_hash, role, active) VALUES ('CL','Chris',?, 'employee',1)",
                     (auth.hash_secret("8026"),))
        conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) "
                     "VALUES (14,'D&M','Overhead','D&M: Overhead','OVHD',1)")
        conn.execute("INSERT INTO service_items (type, item, position) VALUES ('OVHD','Shop Work',0)")
        conn.execute("INSERT INTO service_items (type, item, position) VALUES ('FAB','Cutting',0)")
    conn.close()


def _row(**kw):
    return {"id": "", "job": "Overhead", "service_item": "Shop Work", "notes": "", "status": "", "mon": 4, **kw}


def test_a_listed_job_and_item_saves(seeded):
    timesheets.save_week("Chris", WEEK, [_row()])


def test_an_unknown_job_is_refused_with_a_message_for_that_row(seeded):
    with pytest.raises(timesheets.ValidationError) as e:
        timesheets.save_week("Chris", WEEK, [_row(), _row(job="Totaly Mispelled Job", notes="b")])
    assert list(e.value.rows) == [1] and "Unknown job" in e.value.rows[1]


def test_an_item_from_another_job_type_is_refused(seeded):
    with pytest.raises(timesheets.ValidationError) as e:
        timesheets.save_week("Chris", WEEK, [_row(service_item="Cutting")])
    assert "not a service item for Overhead" in e.value.rows[0]


def test_nothing_is_saved_when_any_row_is_refused(seeded):
    with pytest.raises(timesheets.ValidationError):
        timesheets.save_week("Chris", WEEK, [_row(), _row(job="Nope", notes="b")])
    assert timesheets.load_week("Chris", WEEK)["rows"] == []


def test_an_already_saved_line_with_a_retired_job_can_still_be_resaved(seeded):
    timesheets.save_week("Chris", WEEK, [_row()])
    conn = tdb.get_connection()
    with conn:
        conn.execute("DELETE FROM jobs WHERE job_name = 'Overhead'")   # the job is retired later
    conn.close()
    saved = timesheets.load_week("Chris", WEEK)["rows"][0]
    saved["mon"] = 6                                                   # an admin corrects the hours
    timesheets.save_week("Chris", WEEK, [saved])
    assert timesheets.load_week("Chris", WEEK)["rows"][0]["mon"] == 6
