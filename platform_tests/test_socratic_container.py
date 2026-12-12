"""Boundary tests for the isolated Socratic engine service."""
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from platform_app import engines
from app import socratic_pipeline
from app.socratic_service import app as socratic_service


def test_gateway_sends_socratic_start_to_private_service(monkeypatch):
    response = MagicMock()
    response.is_error = False
    response.json.return_value = {"messages": [], "socratic": {"phase": "teaching"}}
    client = MagicMock()
    client.post.return_value = response
    client.__enter__.return_value = client

    monkeypatch.setenv("SOCRATIC_URL", "http://socratic:8003")
    monkeypatch.setenv("PLATFORM_SERVICE_TOKEN", "service-secret")
    monkeypatch.delenv("SOCRATIC_SERVICE_MODE", raising=False)
    monkeypatch.setattr(engines.httpx, "Client", lambda **_kwargs: client)

    result = engines.start(
        {"tool": "socratic", "snapshot": {"config": {}}, "id": "assignment-1"},
        {"id": "attempt-1"},
    )

    assert result["socratic"]["phase"] == "teaching"
    client.post.assert_called_once()
    path = client.post.call_args.args[0]
    assert path == "http://socratic:8003/internal/platform/start"
    assert client.post.call_args.kwargs["json"]["assignment"]["tool"] == "socratic"


def test_socratic_service_requires_the_platform_token():
    with TestClient(socratic_service) as client:
        response = client.post("/internal/platform/start", json={"assignment": {}, "attempt": {}})

    assert response.status_code == 401


def test_socratic_service_handles_an_authorized_start(monkeypatch):
    expected = {"messages": [{"role": "assistant", "content": "What should we examine first?"}], "socratic": {}}
    monkeypatch.setenv("PLATFORM_SERVICE_TOKEN", "test-only-platform-service-secret")
    monkeypatch.setenv("SOCRATIC_SERVICE_MODE", "true")
    monkeypatch.setattr(socratic_pipeline, "start", lambda assignment: expected)

    with TestClient(socratic_service) as client:
        response = client.post(
            "/internal/platform/start",
            headers={"X-Platform-Service": "test-only-platform-service-secret"},
            json={"assignment": {"tool": "socratic", "snapshot": {"config": {}}}, "attempt": {}},
        )

    assert response.status_code == 200
    assert response.json() == expected


def test_socratic_service_retires_public_chat_without_a_pipeline_call(monkeypatch):
    monkeypatch.setenv("PLATFORM_SERVICE_TOKEN", "test-only-platform-service-secret")
    def unexpected_start(*_args, **_kwargs):
        raise AssertionError("Retired general chat must not enter the assignment pipeline.")
    monkeypatch.setattr(socratic_pipeline, "start", unexpected_start)
    with TestClient(socratic_service) as client:
        response = client.post(
            "/internal/platform/public-message",
            headers={"X-Platform-Service": "test-only-platform-service-secret"},
            json={"content": "What is version control?", "history": []},
        )
    assert response.status_code == 410
    assert "objective-based" in response.json()["detail"]


def test_compose_defines_a_private_socratic_service():
    compose = (engines.ROOT / "compose.yaml").read_text()

    assert "  socratic:\n" in compose
    assert "dockerfile: Dockerfile.socratic" in compose
    assert "SOCRATIC_URL: http://socratic:8003" in compose
    assert "socratic: {condition: service_healthy}" in compose
