from __future__ import annotations

from dataclasses import asdict
import pytest

from app import answer_evaluation as evaluator
from app.classifier import MessageClassification
from app.schemas import ChatMessage


QUESTION = "How should user feedback change the team's original signup plan?"
ANSWER = "The team should inspect that feedback and adapt its backlog priorities."
HISTORY = [ChatMessage(role="assistant", content=QUESTION)]


def classification(action="evaluate_answer", **kwargs):
    return MessageClassification(conversation_action=action, target="Scrum empiricism", **kwargs)


def observation(**changes):
    return {
        "concept": "Scrum empiricism",
        "supported_concepts": ["inspection of feedback"],
        "missing_concepts": ["adaptation of priorities"],
        "critical_misconception": False,
        "misconception": None,
        "feedback": "You linked the feedback to inspection; explain how the team's priorities would change.",
        **changes,
    }


def test_feedback_keeps_six_semantic_fields_without_a_numeric_grade():
    feedback = evaluator._validated_feedback(observation(), None)
    expected = {"concept", "supported_concepts", "missing_concepts", "critical_misconception", "misconception", "feedback"}
    assert set(asdict(feedback)) == expected
    assert set(evaluator.QUALITATIVE_FEEDBACK_SCHEMA["required"]) == expected
    assert set(evaluator.QUALITATIVE_FEEDBACK_SCHEMA["properties"]) == expected
    assert feedback.supported_concepts == ("inspection of feedback",)
    assert feedback.missing_concepts == ("adaptation of priorities",)
    assert not hasattr(feedback, "ready_to_complete")


def test_feedback_validation_normalizes_labels_and_preserves_the_stable_concept():
    feedback = evaluator._validated_feedback(observation(
        concept="another topic", supported_concepts=["  inspecting  feedback ", ""],
        misconception=" ", feedback=" Explain the changed priority. ",
    ), " Scrum   empiricism ")
    assert feedback.concept == "Scrum empiricism"
    assert feedback.supported_concepts == ("inspecting feedback",)
    assert feedback.misconception is None
    assert feedback.feedback == "Explain the changed priority."


@pytest.mark.parametrize("payload", [
    {}, [], observation(concept=""), observation(concept=42), observation(concept="x" * 121),
    observation(feedback=None), observation(feedback="x" * 301),
    observation(supported_concepts="inspection"), observation(supported_concepts=[False]),
    observation(missing_concepts=["idea"] * 7), observation(critical_misconception="true"),
    observation(misconception={"text": "unsupported"}), observation(correctness=4),
])
def test_malformed_or_retired_feedback_fields_are_rejected(payload):
    with pytest.raises((ValueError, TypeError)):
        evaluator._validated_feedback(payload, None)


@pytest.mark.parametrize("action", ["give_support", "continue", "complete"])
def test_nonanswer_actions_do_not_create_learning_observations(action):
    assert not evaluator.should_evaluate_answer(ANSWER, HISTORY, classification(action))


def test_answer_eligibility_requires_enabled_evaluation_a_question_and_three_words(monkeypatch):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", True)
    assert evaluator.should_evaluate_answer(ANSWER, HISTORY, classification())
    assert not evaluator.should_evaluate_answer(ANSWER, [], classification())
    assert not evaluator.should_evaluate_answer(ANSWER, [ChatMessage(role="assistant", content="Take your time.")], classification())
    assert not evaluator.should_evaluate_answer("I understand", HISTORY, classification())
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", False)
    assert not evaluator.should_evaluate_answer(ANSWER, HISTORY, classification())


def test_claim_eligibility_does_not_require_an_earlier_tutor_question(monkeypatch):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", True)
    assert evaluator.should_evaluate_answer("The team should inspect user feedback, right?", [], classification("verify_understanding"))


def test_evaluation_query_keeps_an_elliptical_answer_with_the_latest_question(monkeypatch):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", True)
    query = evaluator.answer_evaluation_query(
        "It changes our assumption.", HISTORY, classification(), stable_concept="Scrum empiricism",
    )
    assert query.startswith("Scrum empiricism ")
    assert QUESTION in query
    assert "It changes our assumption." in query


def test_claim_query_can_be_built_without_a_prior_question():
    message = "So we should inspect the student feedback?"
    assert evaluator.answer_evaluation_query(message, [], classification("verify_understanding")) == message


def test_support_query_uses_the_rewrite_and_stable_concept():
    query = evaluator.answer_evaluation_query("How does that work?", HISTORY,
        classification("give_support", rewritten_query="inspect user feedback"), stable_concept="Scrum empiricism")
    assert query == "Scrum empiricism inspect user feedback"


@pytest.mark.parametrize("message", [
    "I understand", "I understand now", "I get it now", "yes, I understood",
    "That makes sense", "Everything is clear to me now", "I think I understand now",
    "Okay, I completely understand the explanation now, thank you!", "Got it, thanks!", "Yes, that helps.", "Okay, thanks!", "Understood.",
])
@pytest.mark.parametrize("action", ["evaluate_answer", "verify_understanding"])
def test_self_reports_are_not_answers_even_under_an_evaluable_action(monkeypatch, message, action):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", True)
    assert evaluator.mission_objectives.is_nonanswer(message)
    assert not evaluator.should_evaluate_answer(message, HISTORY, classification(action))


def test_an_explanation_starting_with_i_understand_is_still_a_claim(monkeypatch):
    monkeypatch.setattr(evaluator.settings, "ANSWER_EVALUATION_ENABLED", True)
    message = "I understand that feedback challenges the plan because it reveals users' actual experience. Is that right?"
    assert not evaluator.mission_objectives.is_nonanswer(message)
    assert evaluator.should_evaluate_answer(message, [], classification("verify_understanding"))
