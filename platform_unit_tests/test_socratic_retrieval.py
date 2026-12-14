from app.answer_evaluation import TurnEvaluation
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.classifier import _classification_from_action
from app.schemas import Source
from app import classifier, socratic_pipeline as engines


def test_compound_turn_uses_two_subqueries_before_generation(monkeypatch):
    duration = Source(document_id="guide", chunk_id="duration", title="Guide",
                      text="A Sprint lasts a month or less.", score=0.9)
    cancellation = Source(document_id="guide", chunk_id="cancel", title="Guide",
                          text="Only the Product Owner can cancel a Sprint.", score=0.9)
    chunks = [duration.model_dump(), cancellation.model_dump()]
    assignment = {"snapshot": {"config": task_config(), "chunks": chunks}}
    attempt = {"id": uuid4(), "engine_state": {}, "messages": []}
    payload = {
        "conversation_action": "continue", "assistance_boundary": "allowed_help",
        "target_concepts": ["Sprint"], "subtopic_request": False,
        "retrieval_query": "Sprint duration and cancellation",
        "retrieval_subqueries": ["Sprint duration", "cancellation authority", "Sprint time limit"],
    }
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))])
    provider = AsyncMock(return_value=response)
    monkeypatch.setattr(classifier, "_client_config", lambda: ("Test", "key", "url", "model"))
    monkeypatch.setattr(classifier, "chat_completion", provider)
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    searches = []

    def retrieve(query, snapshot, top_k):
        assert snapshot is chunks and top_k == 8
        searches.append(query)
        return [cancellation] if query == "Sprint cancellation authority" else [duration]

    monkeypatch.setattr(engines.rag, "retrieve_snapshot", retrieve)
    generate = AsyncMock(return_value="Which role is responsible for that decision?")
    monkeypatch.setattr(engines.rag, "generate_answer", generate)
    result = asyncio.run(engines.run_turn(assignment, attempt, "How long is a Sprint, and who can cancel it?"))

    provider.assert_awaited_once()
    generate.assert_awaited_once()
    assert searches == ["Sprint duration and cancellation", "Sprint duration", "Sprint cancellation authority", "Sprint"]
    assert generate.await_args.kwargs["retrieval_queries"] == tuple(searches)
    assert [source.chunk_id for source in generate.await_args.args[2]] == ["duration", "cancel"]
    assert "retrieval_subqueries" not in result["socratic"]["classification"]


def test_simple_question_searches_once_without_subqueries(monkeypatch):
    assignment = {"snapshot": {"config": task_config(), "chunks": []}}
    attempt = {"id": uuid4(), "engine_state": {}, "messages": []}
    observation = _classification_from_action(
        conversation_action="continue", concepts=("Sprint",), rewritten_query="Sprint",
    )
    monkeypatch.setattr(engines, "_check_tutoring_boundary", AsyncMock(return_value=(observation, None)))
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    retrieve = Mock(return_value=[])
    monkeypatch.setattr(engines.rag, "retrieve_snapshot", retrieve)
    generate = AsyncMock(return_value="What do you know about a Sprint?")
    monkeypatch.setattr(engines.rag, "generate_answer", generate)

    asyncio.run(engines.run_turn(assignment, attempt, "What is a Sprint?"))

    assert generate.await_args.kwargs["retrieval_queries"] == ("Sprint",)
    retrieve.assert_called_once_with("Sprint", [], top_k=8)


def test_assignment_retrieval_merges_queries_and_reranks_for_student_question(monkeypatch):
    def source(chunk_id, text):
        return Source(document_id="selected-doc", chunk_id=chunk_id,
                      title="Selected assignment", text=text, score=0.02)

    ingredients = source("ingredients", "Check bread ham and cheese before making a sandwich.")
    refund = source("refund", "Refund the customer's money when payment is insufficient.")
    menu = source("menu", "Show the customer the sandwich size menu.")
    calls = []

    def retrieve(query, _chunks, top_k):
        calls.append((query, top_k))
        return [ingredients, refund] if query.startswith("When") else [ingredients, menu]

    monkeypatch.setattr(engines.rag, "retrieve_snapshot", retrieve)
    results = engines._retrieve_assignment_sources(
        "When payment is insufficient, how does the machine refund money?",
        [{"document_id": "selected-doc"}],
        ["sandwich ingredients"],
    )

    assert [item.chunk_id for item in results] == ["refund", "ingredients", "menu"]
    assert calls == [
        ("When payment is insufficient, how does the machine refund money?", 8),
        ("sandwich ingredients", 8),
    ]


def test_primary_semantic_match_is_not_displaced_by_weak_extra_query(monkeypatch):
    primary = Source(document_id="selected-doc", chunk_id="primary", title="Selected assignment",
                     text="The machine returns excess funds after a transaction.", score=0.03)
    extra = Source(document_id="selected-doc", chunk_id="extra", title="Selected assignment",
                   text="The customer may choose a sandwich size.", score=0.03)

    def retrieve(query, _chunks, top_k):
        return [primary] if query.startswith("How") else [extra]

    monkeypatch.setattr(engines.rag, "retrieve_snapshot", retrieve)
    results = engines._retrieve_assignment_sources(
        "How does the customer get change?", [{}], ["customer sandwich"],
    )

    assert [item.chunk_id for item in results] == ["primary", "extra"]


