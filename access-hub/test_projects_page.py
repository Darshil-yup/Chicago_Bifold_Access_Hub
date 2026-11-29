"""
Guards for the owner dashboard's Projects page.

Projects sits directly under Timesheets in the left rail and carries three
sub-views: Jobs (the list workers book time to), Job hours and Project status.
Those three used to be chips on the Timesheets page; the panels keep their
old ``ts-view-*`` ids and the loaders/endpoints are unchanged. These tests read
the rendered page, like test_dashboard_template.py, because a missing id only
shows up as a JS error in the browser.
"""
import re

import pytest
from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


@pytest.fixture(scope="module")
def page() -> str:
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def _section(page: str, section_id: str) -> str:
    start = page.index(f'id="{section_id}"')
    start = page.rindex("<section", 0, start)
    end = page.index("</section>", start)
    return page[start:end]


@pytest.fixture(scope="module")
def projects(page):
    return _section(page, "detail-projects")


@pytest.fixture(scope="module")
def timesheets(page):
    return _section(page, "detail-timesheets")


# ── the rail ─────────────────────────────────────────────────────────────
def test_nav_has_projects_directly_below_timesheets(page):
    nav = page[page.index('class="hubnav-shell"'):]
    nav = nav[:nav.index("</nav>")]
    labels = re.findall(r'class="hubnav-label">([^<]+)<', nav)
    assert "Timesheets" in labels and "Projects" in labels
    assert labels.index("Projects") == labels.index("Timesheets") + 1
    assert 'href="/dashboard#projects"' in nav


def test_nav_projects_icon_is_an_outline_svg_like_the_others(page):
    nav = page[page.index('class="hubnav-shell"'):]
    row = nav[nav.index('href="/dashboard#projects"'):]
    row = row[:row.index("</a>")]
    assert '<svg viewBox="0 0 24 24">' in row and "<path" in row


# ── the section and its sub-view bar ─────────────────────────────────────
def test_projects_section_is_registered_and_hidden_until_opened(page):
    assert re.search(r'<section class="hub-detail" data-anchor="projects" id="detail-projects" hidden>', page)
    assert '<h2>Projects</h2>' in page


def test_projects_section_is_between_timesheets_and_clock(page):
    assert page.index('id="detail-timesheets"') < page.index('id="detail-projects"') < page.index('id="detail-clock"')


def test_projects_chip_bar_has_the_three_views_in_order(projects):
    bar = projects[projects.index('class="toolbar ts-views pj-views"'):]
    bar = bar[:bar.index("</div>")]
    chips = re.findall(r'data-pj-view="(\w+)">([^<]+)</button>', bar)
    assert chips == [("joblist", "Jobs"), ("jobs", "Job hours"), ("status", "Project status")]
    assert 'class="chip active" data-pj-view="joblist"' in bar          # Jobs is the landing view


@pytest.mark.parametrize("panel_id", ["ts-view-joblist", "ts-view-jobs", "ts-view-status"])
def test_each_projects_view_has_its_panel_inside_the_projects_section(projects, panel_id):
    assert projects.count(f'id="{panel_id}"') == 1


def test_only_the_landing_panel_starts_visible(projects):
    assert re.search(r'id="ts-view-joblist">', projects)
    assert 'id="ts-view-jobs" hidden' in projects and 'id="ts-view-status" hidden' in projects


def test_show_all_projects_switch_lives_on_the_projects_page(page, projects, timesheets):
    assert 'id="pj-filters"' in projects and 'id="ts-show-allprojects"' in projects and 'id="swt-projects"' in projects
    assert 'id="ts-show-allprojects"' not in timesheets and 'id="swt-projects"' not in timesheets
    assert page.count('id="ts-show-allprojects"') == 1


# ── nothing left behind on Timesheets ────────────────────────────────────
def test_timesheets_no_longer_carries_the_moved_views(timesheets):
    for gone in ('data-ts-view="joblist"', 'data-ts-view="jobs"', 'data-ts-view="status"',
                 'id="ts-view-joblist"', 'id="ts-view-jobs"', 'id="ts-view-status"',
                 'id="job-sync-btn"', 'id="jobListTable"', 'id="jobHoursTable"', 'id="projectStatusTable"'):
        assert gone not in timesheets, gone


def test_timesheets_keeps_every_other_chip(timesheets):
    bar = timesheets[timesheets.index('class="toolbar ts-views"'):]
    bar = bar[:bar.index("</div>")]
    assert re.findall(r'data-ts-view="(\w+)"', bar) == ["week", "editor", "people", "history", "pto", "timeoff", "handbook"]
    assert 'data-ts-view="timeoff">Time-off requests</button>' in bar


