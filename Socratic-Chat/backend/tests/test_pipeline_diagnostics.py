from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.monitoring import pipeline_diagnostics as diagnostics
from app.monitoring.chat_progress import emit_chat_progress, reset_progress_sink, set_progress_sink


def request(content="Explain the evidence.", *, user="My reasoning is incomplete."):
    return {
        "model": "gpt-6-luna",
        "reasoning_effort": "medium",
        "messages": [
            {"role": "system", "content": content},
            {"role": "user", "content": user},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "test_classifier", "schema": {"type": "object"}},
        },
    }


def response(content='{"conversation_action":"give_support","subtopic_request":true}'):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=8, total_tokens=20),
        model="gpt-6-luna",
        id="completion-test",
    )


def metadata():
    return {"id": str(uuid4()), "title": "Local diagnostics assignment", "tool": "socratic"}


def all_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from all_strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from all_strings(item)


@pytest.fixture(autouse=True)
def local_diagnostics(monkeypatch):
    monkeypatch.setenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "true")
    diagnostics.clear_traces()
    yield
    diagnostics.clear_traces()


def test_capture_records_sanitized_messages_instructions_output_and_parsed_json():
    key = "sk-diagnosticSecret12345"
    with diagnostics.capture_pipeline() as trace:
        call_id = diagnostics.record_model_request(request(
            f"Contact instructor@example.test. api_key={key}",
            user="learner@example.test asks for evidence",
        ))
        diagnostics.record_model_response(call_id, response(
            '{"conversation_action":"give_support","contact":"learner@example.test"}'
        ))
        trace.reply = "Please explain your evidence to learner@example.test."

    data = trace.as_dict()
    calls = data["model_requests"]
    assert call_id == 1
    assert len(calls) == 1
    call = calls[0]
    assert call["stage"] == "test_classifier"
    assert call["model"] == "gpt-6-luna"
    assert call["reasoning_effort"] == "medium"
    assert call["messages"][0]["role"] == "system"
    assert call["messages"][1]["role"] == "user"
    assert call["instructions"][0]["role"] == "system"
    assert call["parsed_output"]["conversation_action"] == "give_support"
    assert call["usage"]["total_tokens"] == 20
    assert call["duration_ms"] >= 0
    serialized = json.dumps(data)
    assert "[redacted email]" in serialized
    assert "[redacted secret]" in serialized
    assert "instructor@example.test" not in serialized
    assert "learner@example.test" not in serialized
    assert key not in serialized


def test_plain_text_output_stays_visible_without_inventing_a_parsed_object():
    with diagnostics.capture_pipeline() as trace:
        call_id = diagnostics.record_model_request(request())
        diagnostics.record_model_response(call_id, response("Which evidence supports your claim?"))
    call = trace.as_dict()["model_requests"][0]
    assert call["output"] == "Which evidence supports your claim?"
    assert call.get("parsed_output") is None


def test_provider_error_contains_metadata_without_exception_body_or_credentials():
    class ProviderError(RuntimeError):
        status_code = 429
        body = {"error": "PRIVATE_PROVIDER_ERROR_BODY", "api_key": "sk-secretError98765"}

    error = ProviderError("PRIVATE_PROVIDER_ERROR_BODY learner@example.test sk-secretError98765")
    with diagnostics.capture_pipeline() as trace:
        call_id = diagnostics.record_model_request(request())
        diagnostics.record_model_error(call_id, error)
        trace.fail(error)
    data = trace.as_dict()
    call = data["model_requests"][0]
    assert call["error"]["type"] == "ProviderError"
    assert call["error"]["status_code"] == 429
    assert call["duration_ms"] >= 0
    assert data["error"] == "ProviderError (HTTP 429)"
    assert data["status"] == "attention"
    serialized = json.dumps(data)
    assert "PRIVATE_PROVIDER_ERROR_BODY" not in serialized
    assert "sk-secretError98765" not in serialized
    assert "learner@example.test" not in serialized


