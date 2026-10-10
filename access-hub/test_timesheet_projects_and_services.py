"""
Tests for Timesheet project (job) and service item auto-provisioning,
status normalization, and UI selection alignment.

Ensures that new jobs and service items entered in Timesheets never fail sync,
are cleanly auto-provisioned in Access, and that workflow statuses (like 'submitted')
never cause sync rejections.
"""
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from resolvers import (
    _infer_service_item_type,
    provision_service_item,
    provision_job_contact,
    resolve_service_item_id,
    resolve_job_contact_id,
)
from sync_writer import write_timesheet_transaction


# ── 1. Service Item Category Inference ──────────────────────────────────────────

def test_infer_service_item_type_fabrication():
    for name in ["CNC", "CNC Cutting", "Laser Prep", "Assembly", "Bending 2", "Milling Aluminum", "Welding"]:
        assert _infer_service_item_type(name) == "FAB", f"Failed for {name}"


def test_infer_service_item_type_overhead():
    for name in ["Shop Work", "Shop Maintenance", "Yard Cleanup", "Truck Delivery", "Sweeping"]:
        assert _infer_service_item_type(name) == "OHD", f"Failed for {name}"


def test_infer_service_item_type_time_off():
    for name in ["Training", "Safety Training Course", "PTO", "Vacation Day", "Sick Leave", "Time Off"]:
        assert _infer_service_item_type(name) == "TOF", f"Failed for {name}"


def test_infer_service_item_type_admin():
    for name in ["Administrative", "Office Work", "Drawing Review", "Safety Meeting", "Estimating"]:
        assert _infer_service_item_type(name) == "ADM", f"Failed for {name}"


def test_infer_service_item_type_default_fallback():
    assert _infer_service_item_type("Custom Task XYZ") == "FAB"


# ── 2. Job Provisioning Tests (Mocked DB) ───────────────────────────────────────

def test_provision_job_contact_creates_record():
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (4567,)
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    new_id = provision_job_contact("Oak Ridge Plaza", conn=mock_conn)
    assert new_id == 4567

    # Verify SQL INSERT was called with Job-Location and Active=True
    calls = mock_cursor.execute.call_args_list
    assert len(calls) >= 2
    insert_call = calls[0]
    sql, params = insert_call[0]
    assert "INSERT INTO T_Contacts" in sql
    assert params[0] == "Job-Location"
    assert params[1] == "Oak Ridge Plaza"
    assert params[2] is True
    assert params[4] == "AccessHub-AutoProvision"


def test_provision_job_contact_truncates_at_50_chars():
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (4568,)
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    long_name = "A" * 80
    new_id = provision_job_contact(long_name, conn=mock_conn)
    assert new_id == 4568

    calls = mock_cursor.execute.call_args_list
    sql, params = calls[0][0]
    assert len(params[1]) == 50
    assert params[1] == "A" * 50


def test_provision_job_contact_handles_empty_or_none():
    assert provision_job_contact(None) is None
    assert provision_job_contact("") is None
    assert provision_job_contact("   ") is None


def test_resolve_job_contact_id_triggers_auto_provision_when_missing():
    mock_cursor = MagicMock()
    # First select by (Company, Job-Location) returns None
    # Second select by Company returns None
    # Insert happens, then third select returns new ID 7890
    mock_cursor.fetchone.side_effect = [None, None, (7890,)]
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    # With auto_provision=False, returns None
    mock_cursor.fetchone.side_effect = [None, None]
    res_no_auto = resolve_job_contact_id("Brand New Job", conn=mock_conn, auto_provision=False)
    assert res_no_auto is None

    # With auto_provision=True, creates and returns new ID
    mock_cursor.fetchone.side_effect = [None, None, (7890,)]
    res_auto = resolve_job_contact_id("Brand New Job", conn=mock_conn, auto_provision=True)
    assert res_auto == 7890


# ── 3. Service Item Provisioning Tests (Mocked DB) ─────────────────────────────

def test_provision_service_item_creates_record_with_inferred_type():
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (55,)
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    new_id = provision_service_item("CNC Milling", conn=mock_conn)
    assert new_id == 55

    calls = mock_cursor.execute.call_args_list
    assert len(calls) >= 2
    sql, params = calls[0][0]
    assert "INSERT INTO T_TimeSheetServiceItems" in sql
    assert params[0] == "CNC Milling"
    assert params[1] == "FAB"


def test_provision_service_item_handles_empty_or_none():
    assert provision_service_item(None) is None
    assert provision_service_item("") is None
    assert provision_service_item("   ") is None


def test_resolve_service_item_id_triggers_auto_provision_when_missing():
    mock_cursor = MagicMock()
    # With auto_provision=False: direct lookup returns None -> returns None
    mock_cursor.fetchone.return_value = None
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    res_no_auto = resolve_service_item_id("Brand New Service", conn=mock_conn, auto_provision=False)
    assert res_no_auto is None

    # With auto_provision=True: direct lookup returns None, then provision returns 88
    mock_cursor.fetchone.side_effect = [None, (88,)]
    res_auto = resolve_service_item_id("Brand New Service", conn=mock_conn, auto_provision=True)
    assert res_auto == 88


# ── 4. Status Normalization in Sync Writer ──────────────────────────────────────

