from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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
            clarification_question="In this assignment or generally?",
            clarification_options=(
                ClarificationOption(label="In this assignment", conversation_action="direct",
                                    resolved_message="Explain the Sprint Goal in this assignment."),
                ClarificationOption(label="Generally", conversation_action="direct",
                                    resolved_message="Explain the Sprint Goal generally."),
            ),
        )
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=ambiguous):
            result = asyncio.run(classify_message("what's the sprint goal?", history))
        self.assertEqual(result.conversation_action, "continue")
        self.assertFalse(result.needs_clarification)
        self.assertEqual(result.target_concepts, ("sprint goal",))

    def test_stray_trailing_quote_does_not_turn_ok_into_an_answer(self) -> None:
        history = [ChatMessage(role="assistant", content="What should the reviewer check first?")]
        result = classifier._rule_classification("ok'", history)
        self.assertEqual(result.conversation_action, "continue")
        self.assertFalse(result.has_substantive_claim)

    def test_model_ambiguity_does_not_pause_an_acknowledgement(self) -> None:
        history = [ChatMessage(role="assistant", content="What should the reviewer check first?")]
        fallback = classifier._rule_classification("ok", history)
        ambiguous = classifier._validated_llm_classification(
            {"message_role": "ambiguous", "target_concepts": [],
             "retrieval_query": "review question", "retrieval_subqueries": [],
             "operational_request": "none"},
            "ok", fallback,
        )
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=ambiguous):
            result = asyncio.run(classify_message("ok", history, "Code review"))
        self.assertFalse(result.needs_clarification)
        self.assertEqual(result.conversation_action, "continue")
        self.assertEqual(result.clarification_options, ())

    def test_clarification_options_do_not_add_a_fixed_support_choice(self) -> None:
        options = classifier._validated_clarification_options({"clarification_options": [
            {"label": "Explain this assignment", "conversation_action": "direct",
             "resolved_message": "Please explain this assignment."},
            {"label": "Explain the general term", "conversation_action": "direct",
             "resolved_message": "Please explain the term generally."},
        ]})
        self.assertEqual([option.label for option in options], [
            "Explain this assignment", "Explain the general term",
        ])

    def test_model_interpretation_of_short_reply_is_not_overridden_by_acknowledgement_rule(self) -> None:
        history = [ChatMessage(role="assistant", content="Does that clarify how it works?")]
        observed = classifier._classification_from_action(conversation_action="verify_understanding")
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=observed):
            result = asyncio.run(classify_message("ok", history, "Code review"))
        self.assertEqual(result.conversation_action, "verify_understanding")
        self.assertFalse(result.needs_clarification)

    def test_model_support_request_is_not_overridden_by_answer_fallback(self) -> None:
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
        result = classifier._rule_classification("ok", [])
        self.assertEqual(result.conversation_action, "continue")

    def test_unknown_recent_term_is_a_follow_up_and_corrects_transposed_acronym(self) -> None:
        message = "I don't know what the PATL is"
        history = [
            ChatMessage(role="assistant", content="Ask the reviewer to PTAL after you upload the revision."),
            ChatMessage(role="assistant", content="Would you use PATL here?"),
        ]
        mistaken = MessageClassification(
            conversation_action="give_support",
            route="learning",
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
            classifier._rule_classification(message, []),
        )
        self.assertEqual(result.conversation_action, "give_support")
        self.assertTrue(result.subtopic_request)

    def test_pronoun_fallback_does_not_override_a_model_detected_new_topic(self) -> None:
        message = "Why does that matter?"
        history = [ChatMessage(role="assistant", content="Compare two approaches.")]
        model_result = classifier._classification_from_action(
            conversation_action="continue", concepts=("code review",),
        )
        self.assertEqual(classifier._rule_classification(message, history).conversation_action, "give_support")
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
        observation = classifier._validated_llm_classification(
            {"message_role": "follow_up"}, "Could you elaborate?",
            classifier._rule_classification("Could you elaborate?", []),
        )
        self.assertEqual(observation.conversation_action, "give_support")

    def test_new_concept_question_cannot_become_administrative(self) -> None:
        message = "what is the code review/"
        result = classifier._validated_llm_classification(
            {
                "route": "administrative",
                "target_concepts": ["unit testing", "code review"],
                "conversation_state": "changing_topic",
                "dialogue_status": "new_topic",
                "conversation_action": "continue",
                "retrieval_query": "what is code review",
                "operational_request": "none",
            },
            message,
            classifier._rule_classification(message, [
                ChatMessage(role="user", content="what is the unit testing"),
            ]),
        )
        self.assertEqual(result.route, "learning")
        self.assertEqual(result.target_concepts, ("code review",))
        self.assertEqual(result.conversation_action, "change_topic")

    def classify_with_rules(
        self, message: str, history: list[ChatMessage] | None = None,
    ) -> MessageClassification:
        with patch.object(settings, "CLASSIFIER_ENABLED", False):
            return asyncio.run(classify_message(message, history or []))

    def test_extracts_clean_concept_from_explain_what_question(self) -> None:
        result = self.classify_with_rules("Explain what GitHub is.")
        self.assertEqual(result.route, "learning")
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
            classifier._rule_classification(message, []),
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
                "conversation_action": "clarify",
                "confidence": 0.95,
                "needs_clarification": False,
                "clarification_question": None,
                "retrieval_query": "truth table for p q p iff q",
            },
            message,
            classifier._rule_classification(message, []),
        )
        self.assertEqual(result.target, "truth table")
        self.assertEqual(result.conversation_action, "give_support")
        self.assertFalse(result.needs_clarification)
        self.assertIsNone(result.clarification_question)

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
            classifier._rule_classification(message, []),
        )
        self.assertEqual(result.conversation_action, "continue")
        self.assertFalse(result.needs_clarification)

    def test_question_about_previous_tutor_wording_is_not_clarified_again(self) -> None:
        message = 'what is the "his original approach meaning" in the context'
        history = [ChatMessage(role="assistant", content=(
            "Alex explains his payment bug fix to Sam without changing his original approach. "
            "How can he make the logic clear?"
        ))]
        mistaken = MessageClassification(
            route="learning",
            dialogue_status="requesting_support", conversation_action="clarify",
            confidence=0.95, needs_clarification=True,
            clarification_question="Could you clarify what you want to explore or verify?",
        )
        with patch("app.classifier._classify_with_llm", return_value=mistaken):
            result = asyncio.run(classify_message(message, history, "What is code review?"))
        self.assertEqual(result.conversation_action, "give_support")
        self.assertFalse(result.needs_clarification)
        self.assertIsNone(result.clarification_question)

    def test_request_to_make_previous_question_clearer_is_not_clarified_again(self) -> None:
        message = "Sorry, I didn't get your question. Can you make it a bit clearer?"
        history = [ChatMessage(
            role="assistant",
            content=(
                "If they say the loop is needed for a specific reason, what is one simple way "
                "you could ask them to clarify that reason without changing your logic?"
            ),
        )]
        mistaken = MessageClassification(
            route="unclear",
            dialogue_status="requesting_support", conversation_action="clarify",
            confidence=0.95, needs_clarification=True,
            clarification_question="Could you clarify what you want to explore or verify?",
            source="llm",
        )
        with patch("app.classifier._classify_with_llm", return_value=mistaken):
            result = asyncio.run(classify_message(message, history, "Explain code review to me"))
        self.assertEqual(result.route, "learning")
        self.assertEqual(result.conversation_action, "give_support")
        self.assertFalse(result.needs_clarification)

    def test_declarative_answer_to_tutor_is_not_treated_as_clarification_request(self) -> None:
        message = "it's very hard to identify which part improves and changes."
        history = [
            ChatMessage(role="user", content="What is code review?"),
            ChatMessage(role="assistant", content=(
                "If Alex submits a massive change instead of keeping it small, "
                "what happens to the team's review?"
            )),
        ]
        mistaken = MessageClassification(
            route="learning",
            target_concepts=("identifying improvements", "massive changes"), dialogue_status="requesting_support",
            conversation_action="clarify", confidence=0.85, needs_clarification=True,
            clarification_question="Could you clarify what you want to explore or verify?",
            source="llm",
        )
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content='{"relationship":"answer","substantive_answer":true}'
        ))])
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.chat.completions.create.return_value = response
        with patch("app.classifier._classify_with_llm", return_value=mistaken), patch(
            "app.classifier._client_config", return_value=("Ollama", "ollama", "http://localhost:11434/v1", "qwen")
        ), patch("openai.AsyncOpenAI", return_value=client):
            result = asyncio.run(classify_message(message, history, "What is code review?"))
        self.assertEqual(result.dialogue_status, "answering_tutor")
        self.assertEqual(result.conversation_action, "evaluate_answer")
        self.assertTrue(result.has_substantive_claim)
        self.assertFalse(result.needs_clarification)
        self.assertTrue(should_evaluate_answer(message, history, result))

    def test_explicit_uncertainty_still_gets_support(self) -> None:
        message = "I'm confused and don't know what changes."
        history = [ChatMessage(role="assistant", content="What happens when the change gets large?")]
        support = MessageClassification(
            route="learning",
            dialogue_status="requesting_support", conversation_action="clarify",
            needs_clarification=True, clarification_question="Which part is confusing?",
            source="llm",
        )
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content='{"relationship":"support_request","substantive_answer":false}'
        ))])
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.chat.completions.create.return_value = response
        with patch("app.classifier._classify_with_llm", return_value=support), patch(
            "app.classifier._client_config", return_value=("Ollama", "ollama", "http://localhost:11434/v1", "qwen")
        ), patch("openai.AsyncOpenAI", return_value=client):
            result = asyncio.run(classify_message(message, history, "What is code review?"))
        self.assertFalse(result.needs_clarification)
        self.assertEqual(result.conversation_action, "give_support")
        self.assertEqual(result.dialogue_status, "requesting_support")
        self.assertFalse(should_evaluate_answer(message, history, result))

    def test_administrative_questions_are_protected_by_rules(self) -> None:
        result = self.classify_with_rules("What are the Assignment 4 submission requirements?")
        self.assertEqual(result.route, "course_or_app_info")
        self.assertFalse(result.needs_clarification)

    def test_follow_up_resolves_the_recent_course_concept(self) -> None:
        history = [
            ChatMessage(role="user", content="What is version control?"),
            ChatMessage(role="assistant", content="Imagine two developers edit one file. What problem might appear?"),
        ]
        result = self.classify_with_rules("Why is that important?", history)
        self.assertEqual(result.target_concepts, ("version control",))
        self.assertIn("version control", result.rewritten_query or "")

    def test_natural_comparison_question_finds_both_concepts_without_a_question_type(self) -> None:
        result = self.classify_with_rules("How are Git and GitHub different?")
        self.assertEqual(result.target_concepts, ("Git", "GitHub"))
        self.assertNotIn("question_type", classifier.CLASSIFICATION_SCHEMA["properties"])

    def test_short_message_continues_to_tutor(self) -> None:
        result = self.classify_with_rules("configuration")
        self.assertFalse(result.needs_clarification)
        self.assertEqual(result.route, "learning")

    def test_classifier_keeps_all_relevant_concepts_without_a_topic_list(self) -> None:
        message = "How do energy, water, light, carbon, and temperature interact?"
        result = classifier._validated_llm_classification(
            {
                "target_concepts": ["energy", "water", "light", "carbon", "temperature"],
                "retrieval_query": message,
            },
            message,
            classifier._rule_classification(message, []),
        )
        self.assertEqual(
            result.target_concepts,
            ("energy", "water", "light", "carbon", "temperature"),
        )

    def test_compound_question_keeps_distinct_grounded_searches(self) -> None:
        message = "How do code review and automated tests catch different defects?"
        result = classifier._validated_llm_classification(
            {
                "retrieval_query": "code review automated tests defect detection",
                "retrieval_subqueries": [
                    "code review defect detection",
                    "automated tests defect detection",
                    "unrelated astronomy topic",
                ],
            },
            message,
            classifier._rule_classification(message, []),
        )
        self.assertEqual(
            result.retrieval_subqueries,
            ("code review defect detection", "automated tests defect detection"),
        )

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
                "conversation_action": "continue",
                "has_substantive_claim": True,
                "confidence": 0.6,
                "needs_clarification": True,
                "clarification_question": "Is your answer about detecting conflicts before merging?",
                "retrieval_query": "version control conflict detection code organization",
            },
            message,
            classifier._rule_classification(message, history),
        )

        self.assertFalse(result.needs_clarification)
        self.assertIsNone(result.clarification_question)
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

    def test_invalid_llm_output_falls_back_to_rules(self) -> None:
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="not json"))])
        with (
            patch.object(classifier, "_client_config", return_value=("OpenAI", "test-key", "https://example.test", "test-model")),
            patch.object(classifier, "chat_completion", new_callable=AsyncMock, return_value=response),
        ):
            result = asyncio.run(classify_message("What is version control?", []))

        self.assertEqual(result.source, "rules")
        self.assertEqual(result.target_concepts, ("version control",))

    def test_llm_routes_a_bare_understanding_claim_to_verification(self) -> None:
        fallback = classifier._rule_classification("I understand it.", [])
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["version control"],
                "conversation_state": "claiming_understanding",
                "dialogue_status": "claiming_understanding",
                "conversation_action": "verify_understanding",
                "has_substantive_claim": False,
                "wants_to_continue": True,
                "confidence": 0.95,
                "needs_clarification": False,
                "retrieval_query": "version control",
            },
            "I understand it.",
            fallback,
        )
        self.assertEqual(result.conversation_action, "verify_understanding")
        self.assertFalse(result.has_substantive_claim)

    def test_llm_cannot_turn_ordinary_definition_into_direct_answer(self) -> None:
        message = "what is the code review"
        fallback = classifier._rule_classification(message, [])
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
            fallback,
        )
        self.assertEqual(result.conversation_action, "continue")

    def test_llm_routes_a_substantive_confirmation_request_to_claim_check(self) -> None:
        message = "I think Git and GitHub are the same. Is that correct?"
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["Git", "GitHub"],
                "conversation_state": "possible_misconception",
                "dialogue_status": "requesting_confirmation",
                "conversation_action": "verify_claim",
                "has_substantive_claim": True,
                "wants_to_continue": True,
                "confidence": 0.97,
                "needs_clarification": False,
                "retrieval_query": "Git and GitHub relationship",
            },
            message,
            classifier._rule_classification(message, []),
        )
        # A claim check continues through retrieval and evaluation.
        self.assertEqual(result.conversation_action, "verify_claim")
        self.assertTrue(result.has_substantive_claim)

    def test_let_me_get_this_straight_keeps_claim_check_action(self) -> None:
        message = "so let me get this straight, the sprint backlog contains: sprint goal, product backlog, and plan?"
        history = [ChatMessage(role="assistant", content="How would you adjust the Sprint Goal for mobile signup?")]
        fallback = classifier._rule_classification(message, history)
        result = classifier._validated_llm_classification(
            {
                "conversation_action": "verify_claim",
                "target_concepts": ["Sprint Backlog", "Sprint Goal", "Product Backlog", "plan"],
                "missing_context": None,
                "clarification_question": None,
                "clarification_options": [],
                "retrieval_query": "Sprint Backlog components",
                "retrieval_subqueries": [],
                "operational_request": "none",
            },
            message, fallback,
        )
        self.assertEqual(result.conversation_action, "verify_claim")
        self.assertEqual(result.dialogue_status, "requesting_confirmation")

    def test_llm_cannot_treat_plain_student_answer_as_confirmation_request(self) -> None:
        message = "It reduces code conflicts in a team."
        fallback = classifier._rule_classification(
            message,
            [ChatMessage(role="assistant", content="What problem might version control help solve?")],
        )
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["version control"],
                "conversation_state": "possible_misconception",
                "dialogue_status": "requesting_confirmation",
                "conversation_action": "verify_claim",
                "has_substantive_claim": True,
                "confidence": 0.97,
                "needs_clarification": False,
                "retrieval_query": "version control code conflicts",
            },
            message,
            fallback,
        )
        self.assertEqual(result.dialogue_status, "answering_tutor")
        self.assertEqual(result.conversation_action, "evaluate_answer")

    def test_merge_conflict_answer_is_evaluated_even_when_it_says_cannot_be_combined(self) -> None:
        message = (
            "A merge conflict will inevitably occur because both developers changed the same file "
            "independently, so their changes cannot be combined automatically."
        )
        history = [ChatMessage(role="assistant", content="What happens when both teammates edit the same file?")]
        fallback = classifier._rule_classification(message, history)
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["merge conflict"], "conversation_state": "possible_misconception",
                "dialogue_status": "requesting_confirmation", "conversation_action": "verify_claim",
                "has_substantive_claim": True, "confidence": 0.95,
                "needs_clarification": False, "retrieval_query": "merge conflict definition",
            },
            message,
            fallback,
        )
        self.assertEqual(result.conversation_action, "evaluate_answer")
        self.assertNotEqual(result.dialogue_status, "requesting_confirmation")
        self.assertTrue(should_evaluate_answer(message, history, result))

    def test_low_confidence_completion_is_softened(self) -> None:
        message = "Thanks, I think that is enough."
        result = classifier._validated_llm_classification(
            {
                "dialogue_status": "closing",
                "conversation_action": "complete",
                "wants_to_continue": False,
                "confidence": 0.62,
            },
            message,
            classifier._rule_classification(message, []),
        )
        self.assertEqual(result.conversation_action, "complete")
        self.assertFalse(result.wants_to_continue)

    def test_llm_can_explicitly_classify_document_listing_request(self) -> None:
        message = "Which documents are currently published for this course?"
        result = classifier._validated_llm_classification(
            {
                "route": "administrative",
                "operational_request": "list_documents",
                "confidence": 0.98,
                "needs_clarification": False,
                "retrieval_query": message,
            },
            message,
            classifier._rule_classification(message, []),
        )
        self.assertEqual(result.operational_request, "list_documents")
        self.assertEqual(result.route, "course_or_app_info")

    def test_learning_statement_keeps_operational_request_none(self) -> None:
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
                "operational_request": "none",
                "confidence": 0.95,
                "needs_clarification": False,
                "retrieval_query": "code annotations lines format",
            },
            message,
            classifier._rule_classification(message, []),
        )
        self.assertEqual(result.route, "learning")
        self.assertEqual(result.operational_request, "none")

    def test_llm_classifies_support_without_assigning_a_hint_level(self) -> None:
        message = "I still do not understand code review."
        result = classifier._validated_llm_classification(
            {
                "route": "learning",
                "target_concepts": ["code review"],
                "conversation_state": "uncertain",
                "dialogue_status": "uncertain",
                "conversation_action": "continue",
                "understanding_level": "beginner",
                "confidence": 0.96,
                "needs_clarification": False,
                "retrieval_query": "code review purpose process",
            },
            message,
            classifier._rule_classification(message, []),
        )
        # The pre-retrieval classifier no longer claims to measure mastery.
        self.assertEqual(result.understanding_level, "unknown")
        self.assertEqual(result.conversation_action, "give_support")

    def test_live_schema_contains_the_selected_action_and_supporting_observations(self) -> None:
        properties = classifier.CLASSIFICATION_SCHEMA["properties"]
        self.assertIn("conversation_action", properties)
        self.assertNotIn("message_role", properties)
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
                "retrieval_subqueries": [],
                "operational_request": "none",
            },
            message,
            classifier._rule_classification(message, history),
        )
        self.assertEqual(result.conversation_action, "give_support")
        self.assertEqual(result.dialogue_status, "requesting_support")
        self.assertFalse(result.needs_clarification)
        self.assertFalse(should_evaluate_answer(message, history, result))

        answer = classifier._classification_from_action(
            conversation_action="evaluate_answer",
            concepts=("code review",),
        )
        self.assertTrue(should_evaluate_answer("I would split the change into smaller pieces.", history, answer))

    def test_mixed_uncertainty_and_tentative_answer_continues_as_support(self) -> None:
        message = "I'm not sure. Perhaps, any updates from me?"
        history = [
            ChatMessage(role="assistant", content="What specific change would you add to the repository?"),
        ]
        ambiguous = classifier._classification_from_action(
            conversation_action="continue",
            concepts=("repository",),
            missing_context="whether the student is answering or asking for another example",
            clarification_question="Which meaning did you intend?",
            clarification_options=(
                ClarificationOption(
                    label="Any update could be reviewed",
                    conversation_action="evaluate_answer",
                    resolved_message="I am suggesting that any update I make could be reviewed.",
                ),
                ClarificationOption(
                    label="Give me another example",
                    conversation_action="give_support",
                    resolved_message="I would like another example of a repository update.",
                ),
            ),
        )
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=ambiguous):
            result = asyncio.run(classify_message(message, history, learning_topic="What is code review?"))

        self.assertEqual(result.conversation_action, "give_support")
        self.assertFalse(result.needs_clarification)
        self.assertEqual(result.clarification_options, ())
        self.assertFalse(should_evaluate_answer(message, history, result))

    def test_plain_uncertainty_remains_a_support_request(self) -> None:
        message = "I'm not sure."
        history = [ChatMessage(role="assistant", content="Why should Sam review the change?")]
        ambiguous = classifier._classification_from_action(
            conversation_action="continue",
            clarification_question="What did you mean?",
            clarification_options=(
                ClarificationOption(
                    label="I am answering",
                    conversation_action="evaluate_answer",
                    resolved_message="I am answering the question.",
                ),
                ClarificationOption(
                    label="I need help",
                    conversation_action="give_support",
                    resolved_message="I need help with the question.",
                ),
            ),
        )
        with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=ambiguous):
            result = asyncio.run(classify_message(message, history, learning_topic="What is code review?"))

        self.assertEqual(result.conversation_action, "give_support")
        self.assertFalse(result.needs_clarification)
        self.assertEqual(result.clarification_options, ())


