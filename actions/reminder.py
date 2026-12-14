# actions/reminder.py
"""
Reliable persistent in-app reminder manager + background scheduler.
Replaces fragile elevated schtasks / generated .py scripts with atomic JSON
storage (data/reminders.json), Windows toast + sound, UI callbacks, and voice alerts.
"""
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Callable

from config.settings import DATA_DIR
from core.logger import log
from core.storage import atomic_write_json, read_json
from core.voice import speak

REMINDERS_FILE = DATA_DIR / "reminders.json"
_lock = threading.RLock()
_scheduler_started = False
_stop_event = threading.Event()
_due_callbacks: list[Callable[[dict], None]] = []

TRIGGERS = (
    "remind me", "set a reminder", "set reminder", "reminder",
    "show my reminders", "list reminders", "my reminders",
    "delete reminder", "cancel reminder", "clear reminders",
)


def on_reminder_due(fn: Callable[[dict], None]) -> None:
    if fn not in _due_callbacks:
        _due_callbacks.append(fn)


def _load() -> list[dict]:
    with _lock:
        raw = read_json(REMINDERS_FILE, [])
        if not isinstance(raw, list):
            return []
        return [r for r in raw if isinstance(r, dict) and r.get("message")]


def _save(items: list[dict]) -> None:
    with _lock:
        atomic_write_json(REMINDERS_FILE, items, indent=2)


def list_reminders(include_done: bool = False) -> list[dict]:
    items = _load()
    if not include_done:
        items = [r for r in items if not r.get("done")]
    return sorted(items, key=lambda r: r.get("due_at", ""))


