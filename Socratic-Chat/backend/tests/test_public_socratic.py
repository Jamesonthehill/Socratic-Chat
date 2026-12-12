"""Retired chat URLs guide older clients to assignment-based learning."""
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import main, settings


@pytest.mark.parametrize("path, payload", [
    ("/api/chat", {"message": "What is Scrum?", "course_id": "course-1"}),
    ("/api/chat/stream", {"message": "What is Scrum?", "course_id": "course-1"}),
    ("/api/public/socratic", {"message": "What is Scrum?", "engine_state": {"phase": "teaching"}}),
    ("/api/chat/sample-answer", {"course_id": "course-1", "tutor_question": "Why inspect feedback?"}),
])
def test_retired_chat_urls_return_gone_without_auth_database_or_model_calls(monkeypatch, path, payload):
    provider = Mock(side_effect=AssertionError("A retired endpoint must not choose a model."))
    database = Mock(side_effect=AssertionError("A retired endpoint must not read or save a conversation."))
    monkeypatch.setattr(settings, "socratic_client_config", provider)
    monkeypatch.setattr(settings, "llm_client_config", provider)
    monkeypatch.setattr(main.db, "get_connection", database)
    client = TestClient(main.app)

    response = client.post(path, json=payload)

    assert response.status_code == 410
    assert "published Socratic assignment" in response.json()["detail"]
    assert "task objectives" in response.json()["detail"]
    provider.assert_not_called()
    database.assert_not_called()
