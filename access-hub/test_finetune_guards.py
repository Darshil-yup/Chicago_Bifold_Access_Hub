"""Guards for the fine-tuning pass: each test pins one defect found by measuring the rendered pages."""
import re
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
DASH = (HERE / "templates" / "dashboard.html").read_text(encoding="utf-8")
HUB_CSS = (HERE / "static" / "hub.css").read_text(encoding="utf-8")
TS_HTML = (ROOT / "Timesheet" / "templates" / "timesheet.html").read_text(encoding="utf-8")
TS_ROUTES = (ROOT / "Timesheet" / "routes.py").read_text(encoding="utf-8")


def _lum(hex_):
    r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5))
    f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def _contrast(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_lock_out_grid_cannot_be_wider_than_a_phone():
    # An inline minmax(300px,1fr) beat the 900px media rule and pushed the cards 7px past a 390px screen.
    assert "minmax(300px,1fr)" not in DASH
    assert "minmax(min(300px,100%),1fr)" in DASH


def test_faint_text_colour_is_readable_on_white_and_on_the_sunken_ground():
    for name, text in (("dashboard", DASH), ("hub.css", HUB_CSS), ("timesheet", TS_HTML)):
        m = re.search(r"--faint:\s*(#[0-9A-Fa-f]{6})", text)
        assert m, name
        c = m.group(1)
        assert _contrast(c, "#FFFFFF") >= 4.5, (name, c)
        assert _contrast(c, "#F7F9FC") >= 4.5, (name, c)
    # the dark theme's copy must clear 4.5 on the darkest card colour used
    dark = re.findall(r"--faint:\s*(#[0-9A-Fa-f]{6})", DASH)[1]
    assert _contrast(dark, "#0F1624") >= 4.5


def test_dashboard_phone_block_lifts_every_control_to_40px():
    block = DASH[DASH.index("Phone: every tappable control reaches the 40px floor"):]
    block = block[:block.index("</style>")] if "</style>" in block[:1500] else block[:1500]
    for sel in (".btn.xs", ".btn.sm", ".iconbtn", ".ds-sort", ".em-cellin", "#hb-file", "#inq-rows .inq-open-btn"):
        assert sel in block, sel
    assert block.count("40px") >= 5


def test_timesheet_buttons_sit_on_the_control_height_scale():
    # padding-driven heights landed on 31/33/38px; fixed heights keep them on 36/30
    assert re.search(r"\.btn\.sm \{[^}]*height:var\(--ctl-h-sm\)", TS_HTML)
    assert re.search(r"\n\s*\.btn \{[^}]*padding:0 18px", TS_HTML)
    assert "Phone: every tappable control reaches the 40px floor" in TS_HTML


def test_exports_accept_the_owner_admin_session_without_a_worker_row():
    # /export/render already allowed it; /export.csv and /export.iif answered 401 "Account is deactivated or not found."
    start = TS_ROUTES.index("def _export_load")
    body = TS_ROUTES[start:TS_ROUTES.index("is_elevated = _perm", start)]
    assert "owner_admin" in body
    assert 'db_role = "admin" if owner_admin' in body
    assert "row is None or not row[\"active\"]" in body        # a real worker row that is inactive is still refused


def test_pdf_cells_are_measured_once_not_once_per_page_split():
    import time
    from reportlab.platypus import paragraph

    import export_formats as ef

    calls = {"n": 0}
    orig = paragraph.Paragraph.breakLines

    def counting(self, *a, **k):
        calls["n"] += 1
        return orig(self, *a, **k)

    paragraph.Paragraph.breakLines = counting
    try:
        cols = [{"label": f"C{i}", "key": f"c{i}", "kind": "text"} for i in range(6)]
        rows = [[f"row {r} col {c} text" for c in range(6)] for r in range(300)]
        t = time.time()
        out = ef.to_pdf("T", cols, rows)
        took = time.time() - t
    finally:
        paragraph.Paragraph.breakLines = orig
    cells = 6 * 301
    assert out.startswith(b"%PDF")
    assert calls["n"] <= cells * 1.2, calls["n"]       # was ~3x per cell
    assert took < 30
