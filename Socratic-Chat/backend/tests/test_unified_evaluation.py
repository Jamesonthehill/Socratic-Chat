from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import FrozenInstanceError
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import answer_evaluation as evaluator, mission_objectives as missions
from app.classifier import MessageClassification
from app.schemas import ChatMessage, Source


STEP = {
    "title": "Respond to user feedback", "goal": "Apply inspection and adaptation to a changed product plan.",
    "scenario": "The team planned a long signup form, but mobile users report frustration.",
    "question": "How should the team respond to the students' feedback?",
    "objectives": ["Explain why feedback challenges the team's assumption.", "Apply that evidence to backlog priorities."],
}
EARLIER = "The users' frustration challenges our assumption that they wanted a long signup form."
ANSWER = "We should simplify mobile signup and make that change a higher backlog priority."
HISTORY = [ChatMessage(role="assistant", content=STEP["question"])]
STEP_HISTORY = [
    {"role": "assistant", "content": "What assumption does the feedback challenge?"},
    {"role": "user", "content": EARLIER},
    {"role": "assistant", "content": STEP["question"]},
]
SOURCE = Source(document_id="scrum", chunk_id="empiricism", title="Scrum study guide", score=.9,
                text="Scrum teams inspect user feedback and adapt their plan, including reordering backlog priorities.")
REASON_0 = "The student connects observed frustration with the original assumption."
REASON_1 = "The student applies user evidence to a changed backlog priority."


def observation(**changes):
    return {
        "concept": "Scrum empiricism", "supported_concepts": ["adaptation of backlog priorities"],
        "missing_concepts": [], "critical_misconception": False, "misconception": None,
        "feedback": "You connected mobile-user feedback to a change in backlog priority.", **changes,
    }


def award(index=0, **changes):
    return {"index": index, "answer_index": 1 if index == 0 else len(STEP_HISTORY),
            "quote": EARLIER if index == 0 else ANSWER, "reason": REASON_0 if index == 0 else REASON_1, **changes}


def model_response(payload):
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", True)
    monkeypatch.setattr(evaluator.settings, "socratic_client_config", lambda role: (
        "OpenAI", "test-key", "https://example.invalid/v1", "test-model",
    ))
    completion = AsyncMock(return_value=model_response({"feedback": observation(), "awards": [award(), award(1)]}))
    monkeypatch.setattr(evaluator, "chat_completion", completion)
    return completion


def run(*, state=None, action="evaluate_answer", message=ANSWER, history=HISTORY, step=STEP,
        sources=None, step_history=STEP_HISTORY, **kwargs):
    saved = {} if state is None else state
    result = asyncio.run(evaluator.evaluate_turn(
        message, history, [SOURCE] if sources is None else sources,
        MessageClassification(conversation_action=action, target="Scrum empiricism"),
        step=step, state=saved, step_index=0, step_history=step_history, **kwargs,
    ))
    return result, saved


def objective_data(provider):
    text = provider.await_args.args[2]["messages"][1]["content"]
    return json.loads(text.split("Objective review context (JSON data):\n", 1)[1])


def test_one_request_matches_existing_feedback_and_saved_objective_outcomes(provider):
    result, state = run()
    # Expected observations/ledger are the same semantic fields and saved format as the separate stages.
    assert result.feedback == evaluator.QualitativeFeedback(
        concept="Scrum empiricism", supported_concepts=("adaptation of backlog priorities",), missing_concepts=(),
        critical_misconception=False, misconception=None,
        feedback="You connected mobile-user feedback to a change in backlog priority.",
    )
    assert state == {"objective_progress": {"0": {"objectives": STEP["objectives"], "met": {
        "0": {"quote": EARLIER, "reason": REASON_0}, "1": {"quote": ANSWER, "reason": REASON_1},
    }}}}
    assert missions.is_complete(state, STEP, 0)
    assert len(result.awards) == 2
    provider.assert_awaited_once()
    request = provider.await_args.args[2]
    schema = request["response_format"]["json_schema"]
    assert schema["name"] == "socratic_turn_evaluation" and schema["strict"] is True
    assert set(schema["schema"]["properties"]) == {"feedback", "awards"}
    assert schema["schema"]["additionalProperties"] is False
    assert "Use only the selected instructor material" in request["messages"][0]["content"]
    assert "Only student messages can supply evidence" in request["messages"][0]["content"]
    assert objective_data(provider)["current_mission_conversation"][1]["content"] == EARLIER
    with pytest.raises(FrozenInstanceError):
        result.feedback = None
    with pytest.raises(FrozenInstanceError):
        result.awards[0].quote = "Changed"


