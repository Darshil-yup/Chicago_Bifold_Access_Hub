"""
Tests for write_timesheet_transaction and the two timesheet resolvers.

The payload-shape tests are hermetic: write_timesheet_transaction validates the
employee, the entries list and the week date *before* it opens a connection, so
those paths never touch Access. Anything that needs a real .accdb carries the
`access` marker and is deselected by default (see pyproject.toml).
"""
import datetime as dt

import pytest

from sync_writer import write_timesheet_transaction

# Jobs are named, not numbered: T_TimeSheetDetails.Project_ID points at
# T_Contacts, and the worker app sends the job NAME as it appears in the
# workbook. These two exist in the client's contact list as Job-Location rows.
GOOD_PAYLOAD = {
    "employee": "Hector I Hernandez",
    "week_start": "2026-09-06",
    "notes": "TEST_TIMESHEET_WRITER",
    "entries": [
        {"job": "Overhead", "service_item": "Assembly", "mon": 3, "tue": 5, "wed": 6},
        {"job": "Administrative", "service_item": "Drawing Review", "thu": 7.5,
         "status": "Bank", "paid_hours": 3.25},
    ],
}


def _payload(**overrides):
    p = {k: (v.copy() if isinstance(v, list) else v) for k, v in GOOD_PAYLOAD.items()}
    p.update(overrides)
    return p


# --------------------------------------------------------------------------
# Hermetic: rejected before any connection is opened
# --------------------------------------------------------------------------

def test_missing_employee_is_rejected_without_touching_access():
    res = write_timesheet_transaction(_payload(employee=None))
    assert res["success"] is False
    assert res["reason"] == "unresolved_fields"
    assert "employee is required" in res["details"]


def test_entries_must_be_a_non_empty_list():
    for bad in ([], None, "not a list", {}):
        res = write_timesheet_transaction(_payload(entries=bad))
        assert res["success"] is False, bad
        assert res["reason"] == "invalid_payload"


def test_unparseable_week_start_is_rejected():
    res = write_timesheet_transaction(_payload(week_start="not-a-date"))
    assert res["success"] is False
    assert res["reason"] == "invalid_payload"
    assert "week_start" in res["details"][0]


# --------------------------------------------------------------------------
# Hermetic: the week key uses Excel WEEKNUM, not the ISO week
# --------------------------------------------------------------------------

def test_week_key_matches_the_convention_already_in_access():
    """
    The rows already in T_TimeSheetList prove the convention: Wk_St_Date
    2023-02-12 is stored as week 7 and 2023-02-19 as week 8. isocalendar()
    would report 6 and 7 for those same Sundays, so ISO weeks would mis-key
    roughly a third of the year. Guarding the helper the writer relies on.
    """
    from Timesheet.weeks import week_number

    assert week_number(dt.date(2023, 2, 12)) == 7
    assert week_number(dt.date(2023, 2, 19)) == 8
    # The week the Access form screenshot shows: Week-37, 06-09-2026.
    assert week_number(dt.date(2026, 9, 6)) == 37
    # ISO would disagree on all three - that's the whole point.
    assert dt.date(2023, 2, 19).isocalendar()[1] == 7


def test_week_start_is_normalised_to_its_sunday():
    """Any day in the week must key to the same Sunday-based week."""
    from Timesheet.weeks import week_start

    sunday = dt.date(2026, 9, 6)
    for offset in range(7):
        assert week_start(sunday + dt.timedelta(days=offset)) == sunday


# --------------------------------------------------------------------------
# Real Access round-trip
# --------------------------------------------------------------------------

