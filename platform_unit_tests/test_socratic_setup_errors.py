"""Provider failures during objective-based assignment setup."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from httpx import Request, Response
from openai import RateLimitError

from app.instructor import objectives, socratic_setup


def test_setup_retries_a_subsecond_provider_limit(monkeypatch):
    response = Response(429, request=Request("POST", "https://api.groq.com/openai/v1/chat/completions"))
    error = RateLimitError("Please try again in 674.999999ms.", response=response, body={})
    calls = []
    waits = []

    async def complete(*_args):
        calls.append(1)
        if len(calls) == 1:
            raise error
        return "finished"

    async def wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr(socratic_setup, "chat_completion", complete)
    monkeypatch.setattr(socratic_setup.asyncio, "sleep", wait)
    assert asyncio.run(socratic_setup.setup_completion("key", "url", {})) == "finished"
    assert len(calls) == 2
    assert waits == [pytest.approx(0.825)]

def test_setup_does_not_retry_a_long_provider_quota_limit(monkeypatch):
    response = Response(429, request=Request("POST", "https://api.groq.com/openai/v1/chat/completions"))
    error = RateLimitError("Please try again in 34m34.896s.", response=response, body={})
    calls = []

    async def complete(*_args):
        calls.append(1)
        raise error

    monkeypatch.setattr(socratic_setup, "chat_completion", complete)
    with pytest.raises(RateLimitError):
        asyncio.run(socratic_setup.setup_completion("key", "url", {}))
    assert len(calls) == 1

def test_short_provider_limit_is_shown_as_a_readable_wait():
    detail = objectives._provider_rate_limit_detail(Exception("Please try again in 674.999999ms."))
    assert detail == "The AI provider is rate limiting requests. Try again in about 1 second."

def test_setup_reports_its_validation_failure_after_retry(monkeypatch, caplog):
    monkeypatch.setattr(socratic_setup.settings, "llm_client_config", lambda *_args: ("Groq", "key", "url", "model"))
    monkeypatch.setattr(socratic_setup, "selected_evidence", lambda *_args: (
        "[chunk_id=source] A documented example.", {"source"}, {"source": "lesson.pdf"},
    ))
    calls = []

    async def complete(_key, _url, request):
        calls.append(request)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])

    monkeypatch.setattr(socratic_setup, "chat_completion", complete)
    with pytest.raises(ValueError, match="incomplete or ungrounded setup"):
        asyncio.run(socratic_setup.generate_setup([{"id": "file", "filename": "lesson.pdf"}], "Lesson", ""))
    assert len(calls) == 2
    assert "Socratic setup draft failed validation on attempt 2" in caplog.text
