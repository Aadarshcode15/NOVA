# core/command_router.py
"""Command routing, fast-path system handlers, bounded thread pool, and hybrid AI dispatch."""
from concurrent.futures import ThreadPoolExecutor
import datetime
import re
import threading

from config import user_config
from core.engine import (
    Engine,
    get_assistant,
    query_with_meta,
    raw_query,
    set_engine,
    set_routing_mode,
    stream_query,
)
from core.logger import log
from core import perf
from core.reply_context import ReplyContext, push_reply_context
from core.voice import clear_abort_for_new_turn, emit_response, speak, speak_tts_chunk, stop_speaking

_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="NovaCmd")


def submit_command(
    assistant: str,
    command: str,
    source: str = "voice",
    turn_id: str | None = None,
) -> None:
    """Execute a command asynchronously on the bounded command worker pool."""
    _EXECUTOR.submit(route, assistant, command, source, turn_id)


def shutdown_executor() -> None:
    _EXECUTOR.shutdown(wait=False, cancel_futures=True)


# ── Lazy action loaders ────────────────────────────────────
def _sys():
    from actions.system_control import handle_system
    return handle_system

def _window():
    from actions.window_control import handle_window_control
    return handle_window_control

def _dictation():
    from actions.dictation import handle_dictation_command
    return handle_dictation_command

def _spotify():
    from actions.spotify import handle_spotify
    return handle_spotify

def _whatsapp():
    from actions.whatsapp import handle_whatsapp
    return handle_whatsapp

def _weather_news():
    from actions.weather_news import handle_weather, handle_news_command
    return handle_weather, handle_news_command

def _reminder():
    from actions.reminder import handle_reminder
    return handle_reminder

def _todo():
    from actions.todo import handle_todo
    return handle_todo

def _memory():
    from actions.memory_handler import handle_memory
    return handle_memory

def _vision():
    from actions.screen_vision import handle_vision
    return handle_vision

def _youtube():
    from actions.youtube import handle_youtube
    return handle_youtube

def _files():
    from actions.file_manager import handle_files
    return handle_files

def _code():
    from actions.code_helper import handle_code
    return handle_code

def _desktop():
    from actions.desktop import handle_desktop
    return handle_desktop

def _search():
    from actions.web_search import handle_search
    return handle_search

def _calendar():
    from actions.calendar import handle_calendar
    return handle_calendar

def _email():
    from actions.email import handle_email
    return handle_email

def _journal():
    from actions.journal import handle_journal
    return handle_journal

def _browser():
    from actions.browser import handle_browser
    return handle_browser

def _file_analyzer():
    from actions.file_analyzer import handle_file_command
    return handle_file_command

def _clipboard():
    from actions.clipboard_assistant import handle_clipboard
    return handle_clipboard

def _macros():
    from actions.macros import handle_macro
    return handle_macro

def _focus():
    from actions.focus import handle_focus
    return handle_focus

def _meeting():
    from memory.proactive import handle_meeting_command
    return handle_meeting_command


# ── Fast built-in handlers ─────────────────────────────────

def _handle_interrupt(command: str) -> bool:
    norm = re.sub(r"[^\w\s]", "", (command or "").lower()).strip()
    norm = re.sub(r"^(?:hey\s+)?(?:nova|sora)\b[\s,]*", "", norm).strip()
    norm = re.sub(r"\bplease\b", "", norm).strip()
    norm = re.sub(r"\s+", " ", norm)
    triggers = {
        "stop talking", "stop speaking", "stop explaining", "stop reading",
        "stop talking now", "be quiet", "quiet", "silence", "pause talking",
        "hush", "shut up", "stop it", "enough", "stop", "wait", "wait a second",
        "hold on", "ok stop", "okay stop",
    }
    if norm in triggers or (len(norm.split()) <= 4 and norm.startswith(("stop talking", "stop speaking", "stop explaining", "be quiet", "shut up"))):
        stop_speaking()
        return True
    return False


