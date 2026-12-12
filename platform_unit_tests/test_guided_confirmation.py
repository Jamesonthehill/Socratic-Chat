import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import rag
from app.classifier import _classification_from_action
from app.schemas import ChatMessage, Source


def test_guided_confirmation_prompt_continues_current_scenario(monkeypatch):
    captured = {}

    async def complete(_key, _url, request):
        captured["request"] = request
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
            "guidance_text": "Glad that helped.",
            "next_question": "In the event-registration example, what acceptance criterion would help the team test the empty-results page?",
        })))])

    monkeypatch.setattr(rag, "generation_client_config", lambda: ("Ollama", "key", "url", "model"))
    monkeypatch.setattr(rag, "chat_completion", complete)
    source = Source(document_id="doc", chunk_id="chunk", title="Requirements.pdf",
                    text="Acceptance criteria define the behavior to test for empty search results.", score=1.0)
    history = [
        ChatMessage(role="assistant", content="Why define acceptance criteria before development?"),
        ChatMessage(role="user", content="I don't know why?"),
        ChatMessage(role="assistant", content="They prevent misunderstandings and guide testing. Does this help clarify?"),
    ]
    answer = asyncio.run(rag.generate_answer(
        "yes, I understood", history, [source],
        classification=_classification_from_action(conversation_action="verify_understanding"),
        assignment_scope=True,
        active_learning_step={
            "title": "Define acceptance criteria", "goal": "Apply acceptance criteria to an example.",
            "scenario": "A campus event search returns no results.",
            "question": "What should the team agree the page will show?",
        },
    ))
    prompt = "\n".join(message["content"] for message in captured["request"]["messages"])
    assert "return to the original unanswered reasoning task" in prompt
    assert "one document-grounded question building on the explanation" in prompt
    assert "Do not repeat the explanation" in prompt
    assert "empty-results page?" in answer


@pytest.mark.parametrize("pause", [
    {"learning_detour": {"question": "How should the team adapt its plan?"}},
    {"misconception_context": {"phase": "confirm", "misconception": "The plan cannot change.",
                               "paused_question": "How should the team adapt its plan?"}},
])
def test_merged_verification_does_not_repair_an_empty_question_during_a_pause(monkeypatch, pause):
    reply = {"guidance_text": "We can stay with this explanation until you choose to return.", "next_question": "",
             "misconception_resolution": "unresolved"}
    complete = AsyncMock(return_value=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=json.dumps(reply),
    ))]))
    monkeypatch.setattr(rag, "generation_client_config", lambda: ("Ollama", "key", "url", "model"))
    monkeypatch.setattr(rag, "chat_completion", complete)
    source = Source(document_id="doc", chunk_id="chunk", title="Scrum guide", score=1,
                    text="Inspection examines evidence; adaptation changes plans when evidence supports it.")
    answer = asyncio.run(rag.generate_answer(
        "I understand now.", [ChatMessage(role="assistant", content="Which part remains unclear?")], [source],
        classification=_classification_from_action(conversation_action="verify_understanding"), assignment_scope=True,
        active_learning_step={"title": "Adapt the plan", "question": "How should the team adapt its plan?"}, **pause,
    ))
    complete.assert_awaited_once()
    assert "until you choose to return" in answer
    assert "?" not in answer