@pytest.mark.access
def test_write_then_resave_replaces_the_week_instead_of_appending():
    """
    A timesheet week is edited repeatedly. If the writer appended, every save
    would multiply the week's hours - the single worst failure mode here.
    """
    from access_bridge_test import get_connection

    conn = get_connection()
    cur = conn.cursor()

    def detail_count(key):
        c = conn.cursor()
        n = c.execute(
            "SELECT COUNT(*) FROM T_TimeSheetDetails WHERE EmpID_YY_WK = ?", (key,)
        ).fetchval()
        c.close()
        return n

    first = write_timesheet_transaction(_payload(), shared_conn=conn)
    assert first["success"] is True, first
    key = first["timesheet_key"]
    try:
        assert detail_count(key) == 2

        edited = _payload()
        edited["entries"] = [dict(e) for e in GOOD_PAYLOAD["entries"]]
        edited["entries"][0]["mon"] = 4
        again = write_timesheet_transaction(edited, shared_conn=conn)

        assert again["success"] is True
        assert again["replaced"] is True
        assert detail_count(key) == 2, "re-saving a week must not add rows"

        c = conn.cursor()
        row = c.execute(
            "SELECT Time_Monday, Activity_Total FROM T_TimeSheetDetails "
            "WHERE EmpID_YY_WK = ? ORDER BY ID", (key,)
        ).fetchone()
        c.close()
        assert row[0] == 4.0
        # Activity_Total is recomputed from the day columns, never trusted from
        # the payload - existing Access rows disagree with their own days.
        assert row[1] == 15.0
    finally:
        cur.execute("DELETE FROM T_TimeSheetDetails WHERE EmpID_YY_WK = ?", (key,))
        cur.execute("DELETE FROM T_TimeSheetList WHERE EmpID_YY_WK = ?", (key,))
        cur.close()
        conn.close()


@pytest.mark.access
def test_fractional_hours_and_bank_status_round_trip():
    """The reason migration 001 widened these columns to DOUBLE."""
    from access_bridge_test import get_connection

    conn = get_connection()
    res = write_timesheet_transaction(_payload(), shared_conn=conn)
    assert res["success"] is True, res
    key = res["timesheet_key"]
    try:
        c = conn.cursor()
        row = c.execute(
            "SELECT Time_Thursday, Activity_Total, Status, Paid_Hours "
            "FROM T_TimeSheetDetails WHERE EmpID_YY_WK = ? ORDER BY ID", (key,)
        ).fetchall()[1]
        c.close()
        assert row[0] == 7.5, "INTEGER columns would have truncated this"
        assert row[1] == 7.5
        assert row[2] == "Bank"
        assert row[3] == 3.25
    finally:
        c = conn.cursor()
        c.execute("DELETE FROM T_TimeSheetDetails WHERE EmpID_YY_WK = ?", (key,))
        c.execute("DELETE FROM T_TimeSheetList WHERE EmpID_YY_WK = ?", (key,))
        c.close()
        conn.close()


@pytest.mark.access
def test_unresolvable_payload_writes_nothing_and_reports_every_failure():
    from access_bridge_test import get_connection

    conn = get_connection()
    c = conn.cursor()
    before = (
        c.execute("SELECT COUNT(*) FROM T_TimeSheetList").fetchval(),
        c.execute("SELECT COUNT(*) FROM T_TimeSheetDetails").fetchval(),
    )
    c.close()

    res = write_timesheet_transaction(
        {"employee": "Ghost Person", "week_start": "2026-09-06",
         "entries": [{"job": "No Such Job At All", "service_item": "No Such Item"}]},
        shared_conn=conn,
    )
    assert res["success"] is False
    assert res["reason"] == "unresolved_fields"
    # All three failures reported at once, not just the first - an owner fixing
    # a stuck row should see everything wrong with it in one pass.
    assert len(res["details"]) == 3

    c = conn.cursor()
    after = (
        c.execute("SELECT COUNT(*) FROM T_TimeSheetList").fetchval(),
        c.execute("SELECT COUNT(*) FROM T_TimeSheetDetails").fetchval(),
    )
    c.close()
    conn.close()
    assert before == after, "a rejected payload must not write anything"


@pytest.mark.access
def test_employee_id_resolves_against_contacts_not_appusers():
    """
    T_AppUsers.UserID is 1, 2, 3 while the timesheet tables carry contact IDs
    in the 2000s. Using resolve_user_id here would file hours against the wrong
    person, silently.
    """
    from access_bridge_test import get_connection
    from resolvers import resolve_employee_id, resolve_user_id

    conn = get_connection()
    try:
        assert resolve_employee_id("Hector I Hernandez", conn=conn) == 2043
        # Same string against the app-user table must not accidentally match.
        assert resolve_user_id("Hector I Hernandez", conn=conn) is None
        # Middle initial is optional.
        assert resolve_employee_id("Hector Hernandez", conn=conn) == 2043
        assert resolve_employee_id("Nobody At All", conn=conn) is None
    finally:
        conn.close()


