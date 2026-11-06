"""Guards for the Admin view / Self view switch on the timesheet page.

Elevated roles (supervisor, manager, payroll, accountant, admin) can flip between
the shop-wide screen and a screen with only their own pages. This is UI tidying,
the server's permissions are unchanged. Everyone else must see exactly what they
saw before.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "timesheet.html"
NODE = shutil.which("node")


@pytest.fixture(scope="module")
def page() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def test_the_switch_markup_exists(page):
    for ident in ("viewSwitch", "viewAdminBtn", "viewSelfBtn"):
        assert f'id="{ident}"' in page
    assert re.search(r'id="viewSwitch"[^>]*role="group"|role="group"[^>]*id="viewSwitch"', page)
    assert "Admin view" in page and "Self view" in page
    assert 'aria-pressed' in page.split('id="viewAdminBtn"')[1][:200]


def test_the_switch_only_shows_for_elevated_roles_and_not_when_embedded(page):
    assert re.search(r'vs\.hidden\s*=\s*!\(elevated && !embeddedPage\)', page)
    assert 'embeddedPage = document.documentElement.classList.contains("embedded")' in page


def test_session_storage_is_always_wrapped_in_try_catch(page):
    assert "ts_view_mode" in page
    for m in re.finditer(r"sessionStorage\.(get|set)Item\(\"ts_view_mode\"", page):
        before = page[max(0, m.start() - 160):m.start()]
        assert "try {" in before, "sessionStorage access must sit inside try/catch"
    assert page.count('sessionStorage.getItem("ts_view_mode")') == 1
    assert page.count('sessionStorage.setItem("ts_view_mode"') == 1


def test_apply_role_decides_with_admin_mode(page):
    body = page.split("function applyRole()")[1].split("function syncPickerValue")[0]
    assert "const adminMode = vis.adminMode" in body
    assert "tab.hidden = !ok" in body
    for needle in ('$("#ehEmp").hidden = !adminMode', "pickerWrap.hidden = !adminMode",
                   "optWeekAll.hidden = !adminMode", "optCustom.hidden = !adminMode",
                   "exportWrap.hidden = !adminMode"):
        assert needle in body, needle


def test_self_only_tabs_are_hidden_in_admin_mode(page):
    assert 'const SELF_ONLY_TABS = ["myclock", "myjobs"]' in page
    assert "if (elevated && adminMode && SELF_ONLY_TABS.includes(name)) ok = false" in page
    assert "if (elevated && !adminMode && ADMIN_ONLY_TABS.includes(name)) ok = false" in page


def test_switching_uses_the_unsaved_edits_guard(page):
    body = page.split("function switchView(")[1].split("function applyRole()")[0]
    assert "guardNavigation(" in body
    assert "state.viewing = own" in body
    assert 'showTab("week")' in body


def test_a_reload_in_self_view_keeps_the_own_sheet(page):
    body = page.split("async function enterApp()")[1].split("function initialsOf")[0]
    assert 'state.viewMode === "self"' in body
    assert body.index("state.viewing = state.user.name") < body.index("applyRole()")


def test_the_buttons_are_wired(page):
    assert 'switchView("admin")' in page and 'switchView("self")' in page


# ── behaviour of the tab matrix, run under node when it is installed ──────────

def _helper_source(page: str) -> str:
    start = page.index("const ADMIN_ONLY_TABS")
    end = page.index("function viewModeStored")
    return page[start:end]


def _tabs(page, role, caps, mode):
    script = _helper_source(page) + f"\nconsole.log(JSON.stringify(tabsFor({json.dumps(role)}, {json.dumps(caps)}, {json.dumps(mode)})));"
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


ADMIN_TABS = {"jobs", "approvals", "clocklog", "toreq", "status"}
SELF_TABS = {"myclock", "myjobs"}


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("role", ["admin", "manager", "accountant", "payroll", "supervisor"])
def test_matrix_for_elevated_roles(page, role):
    adm = _tabs(page, role, None, "admin")
    assert adm["elevated"] and adm["adminMode"]
    shown = {t for t, v in adm["tabs"].items() if v}
    assert ADMIN_TABS <= shown and not (SELF_TABS & shown)
    assert {"week", "people", "pto"} <= shown

    own = _tabs(page, role, None, "self")
    assert own["elevated"] and not own["adminMode"]
    shown = {t for t, v in own["tabs"].items() if v}
    assert shown == {"week", "myclock", "myjobs", "people", "pto"}


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_matrix_for_a_plain_employee_is_unchanged_in_both_modes(page):
    for mode in ("admin", "self"):
        r = _tabs(page, "employee", None, mode)
        assert not r["elevated"] and not r["adminMode"]
        shown = {t for t, v in r["tabs"].items() if v}
        assert shown == {"week", "myclock", "myjobs", "people", "pto"}


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_caps_still_limit_the_pages_in_each_mode(page):
    caps = {"view_others_time": True, "view_others_jobs": True, "view_others_clock": False,
            "view_others_timeoff": True, "view_project_status": False,
            "view_self_jobs": True, "view_self_clock": True, "view_self_timeoff": True}
    adm = _tabs(page, "accountant", caps, "admin")["tabs"]
    assert adm["jobs"] and adm["approvals"] and adm["toreq"]
    assert not adm["clocklog"] and not adm["status"]
    assert not adm["myclock"] and not adm["myjobs"]
    own = _tabs(page, "accountant", caps, "self")["tabs"]
    assert own["myclock"] and own["myjobs"] and own["pto"]
    assert not any(own[t] for t in ADMIN_TABS)
