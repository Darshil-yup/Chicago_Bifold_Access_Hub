"""Rules of the clock back-fill: who gets written, what is skipped, nothing is doubled (classify() touches no database)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import backfill_clocking_to_access as bf  # noqa: E402


def ev(name, day, cin="2026-03-02T07:00:00", cout="2026-03-02T15:30:00", no_lunch=0, dur=8.5):
    return {"employee": name, "work_date": day, "clock_in": cin, "clock_out": cout, "no_lunch": no_lunch, "duration": dur}


def test_classify_sorts_every_punch_into_one_bucket():
    events = [
        ev("James Doyle", "2026-03-02"),                                   # write
        ev("James Doyle", "2026-03-03"),                                   # already in Access
        ev("Les", "2026-03-02", cout=None, dur=None),                     # open
        ev("Felix", "2026-03-02"),                                        # no contact for the name
        ev("Alpha", "2026-03-02"),                                        # test name
        ev("ZZ TEST Punch", "2026-03-02"),                                # test name
        ev("Dough", "2021-11-30", cin=None, cout=None, dur=None),         # nothing to record (name unmapped first)
        ev("Les", "2026-03-04", cin=None, cout=None, dur=None),           # no times at all
    ]
    contact_of = {"James Doyle": 2044, "Les": 2047, "Alpha": 101}
    existing = {(2044, "2026-03-03"): ("07:00:00", "15:30:00")}
    plan = bf.classify(events, contact_of, existing)
    assert [(w["cid"], w["date"]) for w in plan["write"]] == [(2044, "2026-03-02")]
    assert plan["present"] == 1 and plan["open"] == 1 and plan["test"] == 2 and plan["empty"] == 1
    assert plan["unmapped"] == {"Felix": 1, "Dough": 1}


def test_include_open_writes_a_clock_in_only_day():
    plan = bf.classify([ev("Les", "2026-03-02", cout=None, dur=None)], {"Les": 2047}, {}, include_open=True)
    assert len(plan["write"]) == 1 and plan["write"][0]["out"] is None


def test_existing_day_with_different_times_is_reported_not_changed():
    existing = {(2047, "2026-03-02"): ("06:00:00", "14:00:00")}
    plan = bf.classify([ev("Les", "2026-03-02")], {"Les": 2047}, existing)
    assert plan["write"] == [] and len(plan["conflict"]) == 1


def test_same_employee_and_day_twice_is_written_once():
    plan = bf.classify([ev("Les", "2026-03-02"), ev("Les", "2026-03-02")], {"Les": 2047}, {})
    assert len(plan["write"]) == 1


def test_access_time_format_matches_the_hub_writer():
    d = bf.parse_iso("2026-03-02T07:05:09")
    assert bf.time_of_day(d).isoformat() == "1899-12-30T07:05:09"
