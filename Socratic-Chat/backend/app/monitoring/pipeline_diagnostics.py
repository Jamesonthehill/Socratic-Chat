"""Opt-in, memory-only diagnostics for the local instructor workspace."""
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
import re
from threading import RLock
from time import monotonic
from typing import Any
from uuid import uuid4

from app.monitoring.chat_progress import get_progress_sink, reset_progress_sink, set_progress_sink

_MAX_TRACES = 100
_MAX_EVENTS = 100
_MAX_MODEL_REQUESTS = 20
_MAX_INSTRUCTION_LENGTH = 32_000
_MAX_REQUEST_TEXT = 96_000
_EVENT_PAYLOAD_FIELDS = {"user_message", "message", "content", "history", "request", "body", "prompt", "prompt_text"}
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_SECRET = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{8,}|gsk_[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._~-]+|"
    r"(?:api[_-]?key|access[_-]?token|password|database_url)[\"']?\s*[:=]\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s\"',}]+))", re.I,
)
_SECRET_KEY = re.compile(r"^(?:api[_-]?key|access[_-]?token|refresh[_-]?token|password|authorization|database_url|secret)$", re.I)
_lock = RLock()
_trace_records: OrderedDict[str, "PipelineTrace"] = OrderedDict()
_capture: ContextVar["PipelineTrace | None"] = ContextVar("pipeline_diagnostics", default=None)


def enabled() -> bool:
    return os.getenv("LOCAL_SOCRATIC_PIPELINE_LOGS", "").lower() in {"1", "true", "yes"}


def _text(value: str, limit: int = _MAX_INSTRUCTION_LENGTH) -> str:
    return _SECRET.sub("[redacted secret]", _EMAIL.sub("[redacted email]", value))[:limit]


def _safe(value: Any, *, depth: int = 0) -> Any:
    if depth > 8:
        return "[truncated]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, dict):
        return {_text(str(key), 160): "[redacted secret]" if _SECRET_KEY.fullmatch(str(key)) else _safe(item, depth=depth + 1)
                for key, item in list(value.items())[:100]}
    if isinstance(value, (list, tuple)):
        return [_safe(item, depth=depth + 1) for item in value[:100]]
    return _text(str(value))


def _publish(trace: "PipelineTrace") -> None:
    if not enabled() or not trace.assignment_id:
        return
    with _lock:
        _trace_records[trace.id] = trace
        while len(_trace_records) > _MAX_TRACES:
            _trace_records.popitem(last=False)


@dataclass
class PipelineTrace:
    assignment_id: str = ""
    assignment_title: str = ""
    course_id: str = ""
    course_title: str = ""
    step_index: int | None = None
    source: str = "test"
    id: str = field(default_factory=lambda: uuid4().hex)
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    events: list[dict[str, Any]] = field(default_factory=list)
    model_requests: list[dict[str, Any]] = field(default_factory=list)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    reply: str = ""
    error: str | None = None
    _started_at: float = field(default_factory=monotonic, init=False, repr=False)
    _finished_at: float | None = field(default=None, init=False, repr=False)
    _attention: bool = field(default=False, init=False, repr=False)

    @property
    def elapsed_ms(self) -> int:
        return max(0, round(((self._finished_at or monotonic()) - self._started_at) * 1000))

    @property
    def status(self) -> str:
        if self._attention or self.error:
            return "attention"
        return "complete" if self._finished_at is not None else "in_progress"

    def record_progress(self, name: str, fields: dict[str, Any]) -> None:
        with _lock:
            if name.endswith("_failed") or fields.get("error_type"):
                self._attention = True
            if len(self.events) < _MAX_EVENTS:
                self.events.append({"name": _text(name, 160), "elapsed_ms": self.elapsed_ms,
                                    "fields": _safe({key: value for key, value in fields.items() if key not in _EVENT_PAYLOAD_FIELDS})})

    def record_decision(self, name: str, data: Any) -> None:
        with _lock:
            if len(self.decisions) < _MAX_EVENTS:
                self.decisions.append({"name": _text(name, 160), "data": _safe(data)})

    def fail(self, error: BaseException) -> None:
        # Provider error messages can contain student input or credentials.
        fields = _error_metadata(error)
        self.error = f"{fields['type']}" + (f" (HTTP {fields['status_code']})" if 'status_code' in fields else "")
        self._attention = True
        self.record_progress("pipeline_failed", fields)

    def as_dict(self) -> dict[str, Any]:
        with _lock:
            elapsed = self.elapsed_ms
            calls = [{key: value for key, value in call.items() if not key.startswith("_")} for call in self.model_requests]
            return deepcopy({
                "id": self.id, "trace_id": self.id,
                "assignment_id": self.assignment_id, "assignment_title": self.assignment_title,
                "course_id": self.course_id, "course_title": self.course_title,
                "step_index": self.step_index, "source": self.source, "diagnostic": self.source == "test",
                "started_at": self.started_at, "elapsed_ms": elapsed, "duration_ms": elapsed,
                "status": self.status, "events": self.events, "model_requests": calls,
                "decisions": self.decisions, "reply": _text(self.reply or ""), "error": _text(self.error) if self.error else None,
            })


