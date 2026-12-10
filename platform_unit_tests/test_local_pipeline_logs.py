from contextlib import nullcontext
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.chat_progress import emit_chat_progress
from app.pipeline_diagnostics import capture_pipeline, record_model_request
from platform_app import pipeline_logs
from platform_app.routes import user


def test_pipeline_capture_excludes_user_messages_and_redacts_instructions():
    with capture_pipeline() as trace:
        emit_chat_progress("llm_request_started", user_message="private")
        record_model_request({
            "model": "gpt-6-luna",
            "reasoning_effort": "medium",
            "messages": [
                {"role": "system", "content": "Use examples. Contact instructor@example.test."},
                {"role": "user", "content": "This text must stay private."},
            ],
        })

    assert [event["name"] for event in trace.events] == ["llm_request_started"]
    assert "private" not in str(trace.events)
    assert trace.model_requests == [{
        "model": "gpt-6-luna",
        "stage": "model_request",
        "reasoning_effort": "medium",
        "instructions": [{
            "role": "system", "text": "Use examples. Contact [redacted email].", "truncated": False,
        }],
    }]
    record_model_request({"model": "another-model"})
    assert len(trace.model_requests) == 1


def test_pipeline_endpoint_requires_instructor_and_runs_a_scoped_sample(monkeypatch):
    app = FastAPI()
    app.include_router(pipeline_logs.router)
    account = {"authority_level": 2, "user_id": uuid4()}
    app.dependency_overrides[user] = lambda: account
    client = TestClient(app)
    assignment_id = uuid4()
    url = "/api/platform/pipeline-logs/test"
    payload = {"assignment_id": str(assignment_id)}
    assert client.post(url, json=payload).status_code == 403

    account["authority_level"] = 1
    monkeypatch.setattr(pipeline_logs.store, "connection", lambda: nullcontext(None))

    def load_assignment(_conn, requested_id, current_account, *, manage):
        assert requested_id == assignment_id and current_account == account and manage
        return {
            "id": assignment_id, "tool": "socratic", "title": "Practice", "status": "published",
            "snapshot": {"config": {"prompt": "What would you plan for the Sprint?"}},
        }

    monkeypatch.setattr(pipeline_logs, "get_assignment", load_assignment)
    monkeypatch.setenv("SOCRATIC_URL", "http://127.0.0.1:8003")
    monkeypatch.delenv("SOCRATIC_SERVICE_MODE", raising=False)

    def unexpected_remote_call(*_):
        raise AssertionError("The diagnostic initializer must run in the gateway.")

    monkeypatch.setattr(pipeline_logs.engines, "_call_socratic_service", unexpected_remote_call)

    async def run_sample(_assignment, attempt, message):
        assert attempt["messages"] == [{"role": "assistant", "content": "What would you plan for the Sprint?"}]
        assert attempt["engine_state"]["socratic"]["phase"] == "teaching"
        assert message == pipeline_logs.TEST_MESSAGE
        emit_chat_progress("message_classification_completed")
        record_model_request({
            "model": "gpt-6-luna",
            "messages": [{"role": "system", "content": "Ask a question."}],
        })
        return {"reply": "What would you try first?"}

    monkeypatch.setattr(pipeline_logs.engines, "_socratic_message", run_sample)
    response = client.post(url, json=payload)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["reply"] == "What would you try first?"
    assert result["events"][0]["name"] == "message_classification_completed"
    assert result["model_requests"][0]["instructions"][0]["text"] == "Ask a question."
