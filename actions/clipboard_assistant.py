# actions/clipboard_assistant.py
"""
Smart Clipboard Assistant + Opt-In 15-Item History Ring:
  - Immediate clipboard inspection on "see the clipboard" / "what did I copy"
  - Strict opt-in background history ring (up to 15 items) toggleable in Settings/UI or by voice
  - Commands: "clipboard history", "paste item 2", "copy item 3", "clear clipboard history"
"""
from collections import deque
from datetime import datetime
import re
import threading
import pyperclip
from core.earcons import play_earcon
from core.logger import log
from core.voice import _fire, speak
from core.engine import raw_query

import time as _time

MAX_CLIPBOARD_HISTORY = 15
_ring_lock = threading.RLock()
_history_ring: deque[dict] = deque(maxlen=MAX_CLIPBOARD_HISTORY)
_history_enabled: bool = False
_watcher_started: bool = False


def _record_to_ring(text: str) -> None:
    clean = (text or "").strip()
    if not clean or len(clean) > 12000:
        return
    with _ring_lock:
        if _history_ring and _history_ring[0]["text"] == clean:
            return
        preview = clean[:90].replace("\n", " ").strip()
        _history_ring.appendleft({
            "text": clean,
            "preview": preview,
            "type": _detect_type(clean),
            "time": datetime.now().strftime("%H:%M"),
        })
    _fire("clipboard_history", get_clipboard_history())


def get_clipboard_history() -> list[dict]:
    with _ring_lock:
        return [dict(item) for item in _history_ring]


def clear_clipboard_history() -> None:
    with _ring_lock:
        _history_ring.clear()
    _fire("clipboard_history", [])


def is_history_enabled() -> bool:
    return _history_enabled


def _ensure_watcher() -> None:
    global _watcher_started
    with _ring_lock:
        if _watcher_started:
            return
        _watcher_started = True

    def _watch():
        last_seen = ""
        while True:
            _time.sleep(1.3)
            if not _history_enabled:
                continue
            try:
                cur = pyperclip.paste() or ""
                if cur and cur.strip() and cur.strip() != last_seen:
                    last_seen = cur.strip()
                    _record_to_ring(last_seen)
            except Exception:
                pass

    threading.Thread(target=_watch, daemon=True, name="Clipboard-Ring").start()


def set_history_enabled(enabled: bool) -> None:
    global _history_enabled
    _history_enabled = bool(enabled)
    if _history_enabled:
        _ensure_watcher()
        try:
            cur = pyperclip.paste() or ""
            if cur.strip():
                _record_to_ring(cur.strip())
        except Exception:
            pass
    log.info(f"[Clipboard] History ring -> {'ENABLED' if _history_enabled else 'DISABLED'}")

# ── Session state ──────────────────────────────────────────────
_clipboard_content:       str   = ""
_clipboard_type:          str   = ""
_clipboard_last_accessed: float = 0.0        # timestamp of last clipboard trigger
_CLIPBOARD_SESSION_SECS:  float = 120.0      # 2-minute session window

def get_clipboard_context() -> tuple:
    return _clipboard_content, _clipboard_type

def clipboard_session_active() -> bool:
    """Returns True if clipboard was accessed within the last 2 minutes."""
    return (
        bool(_clipboard_content) and
        _time.time() - _clipboard_last_accessed < _CLIPBOARD_SESSION_SECS
    )


# ── Content type detection ─────────────────────────────────────

def _detect_type(text: str) -> str:
    t = text.strip()
    if re.match(r'https?://', t):
        if "youtube.com" in t or "youtu.be" in t:
            return "youtube_url"
        return "url"
    if re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', t):
        return "email"
    if re.match(r'^[\d\+\-\(\) ]{7,15}$', t.replace(" ", "")):
        return "phone"
    code_signals = (
        "def ", "class ", "import ", "function ", "const ", "var ", "let ",
        "<html", "<div", "SELECT ", "INSERT ", "CREATE TABLE", "#!/",
        "public class", "print(", "console.log",
    )
    if any(sig in t for sig in code_signals):
        return "code"
    if len(t.split()) > 30:
        return "long_text"
    if len(t.split()) > 5:
        return "short_text"
    return "snippet"


