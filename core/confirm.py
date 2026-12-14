# core/confirm.py
"""
Dual UI Popup + Voice Confirmation Engine.

Used for emails and destructive OS actions (shutdown, restart, sleep, delete).
Either a voice response ("yes", "confirm", "cancel") OR a UI button click
resolves the pending request cleanly without blocking the audio loop.
"""
import re
import threading
import uuid

from core.earcons import play_earcon
from core.logger import log

_lock = threading.Lock()
_pending: dict | None = None

_YES_WORDS = frozenset({
    "yes", "yes please", "yeah", "yep", "yup", "confirm", "confirmed",
    "do it", "proceed", "go ahead", "sure", "ok", "okay", "send it", "approve",
})
_NO_WORDS = frozenset({
    "no", "no thanks", "nope", "cancel", "stop", "abort", "dont", "don't",
    "never mind", "nevermind", "reject", "decline",
})


def has_pending() -> bool:
    with _lock:
        return _pending is not None


def get_pending() -> dict | None:
    with _lock:
        if not _pending:
            return None
        return {
            "id": _pending["id"],
            "title": _pending["title"],
            "detail": _pending["detail"],
        }


def resolve(approved: bool, req_id: str | None = None) -> bool:
    """Resolve the active pending confirmation from UI click or voice."""
    with _lock:
        if not _pending:
            return False
        if req_id and _pending["id"] != req_id:
            return False
        _pending["result"] = bool(approved)
        ev = _pending["event"]
        title = _pending["title"]
    ev.set()
    log.info(f"[Confirm] '{title}' -> {'APPROVED' if approved else 'CANCELLED'}")
    try:
        from core.voice import _fire
        _fire("confirm_cleared", {"approved": bool(approved)})
    except Exception:
        pass
    return True


def try_resolve_voice(command: str) -> bool:
    """
    If a confirmation is awaiting user decision, intercept yes/cancel voice answers.
    Returns True if consumed by confirmation flow.
    """
    if not has_pending():
        return False
    norm = re.sub(r"[^\w\s']", "", command.lower()).strip()
    if norm in _YES_WORDS or any(norm.startswith(w + " ") for w in ("yes", "confirm", "proceed")):
        resolve(True)
        return True
    if norm in _NO_WORDS or any(norm.startswith(w + " ") for w in ("no", "cancel", "abort", "stop")):
        resolve(False)
        return True
    return False


def request_confirmation(
    title: str,
    detail: str,
    spoken_prompt: str,
    timeout: float = 15.0,
) -> bool:
    """
    Present a dual UI popup + spoken confirmation prompt and wait up to `timeout` seconds.
    Returns True only if explicitly confirmed via UI or voice.
    """
    global _pending
    req_id = uuid.uuid4().hex[:8]
    ev = threading.Event()

    with _lock:
        if _pending is not None:
            # Cancel superseded request safely
            _pending["result"] = False
            _pending["event"].set()
        _pending = {
            "id": req_id,
            "title": title,
            "detail": detail,
            "event": ev,
            "result": None,
        }

    from core.voice import _fire, get_assistant, speak_tts_chunk
    play_earcon("confirm")
    _fire("confirm_request", {
        "id": req_id,
        "title": title,
        "detail": detail,
        "timeout": timeout,
    })

    # Always speak confirmation prompt aloud regardless of typed/voice source
    try:
        speak_tts_chunk(spoken_prompt, get_assistant())
    except Exception as e:
        log.debug(f"[Confirm] Spoken prompt error: {e}")

    log.info(f"[Confirm] Waiting for decision on '{title}': {detail}")
    ev.wait(timeout=timeout)

    with _lock:
        approved = bool(_pending and _pending["id"] == req_id and _pending["result"] is True)
        if _pending and _pending["id"] == req_id:
            _pending = None

    _fire("confirm_cleared", {"id": req_id, "approved": approved})
    if not approved:
        play_earcon("ok")
    return approved
