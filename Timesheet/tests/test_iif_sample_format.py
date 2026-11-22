"""
The QuickBooks .IIF writer against the owner's real QuickBooks sample
(fixtures/free_timesheet_template.iif): header block, quoting, 'Last, First'
names, decimal durations, BILLINGSTATUS, and the IIF_* env switches.
"""
import sys
from datetime import date
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from Timesheet import iif  # noqa: E402

SAMPLE = Path(__file__).parent / "fixtures" / "free_timesheet_template.iif"
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")


def _sample_lines():
    raw = SAMPLE.read_bytes()
    assert raw.endswith(b"\r\n")
    return raw.decode("utf-8").split("\r\n")[:-1]


def _parse(line):
    """A tiny quote-aware tab splitter (what QuickBooks does)."""
    cells, cur, quoted, i = [], "", False, 0
    while i < len(line):
        c = line[i]
        if quoted:
            if c == '"' and line[i + 1:i + 2] == '"':
                cur += '"'
                i += 1
            elif c == '"':
                quoted = False
            else:
                cur += c
        elif c == '"' and cur == "":
            quoted = True
        elif c == "\t":
            cells.append(cur)
            cur = ""
        else:
            cur += c
        i += 1
    cells.append(cur)
    return cells


def _entry(employee="Chris", job="Job A", item="Labor", notes="", **hours):
    row = {"employee": employee, "week_start": "2026-07-05", "job": job, "service_item": item, "notes": notes}
    for d in DAYS:
        row[d] = hours.get(d, 0)
    return row


def _acts(text):
    return [l.split("\t") for l in text.split("\r\n") if l.startswith("TIMEACT\t")]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("IIF_EMPLOYEE_FORMAT", "IIF_DURATION_FORMAT", "IIF_BILLING_STATUS", "IIF_EMPLOYEE_NAMES", "IIF_PAYROLL_ITEM"):
        monkeypatch.delenv(k, raising=False)


# -- golden: the owner's sample ------------------------------------------------

def test_first_three_lines_equal_the_sample_except_hdr_date_and_time():
    sample = _sample_lines()
    ours = iif.build_iif([], today=date(2022, 12, 15), now=1671083281).split("\r\n")
    assert ours[:3] == sample[:3]
    other = iif.build_iif([], today=date(2026, 7, 8), now=1_700_000_000).split("\r\n")
    assert other[0] == sample[0] and other[2] == sample[2]
    a, b = other[1].split("\t"), sample[1].split("\t")
    assert [x for i, x in enumerate(a) if i not in (5, 6)] == [x for i, x in enumerate(b) if i not in (5, 6)]
    assert a[5] == "7/8/2026" and a[6] == "1700000000"


def test_header_has_no_timerhdr_and_hdr_row_has_two_trailing_empty_columns():
    text = iif.build_iif([], today=date(2026, 7, 8), now=5)
    assert "TIMERHDR" not in text
    first = text.split("\r\n")[0]
    assert first.endswith("ACCNTNTSPLITTIME\t\t") and len(first.split("\t")) == 11


def test_quoting_reproduces_every_field_of_the_sample_timeact_lines():
    seen_quoted = seen_bare = 0
    for line in _sample_lines():
        if not line.startswith("TIMEACT"):
            continue
        raw_cells = line.split("\t")          # no tab is inside a quoted field in the sample
        for value, raw in zip(_parse(line), raw_cells):
            assert iif.quote(value) == raw
            seen_quoted += raw.startswith('"')
            seen_bare += not raw.startswith('"')
    assert seen_quoted >= 4 and seen_bare > 20


def test_round_trip_of_the_sample_is_byte_identical():
    lines = _sample_lines()
    for line in lines:
        assert iif.row(_parse(line)) == line
    assert "\r\n".join(lines) + "\r\n" == SAMPLE.read_bytes().decode("utf-8")


def test_a_generated_timeact_line_matches_the_sample_layout(monkeypatch):
    monkeypatch.setenv("IIF_EMPLOYEE_FORMAT", "last_first")      # the sample company lists "Last, First" and has no payroll item
    monkeypatch.setenv("IIF_PAYROLL_ITEM", "")
    jobs = {iif.job_key("Elm Wood Drive"): "Peacock Home Builders:Elm Wood Drive"}
    text = iif.build_iif([_entry("Jonathan Graham", "Elm Wood Drive", "Labor", mon=7)], jobs,
                         job_types={iif.job_key("Elm Wood Drive"): "FAB"}, today=date(2026, 7, 8), now=1)
    line = [l for l in text.split("\r\n") if l.startswith("TIMEACT")][0]
    assert _parse(line) == ["TIMEACT", "7/6/2026", "Peacock Home Builders:Elm Wood Drive", "Graham, Jonathan",
                            "Labor", "", "7", "", "", "N", "1"]
    assert line.split("\t")[3] == '"Graham, Jonathan"'


# -- quoting ----------------------------------------------------------------

