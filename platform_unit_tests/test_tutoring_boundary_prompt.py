import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import rag
from app.answer_evaluation import QualitativeFeedback
from app.classifier import _classification_from_action
from app.schemas import ChatMessage, Source
from app.tutoring_guardrails import TUTORING_BOUNDARY_INSTRUCTION


SOURCE = Source(document_id="guide", chunk_id="page", score=1, title="Review notes",
                text='A reviewer can flag an untested branch.\nThe example uses the term "coverage".')
QUESTION = "What would you check when reviewing the change?"
ANSWER = "I would read the change."


def response(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


@pytest.fixture
def mock_clients(monkeypatch):
    def config():
        return "OpenAI", "test", "http://localhost", "test-model"

    tutor = AsyncMock()
    summary = AsyncMock()
    monkeypatch.setattr(rag, "generation_client_config", config)
    monkeypatch.setattr(rag, "completion_client_config", config)
    monkeypatch.setattr(rag, "chat_completion", tutor)
    monkeypatch.setattr(rag, "completion_chat_completion", summary)
    return tutor, summary


def test_assignment_draft_and_both_repairs_preserve_boundary_and_evidence_roles(mock_clients):
    tutor, _ = mock_clients
    final_question = "Which untested branch would you look at first?"
    tutor.side_effect = [
        response(json.dumps({"guidance_text": "You would read the change.", "next_question": question}))
        for question in ("", "Does this help?", final_question)
    ]
    feedback = QualitativeFeedback(concept="code review", supported_concepts=("inspection",),
                                   missing_concepts=("untested branches",), critical_misconception=False,
                                   misconception=None, feedback="Consider how you would check test coverage.")
    answer = asyncio.run(rag.generate_answer(
        ANSWER, [ChatMessage(role="assistant", content=QUESTION)], [SOURCE],
        classification=_classification_from_action(conversation_action="evaluate_answer"),
        evaluation=feedback, assignment_scope=True,
        active_learning_step={"title": "Review", "goal": "Check coverage", "question": QUESTION},
    ))

    assert final_question in answer.replace("**", "")
    assert tutor.await_count == 3
    for call in tutor.await_args_list:
        messages = call.args[2]["messages"]
        instructions = [item["content"] for item in messages if item["role"] == "system"]
        assert any(TUTORING_BOUNDARY_INSTRUCTION in text for text in instructions)
        assert all(SOURCE.text not in text for text in instructions)
        evidence = next(item for item in messages if item["content"].startswith("Reference passages"))
        assert evidence["role"] == "user"
        assert json.loads(evidence["content"].split("\n", 1)[1]) == [
            {"title": SOURCE.title, "text": SOURCE.text}
        ]
        assert messages.index(evidence) < messages.index({"role": "user", "content": ANSWER})


def test_standalone_generation_is_retired_before_any_model_call(mock_clients):
    tutor, _ = mock_clients
    with pytest.raises(ValueError, match="objective-guided assignments only"):
        asyncio.run(rag.generate_answer("What is review?", [], [SOURCE]))
    tutor.assert_not_awaited()


def test_closing_and_completion_prompts_always_use_the_assignment_boundary(mock_clients):
    tutor, summary = mock_clients
    tutor.return_value = response("We can stop here.")
    asyncio.run(rag.generate_conversation_transition(
        "Thanks, bye.", [], _classification_from_action(conversation_action="complete"),
    ))
    transition = tutor.await_args.args[2]["messages"][0]["content"]
    assert TUTORING_BOUNDARY_INSTRUCTION in transition

    summary.return_value = response(json.dumps({
        "final_comment": "You described inspection.", "scenario_wrap_up": "The reviewer inspects the change.",
        "opening_answer": "Review can reveal missing tests.",
    }))
    result = asyncio.run(rag.generate_completion_summary(
        QUESTION, ANSWER, [], [SOURCE], None, "I learned how review helps.",
        step_conversations=[{"step_index": 0, "title": "Review", "goal": "Explain review", "messages": [{"role": "user", "content": ANSWER}]}],
    ))
    assert result.opening_answer == "Review can reveal missing tests."
    instruction = summary.await_args.args[2]["messages"][0]["content"]
    assert "has not attempted an assessed problem" in instruction
    assert TUTORING_BOUNDARY_INSTRUCTION in instruction
    assert "Do not complete unattempted parts" in instruction


def test_completion_without_task_conversations_is_rejected_before_the_model(mock_clients):
    _, summary = mock_clients
    with pytest.raises(ValueError, match="objective-guided task conversations"):
        asyncio.run(rag.generate_completion_summary(QUESTION, ANSWER, [], [SOURCE], None, "I learned.", step_conversations=[]))
    summary.assert_not_awaited()