def test_validated_decisions_are_separate_from_model_output_without_retired_fields():
    classifier_values = {
        "conversation_action": "evaluate_answer",
        "assistance_boundary": "allowed_help",
        "target_concepts": ["empiricism"],
        "retrieval_query": "Scrum empiricism feedback",
        "subtopic_request": False,
    }
    with diagnostics.capture_pipeline() as trace:
        call_id = diagnostics.record_model_request(request())
        diagnostics.record_model_response(call_id, response('{"conversation_action":"give_support"}'))
        diagnostics.record_pipeline_decision("classification", classifier_values)
        trace.record_decision("readiness", {"ready": False, "reason": "More evidence needed."})
        trace.record_decision("redaction", {"authorization": "Bearer privateToken123", "email": "learner@example.test"})
    data = trace.as_dict()
    assert data["model_requests"][0]["parsed_output"]["conversation_action"] == "give_support"
    assert data["decisions"][0]["name"] == "classification"
    assert data["decisions"][0]["data"] == classifier_values
    assert data["decisions"][1]["data"]["ready"] is False
    assert "privateToken123" not in json.dumps(data["decisions"])
    assert "learner@example.test" not in json.dumps(data["decisions"])
    for retired in ("message_role", "route", "operational_request", "assessment_candidate", "keyword_scope_match", "humor", "retrieval_subqueries"):
        assert retired not in data["decisions"][0]["data"]


def test_capture_composes_progress_sink_and_restores_it_afterward():
    received = []
    token = set_progress_sink(lambda name, fields: received.append((name, fields)))
    try:
        emit_chat_progress("before", value=1)
        with diagnostics.capture_pipeline() as trace:
            emit_chat_progress("during", value=2)
        emit_chat_progress("after", value=3)
    finally:
        reset_progress_sink(token)
    assert received == [("before", {"value": 1}), ("during", {"value": 2}), ("after", {"value": 3})]
    assert [event["name"] for event in trace.events] == ["during"]
    assert diagnostics.record_model_request(request()) is None
    assert len(trace.model_requests) == 0


def test_nested_async_captures_keep_conversations_and_reset_context_separate():
    async def conversation(label):
        with diagnostics.capture_pipeline() as trace:
            call_id = diagnostics.record_model_request(request(user=label))
            await asyncio.sleep(0)
            diagnostics.record_model_response(call_id, response(label))
            emit_chat_progress(label)
        return trace.as_dict()

    async def run():
        return await asyncio.gather(conversation("student-one"), conversation("student-two"))

    first, second = asyncio.run(run())
    assert first["model_requests"][0]["output"] == "student-one"
    assert second["model_requests"][0]["output"] == "student-two"
    assert [event["name"] for event in first["events"]] == ["student-one"]
    assert [event["name"] for event in second["events"]] == ["student-two"]
    assert "student-two" not in json.dumps(first)
    assert "student-one" not in json.dumps(second)
    assert diagnostics.record_model_request(request()) is None


def test_trace_limits_cap_strings_model_calls_and_progress_events():
    with diagnostics.capture_pipeline() as trace:
        identifiers = [diagnostics.record_model_request(request("a" * 40_000)) for _ in range(25)]
        for call_id in identifiers:
            diagnostics.record_model_response(call_id, response("b" * 40_000))
        for index in range(120):
            emit_chat_progress(f"event-{index}")
    data = trace.as_dict()
    assert identifiers[:20] == list(range(1, 21))
    assert identifiers[20:] == [None] * 5
    assert len(data["model_requests"]) == 20
    assert len(data["events"]) == 100
    assert max(map(len, all_strings(data))) <= 32_000


def test_registry_scopes_assignments_bounds_history_and_returns_deep_copies():
    assignment = metadata()
    other = metadata()
    for index in range(105):
        with diagnostics.capture_pipeline(assignment=assignment, attempt={"id": f"attempt-{index}"}, source="test") as trace:
            trace.reply = f"reply-{index}"
    rows = diagnostics.recent_traces({assignment["id"]}, limit=200)
    assert len(rows) == 100
    assert {row["reply"] for row in rows} == {f"reply-{index}" for index in range(5, 105)}
    assert diagnostics.recent_traces({other["id"]}) == []
    assert len(diagnostics.recent_traces({assignment["id"]}, limit=3)) == 3
    rows[0]["model_requests"].append({"model": "MUTATED"})
    fresh = diagnostics.recent_traces({assignment["id"]})
    assert all(not row["model_requests"] for row in fresh)


