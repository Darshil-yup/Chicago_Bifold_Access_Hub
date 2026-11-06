"""The workers' PIN and active flag follow their contact in Access, and the other way round; the side that changed wins."""
import pytest

import employees_access as ea
import timeoff_testkit as kit
from Timesheet import auth, db as tdb

CID = 987654
NAME = "Pia Pinsync"


def _emp():
    c = tdb.get_connection()
    try:
        return dict(c.execute("SELECT emp_id, name, pin, pin_hash, active, contact_id FROM employees WHERE name = ?", (NAME,)).fetchone())
    finally:
        c.close()


def _set(pin=None, active=1, contact=CID):
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE name = ?", (NAME,))
        c.execute("INSERT INTO employees (emp_id, name, role, pin, pin_hash, active, contact_id) VALUES ('PS1', ?, 'employee', ?, ?, ?, ?)",
                  (NAME, pin, auth.hash_secret(pin) if pin else None, active, contact))
        c.execute("DELETE FROM employees_sync WHERE emp_id = 'PS1'") if c.execute("SELECT 1 FROM sqlite_master WHERE name='employees_sync'").fetchone() else None
    c.close()


def _edit_hub(**kw):
    c = tdb.get_connection()
    with c:
        for k, v in kw.items():
            c.execute(f"UPDATE employees SET {k} = ? WHERE name = ?", (v, NAME))
            if k == "pin":
                c.execute("UPDATE employees SET pin_hash = ? WHERE name = ?", (auth.hash_secret(v), NAME))
    c.close()


@pytest.fixture(autouse=True)
def setup():
    yield
    ea.set_backend(None)
    c = tdb.get_connection()
    with c:
        c.execute("DELETE FROM employees WHERE emp_id = 'PS1'")
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='employees_sync'").fetchone():
            c.execute("DELETE FROM employees_sync WHERE emp_id = 'PS1'")
    c.close()


def _use(password=None, active=True):
    be = ea.MemoryBackend({CID: {"password": password, "active": active}})
    ea.set_backend(be)
    return be


def test_a_pin_the_hub_has_fills_an_empty_password_in_access():
    _set(pin="4321"); be = _use(None)
    res = ea.sync_cache()
    assert be.contacts[CID]["password"] == "4321" and res["pushed"] == 1


def test_a_four_digit_password_in_access_becomes_the_workers_pin():
    _set(pin=None); _use("5566")
    ea.sync_cache()
    e = _emp()
    assert e["pin"] == "5566" and auth.verify_secret("5566", e["pin_hash"])


def test_a_pin_changed_in_the_hub_reaches_access_afterwards():
    _set(pin="1111"); be = _use("1111")
    ea.sync_cache()
    _edit_hub(pin="2222")
    ea.sync_cache()
    assert be.contacts[CID]["password"] == "2222"


def test_a_password_changed_in_access_reaches_the_hub_afterwards():
    _set(pin="1111"); be = _use("1111")
    ea.sync_cache()
    be.contacts[CID]["password"] = "3333"
    ea.sync_cache()
    e = _emp()
    assert e["pin"] == "3333" and auth.verify_secret("3333", e["pin_hash"]) and not auth.verify_secret("1111", e["pin_hash"])


def test_when_both_changed_access_wins_and_the_clash_is_counted():
    _set(pin="1111"); be = _use("1111")
    ea.sync_cache()
    _edit_hub(pin="2222"); be.contacts[CID]["password"] = "3333"
    res = ea.sync_cache()
    assert _emp()["pin"] == "3333" and res["conflicts"] == 1 and be.contacts[CID]["password"] == "3333"