@pytest.mark.parametrize("value, expected", [
    ("plain", "plain"), ("a, b", '"a, b"'), ('say "hi"', '"say ""hi"""'),
    ('a,"b"', '"a,""b"""'), ("", ""), ("Cust:Job", "Cust:Job"),
])
def test_quote_only_when_comma_or_double_quote(value, expected):
    assert iif.quote(value) == expected


def test_tabs_and_newlines_still_become_spaces_then_quoting_applies():
    text = iif.build_iif([_entry(job="Job\tOne, Inc", notes='a\r\nb "c"', mon=1)], today=date(2026, 7, 8), now=1)
    line = [l for l in text.split("\r\n") if l.startswith("TIMEACT")][0]
    cells = _parse(line)
    assert len(cells) == 11 and cells[2] == "Job One, Inc" and cells[8] == 'a b "c"'


# -- employee names -----------------------------------------------------------

@pytest.mark.parametrize("name, expected", [
    ("Joyce Mielcarek", "Mielcarek, Joyce"),
    ("Chris", "Chris"),
    ("Mielcarek, Joyce", "Mielcarek, Joyce"),
    ("Trevor Parks Jr", "Parks Jr, Trevor"),
    ("Trevor Parks Jr.", "Parks Jr., Trevor"),
    ("Tom Smith Sr", "Smith Sr, Tom"),
    ("Tom Smith II", "Smith II, Tom"),
    ("Tom Smith III", "Smith III, Tom"),
    ("Tom Smith IV", "Smith IV, Tom"),
    ("Mary Ann Jones", "Jones, Mary Ann"),
    ("  Joyce   Mielcarek ", "Mielcarek, Joyce"),
    ("", ""),
])
def test_employee_last_first(monkeypatch, name, expected):
    monkeypatch.setenv("IIF_EMPLOYEE_FORMAT", "last_first")      # the older sample's "Last, First" style, kept as a switch
    assert iif.employee_name(name) == expected


def test_employee_format_switch(monkeypatch):
    assert iif.employee_name("Joyce Mielcarek") == "Joyce Mielcarek"          # default (quickbooks): no contact name known, the stored name
    monkeypatch.setenv("IIF_EMPLOYEE_FORMAT", "as_stored")
    assert iif.employee_name("Joyce Mielcarek") == "Joyce Mielcarek"
    monkeypatch.setenv("IIF_EMPLOYEE_FORMAT", "last_first")
    assert iif.employee_name("Joyce Mielcarek") == "Mielcarek, Joyce"
    monkeypatch.setenv("IIF_EMPLOYEE_FORMAT", "garbage")          # an unknown value falls back to the default
    assert iif.employee_name("Joyce Mielcarek") == "Joyce Mielcarek"


def test_employee_column_is_converted_and_quoted_in_the_file(monkeypatch):
    monkeypatch.setenv("IIF_EMPLOYEE_FORMAT", "last_first")
    text = iif.build_iif([_entry("Joyce Mielcarek", mon=1)], today=date(2026, 7, 8), now=1)
    assert '\t"Mielcarek, Joyce"\t' in text
    monkeypatch.setenv("IIF_EMPLOYEE_FORMAT", "as_stored")
    text = iif.build_iif([_entry("Joyce Mielcarek", mon=1)], today=date(2026, 7, 8), now=1)
    assert "\tJoyce Mielcarek\t" in text


# -- the client's real QuickBooks: "First Middle Last", payroll item Hourly -------------------------------------

def test_quickbooks_name_is_first_middle_last_from_the_contact():
    assert iif.quickbooks_name("Emanuel", "H", "Ivy") == "Emanuel H Ivy"
    assert iif.quickbooks_name(" James ", "M.", " Dick ") == "James M Dick"
    assert iif.quickbooks_name("Joyce", None, "Mielcarek") == "Joyce Mielcarek"
    assert iif.quickbooks_name("Chris", "", "") == ""            # no last name: cannot be built
    assert iif.quickbooks_name("", "J", "Lentowski") == ""


def test_resolve_employee_names_builds_from_contacts_and_lists_who_is_missing():
    contacts = {4438: {"first_name": "Emanuel", "middle_name": "H", "last_name": "Ivy"},
                5074: {"first_name": "Chris", "middle_name": None, "last_name": None}}
    built, missing = iif.resolve_employee_names(
        {"Emanuel Ivy": 4438, "Chris": 5074, "Nobody": None, "Gone": 999}, contacts.get)
    assert built == {"Emanuel Ivy": "Emanuel H Ivy"}
    assert missing == ["Chris", "Gone", "Nobody"]


def test_override_beats_the_contact_and_clears_the_warning(monkeypatch):
    monkeypatch.setenv("IIF_EMPLOYEE_NAMES", "Chris=Christopher J Lentowski; jordon = Jordan S Ferrel")
    contacts = {5074: {"first_name": "Chris", "middle_name": None, "last_name": None}}
    built, missing = iif.resolve_employee_names({"Chris": 5074, "Jordon": None}, contacts.get)
    assert missing == [] and built == {}
    assert iif.employee_name("Chris") == "Christopher J Lentowski"
    assert iif.employee_name("Jordon", {"Jordon": "ignored"}) == "Jordan S Ferrel"


