# actions/dictation.py
"""
Universal Hands-Free Dictation & Type-and-Send across any active Windows app
(ChatGPT, Gmail, WhatsApp Web/Desktop, VS Code, Discord, browsers, editors).

Modes:
  1. Continuous Dictation: "dictation mode" / "start typing" / "dictate in Chrome"
     -> Every spoken phrase types directly into the focused input field.
     -> Say "send" / "submit" / "press enter" to send; "new line" for Shift+Enter;
        "clear that" / "undo" to edit; "stop typing" to exit dictation mode.
  2. One-Shot Typing: "type <text>" / "type <text> and send"
     -> Pastes <text> into the active input box; within 90s "send it" / "press enter" submits.
"""
import re
import threading
import time

import pyautogui
import pyperclip

from core.earcons import play_earcon
from core.logger import log
from core.voice import _fire, speak

_lock = threading.RLock()
_dictating: bool = False
_last_typed_at: float = 0.0

_EXIT_PHRASES = frozenset({
    "stop typing", "stop dictating", "exit dictation", "end dictation",
    "cancel dictation", "dictation off", "nova command mode", "stop dictation",
})

_SEND_PHRASES = frozenset({
    "send", "send it", "send message", "send prompt",
    "submit", "press enter", "hit enter",
})

_NEWLINE_PHRASES = frozenset({"new line", "next line", "line break"})
_CLEAR_PHRASES = frozenset({"clear input", "clear that", "clear box", "clear all", "delete all"})
_UNDO_PHRASES = frozenset({"undo", "undo that"})
_BACKSPACE_PHRASES = frozenset({"delete last word", "backspace"})

_START_TRIGGERS = (
    "dictation mode", "dictate mode", "start dictation", "start dictating",
    "begin dictation", "begin dictating", "start typing",
    "voice typing", "type mode", "enable dictation",
    "dictation mode on", "dictation on", "turn on dictation", "turn on dictation mode",
)


def is_dictating() -> bool:
    with _lock:
        return _dictating


def stop_dictation(announce: bool = False) -> None:
    global _dictating
    with _lock:
        was = _dictating
        _dictating = False
    if was:
        _fire("dictation_state", {"active": False, "window": ""})
        play_earcon("ok")
        if announce:
            speak("Dictation off.")
        log.info("[Dictation] Exited dictation mode.")


def start_dictation(target_app: str = "") -> None:
    global _dictating
    win_title = ""
    if target_app:
        from actions.window_control import focus_window_by_name
        ok, title = focus_window_by_name(target_app)
        if ok:
            win_title = title
            time.sleep(0.15)
    if not win_title:
        from actions.window_control import get_foreground_info
        _, win_title = get_foreground_info()

    with _lock:
        _dictating = True
    _fire("dictation_state", {"active": True, "window": win_title or "Active Window"})
    play_earcon("wake")
    log.info(f"[Dictation] Active -> '{win_title or 'Active Window'}'")


def _paste_text(text: str) -> None:
    """Paste text reliably into the active app while preserving prior clipboard contents."""
    global _last_typed_at
    old_clip = None
    try:
        old_clip = pyperclip.paste()
    except Exception:
        pass

    pyperclip.copy(text)
    time.sleep(0.03)
    pyautogui.hotkey("ctrl", "v")
    _last_typed_at = time.time()

    if old_clip is not None:
        def _restore():
            time.sleep(0.18)
            try:
                if pyperclip.paste() == text:
                    pyperclip.copy(old_clip)
            except Exception:
                pass
        threading.Thread(target=_restore, daemon=True).start()


def _send_enter() -> None:
    pyautogui.press("enter")
    play_earcon("dictate")


