"""
Tests for resolvers.py against the live MS Access database.

Marked `access` — deselected by default (see pyproject.toml). Run with:
    python -m pytest -m access test_resolvers.py

Assertions are on *behaviour* (known-good -> int id, known-bad -> None), not on
specific id values, so they survive data changes.
"""
import pytest

pytestmark = pytest.mark.access

from resolvers import (  # noqa: E402
    resolve_part_id,
    resolve_user_id,
    resolve_project_id,
    resolve_location_id,
)


@pytest.fixture(scope="module", autouse=True)
def _require_access():
    """Skip the whole module if the Access DB is not reachable."""
    try:
        from access_bridge_test import get_connection
        get_connection().close()
    except BaseException as e:  # SystemExit included (access_bridge_test calls sys.exit)
        pytest.skip(f"live MS Access DB not available: {e}")


def test_resolve_part_id_known_and_unknown():
    assert isinstance(resolve_part_id("CBF-101GL-DB"), int)
    assert resolve_part_id("DOES-NOT-EXIST-XYZ") is None
    assert resolve_part_id("") is None
    assert resolve_part_id(None) is None  # type: ignore[arg-type]


def test_resolve_user_id_known_and_unknown():
    assert isinstance(resolve_user_id("Sunil"), int)
    assert resolve_user_id("Nobody McNobody") is None


def test_resolve_project_id_formats():
    # numeric id or formatted inquiry number; at least one style should resolve
    got = [
        resolve_project_id("1"),
        resolve_project_id("2020-0101-01"),
    ]
    assert any(isinstance(g, int) for g in got)
    assert resolve_project_id("9999-9999-99") is None
    assert resolve_project_id(None) is None


def test_resolve_location_id_known_and_unknown():
    # 'A' / 1 / '-' is a real row in T_StorageLocation
    assert isinstance(resolve_location_id("A", 1, "-"), int)
    assert resolve_location_id("ZZZ", 99, "X") is None
    assert resolve_location_id(None, None, None) is None
