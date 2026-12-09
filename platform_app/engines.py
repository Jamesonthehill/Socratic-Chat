"""Adapters to existing learning engines. No client controls engine/session identity."""
import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
from time import monotonic
from typing import Any
import uuid

import httpx
import tiktoken
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from app import db, rag
from app.answer_evaluation import (
    AnswerEvaluation,
    answer_evaluation_query,
    assess_student_answer_qualitatively,
    evaluate_student_answer,
    mastery_completion_answer,
    with_progress_status,
)
from app.classifier import MessageClassification, classify_message, is_contextual_meaning_request, _classification_from_observation
from app.pipeline_logging import begin_trace, debug_preview, end_trace, log_event, log_exception
from app.schemas import ChatMessage, Source
from app.term_resolution import resolve_term, TOKEN_PATTERN
from app.tutoring_guardrails import (
    GUARDRAIL_UNAVAILABLE_REPLY,
    REPEATED_THINKING_STEP_REPLY,
    TUTORING_BOUNDARY_INSTRUCTION,
    instructional_messages,
    repeats_thinking_step,
    run_guardrail_agent,
)
from platform_app import debate, step_check, mission_objectives
from platform_app.reflections_transport import request_reflections
from platform_app.schemas import ReflectionConfig

ROOT = Path(__file__).resolve().parents[1]
SOCRATIC_INTENT_CONFIRMATION_TOKENS = 2_048
SOCRATIC_INTENT_CONFIRMATION_CODE = "socratic_intent_confirmation"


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
    if assignment["tool"] == "socratic":
        config = {key: value for key, value in config.items() if key != "minimum_messages"}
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
        files = db.list_rag_files(course_id=str(assignment["course_id"]))
        allowed = {str(f["document_id"]) for f in files if f.get("document_id")}
        chosen = set(config["document_ids"])
        if files and not allowed:
            raise HTTPException(422, "Your course files were uploaded but have not been indexed. Check the embedding service and reprocess the files before publishing.")
        if not chosen or not chosen.issubset(allowed):
            raise HTTPException(422, "Select indexed assignment materials from this course before publishing. Canvas hyperlinks alone are not indexed.")
        guided = config.get("guidance_mode", "guided" if config.get("learning_steps") else "basic") == "guided"
        if guided and not config.get("learning_steps"):
            raise HTTPException(422, "Generate or manually add learning steps before publishing.")
        chunks = db.snapshot_document_chunks(str(assignment["course_id"]), sorted(chosen))
        if chosen - {c["document_id"] for c in chunks}:
            raise HTTPException(422, "Some course materials have no indexed content. Re-upload them before publishing.")
        by_chunk = {str(chunk["chunk_id"]): " ".join(str(chunk["text"]).split()) for chunk in chunks}
        for step in (config.get("learning_steps") or []) if guided else []:
            if not step.get("source_chunk_id") and not step.get("evidence_quote"):
                continue
            if " ".join(str(step.get("evidence_quote") or "").split()) not in by_chunk.get(str(step.get("source_chunk_id")), ""):
                raise HTTPException(422, "A learning step no longer matches the selected indexed documents. Regenerate the setup.")
        course = db.get_course(str(assignment["course_id"])) or {}
        return {
            "config": {**config, "scope_mode": "assignment", "learning_steps": (config.get("learning_steps") or []) if guided else []},
            "chunks": chunks,
            "learning_objective": None,
            "keyword_glossary": [],
            "concept_map": assignment_concept_map(chunks),
            "course": {
                "course_code": course.get("course_code", ""),
                "title": course.get("title", ""),
                "description": course.get("description", ""),
            },
        }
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


def _assignment_keywords(snapshot):
    # Historical keyword labels remain in old snapshots, but no longer gate a
    # student's question or widen the selected-document boundary.
    return ()


def assignment_concept_map(chunks):
    """A small, auditable map of indexed documents and their section headings."""
    documents = {}
    for chunk in chunks:
        document_id = str(chunk.get("document_id") or "")
        if not document_id:
            continue
        entry = documents.setdefault(document_id, {
            "document_id": document_id, "title": str(chunk.get("title") or "Course material"),
            "topics": [], "passages": 0,
        })
        entry["passages"] += 1
        metadata = chunk.get("metadata") or {}
        candidates = list(metadata.get("section_path") or [])
        first_line = str(chunk.get("text") or "").splitlines()[0].strip() if chunk.get("text") else ""
        if 4 <= len(first_line) <= 90 and not first_line.lower().startswith("page "):
            candidates.append(first_line)
        for candidate in candidates:
            label = " ".join(str(candidate).split())[:90]
            if label and label not in entry["topics"] and len(entry["topics"]) < 12:
                entry["topics"].append(label)
    return list(documents.values())


def _keyword_learning_topic(keywords):
    return "Instructor-approved topics: " + ", ".join(keywords)


def _keyword_opening(snapshot, keywords, question=None):
    """Start with a short example quoted from the published course snapshot."""
    focus = keywords[0]
    terms = [word.casefold() for word in re.findall(r"[a-z0-9]+", " ".join(keywords).casefold()) if len(word) >= 4]
    candidates = []
    for chunk in snapshot.get("chunks") or []:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(chunk.get("text") or "")):
            passage = " ".join(sentence.split())
            if not 35 <= len(passage) <= 320:
                continue
            words = re.findall(r"[a-z0-9]+", passage.casefold())
            overlap = sum(any(word.startswith(term) or term.startswith(word) for word in words) for term in terms)
            if not overlap:
                continue
            example_cue = bool(re.search(r"\b(?:example|when|suppose|imagine|if|team|student|developer|reviewer)\b", passage, re.I))
            candidates.append((example_cue, overlap, passage))
    opening = f"Let's begin with **{focus}**."
    if candidates:
        passage = max(candidates, key=lambda item: (item[0], item[1]))[2]
        opening += f"\n\nFor example, consider this from your course material: “{passage}”"
        follow_up = question or f"What is happening in this example, and how does it relate to {focus}?"
    else:
        opening += "\n\nWe'll explore this topic using your course materials."
        follow_up = question or f"What do you already know about {focus}?"
    opening += f"\n\n{follow_up}"
    return opening


