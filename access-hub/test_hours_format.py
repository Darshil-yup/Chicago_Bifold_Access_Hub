"""Lengths of time are shown as hours:minutes everywhere, never as decimals."""
import pytest

from mailer.templates import _format_diff_table_html, render_event
from Timesheet.hoursfmt import hhmm


@pytest.mark.parametrize("value,text", [
    (8.75, "8:45"), (7.75, "7:45"), (0.55, "0:33"), (23.31, "23:19"), (8, "8:00"), (0, "0:00"),
    (-3, "-3:00"), (8.33, "8:20"), (0.25, "0:15"), (None, ""),
])
def test_hhmm(value, text):
    assert hhmm(value) == text


def test_every_minute_survives_being_stored_to_two_decimals():
    for m in range(0, 24 * 60):
        assert hhmm(round(m / 60, 2)) == f"{m // 60}:{m % 60:02d}"


def test_change_request_email_shows_hours_as_hhmm():
    html = _format_diff_table_html({"action": "add", "job": "Time Off", "service_item": "Unpaid", "wed": 8.75},
                                   None, "add", week_start="2026-10-11")
    assert "8.75 h" in html and "8:45" not in html and "Wednesday, Oct 14" in html
    edit = _format_diff_table_html({"mon": 8.75}, {"mon": 7.5}, "edit")
    assert "7.50 h" in edit and "8.75 h" in edit and "+1.25 h" in edit


def test_time_off_email_balances_are_hhmm():
    _, text, html = render_event("change_request_submitted", {
        "req_id": 1, "worker": "James", "week_start": "2026-10-11", "reason": "x", "action": "add",
        "changes": {"action": "add", "job": "Time Off", "service_item": "P.T.O.", "wed": 4.5},
        "kind": "time_off", "time_off_item": "P.T.O.", "requested_hours": 4.5, "pto_remaining": 8.36, "sick_remaining": 16,
    }, app_url="https://hub.example.com")
    for needle in ("4.50", "8.36", "16.00"):
        assert needle in text and needle in html
    assert "8:22" not in text and "4:30" not in text


# ── durations are decimal, times of day are HH:MM ───────────────────────────

from Timesheet import hoursfmt  # noqa: E402


@pytest.mark.parametrize("value,text", [(8.2667, "8.27"), (5, "5.00"), (0, "0.00"), (38, "38.00"), (7.7333, "7.73"), (-1.5, "-1.50"), (None, ""), ("", "")])
def test_durations_are_decimal_with_two_places(value, text):
    assert hoursfmt.decimal(value) == text


def test_the_default_is_decimal_and_the_hours_display_setting_switches_to_hhmm(monkeypatch):
    import database
    monkeypatch.setattr(hoursfmt, "_cache", {"at": -1e9, "v": "decimal"})
    monkeypatch.setattr(database, "get_setting", lambda k, d=None: None)
    assert hoursfmt.mode() == "decimal" and hoursfmt.hours_text(8.2667) == "8.27"
    monkeypatch.setattr(hoursfmt, "_cache", {"at": -1e9, "v": "decimal"})
    monkeypatch.setattr(database, "get_setting", lambda k, d=None: "hhmm" if k == "hours_display" else None)
    assert hoursfmt.mode() == "hhmm" and hoursfmt.hours_text(8.2667) == "8:16"
    assert hoursfmt.hours_text(8.2667, "decimal") == "8.27"


def test_the_page_templates_get_the_mode_and_the_clock_times_stay_hhmm():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    ts = (root / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
    dash = (root / "access-hub" / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert '"{{ hours_display() }}"' in ts and '"{{ hours_display() }}"' in dash
    assert "toFixed(2)" in ts and "toFixed(2)" in dash
    assert "String(d.getHours()).padStart(2, \"0\")" in ts                      # the clock log shows 24-hour HH:MM


def test_the_grid_repeats_the_clocked_total_as_hhmm_under_paid_hours_when_hours_are_decimal():
    from pathlib import Path
    ts = (Path(__file__).resolve().parent.parent / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
    assert "Clocked daily total (HH:MM)" in ts and "const r3 = el(" in ts and 'if (HOURS_MODE !== "hhmm" && !hideClock) {' in ts
    assert ts.index("Clocked daily total (HH:MM)") > ts.index("addRow(isMulti ? \"Paid hours")
    assert ts.index("Clocked daily total (HH:MM)") < ts.index('["Clock-in", "clock_in"]')
