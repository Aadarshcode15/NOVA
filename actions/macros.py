# actions/macros.py
"""Command Macros / Routines with thread-safe recording, atomic storage, and UI APIs."""
import threading
import time
from config.settings import DATA_DIR
from core.logger import log
from core.storage import atomic_write_json, read_json
from core.voice import speak

MACROS_FILE = DATA_DIR / "macros.json"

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


TRIGGERS = (
    "record", "save this as", "stop recording", "done recording",
    "run ", "execute ",
    "list my routines", "list routines", "list my macros", "show routines",
    "delete routine", "delete macro", "remove routine",
)

_RECORD_START = ("record", "save this as", "start recording")
_RECORD_STOP  = ("stop recording", "done recording", "finish recording", "save routine")
_LIST         = ("list my routines", "list routines", "list my macros", "show routines", "what routines", "what macros")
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

    if any(t in c for t in ("run ", "execute ")):
        name = _extract_name(command, ("run ", "execute "))
        macros = _load()
        match = name if name in macros else next((k for k in macros if name and (name in k or k in name)), None)
        if not match:
            if "routine" not in c and "macro" not in c:
                return False
            available = ", ".join(macros.keys()) if macros else "none saved yet"
            speak(f"I don't have a routine called '{name}'. Available routines: {available}.")
            return True
        from core.reply_context import get_reply_context
        ctx = get_reply_context()
        run_macro_by_name(match, source=ctx.source if ctx else "voice")
        return True

    # Direct macro name match (e.g. "night routine", "hello routine", "gaming")
    cleaned_cmd = c.strip(".,!? ")
    macros = _load()
    if cleaned_cmd in macros:
        from core.reply_context import get_reply_context
        ctx = get_reply_context()
        run_macro_by_name(cleaned_cmd, source=ctx.source if ctx else "voice")
        return True

    if any(t in c for t in _LIST):
        macros = _load()
        if not macros:
            speak("You have no saved routines. Say 'record' followed by a name to create one.")
            return True
        names = list(macros.keys())
        speak(f"You have {len(names)} routine{'s' if len(names) != 1 else ''}: {', '.join(names)}.")
        return True

    if any(t in c for t in _DELETE):
        name = _extract_name(command, _DELETE)
        if delete_macro(name):
            speak(f"Routine '{name}' deleted.")
        else:
            speak(f"I don't have a routine called '{name}'.")
        return True

    return False