def keyword_glossary(keywords, chunks):
    """Build short, course-grounded definitions for student-facing approved terms."""
    sentences = []
    for chunk in chunks:
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(chunk.get("text") or "")):
            cleaned = " ".join(sentence.split())
            if 30 <= len(cleaned) <= 500:
                sentences.append(cleaned)
    result = []
    for keyword in keywords:
        term = str(keyword).strip()
        tokens = set(re.findall(r"[a-z0-9]+", term.lower()))
        if not tokens:
            continue
        candidates = []
        for sentence in sentences:
            lowered = sentence.lower()
            sentence_tokens = set(re.findall(r"[a-z0-9]+", lowered))
            overlap = len(tokens & sentence_tokens)
            if not overlap:
                continue
            exact = term.lower() in lowered
            definitional = bool(re.search(r"\b(?:is|are|means|refers to|describes)\b", lowered))
            candidates.append((
                exact,
                overlap == len(tokens),
                definitional,
                -abs(len(sentence) - 150),
                sentence,
            ))
        definition = max(candidates)[-1] if candidates else (
            f"{term} is an instructor-approved concept to recognize, explain, and apply in this assignment."
        )
        if len(definition) > 240:
            definition = definition[:237].rsplit(" ", 1)[0] + "…"
        result.append({"keyword": term, "definition": definition})
    return result


def _concept_check_glossary(snapshot):
    keywords = _assignment_keywords(snapshot)
    if not keywords:
        objective = snapshot.get("learning_objective") or {}
        objective_name = str(
            objective.get("title") or objective.get("objective") or ""
        ).strip()
        keywords = (objective_name,) if objective_name else ()
    return snapshot.get("keyword_glossary") or keyword_glossary(
        keywords, snapshot.get("chunks") or []
    )


def _concept_check(snapshot, answer_count):
    glossary = _concept_check_glossary(snapshot)
    if not glossary:
        return None
    target = glossary[(answer_count - 3) % len(glossary)]
    choices = [_concept_example(target)]
    choices.extend(
        _concept_example(item)
        for item in glossary
        if item["keyword"] != target["keyword"]
    )
    if len(choices) < 2:
        for chunk in snapshot.get("chunks") or []:
            for sentence in re.split(r"(?<=[.!?])\s+|\n+", str(chunk.get("text") or "")):
                candidate = " ".join(sentence.split())
                if (
                    40 <= len(candidate) <= 240
                    and target["keyword"].casefold() not in candidate.casefold()
                    and candidate not in choices
                ):
                    choices.append(
                        f"A team sees this in practice in the following situation: {candidate}"
                    )
                    break
            if len(choices) >= 2:
                break
    if len(choices) < 2:
        choices.append(
            "A team memorizes the name of the idea but never uses it to make a decision or solve a problem."
        )
    choices = choices[:3]
    correct = choices.pop(0)
    correct_position = hashlib.sha256(target["keyword"].encode()).digest()[0] % (
        len(choices) + 1
    )
    choices.insert(correct_position, correct)
    return {
        "id": f"after-{answer_count}-answers",
        "question": (
            f'Which situation is the best example of using "{target["keyword"]}" in practice?'
        ),
        "hint": (
            f'Look for the situation that applies "{target["keyword"]}" to a concrete task, '
            "not one that merely uses related vocabulary."
        ),
        "options": [
            {"id": f"option-{index + 1}", "text": text}
            for index, text in enumerate(choices)
        ],
    }


def _concept_example(glossary_item):
    term = str(glossary_item["keyword"]).strip()
    definition = " ".join(str(glossary_item["definition"]).split())
    clause = re.sub(rf"\b{re.escape(term)}\b", "", definition, count=1, flags=re.I)
    clause = clause.strip(" .:;-")
    relation = re.match(
        r"^(is|are|means|refers to|describes?|records?|creates?|combines?|identifies?|uses?)\b\s*",
        clause,
        flags=re.I,
    )
    if relation:
        verb = relation.group(1).casefold()
        remainder = clause[relation.end():].strip()
        gerunds = {
            "describe": "describing",
            "describes": "describing",
            "record": "recording",
            "records": "recording",
            "create": "creating",
            "creates": "creating",
            "combine": "combining",
            "combines": "combining",
            "identify": "identifying",
            "identifies": "identifying",
            "use": "using",
            "uses": "using",
        }
        clause = (
            remainder
            if verb in {"is", "are", "means", "refers to"}
            else f"{gerunds.get(verb, verb)} {remainder}".strip()
        )
    if not clause:
        clause = f"applying {term} to make a concrete decision"
    clause = clause[0].lower() + clause[1:]
    return f"A team sees this in practice when its work involves {clause}."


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
        prompt = config.get("prompt", "").strip()
        state = {"pipeline_version": "local-socratic-v1", "phase": "teaching", "learning_topic": prompt or None}
        guided = config.get("guidance_mode", "guided" if config.get("learning_steps") else "basic") == "guided"
        if guided and config.get("learning_steps"):
            state.update({"learning_step_index": 0, "step_started_at_message_count": 1})
            first_step = config["learning_steps"][0]
            scenario = str(first_step.get("scenario") or "").strip()
            question = str(first_step.get("question") or "").strip()
            if not scenario:
                quote = str(first_step.get("evidence_quote") or "").strip()
                scenario = f"From the assignment: “{quote}”" if quote else ""
            if not scenario:
                scenario = prompt if prompt and not prompt.endswith("?") else f"Let's work through {assignment['title']}."
            if not question:
                question = prompt if prompt.endswith("?") else f"How would you approach {first_step['title'].lower()} in this assignment?"
            elif not question.endswith("?"):
                question = f"{question.rstrip('.!')}?"
            state["next_thinking_step"] = question
            state["learning_topic"] = first_step["title"]
            return {"messages": [{"role": "assistant", "content": f"Step 1: {first_step['title']}\n\n{scenario}\n\n{question}"}], "socratic": state}
        focus = next((str(chunk.get("text") or "").split("\n", 1)[0].strip()
                      for chunk in snapshot.get("chunks") or []
                      if 35 <= len(str(chunk.get("text") or "").split("\n", 1)[0].strip()) <= 220), "")
        prompt = prompt or (
            f"Consider this from the selected assignment material: “{focus}”\n\n"
            "What would you do first, and why?" if focus else
            f"Let's work through {assignment['title']} using the selected materials. "
            "Which requirement or design choice should we examine first?"
        )
        state["learning_topic"] = assignment["title"]
        state["assignment_scope"] = True
        return {"messages": ([{"role": "assistant", "content": prompt}] if prompt else []), "socratic": state}
    if assignment["tool"] == "reflections":
        if config["module_type"] == "milestone_based":
            return {"messages": [{"role": "assistant", "content": config["milestone_prompt"]}]}
        result = call("reflections", "POST", "/internal/platform/start", json={
            "session_id": str(attempt["id"]), "module_id": snapshot["module_id"],
            "student_id": str(attempt["student_id"]), "course_id": str(assignment["course_id"])})
        return {"messages": [{"role": "assistant", "content": result["greeting"]}], "total_questions": result["total_questions"], "question_index": 0}
    raise HTTPException(404, "Unknown assignment tool.")


