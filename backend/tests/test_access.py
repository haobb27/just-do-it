import base64
import importlib.util
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings


def credentials(settings):
    return settings.demo_access_username, settings.demo_access_password.get_secret_value()


def assert_rejected(response, status, code):
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert str(UUID(response.headers["x-request-id"])) == response.json()["error"]["request_id"]
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/v1/status"),
        ("GET", "/api/v1/news"),
        ("GET", "/api/v1/sources"),
        ("GET", "/api/v1/events/00000000-0000-0000-0000-000000000000/analysis"),
        ("POST", "/api/v1/ingestions"),
        ("POST", "/api/v1/demo"),
        ("POST", "/api/v1/news/00000000-0000-0000-0000-000000000000/analyze"),
        ("GET", "/docs"),
        ("GET", "/redoc"),
        ("GET", "/openapi.json"),
        ("OPTIONS", "/api/v1/news"),
        ("POST", "/health"),
    ],
)
def test_anonymous_requests_rejected_before_database(api_app, method, path):
    with TestClient(api_app) as client:
        response = client.request(method, path)
    assert_rejected(response, 401, "ACCESS_UNAUTHORIZED")
    assert response.headers["www-authenticate"] == 'Basic realm="FutureLens", charset="UTF-8"'


@pytest.mark.parametrize(
    "authorization",
    [
        "",
        "Bearer not-a-key",
        "Basic %%%",
        "Basic ",
        "basic dXNlcjpwYXNz",
        "Basic /w==",
        "Basic " + "A" * 4097,
        "Basic YTpi====",
        "Basic YTpi\t",
    ],
)
def test_invalid_credentials_never_leak(api_app, settings, authorization, caplog):
    with TestClient(api_app) as client:
        response = client.get("/api/v1/status", headers={"Authorization": authorization})
    assert_rejected(response, 401, "ACCESS_UNAUTHORIZED")
    assert settings.demo_access_password.get_secret_value() not in response.text + caplog.text
    assert "Authorization" not in caplog.text


@pytest.mark.parametrize(
    "field,value",
    [
        ("demo_access_username", ""),
        ("demo_access_username", "invalid:user"),
        ("demo_access_password", SecretStr("")),
        ("demo_access_password", SecretStr("short")),
    ],
)
def test_missing_access_configuration_fails_closed(api_app, settings, field, value):
    setattr(settings, field, value)
    with TestClient(api_app) as client:
        response = client.get("/api/v1/status")
    assert_rejected(response, 503, "ACCESS_NOT_CONFIGURED")


@pytest.mark.parametrize(
    "host", ["evil.example", "testserver.evil.example", "testserver@evil.example", "testserver/path"]
)
def test_host_rejected_even_with_forwarded_host(api_app, settings, host):
    with TestClient(api_app) as client:
        client.auth = credentials(settings)
        response = client.get("/api/v1/status", headers={"Host": host, "X-Forwarded-Host": "localhost"})
    assert_rejected(response, 400, "HOST_FORBIDDEN")


@pytest.mark.parametrize("host", ["testserver", "localhost:8000", "[::1]:8000"])
def test_authenticated_status(api_app, settings, host):
    with TestClient(api_app) as client:
        client.auth = credentials(settings)
        response = client.get("/api/v1/status", headers={"Host": host})
    assert response.status_code == 200
    assert response.json()["llm"]["configured"] is False
    assert settings.demo_access_password.get_secret_value() not in response.text


@pytest.mark.parametrize("local_mode", [None, "1"])
def test_local_development_allows_loopback_without_credentials(api_app, settings, monkeypatch, local_mode):
    if local_mode is None:
        monkeypatch.delenv("FUTURELENS_LOCAL_DEV", raising=False)
    else:
        monkeypatch.setenv("FUTURELENS_LOCAL_DEV", local_mode)
    settings.demo_access_username = ""
    settings.demo_access_password = SecretStr("")
    with TestClient(api_app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 12345)) as client:
        response = client.get("/api/v1/status", headers={"X-Forwarded-Host": "localhost:3000"})
        assert response.status_code == 200 and "www-authenticate" not in response.headers
        response = client.post("/api/v1/demo", headers={"Origin": "https://demo.example.test"})
        assert_rejected(response, 403, "ORIGIN_FORBIDDEN")


@pytest.mark.parametrize("peer,headers", [
    ("198.51.100.5", {}),
    ("127.0.0.1", {"X-Forwarded-Host": "demo.example.test"}),
    ("127.0.0.1", {"X-Forwarded-For": "198.51.100.5, 127.0.0.1"}),
])
def test_local_development_rejects_non_loopback(api_app, monkeypatch, peer, headers):
    monkeypatch.setenv("FUTURELENS_LOCAL_DEV", "1")
    with TestClient(api_app, base_url="http://127.0.0.1:8000", client=(peer, 12345)) as client:
        response = client.get("/api/v1/status", headers=headers)
        assert_rejected(response, 400, "HOST_FORBIDDEN")


def test_hostile_origin_has_request_id(api_app, settings):
    with TestClient(api_app) as client:
        client.auth = credentials(settings)
        response = client.post("/api/v1/demo", headers={"Origin": "https://evil.example"})
    assert_rejected(response, 403, "ORIGIN_FORBIDDEN")


def test_large_write_has_request_id(api_app, settings):
    with TestClient(api_app) as client:
        client.auth = credentials(settings)
        response = client.post("/api/v1/demo", headers={"Content-Length": "16385"})
    assert_rejected(response, 413, "REQUEST_TOO_LARGE")


def test_separate_config_preserves_original_env(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts" / "init_access.py"
    spec = importlib.util.spec_from_file_location("init_access", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = b"LLM_PROVIDER=disabled\n# preserve original bytes\n"
    (tmp_path / ".env").write_bytes(original)
    path = module.configure_access(tmp_path)
    first = path.read_bytes()
    module.configure_access(tmp_path)
    assert path.read_bytes() == first
    before = Settings(_env_file=path)
    module.configure_access(tmp_path, "https://demo.example.org")
    after = Settings(_env_file=path)
    assert before.demo_access_password == after.demo_access_password
    assert after.demo_access_configured
    assert "demo.example.org" in after.demo_allowed_hosts
    assert "https://demo.example.org" in after.allowed_origins
    assert (tmp_path / ".env").read_bytes() == original
    assert before.llm_provider == after.llm_provider == "disabled"
    for invalid in [
        "http://demo.example.org",
        "https://*.example.org",
        "https://user:pass@example.org",
        "https://example.org/path",
    ]:
        with pytest.raises(ValueError):
            module.configure_access(tmp_path, invalid)


def test_mixed_case_basic_auth(api_app, settings):
    token = base64.b64encode(":".join(credentials(settings)).encode()).decode()
    with TestClient(api_app) as client:
        response = client.get("/api/v1/status", headers={"Authorization": "bAsIc " + token})
    assert response.status_code == 200
