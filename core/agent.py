# core/agent.py
"""
Multi-Step Tool-Calling Agent for N.O.V.A:
  - Exposes N.O.V.A's action subsystems as structured function-calling tools
  - Supports compound & conditional requests across Groq, Gemini, and Ollama
  - Captures intermediate tool outputs cleanly via ReplyContext(capture=...)
  - Preserves dual UI + voice confirmation gates on emails, kill, delete, and power actions
"""
from datetime import datetime
import json
import re
from typing import Callable

from config.settings import (
    Engine,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    GROQ_API_KEY,
    GROQ_MODEL,
    OLLAMA_MODEL,
)
from core import perf
from core.engine import (
    _groq_kwargs,
    _model_for,
    get_assistant,
    get_engine,
    get_gemini_client,
    get_groq_client,
    get_ollama_client,
    get_routing_mode,
)
from core.logger import log
from core.reply_context import ReplyContext, push_reply_context
from core.voice import emit_response, speak, speak_tts_chunk

MAX_AGENT_STEPS = 6

# ── Compound Request Detector ──────────────────────────────
_ACTION_CLAUSES = (
    "calendar", "schedule", "meeting", "event", "free at", "busy",
    "email", "mail", "inbox", "gmail",
    "todo", "to-do", "task", "remind", "reminder", "alarm", "timer",
    "weather", "forecast", "news", "headlines",
    "volume", "mute", "unmute", "brightness", "screenshot", "battery",
    "focus ", "minimize", "maximize", "snap ", "close ", "kill ", "terminate ",
    "open ", "launch ", "pause", "resume", "next track", "previous track",
    "spotify", "music", "song", "tab", "scroll", "desktop",
    "search", "remember", "memory", "whatsapp", "message ", "file", "folder",
    "delete ", "shutdown", "shut down", "restart", "lock my pc", "recycle bin",
    "routine", "macro", "focus session", "pomodoro", "join meeting", "explain this error",
    "copy text from",
)
_SINGLE_COMMAND_PREFIXES = (
    "type ", "type this", "dictate ", "record ", "remember ",
)
_SPLIT_RE = re.compile(
    r"\b(?:and\s+then|and\s+if|after\s+that|before\s+that|then|also)\b|,?\s+\band\b|\s*;\s*|,\s+(?=(?:set|add|open|close|kill|mute|unmute|check|start|remind|play|pause|snap|focus|send)\b)",
    re.IGNORECASE,
)


def is_compound_command(command: str) -> bool:
    """
    Detect multi-step or conditional commands without adding latency to single fast-path commands.
    """
    c = re.sub(r"\s+", " ", (command or "").lower().strip())
    if not c or len(c.split()) <= 4:
        return False
    if c.startswith(_SINGLE_COMMAND_PREFIXES):
        return False
    # Never hijack code generation requests ("build a calculator in python with add and sub")
    if re.search(r"\b(in python|python|html|javascript|typescript|sql|script|program|code)\b", c) and re.match(
        r"^(write|create|build|make|generate|develop)\b", c
    ):
        return False
    # Never hijack single email/message payload bodies containing "and"
    if re.match(r"^(?:send|write|compose)\s+(?:an?\s+)?email\s+to\b", c) and "saying" in c:
        return False
    if re.match(r"^(?:send|message|text)\s+(?:on\s+)?whatsapp\b", c) and "saying" in c:
        return False

    parts = [p.strip(" ,;.") for p in _SPLIT_RE.split(c) if p and len(p.strip()) >= 4]
    if len(parts) < 2:
        return False

    action_parts = sum(1 for p in parts if any(kw in p for kw in _ACTION_CLAUSES))
    if action_parts >= 2:
        return True
    if (" and if " in c or " if i'm free" in c or " if i am free" in c) and action_parts >= 1:
        return True
    return False


# ── Tool Dispatch Wrappers ─────────────────────────────────

def _exec_handler(handler_fn: Callable[[str], bool], cmd: str) -> str:
    captured: list[str] = []
    ctx = ReplyContext(
        source="agent",
        assistant=get_assistant(),
        speak_enabled=False,
        capture=captured,
    )
    with push_reply_context(ctx):
        handled = bool(handler_fn(cmd))
    if captured:
        return "\n".join(captured)
    return "Action executed successfully." if handled else "Command did not match or execute in this tool."


def _tool_calendar(command: str) -> str:
    from actions.calendar import handle_calendar
    return _exec_handler(handle_calendar, command)


def _tool_email(command: str) -> str:
    from actions.email import handle_email
    return _exec_handler(handle_email, command)


def _tool_todo(command: str) -> str:
    from actions.todo import handle_todo
    return _exec_handler(handle_todo, command)