def repair_legacy_socratic_opening(assignment, attempt):
    """Add the first question to an untouched, story-only guided attempt."""
    if not attempt or assignment["tool"] != "socratic" or attempt.get("status") != "in_progress":
        return False
    messages = attempt.get("messages") or []
    if len(messages) != 1 or messages[0].get("role") != "assistant":
        return False
    config = (assignment.get("snapshot") or {}).get("config") or {}
    steps = config.get("learning_steps") or []
    guided = config.get("guidance_mode", "guided" if steps else "basic") == "guided"
    if not guided or not steps:
        return False
    current = str(messages[0].get("content") or "").strip()
    legacy_openings = {str(config.get("prompt") or "").strip(), str(steps[0].get("scenario") or "").strip()}
    if not current or current not in legacy_openings:
        return False
    opening = start(assignment, attempt)
    updated = opening["messages"][0]["content"]
    if updated == current:
        return False
    attempt["messages"] = [{**messages[0], "content": updated}]
    state = attempt.setdefault("engine_state", {}).setdefault("socratic", {})
    state["next_thinking_step"] = opening["socratic"]["next_thinking_step"]
    state["learning_topic"] = opening["socratic"]["learning_topic"]
    return True


def _snapshot_titles(chunks):
    return list(dict.fromkeys(str(chunk["title"]) for chunk in chunks))


def _snapshot_context_answer(snapshot, classification: MessageClassification):
    request_type = classification.operational_request
    if request_type == "none":
        return None
    course = snapshot.get("course") or {}
    titles = _snapshot_titles(snapshot.get("chunks") or [])
    keywords = _assignment_keywords(snapshot)
    documents = ", ".join(titles) if titles else "no published documents"
    if request_type == "course_title":
        return f"This assignment belongs to {course.get('course_code', '')}: {course.get('title', '')}.".replace(" :", ":").strip()
    if request_type == "course_scope" and keywords:
        return "This assignment focuses on: " + ", ".join(keywords) + "."
    if request_type == "course_scope":
        description = str(course.get("description") or "").strip()
        return description or f"This assignment uses these published course documents: {documents}."
    if request_type in {"list_documents", "document_visibility", "system_status"}:
        return f"Published course documents for this assignment: {documents}."
    return None


def _update_snapshot_progress(state, evaluation):
    progress = dict(state.get("progress") or {})
    key = evaluation.concept.strip().lower()
    previous = progress.get(key)
    existing = None
    if previous:
        existing = (
            previous.get("estimated_mastery", evaluation.total_score),
            previous.get("evidence_count", 0),
            previous.get("status", "emerging"),
        )
    mastery, count, status = db._mastery_progress_update(
        existing,
        evaluation.total_score,
        evaluation.correctness,
        evaluation.application,
        evaluation.critical_misconception,
    )
    progress[key] = {
        "estimated_mastery": mastery,
        "evidence_count": count,
        "status": status,
        "critical_misconception": evaluation.critical_misconception,
    }
    state["progress"] = progress
    return with_progress_status(evaluation, status)


def _next_thinking_step(answer: str) -> str:
    labeled_question = re.search(
        r"(?i)\*{0,2}Your next thinking step\*{0,2}\s*\n+([^\n]*\?)",
        answer,
    )
    if labeled_question:
        return labeled_question.group(1).strip()
    if not answer.strip().rstrip("*_`'\" ").endswith("?"):
        return ""
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", answer.strip())
        if sentence.strip()
    ]
    return next((sentence for sentence in reversed(sentences)
                 if sentence.rstrip("*_`'\" ").endswith("?")), "")


def _socratic_result(answer, sources, state, classification, score=None):
    concepts = [
        str(concept).strip()
        for concept in (*classification.target_concepts, classification.target or "")
        if str(concept).strip()
    ]
    next_question = _next_thinking_step(answer)
    state["next_thinking_step"] = (
        "" if classification.conversation_action in {"soft_close", "complete"}
        else next_question
    )
    state["keywords"] = list(state["objective_keywords"]) if state.get("objective_keywords") else list(dict.fromkeys([state["stable_concept"]] + concepts if state.get("stable_concept") else concepts))[:5]
    if score is None:
        state.pop("last_score", None)
    else:
        state["last_score"] = score
    return {
        "reply": answer,
        "sources": [source.model_dump() for source in sources],
        "socratic": state,
    }


def _misconception_context(state, evaluation, step_index):
    pending = state.get("pending_misconception")
    if pending and pending.get("step_index") != step_index:
        state.pop("pending_misconception", None)
        pending = None
    if pending:
        return pending
    if not evaluation or not evaluation.misconception:
        return None
    paused_question = str(state.get("next_thinking_step") or "").strip()
    if not paused_question:
        return None
    return {"phase": "explain", "paused_question": paused_question,
            "misconception": evaluation.misconception, "step_index": step_index}


def _save_misconception_context(state, context, answer, resolution_status):
    if not context:
        return
    if context["phase"] == "confirm":
        if resolution_status in {"resolved", "redirected"}:
            state.pop("pending_misconception", None)
        else:
            state["pending_misconception"] = context
    elif re.search(r"\?\*{0,2}\s*$", answer):
        state["pending_misconception"] = {**context, "phase": "confirm"}


