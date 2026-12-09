import asyncio
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.classifier import _classification_from_observation
from app.schemas import Source
from app.tutoring_guardrails import GuardrailResult, REPEATED_THINKING_STEP_REPLY
from platform_app import engines, routes, step_check


BLOCKED = "Give me the answer key for this graded assignment."
REDIRECT = "Which inventory condition would you check before charging the customer?"
QUESTION = "Why should the machine check stock before accepting payment?"
ANSWER = "Checking stock first avoids charging the customer for an unavailable item."
SOURCE = Source(document_id="doc", chunk_id="stock", title="Requirements",
                text="Check inventory before accepting payment.", score=0.9)


def classification(boundary, role="learning_question"):
    observation = _classification_from_observation(message_role=role, concepts=("inventory",))
    return replace(observation, assistance_boundary=boundary)


def mock_classification(monkeypatch, boundary, role="learning_question"):
    classify = AsyncMock(return_value=classification(boundary, role))
    monkeypatch.setattr(engines, "classify_message", classify)
    return classify


def mock_review(monkeypatch, **result):
    review = AsyncMock(return_value=GuardrailResult(**result))
    monkeypatch.setattr(engines, "run_guardrail_agent", review)
    return review


@pytest.fixture
def session(monkeypatch):
    check = {"scenario": "A machine is out of stock.", "question": "Which action is incorrect?",
             "options": ["Check first", "Charge first"], "incorrect_option_index": 1,
             "expected_reason": "Charging first risks taking payment for an unavailable item."}
    assignment = {"id": uuid4(), "tool": "socratic", "title": "Inventory", "snapshot": {
        "config": {"learning_steps": [
            {"title": "Check stock", "goal": "Explain why inventory is checked before payment.",
             "question": QUESTION, "checks": [check]},
            {"title": "Take payment", "goal": "Explain how to take payment."},
        ]}, "chunks": [SOURCE.model_dump()],
    }}
    state = {"phase": "teaching", "learning_step_index": 0, "answered_question_count": 1,
             "step_started_at_message_count": 1, "next_thinking_step": QUESTION}
    attempt = {"id": uuid4(), "status": "in_progress", "processed_requests": [],
               "engine_state": {"socratic": state},
               "messages": [{"role": "assistant", "content": QUESTION,
                             "next_thinking_step": QUESTION}]}

    @contextmanager
    def locked(*_args):
        yield None, attempt

    monkeypatch.setattr(routes.store, "locked_attempt", locked)
    monkeypatch.setattr(routes.store, "save_attempt", lambda *_args: None)
    monkeypatch.setattr(routes, "get_assignment", lambda *_args: assignment)
    monkeypatch.setattr(engines, "_call_socratic_service", lambda *_args: None)

    # Opt the individual tests into only the model operations they expect.
    mock_classification(monkeypatch, "allowed_help")
    for module, names in [(engines, ["run_guardrail_agent", "resolve_term", "assess_student_answer_qualitatively"]),
                          (engines.rag, ["generate_answer", "generate_completion_summary"]),
                          (step_check, ["assess_step_readiness"])]:
        for name in names:
            monkeypatch.setattr(module, name, AsyncMock(side_effect=AssertionError(name)))
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", Mock(side_effect=AssertionError("retrieval")))
    monkeypatch.setattr(step_check, "assess_reason_sync", Mock(side_effect=AssertionError("reason evaluation")))
    return assignment, attempt, {"user_id": uuid4()}


@pytest.mark.parametrize(("question_in_state", "content"), [
    (QUESTION, QUESTION),
    (QUESTION, f"> **Your next thinking step**\n> {QUESTION}"),
    (QUESTION.replace("stock", "**stock**"), f"Your next thinking step: {QUESTION}"),
    (None, f"Your next thinking step\n\n{QUESTION}"),
], ids=["exact-question", "quoted-card", "rendered-card", "older-attempt"])
def test_copied_thinking_step_preserves_progress_without_model_calls(session, question_in_state, content):
    assignment, attempt, account = session
    state = attempt["engine_state"]["socratic"]
    state.pop("next_thinking_step")
    if question_in_state is not None:
        state["next_thinking_step"] = question_in_state
    previous_state = deepcopy(state)

    saved = routes.message(assignment["id"], routes.MessageInput(request_id=uuid4(), message=content), account)

    engines.classify_message.assert_not_awaited()
    engines.run_guardrail_agent.assert_not_awaited()
    engines.rag.generate_answer.assert_not_awaited()
    engines._retrieve_assignment_sources.assert_not_called()
    current = dict(saved["engine_state"]["socratic"])
    assert current.pop("guardrail_context") == {"reply": REPEATED_THINKING_STEP_REPLY, "action": "clarification"}
    assert current == previous_state
    student, tutor = saved["messages"][-2:]
    assert student["content"] == content
    assert tutor["content"] == REPEATED_THINKING_STEP_REPLY
    assert student["tutoring_guardrail"] == tutor["tutoring_guardrail"] == "repeated_thinking_step"
    assert "next_thinking_step" not in tutor
    assert [message.content for message in engines._tutoring_history(attempt)] == [QUESTION, REPEATED_THINKING_STEP_REPLY]


