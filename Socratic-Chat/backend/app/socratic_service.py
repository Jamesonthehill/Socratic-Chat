"""Private Socratic engine service used by the shared platform gateway."""
from __future__ import annotations

import asyncio
import os
import secrets
from typing import Any
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import socratic_pipeline
from app.monitoring.pipeline_diagnostics import capture_pipeline, enabled, recent_traces
from platform_app.schemas import MAX_ASSIGNMENT_MESSAGE_CHARACTERS


app = FastAPI(title="Socratic Chat Engine", version="1.0.0")


def _require_socratic_assignment(assignment: dict[str, Any]) -> None:
    if assignment.get("tool") != "socratic":
        raise HTTPException(422, "This endpoint accepts Socratic assignments only.")


@app.middleware("http")
async def platform_service_access(request: Request, call_next):
    if request.url.path.startswith("/internal/"):
        expected = os.getenv("PLATFORM_SERVICE_TOKEN", "")
        supplied = request.headers.get("X-Platform-Service", "")
        if not expected or not secrets.compare_digest(supplied, expected):
            return JSONResponse({"detail": "Use the shared platform to access the Socratic service."}, status_code=401)
    return await call_next(request)


class AssignmentAction(BaseModel):
    assignment: dict[str, Any]
    attempt: dict[str, Any]


class MessageAction(AssignmentAction):
    content: str = Field(min_length=1, max_length=MAX_ASSIGNMENT_MESSAGE_CHARACTERS)
    request_id: str = Field(min_length=1, max_length=160)
    clarification_index: int | None = Field(default=None, ge=0)
    concept_check_option: int | None = Field(default=None, ge=0)
    clarification_text: bool = False
    intent_confirmed: bool = False


class ReflectionAction(AssignmentAction):
    reflection: str = Field(min_length=1, max_length=12000)


class PipelineLogsInput(BaseModel):
    assignment_ids: list[UUID] = Field(default_factory=list)
    limit: int = Field(default=100, ge=1, le=100)


class PublicMessageAction(BaseModel):
    content: str = Field(min_length=1, max_length=12000)
    history: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    engine_state: dict[str, Any] = Field(default_factory=dict)
    learning_topic: str | None = Field(default=None, max_length=500)


def _run_with_diagnostics(body: AssignmentAction, source: str, operation):
    if not enabled():
        return operation()
    with capture_pipeline(assignment=body.assignment, attempt=body.attempt, source=source) as trace:
        result = operation()
        trace.reply = result.get("reply", "")
        state = result.get("socratic") or {}
        trace.record_decision("result_state", {
            key: state[key] for key in (
                "classification", "latest_feedback", "step_readiness", "objective_progress",
                "learning_step_index", "phase", "next_thinking_step", "guardrail_context",
                "completion_summary",
            ) if key in state
        })
        return result


@app.post("/internal/platform/pipeline-logs")
def pipeline_logs(body: PipelineLogsInput):
    if not enabled():
        raise HTTPException(404, "Pipeline logs are disabled.")
    return {"traces": recent_traces({str(item) for item in body.assignment_ids}, limit=body.limit)}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/internal/platform/start")
def start(body: AssignmentAction) -> dict[str, Any]:
    _require_socratic_assignment(body.assignment)
    return socratic_pipeline.start(body.assignment)


@app.post("/internal/platform/message")
def message(body: MessageAction) -> dict[str, Any]:
    _require_socratic_assignment(body.assignment)
    return _run_with_diagnostics(body, "conversation", lambda: asyncio.run(socratic_pipeline.run_turn(
        body.assignment,
        body.attempt,
        body.content,
        clarification_index=body.clarification_index,
        concept_check_option=body.concept_check_option,
        clarification_text=body.clarification_text,
        intent_confirmed=body.intent_confirmed,
    )))


@app.post("/internal/platform/reflect")
def reflect(body: ReflectionAction) -> dict[str, Any]:
    _require_socratic_assignment(body.assignment)
    return _run_with_diagnostics(body, "reflection", lambda: asyncio.run(socratic_pipeline.reflect(
        body.assignment, body.attempt, body.reflection,
    )))


@app.post("/internal/platform/complete")
def complete(body: AssignmentAction) -> dict[str, Any]:
    _require_socratic_assignment(body.assignment)
    return socratic_pipeline.complete(body.assignment, body.attempt)


@app.post("/internal/platform/public-message")
async def public_message(body: PublicMessageAction) -> dict[str, Any]:
    raise HTTPException(410, "General chat is retired. Open an objective-based Socratic assignment instead.")