def _tool_reminder(command: str) -> str:
    from actions.reminder import handle_reminder
    return _exec_handler(handle_reminder, command)


def _tool_window_audio(command: str) -> str:
    from actions.window_control import handle_window_control
    return _exec_handler(handle_window_control, command)


def _tool_system(command: str) -> str:
    from actions.system_control import handle_system
    return _exec_handler(handle_system, command)


def _tool_weather_news(command: str) -> str:
    from actions.weather_news import handle_weather, handle_news_command
    res = _exec_handler(handle_weather, command)
    if "did not match" in res.lower():
        res = _exec_handler(handle_news_command, command)
    return res


def _tool_search(command: str) -> str:
    from actions.web_search import handle_search
    return _exec_handler(handle_search, command)


def _tool_spotify(command: str) -> str:
    from actions.spotify import handle_spotify
    return _exec_handler(handle_spotify, command)


def _tool_browser(command: str) -> str:
    from actions.browser import handle_browser
    return _exec_handler(handle_browser, command)


def _tool_memory(command: str) -> str:
    from actions.memory_handler import handle_memory
    return _exec_handler(handle_memory, command)


def _tool_files(command: str) -> str:
    from actions.file_manager import handle_files
    return _exec_handler(handle_files, command)


def _tool_macros(command: str) -> str:
    from actions.macros import handle_macro
    return _exec_handler(handle_macro, command)


def _tool_whatsapp(command: str) -> str:
    from actions.whatsapp import handle_whatsapp
    return _exec_handler(handle_whatsapp, command)


def _tool_dictation(command: str) -> str:
    from actions.dictation import handle_dictation_command
    return _exec_handler(handle_dictation_command, command)


def _tool_focus(command: str) -> str:
    from actions.focus import handle_focus
    return _exec_handler(handle_focus, command)


def _tool_vision(command: str) -> str:
    from actions.screen_vision import handle_vision
    return _exec_handler(handle_vision, command)


def _tool_meeting(command: str) -> str:
    from memory.proactive import handle_meeting_command
    return _exec_handler(handle_meeting_command, command)


# ── Unified Tool Specifications ────────────────────────────

_TOOL_SPECS: list[tuple[str, str, Callable[[str], str]]] = [
    (
        "calendar_action",
        "Check Google Calendar events/free time or schedule a new meeting/event. Pass natural phrases like "
        "'what is on my calendar tomorrow' or 'schedule Gym tomorrow at 4 PM'.",
        _tool_calendar,
    ),
    (
        "email_action",
        "Check/read emails or send an email (automatically prompts user confirmation before sending). "
        "Examples: 'check my unread emails', 'send an email to Raj saying running 10 mins late'.",
        _tool_email,
    ),
    (
        "todo_action",
        "Read, add, or manage items on the user's to-do list. Examples: 'show my to-do list', 'add buy milk to my to-do list'.",
        _tool_todo,
    ),
    (
        "reminder_action",
        "Set timed reminders/timers/alarms or list reminders. Example: 'remind me to stretch in 30 minutes'.",
        _tool_reminder,
    ),
    (
        "window_audio_control",
        "Focus/snap/minimize/maximize/close windows, adjust/mute per-app volume, control media keys, browser tabs/scroll, "
        "or guarded PC power/kill actions. Examples: 'focus chrome', 'close notepad', 'kill steam', 'mute spotify', "
        "'set chrome volume to 40', 'pause media', 'snap left'.",
        _tool_window_audio,
    ),
    (
        "system_control",
        "Open applications/websites, set master system volume or screen brightness, check battery, read clipboard, or screenshot. "
        "Examples: 'open vs code', 'set volume to 35', 'set brightness to 70', 'check battery'.",
        _tool_system,
    ),
    (
        "weather_news",
        "Check current weather/forecast or latest news headlines. Examples: 'what is the weather', 'tech news'.",
        _tool_weather_news,
    ),
    (
        "web_search",
        "Search the live web for facts, prices, scores, or documentation. Example: 'search Python 3.12 release features'.",
        _tool_search,
    ),
    (
        "spotify_action",
        "Play music/songs on Spotify or control playback ('play lo-fi beats on spotify', 'next song').",
        _tool_spotify,
    ),
    (
        "browser_action",
        "Navigate to websites, search Amazon/GitHub/LinkedIn/Flipkart, read active page, or click elements.",
        _tool_browser,
    ),
    (
        "files_action",
        "List files in Desktop/Downloads/Documents, find files, create file/folder, or delete a file (moves to Recycle Bin after confirmation).",
        _tool_files,
    ),
    (
        "memory_action",
        "Save a personal fact or recall remembered facts ('remember that my exam is Friday', 'what do you know about me').",
        _tool_memory,
    ),
    (
        "macro_action",
        "List or run saved user routines/macros ('run morning routine routine', 'list my routines').",
        _tool_macros,
    ),
    (
        "whatsapp_action",
        "Send a quick WhatsApp message directly or open WhatsApp.",
        _tool_whatsapp,
    ),
    (
        "dictation_action",
        "Start hands-free dictation mode or type text into focused apps ('dictation mode', 'type hello and send').",
        _tool_dictation,
    ),
    (
        "focus_action",
        "Start, pause, resume, check, or stop a Pomodoro focus/break timer ('start a 25-minute focus session', 'stop focus').",
        _tool_focus,
    ),
    (
        "vision_action",
        "Analyze active foreground window, explain errors on screen, summarize what is displayed, or OCR text to clipboard.",
        _tool_vision,
    ),
    (
        "meeting_action",
        "Open and join the user's imminent or active Google Meet / Zoom / Teams calendar meeting link ('join meeting').",
        _tool_meeting,
    ),
]

