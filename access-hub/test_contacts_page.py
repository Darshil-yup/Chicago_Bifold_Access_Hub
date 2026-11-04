import re

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)
IDS = ["detail-contacts", "ct-search", "ct-type", "ct-state", "ct-active", "ct-add", "ct-export", "ct-synced", "ct-rows",
       "ct-count", "ct-prev", "ct-next", "ct-page", "ct-panel", "ct-dialog"]


def _page():
    r = client.get("/dashboard")
    assert r.status_code == 200
    return r.text


def test_dashboard_has_the_contacts_section_and_every_id_the_script_reads():
    html = _page()
    for i in IDS:
        assert f'id="{i}"' in html, i
    assert 'data-anchor="contacts"' in html


def test_nav_links_to_contacts():
    assert "/dashboard#contacts" in _page()


def test_script_never_asks_for_secret_fields():
    html = _page()
    block = html[html.index("/* contacts module */"):html.index("/* end contacts module */")]
    assert not re.search(r"password|profile_picture|documents", block, re.I)


def test_failed_first_load_can_be_retried():
    html = _page()
    block = html[html.index("/* contacts module */"):html.index("/* end contacts module */")]
    show = block[block.index("function show()"):]
    assert ".catch(" in show and "st.loaded = false" in show.split(".catch(")[1]
