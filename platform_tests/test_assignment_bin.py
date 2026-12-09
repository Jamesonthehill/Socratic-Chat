from uuid import uuid4

from platform_app import engines, store
from platform_tests.test_assignments import draft, publish
from platform_tests.test_lti11 import configured_lti11, exchange
from platform_tests.test_lti_assignments import assignment_launch


def test_bin_retains_student_work_for_72_hours_and_can_restore(client, roster, monkeypatch):
    item, _ = draft(client, roster)
    publish(client, roster, item, monkeypatch)
    path = f"/api/platform/assignments/{item['id']}"
    headers = roster["headers"]
    monkeypatch.setattr(engines, "start", lambda *_: {"messages": [{"role": "assistant", "content": "Original work"}]})
    attempt = client.post(path + "/start", headers=headers["student"]).json()

    assert client.post(path + "/archive", headers=headers["prof"]).status_code == 200
    detail = client.get(path, headers=headers["prof"]).json()
    assert detail["status_before_trash"] == "published"
    with store.connection() as conn:
        duration = conn.execute("""SELECT extract(epoch FROM purge_at - updated_at) AS seconds
            FROM assignments_platform WHERE id=%s""", (item["id"],)).fetchone()
    assert duration["seconds"] == 259200
    assert client.post(path + "/archive", headers=headers["prof"]).status_code == 200
    assert client.get(path, headers=headers["prof"]).json()["purge_at"] == detail["purge_at"]
    assert client.get(path, headers=headers["student"]).status_code == 404
    assert client.post(path + "/restore", headers=headers["other_prof"]).status_code == 403
    assert store.purge_expired_assignments() == 0

    response = client.post(path + "/restore", headers=headers["prof"])
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "published"
    assert response.json()["purge_at"] is None
    assert client.get(path + "/attempt", headers=headers["student"]).json()["id"] == attempt["id"]


def test_expired_bin_entry_and_attempts_are_deleted_but_legacy_archive_is_kept(client, roster, monkeypatch):
    item, _ = draft(client, roster)
    legacy, _ = draft(client, roster)
    publish(client, roster, item, monkeypatch)
    monkeypatch.setattr(engines, "start", lambda *_: {"messages": [{"role": "assistant", "content": "Original work"}]})
    path = f"/api/platform/assignments/{item['id']}"
    headers = roster["headers"]
    attempt = client.post(path + "/start", headers=headers["student"]).json()
    assert client.post(path + "/archive", headers=headers["prof"]).status_code == 200
    with store.connection() as conn:
        conn.execute("UPDATE assignments_platform SET purge_at=now()-INTERVAL '1 second' WHERE id=%s", (item["id"],))
        conn.execute("""UPDATE assignments_platform SET status='archived', updated_at=now()-INTERVAL '10 days'
            WHERE id=%s""", (legacy["id"],))

    assert client.post(path + "/restore", headers=headers["prof"]).status_code == 404
    assert store.purge_expired_assignments() == 1
    assert store.purge_expired_assignments() == 0
    with store.connection() as conn:
        assert not conn.execute("SELECT 1 FROM assignments_platform WHERE id=%s", (item["id"],)).fetchone()
        assert not conn.execute("SELECT 1 FROM assignment_attempts_platform WHERE id=%s", (attempt["id"],)).fetchone()
        assert conn.execute("SELECT 1 FROM assignments_platform WHERE id=%s", (legacy["id"],)).fetchone()


def test_canvas_launch_cannot_recreate_a_purged_assignment(client, configured_lti11):
    params = {
        "user_id": str(uuid4()), "context_id": str(uuid4()), "resource_link_id": "binned-link",
        "custom_canvas_assignment_id": "42",
    }
    teacher = exchange(client, assignment_launch(client, params))
    assignment_id = teacher["assignment_id"]
    headers = {"Authorization": "Bearer " + teacher["access_token"]}
    assert client.post(f"/api/platform/assignments/{assignment_id}/archive", headers=headers).status_code == 200
    with store.connection() as conn:
        conn.execute("UPDATE assignments_platform SET purge_at=now()-INTERVAL '1 second' WHERE id=%s", (assignment_id,))
    assert store.purge_expired_assignments() == 1
    assert assignment_launch(client, params).status_code == 404


def test_purged_sdl_assignment_cannot_reappear_from_the_lesson_service(client, roster, monkeypatch):
    item, _ = draft(client, roster, tool="self-directed-learning")
    assignment_id = item["id"]
    headers = roster["headers"]
    assert client.post(f"/api/platform/assignments/{assignment_id}/archive", headers=headers["prof"]).status_code == 200
    with store.connection() as conn:
        conn.execute("UPDATE assignments_platform SET purge_at=now()-INTERVAL '1 second' WHERE id=%s", (assignment_id,))
    assert store.purge_expired_assignments() == 1

    monkeypatch.setattr(engines, "resolve_self_directed_student", lambda _: "student")
    monkeypatch.setattr(engines, "self_directed_call", lambda *_: [{"id": assignment_id}, {"id": "native-lesson"}])
    path = "/api/platform/self-directed/assignments"
    assert client.get(path, headers=headers["student"]).json() == [{"id": "native-lesson"}]
    assert client.get(f"{path}/{assignment_id}", headers=headers["student"]).status_code == 404
