# actions/macros.py
"""Command Macros & Conditional Smart Desktop Profiles with thread-safe atomic storage."""
from datetime import datetime
import re
import threading
import time
from config.settings import DATA_DIR
from core.logger import log
from core.storage import atomic_write_json, read_json
from core.voice import speak

MACROS_FILE = DATA_DIR / "macros.json"
PROFILES_FILE = DATA_DIR / "profiles.json"

_DEFAULT_PROFILES: dict[str, dict] = {
    "work mode": {
        "steps": ["mute spotify", "focus vs code", "set volume to 40"],
        "condition": {"after": "08:00", "before": "20:00"},
        "description": "Focus code editor, mute music, moderate volume.",
    },
    "study mode": {
        "steps": ["mute discord", "mute spotify", "start a 25-minute focus session"],
        "condition": {},
        "description": "Silence distractions and start a 25-minute Pomodoro timer.",
    },
    "night wind-down": {
        "steps": ["set brightness to 30", "set volume to 25", "what's on my calendar tomorrow"],
        "condition": {"after": "20:00"},
        "description": "Dim screen, lower volume, preview tomorrow's calendar.",
    },
}

_lock = threading.RLock()
_recording: bool = False
_recording_name: str = ""
_recorded_commands: list[str] = []


def is_recording() -> bool:
    return _recording


def get_recording_name() -> str:
    return _recording_name


def capture_command(command: str) -> None:
    with _lock:
        _recorded_commands.append(command)
        count = len(_recorded_commands)
    speak(f"Got it. Step {count} recorded. Say another command or 'stop recording' when done.")
    log.info(f"[Macro] Captured step {count}: '{command}'")


def _load() -> dict:
    with _lock:
        data = read_json(MACROS_FILE, {})
        return data if isinstance(data, dict) else {}


def _save(macros: dict) -> None:
    with _lock:
        atomic_write_json(MACROS_FILE, macros, indent=2)


def list_macros() -> dict[str, list[str]]:
    return _load()


def save_macro(name: str, steps: list[str]) -> bool:
    clean_name = name.strip().lower()
    clean_steps = [s.strip() for s in steps if s and s.strip()]
    if not clean_name or not clean_steps:
        return False
    macros = _load()
    macros[clean_name] = clean_steps
    _save(macros)
    return True


def delete_macro(name: str) -> bool:
    macros = _load()
    if name in macros:
        del macros[name]
        _save(macros)
        return True
    return False


def run_macro_by_name(name: str, source: str = "text") -> bool:
    macros = _load()
    key = name if name in macros else next((k for k in macros if name.lower() in k.lower()), None)
    if not key:
        return False
    commands = list(macros[key])
    count = len(commands)
    speak(f"Running '{key}' — {count} step{'s' if count != 1 else ''}.")
    log.info(f"[Macro] Running '{key}': {commands}")

    def _execute_sequence():
        from core.command_router import route
        from core.engine import get_assistant
        asst = get_assistant()
        for i, cmd in enumerate(commands, 1):
            log.info(f"[Macro] Step {i}/{count}: '{cmd}'")
            try:
                route(asst, cmd, source=source)
                time.sleep(0.5)
            except Exception as e:
                log.error(f"[Macro] Step {i} failed: {e}")
                speak(f"Step {i} failed. Continuing.")

    threading.Thread(target=_execute_sequence, daemon=True, name="MacroRunner").start()
    return True


# ── Conditional Smart Desktop Profiles ─────────────────────

def _load_profiles() -> dict[str, dict]:
    with _lock:
        if not PROFILES_FILE.exists():
            seeded = {k: dict(v) for k, v in _DEFAULT_PROFILES.items()}
            atomic_write_json(PROFILES_FILE, seeded, indent=2)
            return seeded
        data = read_json(PROFILES_FILE, {})
        return data if isinstance(data, dict) else {}


def _save_profiles(profiles: dict[str, dict]) -> None:
    with _lock:
        atomic_write_json(PROFILES_FILE, profiles, indent=2)


