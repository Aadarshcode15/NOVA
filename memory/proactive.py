# memory/proactive.py
import re
import time
import threading
import webbrowser
import schedule
from datetime import datetime, timedelta
from core.logger import log


# ── Briefing sections (toggle each on/off) ─────────────────
BRIEFING_CONFIG = {
    "greeting":  True,
    "date":      True,
    "weather":   True,
    "calendar":  True,
    "todo":      True,
    "news":      False,   # off by default — too long for daily spoken briefing
}


def _get_user_name() -> str:
    """Pull user's first name from long-term memory."""
    try:
        from memory.memory_manager import load_memory
        memory   = load_memory()
        identity = memory.get("identity", {})
        for key, entry in identity.items():
            val = entry.get("value", "") if isinstance(entry, dict) else str(entry)
            # "my name is Raj" → "Raj"
            words = val.lower().split()
            if "name" in words and len(words) >= 3:
                return val.split()[-1].capitalize()
            if "name" in key.lower():
                return val.split()[-1].capitalize()
    except Exception:
        pass
    return ""


def morning_briefing() -> None:
    """
    Delivers a spoken morning briefing via NOVA.
    Can be triggered automatically (scheduler) or manually by voice.
    Each section queues to the async TTS worker — no blocking.
    """
    from core.voice import speak

    log.info("[Briefing] Starting morning briefing...")

    # ── 1. Greeting ─────────────────────────────────────
    if BRIEFING_CONFIG["greeting"]:
        hour = datetime.now().hour
        if hour < 12:   prefix = "Good morning"
        elif hour < 17: prefix = "Good afternoon"
        else:           prefix = "Good evening"

        name = _get_user_name()
        intro = f"{prefix}, {name}!" if name else f"{prefix}!"
        speak(f"{intro} Here is your daily briefing.")
        time.sleep(0.3)   # let TTS queue settle between sections

    # ── 2. Date ──────────────────────────────────────────
    if BRIEFING_CONFIG["date"]:
        today = datetime.now().strftime("%A, %B %d")
        speak(f"Today is {today}.")
        time.sleep(0.2)

    # ── 3. Weather ───────────────────────────────────────
    if BRIEFING_CONFIG["weather"]:
        try:
            from actions.weather_news import handle_weather
            handle_weather("weather")
            time.sleep(0.2)
        except Exception as e:
            log.error(f"[Briefing] Weather section failed: {e}")

    # ── 4. Calendar ──────────────────────────────────────
    if BRIEFING_CONFIG["calendar"]:
        try:
            from actions.calendar import handle_calendar
            handle_calendar("what's on my calendar today")
            time.sleep(0.2)
        except Exception as e:
            log.warning(f"[Briefing] Calendar section skipped: {e}")

    # ── 5. Todo list ─────────────────────────────────────
    if BRIEFING_CONFIG["todo"]:
        try:
            from actions.todo import _load as load_todos
            todos = load_todos()
            if todos:
                count = len(todos)
                speak(f"You have {count} item{'s' if count > 1 else ''} on your to-do list.")
                for i, item in enumerate(todos[:3], 1):
                    speak(f"{i}. {item}")
                if count > 3:
                    speak(f"And {count - 3} more.")
            else:
                speak("Your to-do list is clear.")
            time.sleep(0.2)
        except Exception as e:
            log.error(f"[Briefing] Todo section failed: {e}")

    # ── 6. News (optional) ───────────────────────────────
    if BRIEFING_CONFIG["news"]:
        try:
            from actions.weather_news import _fetch_news
            _fetch_news("general")
            time.sleep(0.2)
        except Exception as e:
            log.error(f"[Briefing] News section failed: {e}")

    # ── Close ────────────────────────────────────────────
    speak("That is your briefing. Have a productive day!")
    log.info("[Briefing] Morning briefing complete.")


# ── Scheduler ──────────────────────────────────────────────

def reschedule_briefing(new_time: str) -> None:
    """Update the daily briefing schedule safely."""
    try:
        schedule.clear("briefing")
        schedule.every().day.at(new_time).do(morning_briefing).tag("briefing")
        log.info(f"[Briefing] Rescheduled daily at {new_time}")
    except Exception as e:
        log.warning(f"[Briefing] Reschedule failed for '{new_time}': {e}")


def _scheduler_loop() -> None:
    from config import user_config
    from config.settings import MORNING_BRIEFING_TIME
    brief_time = user_config.get("briefing.time", MORNING_BRIEFING_TIME) or MORNING_BRIEFING_TIME
    reschedule_briefing(brief_time)
    schedule.clear("meeting_radar")
    schedule.every(1).minutes.do(check_upcoming_meetings).tag("meeting_radar")

    while True:
        schedule.run_pending()
        time.sleep(30)


def start_briefing_scheduler() -> None:
    """Start the background scheduler. Call once at startup."""
    thread = threading.Thread(
        target = _scheduler_loop,
        daemon = True,
        name   = "Briefing-Scheduler"
    )
    thread.start()
    log.info("[Briefing] Scheduler started.")


# ── Pre-Meeting Radar & One-Command Join ───────────────────

_MEETING_URL_RE = re.compile(
    r"https?://[^\s<>\"')]+(?:meet\.google\.com|zoom\.us|teams\.microsoft\.com|webex\.com|meet\.jit\.si)[^\s<>\"')]*",
    re.IGNORECASE,
)
_ANY_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)

_meeting_lock = threading.Lock()
_notified_meeting_ids: set[str] = set()
_upcoming_meeting: dict | None = None