@contextmanager
def capture_pipeline(assignment: dict | None = None, attempt: dict | None = None, source: str = "test") -> Iterator[PipelineTrace]:
    assignment = assignment or {}
    course = (assignment.get("snapshot") or {}).get("course") or {}
    state = ((attempt or {}).get("engine_state") or {}).get("socratic") or {}
    index = state.get("learning_step_index")
    trace = PipelineTrace(
        assignment_id=str(assignment.get("id") or ""),
        assignment_title=_text(str(assignment.get("title") or ""), 500),
        course_id=str(assignment.get("course_id") or course.get("id") or ""),
        course_title=_text(str(assignment.get("course_title") or course.get("title") or ""), 500),
        step_index=index if type(index) is int and index >= 0 else None,
        source=source,
    )
    previous_sink = get_progress_sink()

    def progress(name: str, fields: dict[str, Any]) -> None:
        trace.record_progress(name, fields)
        if previous_sink is not None:
            previous_sink(name, fields)

    capture_token = _capture.set(trace)
    progress_token = set_progress_sink(progress)
    _publish(trace)
    try:
        yield trace
    except BaseException as error:
        trace.fail(error)
        raise
    finally:
        trace._finished_at = monotonic()
        reset_progress_sink(progress_token)
        _capture.reset(capture_token)


def recent_traces(assignment_ids, limit: int = 100) -> list[dict[str, Any]]:
    if not enabled():
        return []
    allowed = {str(value) for value in assignment_ids}
    bounded_limit = min(max(int(limit), 1), _MAX_TRACES)
    with _lock:
        traces = [trace.as_dict() for trace in reversed(_trace_records.values()) if trace.assignment_id in allowed]
    return traces[:bounded_limit]


def clear_traces() -> None:
    with _lock:
        _trace_records.clear()


def record_pipeline_decision(name: str, data: Any) -> None:
    trace = _capture.get()
    if trace is not None:
        trace.record_decision(name, data)


def record_model_request(request: dict[str, Any]) -> int | None:
    trace = _capture.get()
    if trace is None:
        return None
    with _lock:
        if len(trace.model_requests) >= _MAX_MODEL_REQUESTS:
            return None
        instructions, messages = [], []
        remaining = _MAX_REQUEST_TEXT
        for message in request.get("messages", [])[:30]:
            if not isinstance(message, dict):
                continue
            role, content = message.get("role"), message.get("content")
            if not isinstance(content, str) or role not in {"system", "developer", "user", "assistant", "tool"}:
                continue
            text = _text(content, min(_MAX_INSTRUCTION_LENGTH, max(0, remaining)))
            truncated = len(text) < len(_text(content)) or len(content) > _MAX_INSTRUCTION_LENGTH
            remaining -= len(text)
            messages.append({"role": role, "content": text, "truncated": truncated})
            if role in {"system", "developer"} and text.strip():
                instructions.append({"role": role, "text": text, "truncated": truncated})
        schema = (request.get("response_format") or {}).get("json_schema") or {}
        call_id = len(trace.model_requests) + 1
        trace.model_requests.append({
            "id": call_id, "stage": str(schema.get("name") or "model_request"),
            "model": str(request.get("model", "")), "reasoning_effort": request.get("reasoning_effort"),
            "instructions": instructions, "messages": messages,
            "response_schema": _safe(schema.get("schema")),
            "parameters": _safe({key: request[key] for key in (
                "temperature", "top_p", "max_tokens", "max_completion_tokens", "reasoning_effort",
            ) if key in request}),
            "output": None, "parsed_output": None, "error": None,
            "duration_ms": None, "usage": {}, "_started_at_ms": trace.elapsed_ms,
        })
        return call_id


def _call_for(call_id: int | None) -> tuple[PipelineTrace | None, dict | None]:
    trace = _capture.get()
    if trace is None or call_id is None:
        return None, None
    return trace, next((item for item in trace.model_requests if item["id"] == call_id), None)


def record_model_response(call_id: int | None, response: Any) -> None:
    trace, call = _call_for(call_id)
    if trace is None or call is None:
        return
    with _lock:
        choices = getattr(response, "choices", None) or []
        message = getattr(choices[0], "message", None) if choices else None
        content = getattr(message, "content", None)
        refusal = getattr(message, "refusal", None)
        output = content if isinstance(content, str) else refusal if isinstance(refusal, str) else ""
        call["output"] = _text(output)
        if output:
            try:
                call["parsed_output"] = _safe(json.loads(output))
            except (TypeError, ValueError):
                pass
        tool_calls = getattr(message, "tool_calls", None) or []
        if tool_calls:
            call["tool_calls"] = [{
                "name": _text(str(getattr(getattr(item, "function", None), "name", "")), 100),
                "arguments": _text(str(getattr(getattr(item, "function", None), "arguments", ""))),
            } for item in tool_calls[:8]]
        call["duration_ms"] = max(0, trace.elapsed_ms - call.pop("_started_at_ms", trace.elapsed_ms))
        usage = getattr(response, "usage", None)
        call["usage"] = {name: getattr(usage, name) for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                         if type(getattr(usage, name, None)) is int}
        if refusal:
            trace._attention = True


def _error_metadata(error: BaseException) -> dict[str, Any]:
    fields: dict[str, Any] = {"type": type(error).__name__}
    status = getattr(error, "status_code", None)
    if isinstance(status, int) and 100 <= status <= 599:
        fields["status_code"] = status
    return fields


def record_model_error(call_id: int | None, error: BaseException) -> None:
    trace, call = _call_for(call_id)
    if trace is None or call is None:
        return
    with _lock:
        call["error"] = _error_metadata(error)
        call["duration_ms"] = max(0, trace.elapsed_ms - call.pop("_started_at_ms", trace.elapsed_ms))
        trace._attention = True