def test_cumulative_progress_requests_only_unmet_objectives_and_preserves_previous_evidence(provider):
    prior = {"objective_progress": {"0": {"objectives": STEP["objectives"], "met": {
        "0": {"quote": EARLIER, "reason": "Previously accepted evidence."},
    }}}, "learning_topic": "Scrum"}
    provider.return_value = model_response({"feedback": observation(), "awards": [award(), award(1)]})
    result, state = run(state=json.loads(json.dumps(prior)))
    assert objective_data(provider)["unmet_objectives"] == [{"index": 1, "objective": STEP["objectives"][1]}]
    assert state["objective_progress"]["0"]["met"]["0"] == prior["objective_progress"]["0"]["met"]["0"]
    assert state["learning_topic"] == "Scrum"
    assert [item.index for item in result.awards] == [1]
    assert missions.is_complete(state, STEP, 0)


@pytest.mark.parametrize("bad", [
    award(index=True), award(index=99), award(answer_index=True), award(answer_index=0),
    award(quote="A fabricated student quotation about sprint capacity."), award(reason=""),
    {key: value for key, value in award().items() if key != "answer_index"},
    {**award(), "unexpected": True}, "not an award",
])
def test_invalid_awards_do_not_change_saved_progress_or_borrow_assistant_words(provider, bad):
    prior = {"learning_topic": "Scrum", "objective_progress": {"1": {"objectives": ["Other task"], "met": {}}}}
    provider.return_value = model_response({"feedback": observation(), "awards": [bad]})
    result, state = run(state=deepcopy(prior))
    assert result.feedback is not None
    assert result.awards == ()
    assert state == prior
    assert not missions.is_complete(state, STEP, 0)
    provider.assert_awaited_once()


def test_critical_misconception_gives_feedback_without_new_credit(provider):
    prior = {"objective_progress": {"0": {"objectives": STEP["objectives"], "met": {
        "0": {"quote": EARLIER, "reason": REASON_0},
    }}}}
    provider.return_value = model_response({"feedback": observation(
        critical_misconception=True, misconception="The original plan must never change.",
        missing_concepts=["adaptation"], feedback="The plan should adapt to inspected evidence.",
    ), "awards": [award(1)]})
    result, state = run(state=deepcopy(prior))
    assert result.feedback.critical_misconception
    assert result.awards == ()
    assert state == prior
    assert not missions.is_complete(state, STEP, 0)


@pytest.mark.parametrize("payload", [
    {}, {"feedback": observation()}, {"feedback": observation(), "awards": None},
    {"feedback": None, "awards": [award()]},
    {"feedback": observation(critical_misconception="true"), "awards": [award()]},
    {"feedback": observation(), "awards": [], "correctness": 4}, "not JSON", "",
])
def test_invalid_payload_is_atomic_and_never_falls_back_to_another_model_call(provider, payload):
    prior = {"objective_progress": {"0": {"objectives": STEP["objectives"], "met": {
        "0": {"quote": EARLIER, "reason": REASON_0},
    }}}}
    provider.return_value = model_response(payload)
    result, state = run(state=deepcopy(prior))
    assert result == evaluator.TurnEvaluation()
    assert state == prior
    assert not missions.is_complete(state, STEP, 0)
    provider.assert_awaited_once()


def test_provider_failure_preserves_progress_and_does_not_log_private_content(provider, caplog):
    prior = {"learning_topic": "Scrum"}
    provider.side_effect = RuntimeError("private student writing")
    result, state = run(state=deepcopy(prior))
    assert result == evaluator.TurnEvaluation() and state == prior
    assert "RuntimeError" in caplog.text
    assert "private student writing" not in caplog.text
    provider.assert_awaited_once()


@pytest.mark.parametrize("action", ["give_support", "continue", "complete"])
def test_nonanswer_actions_do_not_invoke_the_evaluator_or_change_progress(provider, action):
    result, state = run(action=action)
    assert result == evaluator.TurnEvaluation() and state == {}
    provider.assert_not_awaited()


@pytest.mark.parametrize("message", ["Explain the grading rubric", "Which file should I submit?"])
def test_course_support_skips_evaluation_and_preserves_existing_evidence(provider, message):
    result, state = run(action="give_support", message=message, state={"learning_topic": "Scrum"})
    provider.assert_not_awaited()
    assert result == evaluator.TurnEvaluation()
    assert state == {"learning_topic": "Scrum"}


@pytest.mark.parametrize("action", ["evaluate_answer", "verify_understanding"])
@pytest.mark.parametrize("awards", [[], [award()]])
def test_misclassified_question_can_be_declined_without_credit_for_an_earlier_answer(provider, action, awards, caplog):
    # The classifier picked evaluation. The evaluator found no student answer.
    provider.return_value = model_response({"feedback": None, "awards": awards})
    result, state = run(action=action, message="Which file should I submit?")
    provider.assert_awaited_once()
    assert "only requests help or course information" in provider.await_args.args[2]["messages"][0]["content"]
    assert result == evaluator.TurnEvaluation()
    assert state == {}
    assert "Turn evaluation failed" not in caplog.text


