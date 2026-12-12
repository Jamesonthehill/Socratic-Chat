import asyncio
from copy import deepcopy
from uuid import uuid4

from app.answer_evaluation import QualitativeFeedback, TurnEvaluation
from app.classifier import MessageClassification
from app.schemas import Source
from app import socratic_pipeline as pipeline


def task_config():
    return {"guidance_mode": "guided", "learning_steps": [{
        "title": "Version control", "goal": "Explain version control in a team.",
        "objectives": ["Explain how revision history supports team collaboration."],
        "question": "Why does version control help a team?",
    }]}


def test_support_explanation_clears_previous_unanswered_question():
    classification = MessageClassification(conversation_action="give_support")
    state = {"next_thinking_step": "What exact phrase should appear on the screen?"}

    result = pipeline._socratic_result(
        "The material says: 'Sorry there is not enough bread.'", [], state, classification,
    )

    assert result["socratic"]["next_thinking_step"] == ""


def test_snapshot_retrieval_uses_frozen_embeddings_and_text(monkeypatch):
    chunks = [
        {
            "document_id": "doc-a",
            "chunk_id": "chunk-a",
            "title": "Unrelated notes",
            "text": "A separate topic with no matching terms.",
            "embedding": [0.0, 1.0],
        },
        {
            "document_id": "doc-b",
            "chunk_id": "chunk-b",
            "title": "Version control",
            "text": "Version control records revision history for a team.",
            "embedding": [1.0, 0.0],
        },
    ]
    frozen = deepcopy(chunks)
    monkeypatch.setattr(pipeline.rag, "create_embeddings", lambda _texts: [[1.0, 0.0]])

    sources = pipeline.rag.retrieve_snapshot("How does version control track revisions?", chunks)

    assert [source.chunk_id for source in sources] == ["chunk-b"]
    assert chunks == frozen


def test_assignment_message_classifies_evaluates_once_and_generates_without_scores(monkeypatch):
    calls = []

    async def classify(message, history, learning_topic=None, *, tutoring_context=None):
        calls.append(("classify", message, len(history)))
        return MessageClassification(
            assistance_boundary="allowed_help",
            target_concepts=("version control",),
            dialogue_status="answering_tutor",
            conversation_action="evaluate_answer",
            target="version control",
            rewritten_query="version control tracks changes",
            source="rules",
        )

    source = Source(
        document_id="doc",
        chunk_id="chunk",
        title="Notes",
        text="Version control tracks revisions.",
        score=1.0,
    )
    evaluation = QualitativeFeedback(
        concept="version control",
        supported_concepts=("revision history",),
        missing_concepts=(),
        critical_misconception=False,
        misconception=None,
        feedback="You connected version control to revision history.",
    )

    async def evaluate(message, history, sources, classification, **kwargs):
        calls.append(("evaluate", len(sources)))
        return TurnEvaluation(feedback=evaluation)

    async def generate(message, history, sources, classification=None, evaluation=None, **kwargs):
        calls.append(("generate", classification.target, evaluation.concept))
        return "That identifies revision history. How does it help two developers collaborate?"

    monkeypatch.setattr(pipeline, "classify_message", classify)
    monkeypatch.setattr(pipeline, "evaluate_turn", evaluate)
    monkeypatch.setattr(pipeline.rag, "retrieve_snapshot", lambda *_args, **_kwargs: [source])
    monkeypatch.setattr(pipeline.rag, "generate_answer", generate)

    assignment = {
        "id": uuid4(),
        "snapshot": {"config": task_config(), "chunks": [{"document_id": "doc"}]},
    }
    attempt = {
        "id": uuid4(),
        "messages": [{"role": "assistant", "content": "Why does version control help a team?"}],
        "engine_state": {},
    }
    result = asyncio.run(pipeline.run_turn(assignment, attempt, "It tracks changes."))

    assert result["reply"].endswith("collaborate?")
    assert result["sources"][0]["document_id"] == "doc"
    assert result["socratic"]["active_concept"] == "version control"
    assert "route" not in result["socratic"]["classification"]
    assert "operational_request" not in result["socratic"]["classification"]
    assert result["socratic"]["next_thinking_step"] == "How does it help two developers collaborate?"
    assert result["socratic"]["keywords"] == ["version control"]
    assert "last_score" not in result["socratic"]
    assert result["socratic"]["latest_feedback"]["concept"] == "version control"
    assert [call[0] for call in calls] == ["classify", "evaluate", "generate"]


def test_third_answer_continues_without_the_retired_keyword_quiz(monkeypatch):
    calls = []

    async def classify(message, history, learning_topic=None, **kwargs):
        calls.append("classify")
        return MessageClassification(
            assistance_boundary="allowed_help",
            target_concepts=("version control",),
            dialogue_status="answering_tutor",
            conversation_action="evaluate_answer",
            target="version control",
            rewritten_query="version control",
        )

    evaluation = QualitativeFeedback(
        concept="version control",
        supported_concepts=("revision history",),
        missing_concepts=(),
        critical_misconception=False,
        misconception=None,
        feedback="Good connection.",
    )

    async def evaluate(*args, **kwargs):
        calls.append("evaluate")
        return TurnEvaluation(feedback=evaluation)

    async def generate(*args, **kwargs):
        calls.append("generate")
        return "How would you apply this idea on a team?"

    async def resolve(*args, **kwargs):
        return None

    monkeypatch.setattr(pipeline, "classify_message", classify)
    monkeypatch.setattr(pipeline, "evaluate_turn", evaluate)
    monkeypatch.setattr(pipeline, "resolve_term", resolve)
    source = Source(document_id="doc", chunk_id="chunk", title="Notes",
                    text="Version control records revision history.", score=1.0)
    monkeypatch.setattr(pipeline.rag, "retrieve_snapshot", lambda *_args, **_kwargs: [source])
    monkeypatch.setattr(pipeline.rag, "generate_answer", generate)

    assignment = {
        "id": uuid4(),
        "title": "Version control",
        "snapshot": {
            "config": task_config(),
            "approved_keywords": ["version control", "branching", "merging"],
            "keyword_glossary": [
                {
                    "keyword": "version control",
                    "definition": "Version control records and organizes changes over time.",
                },
                {
                    "keyword": "branching",
                    "definition": "Branching creates an independent line of development.",
                },
                {
                    "keyword": "merging",
                    "definition": "Merging combines changes from separate development lines.",
                },
            ],
            "chunks": [{"document_id": "doc", "text": source.text}],
        },
    }
    attempt = {
        "id": uuid4(),
        "messages": [
            {"role": "assistant", "content": "Why does version control help?"},
        ],
        "engine_state": {
            "socratic": {
                "answered_question_count": 2,
                "objective_keywords": ["version control", "branching", "merging"],
            }
        },
    }

    result = asyncio.run(
        pipeline.run_turn(assignment, attempt, "It preserves history.")
    )

    state = result["socratic"]
    assert not state.get("step_readiness", {}).get("ready")
    assert not state.get("objective_progress")
    assert "objective_keywords" not in state
    assert "concept_check" not in state
    assert "route" not in state["classification"]
    assert result["reply"] == "How would you apply this idea on a team?"
    assert calls == ["classify", "evaluate", "generate"]