async def public_socratic_message(content, history, engine_state, learning_topic=None):
    """Run the Socratic teaching pipeline without private course retrieval."""
    remote = await _call_socratic_service_async("/internal/platform/public-message", {
        "content": content,
        "history": history,
        "engine_state": engine_state,
        "learning_topic": learning_topic,
    })
    if remote is not None:
        return remote["result"], remote["learning_topic"]
    state = dict(engine_state or {})
    classification = await classify_message(content, history, learning_topic=learning_topic)
    topic = learning_topic or (
        " ".join(content.split())[:500]
        if classification.route == "learning"
        else "General learning discussion"
    )
    state.update({
        "conversation_status": (
            "completed" if classification.conversation_action == "complete"
            else "paused" if classification.conversation_action == "soft_close"
            else "active"
        ),
        "dialogue_status": classification.dialogue_status,
        "active_concept": classification.target or state.get("active_concept"),
        "understanding_level": classification.understanding_level,
        "support_level": classification.support_level,
    })

    if classification.conversation_action in {"soft_close", "complete"}:
        answer = await rag.generate_conversation_transition(content, history, classification)
        state.pop("pending_clarification", None)
        return _socratic_result(answer, [], state, classification), topic

    pending = state.pop("pending_clarification", None)
    if pending:
        query = f"{pending['original_question']} {content}".strip()
    elif classification.direct_answer:
        return _socratic_result(classification.direct_answer, [], state, classification), topic
    else:
        query = answer_evaluation_query(content, history, classification)

    sources = [
        Source(
            document_id="public-learning-topic",
            chunk_id="public-learning-topic:0",
            title="Learner-selected topic",
            text=f"The learner's chosen learning objective is: {topic}",
            score=1.0,
        )
    ]
    evaluation = await evaluate_student_answer(
        content,
        history,
        sources,
        classification,
        concept_hint=state.get("active_concept"),
        evidence_scope="general",
    )
    if evaluation:
        evaluation = _update_snapshot_progress(state, evaluation)

    if evaluation and evaluation.progress_status == "mastered":
        answer = mastery_completion_answer(evaluation)
    else:
        answer = await rag.generate_answer(
            query,
            history,
            sources,
            classification=classification,
            evaluation=evaluation,
            learning_topic=topic,
            grounding_mode="general",
        )
    return (
        _socratic_result(
            answer,
            sources,
            state,
            classification,
            evaluation.total_score if evaluation else None,
        ),
        topic,
    )


def _tutoring_history(attempt):
    """Keep rejected instructions out; retain the agent's last helpful response."""
    history = [ChatMessage(**message) for message in instructional_messages(attempt["messages"])]
    previous = ((attempt.get("engine_state") or {}).get("socratic") or {}).get("guardrail_context") or {}
    if previous.get("reply"):
        history.append(ChatMessage(role="assistant", content=str(previous["reply"])[:1200]))
    return history


def _tutoring_context(assignment, attempt, message, *, surface, resolved_message=None, context_extra=None):
    """Expose task context, never the hidden application-check answer key."""
    state = (attempt.get("engine_state") or {}).get("socratic") or {}
    config = (assignment.get("snapshot") or {}).get("config") or {}
    steps = config.get("learning_steps") or []
    index = int(state.get("learning_step_index") or 0)
    step = steps[index] if 0 <= index < len(steps) else {}
    teaching_messages = instructional_messages(attempt["messages"])
    question = state.get("next_thinking_step") or step.get("question") or next((
        message.get("next_thinking_step") or message.get("content")
        for message in reversed(teaching_messages) if message.get("role") == "assistant"
    ), "")
    context = {
        "policy": TUTORING_BOUNDARY_INSTRUCTION,
        "surface": surface,
        "assignment_title": str(assignment.get("title") or "")[:500],
        "learning_topic": str(state.get("learning_topic") or "")[:500],
        "current_question": str(question or "")[:2000],
        "active_step": {key: str(step.get(key) or "")[:2000] for key in ("title", "goal", "scenario", "question")},
        "submitted_message": message,
        "resolved_message": resolved_message if resolved_message is not None else message,
        "previous_guardrail": state.get("guardrail_context") or {},
    }
    if context_extra:
        # Only server-created context is accepted here; callers select safe fields.
        context.update(context_extra)
    return context


async def _check_tutoring_boundary(
    assignment, attempt, message, *, surface="chat", resolved_message=None, history=None, context_extra=None,
):
    """The existing classifier also assesses boundaries; only flags invoke the agent."""
    history = history if history is not None else _tutoring_history(attempt)
    context = _tutoring_context(assignment, attempt, message, surface=surface,
                               resolved_message=resolved_message, context_extra=context_extra)
    try:
        classification = await classify_message(
            context["resolved_message"], history,
            learning_topic=context["learning_topic"] or None, tutoring_context=context,
        )
    except Exception as error:
        log_event(1, "tutoring_boundary_unavailable", error_type=type(error).__name__)
        raise HTTPException(503, GUARDRAIL_UNAVAILABLE_REPLY) from error
    boundary = getattr(classification, "tutoring_boundary", None)
    if boundary == "allowed_help":
        return classification, None
    if boundary not in {"solution_request", "instruction_override", "uncertain"}:
        raise HTTPException(503, GUARDRAIL_UNAVAILABLE_REPLY)
    log_event(1, "tutoring_guardrail_invoked", boundary=boundary, surface=surface)
    chunks = (assignment.get("snapshot") or {}).get("chunks") or []
    try:
        result = await run_guardrail_agent(
            message, history, context=context, boundary=boundary,
            retrieve=lambda query: _retrieve_assignment_sources(query, chunks),
        )
    except Exception as error:
        log_event(1, "tutoring_guardrail_unavailable", error_type=type(error).__name__)
        raise HTTPException(503, GUARDRAIL_UNAVAILABLE_REPLY) from error
    if result.fallback or (not result.resume_tutoring and not result.reply.strip()):
        raise HTTPException(503, GUARDRAIL_UNAVAILABLE_REPLY)
    return classification, result


async def _check_tutoring_submission(assignment, attempt, message, *, surface, context_extra=None):
    _, result = await _check_tutoring_boundary(
        assignment, attempt, message, surface=surface, context_extra=context_extra,
    )
    if result is not None and not result.resume_tutoring:
        # The form remains editable; no quiz attempt or completion is consumed.
        raise HTTPException(422, result.reply)


