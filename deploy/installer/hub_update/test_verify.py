import zipfile, json
from pathlib import Path
import pytest
from hub_update import verify
from hub_update.manifest import load_and_validate

def _sha_of_tree(p: Path) -> str:
    return verify.sha256_tree(p)

def _make_pkg(tmp_path: Path, version="1.1.0", min_version="1.0.0"):
    stage = tmp_path / "stage"; (stage / "payload" / "webroot").mkdir(parents=True)
    (stage / "payload" / "webroot" / "index.html").write_text("hi", encoding="utf-8")
    sha = _sha_of_tree(stage / "payload" / "webroot")
    manifest = {
        "schema": 1, "product": "chicago-bifold-hub", "version": version,
        "min_version": min_version, "description": "", "created": "",
        "components": [{"type": "webroot", "action": "replace-tree", "sha256": sha}],
    }
    (stage / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    pkg = tmp_path / "u.hubpkg"
    with zipfile.ZipFile(pkg, "w") as z:
        for f in stage.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(stage).as_posix())
    return pkg

def test_extract_and_verify_ok(tmp_path):
    pkg = _make_pkg(tmp_path)
    out = tmp_path / "out"
    m = verify.extract_package(pkg, out)
    verify.verify_package(out, m, installed_version="1.0.0")  # no raise

def test_version_floor_not_met_rejected(tmp_path):
    pkg = _make_pkg(tmp_path, min_version="1.5.0")
    out = tmp_path / "out"; m = verify.extract_package(pkg, out)
    with pytest.raises(verify.VerifyError):
        verify.verify_package(out, m, installed_version="1.0.0")

def test_downgrade_rejected(tmp_path):
    pkg = _make_pkg(tmp_path, version="0.9.0", min_version="0.0.0")
    out = tmp_path / "out"; m = verify.extract_package(pkg, out)
    with pytest.raises(verify.VerifyError):
        verify.verify_package(out, m, installed_version="1.0.0")

def test_hash_mismatch_rejected(tmp_path):
    pkg = _make_pkg(tmp_path)
    out = tmp_path / "out"; m = verify.extract_package(pkg, out)
    (out / "payload" / "webroot" / "index.html").write_text("TAMPERED", encoding="utf-8")
    with pytest.raises(verify.VerifyError):
        verify.verify_package(out, m, installed_version="1.0.0")
