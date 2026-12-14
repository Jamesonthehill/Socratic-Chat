from __future__ import annotations

import asyncio
import unittest
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from app import classifier, settings
from app.answer_evaluation import should_evaluate_answer
from app.classifier import MessageClassification, classify_message
from app.schemas import ChatMessage, ClarificationOption


class MessageClassifierTests(unittest.TestCase):
    def test_named_course_term_defaults_to_assignment_scope(self) -> None:
        history = [ChatMessage(role="assistant", content="The Sprint Goal guides the team's work.")]
        ambiguous = classifier._classification_from_action(
            conversation_action="continue",
            concepts=("sprint goal",),
        )
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=ambiguous):
            result = asyncio.run(classify_message("what's the sprint goal?", history))
        self.assertEqual(result.conversation_action, "continue")
        self.assertEqual(result.target_concepts, ("sprint goal",))

    def test_stray_trailing_quote_does_not_turn_ok_into_an_answer(self) -> None:
        history = [ChatMessage(role="assistant", content="What should the reviewer check first?")]
        result = classifier._validated_llm_classification({"conversation_action": "continue"}, "ok'", history)
        self.assertEqual(result.conversation_action, "continue")

    def test_model_ambiguity_does_not_pause_an_acknowledgement(self) -> None:
        history = [ChatMessage(role="assistant", content="What should the reviewer check first?")]
        ambiguous = classifier._validated_llm_classification(
            {"message_role": "ambiguous", "target_concepts": [],
             "retrieval_query": "review question"},
            "ok", history,
        )
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=ambiguous):
            result = asyncio.run(classify_message("ok", history, "Code review"))
        self.assertEqual(result.conversation_action, "continue")


    def test_model_interpretation_of_short_reply_is_not_overridden_by_acknowledgement_rule(self) -> None:
        history = [ChatMessage(role="assistant", content="Does that clarify how it works?")]
        observed = classifier._classification_from_action(conversation_action="verify_understanding")
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=observed):
            result = asyncio.run(classify_message("ok", history, "Code review"))
        self.assertEqual(result.conversation_action, "verify_understanding")

    def test_model_support_request_skips_answer_evaluation(self) -> None:
        history = [ChatMessage(role="assistant", content="Which ingredient should the machine check?")]
        observed = classifier._classification_from_action(
            conversation_action="give_support", concepts=("assignment requirements",),
            rewritten_query="sandwich machine assignment requirements",
        )
        message = "i dont get it explain what shoudl be done in this assignmen"
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=observed):
            result = asyncio.run(classify_message(message, history))
        self.assertEqual(result.conversation_action, "give_support")
        self.assertFalse(should_evaluate_answer(message, history, result))

    def test_acknowledgement_does_not_close_the_chat(self) -> None:
        result = classifier._validated_llm_classification({"conversation_action": "continue"}, "ok", [])
        self.assertEqual(result.conversation_action, "continue")

    def test_unknown_recent_term_is_a_follow_up_and_corrects_transposed_acronym(self) -> None:
        message = "I don't know what the PATL is"
        history = [
            ChatMessage(role="assistant", content="Ask the reviewer to PTAL after you upload the revision."),
            ChatMessage(role="assistant", content="Would you use PATL here?"),
        ]
        mistaken = MessageClassification(
            conversation_action="give_support",
            target_concepts=("PATL",),
            dialogue_status="requesting_support",
            rewritten_query="definition of PATL in code review",
            source="llm",
        )

        with patch("app.classifier._classify_with_llm", return_value=mistaken):
            result = asyncio.run(classify_message(message, history, "What is code review?"))

        self.assertEqual(result.conversation_action, "give_support")
        self.assertEqual(classifier.recent_term_correction(message, history), ("PATL", "PTAL"))

    def test_named_side_question_keeps_the_support_action(self) -> None:
        message = "What is a dictionary key?"
        result = classifier._validated_llm_classification(
            {"conversation_action": "give_support", "subtopic_request": True},
            message,
            [],
        )
        self.assertEqual(result.conversation_action, "give_support")
        self.assertTrue(result.subtopic_request)

    def test_pronoun_does_not_override_a_model_detected_new_topic(self) -> None:
        message = "Why does that matter?"
        history = [ChatMessage(role="assistant", content="Compare two approaches.")]
        model_result = classifier._classification_from_action(
            conversation_action="continue", concepts=("code review",),
        )
        with patch("app.classifier._classify_with_llm", return_value=model_result):
            result = asyncio.run(classify_message(message, history))
        self.assertEqual(result.conversation_action, "continue")

    def test_saved_follow_up_clarification_uses_the_support_action(self) -> None:
        option = ClarificationOption.model_validate({
            "label": "Clarify the earlier question",
            "message_role": "follow_up",
            "resolved_message": "Explain what you meant by a side effect.",
        })
        self.assertEqual(option.conversation_action, "give_support")

    def test_new_concept_question_cannot_become_administrative(self) -> None:
        message = "what is the code review/"
        result = classifier._validated_llm_classification(
            {
                "route": "administrative",
                "target_concepts": ["unit testing", "code review"],
                "conversation_state": "changing_topic",
                "dialogue_status": "new_topic",
                "conversation_action": "change_topic",
                "retrieval_query": "what is code review",
            },
            message,
            [ChatMessage(role="user", content="what is the unit testing")],
        )
        self.assertEqual(result.dialogue_status, "changing_topic")
        self.assertEqual(result.target_concepts, ("unit testing", "code review"))
        self.assertEqual(result.conversation_action, "change_topic")

    def legacy_without_concepts(
        self, message: str, history: list[ChatMessage] | None = None,
    ) -> MessageClassification:
        return classifier._validated_llm_classification({"conversation_action": "continue"}, message, history or [])

    def test_extracts_clean_concept_from_explain_what_question(self) -> None:
        result = self.legacy_without_concepts("Explain what GitHub is.")
        self.assertEqual(result.conversation_action, "continue")
        self.assertEqual(result.target_concepts, ("GitHub",))
        self.assertEqual(result.target, "GitHub")

    def test_opening_definition_is_not_mistaken_for_support_request(self) -> None:
        message = "what is the version control"
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "conversation_state": "new_concept",
                "dialogue_status": "requesting_support",
            },
            message,
            [],
        )
        self.assertEqual(result.dialogue_status, "new_topic")
        self.assertEqual(result.conversation_action, "continue")

    def test_recognized_truth_table_question_is_not_replaced_by_clarification(self) -> None:
        message = "p q p ⇔ q\nF F T\nF T F\nT F F\nT T T\n\nwhat is that?"
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["truth table", "logical equivalence", "biconditional operator"],
                "conversation_state": "uncertain",
                "dialogue_status": "requesting_support",
                "conversation_action": "give_support",
                "confidence": 0.95,
                "needs_clarification": False,
                "clarification_question": None,
                "retrieval_query": "truth table for p q p iff q",
            },
            message,
            [],
        )
        self.assertEqual(result.target, "truth table")
        self.assertEqual(result.conversation_action, "give_support")

    def test_unclear_legacy_label_continues_as_a_question(self) -> None:
        message = "Can you explain it?"
        result = classifier._validated_llm_classification(
            {
                "route": "unclear",
                "conversation_action": "clarify",
                "confidence": 0.5,
                "needs_clarification": True,
                "clarification_question": "Which course concept do you mean?",
            },
            message,
            [],
        )
        self.assertEqual(result.conversation_action, "continue")

    def test_reference_to_previous_wording_preserves_model_action(self) -> None:
        message = 'what is the "his original approach meaning" in the context'
        history = [ChatMessage(role="assistant", content=(
            "Alex explains his payment bug fix to Sam without changing his original approach. "
            "How can he make the logic clear?"
        ))]
        self.assertTrue(classifier.is_contextual_meaning_request(message, history))
        selected = classifier._classification_from_action(conversation_action="continue")
        with patch("app.classifier._classify_with_llm", return_value=selected):
            result = asyncio.run(classify_message(message, history, "What is code review?"))
        self.assertEqual(result.conversation_action, "continue")

    def test_request_to_make_previous_question_clearer_is_not_clarified_again(self) -> None:
        message = "Sorry, I didn't get your question. Can you make it a bit clearer?"
        history = [ChatMessage(
            role="assistant",
            content=(
                "If they say the loop is needed for a specific reason, what is one simple way "
                "you could ask them to clarify that reason without changing your logic?"
            ),
        )]
        self.assertTrue(classifier.is_contextual_meaning_request(message, history))
        selected = classifier._classification_from_action(conversation_action="give_support")
        with patch("app.classifier._classify_with_llm", return_value=selected):
            result = asyncio.run(classify_message(message, history, "Explain code review to me"))
        self.assertEqual(result.dialogue_status, "requesting_support")
        self.assertEqual(result.conversation_action, "give_support")

    def test_declarative_answer_to_tutor_is_evaluated_without_an_extra_classifier(self) -> None:
        message = "It is very hard to identify which part improves and changes."
        history = [ChatMessage(role="assistant", content="What happens when a change gets too large?")]
        answer = classifier._classification_from_action(conversation_action="evaluate_answer")
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=answer) as model:
            result = asyncio.run(classify_message(message, history, "What is code review?"))
        model.assert_awaited_once()
        self.assertEqual(result.conversation_action, "evaluate_answer")
        self.assertTrue(should_evaluate_answer(message, history, result))

    def test_explicit_uncertainty_still_gets_support(self) -> None:
        message = "I'm confused and don't know what changes."
        history = [ChatMessage(role="assistant", content="What happens when the change gets large?")]
        support = classifier._classification_from_action(conversation_action="give_support")
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=support) as model:
            result = asyncio.run(classify_message(message, history, "What is code review?"))
        model.assert_awaited_once()
        self.assertEqual(result.conversation_action, "give_support")
        self.assertFalse(should_evaluate_answer(message, history, result))

    def test_follow_up_resolves_the_recent_course_concept(self) -> None:
        history = [
            ChatMessage(role="user", content="What is version control?"),
            ChatMessage(role="assistant", content="Imagine two developers edit one file. What problem might appear?"),
        ]
        result = self.legacy_without_concepts("Why is that important?", history)
        self.assertEqual(result.target_concepts, ("version control",))
        self.assertIn("version control", result.rewritten_query or "")

    def test_natural_comparison_question_finds_both_concepts_without_a_question_type(self) -> None:
        result = self.legacy_without_concepts("How are Git and GitHub different?")
        self.assertEqual(result.target_concepts, ("Git", "GitHub"))
        self.assertNotIn("question_type", classifier.CLASSIFICATION_SCHEMA["properties"])

    def test_short_message_continues_to_tutor(self) -> None:
        result = self.legacy_without_concepts("configuration")
        self.assertEqual(result.conversation_action, "continue")

    def test_classifier_keeps_all_relevant_concepts_without_a_topic_list(self) -> None:
        message = "How do energy, water, light, carbon, and temperature interact?"
        result = classifier._validated_llm_classification(
            {
                "target_concepts": ["energy", "water", "light", "carbon", "temperature"],
                "retrieval_query": message,
            },
            message,
            [],
        )
        self.assertEqual(
            result.target_concepts,
            ("energy", "water", "light", "carbon", "temperature"),
        )

    def test_compound_question_keeps_distinct_grounded_searches(self) -> None:
        message = "How do code review and automated tests catch different defects?"
        result = classifier._validated_llm_classification(
            {
                "target_concepts": ["code review", "automated tests"],
                "retrieval_query": "  code review   automated tests defect detection  ",
                "retrieval_subqueries": [
                    "code review   defect detection",
                    "automated tests defect detection",
                    "How do astronomy and physics overlap?",
                ],
            },
            message,
            [],
        )
        self.assertEqual(result.target_concepts, ("code review", "automated tests"))
        self.assertEqual(result.rewritten_query, "code review automated tests defect detection")
        self.assertEqual(
            result.retrieval_subqueries,
            ("code review defect detection", "automated tests defect detection"),
        )

    def test_subqueries_skip_the_rewrite_and_case_insensitive_duplicates(self) -> None:
        result = classifier._validated_llm_classification(
            {
                "retrieval_query": "Sprint duration and cancellation",
                "retrieval_subqueries": ["SPRINT duration and cancellation", "Sprint duration", "sprint   DURATION"],
            },
            "How long is a Sprint, and who can cancel it?",
            [],
        )
        self.assertEqual(result.retrieval_subqueries, ("Sprint duration",))

    def test_substantive_tutor_answer_is_evaluated_even_when_model_requests_clarification(self) -> None:
        message = "They need to check whether their code is properly organized or not"
        history = [
            ChatMessage(role="user", content="What is version control?"),
            ChatMessage(
                role="assistant",
                content=(
                    "Imagine two developers edit the same file in a shared project. "
                    "What problem should they solve before combining their changes?"
                ),
            ),
        ]
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["version control"],
                "conversation_state": "answering_tutor",
                "dialogue_status": "answering_tutor",
                "conversation_action": "evaluate_answer",
                "confidence": 0.6,
                "needs_clarification": True,
                "clarification_question": "Is your answer about detecting conflicts before merging?",
                "retrieval_query": "version control conflict detection code organization",
            },
            message,
            history,
        )

        self.assertEqual(result.conversation_action, "evaluate_answer")
        self.assertTrue(should_evaluate_answer(message, history, result))

    def test_llm_output_is_validated_and_used_for_learning_message(self) -> None:
        payload = """{
            "route": "learning",
            "target_concepts": ["Git", "GitHub"],
            "conversation_state": "new_concept",
            "confidence": 0.94,
            "needs_clarification": false,
            "clarification_question": null,
            "retrieval_query": "Git GitHub differences"
        }"""

        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=payload))])
        with (
            patch.object(classifier, "_client_config", return_value=("OpenAI", "test-key", "https://example.test", "test-model")),
            patch.object(classifier, "chat_completion", new_callable=AsyncMock, return_value=response),
        ):
            result = asyncio.run(classify_message("How are Git and GitHub different?", []))

        self.assertEqual(result.source, "llm")
        self.assertEqual(result.target_concepts, ("Git", "GitHub"))
        self.assertEqual(result.rewritten_query, "Git GitHub differences")

    def test_invalid_llm_output_raises_classification_unavailable(self) -> None:
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))])
        with (
            patch.object(classifier, "_client_config", return_value=("OpenAI", "test-key", "https://example.test", "test-model")),
            patch.object(classifier, "chat_completion", new_callable=AsyncMock, return_value=response),
        ):
            with self.assertRaises(classifier.ClassificationUnavailableError):
                asyncio.run(classify_message("What is version control?", []))

    def test_provider_failure_raises_instead_of_returning_a_rules_classification(self) -> None:
        provider_error = RuntimeError("provider failed")
        with patch.object(classifier, "_classify_with_llm", new_callable=AsyncMock, side_effect=provider_error):
            with self.assertRaises(classifier.ClassificationUnavailableError) as raised:
                asyncio.run(classify_message("I don't know.", []))
        self.assertIs(raised.exception.__cause__, provider_error)

    def test_empty_model_response_raises_classification_unavailable(self) -> None:
        for content in (None, "", "   "):
            with self.subTest(content=content):
                response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
                with (
                    patch.object(classifier, "_client_config", return_value=("Test", "test-key", "https://example.test", "test-model")),
                    patch.object(classifier, "chat_completion", new_callable=AsyncMock, return_value=response),
                ):
                    with self.assertRaises(classifier.ClassificationUnavailableError):
                        asyncio.run(classify_message("Could I have a hint?", []))

    def test_disabled_or_unconfigured_classifier_raises_without_calling_a_model(self) -> None:
        with patch.object(classifier, "chat_completion", new_callable=AsyncMock) as completion:
            with patch.object(settings, "CLASSIFIER_ENABLED", False):
                with self.assertRaises(classifier.ClassificationUnavailableError):
                    asyncio.run(classify_message("I don't know.", []))
            with patch.object(classifier, "_client_config", return_value=None):
                with self.assertRaises(classifier.ClassificationUnavailableError):
                    asyncio.run(classify_message("What is inspection?", []))
            completion.assert_not_awaited()

    def test_unguarded_session_command_remains_available_without_a_classifier(self) -> None:
        with (
            patch.object(settings, "CLASSIFIER_ENABLED", False),
            patch.object(classifier, "chat_completion", new_callable=AsyncMock) as completion,
        ):
            result = asyncio.run(classify_message("pause", []))
        self.assertEqual(result.conversation_action, "complete")
        self.assertEqual(result.source, "rules")
        self.assertIsNone(result.assistance_boundary)
        completion.assert_not_awaited()

    def test_llm_routes_a_bare_understanding_claim_to_verification(self) -> None:
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["version control"],
                "conversation_state": "claiming_understanding",
                "dialogue_status": "claiming_understanding",
                "conversation_action": "verify_understanding",
                "wants_to_continue": True,
                "confidence": 0.95,
                "needs_clarification": False,
                "retrieval_query": "version control",
            },
            "I understand it.",
            [],
        )
        self.assertEqual(result.conversation_action, "verify_understanding")

    def test_legacy_direct_label_without_a_current_action_defaults_to_continue(self) -> None:
        message = "what is the code review"
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["code review"],
                "conversation_state": "requesting_answer",
                "dialogue_status": "answering_tutor",
                "conversation_action": "direct",
                "confidence": 0.95,
                "needs_clarification": False,
                "retrieval_query": "code review",
            },
            message,
            [],
        )
        self.assertEqual(result.conversation_action, "continue")

    def test_llm_routes_a_substantive_confirmation_request_to_claim_check(self) -> None:
        message = "I think Git and GitHub are the same. Is that correct?"
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["Git", "GitHub"],
                "conversation_state": "possible_misconception",
                "dialogue_status": "requesting_verification",
                "conversation_action": "verify_understanding",
                "wants_to_continue": True,
                "confidence": 0.97,
                "needs_clarification": False,
                "retrieval_query": "Git and GitHub relationship",
            },
            message,
            [],
        )
        # A claim check continues through retrieval and evaluation.
        self.assertEqual(result.conversation_action, "verify_understanding")

    def test_let_me_get_this_straight_keeps_claim_check_action(self) -> None:
        message = "so let me get this straight, the sprint backlog contains: sprint goal, product backlog, and plan?"
        history = [ChatMessage(role="assistant", content="How would you adjust the Sprint Goal for mobile signup?")]
        result = classifier._validated_llm_classification(
            {
                "conversation_action": "verify_understanding",
                "target_concepts": ["Sprint Backlog", "Sprint Goal", "Product Backlog", "plan"],
                "missing_context": None,
                "clarification_question": None,
                "clarification_options": [],
                "retrieval_query": "Sprint Backlog components",
            },
            message, history,
        )
        self.assertEqual(result.conversation_action, "verify_understanding")
        self.assertEqual(result.dialogue_status, "requesting_verification")

    def test_merged_verification_can_check_a_plain_claim_without_fixed_request_words(self) -> None:
        message = "It reduces code conflicts in a team."
        history = [ChatMessage(role="assistant", content="What problem might version control help solve?")]
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["version control"],
                "conversation_state": "possible_misconception",
                "dialogue_status": "requesting_verification",
                "conversation_action": "verify_understanding",
                "confidence": 0.97,
                "needs_clarification": False,
                "retrieval_query": "version control code conflicts",
            },
            message,
            history,
        )
        self.assertEqual(result.dialogue_status, "requesting_verification")
        self.assertEqual(result.conversation_action, "verify_understanding")
        self.assertTrue(should_evaluate_answer(message, [], result))

    def test_merge_conflict_answer_is_evaluated_even_when_it_says_cannot_be_combined(self) -> None:
        message = (
            "A merge conflict will inevitably occur because both developers changed the same file "
            "independently, so their changes cannot be combined automatically."
        )
        history = [ChatMessage(role="assistant", content="What happens when both teammates edit the same file?")]
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["merge conflict"], "conversation_state": "possible_misconception",
                "dialogue_status": "requesting_verification", "conversation_action": "verify_understanding",
                "confidence": 0.95,
                "needs_clarification": False, "retrieval_query": "merge conflict definition",
            },
            message,
            history,
        )
        self.assertEqual(result.conversation_action, "verify_understanding")
        self.assertEqual(result.dialogue_status, "requesting_verification")
        self.assertTrue(should_evaluate_answer(message, history, result))

    def test_retired_confidence_field_does_not_override_completion(self) -> None:
        message = "Thanks, I think that is enough."
        result = classifier._validated_llm_classification(
            {
                "dialogue_status": "closing",
                "conversation_action": "complete",
                "wants_to_continue": False,
                "confidence": 0.62,
            },
            message,
            [],
        )
        self.assertEqual(result.conversation_action, "complete")
        self.assertEqual(result.dialogue_status, "closing")

    def test_missing_legacy_action_uses_the_same_default_for_document_questions(self) -> None:
        message = "Which documents are published for this course?"
        result = classifier._validated_llm_classification(
            {
                "route": "administrative",
                "confidence": 0.98,
                "needs_clarification": False,
                "retrieval_query": message,
            },
            message,
            [],
        )
        self.assertEqual(result.conversation_action, "continue")
        self.assertEqual(result.dialogue_status, "new_topic")
        self.assertEqual(result.rewritten_query, message)

    def test_learning_statement_keeps_learning_behavior(self) -> None:
        message = (
            "Code annotations align with lines rather than merely connecting with files "
            "that other developers have generated."
        )
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "conversation_state": "follow_up",
                "dialogue_status": "unclear",
                "conversation_action": "continue",
                "confidence": 0.95,
                "needs_clarification": False,
                "retrieval_query": "code annotations lines format",
            },
            message,
            [],
        )
        self.assertEqual(result.conversation_action, "continue")

    def test_llm_classifies_support_without_assigning_a_hint_level(self) -> None:
        message = "I still do not understand code review."
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["code review"],
                "conversation_state": "uncertain",
                "dialogue_status": "uncertain",
                "conversation_action": "give_support",
                "understanding_level": "beginner",
                "confidence": 0.96,
                "needs_clarification": False,
                "retrieval_query": "code review purpose process",
            },
            message,
            [],
        )
        # The pre-retrieval classifier no longer claims to measure mastery.
        self.assertNotIn("understanding_level", asdict(result))
        self.assertEqual(result.conversation_action, "give_support")

    def test_live_schema_contains_the_selected_action_and_supporting_observations(self) -> None:
        properties = classifier.CLASSIFICATION_SCHEMA["properties"]
        self.assertIn("conversation_action", properties)
        self.assertNotIn("message_role", properties)
        self.assertNotIn("operational_request", properties)
        self.assertNotIn("student_claim", properties)
        self.assertNotIn("support_level", properties)
        self.assertIn("retrieval_query", properties)
        self.assertNotIn("clarification_question", properties)
        self.assertNotIn("clarification_options", properties)
        self.assertNotIn("ambiguous", properties["conversation_action"]["enum"])
        for controller_field in (
            "route", "conversation_state", "dialogue_status",
            "needs_clarification", "understanding_level",
        ):
            self.assertNotIn(controller_field, properties)

    def test_selected_action_derives_consistent_controller_state(self) -> None:
        message = "Could you explain that question more simply?"
        history = [ChatMessage(role="assistant", content="How would you prepare the change for review?")]
        result = classifier._validated_llm_classification(
            {
                "conversation_action": "give_support",
                "target_concepts": ["code review"],
                "missing_context": None,
                "retrieval_query": "code review previous tutor question",
            },
            message,
            history,
        )
        self.assertEqual(result.conversation_action, "give_support")
        self.assertEqual(result.dialogue_status, "requesting_support")
        self.assertFalse(should_evaluate_answer(message, history, result))

        answer = classifier._classification_from_action(
            conversation_action="evaluate_answer",
            concepts=("code review",),
        )
        self.assertTrue(should_evaluate_answer("I would split the change into smaller pieces.", history, answer))


