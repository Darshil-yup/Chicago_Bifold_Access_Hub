"""
Unit tests for mirror.store.MirrorStore — pure SQLite, no MS Access needed.
Run: python -m pytest -q test_mirror_store.py
"""
import json

import pytest

from mirror.store import MirrorStore


@pytest.fixture()
def store(tmp_path):
    s = MirrorStore(f"sqlite:///{(tmp_path / 'mirror.db').as_posix()}")
    yield s
    s.close()


PART_ROWS = [
    {
        "cbf_part_no": "Crate-Roller",
        "part_type": "Crate",
        "vendor": "Craters and Freighters",
        "vendor_part_no": "",
        "finish": "",
        "part_description": "Roller Crate",
        "lead_time_days": 15,          # extra Access column -> extra_json
    },
    {
        "cbf_part_number": "E0056-C2",  # alt key name is accepted
        "part_type": "Extrusion",
        "vendor": "Tubelite, Inc",
        "vendor_part_no": "E0056",
        "finish": "C2",
        "part_description": "DOOR EXT. - NARROW INACTIVE STILE X 21'3\"",
        "has_image": True,
        "image_ref": "T_PartDocAttachments:842",
    },
]

PROJECT_ROWS = [
    {"project_number": "2026-0101-01", "project_name": "Acme Tower", "status": "Open"},
    {"project_number": "2025-0512-03", "project_name": "Old Job", "status": "Close"},
    {"project": "2026-0207-02", "project_name": "Bravo Mall", "status": "open"},  # alt key
]


def test_replace_and_read_parts(store):
    n = store.replace_parts(PART_ROWS)
    assert n == 2

    parts = store.get_parts()
    assert [p["cbf_part_no"] for p in parts] == ["Crate-Roller", "E0056-C2"]
    assert parts[1]["has_image"] == 1

    one = store.get_part("E0056-C2")
    assert one["vendor_part_no"] == "E0056"
    assert one["image_ref"] == "T_PartDocAttachments:842"

    crate = store.get_part("Crate-Roller")
    assert json.loads(crate["extra_json"]) == {"lead_time_days": 15}


def test_replace_parts_is_a_full_swap(store):
    store.replace_parts(PART_ROWS)
    store.replace_parts([PART_ROWS[0]])
    parts = store.get_parts()
    assert [p["cbf_part_no"] for p in parts] == ["Crate-Roller"]
    assert store.get_part("E0056-C2") is None


def test_rows_without_key_are_skipped(store):
    n = store.replace_parts([{"part_description": "no key"}, {"cbf_part_no": "  "}])
    assert n == 0
    assert store.get_parts() == []


def test_projects_open_only_filter(store):
    store.replace_projects(PROJECT_ROWS)
    open_projects = store.get_projects(open_only=True)
    assert {p["project_number"] for p in open_projects} == {"2026-0101-01", "2026-0207-02"}
    assert len(store.get_projects(open_only=False)) == 3


def test_meta_roundtrip(store):
    store.set_meta("thing", {"a": 1})
    assert store.get_meta("thing") == {"a": 1}
    assert store.get_meta("missing", "fallback") == "fallback"


def test_freshness_reports_empty_then_fresh(store):
    f0 = store.freshness()
    assert f0["empty"] is True
    assert f0["parts_stale"] is True

    store.replace_parts(PART_ROWS)
    store.replace_projects(PROJECT_ROWS)
    f1 = store.freshness()
    assert f1["empty"] is False
    assert f1["parts_count"] == 2
    assert f1["projects_count"] == 3
    assert f1["parts_stale"] is False
    assert f1["parts_age_seconds"] is not None and f1["parts_age_seconds"] < 60


def test_rejects_non_sqlite_url():
    with pytest.raises(ValueError):
        MirrorStore("postgresql://localhost/mirror")