def test_an_old_style_access_password_is_never_copied_or_overwritten():
    _set(pin="4321"); be = _use("FT1234")
    res = ea.sync_cache()
    assert be.contacts[CID]["password"] == "FT1234" and _emp()["pin"] == "4321" and res["not_pin"] == 1
    ea.sync_cache()
    assert be.contacts[CID]["password"] == "FT1234"                                  # still left alone on the next refresh
    _edit_hub(pin="7777")
    ea.sync_cache()
    assert be.contacts[CID]["password"] == "7777"                                    # until the PIN is changed on purpose in the Hub


def test_marking_someone_inactive_in_the_hub_reaches_access_and_back():
    _set(pin="4321", active=1); be = _use("4321", active=True)
    ea.sync_cache()
    _edit_hub(active=0)
    ea.sync_cache()
    assert be.contacts[CID]["active"] is False
    be.contacts[CID]["active"] = True
    ea.sync_cache()
    assert _emp()["active"] == 1


def test_first_time_inactive_wins_either_way():
    _set(pin="4321", active=1); be = _use("4321", active=False)
    ea.sync_cache()
    assert _emp()["active"] == 0
    _set(pin="4321", active=0); be = _use("4321", active=True)
    ea.sync_cache()
    assert be.contacts[CID]["active"] is False


def test_one_contact_with_two_logins_is_left_alone():
    _set(pin="4321")
    c = tdb.get_connection()
    with c:
        c.execute("INSERT OR REPLACE INTO employees (emp_id, name, role, pin, pin_hash, active, contact_id) VALUES ('PS2', 'Pia Twin', 'employee', '9999', ?, 1, ?)", (auth.hash_secret("9999"), CID))
    c.close()
    be = _use("1234")
    try:
        res = ea.sync_cache()
        assert res["checked"] == 0 and be.contacts[CID]["password"] == "1234" and res["shared_contacts"][0]["contact_id"] == CID
    finally:
        c = tdb.get_connection()
        with c:
            c.execute("DELETE FROM employees WHERE emp_id = 'PS2'")
        c.close()


def test_a_worker_with_no_contact_and_access_down_change_nothing():
    _set(pin="4321", contact=None); be = _use(None)
    assert ea.sync_cache()["checked"] == 0
    _set(pin="4321"); be = _use(None); be.down = True
    assert ea.sync_cache() is None and _emp()["pin"] == "4321"


# ── names, and a PIN typed straight into the table ──────────────────────────

def _use_named(first="Pia", last="Pinsync", password=None):
    be = ea.MemoryBackend({CID: {"password": password, "active": True, "first": first, "last": last}})
    ea.set_backend(be)
    return be


def test_a_pin_typed_straight_into_the_hub_table_reaches_access_and_signs_in():
    _set(pin="1111"); be = _use_named(password="1111")
    ea.sync_cache()
    c = tdb.get_connection()
    with c:
        c.execute("UPDATE employees SET pin = '2222' WHERE name = ?", (NAME,))          # as done in a database browser: pin_hash left behind
    c.close()
    ea.sync_cache()
    assert be.contacts[CID]["password"] == "2222"
    assert auth.verify_secret("2222", _emp()["pin_hash"])                               # the sign-in copy followed


def test_a_rename_in_the_hub_changes_the_contact_name_in_access():
    _set(pin="1111"); be = _use_named(password="1111")
    ea.sync_cache()
    c = tdb.get_connection()
    with c:
        c.execute("UPDATE employees SET name = 'Pia Renamed' WHERE name = ?", (NAME,))
    c.close()
    res = ea.sync_cache()
    assert (be.contacts[CID]["first"], be.contacts[CID]["last"]) == ("Pia", "Renamed") and res["renamed"] == 1
    c = tdb.get_connection(); c.execute("UPDATE employees SET name = ? WHERE name = 'Pia Renamed'", (NAME,)); c.commit(); c.close()