@pytest.mark.parametrize("first_action, retry_choice, final_chunk_ids, request_count", [
    ("use_evidence", None, ["duration"], 1),
    ("search_again", "cancellation authority", ["duration", "cancellation"], 2),
    ("search_again", "sprint duration", ["duration"], 2),
    ("search_again", "other evidence", ["duration"], 2),
    ("search_again", " ", ["duration"], 1),
    ("report_insufficient_evidence", None, [], 1),
])
def test_assignment_tutor_chooses_whether_to_search_again(
    monkeypatch, first_action, retry_choice, final_chunk_ids, request_count,
):
    duration = Source(document_id="scrum", chunk_id="duration", title="Guide", score=.9,
                      text="A Sprint lasts a month or less.")
    cancellation = Source(document_id="scrum", chunk_id="cancellation", title="Guide", score=.9,
                          text="Only the Product Owner can cancel a Sprint.")
    chunks = [source.model_dump() for source in (duration, cancellation)]
    assignment = {"id": uuid4(), "snapshot": {"config": task_config(), "chunks": chunks}}
    attempt = {"id": uuid4(), "engine_state": {"socratic": {"learning_topic": "Sprint duration"}}, "messages": []}
    observation = _classification_from_action(conversation_action="continue", concepts=("Sprint duration",), rewritten_query="Sprint duration")
    monkeypatch.setattr(engines, "_check_tutoring_boundary", AsyncMock(return_value=(observation, None)))
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "evaluate_turn", AsyncMock(return_value=TurnEvaluation()))
    initial = [duration] if final_chunk_ids else []
    other = [cancellation] if retry_choice == "cancellation authority" else [duration]
    retrieve = Mock(side_effect=[initial, other])
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", retrieve)
    monkeypatch.setattr(engines.rag, "generation_client_config", lambda: ("OpenAI", "key", "url", "gpt-6-luna"))
    requests = []

    async def complete(_key, _url, request):
        requests.append(request)
        action = first_action if len(requests) == 1 else (
            "use_evidence" if retry_choice == "cancellation authority" else "report_insufficient_evidence"
        )
        reply = "" if action == "search_again" else "Here is what the material supports."
        turn = dict(evidence_action=action, search_query=(retry_choice or "") if action == "search_again" else "",
                    guidance_text=reply, next_question="", guidance_emphasis="", question_emphasis="")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(turn)))])

    monkeypatch.setattr(engines.rag, "chat_completion", complete)
    result = asyncio.run(engines.run_turn(assignment, attempt, "How long is a Sprint, and who can cancel it?"))

    assert [source["chunk_id"] for source in result["sources"]] == final_chunk_ids
    assert len(requests) == request_count
    should_search = retry_choice in {"cancellation authority", "other evidence"}
    assert retrieve.call_count == 1 + should_search
    assert "search_again" in requests[0]["response_format"]["json_schema"]["schema"]["properties"]["evidence_action"]["enum"]
    if request_count == 2:
        actions = requests[1]["response_format"]["json_schema"]["schema"]["properties"]["evidence_action"]["enum"]
        assert "search_again" not in actions
    if should_search:
        assert retrieve.call_args.args == (retry_choice, chunks)
    if "cancellation" in final_chunk_ids:
        assert any(cancellation.text in message["content"] for message in requests[1]["messages"])
        assert all(cancellation.text not in message["content"] for message in requests[0]["messages"])
    assert result["reply"]


def task_config(config=None):
    return {**(config or {}), "guidance_mode": "guided", "learning_steps": [{
        "title": "Apply course evidence", "goal": "Explain the next action using the selected material.",
        "objectives": ["Justify the next action using course evidence."],
        "scenario": "Check inventory before accepting payment.",
        "question": "What should the team check first?",
    }]}


def test_retry_keeps_new_evidence_when_initial_search_filled_all_slots(monkeypatch):
    initial = [Source(document_id="scrum", chunk_id=f"old-{i}", title="Guide",
                      text="The Sprint is timeboxed.", score=.8) for i in range(4)]
    new = Source(document_id="scrum", chunk_id="new", title="Guide",
                 text="Only the Product Owner can cancel a Sprint.", score=.9)
    assignment = {"snapshot": {"config": task_config(), "chunks": [s.model_dump() for s in (*initial, new)]}}
    attempt = {"id": uuid4(), "messages": [], "engine_state": {}}
    observation = _classification_from_action(conversation_action="continue", rewritten_query="Sprint")
    monkeypatch.setattr(engines, "_check_tutoring_boundary", AsyncMock(return_value=(observation, None)))
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    retrieve = Mock(side_effect=[initial, [new]])
    monkeypatch.setattr(engines, "_retrieve_assignment_sources", retrieve)
    generate = AsyncMock(side_effect=[engines.rag.RetrievalRetry("cancellation authority"), "The material names the Product Owner."])
    monkeypatch.setattr(engines.rag, "generate_answer", generate)

    result = asyncio.run(engines.run_turn(assignment, attempt, "Who can cancel a Sprint?"))

    retry_sources = generate.await_args_list[1].args[2]
    assert new in retry_sources
    assert len(retry_sources) == 4
    assert {s["chunk_id"] for s in result["sources"]} == {"old-0", "old-1", "new", "old-2"}
    assert retrieve.call_count == 2