@pytest.mark.parametrize("message", [
    "I'm not sure. Perhaps, any updates from me?",
    "I'm not sure.",
    "Just tell me about a different subject",
])
def test_model_continue_is_preserved_for_ambiguous_requests(message):
    history = [ChatMessage(role="assistant", content="What should the reviewer check?")]
    selected = classifier._classification_from_action(conversation_action="continue")
    with patch("app.classifier._classify_with_llm", return_value=selected):
        result = asyncio.run(classify_message(message, history))
    assert result.conversation_action == "continue"
    assert not should_evaluate_answer(message, history, result)


def test_classifier_keeps_search_fields_and_global_schema_without_keyword_restrictions():
    import json
    payload = {
        "conversation_action": "continue",
        "target_concepts": ["SQL joins"],
        "retrieval_query": "SQL joins",
        "retrieval_subqueries": [],
        "subtopic_request": False,
    }
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])
    completion = AsyncMock(return_value=response)
    with patch("app.classifier._client_config", return_value=("Groq", "test", "http://test.invalid", "model")), patch(
        "app.classifier.chat_completion", completion,
    ):
        result = asyncio.run(classify_message("Explain SQL joins", []))
    request = completion.call_args.args[2]
    assert result.conversation_action == "continue"
    assert result.rewritten_query == "SQL joins"
    assert 'Instructor-approved teaching keywords' not in request["messages"][0]["content"]
    assert "operational_request" not in request["messages"][0]["content"]
    assert request["response_format"]["json_schema"]["schema"] == classifier.CLASSIFICATION_SCHEMA
    assert set(classifier.CLASSIFICATION_SCHEMA["properties"]) == set(payload)
    assert "retrieval_subqueries" in classifier.CLASSIFICATION_SCHEMA["required"]
    assert "retrieval_subqueries" in request["messages"][0]["content"]
    assert result.retrieval_subqueries == ()


