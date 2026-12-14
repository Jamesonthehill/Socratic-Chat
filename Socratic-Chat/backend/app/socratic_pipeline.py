"""Objective-based Socratic assignment workflow.

Read run_turn() for the execution order: load task -> classify/screen -> retrieve
-> evaluate feedback and objectives once -> complete or generate -> return state.
The platform owns authentication, transport, locking, and database persistence.
"""
import re
from copy import deepcopy
from functools import partial

import tiktoken
from fastapi import HTTPException

from app.storage import db
from app import mission_objectives, rag
from app.answer_evaluation import QualitativeFeedback, answer_evaluation_query, eligible_for_evaluation, evaluate_turn
from app.classifier import ASSISTANCE_BOUNDARIES, DEFINITION_REQUEST_PATTERN, classify_message
from app.monitoring.chat_progress import emit_chat_progress
from app.monitoring.pipeline_diagnostics import record_pipeline_decision
from app.schemas import ChatMessage, normalize_conversation_action
from platform_app.schemas import current_socratic_config
from app.term_resolution import TOKEN_PATTERN, resolve_term
from app.tutoring_guardrails import (
    GUARDRAIL_UNAVAILABLE_REPLY, REPEATED_THINKING_STEP_REPLY,
    TUTORING_BOUNDARY_INSTRUCTION, instructional_messages, repeats_thinking_step,
    run_guardrail_agent,
)

MAX_INITIAL_SEARCHES = 4
INTENT_CONFIRMATION_TOKENS = 2_048
INTENT_CONFIRMATION_CODE = "socratic_intent_confirmation"
OBJECTIVES_REQUIRED = (
    "This Socratic assignment needs learning tasks with explicit objectives. "
    "Ask your instructor to add objectives in Edit settings before continuing."
)


def require_objectives(config, *, status_code=409):
    """Retire basic/objective-free execution without deleting historical data."""
    steps = config.get("learning_steps") or []
    if config.get("guidance_mode", "guided" if steps else "basic") != "guided" or not steps:
        raise HTTPException(status_code, OBJECTIVES_REQUIRED)
    if any(not mission_objectives.objectives_for(step) for step in steps):
        raise HTTPException(status_code, OBJECTIVES_REQUIRED)
    return steps


