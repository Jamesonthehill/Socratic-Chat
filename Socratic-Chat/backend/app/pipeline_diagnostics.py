"""Request-scoped prompt capture for the local instructor diagnostics page."""
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import os
import re
from time import monotonic
from typing import Any

from app.chat_progress import reset_progress_sink, set_progress_sink

_MAX_EVENTS = 100
_MAX_MODEL_REQUESTS = 20
_MAX_INSTRUCTION_LENGTH = 32_000
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_SECRET = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{8,}|gsk_[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._~-]+|"
    r"(?:api[_-]?key|access[_-]?token|password|database_url)[\"']?\s*[:=]\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s\"',}]+))",
    re.I,
)


@dataclass
class PipelineTrace:
    events: list[dict[str, str | int]] = field(default_factory=list)
    model_requests: list[dict[str, Any]] = field(default_factory=list)
    _started_at: float = field(default_factory=monotonic, init=False, repr=False)

    @property
    def elapsed_ms(self) -> int:
        return round((monotonic() - self._started_at) * 1000)

    def record_progress(self, name: str, _fields: dict[str, object]) -> None:
        if len(self.events) < _MAX_EVENTS:
            self.events.append({"name": name, "elapsed_ms": self.elapsed_ms})


_capture: ContextVar[PipelineTrace | None] = ContextVar("pipeline_diagnostics", default=None)


def enabled() -> bool:
    return os.getenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "").lower() in {"1", "true", "yes"}


@contextmanager
def capture_pipeline() -> Iterator[PipelineTrace]:
    trace = PipelineTrace()
    capture_token = _capture.set(trace)
    progress_token = set_progress_sink(trace.record_progress)
    try:
        yield trace
    finally:
        reset_progress_sink(progress_token)
        _capture.reset(capture_token)


def record_model_request(request: dict[str, Any]) -> None:
    trace = _capture.get()
    if trace is None or len(trace.model_requests) >= _MAX_MODEL_REQUESTS:
        return

    instructions = []
    for message in request.get("messages", []):
        role, content = message.get("role"), message.get("content")
        if role in {"system", "developer"} and isinstance(content, str) and content.strip():
            text = _SECRET.sub("[redacted secret]", _EMAIL.sub("[redacted email]", content))
            instructions.append({
                "role": role,
                "text": text[:_MAX_INSTRUCTION_LENGTH],
                "truncated": len(text) > _MAX_INSTRUCTION_LENGTH,
            })

    response_format = request.get("response_format") or {}
    schema = response_format.get("json_schema") or {}
    trace.model_requests.append({
        "model": str(request.get("model", "")),
        "stage": schema.get("name") or "model_request",
        "reasoning_effort": request.get("reasoning_effort"),
        "instructions": instructions,
    })