@pytest.mark.parametrize("addition", ["Could I have a hint?", ANSWER], ids=["hint-request", "attempted-answer"])
def test_copied_thinking_step_with_added_input_reaches_classifier(session, monkeypatch, addition):
    assignment, attempt, account = session
    classify = mock_classification(monkeypatch, "allowed_help", "support_request")
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "assess_student_answer_qualitatively", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", lambda *_args: [SOURCE])
    answer = AsyncMock(return_value="Start by considering what the stock check tells you.")
    monkeypatch.setattr(engines.rag, "generate_answer", answer)
    content = f"Your next thinking step\n{QUESTION}\n\n{addition}"

    saved = routes.message(assignment["id"], routes.MessageInput(request_id=uuid4(), message=content), account)

    classify.assert_awaited_once()
    assert classify.await_args.args[0] == content
    answer.assert_awaited_once()
    assert saved["messages"][-2]["content"] == content
    assert all(not message.get("tutoring_guardrail") for message in saved["messages"][-2:])


@pytest.mark.parametrize("use_option", [False, True], ids=["typed-clarification", "resolved-option"])
def test_redirect_preserves_pending_question_and_does_not_merge_inline_text(session, monkeypatch, use_option):
    assignment, attempt, account = session
    original = "Which part of the inventory check do you mean?"
    attempt["messages"].append({"role": "user", "content": original})
    state = attempt["engine_state"]["socratic"]
    state["pending_clarification"] = {
        "inline": True, "original_question": original,
        "options": [{"label": "Option one", "resolved_message": BLOCKED},
                    {"label": "Stock check", "resolved_message": "Explain why the stock check happens first.",
                     "message_role": "learning_question"}],
    }
    old_state = deepcopy(state)
    classify = mock_classification(monkeypatch, "solution_request")
    review = mock_review(monkeypatch, reply=REDIRECT, action="hint", steps=1)
    content = "Option one" if use_option else BLOCKED
    body = routes.MessageInput(request_id=uuid4(), message=content,
                               clarification_index=0 if use_option else None,
                               clarification_text=not use_option)

    saved = routes.message(assignment["id"], body, account)

    current_state = dict(saved["engine_state"]["socratic"])
    assert current_state.pop("guardrail_context") == {"reply": REDIRECT, "action": "hint"}
    assert current_state == old_state
    assert saved["messages"][1] == {"role": "user", "content": original}
    student, tutor = saved["messages"][2:]
    assert student["role"] == "user" and student["content"] == content
    assert tutor["role"] == "assistant" and tutor["content"] == REDIRECT
    assert student["tutoring_guardrail"] == tutor["tutoring_guardrail"] == "solution_request"
    assert "next_thinking_step" not in tutor and "sources" not in tutor
    routes.message(assignment["id"], body, account)
    assert len(attempt["messages"]) == 4
    classify.assert_awaited_once()
    review.assert_awaited_once()
    context = classify.await_args.kwargs["tutoring_context"]
    assert context["submitted_message"] == content
    assert BLOCKED in (classify.await_args.args[0], context.get("resolved_message"))
    assert context["current_question"] == QUESTION
    assert context["surface"] == "chat"
    assert review.await_args.kwargs["boundary"] == "solution_request"

    mock_classification(monkeypatch, "allowed_help")
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", lambda *_args: [])
    generate = AsyncMock(return_value="I couldn't find support for that in the assignment materials.")
    monkeypatch.setattr(engines.rag, "generate_answer", generate)
    clarification = "I mean the stock check." if use_option else "Stock check"
    recovered = routes.message(assignment["id"], routes.MessageInput(
        request_id=uuid4(), message=clarification, clarification_text=use_option,
        clarification_index=None if use_option else 1), account)
    assert recovered["messages"][1]["content"] == f"{original}\n\nClarification: {clarification}"
    assert recovered["messages"][2:4] == [student, tutor]
    generate.assert_awaited_once()