def _handle_engine_switch(command: str) -> bool:
    c = command.lower()
    if any(k in c for k in ("smart routing", "auto routing", "auto engine", "enable smart route")):
        set_routing_mode("smart")
        user_config.set_value("ai.routing_mode", "smart")
        speak("Smart AI routing is now enabled.")
        return True
    if "switch to gemini" in c or "use gemini" in c:
        set_engine(Engine.GEMINI, manual=True)
        speak("Switched to Gemini.")
        return True
    if "switch to groq" in c or "use groq" in c:
        set_engine(Engine.GROQ, manual=True)
        speak("Switched to Groq.")
        return True
    if "switch to ollama" in c or "use ollama" in c or "go offline" in c:
        set_engine(Engine.OLLAMA, manual=True)
        speak("Switched to Ollama. Running locally now.")
        return True
    return False


def _handle_exit(command: str) -> bool:
    c = command.lower().strip()
    # Never hijack Windows OS power commands like "shut down my pc" or "cancel shutdown"
    if any(w in c for w in ("pc", "computer", "laptop", "windows", "system", "machine", "cancel")):
        return False
    if any(k in c for k in ("shut down", "shutdown", "exit nova", "goodbye nova", "stop nova", "quit nova", "exit sora", "stop sora")):
        speak("Signing off. Have a great day.")
        from core.voice import _fire
        threading.Timer(1.2, lambda: _fire("shutdown")).start()
        return True
    return False


def _handle_time_date(command: str) -> bool:
    c = command.lower().strip(" .?!,")
    time_hit = (
        re.search(r"\b(what'?s?|what is|tell me) (the )?time\b", c)
        or re.search(r"\bwhat time (is it|it is)\b", c)
        or c in ("time", "time please", "current time")
    )
    if time_hit:
        now = datetime.datetime.now()
        speak(f"It is {now.strftime('%I:%M %p').lstrip('0')}.")
        return True
    if re.search(r"\b(what'?s?|what is|today'?s?) (the )?date\b", c) or c in ("date", "today's date"):
        now = datetime.datetime.now()
        speak(f"Today is {now.strftime('%A, %B %d, %Y')}.")
        return True
    return False


def _handle_briefing(command: str) -> bool:
    triggers = (
        "morning briefing", "daily briefing",
        "give me my briefing", "start briefing",
        "run the briefing", "my briefing",
    )
    if not any(t in command for t in triggers):
        return False
    from memory.proactive import morning_briefing
    threading.Thread(target=morning_briefing, daemon=True, name="BriefingRunner").start()
    return True


def _handle_settings(command: str) -> bool:
    if not any(k in command for k in (
        "open settings", "show settings", "settings panel",
        "change settings", "configure nova",
    )):
        return False
    from core.voice import _fire
    _fire("open_settings")
    return True


def _handle_perf_stats(command: str) -> bool:
    triggers = (
        "performance stats", "how fast are you", "show me your speed",
        "response time", "show performance", "perf stats",
        "how is your performance",
    )
    if not any(t in command for t in triggers):
        return False
    stats = perf.get_session_stats()
    if not stats or "total" not in stats:
        speak("I don't have enough data yet. Try a few more commands first.")
        return True
    total = stats["total"]
    speak(
        f"Average response time is {total['avg']:.0f} milliseconds, "
        f"ranging from {total['min']:.0f} to {total['max']:.0f} milliseconds, "
        f"across {total['count']} commands this session."
    )
    return True


def _handle_history_search(command: str) -> bool:
    c = command.lower()
    triggers = (
        "search my history for", "search my conversations for",
        "search conversation history for", "find in my history",
        "what did i say about", "what did i ask about",
        "did we talk about", "did i ask you about",
        "search history for",
    )
    matched = next((t for t in triggers if t in c), None)
    if not matched:
        return False

    query_text = c.replace(matched, "").strip().strip(".,!?")
    if not query_text:
        speak("What would you like me to search for in our past conversations?")
        return True

    from core.conversation_log import search
    rows = search(query_text, limit=8)
    if not rows:
        speak(f"I couldn't find anything about {query_text} in our past conversations.")
        return True

    chronological = list(reversed(rows))
    context = "\n".join(f"{role}: {content}" for _, _, role, content in chronological)
    summary = raw_query(
        f"Here are excerpts from past conversations matching '{query_text}':\n\n"
        f"{context[:2000]}\n\n"
        f"Summarize in 2-3 spoken sentences what was discussed. No markdown.",
        system="You summarize conversation history for a voice assistant. Be brief and natural.",
    )
    speak(summary or f"I found {len(rows)} mentions of {query_text} in our past conversations.")
    return True


