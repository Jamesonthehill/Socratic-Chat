"""Hidden per-step timing and student question counts stored with each attempt."""
from datetime import datetime, timezone

# Older workers can still send a role when using the shared gateway.
LEGACY_QUESTION_ROLES = {"learning_question", "follow_up", "confirmation_request", "direct_answer_request"}


def track(state, *, previous=None, student_message: str | None = None, now=None):
    if "learning_step_index" not in state:
        return
    now = now or datetime.now(timezone.utc)
    metrics = dict((previous or state).get("step_metrics") or {})
    index = str(state["learning_step_index"])
    previous_index = str((previous or state).get("learning_step_index", index))
    if previous_index != index:
        finish(metrics.get(previous_index), now)
    current = dict(metrics.get(index) or {})
    if not current:
        current = {
            "started_at": now.isoformat(), "ended_at": None,
            "elapsed_seconds": 0, "student_messages": 0, "student_questions": 0,
        }
    if student_message and not current["ended_at"]:
        current["student_messages"] += 1
        legacy_role = state.get("message_role")
        if legacy_role:
            is_question = legacy_role in LEGACY_QUESTION_ROLES or (
                legacy_role == "support_request" and "?" in student_message
            )
        else:
            action = state.get("conversation_action")
            route = (state.get("classification") or {}).get("route")
            is_question = route != "course_or_app_info" and (
                action in {"verify_claim", "change_topic", "direct"}
                or (action in {"continue", "give_support"} and "?" in student_message)
            )
        current["student_questions"] += int(is_question)
    metrics[index] = current
    if state.get("phase") in {"ready_to_submit", "completed"}:
        finish(current, now)
    elif not current["ended_at"]:
        current["elapsed_seconds"] = elapsed(current, now)
    state["step_metrics"] = metrics


def elapsed(metric, now):
    return max(0, round((now - datetime.fromisoformat(metric["started_at"])).total_seconds()))


def finish(metric, now):
    if metric and not metric.get("ended_at"):
        metric["elapsed_seconds"] = elapsed(metric, now)
        metric["ended_at"] = now.isoformat()
