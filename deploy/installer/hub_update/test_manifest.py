import json
import pytest
from hub_update.manifest import load_and_validate, ManifestError

BASE = {
    "schema": 1, "product": "chicago-bifold-hub",
    "version": "1.1.0", "min_version": "1.0.0",
    "description": "x", "created": "2026-09-19T00:00:00Z",
    "components": [{"type": "webroot", "action": "replace-tree", "sha256": "ab"}],
}

def _m(**over):
    d = json.loads(json.dumps(BASE)); d.update(over); return json.dumps(d)

def test_valid_manifest_parses():
    m = load_and_validate(_m())
    assert m.version == "1.1.0"
    assert m.components[0].type == "webroot"

def test_wrong_product_rejected():
    with pytest.raises(ManifestError):
        load_and_validate(_m(product="something-else"))

def test_unknown_schema_rejected():
    with pytest.raises(ManifestError):
        load_and_validate(_m(schema=2))

def test_unknown_component_type_rejected():
    with pytest.raises(ManifestError):
        load_and_validate(_m(components=[{"type": "kernel", "action": "replace-tree", "sha256": "ab"}]))

def test_exe_component_requires_target():
    with pytest.raises(ManifestError):
        load_and_validate(_m(components=[{"type": "exe", "action": "replace-file", "sha256": "ab"}]))

def test_bad_json_rejected():
    with pytest.raises(ManifestError):
        load_and_validate("{not json")