def extract_meeting_url(event: dict) -> str:
    """Extract Google Meet / Zoom / Teams link from a Calendar event."""
    if not isinstance(event, dict):
        return ""
    if event.get("hangoutLink"):
        return str(event["hangoutLink"]).strip()
    conf = event.get("conferenceData") or {}
    for ep in conf.get("entryPoints") or []:
        if ep.get("entryPointType") == "video" and ep.get("uri"):
            return str(ep["uri"]).strip()
    for field in (event.get("location", ""), event.get("description", "")):
        if field:
            m = _MEETING_URL_RE.search(field)
            if m:
                return m.group(0).rstrip(".,;:")
            m_any = _ANY_URL_RE.search(field)
            if m_any:
                return m_any.group(0).rstrip(".,;:")
    return ""


def _parse_event_dt(event: dict) -> datetime | None:
    start = (event.get("start") or {}).get("dateTime", "")
    if not start or "T" not in start:
        return None
    try:
        dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        return dt.astimezone() if dt.tzinfo else dt
    except Exception:
        return None


def _fetch_imminent_events(window_before_mins: int = 5, window_ahead_mins: int = 10) -> list[dict]:
    from actions.calendar import CREDS_FILE, TOKEN_FILE, TIMEZONE, _get_service
    from zoneinfo import ZoneInfo
    if not CREDS_FILE.exists() or not TOKEN_FILE.exists():
        return []
    tz = ZoneInfo(TIMEZONE)
    now = datetime.now(tz)
    t_min = (now - timedelta(minutes=window_before_mins)).isoformat()
    t_max = (now + timedelta(minutes=window_ahead_mins)).isoformat()
    service = _get_service()
    res = service.events().list(
        calendarId="primary",
        timeMin=t_min,
        timeMax=t_max,
        maxResults=5,
        singleEvents=True,
        orderBy="startTime",
    ).execute()
    return res.get("items", [])


def check_upcoming_meetings() -> None:
    """Alert 5 minutes before a calendar meeting starts (when Calendar token already exists)."""
    global _upcoming_meeting
    try:
        events = _fetch_imminent_events(window_before_mins=1, window_ahead_mins=6)
    except Exception as e:
        log.debug(f"[MeetingRadar] Skipped check: {e}")
        return

    if not events:
        return

    now = datetime.now().astimezone()
    for ev in events:
        eid = ev.get("id") or ev.get("summary", "")
        dt = _parse_event_dt(ev)
        if not dt:
            continue
        dt_aware = dt if dt.tzinfo else dt.astimezone()
        mins_until = (dt_aware - now).total_seconds() / 60.0
        if not (-1.0 <= mins_until <= 6.0):
            continue

        summary = (ev.get("summary") or "Calendar Meeting").strip()
        url = extract_meeting_url(ev)
        payload = {
            "id": eid,
            "summary": summary,
            "url": url,
            "minutes": max(0, int(round(mins_until))),
            "captured_at": time.time(),
        }
        with _meeting_lock:
            _upcoming_meeting = payload
            already = eid in _notified_meeting_ids
            if not already:
                _notified_meeting_ids.add(eid)

        if not already:
            try:
                from core.earcons import play_earcon
                from core.voice import _fire, speak
                play_earcon("confirm")
                _fire("meeting_alert", payload)
                mins_txt = "starting now" if payload["minutes"] <= 0 else f"starts in {payload['minutes']} minute{'s' if payload['minutes'] != 1 else ''}"
                hint = " Say 'join meeting' to open it." if url else ""
                speak(f"Meeting reminder: {summary} {mins_txt}.{hint}")
            except Exception as e:
                log.debug(f"[MeetingRadar] Notification failed: {e}")
        break


def get_upcoming_meeting() -> dict | None:
    with _meeting_lock:
        if _upcoming_meeting and (time.time() - _upcoming_meeting.get("captured_at", 0)) < 2700:
            return dict(_upcoming_meeting)
    return None


def join_current_meeting() -> tuple[bool, str]:
    """Launch the active/imminent meeting URL from cache or Google Calendar."""
    cached = get_upcoming_meeting()
    if cached and cached.get("url"):
        webbrowser.open(cached["url"])
        return True, f"Joining {cached['summary']}."

    try:
        events = _fetch_imminent_events(window_before_mins=15, window_ahead_mins=45)
        for ev in events:
            url = extract_meeting_url(ev)
            if url:
                summary = (ev.get("summary") or "your meeting").strip()
                with _meeting_lock:
                    global _upcoming_meeting
                    _upcoming_meeting = {
                        "id": ev.get("id", summary),
                        "summary": summary,
                        "url": url,
                        "minutes": 0,
                        "captured_at": time.time(),
                    }
                webbrowser.open(url)
                return True, f"Joining {summary}."
        if events:
            return False, f"Your next meeting ({events[0].get('summary', 'Untitled')}) has no video call link."
    except Exception as e:
        log.debug(f"[MeetingRadar] Join lookup error: {e}")
        return False, "Calendar isn't connected right now to look up your meeting link."

    return False, "I couldn't find an active or upcoming meeting in the next 45 minutes."


def handle_meeting_command(command: str) -> bool:
    c = re.sub(r"\s+", " ", command.lower().strip()).rstrip(".,!? ")
    triggers = (
        "join meeting", "join my meeting", "join the meeting",
        "join next meeting", "open meeting link", "open the meeting",
    )
    if not any(t in c for t in triggers):
        return False
    from core.earcons import play_earcon
    from core.voice import speak
    ok, msg = join_current_meeting()
    if ok:
        play_earcon("ok")
    speak(msg)
    return True