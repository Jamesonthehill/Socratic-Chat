"""Historic keyword metadata is retained; publishing now uses task objectives."""
from psycopg.types.json import Jsonb

from platform_app import store
from platform_tests.test_assignments import draft
from platform_tests.test_learning_objectives import material


EVIDENCE = "A reviewer checks correctness and consistency before a change enters the codebase."


def ready_assignment(client, roster, words=None):
    _, document_id, chunk_id = material(roster, EVIDENCE)
    config = {
        "guidance_mode": "guided", "keywords": words or [], "optional_keywords": ["unit testing"],
        "document_ids": [document_id], "learning_steps": [{
            "title": "Inspect a proposed change", "goal": "Explain how review checks the proposed change.",
            "objectives": ["Explain why review checks correctness before a change enters the codebase."],
            "scenario": "A teammate proposes a change to the shared codebase.",
            "question": "What should a reviewer check, and why?",
            "source_chunk_id": chunk_id, "evidence_quote": EVIDENCE, "source_file": "review.txt",
        }],
    }
    item, body = draft(client, roster, config=config)
    return item, body, chunk_id, f"/api/platform/assignments/{item['id']}"


def test_objective_based_publication_needs_no_keyword_confirmation(client, roster):
    item, body, chunk_id, path = ready_assignment(client, roster)
    published = client.post(path + "/publish", headers=roster["headers"]["prof"])
    assert published.status_code == 200, published.text
    with store.connection() as conn:
        snapshot = conn.execute("SELECT snapshot FROM assignments_platform WHERE id=%s", (item["id"],)).fetchone()["snapshot"]
        assert not conn.execute("SELECT 1 FROM assignment_keyword_preparations_platform WHERE assignment_id=%s", (item["id"],)).fetchone()
    assert snapshot["config"]["learning_steps"][0]["objectives"] == body["config"]["learning_steps"][0]["objectives"]
    assert [chunk["chunk_id"] for chunk in snapshot["chunks"]] == [chunk_id]
    student = client.get(path, headers=roster["headers"]["student"])
    assert student.status_code == 200, student.text
    assert "snapshot" not in student.json() and "config" not in student.json()
    assert "keyword_preparation" not in student.json()


def test_stale_historic_preparation_is_retained_but_not_used_for_publication(client, roster):
    item, body, chunk_id, path = ready_assignment(client, roster, ["code review"])
    historic_snapshot = {"config": {"keywords": ["older topic"]}, "chunks": []}
    with store.connection() as conn:
        conn.execute("""INSERT INTO assignment_keyword_preparations_platform
            (assignment_id,input_fingerprint,material_fingerprint,keywords,prepared_snapshot)
            VALUES (%s,'old-input','old-material',%s,%s)""",
            (item["id"], Jsonb(["older topic"]), Jsonb(historic_snapshot)))
    published = client.post(path + "/publish", headers=roster["headers"]["prof"])
    assert published.status_code == 200, published.text
    with store.connection() as conn:
        old = conn.execute("SELECT prepared_snapshot FROM assignment_keyword_preparations_platform WHERE assignment_id=%s", (item["id"],)).fetchone()
        snapshot = conn.execute("SELECT snapshot FROM assignments_platform WHERE id=%s", (item["id"],)).fetchone()["snapshot"]
    assert old["prepared_snapshot"] == historic_snapshot
    assert [chunk["chunk_id"] for chunk in snapshot["chunks"]] == [chunk_id]
    assert snapshot["config"]["learning_steps"][0]["objectives"] == body["config"]["learning_steps"][0]["objectives"]
    assert snapshot["config"]["learning_steps"][0]["source_chunk_id"] == chunk_id


def test_historic_keyword_fields_round_trip_without_becoming_publish_gates(client, roster):
    _, body, _, path = ready_assignment(client, roster, ["code review"])
    body["config"]["keywords"] = []
    body["config"]["optional_keywords"] = ["debugging"]
    body["config"]["dismissed_keywords"] = ["Unneeded topic"]
    saved = client.put(path, headers=roster["headers"]["prof"], json=body)
    assert saved.status_code == 200, saved.text
    reloaded = client.get(path, headers=roster["headers"]["prof"]).json()
    assert reloaded["config"]["keywords"] == []
    assert reloaded["config"]["optional_keywords"] == ["debugging"]
    assert reloaded["config"]["dismissed_keywords"] == ["Unneeded topic"]
    published = client.post(path + "/publish", headers=roster["headers"]["prof"])
    assert published.status_code == 200, published.text


def test_publication_rechecks_current_material_against_the_tasks_saved_citation(client, roster):
    _, _, chunk_id, path = ready_assignment(client, roster)
    with store.connection() as conn:
        conn.execute("UPDATE chunks SET chunk_text=%s WHERE id=%s", ("Different revised course material.", chunk_id))
    published = client.post(path + "/publish", headers=roster["headers"]["prof"])
    assert published.status_code == 422, published.text
    assert "no longer matches" in published.json()["detail"]
    assert client.get(path, headers=roster["headers"]["prof"]).json()["status"] == "draft"
