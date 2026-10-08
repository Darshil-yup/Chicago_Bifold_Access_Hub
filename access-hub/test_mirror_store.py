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
    store.replace_inquiries(INQUIRY_ROWS)
    f1 = store.freshness()
    assert f1["empty"] is False
    assert f1["parts_count"] == 2
    assert f1["projects_count"] == 3
    assert f1["inquiries_count"] == 3
    assert f1["parts_stale"] is False
    assert f1["inquiries_stale"] is False
    assert f1["parts_age_seconds"] is not None and f1["parts_age_seconds"] < 60
    assert f1["inquiries_age_seconds"] is not None and f1["inquiries_age_seconds"] < 60


def test_rejects_non_sqlite_url():
    with pytest.raises(ValueError):
        MirrorStore("postgresql://localhost/mirror")


INQUIRY_ROWS = [
    {
        "inquiry_id": 3312,
        "inquiry_number": "2026-0929-02",
        "inquiry_date": "2026-09-24",
        "customer_id": 1110,
        "customer_name": "Acme Glazing",
        "customer_company": "Acme Glazing LLC",
        "customer_email": "john@acmeglazing.com",
        "customer_phone": "555-0199",
        "project_id": 5058,
        "job_site_name": "Midway Job Site",
        "job_site_address": "123 Main St, Chicago, IL",
        "status_id": 5,
        "status_name": "Quote Submitted",
        "source_id": 4,
        "source_name": "Email to Brian",
        "role_id": 4,
        "role_name": "Glazing Contractor",
        "project_type_id": 3,
        "project_type_name": "Commercial (Other)",
        "project_info": "1 Bifold Door 192x96",
        "project_details": "Clear anodized",
        "recorded_by": "Brian",
        "is_broken_link": False,
    },
    {
        "inquiry_id": 3311,
        "inquiry_number": "2026-0929-01",
        "inquiry_date": "2026-09-28",
        "customer_id": 5056,
        "customer_name": "Beta Builder",
        "customer_company": "Beta Builder Inc",
        "customer_email": "",
        "customer_phone": "555-0200",
        "project_id": 5057,
        "job_site_name": "Oak Tower",
        "job_site_address": "",
        "status_id": 4,
        "status_name": "Quote Progressing",
        "source_id": 1,
        "source_name": "Chicago BiFold Web",
        "role_id": 3,
        "role_name": "General Contractor",
        "project_type_id": 1,
        "project_type_name": "Restaurant/Bar",
        "project_info": "2 Bifold Doors",
        "project_details": "",
        "recorded_by": "Ryan",
        "is_broken_link": False,
    },
    {
        "inquiry_id": 3310,
        "inquiry_number": "2026-0928-02",
        "inquiry_date": "2026-09-20",
        "customer_id": None,
        "customer_name": "",
        "customer_company": "",
        "customer_email": "",
        "customer_phone": "",
        "project_id": None,
        "job_site_name": "",
        "job_site_address": "",
        "status_id": 5,
        "status_name": "Quote Submitted",
        "source_id": 5,
        "source_name": "Email to Sunil",
        "role_id": 1,
        "role_name": "Architect",
        "project_type_id": 4,
        "project_type_name": "Residential",
        "project_info": "Residential Bifold",
        "project_details": "",
        "recorded_by": "Sunil",
        "is_broken_link": True,
    },
]


def test_replace_and_get_inquiries(store):
    store.replace_inquiries(INQUIRY_ROWS)
    res = store.get_inquiries()
    assert res["total"] == 3
    assert len(res["items"]) == 3
    # Ordered newest inquiry_date first
    assert res["items"][0]["inquiry_number"] == "2026-0929-01"
    assert res["items"][1]["inquiry_number"] == "2026-0929-02"
    assert res["items"][2]["inquiry_number"] == "2026-0928-02"


def test_get_inquiry_by_number_and_id(store):
    store.replace_inquiries(INQUIRY_ROWS)
    one = store.get_inquiry("2026-0929-02")
    assert one is not None
    assert one["customer_name"] == "Acme Glazing"
    assert one["has_customer_email"] == 1

    by_id = store.get_inquiry(3311)
    assert by_id is not None
    assert by_id["inquiry_number"] == "2026-0929-01"
    assert by_id["has_customer_email"] == 0


def test_inquiries_search_and_filters(store):
    store.replace_inquiries(INQUIRY_ROWS)

    # Search text
    s_res = store.get_inquiries(q="Acme")
    assert s_res["total"] == 1
    assert s_res["items"][0]["inquiry_number"] == "2026-0929-02"

    # Status filter
    st_res = store.get_inquiries(status="Quote Progressing")
    assert st_res["total"] == 1
    assert st_res["items"][0]["inquiry_number"] == "2026-0929-01"

    # Status filter by ID
    st_id_res = store.get_inquiries(status="5")
    assert st_id_res["total"] == 2

    # Source filter
    src_res = store.get_inquiries(source="Chicago BiFold Web")
    assert src_res["total"] == 1
    assert src_res["items"][0]["inquiry_number"] == "2026-0929-01"

    # Has email filter
    email_res = store.get_inquiries(has_email="1")
    assert email_res["total"] == 1
    assert email_res["items"][0]["inquiry_number"] == "2026-0929-02"

    missing_email_res = store.get_inquiries(has_email="0")
    assert missing_email_res["total"] == 2


def test_inquiry_filters_summary(store):
    store.replace_inquiries(INQUIRY_ROWS)
    filters = store.get_inquiry_filters()
    assert filters["summary"]["total"] == 3
    assert filters["summary"]["quote_submitted"] == 2
    assert filters["summary"]["with_email"] == 1
    assert filters["summary"]["missing_email"] == 2
    assert filters["summary"]["broken_links"] == 1
    statuses = {s["status_name"]: s["count"] for s in filters["statuses"]}
    assert statuses.get("Quote Submitted") == 2
    assert statuses.get("Quote Progressing") == 1