@pytest.mark.parametrize("element_id", [
    "ts-view-joblist", "job-sync-btn", "job-sync-msg", "job-retired-toggle", "jobListTable", "job-list-rows", "job-list-empty",
    "ts-view-jobs", "jh-q", "jh-from", "jh-to", "jh-clear", "jh-count", "jobHoursTable", "jh-rows", "jh-empty",
    "ts-view-status", "projectStatusTable", "ps-rows", "ps-empty",
])
def test_moved_ids_still_exist_exactly_once(page, element_id):
    assert page.count(f'id="{element_id}"') == 1, element_id


def test_job_list_copy_and_columns_are_unchanged(projects):
    assert "Jobs workers can book time to" in projects
    assert "Sync from Access now" in projects
    for col in ("Job", "Customer", "Type", "Timesheet lines", "In Access"):
        assert col in projects[projects.index('id="jobListTable"'):projects.index('id="job-list-rows"')]


# ── the script ───────────────────────────────────────────────────────────
def test_section_is_registered_with_the_router_and_page_title(page):
    assert re.search(r'HASH_TO_SECTION = \{[^}]*projects: "projects"', page)
    assert re.search(r'projects:\s+\["Projects", "[^"]+"\]', page)


def test_opening_the_page_loads_the_current_view(page):
    assert 'if (key === "projects") switchProjectsView(currentPjView);' in page
    fn = page[page.index("function switchProjectsView(view)"):]
    fn = fn[:fn.index("\n  }\n")]
    assert 'if (view === "joblist") loadJobList();' in fn                    # the Jobs list is re-read on every visit
    assert "loadJobHours()" in fn and "loadProjectStatus()" in fn
    assert 'currentPjView = "joblist"' in page


def test_chips_are_wired_and_the_live_refresh_knows_the_page(page):
    assert 'document.querySelectorAll(".chip[data-pj-view]")' in page
    assert "switchProjectsView(chip.dataset.pjView)" in page
    assert re.search(r'key === "projects"\) \{\s*var pj = \{ joblist: loadJobList, jobs: loadJobHours, status: loadProjectStatus \};', page)


def test_timesheets_view_switcher_only_touches_panels_that_exist(page):
    body = page[page.index("function switchTsView(view)"):]
    body = body[:body.index("\n  }\n")]
    listed = re.search(r'\[("week"[^\]]*)\]\.forEach', body)
    assert listed, "switchTsView's panel list changed shape"
    views = re.findall(r'"(\w+)"', listed.group(1))
    assert views == ["week", "editor", "people", "pto", "timeoff", "handbook", "history"]
    for v in views:
        assert f'id="ts-view-{v}"' in page, f"switchTsView names ts-view-{v}, which the page does not have"
    for gone in ("loadJobHours", "loadProjectStatus", "loadJobList", "loadedTsViews.jobs", "loadedTsViews.status"):
        assert gone not in body, gone


def test_show_all_projects_redraws_the_projects_reports(page):
    handler = page[page.index('tsProjectsBox.addEventListener("change"'):]
    handler = handler[:handler.index("});")]
    assert "showAllProjects = tsProjectsBox.checked" in handler
    assert "rememberFilters()" in handler and "loadedPjViews = {}" in handler and "switchProjectsView(currentPjView)" in handler


def test_narrow_width_chip_bar_scrolls_for_projects_too(page):
    flat = re.sub(r"\s+", " ", page)
    block = flat[flat.index("#detail-projects > .toolbar.ts-views.sticky-tools"):][:700]
    assert "position:static !important" in block and "flex-wrap:nowrap" in block and "overflow-x:auto" in block


# ── .IIF export button ───────────────────────────────────────────────────
def test_iif_is_a_menu_entry_under_the_single_export_button(page):
    # Deliberately changed (again): the menu is built by the shared exportMenu helper; IIF is the extra item of the timesheets wiring.
    assert page.count('id="tse-export"') == 1 and 'class="btn sm" id="tse-export"' in page      # one button, same style as before
    wire = page[page.index('exportWire("tse-export"'):]
    wire = wire[:wire.index("}, { iif: true });")]
    assert '"/api/dashboard/timesheets.iif"' in wire and '"/api/dashboard/timesheets.csv"' in wire
    assert '"IIF (QuickBooks)"' in page and "opts.iif" in page


def test_iif_button_uses_the_same_range_and_people_as_csv(page):
    # Deliberately changed: all formats share one URL builder that reads the range once.
    wire = page[page.index('exportWire("tse-export"'):]
    wire = wire[:wire.index("}, { iif: true });")]
    assert wire.count("exportRangeParams()") == 1


def test_iif_endpoint_the_button_calls_is_a_dashboard_route():
    # OpenAPI lists nested/included routers; app.routes hides them on newer FastAPI.
    paths = set(app.openapi()["paths"])
    assert "/api/dashboard/timesheets.iif" in paths and "/api/dashboard/timesheets.csv" in paths