_TOOL_EXEC: dict[str, Callable[[str], str]] = {name: fn for name, _, fn in _TOOL_SPECS}

_CMD_SCHEMA = {
    "type": "object",
    "properties": {
        "command": {
            "type": "string",
            "description": "Clear single-step natural command phrase for this tool.",
        }
    },
    "required": ["command"],
}

_GROQ_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": _CMD_SCHEMA,
        },
    }
    for name, desc, _ in _TOOL_SPECS
]


def _gemini_tools():
    from google.genai import types
    decls = [
        types.FunctionDeclaration(
            name=name,
            description=desc,
            parameters_json_schema=_CMD_SCHEMA,
        )
        for name, desc, _ in _TOOL_SPECS
    ]
    return [types.Tool(function_declarations=decls)]


def _execute_tool(name: str, args: dict | str | None) -> str:
    fn = _TOOL_EXEC.get(name)
    if not fn:
        return f"Unknown tool '{name}'."
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            args = {"command": args}
    cmd = str((args or {}).get("command", "")).strip()
    if not cmd:
        return "Empty command provided."
    try:
        log.info(f"[Agent Tool] {name}({cmd!r})")
        out = fn(cmd)
        log.info(f"[Agent Obs]  {name} -> {out[:120]}")
        return out
    except Exception as e:
        log.error(f"[Agent Tool Error] {name}: {e}")
        return f"Tool '{name}' failed: {e}"


def _agent_system_prompt(assistant: str, mode: str) -> str:
    now_str = datetime.now().strftime("%A, %Y-%m-%d %H:%M")
    who = "N.O.V.A" if assistant == "nova" else "S.O.R.A"
    style = "concise (1-3 crisp spoken sentences, no markdown)" if mode == "voice" else "clear and concise"
    return (
        f"You are {who}, a multi-step Windows desktop & personal assistant agent. Current date/time: {now_str}.\n"
        "You have structured tools to execute OS, browser, calendar, email, todo, reminder, media, file, and search steps.\n"
        "Rules:\n"
        "1. Break compound requests into accurate sequential tool calls. When checking conditions (e.g., calendar availability), read first, inspect the observation, then perform the conditional follow-up tool only if appropriate.\n"
        "2. Do NOT fabricate tool results. Never pretend an action ran if you didn't call the tool.\n"
        "3. Destructive/sensitive actions (email send, kill process, delete file, PC power) automatically trigger UI+voice confirmation; respect cancelled outcomes honestly.\n"
        f"4. After completing steps, summarize what happened in a {style} reply."
    )


# ── Engine Agent Loops ─────────────────────────────────────

def _run_groq_agent(command: str, assistant: str, mode: str) -> str:
    if not GROQ_API_KEY:
        raise RuntimeError("GROQ_API_KEY missing")
    client = get_groq_client()
    model = _model_for("ai.groq_model", GROQ_MODEL)
    messages: list[dict] = [
        {"role": "system", "content": _agent_system_prompt(assistant, mode)},
        {"role": "user", "content": command},
    ]

    for step in range(MAX_AGENT_STEPS):
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=_GROQ_TOOLS,
            tool_choice="auto",
            **_groq_kwargs(model, 1200),
        )
        msg = resp.choices[0].message
        tool_calls = getattr(msg, "tool_calls", None) or []
        if not tool_calls:
            return (msg.content or "").strip()

        messages.append({
            "role": "assistant",
            "content": msg.content or None,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments or "{}",
                    },
                }
                for tc in tool_calls
            ],
        })
        for tc in tool_calls:
            obs = _execute_tool(tc.function.name, tc.function.arguments)
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": obs,
            })

    return "Completed the requested steps."