@pytest.mark.access
def test_service_item_resolver():
    from access_bridge_test import get_connection
    from resolvers import resolve_service_item_id

    conn = get_connection()
    try:
        assert resolve_service_item_id("Assembly", conn=conn) == 9
        assert resolve_service_item_id("  Assembly  ", conn=conn) == 9
        assert resolve_service_item_id("Not A Service Item", conn=conn) is None
        assert resolve_service_item_id("", conn=conn) is None
    finally:
        conn.close()


class TestPreviewAgreesWithWriter:
    """
    The console shows a dry-run preview beside every pending row. If it
    disagrees with the writer it sends the owner to fix the wrong thing.

    It did: timesheets had no preview branch at all, so they fell through to a
    generic fallback that resolved the employee against T_AppUsers and reported
    "user_id" unresolved — a field the timesheet writer never looks at — under
    a target table ("T_Timesheet") that does not exist.
    """

    @pytest.mark.access
    def test_preview_predicts_success_for_a_payload_that_writes(self):
        import json
        from access_bridge_test import get_connection
        from sync_preview import preview_transaction

        payload = _payload()
        conn = get_connection()
        try:
            pre = preview_transaction("timesheet", json.dumps(payload), employee_name=None)
            assert pre["target_table"] == "T_TimeSheetDetails"
            assert pre["would_succeed"] is True, pre["unresolved_fields"]

            res = write_timesheet_transaction(payload, shared_conn=conn)
            assert res["success"] is True, res
            key = res["timesheet_key"]
            c = conn.cursor()
            c.execute("DELETE FROM T_TimeSheetDetails WHERE EmpID_YY_WK = ?", (key,))
            c.execute("DELETE FROM T_TimeSheetList WHERE EmpID_YY_WK = ?", (key,))
            c.close()
        finally:
            conn.close()

    @pytest.mark.access
    def test_preview_predicts_failure_for_a_payload_that_does_not_write(self):
        import json
        from access_bridge_test import get_connection
        from sync_preview import preview_transaction

        payload = {
            "employee": "Nobody At All", "employee_contact_id": None,
            "week_start": "2026-09-06",
            "entries": [{"job": "No Such Job", "service_item": "No Such Item", "mon": 8}],
        }
        pre = preview_transaction("timesheet", json.dumps(payload), employee_name=None)
        assert pre["would_succeed"] is False
        # It must name the fields the WRITER checks, not user_id.
        assert "employee_contact_id" in pre["unresolved_fields"]
        assert "user_id" not in pre["unresolved_fields"]

        conn = get_connection()
        try:
            res = write_timesheet_transaction(payload, shared_conn=conn)
            assert res["success"] is False
        finally:
            conn.close()


class TestParkedRowsAreRecheckedNotFrozen:
    """
    A week parks in needs_review for reasons that are fixed OUTSIDE its payload
    — a contact added in Access, a job created, an alias added to
    service_item_aliases.json. The console used to display the error text
    frozen at the last attempt, so once the client fixed one cause the owner
    was still being told to fix it, and the blockers that genuinely remained
    were buried in text that was no longer true.

    Real instance: ten parked weeks told the owner "service item 'Shop Work'
    does not exist in the Access timesheet list" after migration 004 had
    already added it as a real T_TimeSheetServiceItems row.
    """

    @pytest.mark.access
    def test_preview_reflects_a_service_item_added_after_the_row_parked(self):
        import json
        from sync_preview import preview_transaction

        # 'Shop Work' had no Access service item until migrations/004 added it
        # (confirmed against the workbook's real FAB/OVHD/ADM/PTO tables, not
        # guessed). A payload using it must preview clean now.
        payload = {
            "employee": "Hector I Hernandez", "week_start": "2026-09-06",
            "entries": [{"job": "Overhead", "service_item": "Shop Work", "mon": 8}],
        }
        pre = preview_transaction("timesheet", json.dumps(payload), employee_name=None)
        assert pre["would_succeed"] is True, pre["blockers"]
        assert pre["blockers"] == []

    @pytest.mark.access
    def test_blockers_are_sentences_naming_only_what_still_fails(self):
        import json
        from sync_preview import preview_transaction

        payload = {
            "employee": "Hector I Hernandez", "week_start": "2026-09-06",
            "entries": [
                {"job": "Overhead", "service_item": "Shop Work", "mon": 8},
                {"job": "No Such Job At All", "service_item": "Assembly", "tue": 8},
            ],
        }
        pre = preview_transaction("timesheet", json.dumps(payload), employee_name=None)
        assert pre["would_succeed"] is False
        # Exactly one blocker: the job. The resolvable line must not appear.
        assert len(pre["blockers"]) == 1, pre["blockers"]
        assert "No Such Job At All" in pre["blockers"][0]
        assert "Shop Work" not in pre["blockers"][0]