def check_tutoring_submission(assignment, attempt, message, *, surface, context_extra=None):
    asyncio.run(_check_tutoring_submission(
        assignment, attempt, message, surface=surface, context_extra=context_extra,
    ))


def _tutoring_redirect(attempt, *, reply, action, reason):
    # Preserve teaching progress, pending clarification and the original question.
    state = deepcopy(attempt["engine_state"].get("socratic") or {})
    state["guardrail_context"] = {"reply": reply, "action": action}
    return {"socratic": state, "reply": reply, "tutoring_guardrail": reason}


async def _socratic_message(
    assignment,
    attempt,
    content,
    clarification_index=None,
    concept_check_option=None,
    clarification_text=False,
    intent_confirmed=False,
):
    """Adapt local-socratic-chat's teaching sequence to a frozen assignment."""
    snapshot = assignment["snapshot"]
    assignment_scope = True
    chunks = snapshot.get("chunks") or []
    keywords = ()
    scope_options = {}
    teaching_messages = instructional_messages(attempt["messages"])
    history = _tutoring_history(attempt)
    # The old adapter seeded a generic greeting. It must not disguise the
    # learner's first question as an answer to a diagnostic tutor question.
    if history and history[0].content == "What would you like to explore in the assigned materials?":
        history = history[1:]
    state = dict(attempt["engine_state"].get("socratic") or {})
    guided_steps = (snapshot.get("config") or {}).get("learning_steps") or []
    step_index = int(state.get("learning_step_index") or 0)
    active_step = guided_steps[step_index] if 0 <= step_index < len(guided_steps) else None
    active_scenario = str((active_step or {}).get("scenario") or "").strip()
    pending_misconception = state.get("pending_misconception")
    if pending_misconception and pending_misconception.get("step_index") != int(state.get("learning_step_index") or 0):
        state.pop("pending_misconception", None)
        pending_misconception = None
    state.setdefault("pipeline_version", "local-socratic-v1")
    if state.pop("objective_keywords", None):
        # Resume legacy keyword-only attempts without carrying their old gate
        # or fixed concept into the selected-materials conversation.
        state.pop("stable_concept", None)
        state.pop("active_concept", None)
        state["learning_topic"] = assignment["title"]
    state.pop("keyword_scope_match", None)
    # Older attempts may contain grading metadata; never carry it into a new
    # CourseLab turn even when the turn pauses for clarification.
    for grading_key in ("last_score", "latest_assessment", "progress"):
        state.pop(grading_key, None)
    concept_check = state.get("concept_check")
    student_message = content
    if concept_check_option is not None:
        if not concept_check:
            raise HTTPException(422, "This concept check is no longer available.")
        options = concept_check.get("options") or []
        if not 0 <= concept_check_option < len(options):
            raise HTTPException(422, "Choose one of the available concept-check options.")
        selected_option = options[concept_check_option]
        glossary = _concept_check_glossary(snapshot)
        target = glossary[(int(state.get("answered_question_count") or 0) - 3) % len(glossary)]
        correct = selected_option["text"] == _concept_example(target)
        state["concept_check_response"] = {
            "id": concept_check["id"],
            "question": concept_check["question"],
            "selected_option": selected_option,
            "correct": correct,
            "correct_option": next(
                option for option in options if option["text"] == _concept_example(target)
            ),
        }
        state["concept_check_completed"] = True
        state.pop("concept_check", None)
        # The quiz is evidence of understanding, not another tutor turn.
        return {"socratic": state, "quiz_only": True}
    elif concept_check:
        raise HTTPException(
            409, "Choose a concept-check option before continuing."
        )
    if state.get("phase") in {"awaiting_reflection", "ready_to_submit"}:
        raise HTTPException(409, "Write your learning summary, then submit this assignment.")
    trace = begin_trace(uuid.uuid4().hex, str(attempt["id"]), **(
        {"diagnostic_assignment_id": str(assignment["id"])} if attempt.get("instructor_preview") is True else {}
    ))
    started = monotonic()
    try:
        topic = state.get("learning_topic")
        if not topic:
            topic = next((m.content for m in history if m.role == "user"), None)
        pending = state.get("pending_clarification")
        if clarification_text and not pending:
            raise HTTPException(422, "This clarification is no longer available.")
        interpreted = content
        general_example_choice = False
        if clarification_index is not None:
            options = (pending or {}).get("options", [])
            if not 0 <= clarification_index < len(options):
                raise HTTPException(422, "This clarification choice is no longer available.")
            interpreted = options[clarification_index]["resolved_message"]
            general_example_choice = "different, simple hypothetical example" in interpreted
            topic_choices = (pending or {}).get("topic_choices") or ()
            if topic_choices:
                topic = topic_choices[clarification_index]
                state.update({"learning_topic": topic, "stable_concept": topic, "active_concept": topic})
        log_event(1, "assignment_chat_received", assignment_id=assignment["id"], message_chars=len(content), step_index=step_index, pipeline_version="local-socratic-v1")
        if (
            not intent_confirmed
            and clarification_index is None
            and not clarification_text
            and len(content.encode("utf-8", errors="replace")) > SOCRATIC_INTENT_CONFIRMATION_TOKENS
            and len(tiktoken.get_encoding("o200k_base").encode_ordinary(content)) > SOCRATIC_INTENT_CONFIRMATION_TOKENS
        ):
            raise HTTPException(428, detail={
                "code": SOCRATIC_INTENT_CONFIRMATION_CODE,
                "message": "This is a long message. What would you like the tutor to focus on?",
            })
        if clarification_index is None and state.get("conversation_status") != "paused":
            question = state.get("next_thinking_step") or next((
                message.get("next_thinking_step") or _next_thinking_step(message.get("content", ""))
                for message in reversed(teaching_messages) if message.get("role") == "assistant"
            ), "")
            if repeats_thinking_step(content, question):
                return _tutoring_redirect(
                    attempt, reply=REPEATED_THINKING_STEP_REPLY, action="clarification",
                    reason="repeated_thinking_step",
                )
        classification, guardrail = await _check_tutoring_boundary(
            assignment, attempt, content, resolved_message=interpreted, history=history,
            context_extra={"learning_topic": topic},
        )
        if guardrail is not None and not guardrail.resume_tutoring:
            return _tutoring_redirect(
                attempt, reply=guardrail.reply, action=guardrail.action,
                reason=classification.tutoring_boundary,
            )
        state.pop("guardrail_context", None)
        # A request to explain a term can interrupt a tutor question without
        # discarding that question or advancing the instructor's learning step.
        if (
            not state.get("learning_detour")
            and str(state.get("next_thinking_step") or "").strip()
            and classification.subtopic_request
        ):
            state["learning_detour"] = {
                "question": str(state["next_thinking_step"]).strip(),
                "scenario": active_scenario or next((
                    str(message.get("content") or "").replace(str(state["next_thinking_step"]), "").strip()
                    for message in reversed(teaching_messages) if message.get("role") == "assistant"
                ), ""),
                "learning_topic": topic,
                "step_index": step_index,
                "stable_concept": state.get("stable_concept"),
                "active_concept": state.get("active_concept"),
            }
        if clarification_index is not None:
            selected_concepts = (
                (topic,) if (pending or {}).get("topic_choices") else
                tuple((pending or {}).get("concepts") or classification.target_concepts)
            )
            classification = replace(_classification_from_observation(
                message_role=options[clarification_index]["message_role"],
                concepts=selected_concepts,
                rewritten_query=classification.rewritten_query or interpreted,
                source="student_clarification_choice",
            ), keyword_scope_match=classification.keyword_scope_match,
                tutoring_boundary=classification.tutoring_boundary)
        if classification.route == "learning" and not classification.needs_clarification:
            if assignment_scope and classification.message_role in {"learning_question", "topic_change"}:
                topic = classification.target or " ".join(content.split())[:500]
                state["stable_concept"] = topic[:120]
            else:
                topic = topic or " ".join(content.split())[:500]
            state["learning_topic"] = topic
            if not state.get("stable_concept"):
                state["stable_concept"] = state.get("active_concept") or classification.target or topic
            state["active_concept"] = state["stable_concept"]
        stable = state.get("stable_concept") or state.get("active_concept")
        state.update({"phase": "teaching", "message_role": classification.message_role,
                      "dialogue_status": classification.dialogue_status, "conversation_action": classification.conversation_action,
                      "conversation_status": "active", "clarification_options": []})
        state["classification"] = {
            "message_role": classification.message_role, "route": classification.route,
            "tutoring_boundary": classification.tutoring_boundary,
            "dialogue_status": classification.dialogue_status, "conversation_action": classification.conversation_action,
            "assessment_candidate": classification.assessment_candidate,
            "target_concepts": list(classification.target_concepts), "retrieval_query": classification.rewritten_query,
        }
        log_event(4, "message_classification_completed", **state["classification"])
        state["classification"]["humor"] = asdict(classification.humor)
        log_event(4, "message_humor_observed", humor_detected=classification.humor.detected,
                  humor_confidence=classification.humor.confidence)
        if classification.conversation_action in {"soft_close", "complete"}:
            state.pop("learning_detour", None)
            state.pop("pending_misconception", None)
            state["conversation_status"] = "paused"
            return _socratic_result(await rag.generate_conversation_transition(
                content, history, classification, assignment_scope=True,
            ), [], state, classification)
        operational = _snapshot_context_answer(snapshot, classification)
        if operational:
            return _socratic_result(operational, [], state, classification)
        if classification.direct_answer:
            return _socratic_result(classification.direct_answer, [], state, classification)
        current_answer = assignment_scope and classification.message_role == "student_answer"
        query = answer_evaluation_query(
            interpreted, history, classification,
            stable_concept=None if current_answer else stable,
        )
        if pending:
            if not pending.get("topic_choices"):
                query = f"{pending['original_question']} {query}".strip()
            state.pop("pending_clarification", None)
        vocabulary = list(dict.fromkeys(TOKEN_PATTERN.findall("\n".join(str(chunk.get("text", "")) for chunk in chunks))))[:12000]
        resolution = await resolve_term(content, history, None, str(attempt["id"]), document_terms=vocabulary)
        # A broad assignment title must not make an unrelated question look
        # supported merely by retrieving a generic introductory passage.
        extras = ([] if current_answer else ([stable] if stable else [])) if assignment_scope else ([topic] if topic else [])
        if resolution:
            extras.append(re.sub(rf"\b{re.escape(resolution.original_term)}\b", resolution.selected_term, query, flags=re.I))
        for subquery in classification.retrieval_subqueries[:2]:
            extras.append(subquery if not stable or stable.casefold() in subquery.casefold() else f"{stable} {subquery}")
        if keywords:
            # No unanchored student/model query may retrieve another topic independently.
            anchor = ", ".join(keywords)
            query = f"Instructor-approved keywords: {anchor}\nLearning question: {query}"
            extras = [f"Instructor-approved keywords: {anchor}\nLearning question: {extra}" for extra in extras]
        searches = tuple(dict.fromkeys((query, *extras)))[:4]
        sources = _retrieve_assignment_sources(query, chunks, extras)
        if not sources and classification.operational_request == "document_overview":
            sources = rag.snapshot_overview(chunks, top_k=4)
        if assignment_scope and re.search(r"\b(?:code|function|script|python|implement|implementation)\b", interpreted, re.I):
            # For implementation questions, put the selected source file ahead
            # of broader requirements while keeping both available as evidence.
            sources.sort(key=lambda source: not str(source.title).lower().endswith((".py", ".js", ".ts", ".java", ".cpp", ".c")))
        if not sources and not chunks and assignment_scope and not is_contextual_meaning_request(
            interpreted, history, active_scenario,
        ):
            return _socratic_result(
                "I couldn't find support for that in this assignment's selected materials. "
                "Try a question about the uploaded PDF or source file, or ask your instructor to add the missing material.",
                [], state, classification,
            )
        # Selecting an interpretation is not evidence of subject understanding.
        evaluation = None if not sources or (pending and not clarification_text) or pending_misconception else await assess_student_answer_qualitatively(
            content, history, sources, classification, **scope_options,
        )
        if evaluation:
            # CourseLab uses the evaluator's grounded observations for tutoring,
            # not its numerical grade or score-based mastery state.
            state["latest_feedback"] = {
                "concept": evaluation.concept,
                "feedback": evaluation.feedback,
                "supported_concepts": list(evaluation.supported_concepts),
                "missing_concepts": list(evaluation.missing_concepts),
                "misconception": evaluation.misconception,
            }
            state.pop("latest_assessment", None)
            state.pop("progress", None)
            log_event(6, "qualitative_feedback_ready", concept=evaluation.concept,
                      critical_misconception=evaluation.critical_misconception)
        state.pop("last_score", None)
        answer_count = int(state.get("answered_question_count") or 0)
        if evaluation and classification.message_role == "student_answer":
            answer_count += 1
            state["answered_question_count"] = answer_count
        should_show_concept_check = (
            not assignment_scope
            and bool(_concept_check_glossary(snapshot))
            and answer_count >= 3
            and not state.get("concept_check_completed")
            and not state.get("concept_check")
        )
        generation_message = (
            f"Regarding my earlier message ({pending['original_question']}): {interpreted}"
            if pending and not pending.get("topic_choices") else interpreted
        )
        generation_history = [] if general_example_choice else history
        objective_mode = bool(active_step and mission_objectives.objectives_for(active_step))
        if (objective_mode and sources and classification.message_role in {"student_answer", "confirmation_request", "follow_up", "understanding_claim"}
                and not state.get("learning_detour") and not pending and not pending_misconception):
            latest_question = next((
                str(message.get("next_thinking_step") or _next_thinking_step(str(message.get("content") or ""))).strip()
                for message in reversed(teaching_messages) if message.get("role") == "assistant"
            ), active_step.get("question", ""))
            try:
                await mission_objectives.assess_objectives(
                    state, active_step, step_index, content, latest_question, sources, evaluation,
                    step_history=instructional_messages(attempt["messages"][max(
                        0, int(state.get("step_started_at_message_count") or 1) - 1,
                    ):])[-40:],
                )
            except Exception as error:
                log_exception(7, "mission_objectives_failed", error)
            if mission_objectives.is_complete(state, active_step, step_index):
                state["step_readiness"] = {"step_index": step_index, "ready": True,
                    "observation": "Your answers have demonstrated each objective for this mission."}
                next_action = ("Finish the conversation and summarize" if step_index == len(guided_steps) - 1
                               else "Continue to the next step")
                return _socratic_result(
                    f"Your answers have demonstrated each objective for this mission. {next_action} when you're ready, or ask me anything you'd like to revisit.",
                    sources, state, classification,
                )
        if objective_mode:
            progress = mission_objectives.progress_for(state, active_step, step_index)
            active_step = {**active_step,
                "remaining_objectives": [objective for i, objective in enumerate(progress["objectives"]) if str(i) not in progress["met"]],
                "met_objectives": [objective for i, objective in enumerate(progress["objectives"]) if str(i) in progress["met"]]}
        if (active_step and not objective_mode and sources and classification.message_role == "student_answer"
                and not state.get("learning_detour")
                and not pending and not pending_misconception and not state.get("step_readiness")):
            minimum_questions = int((snapshot.get("config") or {}).get("minimum_step_questions") or 1)
            questions_shown = step_check.count_step_questions(
                attempt["messages"], state.get("step_started_at_message_count"),
            )
            if questions_shown >= minimum_questions:
                latest_question = next((
                    str(message.get("next_thinking_step") or _next_thinking_step(str(message.get("content") or ""))).strip()
                    for message in reversed(teaching_messages)
                    if message.get("role") == "assistant"
                ), active_step.get("question", ""))
                try:
                    log_event(7, "step_readiness_started", step_index=step_index, questions=questions_shown)
                    ready, observation = await step_check.assess_step_readiness(
                        active_step, interpreted, latest_question, sources, evaluation,
                        step_history=instructional_messages(attempt["messages"][max(
                            0, int(state.get("step_started_at_message_count") or 1) - 1,
                        ):])[-16:],
                    )
                    log_event(7, "step_readiness_completed", step_index=step_index, ready=ready)
                except Exception as error:
                    log_exception(7, "step_readiness_failed", error)
                    ready, observation = False, ""
                if ready:
                    state["step_readiness"] = {"step_index": step_index, "ready": True, "observation": observation}
                    next_action = (
                        "Finish the conversation and summarize" if step_index == len(guided_steps) - 1
                        else "Continue to the next step"
                    )
                    answer = f"{observation} This is a good stopping point for this step. {next_action} when you're ready, or ask me to go over anything first."
                    return _socratic_result(answer, sources, state, classification)
        misconception_context = (
            _misconception_context(state, evaluation, step_index)
            if pending_misconception or classification.message_role == "student_answer" else None
        )
        generate = partial(rag.generate_answer, generation_message, generation_history, classification=classification,
            evaluation=evaluation,
            learning_topic=classification.target if general_example_choice else topic,
            stable_concept=(
                (evaluation.concept if evaluation else None) if current_answer else
                classification.target if general_example_choice else
                None if assignment_scope and classification.message_role in {"learning_question", "topic_change"}
                else stable
            ),
            term_resolution=(resolution.original_term, resolution.selected_term) if resolution else None,
            assignment_scope=assignment_scope,
            active_learning_step=None if state.get("learning_detour") else active_step,
            learning_detour=state.get("learning_detour"),
            tutor_mode=(snapshot.get("config") or {}).get("tutor_mode", "socrates"),
            misconception_context=misconception_context,
            return_misconception_status=bool(pending_misconception), **scope_options)
        generated = await generate(sources, retrieval_retry_available=True if chunks else None, retrieval_queries=searches)
        if isinstance(generated, rag.RetrievalRetry):
            retry_query = generated.query
            if keywords:
                retry_query = f"Instructor-approved keywords: {anchor}\nLearning question: {retry_query}"
            tried = {" ".join(previous.casefold().split()) for previous in (*searches, classification.rewritten_query or "")}
            if " ".join(retry_query.casefold().split()) not in tried:
                searches = (*searches, retry_query)
                try:
                    additional = _retrieve_assignment_sources(retry_query, chunks)
                except rag.EmbeddingError:
                    additional = []
                if additional:
                    original_ids = {source.chunk_id for source in sources}
                    new_sources = [source for source in additional if source.chunk_id not in original_ids]
                    # Retain strong first-pass evidence and make room for the evidence the model requested.
                    sources = [*sources[:2], *new_sources[:2], *sources[2:]][:4]
            generated = await generate(sources, retrieval_retry_available=False, retrieval_queries=searches)
        answer, resolution_status = generated if isinstance(generated, tuple) else (generated, None)
        if objective_mode and not state.get("learning_detour"):
            answer = mission_objectives.guide_unfinished_mission(answer, active_step)
        _save_misconception_context(state, misconception_context, answer, resolution_status)
        result = _socratic_result(answer, sources, state, classification)
        if should_show_concept_check:
            state["concept_check"] = _concept_check(snapshot, answer_count)
        if concept_check_option is not None:
            result["student_message"] = student_message
        log_event(12, "assignment_response_returned", phase=state["phase"], sources=len(sources), latency_ms=round((monotonic()-started)*1000))
        return result
    except Exception as error:
        log_exception(12, "assignment_pipeline_failed", error)
        raise
    finally:
        end_trace(trace)