def list_profiles() -> dict[str, dict]:
    return _load_profiles()


def save_profile(
    name: str,
    steps: list[str],
    condition: dict | None = None,
    description: str = "",
) -> bool:
    clean_name = re.sub(r"\s+", " ", (name or "").strip().lower())
    clean_steps = [s.strip() for s in steps if s and s.strip()]
    if not clean_name or not clean_steps:
        return False
    profiles = _load_profiles()
    profiles[clean_name] = {
        "steps": clean_steps,
        "condition": condition if isinstance(condition, dict) else {},
        "description": description.strip(),
    }
    _save_profiles(profiles)
    return True


def delete_profile(name: str) -> bool:
    profiles = _load_profiles()
    key = name.strip().lower()
    if key in profiles:
        del profiles[key]
        _save_profiles(profiles)
        return True
    return False


def evaluate_condition(cond: dict | None, now: datetime | None = None) -> tuple[bool, str]:
    """Evaluate time-of-day & battery conditions for a smart routine."""
    if not cond:
        return True, ""
    cur = now or datetime.now()
    cur_hhmm = cur.strftime("%H:%M")
    after = str(cond.get("after", "") or "").strip()
    before = str(cond.get("before", "") or "").strip()

    if after and before:
        if after <= before:
            if not (after <= cur_hhmm <= before):
                return False, f"scheduled between {after} and {before}"
        else:
            if not (cur_hhmm >= after or cur_hhmm <= before):
                return False, f"scheduled between {after} and {before}"
    elif after and cur_hhmm < after:
        return False, f"scheduled after {after}"
    elif before and cur_hhmm > before:
        return False, f"scheduled before {before}"

    min_bat = cond.get("min_battery")
    if min_bat is not None:
        try:
            import psutil
            bat = psutil.sensors_battery()
            if bat is not None and bat.percent < int(min_bat):
                return False, f"requires battery >= {min_bat}%"
        except Exception:
            pass
    return True, ""


def run_profile_by_name(name: str, source: str = "text", check_condition: bool = False) -> bool:
    profiles = _load_profiles()
    low = (name or "").lower().strip()
    key = low if low in profiles else next((k for k in profiles if low and (low in k or k in low)), None)
    if not key:
        return False

    prof = profiles[key]
    steps = list(prof.get("steps") or [])
    if not steps:
        return False

    if check_condition:
        ok, reason = evaluate_condition(prof.get("condition"))
        if not ok:
            speak(f"Skipped '{key}' ({reason}).")
            return True

    speak(f"Activating {key} — {len(steps)} step{'s' if len(steps) != 1 else ''}.")
    log.info(f"[Profile] Activating '{key}': {steps}")

    def _exec():
        from core.command_router import route
        from core.engine import get_assistant
        asst = get_assistant()
        for i, cmd in enumerate(steps, 1):
            try:
                route(asst, cmd, source=source)
                time.sleep(0.45)
            except Exception as e:
                log.error(f"[Profile] '{key}' step {i} failed: {e}")

    threading.Thread(target=_exec, daemon=True, name="ProfileRunner").start()
    return True


TRIGGERS = (
    "record", "save this as", "stop recording", "done recording",
    "run ", "execute ", "activate ", "enable ",
    "work mode", "study mode", "night wind-down", "wind down",
    "list my routines", "list routines", "list my macros", "show routines",
    "list profiles", "show profiles", "conditional routines",
    "delete routine", "delete macro", "remove routine",
)

_RECORD_START = ("record", "save this as", "start recording")
_RECORD_STOP  = ("stop recording", "done recording", "finish recording", "save routine")
_LIST         = (
    "list my routines", "list routines", "list my macros",
    "show routines", "what routines", "what macros",
    "list profiles", "show profiles", "list desktop profiles",
)
_DELETE       = ("delete routine", "delete macro", "remove routine", "remove macro")