def handle_dictated_input(command: str) -> bool:
    """Process a spoken phrase while continuous Dictation Mode is active."""
    global _dictating
    raw = command.strip()
    if not raw:
        return True
    norm = re.sub(r"\s+", " ", raw.lower()).strip(".,!?;: ")

    if norm in _EXIT_PHRASES:
        stop_dictation(announce=True)
        return True

    if norm in _SEND_PHRASES:
        _send_enter()
        _fire("dictation_event", {"action": "sent"})
        log.info("[Dictation] Pressed Enter (send)")
        return True

    if norm in _NEWLINE_PHRASES:
        pyautogui.hotkey("shift", "enter")
        play_earcon("dictate")
        return True

    if norm in _CLEAR_PHRASES:
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.03)
        pyautogui.press("backspace")
        play_earcon("ok")
        return True

    if norm in _UNDO_PHRASES:
        pyautogui.hotkey("ctrl", "z")
        play_earcon("ok")
        return True

    if norm in _BACKSPACE_PHRASES:
        pyautogui.hotkey("ctrl", "backspace")
        play_earcon("ok")
        return True

    m_auto_send = re.match(r"^(.+?)\s+(?:and|then)\s+send$", raw.rstrip(".!?,; "), re.IGNORECASE)
    if m_auto_send:
        body = m_auto_send.group(1).strip()
        if body:
            from actions.window_control import get_foreground_info
            _, win_title = get_foreground_info()
            _paste_text(body)
            time.sleep(0.06)
            _send_enter()
            _fire("dictation_state", {"active": True, "window": win_title or "Active Window"})
            _fire("dictation_event", {"action": "typed_and_sent", "text": body})
            log.info(f"[Dictation] Typed+Sent ({len(body)} chars) -> '{win_title[:30]}'")
            return True

    # Paste into focused input box with trailing space for multi-sentence dictation
    from actions.window_control import get_foreground_info
    _, win_title = get_foreground_info()
    _paste_text(raw + " ")
    play_earcon("dictate")
    _fire("dictation_state", {"active": True, "window": win_title or "Active Window"})
    _fire("dictation_event", {"action": "typed", "text": raw})
    log.info(f"[Dictation] Typed ({len(raw)} chars) -> '{win_title[:30]}'")
    return True


def handle_dictation_command(command: str) -> bool:
    """Handle entering dictation mode, one-shot 'type ...', and follow-up 'send it'."""
    raw = command.strip()
    c = re.sub(r"\s+", " ", raw.lower()).strip(".,!?;: ")

    # ── Start continuous dictation mode ──
    m_start_in = re.match(r"^(?:dictate|dictat(?:ion|e) mode|(?:start|begin) dictat(?:ion|ing)|start typing|voice typing)\s+in\s+(.+)$", c)
    if m_start_in:
        start_dictation(m_start_in.group(1).strip())
        return True

    if c in _START_TRIGGERS or c == "dictate" or re.match(
        r"^(?:dictat(?:ion|e) mode(?:\s+(?:on|now|all))?|turn on dictat(?:ion|ing)(?:\s+mode)?)$", c
    ):
        start_dictation()
        return True

    # ── One-shot "type <text>" / "type this: <text>" ──
    m_type_in = re.match(r"^type\s+in\s+([^:]+?)\s*:\s*(.+)$", raw, re.IGNORECASE)
    if m_type_in:
        app_target = m_type_in.group(1).strip()
        text_body = m_type_in.group(2).strip()
        from actions.window_control import focus_window_by_name
        focus_window_by_name(app_target)
        time.sleep(0.15)
        auto_send = bool(re.search(r"\s+(?:and|then)\s+send$", text_body, re.IGNORECASE))
        if auto_send:
            text_body = re.sub(r"\s+(?:and|then)\s+send$", "", text_body, flags=re.IGNORECASE).strip()
        _paste_text(text_body)
        play_earcon("dictate")
        if auto_send:
            time.sleep(0.08)
            _send_enter()
        return True

    m_type = re.match(r"^(?:type this[:,]?|type[:,]?)\s+(.+)$", raw, re.IGNORECASE)
    if m_type:
        text_body = m_type.group(1).strip()
        # Avoid intercepting "type of ..." questions
        if not text_body.lower().startswith(("of ", "here ", "if ")):
            auto_send = bool(re.search(r"\s+(?:and|then)\s+send$", text_body, re.IGNORECASE))
            if auto_send:
                text_body = re.sub(r"\s+(?:and|then)\s+send$", "", text_body, flags=re.IGNORECASE).strip()
            _paste_text(text_body)
            play_earcon("dictate")
            if auto_send:
                time.sleep(0.08)
                _send_enter()
            return True

    # ── Follow-up Enter/Send right after one-shot typing ──
    if c in ("press enter", "hit enter", "send it", "submit") and (time.time() - _last_typed_at) < 90.0:
        _send_enter()
        return True

    return False
