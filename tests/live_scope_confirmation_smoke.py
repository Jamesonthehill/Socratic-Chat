"""Manual configured-provider check: explain a course term inside its assignment."""
import asyncio
from uuid import uuid4

from dotenv import load_dotenv

load_dotenv(".env")

from app import rag, settings, socratic_pipeline as pipeline  # noqa: E402


async def main():
    passage = ('Prompt user "What would you like? (small/ medium/ large / off/ report )". '
               "A prompt asks for input. When the user chooses small, check resources before accepting coins.")
    chunk = {
        "document_id": "local-prompt-doc", "chunk_id": "local-prompt-chunk",
        "title": "Sandwich requirements.pdf", "text": passage,
        "embedding": rag.create_embeddings([passage])[0],
        "embedding_model": settings.embedding_model_name(), "metadata": {},
    }
    question = "What should the machine check before accepting coins?"
    assignment = {
        "id": uuid4(), "tool": "socratic", "title": "Sandwich Maker",
        "snapshot": {"config": {"scope_mode": "assignment", "guidance_mode": "guided", "learning_steps": [{
            "title": "Read the order sequence", "goal": "Explain the input prompt and resource check.",
            "objectives": ["Explain why resources are checked before payment."],
            "scenario": "The customer reads the prompt and chooses a small sandwich.", "question": question,
        }]}, "chunks": [chunk]},
    }
    opening = pipeline.start(assignment)
    attempt = {"id": uuid4(), "status": "in_progress", "messages": opening["messages"],
               "engine_state": {"socratic": opening["socratic"]}}
    result = await pipeline.run_turn(assignment, attempt, "what is the prompt here, is it like a step or order?")
    print("Explanation:", " ".join(result["reply"].split()), flush=True)
    assert "prompt" in result["reply"].casefold()
    assert result.get("sources"), "The course-term explanation must use the selected passage."
    assert result["socratic"]["learning_step_index"] == 0
    assert not result["socratic"].get("step_readiness"), "A request for explanation must not complete the task."
    detour = result["socratic"].get("learning_detour")
    if detour:
        assert detour["question"] == question


if __name__ == "__main__":
    asyncio.run(main())