if __name__ == "__main__":
    unittest.main()


def test_scoped_classifier_normalizes_direct_answer_request():
    result = MessageClassification(conversation_action="continue", source="llm")
    with patch("app.classifier._classify_with_llm", new_callable=AsyncMock, return_value=result):
        actual = asyncio.run(classify_message("Just tell me about a different subject", [], allowed_keywords=("code review",)))
    assert actual.conversation_action == "direct"


def test_scoped_classifier_sends_keyword_boundary_and_keeps_global_schema_unchanged():
    import json
    payload = {
        "conversation_action": "continue",
        "target_concepts": ["SQL joins"],
        "retrieval_query": "SQL joins",
        "retrieval_subqueries": [],
        "operational_request": "none",
        "subtopic_request": False,
    }
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])
    completion = AsyncMock(return_value=response)
    with patch("app.classifier._client_config", return_value=("Groq", "test", "http://test.invalid", "model")), patch(
        "app.classifier.chat_completion", completion,
    ):
        result = asyncio.run(classify_message("Explain SQL joins", [], allowed_keywords=("code review",)))
    request = completion.call_args.args[2]
    assert result.conversation_action == "continue"
    assert result.rewritten_query == "SQL joins"
    assert 'Instructor-approved teaching keywords' in request["messages"][0]["content"]
    assert '["code review"]' in request["messages"][0]["content"]
    assert request["response_format"]["json_schema"]["schema"] == classifier.CLASSIFICATION_SCHEMA
    assert set(classifier.CLASSIFICATION_SCHEMA["properties"]) == set(payload)
