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
