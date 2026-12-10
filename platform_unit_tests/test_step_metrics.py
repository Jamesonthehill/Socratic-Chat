from datetime import datetime, timedelta, timezone
from copy import deepcopy
from platform_app.step_metrics import track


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