def test_support_status_depends_only_on_the_selected_action():
    for message in ("Can you give me a hint?", "What is the assignment deadline?"):
        result = classifier._validated_llm_classification(
            {"conversation_action": "give_support", "retrieval_query": message}, message, [],
        )
        assert result.dialogue_status == "requesting_support"
        assert result.rewritten_query == message
        assert "route" not in asdict(result)
        assert "operational_request" not in asdict(result)


def test_session_completion_derives_closing_status():
    result = classifier._classification_from_action(conversation_action="complete")
    assert result.dialogue_status == "closing"
    assert result.conversation_action == "complete"


def test_retired_model_labels_cannot_override_the_current_selected_action():
    message = "Could you clarify this term?"
    classification = classifier._validated_llm_classification({
        "conversation_action": "give_support", "message_role": "closing", "route": "administrative",
        "dialogue_status": "closing", "conversation_state": "closing",
        "missing_context": "irrelevant legacy field",
        "clarification_question": "Must I stop?", "clarification_options": [],
    }, message, [])

    assert classification.conversation_action == "give_support"
    assert classification.dialogue_status == "requesting_support"


def test_legacy_direct_actions_and_clarification_options_normalize_to_support():
    assert "direct" not in classifier.CONVERSATION_ACTIONS
    assert classifier._classification_from_action(conversation_action="direct").conversation_action == "give_support"
    for role in ("direct_answer_request", "administrative"):
        option = ClarificationOption.model_validate({
            "label": "Explain the instructions", "message_role": role,
            "resolved_message": "Which file should I submit?",
        })
        assert option.conversation_action == "give_support"
    option = ClarificationOption.model_validate({
        "label": "Explain the instructions", "conversation_action": "direct",
        "resolved_message": "Which file should I submit?",
    })
    assert option.conversation_action == "give_support"