def test_a_rename_in_access_changes_the_hub_name_and_the_old_hours_follow():
    _set(pin="1111"); be = _use_named(password="1111")
    ea.sync_cache()
    c = tdb.get_connection()
    with c:
        c.execute("INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, week_start, week_no, year, status, created_at, updated_at) "
                  "VALUES ('PSX1', ?, 'Overhead', 'Shop Work', '', 0,1,0,0,0,0,0, 1, '2026-10-04', 41, 2026, '', 'x', 'x')", (NAME,))
    c.close()
    be.contacts[CID]["last"] = "Newname"
    ea.sync_cache()
    c = tdb.get_connection()
    try:
        assert c.execute("SELECT name FROM employees WHERE emp_id = 'PS1'").fetchone()[0] == "Pia Newname"
        assert c.execute("SELECT employee FROM entries WHERE id = 'PSX1'").fetchone()[0] == "Pia Newname"
    finally:
        c.execute("DELETE FROM entries WHERE id = 'PSX1'"); c.commit(); c.close()


def _hub_name(emp_id="PS1"):
    c = tdb.get_connection()
    try:
        return c.execute("SELECT name FROM employees WHERE emp_id = ?", (emp_id,)).fetchone()[0]
    finally:
        c.close()


def test_two_different_names_are_made_equal_the_first_time_and_the_history_follows():
    _set(pin="1111"); be = _use_named(first="Pia", last="Different", password="1111")
    c = tdb.get_connection()
    with c:
        c.execute("INSERT INTO entries (id, employee, job, service_item, notes, sun, mon, tue, wed, thu, fri, sat, total, week_start, week_no, year, status, created_at, updated_at) "
                  "VALUES ('PSX2', ?, 'Overhead', 'Shop Work', '', 0,1,0,0,0,0,0, 1, '2026-10-04', 41, 2026, '', 'x', 'x')", (NAME,))
    c.close()
    try:
        res = ea.sync_cache()
        assert _hub_name() == "Pia Different" and be.contacts[CID]["last"] == "Different" and res["renamed"] == 1      # Access is the record
        c = tdb.get_connection()
        try:
            assert c.execute("SELECT employee FROM entries WHERE id = 'PSX2'").fetchone()[0] == "Pia Different"
        finally:
            c.close()
        assert ea.sync_cache()["renamed"] == 0                                                                  # and it stays that way
    finally:
        c = tdb.get_connection(); c.execute("DELETE FROM entries WHERE id = 'PSX2'"); c.commit(); c.close()


def test_a_difference_that_was_already_there_before_is_also_made_equal():
    _set(pin="1111"); _use_named(first="Pia", last="Pinsync", password="1111")
    ea.sync_cache()                                                      # remembered
    c = tdb.get_connection()
    with c:                                                              # as after an older version: both sides remembered as they are, and they differ
        c.execute("UPDATE employees_sync SET name_seen = 'Pia Old', access_name_seen = 'Pia Pinsync' WHERE emp_id = 'PS1'")
        c.execute("UPDATE employees SET name = 'Pia Old' WHERE emp_id = 'PS1'")
    c.close()
    assert ea.sync_cache()["renamed"] == 1 and _hub_name() == "Pia Pinsync"


def test_a_worker_that_cannot_take_the_access_name_is_left_alone_and_reported_once(caplog):
    _set(pin="1111"); _use_named(first="Pia", last="Taken", password="1111")
    c = tdb.get_connection()
    with c:
        c.execute("INSERT INTO employees (emp_id, name, role, active) VALUES ('PS2', 'Pia Taken', 'employee', 1)")
    c.close()
    try:
        ea._warned.clear()
        res = ea.sync_cache()
        assert _hub_name() == NAME and res["renamed"] == 0
        assert res["name_clashes"] == [{"worker": NAME, "access_name": "Pia Taken", "contact_id": CID}]
        caplog.clear()
        ea.sync_cache()
        assert not [r for r in caplog.records if "cannot take the Access name" in r.getMessage()]                # logged the first time only
    finally:
        c = tdb.get_connection(); c.execute("DELETE FROM employees WHERE emp_id = 'PS2'"); c.commit(); c.close()