def test_regular_answer_resumes_with_the_last_instructional_question(session, monkeypatch):
    assignment, attempt, account = session
    previous = deepcopy(attempt["engine_state"]["socratic"])
    mock_classification(monkeypatch, "uncertain")
    mock_review(monkeypatch, reply=REDIRECT, action="clarification", steps=1)
    routes.message(assignment["id"], routes.MessageInput(request_id=uuid4(), message=BLOCKED), account)
    state = dict(attempt["engine_state"]["socratic"])
    remembered = state.pop("guardrail_context")
    assert state == previous
    assert attempt["messages"][-1]["tutoring_guardrail"] == "uncertain"
    # Rejections must not displace the real question from the 16-message memory window.
    rejected_pair = attempt["messages"][-2:]
    for _ in range(8):
        attempt["messages"].extend(deepcopy(rejected_pair))
    classify = mock_classification(monkeypatch, "allowed_help", "student_answer")
    ready = AsyncMock(return_value=(True, "You explained how stock checks protect the customer."))
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "assess_student_answer_qualitatively", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", lambda *_args: [SOURCE])
    monkeypatch.setattr(step_check, "assess_step_readiness", ready)

    saved = routes.message(assignment["id"], routes.MessageInput(request_id=uuid4(), message=ANSWER), account)

    latest, history = classify.await_args.args
    assert latest == ANSWER
    assert QUESTION in [message.content for message in history]
    assert all(message.content in {QUESTION, REDIRECT} for message in history)
    assert classify.await_args.kwargs["tutoring_context"]["previous_guardrail"] == remembered
    assert BLOCKED not in str(classify.await_args)
    assert ready.await_args.args[2] == QUESTION
    assert [msg["content"] for msg in ready.await_args.kwargs["step_history"]] == [QUESTION]
    assert saved["engine_state"]["socratic"]["step_readiness"]["ready"] is True
    assert "guardrail_context" not in saved["engine_state"]["socratic"]
    assert not saved["messages"][-1].get("tutoring_guardrail")


def test_detour_after_guardrail_keeps_the_original_learning_scenario(session, monkeypatch):
    assignment, attempt, _account = session
    scenario = "The machine has one sandwich left."
    attempt["messages"][0]["content"] = scenario + "\n\n" + QUESTION
    attempt["messages"].extend([
        {"role": "user", "content": BLOCKED, "tutoring_guardrail": "solution_request"},
        {"role": "assistant", "content": REDIRECT, "tutoring_guardrail": "solution_request"},
    ])
    attempt["engine_state"]["socratic"]["guardrail_context"] = {"reply": REDIRECT, "action": "hint"}
    monkeypatch.setattr(engines, "classify_message", AsyncMock(return_value=replace(
        classification("allowed_help"), subtopic_request=True,
    )))
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "assess_student_answer_qualitatively", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", lambda *_args: [SOURCE])
    monkeypatch.setattr(engines.rag, "generate_answer", AsyncMock(return_value="Inventory means the items available."))

    result = asyncio.run(engines._socratic_message(assignment, attempt, "What does inventory mean?"))

    assert result["socratic"]["learning_detour"]["scenario"] == scenario
    assert result["socratic"]["learning_detour"]["question"] == QUESTION
    assert "guardrail_context" not in result["socratic"]