def add_reminder(message: str, dt: datetime) -> dict:
    item = {
        "id": uuid.uuid4().hex[:8],
        "message": message.strip()[:200],
        "due_at": dt.isoformat(timespec="seconds"),
        "done": False,
        "fired": False,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    with _lock:
        items = _load()
        items.append(item)
        _save(items)
    log.info(f"[Reminder] Scheduled '{item['message']}' for {item['due_at']}")
    return item


def mark_reminder_done(rem_id: str, done: bool = True) -> bool:
    with _lock:
        items = _load()
        for r in items:
            if r.get("id") == rem_id:
                r["done"] = done
                _save(items)
                return True
    return False


def delete_reminder(rem_id: str) -> bool:
    with _lock:
        items = _load()
        new_items = [r for r in items if r.get("id") != rem_id]
        if len(new_items) == len(items):
            return False
        _save(new_items)
        return True


def clear_completed_reminders() -> int:
    with _lock:
        items = _load()
        kept = [r for r in items if not r.get("done")]
        removed = len(items) - len(kept)
        if removed:
            _save(kept)
        return removed


def _parse(command: str) -> tuple[str | None, datetime | None]:
    """Parse reminder message and due datetime from natural voice/text command."""
    c = command.lower().strip()
    now = datetime.now()

    for filler in sorted([
        "please remind me to", "remind me to", "set a reminder to",
        "set a reminder for", "set reminder to", "set reminder for",
        "reminder to", "reminder for", "reminder at", "reminder",
        "remind me", "nova", "sora",
    ], key=len, reverse=True):
        c = c.replace(filler, "")
    c = c.strip()

    # "in half an hour" / "in an hour"
    if "half an hour" in c or "half hour" in c:
        dt = now + timedelta(minutes=30)
        msg = re.sub(r"\bin\s+(half an hour|half hour)\b", "", c).strip(" .,:!?")
        return msg or "Reminder", dt

    # "in X minutes/hours"
    m = re.search(r"\bin\s+(\d+)\s+(minute|minutes|min|mins|hour|hours|hr|hrs)\b", c)
    if m:
        amount = int(m.group(1))
        unit = m.group(2)
        dt = now + (timedelta(hours=amount) if unit.startswith(("h",)) else timedelta(minutes=amount))
        msg = re.sub(r"\bin\s+\d+\s+\w+\b", "", c).strip(" .,:!?")
        return msg or "Reminder", dt

    # "at H[:MM] [am/pm]"
    m = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", c)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        ampm = m.group(3)
        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            dt = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if "tomorrow" in c:
                if dt.date() == now.date():
                    dt += timedelta(days=1)
            elif dt <= now:
                dt += timedelta(days=1)
            msg = c.replace(m.group(0), "").replace("tomorrow", "").replace("today", "").strip(" .,:!?")
            return msg or "Reminder", dt

    # Fallback via dateparser for natural dates like "tomorrow morning" or "Friday at 5"
    try:
        import dateparser
        dt = dateparser.parse(
            c,
            settings={
                "PREFER_DATES_FROM": "future",
                "RETURN_AS_TIMEZONE_AWARE": False,
            },
        )
        if dt and dt > now:
            return c or "Reminder", dt
    except Exception:
        pass

    return None, None


def _deliver_reminder(rem: dict) -> None:
    msg = rem.get("message", "Reminder")
    log.info(f"[Reminder] Firing: {msg}")

    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        pass

    try:
        from win10toast import ToastNotifier
        ToastNotifier().show_toast("NOVA Reminder", msg, duration=8, threaded=True)
    except Exception as e:
        log.debug(f"[Reminder] Toast notification skipped: {e}")

    try:
        speak(f"Reminder: {msg}")
    except Exception:
        pass

    for cb in list(_due_callbacks):
        try:
            cb(rem)
        except Exception:
            pass


def _scheduler_loop() -> None:
    log.info("[Reminder] In-app reminder scheduler started.")
    while not _stop_event.is_set():
        try:
            now_iso = datetime.now().isoformat(timespec="seconds")
            due_items: list[dict] = []
            with _lock:
                items = _load()
                changed = False
                for r in items:
                    if not r.get("done") and not r.get("fired") and r.get("due_at", "") <= now_iso:
                        r["fired"] = True
                        r["done"] = True
                        due_items.append(dict(r))
                        changed = True
                if changed:
                    _save(items)
            for item in due_items:
                _deliver_reminder(item)
        except Exception as e:
            log.debug(f"[Reminder] Scheduler tick error: {e}")
        _stop_event.wait(15.0)


def start_reminder_scheduler() -> None:
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True
    _stop_event.clear()
    threading.Thread(target=_scheduler_loop, daemon=True, name="Reminder-Scheduler").start()


def stop_reminder_scheduler() -> None:
    global _scheduler_started
    _scheduler_started = False
    _stop_event.set()


def handle_reminder(command: str) -> bool:
    c = command.lower().strip()
    if not any(t in c for t in TRIGGERS):
        return False

    start_reminder_scheduler()

    # List reminders
    if any(k in c for k in ("show my reminders", "list reminders", "my reminders", "what reminders")):
        items = list_reminders()
        if not items:
            speak("You have no upcoming reminders.")
            return True
        summary = "; ".join(
            f"{r['message']} at {datetime.fromisoformat(r['due_at']).strftime('%I:%M %p').lstrip('0')}"
            for r in items[:4]
        )
        speak(f"You have {len(items)} upcoming reminder{'s' if len(items) != 1 else ''}: {summary}.")
        return True

    # Clear / cancel reminders
    if any(k in c for k in ("clear reminders", "delete all reminders", "cancel all reminders")):
        with _lock:
            _save([])
        speak("All reminders cleared.")
        return True

    if any(k in c for k in ("delete reminder", "cancel reminder", "remove reminder")):
        target = re.sub(r".*\b(delete|cancel|remove)\s+(the\s+)?reminder\s*", "", c).strip(" .,:!?")
        items = list_reminders()
        for r in items:
            if not target or target in r["message"].lower():
                delete_reminder(r["id"])
                speak(f"Cancelled reminder: {r['message']}.")
                return True
        speak("I couldn't find a matching reminder to cancel.")
        return True

    msg, dt = _parse(command)
    if dt is None:
        speak(
            "I couldn't figure out the time for that reminder. "
            "Try saying remind me to call mom at 6 PM, or remind me in 30 minutes."
        )
        return True

    add_reminder(msg or "Reminder", dt)
    time_fmt = dt.strftime("%I:%M %p").lstrip("0")
    tomorrow = (datetime.now() + timedelta(days=1)).date()
    if dt.date() == tomorrow:
        speak(f"Got it. I will remind you to {msg} tomorrow at {time_fmt}.")
    elif dt.date() == datetime.now().date():
        speak(f"Got it. I will remind you to {msg} at {time_fmt}.")
    else:
        speak(f"Got it. I will remind you to {msg} on {dt.strftime('%B %d')} at {time_fmt}.")
    return True
