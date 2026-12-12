"""Shared learning-service transports and lifecycle dispatch.

Socratic teaching decisions live in app.socratic_pipeline; this module selects
local execution or the private service and keeps the other engines independent.
"""
import asyncio
import os
from pathlib import Path
from time import monotonic
from typing import Any

import httpx
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from app.storage import db
from app import rag, socratic_pipeline
from platform_app import debate
from platform_app.reflections_transport import request_reflections
from platform_app.schemas import ReflectionConfig

ROOT = Path(__file__).resolve().parents[1]
SOCRATIC_INTENT_CONFIRMATION_CODE = socratic_pipeline.INTENT_CONFIRMATION_CODE


def _socratic_service_base() -> str | None:
    """Return the private Socratic engine URL for gateway processes only."""
    if os.getenv("SOCRATIC_SERVICE_MODE", "").lower() in {"1", "true", "yes"}:
        return None
    value = os.getenv("SOCRATIC_URL", "").strip().rstrip("/")
    return value or None


def _socratic_service_headers() -> dict[str, str]:
    token = os.environ.get("PLATFORM_SERVICE_TOKEN", "")
    if not token:
        raise HTTPException(503, "Configure PLATFORM_SERVICE_TOKEN before using the Socratic service.")
    return {"X-Platform-Service": token}


def _socratic_service_error(response: httpx.Response) -> HTTPException:
    detail = None
    if response.status_code < 500:
        try:
            detail = response.json().get("detail")
        except (ValueError, AttributeError):
            pass
    if response.status_code == 428 and isinstance(detail, dict) and detail.get("code") == SOCRATIC_INTENT_CONFIRMATION_CODE:
        return HTTPException(428, detail=detail)
    status_code = response.status_code if 400 <= response.status_code < 500 else 502
    return HTTPException(status_code, str(detail) if detail else "The Socratic service could not complete this action. Please retry.")


