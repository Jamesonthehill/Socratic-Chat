"""Run a local, instructor-scoped Socratic test without saving an attempt."""
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.pipeline_diagnostics import capture_pipeline
from platform_app import engines, store
from platform_app.routes import get_assignment, professor

router = APIRouter(prefix="/api/platform")
TEST_MESSAGE = "I’m stuck on the current question. Can you give me a hint?"


class PipelineTestInput(BaseModel):
    assignment_id: UUID


@router.post("/pipeline-logs/test")
async def test_pipeline(body: PipelineTestInput, response: Response, account=Depends(professor)):
    response.headers["Cache-Control"] = "no-store"
    with store.connection() as conn:
        assignment = get_assignment(conn, body.assignment_id, account, manage=True)
    if assignment["tool"] != "socratic" or assignment["status"] != "published" or assignment.get("purge_at"):
        raise HTTPException(409, "Choose a published Socratic assignment.")

    request_id = uuid4()
    reply = ""
    error = None
    with capture_pipeline() as trace:
        try:
            state = engines.start_socratic(assignment)
            attempt = {
                "id": request_id,
                "status": "in_progress",
                "messages": state.pop("messages", []),
                "engine_state": state,
            }
            result = await engines._socratic_message(assignment, attempt, TEST_MESSAGE)
            reply = result["reply"]
        except HTTPException as failure:
            error = f"Test did not complete (HTTP {failure.status_code})."
        except Exception as failure:
            error = f"Test did not complete ({type(failure).__name__})."

    return {
        "id": str(request_id),
        "assignment_title": assignment["title"],
        "sample_message": TEST_MESSAGE,
        "elapsed_ms": trace.elapsed_ms,
        "events": trace.events,
        "model_requests": trace.model_requests,
        "reply": reply,
        "error": error,
    }