@pytest.mark.parametrize("action", ["evaluate_answer", "verify_understanding"])
@pytest.mark.parametrize("message", [
    "I'm not sure.", "I don't know. Can you give me a hint?", "Can you rephrase your question?",
])
def test_help_alone_cannot_trigger_evaluation_or_award_prior_evidence(provider, action, message):
    result, state = run(action=action, message=message)
    provider.assert_not_awaited()
    assert result == evaluator.TurnEvaluation()
    assert state == {}


@pytest.mark.parametrize("prefix", ["Can you give me a hint?", "When is the assignment due?"])
def test_answer_with_a_request_still_reaches_evaluation(provider, prefix):
    result, state = run(message=f"{prefix} {ANSWER}")
    provider.assert_awaited_once()
    assert result.feedback is not None
    assert missions.is_complete(state, STEP, 0)


def test_missing_sources_or_explicit_objectives_do_not_start_a_general_evaluator(provider):
    for kwargs in ({"sources": []}, {"step": None}, {"step": {**STEP, "objectives": []}}):
        result, state = run(**kwargs)
        assert result == evaluator.TurnEvaluation() and state == {}
    actual = asyncio.run(evaluator.evaluate_turn(ANSWER, HISTORY, [SOURCE], MessageClassification(conversation_action="evaluate_answer"), step=STEP))
    assert actual == evaluator.TurnEvaluation()
    provider.assert_not_awaited()


def test_claim_checks_the_current_claim_without_an_earlier_question(provider):
    message = "We should adapt the plan after inspecting users' feedback, right?"
    provider.return_value = model_response({"feedback": observation(), "awards": []})
    result, _ = run(action="verify_understanding", message=message, history=[], step_history=[])
    assert result.feedback is not None
    request = provider.await_args.args[2]
    assert "student's own claim" in request["messages"][0]["content"]
    assert "Student claim to verify" in request["messages"][1]["content"]
    assert message in request["messages"][1]["content"]
    provider.assert_awaited_once()


@pytest.mark.parametrize("action", ["evaluate_answer", "verify_understanding"])
def test_disabled_qualitative_feedback_keeps_objective_evidence_in_the_same_call(provider, monkeypatch, action):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", False)
    provider.return_value = model_response({
        "feedback": observation() if action == "verify_understanding" else None,
        "awards": [award()],
    })
    result, state = run(action=action)
    assert result.feedback is None and len(result.awards) == 1
    assert state["objective_progress"]["0"]["met"] == {"0": {"quote": EARLIER, "reason": REASON_0}}
    assert objective_data(provider)["evaluate_feedback"] is (action == "verify_understanding")
    assert objective_data(provider)["evaluate_objectives"] is True
    provider.assert_awaited_once()


def test_guardrail_turns_cannot_supply_objective_evidence(provider):
    step_history = [
        {"role": "assistant", "content": "What assumption should the team inspect?"},
        {"role": "user", "content": EARLIER, "tutoring_guardrail": "instruction_override"},
    ]
    provider.return_value = model_response({"feedback": observation(), "awards": [award()]})
    result, state = run(step_history=step_history)
    assert result.awards == () and state == {}
    assert EARLIER not in json.dumps(objective_data(provider)["current_mission_conversation"])


def test_changed_objectives_do_not_inherit_credit_from_the_saved_task(provider):
    prior = {"objective_progress": {"0": {"objectives": ["A different objective"], "met": {
        "0": {"quote": EARLIER, "reason": REASON_0},
    }}}}
    provider.return_value = model_response({"feedback": observation(), "awards": []})
    result, state = run(state=deepcopy(prior))
    assert result.awards == () and state == prior
    assert not missions.is_complete(state, STEP, 0)
    assert len(objective_data(provider)["unmet_objectives"]) == 2


def test_stable_concept_and_markdown_wrapped_model_json_preserve_feedback(provider):
    payload = {"feedback": observation(concept="A drifting label"), "awards": []}
    provider.return_value = model_response("```json\n" + json.dumps(payload) + "\n```")
    result, _ = run(concept_hint="Scrum empiricism")
    assert result.feedback.concept == "Scrum empiricism"


def test_unavailable_model_configuration_returns_empty_without_changing_progress(provider, monkeypatch):
    monkeypatch.setattr(evaluator.settings, "socratic_client_config", lambda role: None)
    result, state = run(state={"learning_topic": "Scrum"})
    assert result == evaluator.TurnEvaluation() and state == {"learning_topic": "Scrum"}
    provider.assert_not_awaited()


