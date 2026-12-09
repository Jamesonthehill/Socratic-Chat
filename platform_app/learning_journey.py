"""Step difficulty and submission summaries for Socratic assignments."""


from typing import Literal, get_args


StepDifficulty = Literal["easy", "somewhat_easy", "moderate", "somewhat_hard", "hard", "skipped"]
RATED_DIFFICULTIES = tuple(rating for rating in get_args(StepDifficulty) if rating != "skipped")


def summarize_difficulty(steps, peers):
    result = []
    for index, step in enumerate(steps):
        counts = dict.fromkeys(RATED_DIFFICULTIES, 0)
        for peer in peers:
            metrics = ((peer.get("engine_state") or {}).get("socratic") or {}).get("step_metrics") or {}
            difficulty = (metrics.get(str(index)) or {}).get("difficulty")
            if difficulty in counts:
                counts[difficulty] += 1
        total = sum(counts.values())
        available = total > 0
        result.append({"step_index": index, "title": step["title"], "available": available,
                       "responses": total if available else None,
                       "counts": counts if available else None})
    return {"steps": result}


def summarize_submissions(steps, attempts):
    from app.tutoring_guardrails import instructional_messages

    submissions = []
    elapsed_times = []
    for attempt in attempts:
        if attempt["status"] != "completed":
            continue
        started_at, completed_at = attempt["created_at"], attempt["completed_at"]
        elapsed_seconds = None
        if started_at and completed_at and completed_at >= started_at:
            elapsed_seconds = round((completed_at - started_at).total_seconds())
            elapsed_times.append(elapsed_seconds)

        replies = [message.get("content", "") for message in instructional_messages(attempt["messages"] or [])
                   if message.get("role") == "user"]
        reflection = (attempt["student_reflection"] or "").strip()
        if reflection and replies and replies[-1].strip() == reflection:
            replies.pop()
        submissions.append({
            "student_id": attempt["student_id"],
            "student_name": attempt["student_name"],
            "question_attempts": len(replies),
            "elapsed_seconds": elapsed_seconds,
        })

    return {
        **summarize_difficulty(steps, attempts),
        "submissions": submissions,
        "average_elapsed_seconds": round(sum(elapsed_times) / len(elapsed_times)) if elapsed_times else None,
        "timed_submissions": len(elapsed_times),
    }