def test_sync_writer_normalizes_workflow_statuses_without_error(monkeypatch):
    """
    Workflow statuses ('submitted', 'draft', 'pending', etc.) must be normalized to
    blank ('') in Access so standard hours are never rejected. Bank/Pay must be preserved.
    """
    import sync_writer

    # Mock resolvers so this test does not touch Access
    monkeypatch.setattr(sync_writer, "resolve_employee_contact_id", lambda *a, **k: 3754)
    monkeypatch.setattr(sync_writer, "resolve_job_contact_id", lambda *a, **k: 123)
    monkeypatch.setattr(sync_writer, "resolve_service_item_id", lambda *a, **k: 45)
    monkeypatch.setattr(sync_writer, "_timesheet_detail_optional_cols", lambda *a, **k: {"Status": True, "Paid_Hours": True})

    # Mock database execution
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (100,)
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    payload = {
        "employee": "Chris",
        "employee_contact_id": 3754,
        "week_start": "2026-09-20",
        "entries": [
            {"job": "Test Job", "service_item": "Assembly", "mon": 8, "status": "submitted"},
            {"job": "Test Job", "service_item": "Assembly", "tue": 8, "status": "draft"},
            {"job": "Test Job", "service_item": "Assembly", "wed": 8, "status": "bank"},
            {"job": "Test Job", "service_item": "Assembly", "thu": 8, "status": "PAY"},
        ],
    }

    res = write_timesheet_transaction(payload, shared_conn=mock_conn)
    assert res["success"] is True, f"Failed: {res}"

    # Inspect the detail rows that were inserted
    detail_inserts = [
        c for c in mock_cursor.execute.call_args_list
        if "INSERT INTO T_TimeSheetDetails" in str(c[0][0])
    ]
    assert len(detail_inserts) == 4

    # Row 0 ('submitted') -> normalized to ''
    assert detail_inserts[0][0][1][24] == ""
    # Row 1 ('draft') -> normalized to ''
    assert detail_inserts[1][0][1][24] == ""
    # Row 2 ('bank') -> normalized to 'Bank'
    assert detail_inserts[2][0][1][24] == "Bank"
    # Row 3 ('PAY') -> normalized to 'Pay'
    assert detail_inserts[3][0][1][24] == "Pay"


# ── 5. Worker Selection Modal CSS & Layout Integrity ───────────────────────────

def test_timesheet_template_worker_modal_classes_and_no_alerts():
    template_path = Path(__file__).resolve().parent.parent / "Timesheet" / "templates" / "timesheet.html"
    assert template_path.exists(), "timesheet.html not found"
    html = template_path.read_text(encoding="utf-8")

    # 1. Verify CSS rules for worker check items and checkbox sizing exist
    assert ".worker-check-grid" in html, "Missing .worker-check-grid CSS rule"
    assert ".modal label.worker-check-item" in html, "Missing .modal label.worker-check-item rule"
    assert "input[type=\"checkbox\"]" in html, "Missing checkbox sizing override rule"

    # 2. Verify text-transform: none is specified for worker items so names aren't all-caps
    match = re.search(r"\.modal label\.worker-check-item\s*\{([^}]+)\}", html)
    assert match, "Could not find .modal label.worker-check-item block"
    rule_body = match.group(1)
    assert "text-transform:none" in rule_body.replace(" ", ""), "worker-check-item must have text-transform:none"

    # 3. Verify that JavaScript uses the worker-check-item class on dynamically created labels
    assert 'class: "worker-check-item"' in html, "JS does not assign worker-check-item class"

    # 4. Verify no blocking alert() calls remain in script
    script_lines = [
        line.strip() for line in html.splitlines()
        if not line.strip().startswith("//") and not line.strip().startswith("/*")
    ]
    for line in script_lines:
        assert "alert(" not in line, f"Found active alert() call: {line}"


# ── 6. Unknown jobs / service items are parked, not created, unless the owner opts in ──

def _capture_provision_flags(monkeypatch):
    import sync_writer
    seen = {}
    monkeypatch.setattr(sync_writer, "resolve_employee_contact_id", lambda *a, **k: 3754)

    def job(name, conn=None, auto_provision=False):
        seen["job"] = auto_provision
        return None
    def item(name, conn=None, auto_provision=False):
        seen["item"] = auto_provision
        return None
    monkeypatch.setattr(sync_writer, "resolve_job_contact_id", job)
    monkeypatch.setattr(sync_writer, "resolve_service_item_id", item)
    return seen


def _payload():
    return {"employee": "Chris", "employee_contact_id": 3754, "week_start": "2026-09-20",
            "entries": [{"job": "Typo Job", "service_item": "Typo Item", "mon": 8}]}


def test_unknown_job_and_item_are_parked_by_default(monkeypatch):
    import config
    monkeypatch.setattr(config, "TS_AUTO_PROVISION", False)
    seen = _capture_provision_flags(monkeypatch)
    res = write_timesheet_transaction(_payload(), shared_conn=MagicMock())
    assert seen == {"job": False, "item": False}        # nothing is created in Access
    assert res["success"] is False and res["reason"] == "unresolved_fields"
    assert any("job 'Typo Job' is not in the Access job list" in d for d in res["details"])
    assert any("service item 'Typo Item' is not in the Access timesheet list" in d for d in res["details"])


def test_auto_create_only_happens_when_the_owner_switches_it_on(monkeypatch):
    import config
    monkeypatch.setattr(config, "TS_AUTO_PROVISION", True)
    seen = _capture_provision_flags(monkeypatch)
    write_timesheet_transaction(_payload(), shared_conn=MagicMock())
    assert seen == {"job": True, "item": True}
