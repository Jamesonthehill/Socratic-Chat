from copy import deepcopy
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.classifier import MessageClassification
from app.monitoring.chat_progress import emit_chat_progress
from app.monitoring.pipeline_diagnostics import capture_pipeline, recent_traces
from app import socratic_service
from app import socratic_pipeline as engines


HEADERS = {"X-Platform-Service": "local-test-token"}


def _payload():
    return {
        "assignment": {"id": str(uuid4()), "title": "Scrum", "tool": "socratic"},
        "attempt": {"id": str(uuid4()), "engine_state": {"socratic": {"phase": "teaching"}}},
        "content": "The team should inspect student feedback.", "request_id": "request-1",
    }


def test_private_trace_query_requires_token_and_enabled_flag(monkeypatch):
    monkeypatch.setenv("PLATFORM_SERVICE_TOKEN", "local-test-token")
    monkeypatch.delenv("LOCAL_SOCRATIC_PIPELINE_LOGS", raising=False)
    client = TestClient(socratic_service.app)
    url = "/internal/platform/pipeline-logs"

    assert client.post(url, json={"assignment_ids": []}).status_code == 401
    assert client.post(url, json={"assignment_ids": []}, headers=HEADERS).status_code == 404
    monkeypatch.setenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "true")
    assert client.post(url, json={"assignment_ids": []}, headers=HEADERS).json() == {"traces": []}
    assert client.post(url, json={"assignment_ids": [], "limit": 101}, headers=HEADERS).status_code == 422


def test_worker_captures_real_message_and_reflection_without_changing_student_result(monkeypatch):
    monkeypatch.setenv("PLATFORM_SERVICE_TOKEN", "local-test-token")
    monkeypatch.setenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "true")
    payload = _payload()
    result = {"reply": "What does that feedback show?", "socratic": {
        "phase": "teaching", "classification": {"conversation_action": "evaluate_answer"},
        "latest_feedback": {"supported_concepts": ["inspection"]},
        "objective_progress": {"0": {"demonstrated": [True]}},
    }}
    original = deepcopy(result)

    async def message(*_args, **_kwargs):
        emit_chat_progress("message_classification_completed")
        return result

    monkeypatch.setattr(engines, "run_turn", message)
    monkeypatch.setattr(engines, "reflect", AsyncMock(return_value={"reply": "Your reflection connects feedback to inspection.",
                                                       "socratic": {"phase": "ready_to_submit"}}))
    client = TestClient(socratic_service.app)
    response = client.post("/internal/platform/message", json=payload, headers=HEADERS)
    assert response.json() == original
    assert result == original
    assert "traces" not in response.json() and "diagnostics" not in str(response.json())
    reflection = {"assignment": payload["assignment"], "attempt": payload["attempt"],
                  "reflection": "Scrum teams inspect feedback and adapt their backlog."}
    assert client.post("/internal/platform/reflect", json=reflection, headers=HEADERS).status_code == 200

    traces = client.post("/internal/platform/pipeline-logs", json={
        "assignment_ids": [payload["assignment"]["id"]],
    }, headers=HEADERS).json()["traces"]
    assert len(traces) == 2
    assert {trace["source"] for trace in traces} == {"conversation", "reflection"}
    assert all(trace["assignment_id"] == payload["assignment"]["id"] for trace in traces)
    assert "objective_progress" in str(traces) and "evaluate_answer" in str(traces)
    assert client.post("/internal/platform/pipeline-logs", json={
        "assignment_ids": [str(uuid4())],
    }, headers=HEADERS).json()["traces"] == []


def test_worker_preserves_error_and_disables_capture_when_flag_is_off(monkeypatch):
    monkeypatch.setenv("PLATFORM_SERVICE_TOKEN", "local-test-token")
    monkeypatch.setenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "true")
    payload = _payload()

    async def fail(*_args, **_kwargs):
        raise HTTPException(503, "Provider unavailable")

    monkeypatch.setattr(engines, "run_turn", fail)
    client = TestClient(socratic_service.app)
    response = client.post("/internal/platform/message", json=payload, headers=HEADERS)
    assert response.status_code == 503
    assert response.json() == {"detail": "Provider unavailable"}
    traces = recent_traces({payload["assignment"]["id"]})
    assert len(traces) == 1 and traces[0]["error"]

    payload = _payload()
    monkeypatch.delenv("LOCAL_SOCRATIC_PIPELINE_LOGS", raising=False)
    monkeypatch.setattr(engines, "run_turn", AsyncMock(return_value={"reply": "Unchanged reply."}))
    assert client.post("/internal/platform/message", json=payload, headers=HEADERS).json() == {"reply": "Unchanged reply."}
    assert recent_traces({payload["assignment"]["id"]}) == []


def test_validated_classifier_decision_is_captured_without_retired_fields(monkeypatch):
    classification = MessageClassification(conversation_action="give_support", assistance_boundary="allowed_help",
                                           target_concepts=("inspection",), subtopic_request=True)
    monkeypatch.setattr(engines, "_tutoring_context", lambda *_args, **_kwargs: {
        "resolved_message": "What is inspection?", "learning_topic": "Scrum",
    })
    monkeypatch.setattr(engines, "classify_message", AsyncMock(return_value=classification))

    import asyncio
    with capture_pipeline() as trace:
        returned, guardrail = asyncio.run(engines._check_tutoring_boundary(
            {}, {"messages": []}, "What is inspection?", history=[],
        ))

    assert returned is classification and guardrail is None
    captured = str(trace.as_dict())
    assert "validated_classification" in captured and "give_support" in captured
    assert "subtopic_request" in captured
    assert not any(field in captured for field in ("message_role", "operational_request", "keyword_scope_match", "humor"))
