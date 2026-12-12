import asyncio
import json
from types import SimpleNamespace

from app.classifier import _classification_from_action
from app.schemas import ChatMessage, Source
from app import rag
from app import socratic_pipeline as engines


def test_assignment_reply_keeps_the_student_request_in_view_for_both_actions(monkeypatch):
    requests = []

    async def complete(_api_key, _base_url, request):
        requests.append(request)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
            "guidance_text": "The assignment asks you to choose a size, check ingredients, take payment, and update the inventory.",
            "next_question": "",
        })))])

    monkeypatch.setattr(rag, "generation_client_config", lambda: ("Groq", "key", "url", "model"))
    monkeypatch.setattr(rag, "chat_completion", complete)
    history = [ChatMessage(role="assistant", content="Which ingredient is missing?")]
    sources = [Source(document_id="doc", chunk_id="chunk", title="Assignment", score=0.2,
                      text="Choose a sandwich size, check ingredients, take payment, then update inventory.")]
    message = "I don't get it. Explain what I need to do in this assignment."

    answers = [asyncio.run(rag.generate_answer(
        message, history, sources,
        classification=_classification_from_action(conversation_action=action),
        assignment_scope=True,
    )) for action in ("evaluate_answer", "give_support")]

    assert answers[0] == answers[1]
    assert all(request["response_format"]["json_schema"]["name"] == "socratic_turn" for request in requests)
    answer_instruction, help_instruction = (request["messages"][1]["content"] for request in requests)
    assert "explain its main tasks and their order" in answer_instruction
    assert "explain its main tasks and their order" in help_instruction
    assert "Respond to the student's attempted answer" in answer_instruction
    assert "Address the specific request for a hint, clarification, grounded concept explanation, or course logistics" in help_instruction


def test_explanation_clears_old_question_even_if_classifier_called_it_an_answer():
    state = {"next_thinking_step": "Which ingredient is missing?"}
    result = engines._socratic_result(
        "Here is the assignment overview: choose a size, check ingredients, then handle payment.",
        [], state, _classification_from_action(conversation_action="evaluate_answer"),
    )
    assert result["socratic"]["next_thinking_step"] == ""


def test_guided_reply_prompt_keeps_current_example_without_inventing_progress(monkeypatch):
    requests = []

    async def complete(_api_key, _base_url, request):
        requests.append(request)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({
            "guidance_text": "Glad that helped.",
            "next_question": "In the campus event app, what should the team inspect next?",
        })))])

    monkeypatch.setattr(rag, "generation_client_config", lambda: ("Groq", "key", "url", "model"))
    monkeypatch.setattr(rag, "chat_completion", complete)
    step = {"title": "Understanding Scrum Foundations", "goal": "Explain empiricism.",
            "scenario": "A campus event app team changes signup after student feedback.",
            "question": "How does the team adapt its plan?", "objectives": ["Explain inspection and adaptation."]}
    history = [ChatMessage(role="assistant", content="Does that clarify how empiricism works?")]
    source = Source(document_id="doc", chunk_id="chunk", title="Scrum Guide", score=0.2,
                    text="Scrum uses transparency, inspection, and adaptation.")

    answer = asyncio.run(rag.generate_answer(
        "yes it works for me", history, [source], assignment_scope=True,
        active_learning_step=step,
    ))

    assert "what should the team inspect next?" in answer
    instruction = requests[0]["messages"][1]["content"]
    assert "campus event app team" in instruction
    assert "brief confirmation" in instruction
    assert "does not prove mastery" in instruction
    assert "introduce a new concept on your own" in instruction
    assert "return to the original unanswered reasoning task" in instruction
    assert "one document-grounded question building on the explanation" in instruction
    assert "Do not repeat the explanation" in instruction
