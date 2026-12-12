"""Retired quizzes and objective-free attempts cannot bypass task objectives."""
import asyncio
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import settings, socratic_pipeline
from platform_app import routes


OLD_CHECK = {
    "scenario": "A team inspects new signup feedback.", "question": "Which action is incorrect?",
    "options": ["Inspect feedback", "Ignore all feedback", "Discuss the evidence"],
    "incorrect_option_index": 1, "expected_reason": "Ignoring feedback prevents evidence-based adaptation.",
}


@pytest.mark.parametrize("method, suffix, body", [
    ("POST", "step-check", {"request_id": str(uuid4()), "action": "submit", "option_index": 1,
                            "reason": "The team should inspect feedback."}),
    ("POST", "step-checks/draft", {}),
    ("PUT", "step-checks", {"checks": [[OLD_CHECK]], "minimum_step_questions": 2}),
])
def test_retired_quiz_routes_return_gone_without_state_or_model_calls(monkeypatch, method, suffix, body):
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.user] = lambda: {"authority_level": 1, "user_id": str(uuid4())}
    database = Mock(side_effect=AssertionError("Retired quizzes cannot read or change attempts."))
    provider = Mock(side_effect=AssertionError("Retired quizzes cannot call a model."))
    monkeypatch.setattr(routes.store, "connection", database)
    monkeypatch.setattr(routes.store, "locked_attempt", database)
    monkeypatch.setattr(settings, "socratic_client_config", provider)
    monkeypatch.setattr(settings, "llm_client_config", provider)

    response = TestClient(app).request(method, f"/api/platform/assignments/{uuid4()}/{suffix}", json=body)

    assert response.status_code == 410
    assert "objective" in response.json()["detail"].lower()
    database.assert_not_called()
    provider.assert_not_called()


@pytest.mark.parametrize("config", [
    {},
    {"guidance_mode": "basic", "learning_steps": [{"title": "Scrum", "objectives": ["Explain inspection."]}]},
    {"guidance_mode": "guided", "learning_steps": [{"title": "Scrum", "objectives": []}]},
    {"guidance_mode": "guided", "learning_steps": [
        {"title": "Inspection", "objectives": ["Explain inspection."]},
        {"title": "Adaptation", "objectives": []},
    ]},
])
def test_objective_free_configurations_require_instructor_revision(config):
    with pytest.raises(HTTPException) as error:
        socratic_pipeline.require_objectives(config)
    assert error.value.status_code == 409
    assert "objective" in str(error.value.detail).lower()


def test_saved_old_readiness_cannot_bypass_missing_objectives(monkeypatch):
    provider = Mock(side_effect=AssertionError("An incompatible attempt cannot reach a model."))
    monkeypatch.setattr(settings, "socratic_client_config", provider)
    assignment = {"id": str(uuid4()), "title": "Old Scrum assignment", "snapshot": {
        "config": {"guidance_mode": "guided", "learning_steps": [{
            "title": "Inspect feedback", "goal": "Explain inspection.", "objectives": [],
        }]}, "chunks": [],
    }}
    attempt = {"id": str(uuid4()), "messages": [], "engine_state": {"socratic": {
        "phase": "teaching", "learning_step_index": 0, "step_readiness": {"step_index": 0, "ready": True},
    }}}

    with pytest.raises(HTTPException) as error:
        asyncio.run(socratic_pipeline.run_turn(assignment, attempt, "I am ready to continue."))

    assert error.value.status_code == 409
    provider.assert_not_called()


def test_reading_an_old_assignment_does_not_expose_retired_quiz_answers():
    assignment = {"tool": "socratic", "status": "published", "config": {}, "snapshot": {
        "config": {"guidance_mode": "guided", "learning_steps": [{
            "title": "Inspect feedback", "goal": "Explain inspection.", "objectives": ["Explain inspection."],
            "checks": [OLD_CHECK], "source_chunk_id": "chunk-1",
        }]}, "chunks": [],
    }}

    public = routes.public_assignment(assignment)["student_config"]["learning_steps"][0]

    assert "checks" not in public
    assert "incorrect_option_index" not in str(public)


@pytest.mark.parametrize("config", [{}, {"learning_steps": [{"title": "Task", "objectives": ["Explain inspection."]}]}])
def test_old_ready_summary_cannot_bypass_objective_submission_gate(config):
    assignment = {"snapshot": {"config": config}}
    attempt = {"messages": [], "engine_state": {"socratic": {
        "phase": "ready_to_submit", "completion_summary": {"final_comment": "Saved feedback"},
    }}}
    with pytest.raises(HTTPException) as error:
        socratic_pipeline.complete(assignment, attempt)
    assert error.value.status_code == 409


@pytest.mark.parametrize("retired_value", [0, 181, "unused legacy value"])
def test_retired_socratic_limits_do_not_control_or_block_current_drafts(retired_value):
    from platform_app.schemas import SocraticConfig

    supplied = {"learning_path_minutes": retired_value, "minimum_step_questions": retired_value,
                "learning_path_time_limit_seconds": retired_value, "prompt": "Inspect user feedback."}
    config = SocraticConfig.model_validate(supplied).model_dump()
    assert config["prompt"] == supplied["prompt"]
    assert not {"learning_path_minutes", "minimum_step_questions", "learning_path_time_limit_seconds"} & config.keys()
    assert supplied["learning_path_minutes"] == retired_value


def test_retiring_socratic_limits_does_not_change_other_chatbot_requirements():
    from platform_app.schemas import DebateConfig

    config = DebateConfig.model_validate({"scenario": "Discuss the consequences of changing a product plan.",
                                         "minimum_messages": 5})
    assert config.minimum_messages == 5