def _run_gemini_agent(command: str, assistant: str, mode: str) -> str:
    if not GEMINI_API_KEY:
        raise RuntimeError("GEMINI_API_KEY missing")
    from google.genai import types

    client = get_gemini_client()
    model = _model_for("ai.gemini_model", GEMINI_MODEL)
    tools = _gemini_tools()
    sys_prompt = _agent_system_prompt(assistant, mode)
    contents: list = [types.Content(role="user", parts=[types.Part.from_text(text=command)])]

    for step in range(MAX_AGENT_STEPS):
        resp = client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=sys_prompt,
                tools=tools,
            ),
        )
        fcalls = getattr(resp, "function_calls", None) or []
        if not fcalls:
            return (resp.text or "").strip()

        cands = getattr(resp, "candidates", None) or []
        if cands and getattr(cands[0], "content", None):
            contents.append(cands[0].content)

        response_parts = []
        for fc in fcalls:
            args = dict(fc.args) if getattr(fc, "args", None) else {}
            obs = _execute_tool(fc.name, args)
            response_parts.append(
                types.Part.from_function_response(
                    name=fc.name,
                    response={"result": obs},
                )
            )
        contents.append(types.Content(role="tool", parts=response_parts))

    return "Completed the requested steps."


def _run_ollama_agent(command: str, assistant: str, mode: str) -> str:
    client = get_ollama_client()
    model = _model_for("ai.ollama_model", OLLAMA_MODEL)
    tool_list = "\n".join(f"- {name}: {desc}" for name, desc, _ in _TOOL_SPECS)
    sys_prompt = (
        _agent_system_prompt(assistant, mode)
        + "\n\nAvailable tools:\n"
        + tool_list
        + '\nRespond ONLY with valid JSON: either {"tool": "<name>", "command": "<phrase>"} '
        + 'to call a tool, or {"final": "<summary>"} when done.'
    )
    messages = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": command},
    ]

    for _ in range(4):
        resp = client.chat(model=model, messages=messages, format="json")
        raw = (resp.get("message", {}).get("content", "") or "").strip()
        try:
            data = json.loads(raw)
        except Exception:
            if raw:
                return raw
            break
        if "final" in data:
            return str(data["final"]).strip()
        t_name = str(data.get("tool", "")).strip()
        t_cmd = str(data.get("command", "")).strip()
        if t_name and t_cmd:
            obs = _execute_tool(t_name, {"command": t_cmd})
            messages.append({"role": "assistant", "content": raw})
            messages.append({"role": "user", "content": f"Tool '{t_name}' result:\n{obs}"})
        else:
            break

    return ""


_AGENT_RUNNERS = {
    Engine.GROQ:   _run_groq_agent,
    Engine.GEMINI: _run_gemini_agent,
    Engine.OLLAMA: _run_ollama_agent,
}
_AGENT_CHAIN = {
    Engine.GROQ:   [Engine.GROQ, Engine.GEMINI, Engine.OLLAMA],
    Engine.GEMINI: [Engine.GEMINI, Engine.GROQ, Engine.OLLAMA],
    Engine.OLLAMA: [Engine.OLLAMA, Engine.GROQ, Engine.GEMINI],
}


def run_agent(
    command: str,
    assistant: str = "nova",
    source: str = "voice",
    turn_id: str | None = None,
) -> tuple[bool, str]:
    """
    Execute a multi-step command via structured tool calling, then emit & speak final reply.
    Returns (handled, final_text).
    """
    eng = get_engine()
    if get_routing_mode() == "manual":
        chain = [eng]
    else:
        chain = _AGENT_CHAIN.get(eng, [Engine.GROQ, Engine.GEMINI, Engine.OLLAMA])

    from core.reply_context import get_reply_context
    ctx = get_reply_context()
    speak_reply = ctx.speak_enabled if ctx is not None else (source == "voice")

    mode = "voice" if source == "voice" else "chat"
    for attempt in chain:
        runner = _AGENT_RUNNERS.get(attempt)
        if not runner:
            continue
        try:
            log.info(f"[Agent] Running via {attempt.upper()} for: '{command[:60]}'")
            reply = runner(command, assistant, mode)
            if reply:
                emit_response(assistant, reply, source=source, engine=f"agent/{attempt}", turn_id=turn_id)
                if speak_reply:
                    speak_tts_chunk(reply, assistant, turn_id=turn_id)
                else:
                    perf.mark_once("first_audio", turn_id=turn_id)
                    perf.end_turn(command_preview=command, turn_id=turn_id)
                return True, reply
        except Exception as e:
            log.error(f"[Agent] {attempt.upper()} failed: {e}")
            continue

    return False, ""
