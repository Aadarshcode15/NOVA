# actions/focus.py
"""
Focus / Pomodoro Timer with live countdown events, break transitions, and session history.
"""
from datetime import datetime
import re
import threading
import time

from config.settings import DATA_DIR
from core.earcons import play_earcon
from core.logger import log
from core.storage import atomic_write_json, read_json
from core.voice import _fire, speak

FOCUS_STATS_FILE = DATA_DIR / "focus_stats.json"

_lock = threading.RLock()
_state: dict = {
    "status": "idle",       # "idle" | "focus" | "break" | "paused"
    "prev_status": "focus",
    "label": "Focus Session",
    "remaining_secs": 0,
    "total_secs": 0,
    "sessions_today": 0,
    "date": "",
}
_ticker_started = False


def _load_today_count() -> int:
    today = datetime.now().strftime("%Y-%m-%d")
    data = read_json(FOCUS_STATS_FILE, {})
    if isinstance(data, dict) and data.get("date") == today:
        try:
            return int(data.get("sessions", 0))
        except Exception:
            return 0
    return 0


def _increment_today_count() -> int:
    today = datetime.now().strftime("%Y-%m-%d")
    count = _load_today_count() + 1
    atomic_write_json(FOCUS_STATS_FILE, {"date": today, "sessions": count})
    return count


def get_focus_state() -> dict:
    with _lock:
        today = datetime.now().strftime("%Y-%m-%d")
        if _state["date"] != today:
            _state["date"] = today
            _state["sessions_today"] = _load_today_count()
        return dict(_state)


def _emit_focus() -> None:
    _fire("focus_state", get_focus_state())


def _ensure_ticker() -> None:
    global _ticker_started
    with _lock:
        if _ticker_started:
            return
        _ticker_started = True
    threading.Thread(target=_ticker_loop, daemon=True, name="Focus-Ticker").start()


def _ticker_loop() -> None:
    while True:
        time.sleep(1.0)
        finished_kind = ""
        finished_label = ""
        with _lock:
            status = _state["status"]
            if status in ("focus", "break"):
                if _state["remaining_secs"] > 0:
                    _state["remaining_secs"] -= 1
                if _state["remaining_secs"] <= 0:
                    finished_kind = status
                    finished_label = _state["label"]
                    if status == "focus":
                        _state["sessions_today"] = _increment_today_count()
                    _state["status"] = "idle"
                    _state["total_secs"] = 0
        if status in ("focus", "break") or finished_kind:
            _emit_focus()
        if finished_kind == "focus":
            play_earcon("confirm")
            speak(f"{finished_label} complete! Time for a 5-minute break.")
            log.info("[Focus] Focus session completed.")
        elif finished_kind == "break":
            play_earcon("wake")
            speak("Break over! Ready for your next focus session.")
            log.info("[Focus] Break completed.")


def start_focus(minutes: int = 25, label: str = "Focus Session") -> dict:
    mins = max(1, min(180, int(minutes)))
    secs = mins * 60
    with _lock:
        _state["date"] = datetime.now().strftime("%Y-%m-%d")
        _state["sessions_today"] = _load_today_count()
        _state["status"] = "focus"
        _state["prev_status"] = "focus"
        _state["label"] = label
        _state["remaining_secs"] = secs
        _state["total_secs"] = secs
    _ensure_ticker()
    play_earcon("ok")
    _emit_focus()
    log.info(f"[Focus] Started {mins}m: {label}")
    return get_focus_state()


def start_break(minutes: int = 5) -> dict:
    mins = max(1, min(60, int(minutes)))
    secs = mins * 60
    with _lock:
        _state["status"] = "break"
        _state["prev_status"] = "break"
        _state["label"] = "Break"
        _state["remaining_secs"] = secs
        _state["total_secs"] = secs
    _ensure_ticker()
    play_earcon("ok")
    _emit_focus()
    log.info(f"[Focus] Started {mins}m break")
    return get_focus_state()


def pause_focus() -> bool:
    with _lock:
        if _state["status"] not in ("focus", "break"):
            return False
        _state["prev_status"] = _state["status"]
        _state["status"] = "paused"
    _emit_focus()
    return True


def resume_focus() -> bool:
    with _lock:
        if _state["status"] != "paused":
            return False
        _state["status"] = _state["prev_status"] or "focus"
    _emit_focus()
    return True


def stop_focus() -> bool:
    with _lock:
        if _state["status"] == "idle":
            return False
        _state["status"] = "idle"
        _state["remaining_secs"] = 0
        _state["total_secs"] = 0
    _emit_focus()
    return True


def _extract_minutes(c: str, default: int = 25) -> int:
    m = re.search(r"\b(\d{1,3})[-\s]*(?:min|mins|minute|minutes|m)\b", c)
    if m:
        return int(m.group(1))
    m_hr = re.search(r"\b(\d{1,2})[-\s]*(?:hr|hrs|hour|hours)\b", c)
    if m_hr:
        return int(m_hr.group(1)) * 60
    return default


_BREAK_RE = re.compile(
    r"\b(?:break\s+timer|(?:take|start|begin)\s+(?:a\s+)?(?:\d+[-\s]*(?:min|mins|minute|minutes|m)\s+)?break)\b"
)
_FOCUS_START_RE = re.compile(
    r"\b(?:start|begin)\s+(?:a\s+)?\d+[-\s]*(?:min|mins|minute|minutes|hr|hrs|hour|hours|m)\s+focus\b"
)

TRIGGERS = (
    "focus session", "focus timer", "pomodoro", "deep work",
    "break timer", "take a break", "start a break", "start break",
    "pause focus", "resume focus", "stop focus", "end focus", "cancel focus",
    "focus time left", "focus status", "how much focus time",
)


def handle_focus(command: str) -> bool:
    c = re.sub(r"\s+", " ", command.lower().strip()).rstrip(".,!? ")
    is_break = bool(_BREAK_RE.search(c))
    has_focus_trigger = is_break or any(t in c for t in TRIGGERS) or bool(_FOCUS_START_RE.search(c))
    if not has_focus_trigger:
        return False

    if any(k in c for k in ("stop focus", "end focus", "cancel focus", "stop pomodoro")):
        if stop_focus():
            speak("Focus timer stopped.")
        else:
            speak("No active focus session is running.")
        return True

    if "pause focus" in c or "pause pomodoro" in c:
        if pause_focus():
            speak("Focus timer paused.")
        else:
            speak("No active focus timer to pause.")
        return True

    if "resume focus" in c or "resume pomodoro" in c:
        if resume_focus():
            speak("Resuming focus session.")
        else:
            speak("No paused focus session.")
        return True

    if any(k in c for k in ("time left", "focus status", "how much focus")):
        st = get_focus_state()
        if st["status"] == "idle":
            speak(f"No focus session is active. You completed {st['sessions_today']} session{'s' if st['sessions_today'] != 1 else ''} today.")
        else:
            rem = st["remaining_secs"]
            mins, secs = rem // 60, rem % 60
            speak(f"{st['label']} ({st['status']}) has {mins} minutes and {secs} seconds remaining.")
        return True

    if is_break:
        mins = _extract_minutes(c, default=5)
        start_break(mins)
        speak(f"Started a {mins}-minute break timer.")
        return True

    mins = _extract_minutes(c, default=25)
    start_focus(mins, label=f"Focus ({mins}m)")
    speak(f"Started a {mins}-minute focus session. I will let you know when it is time for a break.")
    return True