def _extract_name(command: str, prefixes: tuple) -> str:
    c = command.lower().strip()
    for prefix in sorted(prefixes, key=len, reverse=True):
        if c.startswith(prefix):
            return c[len(prefix):].strip().strip(".,!?")
    return c.strip()


def handle_macro(command: str) -> bool:
    global _recording, _recording_name, _recorded_commands
    c = command.lower().strip()

    if any(t in c for t in _RECORD_STOP):
        with _lock:
            if not _recording:
                return False
            if not _recorded_commands:
                _recording = False
                speak("No commands were recorded. Try again.")
                return True
            name = _recording_name
            steps = list(_recorded_commands)
            _recording = False
            _recording_name = ""
            _recorded_commands = []
        save_macro(name, steps)
        count = len(steps)
        speak(
            f"Routine '{name}' saved with {count} step{'s' if count != 1 else ''}. "
            f"Say 'run {name}' to use it anytime."
        )
        return True

    if any(t in c for t in _RECORD_START) and not _recording:
        name = _extract_name(command, _RECORD_START)
        if not name:
            speak("What should I name this routine? For example: record morning routine.")
            return True
        with _lock:
            _recording = True
            _recording_name = name
            _recorded_commands = []
        speak(f"Recording '{name}'. Say your commands one by one. Say 'stop recording' when done.")
        log.info(f"[Macro] Recording started: '{name}'")
        return True

    if any(t in c for t in ("conditional routines", "run active profiles", "auto routines")):
        ran = 0
        for pname, pdata in _load_profiles().items():
            cond = pdata.get("condition")
            if cond:
                ok, _ = evaluate_condition(cond)
                if ok:
                    run_profile_by_name(pname, source="text", check_condition=True)
                    ran += 1
        if not ran:
            speak("No conditional profiles match the current time or battery state.")
        return True

    # Profile activation ("activate work mode", "start study mode", "work mode", "night wind-down")
    from core.reply_context import get_reply_context
    ctx = get_reply_context()
    cmd_src = ctx.source if ctx else "voice"
    cleaned_cmd = re.sub(r"^(?:activate|enable|switch to|enter|start|turn on|run)\s+", "", c).strip(".,!? ")
    profiles = _load_profiles()
    if cleaned_cmd in profiles:
        return run_profile_by_name(cleaned_cmd, source=cmd_src, check_condition=False)

    if any(t in c for t in ("run ", "execute ")):
        name = _extract_name(command, ("run ", "execute "))
        macros = _load()
        match = name if name in macros else next((k for k in macros if name and (name in k or k in name)), None)
        if not match:
            if name in profiles or any(name and (name in k or k in name) for k in profiles):
                return run_profile_by_name(name, source=cmd_src, check_condition=False)
            if "routine" not in c and "macro" not in c and "profile" not in c:
                return False
            available = ", ".join(list(macros.keys()) + list(profiles.keys())) or "none saved yet"
            speak(f"I don't have a routine called '{name}'. Available routines: {available}.")
            return True
        run_macro_by_name(match, source=cmd_src)
        return True

    # Direct macro name match (e.g. "night routine", "hello routine", "gaming")
    raw_clean = c.strip(".,!? ")
    macros = _load()
    if raw_clean in macros:
        run_macro_by_name(raw_clean, source=cmd_src)
        return True

    if any(t in c for t in _LIST):
        macros = _load()
        prof_names = list(profiles.keys())
        mac_names = list(macros.keys())
        if not prof_names and not mac_names:
            speak("You have no saved routines. Say 'record' followed by a name to create one.")
            return True
        parts = []
        if prof_names:
            parts.append(f"profiles: {', '.join(prof_names)}")
        if mac_names:
            parts.append(f"macros: {', '.join(mac_names)}")
        speak("Available " + "; and ".join(parts) + ".")
        return True

    if any(t in c for t in _DELETE):
        name = _extract_name(command, _DELETE)
        if delete_macro(name):
            speak(f"Routine '{name}' deleted.")
        else:
            speak(f"I don't have a routine called '{name}'.")
        return True

    return False
