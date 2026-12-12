import unittest
import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import rag
from app.answer_evaluation import QualitativeFeedback
from app.classifier import MessageClassification, is_contextual_meaning_request
from app.schemas import ChatMessage, Source


SCENARIO = "Imagine you and a friend share a document and want to preserve earlier versions. What would you do?"
SOURCE = Source(document_id="doc", chunk_id="chunk", title="Version control", text="Version control preserves revisions.", score=1)
CLASSIFICATION = MessageClassification(
    conversation_action="evaluate_answer", dialogue_status="answering_tutor", target="version control",
)
EVALUATION = QualitativeFeedback(
    concept="version control",
    supported_concepts=("revision history",),
    missing_concepts=(),
    critical_misconception=False,
    misconception=None,
    feedback="You explained preserved revisions.",
)


class ScenarioContinuityTests(unittest.TestCase):
    def test_contextual_wording_only_selects_the_explanation_prompt_for_support(self):
        history = [ChatMessage(role="assistant", content=SCENARIO)]
        question = "Can you rephrase your question?"
        self.assertTrue(is_contextual_meaning_request(question, history))
        for action in ("give_support", "change_topic", "verify_understanding", "evaluate_answer"):
            with self.subTest(action=action):
                content = json.dumps({"guidance_text": "Consider the earlier version.",
                                      "next_question": "What change would you inspect?"})
                complete = AsyncMock(return_value=SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
                ))
                with patch("app.rag.generation_client_config", return_value=(
                    "OpenAI", "test", "https://example.invalid", "test-model",
                )), patch("app.rag.chat_completion", complete):
                    asyncio.run(rag.generate_answer(
                        question, history, [SOURCE], assignment_scope=True,
                        classification=replace(CLASSIFICATION, conversation_action=action),
                    ))
                system = complete.await_args_list[0].args[2]["messages"][0]["content"]
                self.assertEqual(system.startswith("Explain or restate"), action == "give_support")

    def test_confirmation_request_answers_claim_without_current_step_detour(self):
        reply = json.dumps({
            "guidance_text": "Almost: it includes the Product Backlog items selected for this Sprint, not the whole Product Backlog.",
            "next_question": "",
        })
        complete = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=reply))],
        ))
        source = Source(document_id="scrum", chunk_id="backlog", title="Scrum guide",
                        text="The Sprint Backlog includes the Sprint Goal, selected Product Backlog items, and a plan.", score=1)
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer(
                "So the Sprint Backlog includes the Sprint Goal, Product Backlog, and a plan?",
                [ChatMessage(role="assistant", content="How would you adjust the Sprint Goal for mobile signup?")],
                [source], classification=replace(CLASSIFICATION, conversation_action="verify_understanding"),
                assignment_scope=True,
                active_learning_step={"title": "Adapt the plan", "scenario": "Mobile signup is difficult."},
            ))
        instruction = complete.call_args.args[2]["messages"][1]["content"]
        self.assertIn("verify their own claim", instruction)
        self.assertNotIn("Mobile signup is difficult", instruction)
        self.assertIn("not the whole Product Backlog", answer)
        complete.assert_awaited_once()
        self.assertNotIn("?", answer)

    def test_assignment_tutor_receives_feedback_about_an_off_target_answer(self):
        feedback = QualitativeFeedback(
            concept="Sprint Backlog components",
            supported_concepts=(),
            missing_concepts=("Sprint Goal", "selected Product Backlog items", "delivery plan"),
            critical_misconception=False,
            misconception=None,
            feedback="The student named the three pillars of empiricism instead of Sprint Backlog components.",
        )
        reply = json.dumps({
            "guidance_text": "Those are the pillars of empiricism. The Sprint Backlog instead contains a goal, selected work, and a plan.",
            "next_question": "If your team selected two items for this Sprint, what else would its Sprint Backlog need?",
        })
        complete = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=reply))],
        ))
        source = Source(document_id="scrum", chunk_id="backlog", title="Scrum guide",
                        text="The Sprint Backlog contains the Sprint Goal, selected Product Backlog items, and a plan.", score=1)
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer(
                "trasnpracny, adoptation, and inspect",
                [ChatMessage(role="assistant", content="What belongs in a Sprint Backlog?")],
                [source], classification=replace(CLASSIFICATION, conversation_action="evaluate_answer"),
                evaluation=feedback, assignment_scope=True,
                active_learning_step={"title": "Sprint Backlog", "question": "What belongs in it?"},
            ))
        prompt = complete.call_args.args[2]["messages"][1]["content"]
        self.assertIn("formative_observation", prompt)
        self.assertIn("three pillars of empiricism", prompt)
        self.assertIn("named a related but different concept", prompt)
        self.assertIn("Those are the pillars of empiricism", answer)

    def test_off_target_answer_repairs_generic_clarity_question(self):
        feedback = QualitativeFeedback(
            concept="Sprint Backlog components", supported_concepts=(),
            missing_concepts=("Sprint Goal", "selected items", "delivery plan"),
            critical_misconception=False, misconception=None,
            feedback="You named transparency, inspection, and adaptation, which are empiricism pillars rather than Sprint Backlog parts.",
        )
        first = json.dumps({
            "guidance_text": "The Sprint Backlog has a goal, selected work, and a plan.",
            "next_question": "Does that clarify what the Sprint Backlog includes?",
        })
        repaired = json.dumps({
            "guidance_text": "You named the three empiricism pillars. The Sprint Backlog instead lists a goal, selected work, and a plan.",
            "next_question": "If your team chose two tasks for a Sprint, what would guide that work?",
        })
        complete = AsyncMock(side_effect=[
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
            for content in (first, repaired)
        ])
        source = Source(document_id="scrum", chunk_id="backlog", title="Scrum guide",
                        text="The Sprint Backlog contains the Sprint Goal, selected Product Backlog items, and a plan.", score=1)
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer(
                "transparency, adaptation, and inspection",
                [ChatMessage(role="assistant", content="What belongs in a Sprint Backlog?")],
                [source], classification=replace(CLASSIFICATION, conversation_action="evaluate_answer"),
                evaluation=feedback, assignment_scope=True,
            ))
        self.assertEqual(complete.await_count, 2)
        self.assertIn("You named the three empiricism pillars", answer)
        self.assertNotIn("Does that clarify", answer)

    def test_feedback_in_next_question_is_moved_out_of_thinking_box(self):
        turn = rag.one_question_socratic_turn({
            "guidance_text": "",
            "next_question": (
                "Maya would refuse the order **because there's not enough bread.**\n\n"
                "**How would the machine respond to the customer?**"
            ),
        })
        self.assertEqual(turn["guidance_text"], "Maya would refuse the order **because there's not enough bread.**")
        self.assertEqual(turn["next_question"], "**How would the machine respond to the customer?**")

    def test_multiple_questions_in_question_field_keep_the_first_and_preserve_metadata(self):
        for questions in ("What changed? Why?", "What changed? Please explain why?"):
            with self.subTest(questions=questions):
                turn = {
                    "guidance_text": "Use the students' feedback as evidence.",
                    "next_question": questions,
                    "guidance_emphasis": "feedback as evidence",
                    "question_emphasis": "What changed?",
                    "evidence_action": "use_evidence",
                    "misconception_resolution": "unresolved",
                }
                result = rag.one_question_socratic_turn(turn)
                self.assertEqual(result["guidance_text"], turn["guidance_text"])
                self.assertEqual(result["next_question"], "What changed?")
                self.assertEqual(result["misconception_resolution"], "unresolved")
                self.assertEqual(result["evidence_action"], "use_evidence")

    def test_two_generated_questions_do_not_turn_a_valid_reply_into_a_fallback(self):
        reply = {
            "guidance_text": "User feedback gives the team evidence to inspect.",
            "next_question": "What changed? Please explain why?",
            "guidance_emphasis": "evidence to inspect",
            "question_emphasis": "What changed?",
        }
        complete = AsyncMock(return_value=SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content=json.dumps(reply)))]))
        with patch("app.rag.generation_client_config", return_value=("OpenAI", "test", "url", "model")), patch(
            "app.rag.chat_completion", complete,
        ):
            answer = asyncio.run(rag.generate_answer(
                "Could I have a hint?", [], [SOURCE], assignment_scope=True,
                classification=replace(CLASSIFICATION, conversation_action="give_support"),
            ))
        self.assertIn("User feedback", answer)
        self.assertIn("What changed?", answer)
        self.assertNotIn("Please explain why", answer)
        self.assertNotIn("could not generate", answer)
        complete.assert_awaited_once()

    def test_quoted_question_in_guidance_does_not_remove_the_real_followup(self):
        for opening, closing in (("'", "'"), ('"', '"'), ("‘", "’"), ("“", "”")):
            with self.subTest(opening=opening):
                turn = {
                    "guidance_text": f"The student wrote {opening}Why doesn't signup work?{closing}.",
                    "next_question": "What evidence would you inspect?",
                    "guidance_emphasis": "student wrote",
                    "question_emphasis": "What evidence would you inspect?",
                    "evidence_action": "use_evidence",
                    "misconception_resolution": "unresolved",
                }
                self.assertEqual(rag.one_question_socratic_turn(turn), turn)

    def test_question_inside_a_followup_quote_stays_complete(self):
        for opening, closing in (("'", "'"), ('"', '"'), ("‘", "’"), ("“", "”")):
            with self.subTest(opening=opening):
                turn = {
                    "guidance_text": "Consider what the students experienced.",
                    "next_question": f"How would you respond to {opening}Why doesn't signup work?{closing} using feedback?",
                    "evidence_action": "use_evidence",
                }
                self.assertEqual(rag.one_question_socratic_turn(turn), turn)

    def test_quote_punctuation_does_not_hide_two_real_questions(self):
        turn = {
            "guidance_text": "Use the reported experience as evidence.",
            "next_question": 'What does "Why?" mean here? How should we use it?',
            "guidance_emphasis": "reported experience",
            "evidence_action": "use_evidence",
        }
        result = rag.one_question_socratic_turn(turn)
        self.assertEqual(result["guidance_text"], turn["guidance_text"])
        self.assertEqual(result["next_question"], 'What does "Why?" mean here?')
        self.assertEqual(result["evidence_action"], "use_evidence")

    def test_quoted_only_guidance_is_not_moved_to_the_question_field(self):
        turn = {
            "guidance_text": 'The source quotes "What changed? Why now?"',
            "next_question": "",
            "misconception_resolution": "resolved",
        }
        self.assertEqual(rag.one_question_socratic_turn(turn), turn)

    def test_multiline_quotes_contractions_possessives_and_code_keep_their_text(self):
        explanations = [
            'The student wrote "Why now?\nWhat changed?" before revising.',
            "Students' feedback challenges the team's assumption.",
            'The example contains `print("Why?")` and `input("What now?")`.',
            'Example:\n```python\nprint("Why?")\n```\nThe message is visible.',
        ]
        for explanation in explanations:
            with self.subTest(explanation=explanation):
                turn = {"guidance_text": explanation, "next_question": "How should the team's plan change?"}
                self.assertEqual(rag.one_question_socratic_turn(turn), turn)
        turn = {"guidance_text": "Inspect the prompt.", "next_question": "How would you interpret `input('Ready?')` here?"}
        self.assertEqual(rag.one_question_socratic_turn(turn), turn)

    def test_unmatched_openers_do_not_hide_real_questions(self):
        for opener in ("'", '"', "‘", "“", "`", "```"):
            with self.subTest(opener=opener):
                first_question = f"How should the team inspect an unmatched {opener} marker?"
                turn = {
                    "guidance_text": "Inspect the report.",
                    "next_question": first_question + " What happens next?",
                    "evidence_action": "use_evidence",
                    "misconception_resolution": "unresolved",
                }
                result = rag.one_question_socratic_turn(turn)
                self.assertEqual(result["next_question"], first_question)
                self.assertEqual(result["guidance_text"], turn["guidance_text"])
                self.assertEqual(result["evidence_action"], "use_evidence")
                self.assertEqual(result["misconception_resolution"], "unresolved")

    def test_a_bold_possessive_does_not_hide_two_real_questions(self):
        first_question = "How could **students**' feedback change the plan?"
        turn = {
            "guidance_text": "Use the reported experience as evidence.",
            "next_question": first_question + " What would you prioritize?",
            "guidance_emphasis": "reported experience",
        }
        result = rag.one_question_socratic_turn(turn)
        self.assertEqual(result["next_question"], first_question)
        self.assertEqual(result["guidance_text"], turn["guidance_text"])
        self.assertEqual(result["guidance_emphasis"], "reported experience")

    def test_moving_a_preface_does_not_swallow_a_complete_quotation(self):
        turn = {"guidance_text": "Consider the report.",
                "next_question": 'The user asked "Why?". What evidence answers that question?'}
        result = rag.one_question_socratic_turn(turn)
        self.assertEqual(result["guidance_text"], 'Consider the report.\n\nThe user asked "Why?".')
        self.assertEqual(result["next_question"], "What evidence answers that question?")

    def test_tutor_can_explain_its_own_scenario_actor_without_a_document_match(self):
        published_scenario = (
            'A customer types "small" into the kiosk. The kitchen’s manager, Maya, '
            'wonders if the order can be fulfilled. What would Maya do with only 1 slice of bread?'
        )
        self.assertTrue(is_contextual_meaning_request(
            "who is maya?", [ChatMessage(role="assistant", content=published_scenario)],
            published_scenario,
        ))
        history = [ChatMessage(role="assistant", content=(
            "The machine checks inventory before asking for payment. "
            "What would Maya do if only 1 slice of bread were left?"
        ))]
        self.assertTrue(is_contextual_meaning_request("Maya is customer or developer?", history))
        self.assertTrue(is_contextual_meaning_request("who is maya?", history))
        self.assertFalse(is_contextual_meaning_request("Maya is customer or developer?", []))
        self.assertFalse(is_contextual_meaning_request("What is the machine's price?", history))
        later_history = history + [ChatMessage(role="user", content="I see.")] * 9
        self.assertFalse(is_contextual_meaning_request("Maya is customer or developer?", later_history))
        self.assertTrue(is_contextual_meaning_request(
            "Maya is customer or developer?", later_history, history[0].content,
        ))

        model_reply = json.dumps({
            "guidance_text": "I hadn't said who Maya was. I meant the customer in that example.",
            "next_question": "",
        })
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=model_reply))])
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("openai.AsyncOpenAI", return_value=client):
            answer = asyncio.run(rag.generate_answer(
                "Maya is customer or developer?", later_history, [], assignment_scope=True,
                active_learning_step={"scenario": history[0].content},
            ))
        self.assertIn("I hadn't said who Maya was", answer)
        self.assertIn("If you never established the person's role", create.call_args.kwargs["messages"][0]["content"])

    def test_quoted_refund_message_is_not_split_into_thinking_step(self):
        model_reply = json.dumps({
            "guidance_text": "The required message is '**Sorry, that**'s not enough money.",
            "next_question": "Money refunded.' Does your answer match that exact text from the requirements?",
        })
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=model_reply))])
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch("app.rag.generation_client_config", return_value=(
            "openai", "test-key", "https://api.openai.com/v1", "test-model"
        )), patch("openai.AsyncOpenAI", return_value=client):
            answer = asyncio.run(rag.generate_answer(
                "The inserted money must be refunded", [], [SOURCE], assignment_scope=True,
            ))
        self.assertEqual(answer.replace("**", ""), "The required message is 'Sorry, that's not enough money. Money refunded.'")
        self.assertIn("never split a quote across the fields", create.call_args.kwargs["messages"][3]["content"])

    def test_exact_text_confirmation_is_removed_without_affecting_application_question(self):
        self.assertTrue(rag.confirms_answer_just_supplied(
            "Does your answer match that exact text from the requirements?"
        ))
        self.assertFalse(rag.confirms_answer_just_supplied(
            "If the customer pays too little, what should the machine do with the coins?"
        ))

    def test_tutor_emphasis_selects_reason_and_core_question(self):
        self.assertEqual(rag.ensure_tutor_emphasis(
            "The order cannot continue. The machine has no bread.", "The machine has no bread."
        ), "The order cannot continue. **The machine has no bread.**")
        self.assertEqual(rag.ensure_tutor_emphasis(
            "The order cannot continue. **The machine has no bread.**"
        ), "The order cannot continue. **The machine has no bread.**")
        self.assertEqual(rag.ensure_tutor_emphasis(
            "Before asking for money, what should the machine check?", purpose="question"
        ), "Before asking for money, **what should the machine check?**")
        self.assertEqual(rag.ensure_tutor_emphasis(
            "The machine stops because it lacks bread."
        ), "The machine stops **because it lacks bread.**")
        self.assertEqual(rag.ensure_tutor_emphasis(
            "Since you have the bill, what message should appear?", "Since you have the bill", purpose="question"
        ), "Since you have the bill, **what message should appear?**")

    def test_explicit_correction_is_emphasized_even_with_other_bold_text(self):
        correction = "One thing to fix: the team already assumed students wanted a long form."
        for prefix in ("You are right. ", "**You are right.** "):
            with self.subTest(prefix=prefix):
                self.assertEqual(rag.ensure_tutor_emphasis(prefix + correction), prefix + f"**{correction}**")
        self.assertEqual(rag.ensure_tutor_emphasis(f"**{correction}**"), f"**{correction}**")
        self.assertEqual(rag.ensure_tutor_emphasis(
            "**One thing to fix:** use `__init__` and `value ** 2`."
        ), "**One thing to fix: use `__init__` and `value ** 2`.**")

    def test_tutor_uses_model_selected_clauses_in_both_reply_parts(self):
        model_reply = json.dumps({
            "guidance_text": "There is no bread. The order must stop before payment.",
            "next_question": "Before taking money, what should the machine check?",
            "guidance_emphasis": "The order must stop before payment.",
            "question_emphasis": "what should the machine check?",
        })
        complete = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=model_reply))],
        ))
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer("The customer paid", [], [SOURCE], assignment_scope=True))
        self.assertEqual(answer, "There is no bread. **The order must stop before payment.**\n\n"
                         "Before taking money, **what should the machine check?**")
        schema = complete.call_args.args[2]["response_format"]["json_schema"]["schema"]
        required = schema["required"]
        self.assertIn("guidance_text", required)
        self.assertIn("guidance_emphasis", required)
        self.assertIn("question_emphasis", required)
        self.assertNotIn("lead_in", schema["properties"])
        self.assertNotIn("lead_emphasis", schema["properties"])

    def test_guided_answer_without_question_or_quiz_invitation_is_repaired(self):
        first = json.dumps({
            "guidance_text": "Saving the revision preserves an earlier version for the team.",
            "next_question": "", "guidance_emphasis": "", "question_emphasis": "",
        })
        repaired = json.dumps({
            "guidance_text": "Saving the revision preserves an earlier version for the team.",
            "next_question": "If a teammate changes it tomorrow, how could you compare the versions?",
            "guidance_emphasis": "preserves an earlier version", "question_emphasis": "how could you compare the versions?",
        })
        complete = AsyncMock(side_effect=[
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=first))]),
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=repaired))]),
        ])
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer(
                "I would save the previous version", [ChatMessage(role="assistant", content="How could the team preserve an earlier version?")],
                [SOURCE], assignment_scope=True,
                active_learning_step={"title": "Version history", "goal": "Compare revisions"},
                classification=MessageClassification(conversation_action="evaluate_answer"),
            ))
        self.assertEqual(complete.await_count, 2)
        self.assertIn("how could you compare the versions?", answer)

    def test_assignment_tutor_does_not_rewrite_a_similar_follow_up(self):
        question = (
            "Based on the example where a user inserted $3.00 for a $1.75 sandwich, "
            "what exact text should the machine display to show the correct change?"
        )
        history = [ChatMessage(role="assistant", content=(
            "**Your next thinking step**\n" + question
        ))]
        model_reply = json.dumps({
            "guidance_text": "The change is $1.25. The required message is 'Here is $1.25 in change'.",
            "next_question": question,
        })
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=model_reply))])
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch("app.rag.generation_client_config", return_value=(
            "openai", "test-key", "https://api.openai.com/v1", "test-model"
        )), patch("openai.AsyncOpenAI", return_value=client):
            answer = asyncio.run(rag.generate_answer(
                "1.25$ refunded", history, [SOURCE], assignment_scope=True,
            ))
        self.assertEqual(create.await_count, 1)
        self.assertIn(question, answer.replace("**", ""))
        self.assertIn("Acknowledge the correct substance", create.call_args_list[0].kwargs["messages"][1]["content"])

    def test_numbered_follow_ups_are_reduced_to_one_question(self):
        turn = {
            "guidance_text": (
                "In your registration project, think about priorities and teamwork.\n\n"
                "1. Who chooses what gets built first?\n"
                "2. Who helps the team work through obstacles?\n"
                "3. Who builds and tests the feature?"
            ),
            "next_question": "",
        }
        result = rag.one_question_socratic_turn(turn)
        self.assertEqual(result["guidance_text"], "In your registration project, think about priorities and teamwork.")
        self.assertEqual(result["next_question"], "Who chooses what gets built first?")

    def test_inline_follow_up_does_not_include_its_answer_or_second_question(self):
        turn = {
            "guidance_text": (
                "The Product Owner orders the backlog. "
                "In this example, who decides whether students need search or event details? "
                "That is the Product Owner. Who builds the registration feature? Those are the Developers."
            ),
            "next_question": "",
        }
        result = rag.one_question_socratic_turn(turn)
        self.assertEqual(result["guidance_text"], "The Product Owner orders the backlog.")
        self.assertEqual(result["next_question"],
                         "In this example, who decides whether students need search or event details?")

    def test_subtopic_explanation_checks_clarity_then_confirmation_resumes_application(self):
        explanation = json.dumps({
            "guidance_text": "A backlog is the team's ordered list of work. In this example, fixing signup is one item.",
            "next_question": "Does that example clarify what a backlog item is, or which part is still unclear?",
        })
        confirmation_draft = json.dumps({"guidance_text": "Glad that helped.", "next_question": ""})
        resumed = json.dumps({
            "guidance_text": "Glad that helped.",
            "next_question": "If students struggle with signup, where would you place that work in the team's list?",
        })
        responses = [
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])
            for content in (explanation, confirmation_draft, resumed)
        ]
        create = AsyncMock(side_effect=responses)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        step = {"title": "Plan the work", "goal": "Prioritize the backlog",
                "scenario": "Students find the signup form confusing.", "question": "What should the team do first?"}
        source = Source(document_id="scrum", chunk_id="backlog", title="Scrum guide",
                        text="The Product Backlog is an ordered list of work for the product. "
                             "For example, the campus registration team may prioritize fixing signup.", score=1)
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("openai.AsyncOpenAI", return_value=client):
            first = asyncio.run(rag.generate_answer(
                "What is a backlog item?", [], [source], assignment_scope=True, active_learning_step=step,
            ))
            second = asyncio.run(rag.generate_answer(
                "Yes, that helps.", [ChatMessage(role="assistant", content=first)], [source],
                classification=replace(CLASSIFICATION, conversation_action="verify_understanding"),
                assignment_scope=True, active_learning_step=step,
            ))
        self.assertIn("Does that example clarify", first)
        self.assertIn("where would you place", second)
        self.assertEqual(create.await_count, 3)
        self.assertIn("ask one short, specific confirmation question", create.call_args_list[0].kwargs["messages"][1]["content"])
        self.assertIn("Ground explanations and new questions in the retrieved passages", create.call_args_list[0].kwargs["messages"][1]["content"])
        self.assertIn("This is not evidence of mastery", create.call_args_list[2].kwargs["messages"][-1]["content"])

    def test_assignment_tutor_uses_brief_conversational_style_without_losing_explanation_option(self):
        model_reply = json.dumps({"guidance_text": "That makes sense.", "next_question": "What would you tell the team about the slowdown?"})
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=model_reply))])
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch("app.rag.generation_client_config", return_value=(
            "openai", "test-key", "https://api.openai.com/v1", "test-model"
        )), patch("openai.AsyncOpenAI", return_value=client):
            answer = asyncio.run(rag.generate_answer(
                "We should tell the team about the slowdown.", [], [SOURCE],
                assignment_scope=True,
                active_learning_step={"title": "Apply Scrum values", "scenario": "The location filter is slow."},
            ))
        instruction = create.call_args.kwargs["messages"][1]["content"]
        self.assertIn("two or three short sentences", instruction)
        self.assertIn("answer that exact request in plain language first", instruction)
        self.assertIn("one meaningful sentence or clause in the tutor explanation", instruction)
        self.assertIn("never embed its answer", instruction)
        self.assertEqual(create.call_args.kwargs["response_format"]["json_schema"]["name"], "socratic_turn")
        self.assertEqual(answer.replace("**", ""), "That makes sense.\n\nWhat would you tell the team about the slowdown?")

    def test_assignment_tutor_allows_question_without_guidance_text(self):
        model_reply = json.dumps({"guidance_text": "", "next_question": "What would you try first?"})
        complete = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=model_reply))],
        ))
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer(
                "Let's start.", [], [SOURCE], assignment_scope=True,
            ))
        schema = complete.call_args.args[2]["response_format"]["json_schema"]["schema"]
        self.assertEqual(schema["properties"]["guidance_text"], {"type": "string"})
        self.assertEqual(answer.replace("**", ""), "What would you try first?")

    def test_requested_different_analogy_overrides_current_example(self):
        model_reply = json.dumps({"guidance_text": "Think of a bakery choosing what to bake next.", "next_question": ""})
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=model_reply))])
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch("app.rag.generation_client_config", return_value=(
            "openai", "test-key", "https://api.openai.com/v1", "test-model"
        )), patch("openai.AsyncOpenAI", return_value=client):
            asyncio.run(rag.generate_answer(
                "Please give me a different, simple hypothetical example", [], [SOURCE],
                assignment_scope=True,
                active_learning_step={"title": "Scrum artifacts", "scenario": "The campus team plans registration."},
            ))
        instruction = create.call_args.kwargs["messages"][1]["content"]
        self.assertIn("overrides the usual preference to stay with the current example", instruction)
        self.assertIn("different everyday setting", instruction)

    def test_repeated_confusion_can_use_hypothetical_after_grounded_help(self):
        model_reply = json.dumps({
            "guidance_text": "Hypothetically, suppose a bakery changes today's plan when an oven breaks. A Sprint Backlog is also a plan the team can adjust.",
            "next_question": "What would your Scrum team update if its planned work changed?",
        })
        complete = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=model_reply))],
        ))
        history = [
            ChatMessage(role="assistant", content="What belongs in the Sprint Backlog?"),
            ChatMessage(role="user", content="I don't know."),
            ChatMessage(role="assistant", content="It includes the Sprint Goal, selected items, and a plan."),
        ]
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer(
                "I still don't get it.", history, [SOURCE],
                replace(CLASSIFICATION, conversation_action="give_support"),
                assignment_scope=True,
                active_learning_step={"title": "Sprint Backlog", "question": "What belongs in it?"},
            ))
        messages = complete.call_args.args[2]["messages"]
        self.assertIn("I don't know.", str(messages))
        self.assertIn("recent exchange shows they remain stuck", messages[1]["content"])
        self.assertIn("clearly hypothetical", messages[1]["content"])
        self.assertIn("bakery", answer)

    def test_assignment_support_reply_keeps_subtopic_without_rewriting(self):
        first = json.dumps({
            "guidance_text": "Scrum’s empirical pillars are transparency, inspection, and adaptation. " * 7 + "",
            "next_question": "How could the team adapt after finding a problem?",
        })
        complete = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=first))],
        ))
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer(
                "I don’t know what Scrum’s empirical pillars are.",
                [ChatMessage(role="assistant", content="Who orders the Product Backlog?")],
                [SOURCE], replace(CLASSIFICATION, conversation_action="give_support"),
                assignment_scope=True,
                learning_detour={"question": "Who orders the Product Backlog?"},
            ))
        self.assertIn("transparency, inspection, and adaptation", answer)
        self.assertIn("How could the team adapt", answer)
        self.assertEqual(complete.await_count, 1)

    def test_assignment_support_keeps_one_model_written_application_question(self):
        reply = json.dumps({
            "guidance_text": "The Product Owner orders the backlog according to value.",
            "next_question": "What student need would help them choose between search and event details?",
        })
        complete = AsyncMock(return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=reply))],
        ))
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("app.rag.chat_completion", complete):
            answer = asyncio.run(rag.generate_answer(
                "Please explain this more simply.",
                [ChatMessage(role="assistant", content="Who orders the Product Backlog?")],
                [SOURCE], replace(CLASSIFICATION, conversation_action="give_support"),
                assignment_scope=True,
                active_learning_step={"title": "Scrum roles", "question": "Who orders the Product Backlog?"},
            ))
        self.assertIn("What student need would help them choose", answer)
        self.assertEqual(complete.await_count, 1)

    def test_support_rephrased_who_question_is_repaired(self):
        history = [ChatMessage(role="assistant", content="Who orders the Product Backlog?")]
        self.assertTrue(rag.repeats_identity_question("In a kitchen, who chooses what to cook first?", history))
        self.assertFalse(rag.repeats_identity_question("What would guide the order of the work?", history))

    def test_contextual_wording_request_keeps_previous_tutor_question_in_prompt(self):
        previous = (
            "Alex explains his payment bug fix to Sam without changing his original approach. "
            "How can he make the logic clear?"
        )
        history = [ChatMessage(role="assistant", content=previous)]
        model_reply = "His original approach means Alex's existing method for fixing the payment bug."
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"guidance_text": model_reply, "next_question": ""})))])
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("openai.AsyncOpenAI", return_value=client):
            answer = asyncio.run(rag.generate_answer(
                'what is the "his original approach meaning" in the context', history, [], assignment_scope=True,
            ))
        messages = create.call_args.kwargs["messages"]
        self.assertIn({"role": "assistant", "content": previous}, messages)
        self.assertIn("Resolve references from the conversation", messages[0]["content"])
        self.assertIn("documented spelling", messages[0]["content"])
        self.assertIn("Do not redirect a terminology question", messages[0]["content"])
        self.assertEqual(answer.replace("**", ""), model_reply)

    def test_verified_term_resolution_is_included_in_generation_prompt(self):
        history = [
            ChatMessage(role="assistant", content="Ask the reviewer to PTAL after the update."),
            ChatMessage(role="assistant", content="Would you use PATL here?"),
        ]
        response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content=json.dumps({"guidance_text": "I think you mean PTAL: please take another look.", "next_question": ""})
        ))])
        create = AsyncMock(return_value=response)
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        with patch("app.rag.generation_client_config", return_value=(
            "Ollama", "ollama", "http://127.0.0.1:11434/v1", "test-model"
        )), patch("openai.AsyncOpenAI", return_value=client):
            answer = asyncio.run(rag.generate_answer(
                "I don't know what the PATL is", history, [SOURCE],
                term_resolution=("PATL", "PTAL"), assignment_scope=True,
            ))
        messages = create.call_args.kwargs["messages"]
        self.assertIn("learner wrote 'PATL'", messages[1]["content"])
        self.assertIn("published material uses 'PTAL'", messages[1]["content"])
        self.assertEqual(answer.replace("**", ""), "I think you mean PTAL: please take another look.")
