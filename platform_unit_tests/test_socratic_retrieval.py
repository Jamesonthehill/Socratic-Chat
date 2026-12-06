import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.classifier import _classification_from_observation
from app.schemas import Source
from platform_app import engines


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
    assignment = {"id": uuid4(), "snapshot": {"chunks": chunks}}
    attempt = {"id": uuid4(), "engine_state": {}, "messages": []}
    observation = _classification_from_observation(message_role="learning_question", rewritten_query="Sprint duration")
    monkeypatch.setattr(engines, "_check_tutoring_boundary", AsyncMock(return_value=(observation, None)))
    monkeypatch.setattr(engines, "resolve_term", AsyncMock(return_value=None))
    monkeypatch.setattr(engines, "assess_student_answer_qualitatively", AsyncMock(return_value=None))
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
                    lead_in=reply, next_question="", lead_emphasis="", question_emphasis="")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(turn)))])

    monkeypatch.setattr(engines.rag, "chat_completion", complete)
    result = asyncio.run(engines._socratic_message(assignment, attempt, "How long is a Sprint, and who can cancel it?"))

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
