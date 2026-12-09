from datetime import datetime, timedelta, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb

from platform_app import store
from platform_tests.test_assignments import draft, publish


def test_socratic_analysis_reports_ratings_and_completed_submissions(client, roster, monkeypatch):
    item, _ = draft(client, roster, recipient_ids=[roster["student"], roster["other_student"]],
                    config={"learning_steps": [{
                        "title": "Inspect feedback", "goal": "Explain how evidence informs the next decision.",
                        "scenario": "A team receives feedback on a new feature.",
                        "question": "What evidence would you inspect before deciding?",
                    }]})
    url = f"/api/platform/assignments/{item['id']}/socratic-analysis"
    headers = roster["headers"]
    assert client.get(url, headers=headers["prof"]).status_code == 404
    publish(client, roster, item, monkeypatch)
    assert client.get(url, headers=headers["student"]).status_code == 403
    assert client.get(url, headers=headers["other_prof"]).status_code == 403

    started = datetime(2026, 1, 1, tzinfo=timezone.utc)
    messages = [
        {"role": "user", "content": "I would inspect feedback."},
        {"role": "user", "content": "Excluded message", "tutoring_guardrail": "redirect"},
        {"role": "user", "content": "Why that feedback?"},
        {"role": "user", "content": "My final reflection."},
    ]
    with store.connection() as conn:
        for student, rating, status, minutes, transcript in [
            ("student", "hard", "completed", 15, messages),
            ("other_student", "easy", "in_progress", None, []),
        ]:
            conn.execute("""INSERT INTO assignment_attempts_platform
                (id, assignment_id, student_id, status, engine_state, messages, created_at, completed_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (uuid4(), item["id"], roster[student], status,
                 Jsonb({"socratic": {"step_metrics": {"0": {"difficulty": rating}},
                                     "student_reflection": "My final reflection."}}),
                 Jsonb(transcript), started, started + timedelta(minutes=minutes) if minutes else None))

    response = client.get(url, headers=headers["prof"])
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    data = response.json()
    assert data["average_elapsed_seconds"] == 900
    assert data["timed_submissions"] == 1
    assert data["steps"][0]["counts"] == {"easy": 1, "somewhat_easy": 0, "moderate": 0, "somewhat_hard": 0, "hard": 1}
    assert data["steps"][0]["responses"] == 2
    assert data["submissions"] == [{"student_id": roster["student"], "student_name": roster["student"],
                                   "question_attempts": 2, "elapsed_seconds": 900}]

    with store.connection() as conn:
        conn.execute("""UPDATE assignment_attempts_platform SET status='completed', completed_at=%s,
            engine_state='{}', messages=%s WHERE assignment_id=%s AND student_id=%s""",
            (started + timedelta(minutes=5), Jsonb([{"role": "user", "content": "An older reply."}]),
             item["id"], roster["other_student"]))
    data = client.get(url, headers=headers["prof"]).json()
    assert data["average_elapsed_seconds"] == 600
    assert data["timed_submissions"] == 2
    assert {row["question_attempts"] for row in data["submissions"]} == {1, 2}