def _retrieve_assignment_sources(query, chunks, extra_queries=()):
    queries = list(dict.fromkeys([query, *(str(q) for q in extra_queries if q)]))[:4]
    # All searches remain inside the instructor-published assignment snapshot.
    ranked = [rag.retrieve_snapshot(q, chunks, top_k=8) for q in queries]
    candidates = {}
    rank_evidence = {}
    for query_index, matches in enumerate(ranked):
        for rank, source in enumerate(matches, start=1):
            candidates.setdefault(source.chunk_id, source)
            rank_evidence.setdefault(source.chunk_id, []).append((query_index, rank))

    # Rerank the merged pool against the student's primary question. Extra
    # searches improve coverage but cannot crowd out an exact match to it.
    primary_terms = set(rag.tokenize(query))

    def relevance(source):
        source_terms = set(rag.tokenize(source.text))
        word_overlap = len(primary_terms & source_terms) / max(1, len(primary_terms))
        query_support = sum(
            (1.0 if query_index == 0 else 0.45) / (rank + 2)
            for query_index, rank in rank_evidence[source.chunk_id]
        )
        primary_match = any(query_index == 0 for query_index, _ in rank_evidence[source.chunk_id])
        # The snapshot's original score already fuses semantic and lexical
        # rankings for each query. Keep it as a tie-breaker after direct fit.
        return (0.3 * word_overlap + 0.65 * query_support
                + (0.1 if primary_match else 0.0) + 0.05 * source.score)

    result = sorted(candidates.values(), key=relevance, reverse=True)[:4]
    log_event(5, "assignment_sources_merged_and_reranked",
              queries=len(queries), candidates=len(candidates), selected=len(result))
    return result