def _call_socratic_service(path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Use the isolated Socratic service when deployment config enables it."""
    base = _socratic_service_base()
    if base is None:
        return None
    try:
        with httpx.Client(timeout=180, headers=_socratic_service_headers()) as client:
            response = client.post(base + path, json=jsonable_encoder(payload))
    except httpx.HTTPError as exc:
        raise HTTPException(503, "The Socratic service is unavailable. Please retry shortly.") from exc
    if response.is_error:
        raise _socratic_service_error(response)
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(502, "The Socratic service returned an invalid response.") from exc


async def _call_socratic_service_async(path: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    base = _socratic_service_base()
    if base is None:
        return None
    try:
        async with httpx.AsyncClient(timeout=180, headers=_socratic_service_headers()) as client:
            response = await client.post(base + path, json=jsonable_encoder(payload))
    except httpx.HTTPError as exc:
        raise HTTPException(503, "The Socratic service is unavailable. Please retry shortly.") from exc
    if response.is_error:
        raise _socratic_service_error(response)
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(502, "The Socratic service returned an invalid response.") from exc


def call(tool, method, path, **kwargs):
    if tool != "reflections":
        raise HTTPException(404, "Unknown learning service.")
    env, default = "REFLECTIONS_URL", "http://127.0.0.1:8002"
    token = os.environ.get("PLATFORM_SERVICE_TOKEN", "")
    if not token:
        raise HTTPException(503, "Configure PLATFORM_SERVICE_TOKEN before using the learning services.")
    try:
        with httpx.Client(timeout=180, headers={"X-Platform-Service": token}) as client:
            response = request_reflections(client, method, os.getenv(env, default).rstrip("/"), path, **kwargs)
        if response.is_error:
            if response.status_code == 503:
                try:
                    code = response.json().get("code")
                except (ValueError, AttributeError):
                    code = None
                if code == "llm_authentication_failed":
                    raise HTTPException(503, "Reflections cannot connect to its AI provider because the API key is missing or invalid. Please contact your instructor or administrator.")
            # Preserve actionable validation errors, never expose remote traces or secrets.
            detail = response.json().get("detail", "") if response.status_code < 500 else ""
            raise HTTPException(422 if response.status_code < 500 else 502,
                                detail or f"The {tool} engine could not complete this action. Please retry.")
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, f"The {tool} engine is unavailable. Please retry shortly.") from exc


def publish_snapshot(assignment):
    if not assignment["tool"]:
        raise HTTPException(422, "Choose an assigned chatbot before publishing.")
    config = assignment["config"]
    if assignment["tool"] == "aiducate":
        raise HTTPException(503, "AIducate has no connected backend yet. Save a draft for now.")
    if assignment["tool"] == "self-directed-learning":
        return {"config": config}
    if assignment["tool"] == "debate":
        files = db.list_rag_files(course_id=str(assignment["course_id"]))
        allowed = {str(f["document_id"]) for f in files if f.get("document_id")}
        selected = set(config["document_ids"])
        if not selected.issubset(allowed):
            raise HTTPException(422, "Select documents belonging to this course.")
        chosen = selected or allowed
        chunks = (
            db.snapshot_document_chunks(str(assignment["course_id"]), sorted(chosen))
            if chosen
            else []
        )
        if chosen - {c["document_id"] for c in chunks}:
            raise HTTPException(422, "Some course materials have no indexed content. Re-upload them before publishing.")
        return {"config": config, "chunks": chunks}
    if assignment["tool"] == "socratic":
        return socratic_pipeline.publish_snapshot(assignment)
    if assignment["tool"] == "reflections":
        cfg = ReflectionConfig.model_validate(config)
        cfg.validate_publish()
        # Document selection and step surveys belong to the platform snapshot.
        # The Reflection engine accepts only its module configuration fields.
        reflection_config = cfg.model_dump(exclude={"document_ids", "step_surveys"})
        module = call("reflections", "PUT", f"/internal/platform/modules/{assignment['id']}",
                      json={"name": assignment["title"], "course_id": str(assignment["course_id"]), "config": reflection_config})
        return {"config": config, "module_id": module["id"]}
    raise HTTPException(404, "Unknown assignment tool.")


def start(assignment, attempt):
    snapshot = assignment["snapshot"]
    config = snapshot["config"]
    if assignment["tool"] == "debate":
        opening = (config.get("opening_prompt") or "").strip()
        # Older Canvas imports saved this generic prompt as though the instructor
        # wrote it. Use the actual scenario instead of asking the same question twice.
        if opening in {
            "Take a position on this scenario and explain your strongest reason.",
            "Take a position on the scenario and explain your strongest reason.",
        }:
            opening = ""
        return {
            "messages": [{"role": "assistant", "content": opening or config["scenario"]}],
            "debate": {
                "phase": "debating",
                "stage": "take_a_position",
                "student_turns": 0,
            },
        }
    if assignment["tool"] == "socratic":
        remote = _call_socratic_service("/internal/platform/start", {
            "assignment": assignment,
            "attempt": attempt,
        })
        if remote is not None:
            return remote
        return socratic_pipeline.start(assignment)
    if assignment["tool"] == "reflections":
        if config["module_type"] == "milestone_based":
            return {"messages": [{"role": "assistant", "content": config["milestone_prompt"]}]}
        result = call("reflections", "POST", "/internal/platform/start", json={
            "session_id": str(attempt["id"]), "module_id": snapshot["module_id"],
            "student_id": str(attempt["student_id"]), "course_id": str(assignment["course_id"])})
        return {"messages": [{"role": "assistant", "content": result["greeting"]}], "total_questions": result["total_questions"], "question_index": 0}
    raise HTTPException(404, "Unknown assignment tool.")


def reflect(assignment, attempt, reflection):
    if assignment["tool"] == "debate":
        state = dict((attempt.get("engine_state") or {}).get("debate") or {})
        if state.get("phase") != "awaiting_reflection":
            raise HTTPException(409, "Finish the debate before writing your final reflection.")
        state.update({
            "phase": "ready_to_submit",
            "stage": "final_reflection_complete",
            "student_reflection": reflection,
        })
        return {
            "debate": state,
            "reply": "Your final reflection is saved and will be shared with your instructor. Review it, then submit the assignment.",
        }
    if assignment["tool"] != "socratic":
        raise HTTPException(422, "This assignment does not use a learning summary.")
    remote = _call_socratic_service("/internal/platform/reflect", {
        "assignment": assignment,
        "attempt": attempt,
        "reflection": reflection,
    })
    if remote is not None:
        return remote
    return asyncio.run(socratic_pipeline.reflect(assignment, attempt, reflection))


def message(
    assignment,
    attempt,
    content,
    request_id,
    clarification_index=None,
    concept_check_option=None,
    clarification_text=False,
    intent_confirmed=False,
):
    tool = assignment["tool"]
    cfg = assignment["snapshot"]["config"]
    if tool == "socratic":
        remote = _call_socratic_service("/internal/platform/message", {
            "assignment": assignment,
            "attempt": attempt,
            "content": content,
            "request_id": request_id,
            "clarification_index": clarification_index,
            "concept_check_option": concept_check_option,
            "clarification_text": clarification_text,
            "intent_confirmed": intent_confirmed,
        })
        if remote is not None:
            return remote
        return asyncio.run(
            socratic_pipeline.run_turn(
                assignment,
                attempt,
                content,
                clarification_index=clarification_index,
                concept_check_option=concept_check_option,
                clarification_text=clarification_text,
                intent_confirmed=intent_confirmed,
            )
        )
    if tool == "debate":
        debate_state = dict((attempt.get("engine_state") or {}).get("debate") or {})
        if debate_state.get("phase") == "awaiting_reflection":
            raise HTTPException(409, "Submit your final reflection before continuing.")
        if debate_state.get("phase") == "ready_to_submit":
            raise HTTPException(409, "Your debate is ready to submit.")
        next_turn = sum(message.get("role") == "user" for message in attempt["messages"]) + 1
        chunks = assignment["snapshot"].get("chunks") or []
        sources = rag.retrieve_snapshot(
            f"{cfg['scenario']}\n\nStudent argument: {content}", chunks, top_k=4
        ) if chunks else []
        if next_turn >= cfg["minimum_messages"]:
            reply = (
                "You have completed the debate portion. Before submitting, write a final reflection. "
                + cfg.get("reflection_prompt", "What changed in your thinking, and what would you revise?")
                + " Your response will be shared with your instructor."
            )
            phase = "awaiting_reflection"
            stage = "final_reflection"
        else:
            reply = asyncio.run(
                debate.generate_reply(
                    cfg["scenario"], attempt["messages"], content, sources=sources
                )
            )
            phase = "debating"
            stage = "respond_to_challenge" if next_turn > 1 else "test_your_position"
        return {
            "reply": reply,
            "sources": [source.model_dump() for source in sources],
            "debate": {
                **debate_state,
                "phase": phase,
                "stage": stage,
                "student_turns": next_turn,
            },
        }
    if tool == "reflections":
        if cfg["module_type"] == "milestone_based":
            result = call(tool, "POST", "/api/rec-sys/milestone", json={
                "module_id": assignment["snapshot"]["module_id"], "student_name": str(attempt["student_id"]), "reflection": content})
            return {"reply": "Your reflection has been submitted.", "result": result, "completed": True}
        return call(tool, "POST", "/internal/platform/message", json={"session_id": str(attempt["id"]), "message": content, "request_id": request_id})
    raise HTTPException(404, "Unknown assignment tool.")


def complete(assignment, attempt):
    tool = assignment["tool"]
    count = sum(m["role"] == "user" for m in attempt["messages"])
    if tool == "socratic":
        remote = _call_socratic_service("/internal/platform/complete", {
            "assignment": assignment,
            "attempt": attempt,
        })
        if remote is not None:
            return remote
        return socratic_pipeline.complete(assignment, attempt)
    if tool == "debate":
        minimum = assignment["snapshot"]["config"]["minimum_messages"]
        state = attempt["engine_state"].get("debate") or {}
        debate_turns = int(state.get("student_turns") or count)
        if debate_turns < minimum:
            raise HTTPException(
                422,
                f"Send at least {minimum} message(s) before completing this assignment.",
            )
        if state.get("phase") != "ready_to_submit" or not state.get("student_reflection"):
            raise HTTPException(422, "Write your final reflection before submitting this assignment.")
        return {"message_count": debate_turns, "student_reflection": state["student_reflection"]}
    if tool == "reflections":
        if assignment["snapshot"]["config"]["module_type"] == "milestone_based":
            raise HTTPException(422, "Submit your reflection to complete this assignment.")
        if not count:
            raise HTTPException(422, "Respond to the reflection before ending the session.")
        return call(tool, "POST", "/internal/platform/end", json={"session_id": str(attempt["id"])})
    raise HTTPException(404, "Unknown assignment tool.")


def self_directed_call(student_id: str, method: str, path: str, **kwargs):
    """Call the standalone SDL service while the platform retains authentication."""
    base = os.getenv("SELF_DIRECTED_LEARNING_URL", "http://127.0.0.1:8100").rstrip("/")
    headers = {"X-Demo-User": student_id}
    token = os.environ.get("PLATFORM_SERVICE_TOKEN", "")
    if token:
        headers["X-Platform-Service"] = token
    try:
        with httpx.Client(timeout=180, headers=headers) as client:
            response = client.request(method, base + path, **kwargs)
        if response.is_error:
            detail = response.json().get("detail", "") if response.status_code < 500 else ""
            raise HTTPException(
                response.status_code if response.status_code < 500 else 502,
                detail or "Self-Directed Learning could not complete this action. Please retry.",
            )
        return response.json()
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "Self-Directed Learning is unavailable. Please retry shortly.") from exc


_student_identity_cache = {}


def resolve_self_directed_student(account: dict) -> str:
    base = os.getenv("SELF_DIRECTED_LEARNING_URL", "http://127.0.0.1:8100").rstrip("/")
    token = os.environ.get("PLATFORM_SERVICE_TOKEN", "")
    if not token:
        raise HTTPException(503, "The platform service connection is not configured.")
    # Cache only the cross-service identity mapping. Enrollment and assignment
    # permissions are still checked by the route on every request.
    identity_key = (base, token, str(account["user_id"]), account["email"], account.get("display_name"), account["username"])
    cached_identity = _student_identity_cache.get(identity_key)
    if cached_identity and cached_identity[1] > monotonic():
        return cached_identity[0]
    try:
        with httpx.Client(timeout=30, headers={"X-Platform-Service": token}) as client:
            response = client.post(
                base + "/internal/platform/students/resolve",
                json={
                    "platform_user_id": str(account["user_id"]),
                    "email": account["email"],
                    "display_name": account.get("display_name") or account["username"],
                },
            )
        if response.is_error:
            detail = response.json().get("detail", "") if response.status_code < 500 else ""
            raise HTTPException(
                response.status_code if response.status_code < 500 else 502,
                detail or "The student profile could not be connected to Self-Directed Learning.",
            )
        student_id = str(response.json()["id"])
        if len(_student_identity_cache) >= 500:
            _student_identity_cache.clear()
        _student_identity_cache[identity_key] = (student_id, monotonic() + 300)
        return student_id
    except HTTPException:
        raise
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(503, "Self-Directed Learning is unavailable. Please retry shortly.") from exc
