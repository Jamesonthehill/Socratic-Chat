"""A student can explore a term and return to the tutor question they paused."""

import asyncio
from contextlib import contextmanager
from uuid import uuid4

from app.classifier import _classification_from_action
from app.schemas import Source
from app import socratic_pipeline as pipeline
from platform_app import routes


def test_definition_question_saves_the_current_tutor_question(monkeypatch):
    source = Source(document_id="pdf", chunk_id="pdf:1", title="Python notes",
                    text="A dictionary key identifies a value.", score=1.0)
    step = {"title": "Read the data", "goal": "Use dictionary values",
            "scenario": "A program reads a sandwich order.",
            "question": "How would you read the selected size?",
            "objectives": ["Explain how a dictionary key identifies the requested value."]}
    assignment = {"id": uuid4(), "tool": "socratic", "title": "Python",
                  "snapshot": {"config": {"learning_steps": [step]}, "chunks": []}}
    attempt = {"id": uuid4(), "messages": [{"role": "assistant", "content": step["question"],
                                               "next_thinking_step": step["question"]}],
               "engine_state": {"socratic": {"phase": "teaching", "learning_topic": "Read the data",
                                              "learning_step_index": 0,
                                              "next_thinking_step": step["question"]}}}
    calls = []

    async def classify(*_args, **_kwargs):
        return _classification_from_action(assistance_boundary="allowed_help", conversation_action="continue",
                                                 concepts=("dictionary key",), subtopic_request=True)

    async def no_term(*_args, **_kwargs):
        return None

    async def answer(*_args, **kwargs):
        calls.append(kwargs)
        return "A key names a value. In the order dictionary, 'size' is a key.\n\nWhich key would read the size?"

    monkeypatch.setattr(pipeline, "classify_message", classify)
    monkeypatch.setattr(pipeline, "resolve_term", no_term)
    monkeypatch.setattr(pipeline, "_retrieve_assignment_sources", lambda *_args: [source])
    monkeypatch.setattr(pipeline.rag, "generate_answer", answer)

    result = asyncio.run(pipeline.run_turn(assignment, attempt, "What is a dictionary key?"))
    detour = result["socratic"]["learning_detour"]
    assert detour["question"] == step["question"]
    assert detour["step_index"] == 0
    assert calls[0]["learning_detour"] == detour
    assert result["socratic"]["next_thinking_step"] == "Which key would read the size?"


def test_return_action_restores_question_without_a_model_call(monkeypatch):
    assignment_id = uuid4()
    original = "How would you read the selected size?"
    attempt = {"status": "active", "messages": [], "engine_state": {"socratic": {
        "phase": "teaching", "learning_step_index": 0,
        "learning_topic": "dictionary key", "next_thinking_step": "Which key would read the size?",
        "learning_detour": {"question": original, "learning_topic": "Read the data",
                            "step_index": 0, "stable_concept": "dictionary", "active_concept": "dictionary"},
    }}}

    @contextmanager
    def locked_attempt(*_args):
        yield object(), attempt

    monkeypatch.setattr(routes.store, "locked_attempt", locked_attempt)
    monkeypatch.setattr(routes.store, "save_attempt", lambda *_args: None)
    monkeypatch.setattr(routes, "get_assignment", lambda *_args: {"tool": "socratic", "snapshot": {"config": {"learning_steps": [{"title": "Read the data", "goal": "Use dictionary values", "objectives": ["Explain how a dictionary key identifies a value."]}]}}})
    monkeypatch.setattr(routes, "public_attempt", lambda value: value)

    result = routes.resume_socratic_question(assignment_id, account={"user_id": uuid4()})
    state = result["engine_state"]["socratic"]
    assert "learning_detour" not in state
    assert state["learning_topic"] == "Read the data"
    assert state["next_thinking_step"] == original
    assert result["messages"][-1]["next_thinking_step"] == original


def test_detour_and_back_keep_the_source_context_used_by_a_fallback_opening(monkeypatch):
    from unittest.mock import AsyncMock

    passage = "The program reads a size value from an order dictionary before calculating its price."
    step = {
        "title": "Read order data", "goal": "Use a dictionary key to read the requested value.",
        "scenario": "", "evidence_quote": passage,
        "question": "How would you read the selected size?",
        "objectives": ["Explain which key identifies the selected size."],
    }
    assignment = {
        "id": uuid4(), "tool": "socratic", "title": "Dictionary access",
        "snapshot": {"config": {"learning_steps": [step]}, "chunks": []},
    }
    opening = pipeline.start(assignment)
    assert passage in opening["messages"][0]["content"]
    attempt = {
        "id": uuid4(), "status": "in_progress", "messages": opening["messages"],
        "engine_state": {"socratic": opening["socratic"]},
    }
    classify = AsyncMock(return_value=_classification_from_action(
        conversation_action="give_support", assistance_boundary="allowed_help",
        concepts=("dictionary key",), subtopic_request=True,
    ))
    guide = AsyncMock(return_value="A dictionary key identifies the value to read.")
    source = Source(document_id="notes", chunk_id="notes:1", title="Python notes", text=passage, score=1)
    monkeypatch.setattr(pipeline, "classify_message", classify)
    monkeypatch.setattr(pipeline, "resolve_term", AsyncMock(return_value=None))
    monkeypatch.setattr(pipeline, "_retrieve_assignment_sources", lambda *_args: [source])
    monkeypatch.setattr(pipeline.rag, "generate_answer", guide)
    side_question = "What is a dictionary key?"
    detour = asyncio.run(pipeline.run_turn(assignment, attempt, side_question))
    assert passage in detour["socratic"]["learning_detour"]["scenario"]
    assert step["question"] not in detour["socratic"]["learning_detour"]["scenario"]
    routes.apply_state(attempt, detour, side_question)

    @contextmanager
    def locked_attempt(*_args):
        yield object(), attempt

    monkeypatch.setattr(routes.store, "locked_attempt", locked_attempt)
    monkeypatch.setattr(routes.store, "save_attempt", lambda *_args: None)
    monkeypatch.setattr(routes, "get_assignment", lambda *_args: assignment)
    monkeypatch.setattr(routes, "public_attempt", lambda saved: saved)
    restored = routes.resume_socratic_question(assignment["id"], {"user_id": uuid4()})
    assert passage in restored["messages"][-1]["content"]
    assert restored["engine_state"]["socratic"]["next_thinking_step"] == step["question"]
    assert "learning_detour" not in restored["engine_state"]["socratic"]
    classify.assert_awaited_once()
    guide.assert_awaited_once()
