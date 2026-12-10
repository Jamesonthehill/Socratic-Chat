from __future__ import annotations

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.answer_evaluation import (
    assess_student_answer_qualitatively,
    answer_evaluation_query,
    concept_coverage,
    evaluate_student_answer,
    evaluation_tutor_instruction,
    should_evaluate_answer,
    validated_evaluation,
    with_progress_status,
)
from app.classifier import MessageClassification
from app import db
from app.schemas import ChatMessage, Source


def answering_classification() -> MessageClassification:
    return MessageClassification(
        target_concepts=("version control",),
        dialogue_status="answering_tutor",
        conversation_action="evaluate_answer",
        has_substantive_claim=True,
        target="version control",
        rewritten_query="version control tracks changes",
        confidence=0.95,
        source="llm",
    )


class AnswerEvaluationTests(unittest.TestCase):
    def test_confirmation_checks_student_claim_not_previous_tutor_question(self) -> None:
        payload = {
            "concept": "Sprint Backlog components",
            "supported_concepts": ["Sprint Goal", "plan"],
            "missing_concepts": ["selected Product Backlog items"],
            "critical_misconception": False,
            "misconception": None,
            "feedback": "Mostly right: the Sprint Backlog includes selected Product Backlog items, not the whole Product Backlog.",
        }
        complete = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))],
        ))
        classification = MessageClassification(
            conversation_action="verify_claim", dialogue_status="requesting_confirmation",
            has_substantive_claim=True,
        )
        source = Source(document_id="scrum", chunk_id="backlog", title="Scrum guide",
                        text="The Sprint Backlog includes the Sprint Goal, selected Product Backlog items, and a plan.", score=1)
        with (
            patch("app.answer_evaluation.settings.llm_client_config", return_value=("Ollama", "", "http://localhost", "qwen")) as config,
            patch("app.answer_evaluation.chat_completion", complete),
        ):
            feedback = asyncio.run(assess_student_answer_qualitatively(
                "So the Sprint Backlog has the Sprint Goal, Product Backlog, and a plan?",
                [ChatMessage(role="assistant", content="How would you adjust the Sprint Goal for mobile signup?")],
                [source], classification,
            ))
        request = complete.await_args.args[2]
        config.assert_called_once_with("qualitative_feedback")
        self.assertIn("student's own claim", request["messages"][0]["content"])
        self.assertIn("Student claim to verify", request["messages"][1]["content"])
        self.assertIn("selected Product Backlog items", feedback.feedback)

    def test_claim_query_can_be_built_without_a_previous_tutor_question(self) -> None:
        message = "So the Sprint Backlog includes a plan?"
        classification = MessageClassification(conversation_action="verify_claim")

        self.assertEqual(answer_evaluation_query(message, [], classification), message)

    def test_qualitative_feedback_has_no_score_or_mastery_fields(self) -> None:
        payload = {
            "concept": "resource check",
            "supported_concepts": [],
            "missing_concepts": ["check ingredients before payment"],
            "critical_misconception": False,
            "misconception": None,
            "feedback": "The assignment checks ingredients before asking for coins.",
        }
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))],
        )
        create = AsyncMock(return_value=response)
        history = [ChatMessage(role="assistant", content="What happens after choosing small?")]
        source = Source(document_id="pdf", chunk_id="step", title="Sandwich.pdf",
                        text="Check resources before asking for coins.", score=1)
        with (
            patch("app.answer_evaluation.settings.llm_client_config", return_value=("Ollama", "", "http://localhost", "qwen")),
            patch("app.answer_evaluation.chat_completion", create),
        ):
            feedback = asyncio.run(assess_student_answer_qualitatively(
                "It adds my order to a list.", history, [source], answering_classification(),
            ))
        self.assertEqual(feedback.concept, "resource check")
        self.assertFalse(feedback.ready_to_complete)
        self.assertNotIn("total_score", create.await_args.args[2]["response_format"]["json_schema"]["schema"]["properties"])

    def test_openai_gpt_4_1_mini_uses_strict_schema(self) -> None:
        payload = {
            "concept": "version control",
            "expected_concepts": [
                {"name": "revision history", "accepted_terms": ["tracks changes"]},
            ],
            "semantic_alignment": 0.9,
            "correctness": 4,
            "completeness": 3,
            "reasoning": 3,
            "application": 1,
            "understanding_improved": None,
            "supported_concepts": ["revision history"],
            "missing_concepts": [],
            "critical_misconception": False,
            "misconception": None,
            "feedback": "You identified revision history.",
            "confidence": 0.9,
        }
        response = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))],
        )
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        history = [ChatMessage(role="assistant", content="Why does version control help teams?")]
        source = Source(
            document_id="doc-1", chunk_id="chunk-1", title="course.html",
            text="Version control tracks revisions.", score=0.9,
        )
        with (
            patch("openai.AsyncOpenAI", return_value=client),
            patch("app.answer_evaluation.settings.LLM_PROVIDER", "openai"),
            patch("app.answer_evaluation.settings.OPENAI_API_KEY", "test-key"),
            patch("app.answer_evaluation.settings.RAG_MODEL", "gpt-4.1-mini"),
        ):
            evaluation = asyncio.run(
                evaluate_student_answer(
                    "It tracks changes over time.", history, [source],
                    answering_classification(), concept_hint="version control",
                )
            )
        self.assertIsNotNone(evaluation)
        request = create.await_args.kwargs
        self.assertEqual(request["response_format"]["type"], "json_schema")
        self.assertTrue(request["response_format"]["json_schema"]["strict"])
        self.assertEqual(request["model"], "gpt-4.1-mini")
        self.assertNotIn("extra_body", request)

    def test_score_at_least_80_completes_without_an_extra_transfer_turn(self) -> None:
        strong = db._mastery_progress_update(None, 85, 4, None, False)
        developing = db._mastery_progress_update(None, 79, 3, None, False)
        self.assertEqual(strong[2], "mastered")
        self.assertEqual(developing[2], "developing")

    def test_critical_misconception_routes_to_support(self) -> None:
        progress = db._mastery_progress_update((90, 2, "ready_for_verification"), 59, 1, 0, True)
        self.assertEqual(progress[2], "needs_support")

    def test_substantive_reply_to_tutor_question_is_eligible(self) -> None:
        history = [ChatMessage(role="assistant", content="Why might a team use version control?")]
        self.assertTrue(
            should_evaluate_answer(
                "Because it preserves changes made by different developers.",
                history,
                answering_classification(),
            )
        )

    def test_new_question_or_understanding_claim_is_not_scored(self) -> None:
        history = [ChatMessage(role="assistant", content="Why might a team use version control?")]
        new_topic = MessageClassification(dialogue_status="new_topic")
        understanding = MessageClassification(
            dialogue_status="claiming_understanding",
            conversation_action="verify_understanding",
        )
        self.assertFalse(should_evaluate_answer("What is code review?", history, new_topic))
        self.assertFalse(should_evaluate_answer("I understand it now.", history, understanding))

    def test_evaluation_query_includes_tutor_question_for_elliptical_answer(self) -> None:
        history = [ChatMessage(role="assistant", content="Why might a team use version control?")]
        query = answer_evaluation_query(
            "Because it tracks changes.", history, answering_classification(),
        )
        self.assertIn("Why might a team use version control?", query)
        self.assertIn("Because it tracks changes.", query)

    def test_evaluation_query_keeps_original_concept_when_turn_focus_changes(self) -> None:
        history = [ChatMessage(role="assistant", content="Why should Sam inspect Alex's change?")]
        classification = MessageClassification(
            route="learning", dialogue_status="answering_tutor", conversation_action="evaluate_answer",
            target_concepts=("maintainability",), target="maintainability",
            rewritten_query="maintainability naming conventions",
        )
        query = answer_evaluation_query(
            "Sam can understand the fix later.", history, classification, stable_concept="code review",
        )
        self.assertTrue(query.startswith("code review "))
        self.assertIn("Why should Sam inspect Alex's change?", query)
        self.assertNotIn("maintainability", query)

    def test_keyword_coverage_accepts_aliases(self) -> None:
        expected = (
            ("revision history", ("change history", "tracked revisions")),
            ("collaboration", ("teamwork", "multiple developers")),
        )
        self.assertEqual(
            concept_coverage("It keeps change history for multiple developers.", expected),
            1.0,
        )

    def test_weighted_score_combines_keyword_semantic_and_rubric(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "version control",
                "expected_concepts": [
                    {"name": "revision history", "accepted_terms": ["tracks changes"]},
                    {"name": "collaboration", "accepted_terms": ["multiple developers"]},
                ],
                "semantic_alignment": 0.8,
                "correctness": 4,
                "completeness": 3,
                "reasoning": 3,
                "application": 2,
                "understanding_improved": True,
                "supported_concepts": ["revision history"],
                "missing_concepts": ["collaboration"],
                "critical_misconception": False,
                "misconception": None,
                "feedback": "You correctly identified revision history.",
                "confidence": 0.9,
            },
            "It tracks changes.",
            "version control",
        )
        self.assertEqual(evaluation.keyword_coverage, 0.5)
        self.assertEqual(evaluation.rubric_score, 0.8)
        self.assertEqual(evaluation.total_score, 74.0)

    def test_unassessed_application_is_not_treated_as_zero(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "version control",
                "expected_concepts": [
                    {"name": "revision history", "accepted_terms": ["tracks changes"]},
                ],
                "semantic_alignment": 1,
                "correctness": 4,
                "completeness": 3,
                "reasoning": 3,
                "application": None,
                "understanding_improved": True,
                "supported_concepts": ["revision history"],
                "missing_concepts": [],
                "critical_misconception": False,
                "misconception": None,
                "feedback": "You explained how revision history helps.",
                "confidence": 0.9,
            },
            "It tracks changes over time.",
            "version control",
        )
        self.assertIsNone(evaluation.application)
        self.assertEqual(evaluation.rubric_score, 0.875)
        self.assertEqual(evaluation.total_score, 92.5)

    def test_incomplete_model_payload_is_rejected_instead_of_saved_as_zero(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing required fields"):
            validated_evaluation({}, "It tracks changes.", "version control")

    def test_persisted_concept_hint_overrides_a_drifting_model_label(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "current concept",
                "expected_concepts": [
                    {"name": "revision history", "accepted_terms": ["tracks changes"]},
                ],
                "semantic_alignment": 0.8,
                "correctness": 3,
                "completeness": 2,
                "reasoning": 2,
                "application": 1,
                "understanding_improved": None,
                "supported_concepts": ["revision history"],
                "missing_concepts": [],
                "critical_misconception": False,
                "misconception": None,
                "feedback": "You identified revision history.",
                "confidence": 0.9,
            },
            "It tracks changes.",
            "version control",
        )
        self.assertEqual(evaluation.concept, "version control")

    def test_critical_misconception_prevents_mastery(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "version control",
                "expected_concepts": [{"name": "history", "accepted_terms": ["history"]}],
                "semantic_alignment": 1,
                "correctness": 4,
                "completeness": 4,
                "reasoning": 4,
                "application": 4,
                "understanding_improved": True,
                "supported_concepts": ["history"],
                "missing_concepts": [],
                "critical_misconception": True,
                "misconception": "The answer reverses the role of history.",
                "feedback": "Reconsider how history is preserved.",
                "confidence": 1,
            },
            "history",
            "version control",
        )
        self.assertEqual(evaluation.total_score, 59.0)
        self.assertFalse(evaluation.ready_to_complete)

    def test_high_score_is_ready_to_complete_without_another_check(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "version control",
                "expected_concepts": [{"name": "history", "accepted_terms": ["history"]}],
                "semantic_alignment": 1,
                "correctness": 4,
                "completeness": 4,
                "reasoning": 4,
                "application": 4,
                "understanding_improved": True,
                "supported_concepts": ["history"],
                "missing_concepts": [],
                "critical_misconception": False,
                "misconception": None,
                "feedback": "You explained the concept correctly.",
                "confidence": 1,
            },
            "history",
            "version control",
        )
        self.assertTrue(evaluation.ready_to_complete)
        self.assertIn("no further question", evaluation_tutor_instruction(evaluation))

    def test_partial_evaluation_requests_scenario_complication_not_missing_facts(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "code review",
                "expected_concepts": [
                    {"name": "structure", "accepted_terms": ["structure"]},
                    {"name": "clarity", "accepted_terms": ["readability"]},
                ],
                "semantic_alignment": 0.8,
                "correctness": 3,
                "completeness": 2,
                "reasoning": 2,
                "application": None,
                "understanding_improved": True,
                "supported_concepts": ["structure"],
                "missing_concepts": ["clarity", "maintainability"],
                "critical_misconception": False,
                "misconception": None,
                "feedback": "The answer identifies structure.",
                "confidence": 0.9,
            },
            "It verifies the code structure.",
            "code review",
        )
        developing = with_progress_status(evaluation, "developing")
        instruction = evaluation_tutor_instruction(developing)
        self.assertIn("If missing concepts are listed", instruction)
        self.assertIn("ask one question about it", instruction)
        self.assertIn("Do not select a different hint style", instruction)

    def test_complete_answer_below_eighty_advances_instead_of_reasking(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "version control",
                "expected_concepts": [
                    {"name": "version control", "accepted_terms": ["VCS"]},
                    {"name": "undo capability", "accepted_terms": ["revert"]},
                    {"name": "manual tracking", "accepted_terms": ["manually track"]},
                ],
                "semantic_alignment": 1,
                "correctness": 4,
                "completeness": 3,
                "reasoning": 3,
                "application": None,
                "understanding_improved": True,
                "supported_concepts": ["undo capability", "manual tracking"],
                "missing_concepts": [],
                "critical_misconception": False,
                "misconception": None,
                "feedback": "Josh can restore an earlier project state.",
                "confidence": 0.95,
            },
            "Josh can revert his project without manually tracking versions.",
            "version control",
        )
        instruction = evaluation_tutor_instruction(with_progress_status(evaluation, "developing"))
        self.assertIn("next grounded decision", instruction)
        self.assertNotIn("Convert the most important missing concept", instruction)

    def test_historical_mastery_cannot_complete_a_current_critical_misconception(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "code review",
                "expected_concepts": [
                    {"name": "snapshot", "accepted_terms": ["patch"]},
                    {"name": "mail to reviewers", "accepted_terms": ["send to reviewers"]},
                ],
                "semantic_alignment": 0.2,
                "correctness": 1,
                "completeness": 1,
                "reasoning": 1,
                "application": 1,
                "understanding_improved": False,
                "supported_concepts": [],
                "missing_concepts": ["creating a snapshot", "mailing the change to reviewers"],
                "critical_misconception": True,
                "misconception": "A meeting is not the required first review step.",
                "feedback": "Create a patch and description, then mail it to reviewers.",
                "confidence": 0.95,
            },
            "I could make a meeting and practice the presentation.",
            "code review",
        )

        instruction = evaluation_tutor_instruction(with_progress_status(evaluation, "mastered"))

        self.assertNotIn("learning objective is complete", instruction)
        self.assertNotIn("ask no question", instruction)
        self.assertIn("creating a snapshot", instruction)
        self.assertIn("Do not advance to review criteria", instruction)

    def test_low_partial_score_requires_visible_evaluator_feedback(self) -> None:
        evaluation = validated_evaluation(
            {
                "concept": "code review",
                "expected_concepts": [
                    {"name": "review feedback", "accepted_terms": ["questions", "comments"]},
                    {"name": "knowledge sharing", "accepted_terms": ["both parties learn"]},
                ],
                "semantic_alignment": 0.6,
                "correctness": 3,
                "completeness": 2,
                "reasoning": 2,
                "application": None,
                "understanding_improved": None,
                "supported_concepts": ["review feedback"],
                "missing_concepts": [],
                "critical_misconception": False,
                "misconception": None,
                "feedback": "The answer identifies reviewer feedback but does not explain how both parties learn.",
                "confidence": 0.9,
            },
            "Reviewers can ask questions or give feedback.",
            "code review",
        )

        instruction = evaluation_tutor_instruction(evaluation)

        self.assertIn("Respond naturally", instruction)
        self.assertIn("does not explain how both parties learn", instruction)
        self.assertIn("If missing concepts are listed", instruction)
        self.assertIn("Do not copy it verbatim", instruction)
        self.assertIn("Do not select a different hint style", instruction)


if __name__ == "__main__":
    unittest.main()