def _clean_for_chat_tts(text: str) -> str:
    """Strip markdown syntax so optional TTS on chat replies sounds natural."""
    cleaned = re.sub(r"```[\s\S]*?```", " Code snippet displayed in chat. ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"[#*_~>\-]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


# ── Main Router ───────────────────────────────────────────

def route(
    assistant: str,
    command: str,
    source: str = "voice",
    turn_id: str | None = None,
) -> None:
    from core.intent import classify
    from actions.macros import is_recording, capture_command
    from actions.journal import is_awaiting_note, capture_and_save

    asst = (assistant or get_assistant()).lower()
    if not turn_id:
        turn_id = perf.start_turn(source=source, preview=command)
    else:
        perf.set_current_turn(turn_id)

    speak_enabled = (source == "voice") or bool(user_config.get("voice.speak_typed_responses", False))
    ctx = ReplyContext(
        source=source,
        assistant=asst,
        speak_enabled=speak_enabled,
        turn_id=turn_id,
    )

    c = command.lower().strip()
    log.info(f"[Router] ({source}) {asst.upper()} -> {c}")

    with push_reply_context(ctx):
        try:
            from core.confirm import try_resolve_voice
            if try_resolve_voice(command):
                _finalize_silent_turn(ctx, command)
                return

            if is_awaiting_note():
                capture_and_save(command)
                _finalize_silent_turn(ctx, command)
                return

            if is_recording():
                from actions.macros import _RECORD_STOP
                if any(t in c for t in _RECORD_STOP):
                    _macros()(command)
                else:
                    capture_command(command)
                _finalize_silent_turn(ctx, command)
                return

            from actions.dictation import is_dictating, handle_dictated_input
            if is_dictating():
                handle_dictated_input(command)
                _finalize_silent_turn(ctx, command)
                return

            # Fast built-in handlers
            if _handle_interrupt(c):          _finalize_silent_turn(ctx, command); return
            clear_abort_for_new_turn()
            if _handle_exit(c):               _finalize_silent_turn(ctx, command); return
            if _handle_engine_switch(c):      _finalize_silent_turn(ctx, command); return

            # Compound multi-step requests -> structured tool-calling agent
            from core.agent import is_compound_command, run_agent
            if is_compound_command(command):
                handled, _ = run_agent(command, assistant=asst, source=source, turn_id=turn_id)
                if handled:
                    _finalize_silent_turn(ctx, command)
                    return

            if _handle_time_date(c):          _finalize_silent_turn(ctx, command); return
            if _handle_briefing(c):           _finalize_silent_turn(ctx, command); return
            if _handle_settings(command):     _finalize_silent_turn(ctx, command); return
            if _handle_history_search(command): _finalize_silent_turn(ctx, command); return
            if _handle_perf_stats(c):         _finalize_silent_turn(ctx, command); return
            if _meeting()(command):           _finalize_silent_turn(ctx, command); return
            if _focus()(command):             _finalize_silent_turn(ctx, command); return
            if _dictation()(command):         _finalize_silent_turn(ctx, command); return
            if _window()(command):            _finalize_silent_turn(ctx, command); return
            if _clipboard()(command):         _finalize_silent_turn(ctx, command); return
            if _file_analyzer()(command):     _finalize_silent_turn(ctx, command); return
            if _macros()(command):            _finalize_silent_turn(ctx, command); return

            # Intent classification
            intent = classify(command)
            category = intent.get("category", "general")
            confidence = intent.get("confidence", 0.5)
            log.info(f"[Intent] {category} ({confidence:.0%})")

            if confidence >= 0.78 and category != "general":
                handle_weather, handle_news = _weather_news()
                intent_map = {
                    "calendar":  lambda: _calendar()(command),
                    "email":     lambda: _email()(command),
                    "spotify":   lambda: _spotify()(c),
                    "weather":   lambda: handle_weather(c),
                    "news":      lambda: handle_news(c),
                    "reminder":  lambda: _reminder()(command),
                    "todo":      lambda: _todo()(c),
                    "whatsapp":  lambda: _whatsapp()(command),
                    "system":    lambda: _sys()(c),
                    "window":    lambda: _window()(command),
                    "focus":     lambda: _focus()(command),
                    "dictation": lambda: _dictation()(command),
                    "youtube":   lambda: _youtube()(command),
                    "files":     lambda: _files()(command),
                    "code":      lambda: _code()(command),
                    "desktop":   lambda: _desktop()(c),
                    "search":    lambda: _search()(c),
                    "memory":    lambda: _memory()(command),
                    "vision":    lambda: _vision()(c),
                    "browser":   lambda: _browser()(command),
                    "clipboard": lambda: _clipboard()(command),
                    "macro":     lambda: _macros()(command),
                    "journal":   lambda: _journal()(command),
                    "creative":  lambda: False,
                }
                handler = intent_map.get(category)
                if handler and handler():
                    _finalize_silent_turn(ctx, command)
                    return

            # Linear fallback for missed/low-confidence intents (code before sys so "build calculator" generates code)
            if _memory()(command):       _finalize_silent_turn(ctx, command); return
            if _calendar()(command):     _finalize_silent_turn(ctx, command); return
            if _macros()(command):       _finalize_silent_turn(ctx, command); return
            if _email()(command):        _finalize_silent_turn(ctx, command); return
            if _code()(command):         _finalize_silent_turn(ctx, command); return
            if _sys()(c):                _finalize_silent_turn(ctx, command); return
            if _spotify()(c):            _finalize_silent_turn(ctx, command); return
            if _whatsapp()(command):     _finalize_silent_turn(ctx, command); return
            if _reminder()(command):     _finalize_silent_turn(ctx, command); return
            if _journal()(command):      _finalize_silent_turn(ctx, command); return
            if _todo()(c):               _finalize_silent_turn(ctx, command); return

            handle_weather, handle_news = _weather_news()
            if handle_weather(c):        _finalize_silent_turn(ctx, command); return
            if handle_news(c):           _finalize_silent_turn(ctx, command); return
            if _vision()(c):             _finalize_silent_turn(ctx, command); return
            if _youtube()(command):      _finalize_silent_turn(ctx, command); return
            if _files()(command):        _finalize_silent_turn(ctx, command); return
            if _desktop()(c):            _finalize_silent_turn(ctx, command); return
            if _browser()(command):      _finalize_silent_turn(ctx, command); return
            if _search()(c):             _finalize_silent_turn(ctx, command); return

            # AI Fallback — hybrid voice streaming vs rich chat
            if source == "voice":
                full_text, used_engine = stream_query(
                    command,
                    on_sentence=lambda chunk: speak_tts_chunk(chunk, asst, turn_id=turn_id),
                    assistant=asst,
                    mode="voice",
                )
                emit_response(asst, full_text, source=source, engine=used_engine, turn_id=turn_id)
            else:
                full_text, used_engine = query_with_meta(command, assistant=asst, mode="chat")
                emit_response(asst, full_text, source=source, engine=used_engine, turn_id=turn_id)
                if ctx.speak_enabled:
                    spoken = _clean_for_chat_tts(full_text)
                    speak_tts_chunk(spoken, asst, turn_id=turn_id)
                else:
                    perf.mark_once("first_audio", turn_id=turn_id)
                    perf.end_turn(command_preview=command, turn_id=turn_id)

        except SystemExit:
            raise
        except Exception as e:
            import traceback
            log.error(f"[Router Error] '{command[:50]}'\n{traceback.format_exc()}")
            try:
                speak("Something went wrong. Please try again.")
            except Exception:
                pass
            _finalize_silent_turn(ctx, command)


def _finalize_silent_turn(ctx: ReplyContext, command: str) -> None:
    """Ensure perf turns finalize when no TTS audio is queued."""
    if not ctx.speak_enabled or not ctx.emitted:
        perf.mark_once("first_audio", turn_id=ctx.turn_id)
        perf.end_turn(command_preview=command, turn_id=ctx.turn_id)
