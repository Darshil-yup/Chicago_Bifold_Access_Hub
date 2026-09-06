"""
Tests for GET /api/projects/{n}/parts — the Hub replacement for the last
endpoint the legacy Sheets backend still served.

The reduction is a pure function, so the interesting cases need no database.
The real Access join is covered in test_project_access_e2e.py.
"""
import pytest
from fastapi.testclient import TestClient

import project_routes
from main import app
from project_routes import build_project_parts

client = TestClient(app)


class FakeStore:
    """Stand-in for the read mirror."""
    def __init__(self, parts=None):
        self._parts = parts or {}

    def get_part(self, cbf):
        return self._parts.get(cbf)


# mto line = (cbf, requested, pulled, fulfilled)
# recv line = (cbf, qty)

def test_empty_project_returns_empty_list():
    assert build_project_parts([], [], FakeStore()) == []


def test_single_mto_line():
    out = build_project_parts([("CBF-101", 10, 4, False)], [], FakeStore())
    assert len(out) == 1
    assert out[0]["cbf_part_no"] == "CBF-101"
    assert out[0]["mto_required"] == 10
    assert out[0]["mto_pulled"] == 4
    assert out[0]["receiving_qty"] == 0
    assert out[0]["requisition_qty"] == 0


def test_latest_line_wins_per_part():
    """Rows arrive in ascending ID order; the last one is the current state."""
    out = build_project_parts(
        [("CBF-101", 5, 0, False), ("CBF-101", 12, 3, False)], [], FakeStore())
    assert len(out) == 1
    assert out[0]["mto_required"] == 12 and out[0]["mto_pulled"] == 3


def test_receiving_and_mto_merge_onto_one_part():
    out = build_project_parts(
        [("CBF-101", 10, 4, False)], [("CBF-101", 7)], FakeStore())
    assert len(out) == 1
    assert out[0]["mto_required"] == 10 and out[0]["receiving_qty"] == 7


def test_parts_seen_only_in_receiving_still_appear():
    out = build_project_parts([], [("CBF-999", 3)], FakeStore())
    assert [p["cbf_part_no"] for p in out] == ["CBF-999"]
    assert out[0]["receiving_qty"] == 3


def test_fulfilled_document_sets_requisition_qty():
    """A requisition is stored as a closed, already-pulled MTO doc."""
    out = build_project_parts([("CBF-101", 6, 6, True)], [], FakeStore())
    assert out[0]["requisition_qty"] == 6
    # and it is still the project's current material line
    assert out[0]["mto_required"] == 6 and out[0]["mto_pulled"] == 6


def test_open_document_does_not_set_requisition_qty():
    out = build_project_parts([("CBF-101", 6, 6, False)], [], FakeStore())
    assert out[0]["requisition_qty"] == 0


def test_later_open_mto_does_not_clear_an_earlier_requisition():
    out = build_project_parts(
        [("CBF-101", 4, 4, True), ("CBF-101", 20, 0, False)], [], FakeStore())
    assert out[0]["requisition_qty"] == 4, "requisition history should survive a later MTO"
    assert out[0]["mto_required"] == 20 and out[0]["mto_pulled"] == 0


def test_results_are_sorted_by_part_number():
    out = build_project_parts(
        [("CBF-300", 1, 0, False), ("CBF-100", 1, 0, False), ("CBF-200", 1, 0, False)],
        [], FakeStore())
    assert [p["cbf_part_no"] for p in out] == ["CBF-100", "CBF-200", "CBF-300"]


# ── enrichment from the mirror ────────────────────────────────────────────
def test_details_come_from_the_mirror():
    store = FakeStore({"CBF-101": {
        "vendor_part_no": "V-1", "finish": "DB", "part_description": "Bottom Guide"}})
    out = build_project_parts([("CBF-101", 1, 0, False)], [], store)
    assert out[0]["vendor_part_no"] == "V-1"
    assert out[0]["finish"] == "DB"
    assert out[0]["part_description"] == "Bottom Guide"


def test_part_missing_from_the_mirror_still_returned():
    """A part in Access but not in the mirror must not vanish from the picker."""
    out = build_project_parts([("CBF-NEW", 2, 0, False)], [], FakeStore())
    assert len(out) == 1
    assert out[0]["part_description"] == ""


def test_mirror_nulls_become_empty_strings():
    store = FakeStore({"CBF-101": {
        "vendor_part_no": None, "finish": None, "part_description": None}})
    out = build_project_parts([("CBF-101", 1, 0, False)], [], store)
    assert out[0]["vendor_part_no"] == "" and out[0]["finish"] == ""


# ── messy data from a 20-year-old Access file ─────────────────────────────
@pytest.mark.parametrize("raw,expected", [
    (None, 0), ("", 0), ("abc", 0), (7, 7), (7.0, 7), ("9", 9), (2.6, 3), (-4, -4),
])
def test_quantities_coerce_safely(raw, expected):
    out = build_project_parts([("CBF-101", raw, raw, False)], [], FakeStore())
    assert out[0]["mto_required"] == expected


def test_blank_part_numbers_are_skipped():
    out = build_project_parts(
        [("", 5, 0, False), ("   ", 5, 0, False), ("CBF-101", 5, 0, False)],
        [("", 3)], FakeStore())
    assert [p["cbf_part_no"] for p in out] == ["CBF-101"]


def test_response_shape_matches_the_legacy_contract():
    """The frontend only swaps base URL, so the keys must not drift."""
    out = build_project_parts([("CBF-101", 1, 2, False)], [("CBF-101", 3)], FakeStore())
    assert set(out[0]) == {
        "cbf_part_no", "vendor_part_no", "finish", "part_description",
        "mto_required", "mto_pulled", "receiving_qty", "requisition_qty",
    }


# ── the route ─────────────────────────────────────────────────────────────
def test_unknown_project_404s(monkeypatch):
    monkeypatch.setattr(project_routes, "resolve_project_id", lambda n: None)
    r = client.get("/api/projects/9999-0000-1/parts")
    assert r.status_code == 404
    assert "9999-0000-1" in r.json()["detail"]


def test_route_returns_reduced_rows(monkeypatch):
    monkeypatch.setattr(project_routes, "resolve_project_id", lambda n: 42)
    monkeypatch.setattr(project_routes, "get_connection", lambda: _FakeConn())
    monkeypatch.setattr(project_routes, "_fetch_mto_lines",
                        lambda conn, pid: [("CBF-101", 10, 4, False)])
    monkeypatch.setattr(project_routes, "_fetch_receiving_lines",
                        lambda conn, pid: [("CBF-101", 7)])
    monkeypatch.setattr(project_routes, "mirror_store", lambda: FakeStore())

    body = client.get("/api/projects/2024-0820-03/parts").json()
    assert len(body) == 1
    assert body[0]["mto_required"] == 10 and body[0]["receiving_qty"] == 7


def test_connection_is_closed_even_on_failure(monkeypatch):
    conn = _FakeConn()
    monkeypatch.setattr(project_routes, "resolve_project_id", lambda n: 42)
    monkeypatch.setattr(project_routes, "get_connection", lambda: conn)

    def boom(*a):
        raise RuntimeError("query blew up")
    monkeypatch.setattr(project_routes, "_fetch_mto_lines", boom)

    with pytest.raises(RuntimeError):
        client.get("/api/projects/2024-0820-03/parts")
    assert conn.closed, "an ODBC connection must not leak when a query fails"


class _FakeConn:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True