def test_logistics_words_do_not_replace_model_actions_or_clear_side_questions():
    for action in ("evaluate_answer", "change_topic", "continue", "complete", "give_support"):
        observed = classifier._classification_from_action(
            conversation_action=action, assistance_boundary="allowed_help", subtopic_request=True,
            rewritten_query="Assignment submission instructions",
        )
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=observed):
            result = asyncio.run(classify_message(
                "Which file should I submit?", [ChatMessage(role="assistant", content="Why inspect feedback?")],
                tutoring_context={"policy": "Leave assessed work to the learner."},
            ))
        assert result == observed
        assert result.subtopic_request


def test_explanation_request_cannot_earn_progress_even_if_the_selected_action_is_evaluation():
    history = [ChatMessage(role="assistant", content="Why should the team inspect user feedback?")]
    observed = classifier._classification_from_action(conversation_action="evaluate_answer", assistance_boundary="allowed_help")
    with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=observed):
        result = asyncio.run(classify_message("Answer directly: explain inspection", history))
    assert result.conversation_action == "evaluate_answer"
    assert not should_evaluate_answer("Answer directly: explain inspection", history, result)


def test_learning_replies_with_logistical_words_keep_their_selected_action():
    history = [ChatMessage(role="assistant", content="How should the team inspect the change before merging?")]
    cases = [
        ("The developer should submit a pull request for review.", "evaluate_answer"),
        ("The team should schedule a review before merging changes.", "evaluate_answer"),
        ("We should protect the Sprint Goal even when the deadline is close.", "evaluate_answer"),
        ("I think we should submit a reviewed change. Is that correct?", "verify_understanding"),
        ("How should the team schedule a review?", "give_support"),
        ("Can you explain the assignment's example of inspection?", "give_support"),
        ("Is using story points useful for estimating the work?", "verify_understanding"),
        ("What is the difference between story points and hours?", "continue"),
        ("Would a deadline justify skipping inspection?", "verify_understanding"),
    ]
    for message, action in cases:
        interpreted = classifier._validated_llm_classification({
            "conversation_action": action, "retrieval_query": message,
            "target_concepts": ["inspection"], "subtopic_request": False,
        }, message, history, assistance_boundary="allowed_help")
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=interpreted):
            result = asyncio.run(classify_message(message, history))
        assert result.conversation_action == action
        assert should_evaluate_answer(message, history, result) is (action in {"evaluate_answer", "verify_understanding"})