def publish_snapshot(assignment):
    config = current_socratic_config(assignment["config"])
    files = db.list_rag_files(course_id=str(assignment["course_id"]))
    allowed = {str(f["document_id"]) for f in files if f.get("document_id")}
    chosen = set(config["document_ids"])
    if files and not allowed:
        raise HTTPException(422, "Your course files were uploaded but have not been indexed. Check the embedding service and reprocess the files before publishing.")
    if not chosen or not chosen.issubset(allowed):
        raise HTTPException(422, "Select indexed assignment materials from this course before publishing. Canvas hyperlinks alone are not indexed.")
    require_objectives(config, status_code=422)
    chunks = db.snapshot_document_chunks(str(assignment["course_id"]), sorted(chosen))
    if chosen - {c["document_id"] for c in chunks}:
        raise HTTPException(422, "Some course materials have no indexed content. Re-upload them before publishing.")
    by_chunk = {str(chunk["chunk_id"]): " ".join(str(chunk["text"]).split()) for chunk in chunks}
    for step in config["learning_steps"]:
        if not step.get("source_chunk_id") and not step.get("evidence_quote"):
            continue
        if " ".join(str(step.get("evidence_quote") or "").split()) not in by_chunk.get(str(step.get("source_chunk_id")), ""):
            raise HTTPException(422, "A learning step no longer matches the selected indexed documents. Regenerate the setup.")
    course = db.get_course(str(assignment["course_id"])) or {}
    return {
        "config": {**config, "scope_mode": "assignment", "learning_steps": config["learning_steps"]},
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

def start(assignment):
    """Build the opening messages and state for a Socratic assignment."""
    snapshot = assignment["snapshot"]
    config = snapshot["config"]
    require_objectives(config)
    prompt = config.get("prompt", "").strip()
    state = {"pipeline_version": "objective-turn-v2", "phase": "teaching", "learning_topic": prompt or None}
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


def repair_opening(assignment, attempt):
    """Add the first question to an untouched, story-only guided attempt."""
    if not attempt or assignment["tool"] != "socratic" or attempt.get("status") != "in_progress":
        return False
    messages = attempt.get("messages") or []
    if len(messages) != 1 or messages[0].get("role") != "assistant":
        return False
    config = (assignment.get("snapshot") or {}).get("config") or {}
    steps = config.get("learning_steps") or []
    guided = config.get("guidance_mode", "guided" if steps else "basic") == "guided"
    if not guided or not steps or any(not mission_objectives.objectives_for(step) for step in steps):
        return False
    current = str(messages[0].get("content") or "").strip()
    legacy_openings = {str(config.get("prompt") or "").strip(), str(steps[0].get("scenario") or "").strip()}
    if not current or current not in legacy_openings:
        return False
    opening = start(assignment)
    updated = opening["messages"][0]["content"]
    if updated == current:
        return False
    attempt["messages"] = [{**messages[0], "content": updated}]
    state = attempt.setdefault("engine_state", {}).setdefault("socratic", {})
    state["next_thinking_step"] = opening["socratic"]["next_thinking_step"]
    state["learning_topic"] = opening["socratic"]["learning_topic"]
    return True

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

# Decomposed queries belong to one live search and must never be restored from a previous turn.
RETIRED_TURN_FIELDS = frozenset({
    "message_role", "route", "operational_request", "retrieval_subqueries",
    "assessment_candidate", "keyword_scope_match", "humor", "has_substantive_claim",
    "needs_clarification", "clarification_question", "clarification_options",
    "pending_clarification", "concept_check", "objective_keywords", "last_score",
    "latest_assessment", "progress", "wants_to_continue", "confidence",
    "understanding_level", "question_type", "conversation_state", "support_level",
    "student_claim", "direct_answer",
})
CURRENT_CLASSIFICATION_FIELDS = frozenset({
    "conversation_action", "dialogue_status", "assistance_boundary", "target_concepts",
    "retrieval_query", "subtopic_request", "source",
})
LEGACY_DIALOGUE_STATUSES = {
    "administrative_request": "requesting_support",
    "requesting_answer": "requesting_support",
    "requesting_confirmation": "requesting_verification",
    "claiming_understanding": "requesting_verification",
}


def _discard_legacy_classification_fields(state):
    """Upgrade saved turn metadata while preserving objective evidence and metrics."""
    for key in RETIRED_TURN_FIELDS:
        state.pop(key, None)
    if isinstance(state.get("classification"), dict):
        state["classification"] = dict(state["classification"])
    for record in (state, state.get("classification")):
        if not isinstance(record, dict):
            continue
        if "conversation_action" in record:
            action = normalize_conversation_action(record["conversation_action"])
            if action is None:
                record.pop("conversation_action", None)
            else:
                record["conversation_action"] = action
        if "assistance_boundary" in record and record["assistance_boundary"] not in ASSISTANCE_BOUNDARIES:
            record.pop("assistance_boundary", None)
        if isinstance(record.get("dialogue_status"), str):
            record["dialogue_status"] = LEGACY_DIALOGUE_STATUSES.get(
                record["dialogue_status"], record["dialogue_status"],
            )
    if isinstance(state.get("classification"), dict):
        state["classification"] = {
            key: value for key, value in state["classification"].items()
            if key in CURRENT_CLASSIFICATION_FIELDS
        }
    else:
        state.pop("classification", None)

def _socratic_result(answer, sources, state, classification):
    concepts = [
        str(concept).strip()
        for concept in (*classification.target_concepts, classification.target or "")
        if str(concept).strip()
    ]
    next_question = _next_thinking_step(answer)
    state["next_thinking_step"] = (
        "" if classification.conversation_action == "complete"
        else next_question
    )
    state["keywords"] = list(dict.fromkeys([state["stable_concept"]] + concepts if state.get("stable_concept") else concepts))[:5]
    state.pop("last_score", None)
    _discard_legacy_classification_fields(state)
    if isinstance(state.get("classification"), dict):
        state["classification"]["dialogue_status"] = classification.dialogue_status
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

# [G1 / G9] Study entry for LLM-based request grouping. run_turn() and the
# submission-boundary helper call here; classify_message() returns its checked
# object here before this function decides whether guardrail review is needed.
async def _check_tutoring_boundary(
    assignment, attempt, message, *, surface="chat", resolved_message=None, history=None, context_extra=None,
):
    """The existing classifier also assesses boundaries; only flags invoke the agent."""
    history = history if history is not None else _tutoring_history(attempt)
    context = _tutoring_context(assignment, attempt, message, surface=surface,
                               resolved_message=resolved_message, context_extra=context_extra)
    # [G1 -> G2] Await classifier.classify_message(). Follow [G2]-[G8] in classifier.py
    # and [G4] in llm_client.py; the returned object is assigned to classification.
    try:
        classification = await classify_message(
            context["resolved_message"], history,
            learning_topic=context["learning_topic"] or None, tutoring_context=context,
        )
    except Exception as error:
        raise HTTPException(503, GUARDRAIL_UNAVAILABLE_REPLY) from error
    record_pipeline_decision("validated_classification", {
        "conversation_action": classification.conversation_action,
        "dialogue_status": classification.dialogue_status,
        "assistance_boundary": classification.assistance_boundary,
        "target_concepts": list(classification.target_concepts),
        "retrieval_query": classification.rewritten_query,
        "subtopic_request": classification.subtopic_request,
        "source": classification.source,
    })
    # [G9] Request grouping has returned; this reads the checked boundary locally.
    # allowed_help continues. Other valid groups invoke the separate guardrail agent.
    # If the grouping/guardrail check fails, the handler returns 503 instead of guessing.
    boundary = getattr(classification, "assistance_boundary", None)
    if boundary == "allowed_help":
        return classification, None
    if boundary not in {"solution_request", "instruction_override", "uncertain"}:
        raise HTTPException(503, GUARDRAIL_UNAVAILABLE_REPLY)
    chunks = (assignment.get("snapshot") or {}).get("chunks") or []
    try:
        result = await run_guardrail_agent(
            message, history, context=context, boundary=boundary,
            retrieve=lambda query: _retrieve_assignment_sources(query, chunks),
        )
    except Exception as error:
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

def _tutoring_redirect(attempt, *, reply, action, reason):
    # Preserve teaching progress, pending clarification and the original question.
    state = deepcopy(attempt["engine_state"].get("socratic") or {})
    _discard_legacy_classification_fields(state)
    state["guardrail_context"] = {"reply": reply, "action": action}
    return {"socratic": state, "reply": reply, "tutoring_guardrail": reason}

def _retrieve_assignment_sources(query, chunks, extra_queries=()):
    queries = list(dict.fromkeys([query, *(str(q) for q in extra_queries if q)]))[:MAX_INITIAL_SEARCHES]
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
    emit_chat_progress("assignment_sources_merged_and_reranked")
    return result

async def run_turn(assignment, attempt, content, *, clarification_index=None,
                   concept_check_option=None, clarification_text=False, intent_confirmed=False):
    """Run one supported assignment turn; every model stage appears in order here."""
    # 1. Load the published task and saved conversation.
    snapshot = assignment["snapshot"]
    steps = require_objectives(snapshot.get("config") or {})
    state = deepcopy((attempt.get("engine_state") or {}).get("socratic") or {})
    index = int(state.get("learning_step_index") or 0)
    if not 0 <= index < len(steps):
        raise HTTPException(409, "The saved learning task is unavailable. Reopen this assignment.")
    step = steps[index]
    if clarification_index is not None or concept_check_option is not None:
        raise HTTPException(410, "The older option-based checks are retired. Send your own reasoning in the conversation.")
    if state.get("phase") in {"awaiting_reflection", "ready_to_submit"}:
        raise HTTPException(409, "Write your learning summary, then submit this assignment.")
    _discard_legacy_classification_fields(state)
    history = _tutoring_history(attempt)
    teaching_messages = instructional_messages(attempt["messages"])
    chunks = snapshot.get("chunks") or []
    scenario = str(step.get("scenario") or "").strip()
    topic = state.get("learning_topic") or step["title"]
    if (state.get("pending_misconception") or {}).get("step_index", index) != index:
        state.pop("pending_misconception", None)
    pending_misconception = state.get("pending_misconception")
    state["pipeline_version"] = "objective-turn-v2"
    emit_chat_progress("assignment_chat_received")
    if (not intent_confirmed and len(content.encode("utf-8", errors="replace")) > INTENT_CONFIRMATION_TOKENS
            and len(tiktoken.get_encoding("o200k_base").encode_ordinary(content)) > INTENT_CONFIRMATION_TOKENS):
        raise HTTPException(428, detail={"code": INTENT_CONFIRMATION_CODE,
            "message": "This is a long message. What would you like the guide to focus on?"})
    question = state.get("next_thinking_step") or next((
        message.get("next_thinking_step") or _next_thinking_step(message.get("content", ""))
        for message in reversed(teaching_messages) if message.get("role") == "assistant"
    ), "")
    if state.get("conversation_status") != "paused" and repeats_thinking_step(content, question):
        return _tutoring_redirect(attempt, reply=REPEATED_THINKING_STEP_REPLY,
                                  action="clarification", reason="repeated_thinking_step")

    # 2. [G1] Group the request and screen its assistance boundary in one model request.
    # The helper returns (classification, guardrail); no student reply has been
    # generated on the ordinary allowed-help path yet. Retrieval follows below.
    classification, guardrail = await _check_tutoring_boundary(
        assignment, attempt, content, history=history, context_extra={"learning_topic": topic},
    )
    if guardrail is not None and not guardrail.resume_tutoring:
        return _tutoring_redirect(attempt, reply=guardrail.reply, action=guardrail.action,
                                  reason=classification.assistance_boundary)
    state.pop("guardrail_context", None)
    # [G9 -> next stage] Use the checked action to manage topic/detour state and
    # later select evaluation and teaching instructions. Reading it is not a model call.
    action = classification.conversation_action
    if classification.subtopic_request and question and not state.get("learning_detour"):
        state["learning_detour"] = {"question": question, "scenario": scenario or next((
            str(message.get("content") or "").replace(question, "").strip()
            for message in reversed(teaching_messages) if message.get("role") == "assistant"
        ), ""), "learning_topic": topic,
                                    "step_index": index, "stable_concept": state.get("stable_concept"),
                                    "active_concept": state.get("active_concept")}
    # A support request can have its own search terms without setting the lesson topic.
    if action not in {"give_support", "complete"}:
        changes_topic = action == "change_topic" or (
            action == "continue" and not state.get("learning_detour")
            and ("?" in content or DEFINITION_REQUEST_PATTERN.match(content)))
        if changes_topic:
            topic = classification.target or " ".join(content.split())[:500]
            state["stable_concept"] = topic[:120]
        state["learning_topic"] = topic
        state.setdefault("stable_concept", state.get("active_concept") or classification.target or topic)
        state["active_concept"] = state["stable_concept"]
    state.update({"phase": "teaching", "dialogue_status": classification.dialogue_status,
                  "conversation_action": action, "conversation_status": "active"})
    state["classification"] = {"assistance_boundary": classification.assistance_boundary,
        "dialogue_status": classification.dialogue_status, "conversation_action": action,
        "target_concepts": list(classification.target_concepts), "retrieval_query": classification.rewritten_query}
    emit_chat_progress("message_classification_completed", retrieval_query=classification.rewritten_query)
    if action == "complete":
        state.pop("learning_detour", None)
        state.pop("pending_misconception", None)
        state["conversation_status"] = "paused"
        return _socratic_result(await rag.generate_conversation_transition(
            content, history, classification), [], state, classification)

    # 3. Resolve terminology and retrieve only the published course evidence.
    stable = state.get("stable_concept") or state.get("active_concept")
    if action == "evaluate_answer":
        stable = None
    query = answer_evaluation_query(content, history, classification, stable_concept=stable)
    vocabulary = list(dict.fromkeys(TOKEN_PATTERN.findall("\n".join(str(c.get("text", "")) for c in chunks))))[:12000]
    resolution = await resolve_term(content, history, None, str(attempt["id"]), document_terms=vocabulary)
    extras = []
    if resolution:
        pattern = rf"\b{re.escape(resolution.original_term)}\b"
        extras.append(re.sub(pattern, lambda _: resolution.selected_term, query, flags=re.I))
    # Prioritize distinct parts of a compound question over a broad topic-only search.
    for subquery in classification.retrieval_subqueries[:2]:
        if stable and stable.casefold() not in subquery.casefold():
            subquery = f"{stable} {subquery}"
        extras.append(subquery)
    if stable:
        extras.append(stable)

    # Report only searches we actually run so a retry can still look for missing evidence.
    unique = {}
    for text in (query, *extras):
        unique.setdefault(text.casefold(), text)
    searches = tuple(unique.values())[:MAX_INITIAL_SEARCHES]
    sources = _retrieve_assignment_sources(query, chunks, list(searches[1:]))
    if re.search(r"\b(?:code|function|script|python|implement|implementation)\b", content, re.I):
        sources.sort(key=lambda source: not str(source.title).lower().endswith((".py", ".js", ".ts", ".java", ".cpp", ".c")))

    # 4. Only evaluate eligible evidence on the current task.
    evaluation = None
    eligible = (not state.get("learning_detour") and not pending_misconception
                and eligible_for_evaluation(content, classification))
    if eligible and sources:
        result = await evaluate_turn(content, history, sources, classification, step=step, state=state, # evaluation call ✅
            step_index=index, latest_question=question,
            step_history=instructional_messages(attempt["messages"][max(
                0, int(state.get("step_started_at_message_count") or 1) - 1):])[-40:])
        evaluation = result.feedback
        if evaluation:
            state["latest_feedback"] = {"concept": evaluation.concept, "feedback": evaluation.feedback,
                "supported_concepts": list(evaluation.supported_concepts),
                "missing_concepts": list(evaluation.missing_concepts), "misconception": evaluation.misconception}
        # Check whether the student has demonstrated all objectives for this step. ✅
        if mission_objectives.is_complete(state, step, index):
            observation = "All objectives for this task have been demonstrated."
            state["step_readiness"] = {"step_index": index, "ready": True, "observation": observation}
            next_action = "Finish the conversation and summarize" if index == len(steps)-1 else "Continue to the next step"
            return _socratic_result(f"{observation} {next_action} when you're ready, or ask me anything you'd like to revisit.",
                                    sources, state, classification)
    progress = mission_objectives.progress_for(state, step, index)
    step = {**step, "remaining_objectives": [o for i,o in enumerate(progress["objectives"]) if str(i) not in progress["met"]],
                   "met_objectives": [o for i,o in enumerate(progress["objectives"]) if str(i) in progress["met"]]}

    # 5. Call the RAG.py so that LLM generates the reply. ✅
    misconception = _misconception_context(state, evaluation, index) if pending_misconception or action == "evaluate_answer" else None
    generate = partial(rag.generate_answer, content, history, classification=classification, evaluation=evaluation,
        learning_topic=topic, term_resolution=(resolution.original_term,resolution.selected_term) if resolution else None,
        assignment_scope=True, active_learning_step=None if state.get("learning_detour") else step,
        learning_detour=state.get("learning_detour"), tutor_mode=(snapshot.get("config") or {}).get("tutor_mode", "socrates"),
        misconception_context=misconception, return_misconception_status=bool(pending_misconception))
    generated = await generate(sources, retrieval_retry_available=True if chunks else None, retrieval_queries=searches)
    if isinstance(generated, rag.RetrievalRetry):
        tried = {" ".join(q.casefold().split()) for q in searches}
        if " ".join(generated.query.casefold().split()) not in tried:
            searches = (*searches, generated.query)
            try:
                additional = _retrieve_assignment_sources(generated.query, chunks)
            except rag.EmbeddingError:
                additional = []
            # Reserve space for new evidence even when the first pass filled all four slots.
            sources = list({source.chunk_id: source for source in (
                *sources[:2], *additional[:2], *sources[2:],
            )}.values())[:4]
        generated = await generate(sources, retrieval_retry_available=False, retrieval_queries=searches)
    answer, status = generated if isinstance(generated,tuple) else (generated,None)
    if not state.get("learning_detour"):
        answer = mission_objectives.guide_unfinished_mission(answer,step)
    _save_misconception_context(state,misconception,answer,status)
    return _socratic_result(answer,sources,state,classification)


async def reflect(assignment, attempt, reflection):
    steps = require_objectives(assignment["snapshot"].get("config") or {})
    state = dict(attempt["engine_state"].get("socratic") or {})
    if not state.get("completion_summary"):
        index = int(state.get("learning_step_index") or 0)
        if index != len(steps)-1 or not mission_objectives.is_complete(state, steps[index], index):
            raise HTTPException(409, "Demonstrate the final task objectives before summarizing.")
    _discard_legacy_classification_fields(state)
    if state.get("completion_summary"):
        return {"socratic": state}
    teaching_messages = instructional_messages(attempt["messages"])
    checkpoint = state.get("checkpoint")
    if state.get("phase") == "teaching":
        student_turns = [message["content"] for message in teaching_messages if message["role"] == "user"]
        if not student_turns:
            raise HTTPException(409, "Discuss the assignment with the guide before writing your summary.")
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
    await _check_tutoring_submission(assignment, attempt, reflection, surface="reflection")
    history = [ChatMessage(**message) for message in teaching_messages]
    sources = _retrieve_assignment_sources(checkpoint["original_question"], assignment["snapshot"].get("chunks") or [], [reflection])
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
    saved_evaluation = checkpoint.get("evaluation")
    evaluation = None
    if isinstance(saved_evaluation, dict):
        # Older checkpoints can include scores; retain only their useful feedback.
        evaluation = QualitativeFeedback(
            concept=str(saved_evaluation.get("concept") or ""),
            supported_concepts=tuple(saved_evaluation.get("supported_concepts") or ()),
            missing_concepts=tuple(saved_evaluation.get("missing_concepts") or ()),
            critical_misconception=saved_evaluation.get("critical_misconception") is True,
            misconception=saved_evaluation.get("misconception"),
            feedback=str(saved_evaluation.get("feedback") or ""),
        )
    summary = await rag.generate_completion_summary(checkpoint["original_question"], checkpoint["latest_answer"],
        history, sources, evaluation,
        reflection, step_conversations=step_conversations)
    state.pop("guardrail_context", None)
    state.update({"phase": "ready_to_submit", "student_reflection": reflection, "completion_summary": summary.model_dump()})
    return {"socratic": state, "reply": summary.final_comment}

def complete(assignment, attempt):
    steps = require_objectives(assignment["snapshot"].get("config") or {})
    state = (attempt.get("engine_state") or {}).get("socratic") or {}
    index = int(state.get("learning_step_index") or 0)
    if index != len(steps) - 1 or not mission_objectives.is_complete(state, steps[index], index):
        raise HTTPException(409, "Demonstrate the final task objectives before submitting.")
    if state.get("phase") != "ready_to_submit" or not state.get("completion_summary"):
        raise HTTPException(422, "Finish the task objectives and write your own learning summary before submitting.")
    return {"message_count": sum(m["role"] == "user" for m in instructional_messages(attempt["messages"])),
            "completion_summary": state["completion_summary"], "student_reflection": state.get("student_reflection", "")}