def _handle_follow_up(command: str) -> bool:
    """
    Handle follow-up commands after clipboard was analyzed.
    Returns True if handled.
    """
    global _clipboard_content, _clipboard_type

    if not _clipboard_content:
        return False

    c = command.lower().strip()

    # ── URL follow-ups ──
    if _clipboard_type in ("url", "youtube_url"):
        if "open it" in c or "open the link" in c:
            import webbrowser
            webbrowser.open(_clipboard_content.strip())
            speak("Opening the link.")
            return True
        if "summarize" in c or "summary" in c:
            if _clipboard_type == "youtube_url":
                from actions.youtube import _extract_video_id, _summarize_content
                vid = _extract_video_id(_clipboard_content)
                if vid:
                    speak("Summarizing the YouTube video.")
                    speak(_summarize_content(vid, brief=True))
                    return True
            else:
                speak("Fetching the page content.")
                try:
                    import requests
                    r    = requests.get(_clipboard_content, timeout=8)
                    from html.parser import HTMLParser
                    class _S(HTMLParser):
                        def __init__(self):
                            super().__init__()
                            self.parts = []
                        def handle_data(self, d):
                            self.parts.append(d)
                    s = _S()
                    s.feed(r.text)
                    page_text = " ".join(s.parts)[:3000]
                    summary   = raw_query(
                        f"Summarize this web page in 3 spoken sentences:\n{page_text}",
                        system="Summarize web content for a voice assistant. No markdown."
                    )
                    speak(summary or "Could not summarize this page.")
                except Exception as e:
                    speak("Could not fetch that page right now.")
                return True

    # ── Code follow-ups ──
    if _clipboard_type == "code":
        if "explain" in c:
            explanation = raw_query(
                f"Explain this code in 3 spoken sentences. No markdown:\n\n{_clipboard_content[:2000]}",
                system="You explain code for a voice assistant. Be concise."
            )
            speak(explanation or "Could not explain the code.")
            return True
        if "fix" in c or "debug" in c:
            fixed = raw_query(
                f"Fix ALL bugs in this code. Return ONLY fixed code:\n\n{_clipboard_content}"
            )
            if fixed:
                import pyperclip as pc
                pc.copy(fixed)
                speak("Fixed code copied to clipboard.")
            return True
        if "save it" in c:
            from actions.code_helper import CODE_DIR, _detect_language, _sanitize_name
            import sys
            from datetime import datetime
            ext, lang, _ = _detect_language(_clipboard_content)
            fname        = f"clipboard_{datetime.now().strftime('%H%M%S')}{ext}"
            fpath        = CODE_DIR / fname
            fpath.write_text(_clipboard_content, encoding="utf-8")
            speak(f"Saved to Nova Code Helper as {fname}.")
            return True

    # ── Text follow-ups ──
    if _clipboard_type in ("long_text", "short_text"):
        if "summarize" in c or "summary" in c:
            summary = raw_query(
                f"Summarize this text in 2-3 spoken sentences. No markdown:\n\n{_clipboard_content[:3000]}",
                system="Summarize text for a voice assistant. No formatting."
            )
            speak(summary or "Could not summarize.")
            return True
        if "read" in c or "read it" in c:
            snippet = _clipboard_content[:300].replace("\n", " ")
            speak(snippet)
            return True
        if "translate" in c:
            lang    = "Hindi" if "hindi" in c else "English"
            result  = raw_query(
                f"Translate this text to {lang} in spoken Roman script. No markdown:\n\n{_clipboard_content[:1000]}",
                system="You translate text for a voice assistant."
            )
            speak(result or "Could not translate.")
            return True

    # ── Email follow-ups ──
    if _clipboard_type == "email":
        if "send" in c or "email" in c or "compose" in c:
            addr = _clipboard_content.strip()
            speak(f"To compose an email to {addr}, say 'send email to {addr} saying ...'.")
            return True

    return False


# ── Triggers ───────────────────────────────────────────────────

TRIGGERS = (
    "see the clipboard", "check clipboard", "read my clipboard",
    "what did i copy", "what's in my clipboard", "what is in my clipboard",
    "smart clipboard", "clipboard assistant", "analyze clipboard",
    "what have i copied", "clipboard", "show clipboard",
    "clipboard history", "copied items", "recent copies",
    "enable clipboard history", "disable clipboard history",
    "clear clipboard history",
)


def _extract_item_index(c: str) -> int | None:
    ord_map = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}
    for k, v in ord_map.items():
        if k in c:
            return v
    if "last" in c:
        hist = get_clipboard_history()
        return len(hist) if hist else None
    m = re.search(r"\b(?:item|copy|number|#)?\s*(\d{1,2})\b", c)
    return int(m.group(1)) if m else None