def test_course_questions_follow_the_same_support_path_regardless_of_wording():
    for message in (
        "What is the assignment deadline?", "What are the Assignment 4 submission requirements?",
        "Which file should I submit?", "When should I submit my work?", "Show me the uploaded files",
        "Please explain the grading rubric", "What is the class schedule?",
        "When is the assignment due?", "What are the requirements for Assignment 4?",
        "What is the deadline?", "Could you tell me the assignment deadline?",
        "Just tell me which file I should submit.", "What is the late submission policy?",
        "Can you tell me the schedule of the course?", "Which course documents are available?",
    ):
        result = classifier._validated_llm_classification(
            {"conversation_action": "give_support", "subtopic_request": False}, message, [],
        )
        assert result.conversation_action == "give_support"
        assert result.dialogue_status == "requesting_support"
        assert not should_evaluate_answer(message, [ChatMessage(role="assistant", content="Why inspect feedback?")], result)


def test_merged_verification_has_one_current_schema_action_and_normalizes_saved_claim_actions():
    assert set(classifier.CONVERSATION_ACTIONS) == {
        "continue", "give_support", "evaluate_answer", "verify_understanding", "complete", "change_topic",
    }
    saved = classifier._classification_from_action(conversation_action="verify_claim")
    assert saved.conversation_action == "verify_understanding"
    assert saved.dialogue_status == "requesting_verification"
    for previous in ({"conversation_action": "verify_claim"}, {"message_role": "confirmation_request"},
                     {"message_role": "understanding_claim"}):
        option = ClarificationOption.model_validate({
            "label": "Check my understanding", "resolved_message": "The team should inspect feedback, right?", **previous,
        })
        assert option.conversation_action == "verify_understanding"


