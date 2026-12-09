from contextlib import contextmanager
from uuid import uuid4

import pytest
from platform_app import routes


@pytest.mark.parametrize("allowed", [True, False, None])
def test_consent_choice_does_not_block_submission(monkeypatch, allowed):
    attempt = {"status": "in_progress", "engine_state": {"socratic": {"phase": "ready_to_submit"}}}
    @contextmanager
    def locked(*args):
        yield object(), attempt
    monkeypatch.setattr(routes.store, "locked_attempt", locked)
    monkeypatch.setattr(routes, "get_assignment", lambda *args: {"tool": "socratic"})
    monkeypatch.setattr(routes.engines, "complete", lambda *args: {"completed": True})
    monkeypatch.setattr(routes.store, "save_attempt", lambda *args: None)
    body = routes.CompletionInput(improvement_consent=allowed) if allowed is not None else None
    result = routes.complete(uuid4(), body, {"user_id": uuid4()})
    assert result["status"] == "completed"
    consent = result["engine_state"]["improvement_consent"]
    assert consent["allowed"] is (allowed is True)
    assert consent["notice_version"] == "braintutor-improvement-v2"
    assert consent["notice"] == "May our team use this chat, learning summary, and step difficulty ratings to improve the Socratic tutor?"
    assert consent["recorded_at"]


@pytest.mark.parametrize("choice, allowed", [("this_submission", True), ("without_sharing", False)])
@pytest.mark.parametrize("version", ["learninglab-course-materials-v1", "braintutor-course-materials-v1"])
def test_course_materials_notice_is_recorded_with_choice(monkeypatch, choice, allowed, version):
    attempt = {"status": "in_progress", "engine_state": {"socratic": {"phase": "ready_to_submit"}}}

    @contextmanager
    def locked(*args):
        yield object(), attempt

    monkeypatch.setattr(routes.store, "locked_attempt", locked)
    monkeypatch.setattr(routes, "get_assignment", lambda *args: {"tool": "socratic"})
    monkeypatch.setattr(routes.engines, "complete", lambda *args: {"completed": True})
    monkeypatch.setattr(routes.store, "save_attempt", lambda *args: None)
    body = routes.CompletionInput(sharing_choice=choice, sharing_notice_version=version)

    result = routes.complete(uuid4(), body, {"user_id": uuid4()})

    assert result["status"] == "completed"
    consent = result["engine_state"]["improvement_consent"]
    assert consent["allowed"] is allowed
    assert consent["scope"] == "submission"
    assert consent["notice_version"] == version
    assert consent["notice"] == "May our team use this chat, learning summary, and step difficulty ratings to improve the course materials?"


@pytest.mark.parametrize("version", ["learninglab-improvement-account-v1", "braintutor-improvement-account-v1"])
def test_rebranding_preserves_saved_account_sharing(version):
    assert routes.sharing_is_enabled({"allowed": True, "notice_version": version})
    assert not routes.sharing_is_enabled({"allowed": False, "notice_version": version})
