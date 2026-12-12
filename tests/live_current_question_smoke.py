"""Manual configured-provider check: feedback follows the latest assignment question."""
import asyncio
from unittest.mock import patch
from uuid import uuid4

from dotenv import load_dotenv

load_dotenv(".env")

from app import socratic_pipeline as pipeline  # noqa: E402
from app.schemas import Source  # noqa: E402


async def main():
    source = Source(
        document_id="sandwich-requirements", chunk_id="sequence-1",
        title="Sandwich Maker Machine.pdf p. 1",
        text=("First, users select the size of the sandwich. Then the machine checks "
              "whether there are enough resources. If ingredients are insufficient, "
              "it reports the missing resource and stops that order. Otherwise, it "
              "prompts the user to insert coins."),
        score=1,
    )
    question = "After you choose small, what does the machine do before asking for coins?"
    assignment = {
        "id": uuid4(), "tool": "socratic", "title": "Sandwich Maker",
        "snapshot": {"config": {"scope_mode": "assignment", "guidance_mode": "guided", "learning_steps": [{
            "title": "Check resources", "goal": "Explain the resource check before accepting payment.",
            "objectives": ["Explain why the machine checks ingredients before asking for coins."],
            "scenario": "A customer chooses a small sandwich.", "question": question,
        }]}, "chunks": [{"document_id": source.document_id, "chunk_id": source.chunk_id,
                         "title": source.title, "text": source.text, "metadata": {}}]},
    }
    opening = pipeline.start(assignment)
    attempt = {
        "id": uuid4(), "status": "in_progress",
        "messages": [{"role": "assistant", "content": "What is a prompt?"},
                     {"role": "user", "content": "The question on the screen."},
                     {"role": "assistant", "content": question, "next_thinking_step": question}],
        "engine_state": {"socratic": opening["socratic"]},
    }
    # Isolate this check from embedding/search variance, while using real configured chat models.
    with patch.object(pipeline, "_retrieve_assignment_sources", return_value=[source]):
        result = await pipeline.run_turn(assignment, attempt, "it probably adds my order to the list")
    print("Guide reply:", result["reply"], flush=True)
    print("Feedback:", result["socratic"].get("latest_feedback", {}), flush=True)
    assert any(word in result["reply"].casefold() for word in ("resource", "ingredient"))
    assert "prompt is" not in result["reply"].casefold()
    assert "right that it might add" not in result["reply"].casefold()
    assert result["socratic"]["learning_step_index"] == 0


if __name__ == "__main__":
    asyncio.run(main())