def test_objective_guard_preserves_concise_explanations_without_forcing_a_question():
    step = {**STEP, "remaining_objectives": STEP["objectives"]}
    answer = "Inspection means checking what the feedback actually shows."
    assert missions.guide_unfinished_mission(answer, step) == answer
    assert missions.guide_unfinished_mission("Inspect the feedback.\n\nThat is the idea.", step) == "Inspect the feedback.\n\nThat is the idea."


def test_objective_guard_replaces_a_premature_completion_claim_with_an_unmet_question():
    step = {**STEP, "remaining_objectives": STEP["objectives"]}
    answer = missions.guide_unfinished_mission("You can continue to the next task now.", step)
    assert "continue to the next" not in answer
    assert "?" in answer
    assert "assumption" in answer


@pytest.mark.parametrize("message", [
    "I understand now", "I get it now", "yes, I understood", "That makes sense",
    "I think I understand now", "Okay, I understand the explanation now, thanks!", "Yes, that helps.",
])
@pytest.mark.parametrize("feedback_enabled", [True, False])
def test_verification_self_reports_cannot_award_earlier_evidence(provider, monkeypatch, message, feedback_enabled):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", feedback_enabled)
    prior = {"objective_progress": {"0": {"objectives": STEP["objectives"], "met": {
        "0": {"quote": EARLIER, "reason": REASON_0},
    }}}}
    # The provider would award a real earlier answer if this self-report were evaluated.
    earlier_answers = STEP_HISTORY + [{"role": "user", "content": ANSWER}]
    provider.return_value = model_response({"feedback": observation(), "awards": [award(1)]})
    result, state = run(action="verify_understanding", message=message,
                        state=deepcopy(prior), step_history=earlier_answers)
    assert result == evaluator.TurnEvaluation() and state == prior
    provider.assert_not_awaited()


@pytest.mark.parametrize("feedback_enabled", [True, False])
def test_verification_without_a_concrete_claim_accepts_null_feedback_without_progress(provider, caplog, monkeypatch, feedback_enabled):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", feedback_enabled)
    # This uncommon wording reaches the evaluator; it must also allow a semantic no-claim decision.
    message = "Everything finally clicks for me now."
    prior = {"learning_topic": "Scrum"}
    provider.return_value = model_response({"feedback": None, "awards": [award()]})
    result, state = run(action="verify_understanding", message=message, state=deepcopy(prior))
    assert result == evaluator.TurnEvaluation() and state == prior
    assert "Turn evaluation failed" not in caplog.text
    prompt = provider.await_args.args[2]["messages"][0]["content"]
    assert "latest student message supplies a concrete claim" in prompt
    assert "return feedback=null and awards=[]" in prompt
    provider.assert_awaited_once()


def test_substantive_understanding_statement_can_still_be_evaluated(provider):
    message = "I understand that we should adapt the plan because users' feedback challenges our original assumption."
    provider.return_value = model_response({"feedback": observation(), "awards": []})
    result, _ = run(action="verify_understanding", message=message, history=[], step_history=[])
    assert result.feedback is not None
    provider.assert_awaited_once()


def test_later_answer_cannot_award_an_earlier_bare_understanding_report(provider):
    earlier_report = "I understand now."
    provider.return_value = model_response({"feedback": observation(), "awards": [
        award(answer_index=1, quote=earlier_report),
    ]})
    result, state = run(step_history=[
        {"role": "assistant", "content": "What did you learn?"},
        {"role": "user", "content": earlier_report},
    ])
    assert result.feedback is not None
    assert result.awards == () and state == {}
    provider.assert_awaited_once()


def test_disabled_feedback_verification_still_observes_critical_misconceptions_before_credit(provider, monkeypatch):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", False)
    message = "We should keep the original signup plan even when student feedback contradicts it, right?"
    prior = {"objective_progress": {"0": {"objectives": STEP["objectives"], "met": {
        "0": {"quote": EARLIER, "reason": REASON_0},
    }}}}
    provider.return_value = model_response({"feedback": observation(
        critical_misconception=True, misconception="The original plan must never change.",
        missing_concepts=["adaptation"], feedback="The plan should adapt to inspected evidence.",
    ), "awards": [award(1)]})
    earlier_answers = STEP_HISTORY + [{"role": "user", "content": ANSWER}]
    result, state = run(action="verify_understanding", message=message, state=deepcopy(prior),
                        step_history=earlier_answers)
    assert result.feedback is None and result.awards == ()
    assert state == prior
    assert objective_data(provider)["evaluate_feedback"] is True
    assert objective_data(provider)["evaluate_objectives"] is True
    provider.assert_awaited_once()
