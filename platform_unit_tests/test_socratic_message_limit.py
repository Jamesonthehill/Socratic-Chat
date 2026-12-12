import asyncio
from contextlib import contextmanager
from copy import deepcopy
import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app import socratic_pipeline, socratic_service
from platform_app import engines, routes
from platform_app.schemas import MessageInput


@pytest.fixture
def chat(monkeypatch):
    assignment = {
        "id": uuid4(),
        "title": "Check inventory",
        "tool": "socratic",
        "snapshot": {"config": {"guidance_mode": "guided", "learning_steps": [{
            "title": "Check inventory", "goal": "Explain the inventory check before payment.",
            "objectives": ["Justify checking inventory before accepting payment."],
            "question": "What would you check first?",
        }]}, "chunks": []},
    }
    attempt = {
        "id": uuid4(),
        "status": "in_progress",
        "processed_requests": [],
        "engine_state": {"socratic": {"phase": "teaching"}},
        "messages": [{"role": "assistant", "content": "What would you check first?"}],
    }

    @contextmanager
    def locked_attempt(*_args):
        yield None, attempt

    monkeypatch.setattr(routes, "get_assignment", Mock(return_value=assignment))
    monkeypatch.setattr(routes.store, "locked_attempt", locked_attempt)
    save = Mock()
    monkeypatch.setattr(routes.store, "save_attempt", save)
    monkeypatch.setattr(engines, "_call_socratic_service", Mock(return_value=None))
    classify = AsyncMock(side_effect=HTTPException(418, "Reached the tutor classifier"))
    monkeypatch.setattr(socratic_pipeline, "_check_tutoring_boundary", classify)
    return assignment, attempt, save, classify


def test_message_at_token_limit_reaches_classifier_in_socratic_service(chat):
    assignment, attempt, _save, classify = chat
    # The words are one token each and the message exceeds the old 12,000-character transport cap.
    message = "hello" + " hello" * 2047
    body = socratic_service.MessageAction(
        assignment=assignment, attempt=attempt, content=message, request_id=str(uuid4())
    )

    with pytest.raises(HTTPException) as error:
        socratic_service.message(body)

    assert error.value.detail == "Reached the tutor classifier"
    assert classify.await_args.args[2] == message


def test_long_reply_requires_confirmation_then_reaches_classifier(chat):
    assignment, attempt, save, classify = chat
    before = deepcopy(attempt)
    body = MessageInput(message="hello" + " hello" * 2048, request_id=uuid4())
    account = {"user_id": uuid4()}

    async def receive(message):
        response = await routes.message_stream(assignment["id"], message, account)
        return [json.loads(line) async for line in response.body_iterator]

    events = asyncio.run(receive(body))

    assert events[-1]["type"] == "error"
    assert events[-1]["code"] == engines.SOCRATIC_INTENT_CONFIRMATION_CODE
    classify.assert_not_awaited()
    save.assert_not_called()
    assert attempt == before

    confirmed = body.model_copy(update={"intent_confirmed": True})
    events = asyncio.run(receive(confirmed))

    assert events[-1]["message"] == "Reached the tutor classifier"
    assert classify.await_args.args[2] == body.message
    save.assert_not_called()


def test_intent_confirmation_survives_socratic_service_transport(chat):
    assignment, attempt, _save, classify = chat
    body = socratic_service.MessageAction(
        assignment=assignment, attempt=attempt, content="hello" + " hello" * 2048,
        request_id=str(uuid4()),
    )
    with pytest.raises(HTTPException) as confirmation:
        socratic_service.message(body)
    assert confirmation.value.status_code == 428
    reply = httpx.Response(428, json={"detail": confirmation.value.detail})
    mapped = engines._socratic_service_error(reply)
    assert mapped.status_code == 428
    assert mapped.detail["code"] == engines.SOCRATIC_INTENT_CONFIRMATION_CODE
    classify.assert_not_awaited()

    with pytest.raises(HTTPException) as proceed:
        socratic_service.message(body.model_copy(update={"intent_confirmed": True}))
    assert proceed.value.detail == "Reached the tutor classifier"
    assert classify.await_args.args[2] == body.content