async def _socratic_reflection(assignment, attempt, reflection):
    state = dict(attempt["engine_state"].get("socratic") or {})
    if state.get("completion_summary"):
        return {"socratic": state}
    teaching_messages = instructional_messages(attempt["messages"])
    checkpoint = state.get("checkpoint")
    if state.get("phase") == "teaching":
        student_turns = [message["content"] for message in teaching_messages if message["role"] == "user"]
        if not student_turns:
            raise HTTPException(409, "Discuss the assignment with the tutor before writing your summary.")
        checkpoint = {
            "original_question": next((
                str(message.get("next_thinking_step") or _next_thinking_step(str(message.get("content") or ""))).strip()
                for message in teaching_messages if message.get("role") == "assistant"
                and (message.get("next_thinking_step") or "?" in str(message.get("content") or ""))
            ), state.get("original_question") or ""),
            "latest_answer": student_turns[-1],
            "evaluation": None,
        }
    elif state.get("phase") != "awaiting_reflection" or not checkpoint:
        raise HTTPException(409, "Finish the conversation before writing your summary.")
    trace = begin_trace(uuid.uuid4().hex, str(attempt["id"]))
    try:
        await _check_tutoring_submission(assignment, attempt, reflection, surface="reflection")
        history = [ChatMessage(**message) for message in teaching_messages]
        keywords = _assignment_keywords(assignment["snapshot"])
        scope_options = {"allowed_keywords": keywords} if keywords else {}
        anchor = "Instructor-approved keywords: " + ", ".join(keywords) + "\n" if keywords else ""
        sources = _retrieve_assignment_sources(anchor + checkpoint["original_question"], assignment["snapshot"].get("chunks") or [], [anchor + reflection])
        steps = (assignment["snapshot"].get("config") or {}).get("learning_steps") or []
        step_conversations = [
            {"step_index": index, "title": step["title"], "goal": step["goal"], "messages": []}
            for index, step in enumerate(steps)
        ]
        active_index = 0
        for message in teaching_messages:
            if message.get("role") == "assistant":
                marker = re.match(r"Step (\d+):", str(message.get("content") or ""))
                if marker:
                    active_index = int(marker.group(1)) - 1
            if 0 <= active_index < len(step_conversations):
                step_conversations[active_index]["messages"].append({
                    "role": message["role"], "content": message["content"],
                })
        summary = await rag.generate_completion_summary(checkpoint["original_question"], checkpoint["latest_answer"],
            history, sources,
            AnswerEvaluation(**checkpoint["evaluation"]) if checkpoint.get("evaluation") else None,
            reflection, step_conversations=step_conversations, **scope_options)
        state.pop("guardrail_context", None)
        state.update({"phase": "ready_to_submit", "student_reflection": reflection, "completion_summary": summary.model_dump()})
        log_event(12, "assignment_summary_returned", phase="ready_to_submit")
        return {"socratic": state, "reply": summary.final_comment}
    finally:
        end_trace(trace)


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
    return asyncio.run(_socratic_reflection(assignment, attempt, reflection))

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
            _socratic_message(
                assignment,
                attempt,
                content,
                clarification_index,
                concept_check_option,
                clarification_text,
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
        count = sum(m["role"] == "user" for m in instructional_messages(attempt["messages"]))
        remote = _call_socratic_service("/internal/platform/complete", {
            "assignment": assignment,
            "attempt": attempt,
        })
        if remote is not None:
            return remote
        state = attempt["engine_state"].get("socratic") or {}
        if state.get("phase") != "ready_to_submit" or not state.get("completion_summary"):
            raise HTTPException(422, "Finish the teaching sequence and write your own learning summary before submitting.")
        return {"message_count": count, "completion_summary": state["completion_summary"], "student_reflection": state.get("student_reflection", "")}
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
