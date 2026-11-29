from types import SimpleNamespace

import config
import main


def _req(host="hub.local:8000", scheme="http", xfp=None):
    headers = {"host": host}
    if xfp:
        headers["x-forwarded-proto"] = xfp
    return SimpleNamespace(headers=headers, url=SimpleNamespace(scheme=scheme))


def test_resolve_app_url_prefers_public_app_url(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://hub.example.com/")
    assert main._resolve_app_url(_req()) == "https://hub.example.com/"


def test_resolve_app_url_falls_back_to_host_header(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "")
    assert main._resolve_app_url(_req(host="10.0.0.5:8000")) == "http://10.0.0.5:8000/"


def test_resolve_app_url_honours_forwarded_proto(monkeypatch):
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "")
    assert main._resolve_app_url(_req(xfp="https")) == "https://hub.local:8000/"


def test_reading_the_app_url_on_a_fresh_install_does_not_500(monkeypatch):
    """No URL configured -> falls back to localhost. The read used to run that
    through the save-time validator (which rejects localhost) and 500 the dashboard."""
    monkeypatch.setattr(main.config, "PUBLIC_APP_URL", None)
    monkeypatch.setattr(main, "_stored_app_url", lambda: None)
    got = main.read_app_url_setting({})
    assert got["app_url"] == "http://localhost:8000" and got["configured"] is False


def test_a_configured_lan_url_is_reported_as_configured(monkeypatch):
    monkeypatch.setattr(main, "_stored_app_url", lambda: "http://192.168.1.50:8000/")
    got = main.read_app_url_setting({})
    assert got == {"app_url": "http://192.168.1.50:8000", "configured": True}
