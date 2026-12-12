from copy import deepcopy
import pytest
from fastapi import HTTPException
from app import socratic_pipeline as pipeline


def test_objective_task_opens_with_the_instructor_scenario_and_question():
    step = {"title": "Respond to evidence", "goal": "Use user evidence to adapt a plan.",
            "objectives": ["Explain how feedback challenges the original assumption."],
            "scenario": "Students report that mobile signup is frustrating.",
            "question": "What should the team inspect first?"}
    assignment = {"tool": "socratic", "title": "Scrum", "snapshot": {"config": {"learning_steps": [step]}}}
    result = pipeline.start(assignment)
    assert result["messages"] == [{"role": "assistant", "content":
        "Step 1: Respond to evidence\n\nStudents report that mobile signup is frustrating.\n\nWhat should the team inspect first?"}]
    assert result["socratic"]["learning_step_index"] == 0
    assert result["socratic"]["next_thinking_step"] == step["question"]


@pytest.mark.parametrize("config", [{}, {"guidance_mode": "basic"},
    {"learning_steps": [{"title": "Old task", "goal": "Explain Scrum."}]}])
def test_old_openings_require_objectives_without_rewriting_saved_data(config):
    assignment = {"tool": "socratic", "title": "Old assignment", "snapshot": {"config": config}}
    before = deepcopy(assignment)
    with pytest.raises(HTTPException) as error:
        pipeline.start(assignment)
    assert error.value.status_code == 409
    assert "Edit settings" in error.value.detail
    assert assignment == before
