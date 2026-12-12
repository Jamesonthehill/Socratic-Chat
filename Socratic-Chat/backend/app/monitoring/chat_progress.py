"""Forward live progress to the current request's stream."""

from collections.abc import Callable
from contextvars import ContextVar, Token

ProgressSink = Callable[[str, dict[str, object]], None]
_progress_sink: ContextVar[ProgressSink | None] = ContextVar("chat_progress_sink", default=None)


def get_progress_sink() -> ProgressSink | None:
    return _progress_sink.get()


def set_progress_sink(sink: ProgressSink) -> Token:
    return _progress_sink.set(sink)


def reset_progress_sink(token: Token) -> None:
    _progress_sink.reset(token)


def emit_chat_progress(event: str, **fields: object) -> None:
    sink = _progress_sink.get()
    if sink is not None:
        sink(event, fields)
