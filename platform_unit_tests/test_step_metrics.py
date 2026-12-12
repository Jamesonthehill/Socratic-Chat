from datetime import datetime, timedelta, timezone
from copy import deepcopy

import pytest
from app.monitoring.learning_journey import summarize_submissions
from app.monitoring.step_metrics import track


def test_question_counts_and_transition_survive_saved_state():
    start = datetime(2026, 11, 11, tzinfo=timezone.utc)
    state = {"learning_step_index": 0, "phase": "teaching"}
    track(state, now=start)
    saved = deepcopy(state)
    state["conversation_action"] = "continue"
    track(state, previous=saved, student_message="Why inspect the backlog?", now=start + timedelta(seconds=20))
    state["conversation_action"] = "evaluate_answer"
    track(state, student_message="It exposes stale assumptions.", now=start + timedelta(seconds=40))
    previous = deepcopy(state)
    state["learning_step_index"] = 1
    track(state, previous=previous, now=start + timedelta(seconds=60))
    assert state["step_metrics"]["0"]["elapsed_seconds"] == 60
    assert state["step_metrics"]["0"]["student_questions"] == 1
    assert state["step_metrics"]["0"]["student_messages"] == 2
    assert state["step_metrics"]["1"]["student_questions"] == 0
    state["phase"] = "ready_to_submit"
    track(state, now=start + timedelta(seconds=90))
    assert state["step_metrics"]["1"]["elapsed_seconds"] == 30
    track(state, now=start + timedelta(seconds=150))
    assert state["step_metrics"]["1"]["elapsed_seconds"] == 30


def test_basic_chat_has_no_step_metrics():
    state = {"phase": "teaching"}
    track(state, student_message="What should I do next?")
    assert "step_metrics" not in state


def test_support_questions_count_without_counting_plain_uncertainty():
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "give_support"}
    track(state, student_message="I’m stuck.")
    track(state, student_message="What does stock mean?")

    metrics = state["step_metrics"]["0"]
    assert metrics["student_messages"] == 2
    assert metrics["student_questions"] == 1


@pytest.mark.parametrize("message", [
    "Just tell me what inspection means",
    "Answer directly",
    "Explain empiricism",
    "Please explain why the team inspects feedback",
    "Could you please define adaptation",
    "Help me understand the backlog",
])
def test_punctuation_free_explanation_requests_count_as_support_questions(message):
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "give_support"}
    track(state, student_message=message)

    assert state["step_metrics"]["0"]["student_messages"] == 1
    assert state["step_metrics"]["0"]["student_questions"] == 1


@pytest.mark.parametrize("message", ["I don't know", "I'm not sure", "I'm still confused", "I’m stuck."])
def test_support_uncertainty_without_a_request_does_not_count_as_a_question(message):
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "give_support"}
    track(state, student_message=message)

    assert state["step_metrics"]["0"]["student_messages"] == 1
    assert state["step_metrics"]["0"]["student_questions"] == 0


def test_saved_direct_action_keeps_its_historical_question_count():
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "direct"}
    track(state, student_message="Explain inspection")

    assert state["step_metrics"]["0"]["student_questions"] == 1


def test_legacy_lookups_without_current_status_keep_their_historical_question_counts():
    for classification in (
        {"operational_request": "list_documents"},
        {"route": "course_or_app_info"},
    ):
        state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "give_support",
                 "classification": classification}
        track(state, student_message="Just tell me what documents are available")

        assert state["step_metrics"]["0"]["student_messages"] == 1
        assert state["step_metrics"]["0"]["student_questions"] == 0


def test_current_learning_status_overrides_stale_saved_operation_and_route():
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "give_support",
             "dialogue_status": "requesting_support", "classification": {
                 "route": "course_or_app_info", "operational_request": "list_documents",
             }}
    track(state, student_message="Why does the team inspect feedback?")

    assert state["step_metrics"]["0"]["student_questions"] == 1


def test_course_and_concept_questions_use_the_same_support_counter():
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "give_support",
             "dialogue_status": "requesting_support"}
    track(state, student_message="When is the deadline?")
    track(state, student_message="What is inspection?")

    assert state["step_metrics"]["0"]["student_questions"] == 2
    assert state["step_metrics"]["0"]["student_messages"] == 2


def test_submission_report_counts_student_turns_independently_of_step_questions():
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "give_support"}
    question = "When is the assignment due?"
    answer = "Checking stock avoids charging for unavailable items."
    track(state, student_message=question)
    state["conversation_action"] = "evaluate_answer"
    track(state, student_message=answer)
    attempt = {
        "status": "completed", "student_id": "1", "student_name": "Student",
        "created_at": None, "completed_at": None, "engine_state": {"socratic": state},
        "messages": [{"role": "user", "content": question}, {"role": "user", "content": answer}],
        "student_reflection": "",
    }

    report = summarize_submissions([{"title": "Check stock"}], [attempt])

    assert state["step_metrics"]["0"]["student_questions"] == 1
    assert report["submissions"][0]["question_attempts"] == 2


@pytest.mark.parametrize("message", ["I understand now.", "I get it now.", "Yes, I understood.", "That makes sense."])
def test_merged_verification_self_reports_do_not_count_as_student_questions(message):
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": "verify_understanding"}
    track(state, student_message=message)
    assert state["step_metrics"]["0"]["student_messages"] == 1
    assert state["step_metrics"]["0"]["student_questions"] == 0


@pytest.mark.parametrize("action", ["verify_understanding", "verify_claim"])
def test_merged_and_saved_verification_claims_keep_their_question_count(action):
    state = {"learning_step_index": 0, "phase": "teaching", "conversation_action": action}
    track(state, student_message="Checking stock first prevents charging for missing items, right?")
    assert state["step_metrics"]["0"]["student_questions"] == 1
