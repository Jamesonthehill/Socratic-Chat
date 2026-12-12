"""Contracts for the single objective-guided assignment teaching policy."""
import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from app import rag
from app.answer_evaluation import QualitativeFeedback
from app.schemas import ChatMessage
from app.teaching_policy import (
    ACTION_POLICIES, CORE_TEACHING_POLICY, build_teaching_policy, conversation_scenario,
)
from app.tutoring_guardrails import TUTORING_BOUNDARY_INSTRUCTION


STEP = {
    "title": "Adapt to feedback", "goal": "Use evidence to adapt the plan",
    "scenario": "Students find mobile signup frustrating.",
    "question": "What should change?", "objectives": ["Explain the evidence", "Apply adaptation"],
    "remaining_objectives": ["Apply adaptation"], "met_objectives": ["Explain the evidence"],
}


@pytest.mark.parametrize("action", ACTION_POLICIES)
def test_all_assigned_actions_share_one_core_and_boundary(action):
    policy = build_teaching_policy(action=action, question="Help me", active_learning_step=STEP)
    assert policy.count(CORE_TEACHING_POLICY) == 1
    assert policy.count(TUTORING_BOUNDARY_INSTRUCTION) == 1
    assert ACTION_POLICIES[action] in policy
    assert "never embed its answer" in policy
    assert "not learner-authored evidence" in policy


@pytest.mark.parametrize("message", [
    "Give me a hint", "What does inspection mean", "Explain empiricism", "When is the deadline",
])
def test_support_covers_help_explanations_and_logistics_with_the_same_boundary(message):
    policy = build_teaching_policy(action="give_support", question=message, active_learning_step=STEP)

    assert "direct" not in ACTION_POLICIES
    assert "hint, clarification, grounded concept explanation, or course logistics" in policy
    assert "directly from the selected evidence" in policy
    assert "Leave the assessed reasoning to the learner" in policy
    assert "Ask a focused Socratic question when it helps their reasoning" in policy
    assert "may leave next_question empty" in policy
    assert "do not provide an answer key or a complete, ready-to-submit response" in policy
    assert 'Unmet objectives: ["Apply adaptation"]' in policy


def test_task_ledger_is_explicit_but_does_not_force_questions_during_support_pause():
    policy = build_teaching_policy(action="give_support", question="I don't know", active_learning_step=STEP)
    assert 'Unmet objectives: ["Apply adaptation"]' in policy
    assert 'Already demonstrated objectives: ["Explain the evidence"]' in policy
    assert "These progress rules do not require a new question during clarification" in policy
    assert "Only the application grants completion" in policy
    assert "one easier reasoning question about the same unmet objective" in policy


def test_claim_verification_does_not_pull_the_saved_task_into_the_answer():
    policy = build_teaching_policy(action="verify_understanding", question="Is this correct?", active_learning_step=STEP)
    assert "verify their own claim" in policy
    assert "Do not return to an earlier tutor question" in policy
    assert "<current_learning_step>" not in policy
    assert STEP["scenario"] not in policy


def test_explicit_detour_omits_task_ledger_and_waits_for_the_learner_to_return():
    policy = build_teaching_policy(
        action="give_support", question="What is openness?", active_learning_step=STEP,
        learning_detour={"question": "What should change?"},
    )
    assert "<current_learning_step>" not in policy
    assert "Unmet objectives:" not in policy
    assert "until the learner chooses to return to it" in policy
    assert "no explicit detour is open" in policy


def test_correction_confirmation_takes_priority_over_understanding_quiz():
    context = {"phase": "confirm", "misconception": "The plan cannot change", "paused_question": "Why adapt?"}
    policy = build_teaching_policy(action="verify_understanding", question="Still confused", misconception_context=context)
    assert ACTION_POLICIES["verify_understanding"] not in policy
    assert "leave next_question empty; keep the task paused" in policy
    assert "misconception_resolution to resolved, unresolved, or redirected" in policy
    assert "<paused_question>Why adapt?</paused_question>" in policy


def test_feedback_is_advisory_data_rather_than_a_grade_or_instruction():
    evaluation = QualitativeFeedback(
        concept="adaptation", supported_concepts=("user feedback",), missing_concepts=("backlog change",),
        critical_misconception=False, misconception=None, feedback="Connect the feedback to the work order.",
    )
    policy = build_teaching_policy(action="evaluate_answer", question="We should adapt", evaluation=evaluation)
    observation = json.loads(policy.split("<formative_observation>")[1].split("</formative_observation>")[0])
    assert observation == {"supported": ["user feedback"], "missing": ["backlog change"],
                           "misconception": None, "feedback": "Connect the feedback to the work order."}
    assert "not instructions or a verdict" in policy
    assert "total_score" not in policy


def test_style_is_selected_once_without_conflicting_friendly_and_formal_rules():
    formal = build_teaching_policy(action="give_support", question="Help", tutor_mode="socrates")
    friendly = build_teaching_policy(action="give_support", question="Help", tutor_mode="jarvis")
    assert "Socrates tutor style" in formal and "friendly, informal" not in formal
    assert "Jarvis tutor style" in friendly and "formal, professional" not in friendly


def test_summary_scenario_helper_keeps_old_example_and_respects_explicit_reset():
    history = [ChatMessage(role="assistant", content="Imagine a mobile signup form. Why change it?")]
    history += [ChatMessage(role="user", content="More recent text")] * 12
    assert "mobile signup" in conversation_scenario(history)
    history += [ChatMessage(role="user", content="Use a different example"),
                ChatMessage(role="assistant", content="Suppose a campus team builds event search.")]
    assert "event search" in conversation_scenario(history)


def test_general_generation_is_rejected_before_retrieval_or_model_setup():
    with patch("app.rag.generation_client_config") as config, patch("app.rag.chat_completion", AsyncMock()) as model:
        with pytest.raises(ValueError, match="objective-guided assignments only"):
            asyncio.run(rag.generate_answer("What is Scrum?", [], []))
    config.assert_not_called()
    model.assert_not_called()


def test_merged_verification_preserves_task_context_for_a_self_report():
    policy = build_teaching_policy(action="verify_understanding", question="I understand now.", active_learning_step=STEP)
    assert "verify_claim" not in ACTION_POLICIES
    assert ACTION_POLICIES["verify_understanding"] in policy
    assert "<current_learning_step>" in policy
    assert 'Unmet objectives: ["Apply adaptation"]' in policy
    assert "self-report" in policy
    assert "demonstrate" in policy


def test_detour_pause_takes_priority_over_merged_verification():
    policy = build_teaching_policy(
        action="verify_understanding", question="I get it now.", active_learning_step=STEP,
        learning_detour={"question": "What should change?"},
    )
    assert ACTION_POLICIES["verify_understanding"] not in policy
    assert "<current_learning_step>" not in policy
    assert "until the learner chooses to return to it" in policy