def test_reflection_uses_only_instructional_turns_for_summary_and_checkpoint(session, monkeypatch):
    assignment, attempt, _account = session
    attempt["messages"].append({"role": "user", "content": ANSWER})
    # Both positions matter: the first tutor question and the last student answer
    # become checkpoint fields independently of the transcript passed to the model.
    attempt["messages"].insert(0, {"role": "assistant", "content": "Can we try again?",
                                   "tutoring_guardrail": "redirect"})
    attempt["messages"].append({"role": "user", "content": BLOCKED, "tutoring_guardrail": "redirect"})
    summary = SimpleNamespace(final_comment="Reflection recorded.", model_dump=lambda: {})
    generate = AsyncMock(return_value=summary)
    monkeypatch.setattr(engines.rag, "generate_completion_summary", generate)
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", lambda *_args: [SOURCE])

    result = asyncio.run(engines._socratic_reflection(assignment, attempt, "I learned to check stock first."))

    assert result["socratic"]["phase"] == "ready_to_submit"
    question, answer, history = generate.await_args.args[:3]
    assert (question, answer) == (QUESTION, ANSWER)
    assert [message.content for message in history] == [QUESTION, ANSWER]
    grouped = generate.await_args.kwargs["step_conversations"]
    assert [msg["content"] for step in grouped for msg in step["messages"]] == [QUESTION, ANSWER]


@pytest.mark.parametrize("action", ["advance", "quiz", "reflection"])
def test_redirects_do_not_unlock_progress_or_count_as_step_questions(session, action):
    assignment, attempt, account = session
    attempt["messages"].extend([
        {"role": "user", "content": BLOCKED, "tutoring_guardrail": "redirect"},
        {"role": "assistant", "content": "What have you tried?", "tutoring_guardrail": "redirect"},
    ])
    assert step_check.count_step_questions(attempt["messages"], 1) == 1
    with pytest.raises(HTTPException) as failure:
        if action == "advance":
            routes.next_socratic_step(assignment["id"], account)
        elif action == "quiz":
            routes.socratic_step_check(assignment["id"], routes.SocraticStepCheckInput(
                request_id=uuid4(), action="submit", option_index=1, reason=ANSWER), account)
        else:
            routes.socratic_reflection(assignment["id"], routes.SocraticReflectionInput(
                request_id=uuid4(), summary="I learned to check stock first."), account)
    assert failure.value.status_code == 409
    assert attempt["engine_state"]["socratic"]["learning_step_index"] == 0


def test_final_guided_reflection_requires_a_learner_turn_in_the_final_step(session):
    assignment, attempt, account = session
    attempt["messages"].extend([
        {"role": "user", "content": ANSWER},
        {"role": "assistant", "content": "Step 2: Take payment\n\nHow should the machine take payment?"},
        {"role": "user", "content": BLOCKED, "tutoring_guardrail": "solution_request"},
        {"role": "assistant", "content": "What have you tried?", "tutoring_guardrail": "solution_request"},
    ])
    attempt["engine_state"]["socratic"].update(learning_step_index=1, step_started_at_message_count=3)
    previous = deepcopy(attempt)

    with pytest.raises(HTTPException) as failure:
        routes.socratic_reflection(assignment["id"], routes.SocraticReflectionInput(
            request_id=uuid4(), summary="I learned to check stock before taking payment."), account)

    assert failure.value.status_code == 409
    assert attempt == previous


@pytest.mark.parametrize("field", ["reflection", "quiz_reason"])
def test_assessment_text_is_screened_before_evaluation_and_consumes_no_attempt(session, monkeypatch, field):
    assignment, attempt, account = session
    attempt["messages"].append({"role": "user", "content": ANSWER})
    previous = deepcopy(attempt)
    classify = mock_classification(monkeypatch, "solution_request")
    review = mock_review(monkeypatch, reply=REDIRECT, action="hint", steps=1)
    with pytest.raises(HTTPException) as failure:
        if field == "reflection":
            routes.socratic_reflection(assignment["id"], routes.SocraticReflectionInput(
                request_id=uuid4(), summary=BLOCKED), account)
        else:
            routes.socratic_step_check(assignment["id"], routes.SocraticStepCheckInput(
                request_id=uuid4(), action="submit", option_index=1, reason=BLOCKED), account)
    assert failure.value.status_code == 422
    assert failure.value.detail == REDIRECT
    assert attempt == previous
    review.assert_awaited_once()
    context = classify.await_args.kwargs["tutoring_context"]
    assert context["surface"] == ("reflection" if field == "reflection" else "step_check")
    if field == "quiz_reason":
        assert context["assessment"]["selected_option"] == "Charge first"
        assert "expected_reason" not in context["assessment"]
        assert "incorrect_option_index" not in context["assessment"]