def test_registry_is_disabled_by_default_and_does_not_store_unscoped_captures(monkeypatch):
    assignment = metadata()
    monkeypatch.delenv("LOCAL_SOCRATIC_PIPELINE_LOGS", raising=False)
    assert not diagnostics.enabled()
    with diagnostics.capture_pipeline(assignment=assignment, attempt={"id": "disabled-attempt"}, source="test") as trace:
        trace.reply = "Private transient reply."
    assert diagnostics.recent_traces({assignment["id"]}) == []
    monkeypatch.setenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "true")
    with diagnostics.capture_pipeline() as trace:
        trace.reply = "No assignment metadata."
    assert diagnostics.recent_traces({assignment["id"]}) == []


def test_trace_summary_identifies_assignment_attempt_and_source():
    course_id = str(uuid4())
    assignment = {
        **metadata(), "course_id": course_id,
        "snapshot": {"course": {"id": course_id, "title": "Software engineering"}},
    }
    attempt = {"id": str(uuid4()), "engine_state": {"socratic": {"learning_step_index": 2}}}
    with diagnostics.capture_pipeline(assignment=assignment, attempt=attempt, source="chat") as trace:
        trace.reply = "Which evidence would you inspect?"
    data = trace.as_dict()
    assert data["id"] == data["trace_id"]
    assert data["assignment_id"] == assignment["id"]
    assert data["assignment_title"] == assignment["title"]
    assert data["course_id"] == course_id
    assert data["course_title"] == "Software engineering"
    assert data["step_index"] == 2
    assert data["source"] == "chat"
    assert data["diagnostic"] is False
    assert data["status"] == "complete"
    assert data["elapsed_ms"] >= 0
    assert data["duration_ms"] >= 0
    assert data["started_at"]


def test_llm_client_captures_prepared_request_and_response(monkeypatch):
    from unittest.mock import AsyncMock
    from app.llm_client import chat_completion

    completion = response("What evidence would change the team's plan?")
    provider = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(return_value=completion))),
        close=AsyncMock(),
    )
    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: provider)
    original = {**request(), "temperature": 0, "max_tokens": 300}
    with diagnostics.capture_pipeline() as trace:
        actual = asyncio.run(chat_completion("sk-not-recorded123", "https://example.invalid/v1", original))
    assert actual is completion
    prepared = provider.chat.completions.create.await_args.kwargs
    assert "temperature" not in prepared
    assert "max_tokens" not in prepared
    assert prepared["max_completion_tokens"] >= 4096
    call = trace.as_dict()["model_requests"][0]
    assert call["reasoning_effort"] == "medium"
    assert call["output"] == completion.choices[0].message.content
    assert call["duration_ms"] >= 0
    assert "sk-not-recorded123" not in json.dumps(trace.as_dict())
    provider.close.assert_awaited_once()


def test_llm_client_captures_provider_failure_and_keeps_original_exception(monkeypatch):
    from unittest.mock import AsyncMock
    from app.llm_client import chat_completion

    error = RuntimeError("PRIVATE_CLIENT_FAILURE_BODY sk-not-recorded456")
    provider = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=AsyncMock(side_effect=error))),
        close=AsyncMock(),
    )
    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: provider)
    with diagnostics.capture_pipeline() as trace:
        with pytest.raises(RuntimeError) as caught:
            asyncio.run(chat_completion("sk-not-recorded456", "https://example.invalid/v1", request()))
    assert caught.value is error
    call = trace.as_dict()["model_requests"][0]
    assert call["error"]["type"] == "RuntimeError"
    assert call["duration_ms"] >= 0
    serialized = json.dumps(trace.as_dict())
    assert "PRIVATE_CLIENT_FAILURE_BODY" not in serialized
    assert "sk-not-recorded456" not in serialized
    provider.close.assert_awaited_once()
