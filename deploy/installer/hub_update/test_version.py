from pathlib import Path
import pytest
from hub_update import version as v


def test_parse_version_basic():
    assert v.parse_version("1.2.3") == (1, 2, 3)


def test_parse_version_rejects_garbage():
    with pytest.raises(ValueError):
        v.parse_version("1.2")
    with pytest.raises(ValueError):
        v.parse_version("x.y.z")


def test_compare_orders_correctly():
    assert v.compare("1.0.0", "1.0.1") == -1
    assert v.compare("1.2.0", "1.1.9") == 1
    assert v.compare("2.0.0", "2.0.0") == 0


def test_read_installed_missing_returns_zero(tmp_path):
    assert v.read_installed(tmp_path / "VERSION") == "0.0.0"


def test_write_then_read_roundtrip(tmp_path):
    f = tmp_path / "VERSION"
    v.write_installed(f, "1.4.2")
    assert v.read_installed(f) == "1.4.2"