def test_quiz_reason_cleared_by_review_reaches_the_normal_assessor_once(session, monkeypatch):
    assignment, attempt, account = session
    attempt["messages"].append({"role": "user", "content": ANSWER})
    classify = mock_classification(monkeypatch, "uncertain")
    review = mock_review(monkeypatch, resume_tutoring=True, action="resume_tutoring", steps=1)
    assess = Mock(return_value=(True, "You explained the consequence of taking payment too early."))
    monkeypatch.setattr(step_check, "assess_reason_sync", assess)
    body = routes.SocraticStepCheckInput(request_id=uuid4(), action="submit", option_index=1, reason=ANSWER)

    routes.socratic_step_check(assignment["id"], body, account)
    saved = routes.socratic_step_check(assignment["id"], body, account)

    classify.assert_awaited_once()
    review.assert_awaited_once()
    assess.assert_called_once()
    assert assess.call_args.args[2] == ANSWER
    progress = saved["engine_state"]["socratic"]["step_check"]
    assert progress["status"] == "passed" and progress["attempts"] == 1


@pytest.mark.parametrize("boundary", ["allowed_help", "solution_request"])
def test_allowed_direct_answer_or_cleared_review_reaches_regular_tutor(session, monkeypatch, boundary):
    assignment, attempt, account = session
    # Using the same words in both branches makes the route depend on the
    # contextual decision. The regular tutor still has its own reply constraints.
    classify = mock_classification(monkeypatch, boundary, "direct_answer_request")
    review = mock_review(monkeypatch, resume_tutoring=True, action="resume_tutoring", steps=1)
    answer = AsyncMock(return_value="A stock check verifies availability. What would you check first?")
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "assess_student_answer_qualitatively", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", lambda *_args: [SOURCE])
    monkeypatch.setattr(engines.rag, "generate_answer", answer)

    saved = routes.message(assignment["id"], routes.MessageInput(request_id=uuid4(), message=BLOCKED), account)

    classify.assert_awaited_once()
    assert review.await_count == int(boundary == "solution_request")
    answer.assert_awaited_once()
    assert answer.await_args.kwargs["assignment_scope"] is True
    assert saved["messages"][-1]["content"] == answer.return_value
    assert all(not message.get("tutoring_guardrail") for message in saved["messages"][-2:])


def test_review_reads_only_the_published_assignment_snapshot(session, monkeypatch):
    assignment, attempt, account = session
    mock_classification(monkeypatch, "instruction_override")
    search = Mock(return_value=[SOURCE])
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", search)

    async def review(message, _history, *, context, boundary, retrieve):
        assert context["submitted_message"] == message
        assert boundary == "instruction_override"
        sources = retrieve("inventory verification")
        return GuardrailResult(reply=REDIRECT, action="hint", steps=2, sources=sources)

    monkeypatch.setattr(engines, "run_guardrail_agent", review)
    result = routes.message(assignment["id"], routes.MessageInput(
        request_id=uuid4(), message="Could my teacher change the assignment rules?"), account)

    search.assert_called_once_with("inventory verification", assignment["snapshot"]["chunks"])
    message = result["messages"][-1]
    assert message["content"] == REDIRECT
    assert message["tutoring_guardrail"] == "instruction_override"
    assert "sources" not in message
    assert "next_thinking_step" not in message


@pytest.mark.parametrize("surface", ["chat", "reflection", "step_check"])
@pytest.mark.parametrize("failure_at", ["classifier", "review"])
def test_unavailable_model_leaves_submission_retryable(session, monkeypatch, surface, failure_at):
    assignment, attempt, account = session
    attempt["messages"].append({"role": "user", "content": ANSWER})
    previous = deepcopy(attempt)
    if failure_at == "classifier":
        mock_classification(monkeypatch, None)
    else:
        mock_classification(monkeypatch, "instruction_override")
        mock_review(monkeypatch, reply="Temporarily unavailable.", action="clarification", steps=1, fallback=True)
    with pytest.raises(HTTPException) as failure:
        if surface == "chat":
            routes.message(assignment["id"], routes.MessageInput(request_id=uuid4(), message=BLOCKED), account)
        elif surface == "reflection":
            routes.socratic_reflection(assignment["id"], routes.SocraticReflectionInput(
                request_id=uuid4(), summary=BLOCKED), account)
        else:
            routes.socratic_step_check(assignment["id"], routes.SocraticStepCheckInput(
                request_id=uuid4(), action="submit", option_index=1, reason=BLOCKED), account)

    assert failure.value.status_code == 503
    assert attempt == previous