def test_the_file_uses_the_contact_name_and_the_hourly_payroll_item():
    text = iif.build_iif([_entry("Emanuel Ivy", mon=2)], today=date(2026, 7, 8), now=1, qb_names={"Emanuel Ivy": "Emanuel H Ivy"})
    cells = [l.split("\t") for l in text.split("\r\n") if l.startswith("TIMEACT")][0]
    assert cells[3] == "Emanuel H Ivy" and cells[5] == "Hourly" and cells[6] == "2" and cells[9] == "N"


def test_payroll_item_can_be_changed_or_left_empty(monkeypatch):
    assert iif.payroll_item() == "Hourly"
    monkeypatch.setenv("IIF_PAYROLL_ITEM", "Regular Pay")
    assert iif.payroll_item() == "Regular Pay"
    monkeypatch.setenv("IIF_PAYROLL_ITEM", "")
    assert iif.payroll_item() == ""


def test_warning_header_is_ascii_and_names_the_people():
    h = iif.warning_header(["Chris", "Jordon"])
    assert "Chris, Jordon" in h and h.isascii() and len(h) < 500


# -- duration -----------------------------------------------------------------

@pytest.mark.parametrize("hours, expected", [
    (7, "7"), (7.0, "7"), (7.5, "7.5"), (7.25, "7.25"), (0.25, "0.25"), (10, "10"), (1.1, "1.1"),
    (2 / 3, "0.67"), (7.999, "8"), (0.01, "0.01"), (12.5, "12.5"), (8.10, "8.1"),
])
def test_decimal_duration_trims_zeros_and_rounds_to_two_places(hours, expected):
    assert iif.duration(hours) == expected


def test_duration_hhmm_switch(monkeypatch):
    monkeypatch.setenv("IIF_DURATION_FORMAT", "hhmm")
    assert iif.duration(7.5) == "7:30" and iif.duration(0.25) == "0:15" and iif.duration(2 / 3) == "0:40"
    monkeypatch.setenv("IIF_DURATION_FORMAT", "decimal")
    assert iif.duration(7.5) == "7.5"


def test_hours_that_round_to_zero_are_skipped():
    assert _acts(iif.build_iif([_entry(mon=0.004)], today=date(2026, 7, 8), now=1)) == []
    assert len(_acts(iif.build_iif([_entry(mon=0.01)], today=date(2026, 7, 8), now=1))) == 1


# -- billing status -----------------------------------------------------------

@pytest.mark.parametrize("jtype, expected", [
    ("FAB", "1"), ("fab", "1"), ("OVHD", "0"), ("ADM", "0"), ("PTO", "0"), ("DMA", "0"), ("", "0"), (None, "0"),
])
def test_billing_status_auto_rule(jtype, expected):
    assert iif.billing_status(jtype) == expected


def test_billing_status_by_job_type_in_the_file():
    types = {iif.job_key("Customer Job"): "FAB", iif.job_key("Shop"): "OVHD"}
    text = iif.build_iif([_entry(job="Customer Job", mon=1), _entry(job="Shop", mon=1), _entry(job="Nope", mon=1)],
                         job_types=types, today=date(2026, 7, 8), now=1)
    assert sorted((a[2], a[10]) for a in _acts(text)) == [("Customer Job", "1"), ("Nope", "0"), ("Shop", "0")]


def test_billing_status_without_job_types_is_zero():
    assert _acts(iif.build_iif([_entry(mon=1)], today=date(2026, 7, 8), now=1))[0][10] == "0"


def test_billing_status_switch(monkeypatch):
    monkeypatch.setenv("IIF_BILLING_STATUS", "1")
    assert iif.billing_status("OVHD") == "1" and iif.billing_status(None) == "1"
    monkeypatch.setenv("IIF_BILLING_STATUS", "0")
    assert iif.billing_status("FAB") == "0"
    monkeypatch.setenv("IIF_BILLING_STATUS", "auto")
    assert iif.billing_status("FAB") == "1"
    monkeypatch.setenv("IIF_BILLING_STATUS", "banana")            # unknown -> auto
    assert iif.billing_status("FAB") == "1"


def test_load_job_types_reads_the_jobs_table(tmp_path):
    from Timesheet import db as tdb
    path = str(tmp_path / "t.db")
    tdb.init_db(path)
    conn = tdb.get_connection(path)
    try:
        with conn:
            conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES "
                         "(1, 'Acme', 'Proj One', 'Acme: Proj One', 'FAB', 1)")
            conn.execute("INSERT INTO jobs (sq, customer, job_name, customer_job, type, active) VALUES "
                         "(2, 'D&M', 'Overhead', 'D&M: Overhead', 'OVHD', 1)")
        t = iif.load_job_types(conn)
    finally:
        conn.close()
    assert t[iif.job_key("Proj One")] == "FAB" and t[iif.job_key("Overhead")] == "OVHD"
