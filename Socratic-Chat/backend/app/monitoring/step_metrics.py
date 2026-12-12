"""Hidden per-step timing and student question counts stored with each attempt."""
from datetime import datetime, timezone
import re

from app.classifier import DEFINITION_REQUEST_PATTERN, DIRECT_ANSWER_PATTERN
from app.mission_objectives import is_nonanswer
from app.schemas import normalize_conversation_action

# Older workers can still send a role when using the shared gateway.
LEGACY_QUESTION_ROLES = {"learning_question", "follow_up", "confirmation_request", "direct_answer_request"}

# Reading guide: begin at track() [1], then follow stages [2]-[6].
# Caller A-D are alternative events, not four steps in one request.
# Helper definitions can appear before their callers; they run only when called.


# [4a] track() in this file, line 77 -> _explicit_support_question().
# Runs only if the support-counting branch reaches this helper.
# Returns a bool to track(), which uses it to update student_questions.
def _explicit_support_question(message: str) -> bool:
    # Explanation requests count even when the learner omits punctuation.
    # Uncertainty alone does not count as a question.
    clean = re.sub(
        r"^(?:(?:please|(?:can|could|would|will) you)\s+)+", "", message.strip(), flags=re.I,
    )
    return bool(DIRECT_ANSWER_PATTERN.search(message) or DEFINITION_REQUEST_PATTERN.search(clean))


# [1] ENTRY: platform_app/routes.py calls track() from these functions:
#   Caller A: start(), line 875 -> start timing the first task.
#   Caller B: save_step_difficulty(), line 982 -> refresh before saving a rating.
#   Caller C1: next_socratic_step(), line 1012 -> refresh the previous task.
#   Caller C2: next_socratic_step(), line 1018 -> close the old task and open the new one.
#   Caller D: apply_state(), line 1055 -> update metrics for a returned pipeline result.
# Each call updates the supplied state; the route saves the attempt afterward.
def track(state, *, previous=None, student_message: str | None = None, now=None):
    # [1] Require a task index, then read the clock and previously saved metrics.
    if "learning_step_index" not in state:
        return
    now = now or datetime.now(timezone.utc)
    metrics = dict((previous or state).get("step_metrics") or {})
    index = str(state["learning_step_index"])
    previous_index = str((previous or state).get("learning_step_index", index))
    # [2] On a task change, call finish() at line 102 for the previous task.
    # For an open previous record, finish() calls elapsed(), then returns here.
    if previous_index != index:
        finish(metrics.get(previous_index), now)
    # [3] Load the current task record, or create its initial timestamps and counters.
    current = dict(metrics.get(index) or {})
    if not current:
        current = {
            "started_at": now.isoformat(), "ended_at": None,
            "elapsed_seconds": 0, "student_messages": 0, "student_questions": 0,
        }
    # [4] An active student message updates counts. These checks do not call an LLM.
    # The explicit-support branch may call _explicit_support_question() at line 20.
    if student_message and not current["ended_at"]:
        current["student_messages"] += 1
        classification = state.get("classification") or {}
        status = classification.get("dialogue_status", state.get("dialogue_status"))
        # Only older workers without a dialogue status sent separate course lookups.
        operation = classification.get("operational_request", state.get("operational_request"))
        legacy_lookup = status is None and (
            operation not in {None, "none"} or classification.get("route") == "course_or_app_info"
        )
        legacy_role = state.get("message_role")
        if legacy_role:
            is_question = legacy_role in LEGACY_QUESTION_ROLES or (
                legacy_role == "support_request" and "?" in student_message
            )
        else:
            action = normalize_conversation_action(state.get("conversation_action"))
            is_question = (
                action == "change_topic"
                or (action == "verify_understanding" and not is_nonanswer(student_message))
                or (action in {"continue", "give_support"} and "?" in student_message)
                or (action == "give_support" and _explicit_support_question(student_message))
            )
        current["student_questions"] += int(is_question and not legacy_lookup)
    # [5] Close timing via finish() for a completed phase; otherwise refresh via elapsed().
    # Both helpers return to this function. An already closed timer stays unchanged.
    metrics[index] = current
    if state.get("phase") in {"ready_to_submit", "completed"}:
        finish(current, now)
    elif not current["ended_at"]:
        current["elapsed_seconds"] = elapsed(current, now)
    # [6] Write the records into state, then implicitly return None to the route.
    # The caller continues with its remaining work and database save.
    state["step_metrics"] = metrics


# [2b / 5b] Called inside this file by track(), line 86,
# or finish(), line 104. Returns elapsed seconds to that caller.
# This measures clock time since started_at, including breaks and time away.
def elapsed(metric, now):
    return max(0, round((now - datetime.fromisoformat(metric["started_at"])).total_seconds()))


# [2a / 5a] track(), lines 47 and 84 in this file -> finish().
# Calls elapsed() at line 95, sets ended_at, then returns None to track().
# Only an existing, still-open task record is changed.
def finish(metric, now):
    if metric and not metric.get("ended_at"):
        metric["elapsed_seconds"] = elapsed(metric, now)
        metric["ended_at"] = now.isoformat()