class TestEmployeeMappingUnblocksQueuedRows:
    """
    Workbook names are nicknames, so a queued payload froze
    employee_contact_id=null and the name alone can never match T_Contacts.
    Consulting the owner-confirmed mapping at resolve time is what lets Retry
    succeed once the person is linked — otherwise linking them in Access fixes
    nothing for the weeks already sitting in the queue.
    """

    @pytest.mark.access
    def test_nickname_resolves_through_the_mapping_but_never_by_guessing(self):
        from access_bridge_test import get_connection
        from resolvers import resolve_employee_id, resolve_employee_contact_id

        conn = get_connection()
        try:
            # 'Les' is Leslie T Gibbs, recorded by migration 003. The name
            # lookup cannot and must not find that on its own.
            assert resolve_employee_id("Les", conn=conn) is None
            assert resolve_employee_contact_id("Les", conn=conn) == 2047

            # 'Chris' is mapped too, by migration 005 — a brand-new contact
            # created specifically for this nickname (ID 3754), not a name
            # match, so there was nothing to misattribute.
            assert resolve_employee_contact_id("Chris", conn=conn) == 3754

            # A genuinely unmapped nickname stays unresolved rather than
            # matching some plausible contact — a wrong match is a payroll
            # error.
            assert resolve_employee_contact_id("Nobody At All", conn=conn) is None

            # A full legal name still resolves without any mapping.
            assert resolve_employee_contact_id("Hector I Hernandez", conn=conn) == 2043
        finally:
            conn.close()


# ── schema-adaptive detail columns (production T_TimeSheetDetails lacks the
#    banking-feature Status / Paid_Hours columns; the writer must not hard-code
#    them or Access rejects the whole write with "unknown field name: 'Status'") ─
class _FakeCol:
    def __init__(self, name): self.column_name = name


class _FakeCursor:
    def __init__(self, names): self._names = names
    def columns(self, table): return [_FakeCol(n) for n in self._names]


class _FakeConn:
    def __init__(self, names): self._names = names
    def cursor(self): return _FakeCursor(self._names)


def test_optional_cols_present_when_schema_has_them():
    import sync_writer
    sync_writer.reset_timesheet_schema_cache()
    opt = sync_writer._timesheet_detail_optional_cols(
        _FakeConn(["ID", "Notes", "Status", "Paid_Hours", "Employee_ID"]))
    assert opt == {"Status": True, "Paid_Hours": True}
    sync_writer.reset_timesheet_schema_cache()


def test_optional_cols_absent_on_pre_banking_schema():
    """Production's T_TimeSheetDetails -> both omitted so the INSERT is accepted."""
    import sync_writer
    sync_writer.reset_timesheet_schema_cache()
    opt = sync_writer._timesheet_detail_optional_cols(
        _FakeConn(["ID", "Notes", "Employee_ID", "Activity_Total"]))
    assert opt == {"Status": False, "Paid_Hours": False}
    sync_writer.reset_timesheet_schema_cache()


def test_optional_cols_fail_closed_on_introspection_error():
    """If the schema cannot be read, omit the optional columns (fewer is always safe)."""
    import sync_writer
    class _BoomConn:
        def cursor(self): raise RuntimeError("cannot introspect")
    sync_writer.reset_timesheet_schema_cache()
    opt = sync_writer._timesheet_detail_optional_cols(_BoomConn())
    assert opt == {"Status": False, "Paid_Hours": False}
    sync_writer.reset_timesheet_schema_cache()