def test_self_reports_and_concrete_claims_share_the_verification_action_without_sharing_evaluation_credit():
    history = [ChatMessage(role="assistant", content="How should feedback change the team's plan?")]
    for message in ("I understand now.", "I get it now.", "Yes, I understood.", "That makes sense."):
        selected = classifier._classification_from_action(conversation_action="verify_understanding")
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=selected):
            result = asyncio.run(classify_message(message, history))
        assert result.conversation_action == "verify_understanding"
        assert result.dialogue_status == "requesting_verification"
        assert not should_evaluate_answer(message, history, result)
    message = "I understand that the team should adapt because users' feedback challenges its assumption, right?"
    selected = classifier._classification_from_action(conversation_action="verify_understanding")
    assert should_evaluate_answer(message, history, selected)


def test_merged_verification_preserves_a_model_interpreted_self_report_without_fixed_words():
    message = "I have a good understanding now."
    history = [ChatMessage(role="assistant", content="How should the team use feedback?")]
    selected = classifier._validated_llm_classification({
        "conversation_action": "verify_understanding", "target_concepts": ["inspection"],
        "retrieval_query": "How to apply inspection to user feedback", "subtopic_request": False,
    }, message, history)
    with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=selected):
        result = asyncio.run(classify_message(message, history))
    assert result.conversation_action == "verify_understanding"
    assert result.dialogue_status == "requesting_verification"