# REPLACE:
def handle_clipboard(command: str) -> bool:
    global _clipboard_content, _clipboard_type, _clipboard_last_accessed

    c = command.lower().strip()

    # ── Opt-in Clipboard History Ring controls ─────────────────
    if "enable clipboard history" in c or "turn on clipboard history" in c:
        from config import user_config
        user_config.set_value("general.clipboard_history_enabled", True)
        set_history_enabled(True)
        speak("Clipboard history enabled. I will remember your last 15 copied items.")
        return True

    if "disable clipboard history" in c or "turn off clipboard history" in c:
        from config import user_config
        user_config.set_value("general.clipboard_history_enabled", False)
        set_history_enabled(False)
        speak("Clipboard history disabled.")
        return True

    if "clear clipboard history" in c:
        clear_clipboard_history()
        speak("Cleared clipboard history.")
        return True

    if any(k in c for k in ("clipboard history", "copied items", "recent copies", "what else did i copy")):
        hist = get_clipboard_history()
        if not hist:
            hint = "" if is_history_enabled() else " Clipboard history is currently off; say 'enable clipboard history' to record automatically."
            speak(f"No items in clipboard history yet.{hint}")
            return True
        summary_items = "; ".join(f"{i}. {item['preview'][:45]}" for i, item in enumerate(hist[:5], 1))
        speak(f"You have {len(hist)} recent copied items. Top ones: {summary_items}.")
        return True

    m_hist_act = re.match(r"^(?:paste|copy|restore|use|summarize|summarise)\s+(?:clipboard\s+)?(?:item\s+|copy\s+|number\s+)?(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|last|\d{1,2})\b", c)
    if m_hist_act:
        idx = _extract_item_index(c)
        hist = get_clipboard_history()
        if not idx or not hist or idx < 1 or idx > len(hist):
            speak(f"Clipboard history only has {len(hist)} item{'s' if len(hist) != 1 else ''}.")
            return True
        chosen = hist[idx - 1]["text"]
        _clipboard_content = chosen
        _clipboard_type = _detect_type(chosen)
        _clipboard_last_accessed = _time.time()
        if "summarize" in c or "summarise" in c:
            summary = raw_query(
                f"Summarize this text in 2 spoken sentences. No markdown:\n\n{chosen[:2500]}",
                system="Summarize concisely for voice.",
            )
            speak(summary or chosen[:200])
            return True
        pyperclip.copy(chosen)
        play_earcon("ok")
        if c.startswith("paste"):
            import pyautogui
            _time.sleep(0.05)
            pyautogui.hotkey("ctrl", "v")
            speak(f"Pasted item {idx}.")
        else:
            speak(f"Copied item {idx} back to your clipboard.")
        return True

    # ── Follow-up within active session window ──────────────────
    # Only handles follow-ups (read it / summarize it / open it etc.)
    # if clipboard was accessed within the last 2 minutes.
    # This prevents clipboard from stealing "summarize it" commands
    # that belong to a recently uploaded file.
    if clipboard_session_active() and _handle_follow_up(command):
        _clipboard_last_accessed = _time.time()   # keep session alive
        return True

    # ── Explicit clipboard activation trigger ───────────────────
    if not any(t in c for t in TRIGGERS):
        return False

    # ── Read clipboard ──────────────────────────────────────────
    try:
        content = pyperclip.paste()
    except Exception as e:
        log.error(f"[Clipboard] Read error: {e}")
        speak("I couldn't access the clipboard.")
        return True

    if not content or not content.strip():
        speak("Your clipboard is empty. Copy something first.")
        return True

    content = content.strip()
    _record_to_ring(content)
    _clipboard_content       = content
    _clipboard_type          = _detect_type(content)
    _clipboard_last_accessed = _time.time()    # ← start session timer

    preview = content[:80].replace("\n", " ").strip()

    # ── Type-specific response ──────────────────────────────────
    if _clipboard_type == "youtube_url":
        speak(
            f"I see a YouTube link in your clipboard. "
            f"Say 'summarize it' to get a summary, or 'open it' to watch."
        )

    elif _clipboard_type == "url":
        speak(
            f"I see a web link: {preview}. "
            f"Say 'open it' to open it, or 'summarize it' to get a page summary."
        )

    elif _clipboard_type == "code":
        lines = content.count("\n") + 1
        speak(
            f"I see {lines} lines of code in your clipboard. "
            f"Say 'explain it', 'fix it', or 'save it' to Nova Code Helper."
        )

    elif _clipboard_type == "long_text":
        words = len(content.split())
        speak(
            f"I see a {words}-word text in your clipboard. "
            f"Say 'summarize it', 'read it', or 'translate it'."
        )

    elif _clipboard_type == "short_text":
        speak(
            f"Clipboard contains: {preview}. "
            f"Say 'summarize it', 'read it', or 'translate it'."
        )

    elif _clipboard_type == "email":
        speak(
            f"I see the email address {content.strip()}. "
            f"Say 'send an email to this' to compose a message."
        )

    elif _clipboard_type == "phone":
        speak(
            f"I see a phone number: {content.strip()}. "
            f"Say 'send a WhatsApp message to this number'."
        )

    else:
        speak(f"Clipboard contains: {preview}.")

    return True