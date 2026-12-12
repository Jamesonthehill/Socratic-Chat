from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.monitoring.chat_progress import emit_chat_progress
from app.monitoring.pipeline_diagnostics import capture_pipeline, record_model_request
from app.monitoring import pipeline_logs
from platform_app.routes import user


def test_pipeline_capture_redacts_sensitive_data_and_keeps_request_context():
    with capture_pipeline() as trace:
        emit_chat_progress("llm_request_started")
        record_model_request({
            "model": "gpt-6-luna",
            "reasoning_effort": "medium",
            "messages": [
                {"role": "system", "content": "Use examples. Contact instructor@example.test."},
                {"role": "user", "content": "Explain Scrum. My API key is sk-example-secret-token."},
            ],
        })

    assert [event["name"] for event in trace.events] == ["llm_request_started"]
    captured = str(trace.as_dict())
    assert "Explain Scrum" in captured
    assert "instructor@example.test" not in captured
    assert "sk-example-secret-token" not in captured
    assert "redacted" in captured
    record_model_request({"model": "another-model"})
    assert len(trace.model_requests) == 1


def test_pipeline_endpoint_requires_instructor_and_runs_a_scoped_sample(monkeypatch):
    monkeypatch.setenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "true")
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
            "snapshot": {"config": {"guidance_mode": "guided", "learning_steps": [{
                "title": "Plan the Sprint", "goal": "Explain an evidence-based Sprint planning choice.",
                "objectives": ["Justify the planning choice using student feedback."],
                "scenario": "A team is planning a registration feature.",
                "question": "What would you plan for the Sprint?",
            }]}},
        }

    monkeypatch.setattr(pipeline_logs, "get_assignment", load_assignment)
    monkeypatch.setenv("SOCRATIC_URL", "http://127.0.0.1:8003")
    monkeypatch.delenv("SOCRATIC_SERVICE_MODE", raising=False)

    def unexpected_remote_call(*_):
        raise AssertionError("The diagnostic initializer must run in the gateway.")

    monkeypatch.setattr(pipeline_logs.engines, "_call_socratic_service", unexpected_remote_call)

    async def run_sample(_assignment, attempt, message):
        assert len(attempt["messages"]) == 1
        assert attempt["messages"][0]["role"] == "assistant"
        assert "Step 1: Plan the Sprint" in attempt["messages"][0]["content"]
        assert attempt["messages"][0]["content"].endswith("What would you plan for the Sprint?")
        assert attempt["engine_state"]["socratic"]["phase"] == "teaching"
        assert message == pipeline_logs.TEST_MESSAGE
        emit_chat_progress("message_classification_completed")
        record_model_request({
            "model": "gpt-6-luna",
            "messages": [{"role": "system", "content": "Ask a question."}],
        })
        return {"reply": "What would you try first?"}

    monkeypatch.setattr(pipeline_logs.socratic_pipeline, "run_turn", run_sample)
    response = client.post(url, json=payload)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["reply"] == "What would you try first?"
    assert result["events"][0]["name"] == "message_classification_completed"
    assert "Ask a question." in str(result["model_requests"])
    assert result["source"] == "test"
    assert "isolated_read_only_test" in str(result)


def test_live_logs_require_current_instructor_membership_and_filter_worker_data(monkeypatch):
    monkeypatch.setenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "true")
    app = FastAPI()
    app.include_router(pipeline_logs.router)
    instructor_id, another_id, assignment_id, forbidden_id = (uuid4() for _ in range(4))
    account = {"authority_level": 2, "user_id": instructor_id}
    app.dependency_overrides[user] = lambda: account
    client = TestClient(app)
    conn = Mock()
    monkeypatch.setattr(pipeline_logs.store, "connection", lambda: nullcontext(conn))

    def memberships(query, params):
        assert "m.course_role='instructor'" in query and "m.status='approved'" in query
        assert "a.tool='socratic'" in query
        rows = [{"id": assignment_id}] if params == (instructor_id,) else []
        return Mock(fetchall=Mock(return_value=rows))

    conn.execute.side_effect = memberships
    current = {"id": "worker-trace", "assignment_id": str(assignment_id), "started_at": "2026-12-10T12:00:00Z"}
    forbidden = {"id": "private-trace", "assignment_id": str(forbidden_id), "started_at": "2026-12-10T13:00:00Z"}
    remote = AsyncMock(return_value={"traces": [current, forbidden]})
    monkeypatch.setattr(pipeline_logs.engines, "_call_socratic_service_async", remote)
    local = Mock(return_value=[current, {"id": "sample-trace", "assignment_id": str(assignment_id),
                                        "source": "test", "started_at": "2026-12-10T11:00:00Z"}])
    monkeypatch.setattr(pipeline_logs, "recent_traces", local)
    url = "/api/platform/pipeline-logs"

    assert client.get(url).status_code == 403
    remote.assert_not_awaited()
    account["authority_level"] = 1
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert [trace["id"] for trace in response.json()["traces"]] == ["worker-trace", "sample-trace"]
    remote.assert_awaited_once_with("/internal/platform/pipeline-logs", {
        "assignment_ids": [str(assignment_id)], "limit": 100,
    })
    assert [trace["id"] for trace in client.get(url + "?limit=1").json()["traces"]] == ["worker-trace"]
    assert client.get(url + "?limit=101").status_code == 422

    remote.side_effect = HTTPException(503, "Worker unavailable")
    local.return_value = [{"id": "sample-trace", "assignment_id": str(assignment_id),
                           "source": "test", "started_at": "2026-12-10T11:00:00Z"}]
    unavailable = client.get(url)
    assert unavailable.status_code == 200
    assert [trace["id"] for trace in unavailable.json()["traces"]] == ["sample-trace"]
    assert "HTTP 503" in unavailable.json()["warning"]

    account["user_id"] = another_id
    remote.reset_mock()
    assert client.get(url).json()["traces"] == []
    remote.assert_not_awaited()
    account["user_id"] = instructor_id
    conn.execute.side_effect = lambda *_: Mock(fetchall=Mock(return_value=[]))
    assert client.get(url).json()["traces"] == []
    remote.assert_not_awaited()


def test_pipeline_routes_are_disabled_without_local_flag(monkeypatch):
    monkeypatch.delenv("LOCAL_SOCRATIC_PIPELINE_LOGS", raising=False)
    app = FastAPI()
    app.include_router(pipeline_logs.router)
    app.dependency_overrides[user] = lambda: {"authority_level": 1, "user_id": uuid4()}
    client = TestClient(app)

    assert client.get("/api/platform/pipeline-logs").status_code == 404
    assert client.post("/api/platform/pipeline-logs/test", json={"assignment_id": str(uuid4())}).status_code == 404