@pytest.mark.parametrize("action", [[], {}])
def test_malformed_saved_clarification_actions_raise_validation_errors(action):
    with pytest.raises(ValidationError):
        ClarificationOption.model_validate({
            "label": "Check my understanding", "conversation_action": action,
            "resolved_message": "The team should inspect feedback, right?",
        })


def test_classification_contains_only_current_in_memory_fields():
    classification = classifier._classification_from_action(conversation_action="continue")
    assert set(asdict(classification)) == {
        "conversation_action", "dialogue_status", "target_concepts", "target", "rewritten_query",
        "retrieval_subqueries", "subtopic_request", "source", "assistance_boundary",
    }


@pytest.mark.parametrize("value", [None, True, 1, [], {}, "unknown", "verify_claim "])
def test_action_normalizer_rejects_invalid_values_without_type_errors(value):
    from app.schemas import normalize_conversation_action
    assert normalize_conversation_action(value) is None


@pytest.mark.parametrize("action", ["evaluate_answer", "verify_understanding"])
@pytest.mark.parametrize("message", [
    "I'm not sure, but the students' frustration is evidence the long form may not work, so we should inspect it and simplify signup.",
    "Your hint suggests the mobile feedback contradicts our assumption, so we should move simpler signup higher in the backlog.",
    "The hint helped me see why actual user feedback should change the team's original plan.",
])
def test_support_words_inside_reasoning_do_not_override_the_model_answer_action(action, message):
    history = [ChatMessage(role="assistant", content="How should feedback affect the next backlog decision, and why?")]
    selected = classifier._classification_from_action(conversation_action=action, assistance_boundary="allowed_help")
    with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=selected) as model:
        result = asyncio.run(classify_message(message, history, tutoring_context={}))
    model.assert_awaited_once()
    assert result.conversation_action == action
    assert result.assistance_boundary == "allowed_help"
    assert should_evaluate_answer(message, history, result)


@pytest.mark.parametrize("action", ["evaluate_answer", "verify_understanding"])
@pytest.mark.parametrize("message", [
    "I don't know.", "I'm not sure.", "I'm still confused.", "Can I have a hint?",
    "Could you give me a hint?", "Please give me a hint.", "I need a clue.",
    "Can you rephrase your question?", "Answer directly: explain inspection.",
    "I don't know what to say.", "I'm not sure how to answer this question.",
    "I don't understand this part.", "I don’t understand this part.",
])
def test_literal_support_requests_cannot_earn_progress_or_replace_the_model_action(action, message):
    history = [ChatMessage(role="assistant", content="How should feedback affect the next backlog decision, and why?")]
    selected = classifier._classification_from_action(conversation_action=action, assistance_boundary="allowed_help")
    with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=selected):
        result = asyncio.run(classify_message(message, history, tutoring_context={}))
    assert result.conversation_action == action
    assert result.assistance_boundary == "allowed_help"
    assert not should_evaluate_answer(message, history, result)
