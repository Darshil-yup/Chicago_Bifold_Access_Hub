"""The Admin view / Self view switch is driven by role and access-level capabilities, never by a person's name."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = (REPO_ROOT / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
NODE = shutil.which("node")
NAMES = ["Joyce", "Sunil", "Chris", "Frank", "Emanuel", "Greg", "James", "Jordon", "Les", "Hector", "Darshil"]


def _between(start, end):
    return PAGE.split(start)[1].split(end)[0]


def _code_path():
    return _between("const ADMIN_ONLY_TABS", "function viewModeStored()") + _between("function applyRole()", "// Each page shows when")


def test_no_person_names_in_the_elevation_and_switch_code():
    code = _code_path()
    for n in NAMES:
        assert not re.search(r"\b" + n + r"\b", code), n
    assert "state.user.name" not in code and "emp_id" not in code


def _tabs_for(role, caps, mode):
    src = "const ADMIN_ONLY_TABS" + _between("const ADMIN_ONLY_TABS", "function viewModeStored()")
    script = src + f"\nconsole.log(JSON.stringify(tabsFor({json.dumps(role)}, {json.dumps(caps)}, {json.dumps(mode)})));"
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("role, shown", [("admin", True), ("payroll", True), ("accountant", True), ("manager", True),
                                         ("supervisor", True), ("employee", False)])
def test_switch_shown_by_role(role, shown):
    assert _tabs_for(role, None, "admin")["elevated"] is shown


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_switch_follows_the_capability_not_the_name():
    assert _tabs_for("employee", {"view_others_time": True}, "admin")["elevated"] is True
    assert _tabs_for("manager", {"view_others_time": False}, "admin")["elevated"] is False
    assert _tabs_for("admin", {"view_others_time": False}, "admin")["elevated"] is True


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_self_mode_hides_admin_tabs_and_admin_mode_hides_self_tabs():
    a = _tabs_for("payroll", None, "admin")["tabs"]
    s = _tabs_for("payroll", None, "self")["tabs"]
    assert a["approvals"] and not a["myclock"] and not a["myjobs"]
    assert s["myclock"] and not s["approvals"] and not s["jobs"]
