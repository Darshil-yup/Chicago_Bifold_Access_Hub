"""Regression tests for the 2026-11 audit fixes: CSV formulas, dashboard auth without a password, stale conflict rows."""
import csv
import io

import config
import dashboard_auth
import export_formats as ef


def _csv_cells(value):
    out = ef.to_csv("t", [ef.Col("A")], [[value]]).decode()
    return list(csv.reader(io.StringIO(out)))[1][0]


def test_csv_formula_text_is_neutralised_but_numbers_and_blanks_survive():
    assert _csv_cells('=HYPERLINK("http://x")') == "'=HYPERLINK(\"http://x\")"
    assert _csv_cells("@SUM(A1)") == "'@SUM(A1)"
    assert _csv_cells("+1 312 555 0100") == "'+1 312 555 0100"
    assert _csv_cells("-12.5") == "-12.5" and _csv_cells(-3) == "-3" and _csv_cells(None) == "" and _csv_cells("-") == "-"
    assert _csv_cells("Hanger bracket") == "Hanger bracket"


class _Req:
    def __init__(self, host):
        self.client = type("C", (), {"host": host})()
        self.cookies = {}


def test_no_password_allows_this_pc_only(monkeypatch):
    monkeypatch.setattr(config, "DASHBOARD_PASSWORD", "")
    monkeypatch.setattr(config, "DASHBOARD_IP_ALLOWLIST", [])
    assert dashboard_auth.auth_state(_Req("127.0.0.1"))["allowed"] is True
    assert dashboard_auth.auth_state(_Req("::1"))["allowed"] is True
    remote = dashboard_auth.auth_state(_Req("192.168.1.50"))
    assert remote["allowed"] is False and remote["unprotected"] is True
