# core/reply_context.py
"""Thread-local command execution context for hybrid voice vs UI chat output."""
import threading
from dataclasses import dataclass, field

_tls = threading.local()


@dataclass
class ReplyContext:
    source: str = "voice"         # "voice" | "text" | "system" | "agent"
    assistant: str = "nova"
    speak_enabled: bool = True
    turn_id: str | None = None
    engine: str = ""
    emitted: bool = False
    capture: list[str] | None = field(default=None)


def get_reply_context() -> ReplyContext | None:
    return getattr(_tls, "ctx", None)


class push_reply_context:
    """Context manager binding a ReplyContext to the current worker thread."""

    def __init__(self, ctx: ReplyContext):
        self._ctx = ctx
        self._prev: ReplyContext | None = None

    def __enter__(self) -> ReplyContext:
        self._prev = getattr(_tls, "ctx", None)
        _tls.ctx = self._ctx
        return self._ctx

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        _tls.ctx = self._prev
