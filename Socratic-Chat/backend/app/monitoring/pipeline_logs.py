"""Local, instructor-scoped diagnostics retained in process memory only."""
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from app import socratic_pipeline
from app.monitoring.pipeline_diagnostics import capture_pipeline, enabled, recent_traces
from platform_app import engines, store
from platform_app.routes import get_assignment, professor

router = APIRouter(prefix="/api/platform")
TEST_MESSAGE = "I’m stuck on the current question. Can you give me a hint?"


class PipelineTestInput(BaseModel):
    assignment_id: UUID


@router.get("/pipeline-logs")
async def pipeline_logs(response: Response, limit: int = Query(100, ge=1, le=100), account=Depends(professor)):
    if not enabled():
        raise HTTPException(404, "Pipeline logs are disabled.")
    response.headers["Cache-Control"] = "no-store"
    with store.connection() as conn:
        rows = conn.execute("""SELECT a.id FROM assignments_platform a
            JOIN course_memberships_platform m ON m.course_id=a.course_id
            WHERE m.user_id=%s AND m.course_role='instructor' AND m.status='approved'
                AND a.tool='socratic' AND (a.purge_at IS NULL OR a.purge_at > now())""",
            (account["user_id"],)).fetchall()
    allowed = {str(row["id"]) for row in rows}
    if not allowed:
        return {"traces": [], "retention_limit": 100}
    warning = None
    try:
        remote = await engines._call_socratic_service_async("/internal/platform/pipeline-logs", {
            "assignment_ids": sorted(allowed), "limit": 100,
        })
    except HTTPException as error:
        remote = None
        warning = f"Live conversation logs are unavailable (HTTP {error.status_code}). Local sample logs remain available."
    traces = recent_traces(allowed, limit=100)
    if remote is not None:
        traces.extend(remote.get("traces") or [])
    # Recheck the scope after combining processes; worker input cannot grant access.
    scoped = [trace for trace in traces if str(trace.get("assignment_id")) in allowed]
    scoped.sort(key=lambda trace: str(trace.get("started_at") or ""), reverse=True)
    merged = {}
    for trace in scoped:
        trace_id = trace.get("id") or trace.get("trace_id")
        if trace_id and trace_id not in merged:
            merged[trace_id] = trace
    return {"traces": list(merged.values())[:limit], "retention_limit": 100, "warning": warning}


@router.post("/pipeline-logs/test")
async def test_pipeline(body: PipelineTestInput, response: Response, account=Depends(professor)):
    if not enabled():
        raise HTTPException(404, "Pipeline logs are disabled.")
    response.headers["Cache-Control"] = "no-store"
    with store.connection() as conn:
        assignment = get_assignment(conn, body.assignment_id, account, manage=True)
    if assignment["tool"] != "socratic" or assignment["status"] != "published" or assignment.get("purge_at"):
        raise HTTPException(409, "Choose a published Socratic assignment.")

    state = socratic_pipeline.start(assignment)
    attempt = {
        "id": uuid4(),
        "status": "in_progress",
        "messages": state.pop("messages", []),
        "engine_state": state,
    }
    with capture_pipeline(assignment=assignment, attempt=attempt, source="test") as trace:
        trace.record_decision("isolated_read_only_test", {
            "sample_message": TEST_MESSAGE, "student_attempt_saved": False,
        })
        try:
            result = await socratic_pipeline.run_turn(assignment, attempt, TEST_MESSAGE)
            trace.reply = result.get("reply", "")
            trace.record_decision("result_state", result.get("socratic") or {})
        except Exception as failure:
            trace.fail(failure)

    return {**trace.as_dict(), "sample_message": TEST_MESSAGE}
