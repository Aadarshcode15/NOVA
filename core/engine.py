# core/engine.py
"""
Multi-engine AI backend (Groq, Gemini, Ollama) with:
- Thread-safe pooled HTTP clients for low latency
- Smart routing vs manual pinning
- Streaming LLM-to-TTS sentence chunking
- Automatic image compression for Vision APIs
"""
import base64
import io
import re
import threading
from collections import deque
from typing import Callable

from config.settings import (
    Engine, DEFAULT_ENGINE,
    GEMINI_API_KEY, GEMINI_MODEL,
    GROQ_API_KEY, GROQ_MODEL, GROQ_VISION_MODEL,
    OLLAMA_HOST, OLLAMA_MODEL, VISION_MODEL,
)
from config import user_config
from core.prompt import build_prompt
from core.logger import log
from core import perf


# ── Active State ───────────────────────────────────────────
_state_lock = threading.Lock()
_active_engine: str = DEFAULT_ENGINE
_active_assistant: str = "nova"
_routing_mode: str = "smart"   # "smart" | "manual"
_manual_override: bool = False


def get_engine() -> str:
    return _active_engine


def get_assistant() -> str:
    return _active_assistant


def get_routing_mode() -> str:
    return _routing_mode


def set_routing_mode(mode: str) -> None:
    global _routing_mode, _manual_override
    m = "manual" if (mode or "").lower() == "manual" else "smart"
    with _state_lock:
        _routing_mode = m
        _manual_override = (m == "manual")
    log.info(f"[Engine] Routing mode -> {m.upper()}")


def set_engine(engine: str, manual: bool = True) -> None:
    global _active_engine, _routing_mode, _manual_override
    if engine in (Engine.GEMINI, Engine.GROQ, Engine.OLLAMA):
        with _state_lock:
            _active_engine = engine
            _routing_mode = "manual" if manual else "smart"
            _manual_override = manual
        mode_note = "manual — smart routing paused" if manual else "preferred (smart routing active)"
        log.info(f"[Engine] Engine -> {engine.upper()} ({mode_note})")


def set_assistant(name: str) -> None:
    global _active_assistant
    if name.lower() in ("nova", "sora"):
        with _state_lock:
            _active_assistant = name.lower()
        clear_history()
        log.info(f"[Engine] Active assistant -> {_active_assistant.upper()} (history cleared)")


def toggle_assistant() -> str:
    new = "sora" if _active_assistant == "nova" else "nova"
    set_assistant(new)
    return new


# ── Pooled Singleton Clients ───────────────────────────────
_client_lock = threading.Lock()
_groq_client = None
_gemini_client = None
_ollama_client = None


def get_groq_client():
    """Return shared Groq client instance (HTTP keep-alive pool)."""
    global _groq_client
    if not GROQ_API_KEY:
        raise ValueError("GROQ_API_KEY is not configured.")
    with _client_lock:
        if _groq_client is None:
            from groq import Groq
            _groq_client = Groq(api_key=GROQ_API_KEY, timeout=20.0)
        return _groq_client


def get_gemini_client():
    """Return shared Google GenAI client instance."""
    global _gemini_client
    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is not configured.")
    with _client_lock:
        if _gemini_client is None:
            from google import genai
            _gemini_client = genai.Client(api_key=GEMINI_API_KEY)
        return _gemini_client


def get_ollama_client():
    """Return shared Ollama client instance."""
    global _ollama_client
    with _client_lock:
        if _ollama_client is None:
            from ollama import Client as OllamaClient
            _ollama_client = OllamaClient(host=OLLAMA_HOST)
        return _ollama_client


def reset_clients() -> None:
    """Clear pooled clients (e.g., if host/keys are reloaded)."""
    global _groq_client, _gemini_client, _ollama_client
    with _client_lock:
        _groq_client = None
        _gemini_client = None
        _ollama_client = None


def _model_for(key: str, default: str) -> str:
    val = user_config.get(key, default)
    return val.strip() if isinstance(val, str) and val.strip() else default


# ── Conversation History ────────────────────────────────────
_history_lock = threading.Lock()
_conversation_history: deque[dict] = deque(maxlen=20)

_engine_stats: dict[str, int] = {Engine.GEMINI: 0, Engine.GROQ: 0, Engine.OLLAMA: 0}


def get_engine_stats() -> dict:
    return dict(_engine_stats)


def log_engine_stats() -> None:
    total = sum(_engine_stats.values())
    if total == 0:
        return
    log.info(
        f"[Engine Stats] {total} total calls — "
        f"Gemini: {_engine_stats[Engine.GEMINI]} | "
        f"Groq: {_engine_stats[Engine.GROQ]} | "
        f"Ollama: {_engine_stats[Engine.OLLAMA]}"
    )


def add_to_history(role: str, content: str) -> None:
    with _history_lock:
        _conversation_history.append({"role": role, "content": content})


def get_history() -> list:
    with _history_lock:
        return list(_conversation_history)


def clear_history() -> None:
    with _history_lock:
        _conversation_history.clear()


def _log_conversation(assistant: str, role: str, content: str, engine: str = "") -> None:
    try:
        from core.conversation_log import log_message
        log_message(assistant, role, content, engine)
    except Exception as e:
        log.debug(f"[Engine] Conversation log skipped: {e}")


# ── Prompt Builders ────────────────────────────────────────

def _build_messages(assistant: str, mode: str = "voice", override_user_text: str | None = None) -> list:
    messages = [{"role": "system", "content": build_prompt(assistant, mode=mode)}]
    history = get_history()
    messages.extend(history)
    if override_user_text is not None and (not history or history[-1].get("content") != override_user_text):
        messages.append({"role": "user", "content": override_user_text})
    return messages


def _build_gemini_contents(text: str, assistant: str, mode: str = "voice") -> tuple[str, str]:
    history = get_history()
    past = history[:-1] if (history and history[-1].get("role") == "user") else history
    recent = past[-8:] if past else []
    system_prompt = build_prompt(assistant, mode=mode)
    if not recent:
        return system_prompt, text
    history_text = "\n".join(
        f"User: {m['content']}" if m["role"] == "user" else f"Assistant: {m['content']}"
        for m in recent
    )
    return system_prompt, f"{history_text}\n\nUser: {text}"


# ── Smart Engine Router ────────────────────────────────────
_OFFLINE_SIGNALS = (
    "offline", "local mode", "use local", "go private",
    "no internet", "use ollama",
)

_GEMINI_PATTERNS = [
    re.compile(r"\b(write|create|generate|draft|compose|build)\b"),
    re.compile(r"\b(explain|analyze|analyse|compare|evaluate|summarize|summarise)\b"),
    re.compile(r"\b(code|script|program|function|algorithm|debug|fix the)\b"),
    re.compile(r"\b(essay|letter|email|report|document|story|poem)\b"),
    re.compile(r"\b(why|how does|what causes|difference between|pros and cons)\b"),
    re.compile(r"\b(translate|convert|transform|refactor)\b"),
    re.compile(r"\b(step by step|in detail|thoroughly|in depth|walk me through)\b"),
    re.compile(r"\b(research|investigate|deep dive|breakdown)\b"),
]

_GROQ_PATTERNS = [
    re.compile(r"^(hi|hello|hey|good\s+(morning|evening|night|afternoon))\b"),
    re.compile(r"^(how are you|what'?s up|how'?s it going|you good)\b"),
    re.compile(r"^(thanks|thank you|cheers|ok|okay|sure|got it|cool|great|awesome|nice)\b"),
    re.compile(r"^(tell me a joke|say something|make me laugh|be funny)\b"),
    re.compile(r"^(who are you|what are you|what can you do|introduce yourself)\b"),
    re.compile(r"^(yes|no|maybe|definitely|absolutely|of course|certainly)\b"),
    re.compile(r"^(good job|well done|nice work|perfect|excellent)\b"),
]


def _smart_select_engine(text: str, preferred: str) -> str:
    if _routing_mode == "manual" or _manual_override:
        return preferred

    t = text.lower().strip()
    if any(k in t for k in _OFFLINE_SIGNALS):
        return Engine.OLLAMA

    if any(p.search(t) for p in _GEMINI_PATTERNS):
        if GEMINI_API_KEY:
            log.debug("[SmartRoute] Complex task -> GEMINI")
            return Engine.GEMINI
        return Engine.GROQ

    word_count = len(t.split())
    if word_count > 15 and GEMINI_API_KEY:
        log.debug(f"[SmartRoute] Long query ({word_count} words) -> GEMINI")
        return Engine.GEMINI

    if any(p.search(t) for p in _GROQ_PATTERNS) or word_count <= 8:
        return Engine.GROQ

    return preferred


# ── Engine Backends (Non-Streaming) ────────────────────────

def _query_gemini(text: str, assistant: str, mode: str = "voice") -> str:
    from google.genai import types
    client = get_gemini_client()
    sys_prompt, contents = _build_gemini_contents(text, assistant, mode=mode)
    model = _model_for("ai.gemini_model", GEMINI_MODEL)
    response = client.models.generate_content(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(system_instruction=sys_prompt),
    )
    return (response.text or "").strip()


def _groq_kwargs(model: str, max_tokens: int) -> dict:
    """Configure Groq completion parameters (gives reasoning models like gpt-oss headroom)."""
    kwargs: dict = {"max_tokens": max_tokens}
    if "gpt-oss" in (model or "").lower():
        kwargs["reasoning_effort"] = "low"
        kwargs["max_tokens"] = max(600, max_tokens)
    return kwargs


def _query_groq(text: str, assistant: str, mode: str = "voice") -> str:
    client = get_groq_client()
    model = _model_for("ai.groq_model", GROQ_MODEL)
    target_tokens = 280 if mode == "voice" else 1400
    resp = client.chat.completions.create(
        model=model,
        messages=_build_messages(assistant, mode=mode, override_user_text=text),
        **_groq_kwargs(model, target_tokens),
    )
    return (resp.choices[0].message.content or "").strip()


def _query_ollama(text: str, assistant: str, mode: str = "voice") -> str:
    client = get_ollama_client()
    model = _model_for("ai.ollama_model", OLLAMA_MODEL)
    resp = client.chat(
        model=model,
        messages=_build_messages(assistant, mode=mode, override_user_text=text),
    )
    return resp["message"]["content"].strip()


# ── Engine Backends (Streaming) ────────────────────────────

def _stream_groq(text: str, assistant: str, mode: str = "voice"):
    client = get_groq_client()
    model = _model_for("ai.groq_model", GROQ_MODEL)
    target_tokens = 280 if mode == "voice" else 1400
    stream = client.chat.completions.create(
        model=model,
        messages=_build_messages(assistant, mode=mode, override_user_text=text),
        stream=True,
        **_groq_kwargs(model, target_tokens),
    )
    for chunk in stream:
        delta = chunk.choices[0].delta.content if chunk.choices else None
        if delta:
            yield delta


def _stream_gemini(text: str, assistant: str, mode: str = "voice"):
    from google.genai import types
    client = get_gemini_client()
    sys_prompt, contents = _build_gemini_contents(text, assistant, mode=mode)
    model = _model_for("ai.gemini_model", GEMINI_MODEL)
    for chunk in client.models.generate_content_stream(
        model=model,
        contents=contents,
        config=types.GenerateContentConfig(system_instruction=sys_prompt),
    ):
        part = getattr(chunk, "text", None)
        if part:
            yield part


def _stream_ollama(text: str, assistant: str, mode: str = "voice"):
    client = get_ollama_client()
    model = _model_for("ai.ollama_model", OLLAMA_MODEL)
    for chunk in client.chat(
        model=model,
        messages=_build_messages(assistant, mode=mode, override_user_text=text),
        stream=True,
    ):
        part = chunk.get("message", {}).get("content", "")
        if part:
            yield part


_FALLBACK_CHAIN = {
    Engine.GEMINI: [Engine.GEMINI, Engine.GROQ,   Engine.OLLAMA],
    Engine.GROQ:   [Engine.GROQ,   Engine.GEMINI, Engine.OLLAMA],
    Engine.OLLAMA: [Engine.OLLAMA, Engine.GROQ,   Engine.GEMINI],
}

_ENGINE_FN = {
    Engine.GEMINI: _query_gemini,
    Engine.GROQ:   _query_groq,
    Engine.OLLAMA: _query_ollama,
}

_STREAM_FN = {
    Engine.GEMINI: _stream_gemini,
    Engine.GROQ:   _stream_groq,
    Engine.OLLAMA: _stream_ollama,
}


# ── Vision & Image Compression ─────────────────────────────

def prepare_image_for_vision(raw_bytes: bytes, max_dim: int = 1600, max_bytes: int = 2_400_000) -> tuple[str, str]:
    """
    Downscale and JPEG-compress oversized screenshots/images so vision requests
    never trigger HTTP 413 Request Entity Too Large and upload quickly.
    Returns (base64_str, mime_type).
    """
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(raw_bytes))
        w, h = img.size
        needs_resize = max(w, h) > max_dim
        needs_reencode = len(raw_bytes) > max_bytes or needs_resize or img.mode not in ("RGB", "L")
        if needs_reencode:
            if img.mode != "RGB":
                img = img.convert("RGB")
            if needs_resize:
                img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            quality = 85
            img.save(buf, format="JPEG", quality=quality, optimize=True)
            while buf.tell() > max_bytes and quality > 50:
                quality -= 10
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=quality, optimize=True)
            out = buf.getvalue()
            log.debug(f"[Vision] Compressed image {w}x{h} ({len(raw_bytes)//1024}KB -> {len(out)//1024}KB)")
            return base64.b64encode(out).decode("utf-8"), "image/jpeg"
    except Exception as e:
        log.debug(f"[Vision] Image compression skipped: {e}")

    mime = "image/png" if raw_bytes[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    return base64.b64encode(raw_bytes).decode("utf-8"), mime


def query_vision(image_b64: str, prompt: str, mime_type: str = "image/png") -> str:
    try:
        from google.genai import types
        raw = base64.b64decode(image_b64)
        comp_b64, comp_mime = prepare_image_for_vision(raw)
        client = get_gemini_client()
        model = _model_for("ai.gemini_model", VISION_MODEL)
        response = client.models.generate_content(
            model=model,
            contents=[
                types.Part.from_bytes(
                    data=base64.b64decode(comp_b64),
                    mime_type=comp_mime or mime_type,
                ),
                prompt,
            ],
        )
        return (response.text or "").strip()
    except Exception as e:
        log.error(f"[Vision Error] {e}")
        return "Vision analysis failed."


def query_vision_groq(image_b64: str, prompt: str) -> str:
    """Vision query via Groq with automatic resize/compression and Gemini fallback."""
    vision_model = _model_for("ai.groq_vision_model", GROQ_VISION_MODEL)
    raw = base64.b64decode(image_b64)
    comp_b64, mime_type = prepare_image_for_vision(raw)
    client = get_groq_client()

    for model in dict.fromkeys([vision_model, GROQ_VISION_MODEL]):
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime_type};base64,{comp_b64}"},
                            },
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
                max_tokens=360,
            )
            result = (resp.choices[0].message.content or "").strip()
            if result:
                log.info(f"[Vision] Groq vision ({model}) used.")
                return result
        except Exception as e:
            log.warning(f"[Vision] Groq vision ({model}) failed: {e}")

    return query_vision(image_b64, prompt)


# ── Raw Query (code gen, summarization, structured tasks) ──

_CODE_SYSTEM = (
    "You are an expert software developer and code generator.\n"
    "ABSOLUTE RULES — no exceptions:\n"
    "1. Return ONLY raw source code. Nothing else.\n"
    "2. NO markdown fences (no ``` or ```python or ```html)\n"
    "3. NO explanations, greetings, commentary, or personal messages\n"
    "4. NO references to the user or their interests\n"
    "5. Start the code on line 1, character 1\n"
    "6. Code must be complete, runnable, and well-commented\n"
)


def raw_query(
    prompt: str,
    system: str = _CODE_SYSTEM,
    engine: str | None = None,
    fallback_order: list | None = None,
) -> str:
    eng = (engine or _active_engine).lower()
    chain = fallback_order if fallback_order else _FALLBACK_CHAIN.get(eng, [eng])

    for attempt in chain:
        try:
            if attempt == Engine.GROQ:
                client = get_groq_client()
                groq_model = _model_for("ai.groq_model", GROQ_MODEL)
                resp = client.chat.completions.create(
                    model=groq_model,
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.2,
                    **_groq_kwargs(groq_model, 1600),
                )
                result = (resp.choices[0].message.content or "").strip()

            elif attempt == Engine.GEMINI:
                from google.genai import types
                client = get_gemini_client()
                response = client.models.generate_content(
                    model=_model_for("ai.gemini_model", GEMINI_MODEL),
                    contents=prompt,
                    config=types.GenerateContentConfig(system_instruction=system),
                )
                result = (response.text or "").strip()

            elif attempt == Engine.OLLAMA:
                client = get_ollama_client()
                resp = client.chat(
                    model=_model_for("ai.ollama_model", OLLAMA_MODEL),
                    messages=[
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ],
                )
                result = resp["message"]["content"].strip()
            else:
                continue

            if result:
                if attempt != eng:
                    log.warning(f"[Engine] raw_query fell back to {attempt.upper()}")
                log.info(f"[Engine] raw_query via {attempt.upper()} ({len(result)} chars)")
                return result

        except Exception as e:
            log.error(f"[Engine] raw_query {attempt.upper()} failed: {e}")
            continue

    return ""


# ── Main Query Entry Points ────────────────────────────────

def _log_engine_error(attempt: str, err: str) -> None:
    if "prepayment credits are depleted" in err or (
        "billing" in err.lower() and "RESOURCE_EXHAUSTED" in err
    ):
        log.error(
            "[Engine] GEMINI billing: prepayment credits depleted. "
            "Falling back to next engine."
        )
    else:
        log.error(f"[Engine] {attempt.upper()} failed: {err}")


def query_with_meta(
    text: str,
    assistant: str | None = None,
    engine: str | None = None,
    skip_history: bool = False,
    mode: str = "voice",
) -> tuple[str, str]:
    """Query the best/selected engine with fallback. Returns (response_text, engine_used)."""
    asst = (assistant or _active_assistant).lower()
    preferred = (engine or _active_engine).lower()
    eng = engine.lower() if engine else _smart_select_engine(text, preferred)

    if not skip_history:
        add_to_history("user", text)
        _log_conversation(asst, "user", text)

    if eng in _engine_stats:
        _engine_stats[eng] += 1

    if eng != preferred:
        log.info(f"[Engine] {preferred.upper()} -> {eng.upper()} (smart route) | {text[:50]}")
    else:
        log.info(f"[Engine] {eng.upper()} | {asst.upper()} <- {text[:60]}")

    response = ""
    used_engine = eng
    for attempt in _FALLBACK_CHAIN.get(eng, [eng]):
        try:
            fn = _ENGINE_FN.get(attempt)
            if not fn:
                continue
            result = fn(text, asst, mode=mode)
            if result and result.strip():
                if attempt != eng:
                    log.warning(f"[Engine] Fell back to {attempt.upper()}")
                response = result.strip()
                used_engine = attempt
                break
        except Exception as e:
            _log_engine_error(attempt, str(e))
            continue

    if not response:
        response = "I am having trouble connecting right now. Please try again."

    perf.mark("llm")

    if not skip_history:
        add_to_history("assistant", response)
        _log_conversation(asst, "assistant", response, used_engine)

    return response, used_engine


def query(
    text: str,
    assistant: str | None = None,
    engine: str | None = None,
    skip_history: bool = False,
    mode: str = "voice",
) -> str:
    """Backward-compatible wrapper returning only the response text."""
    response, _ = query_with_meta(
        text, assistant=assistant, engine=engine, skip_history=skip_history, mode=mode
    )
    return response


_SENTENCE_END_RE = re.compile(r"^(.*?[.!?])\s+(.*)$", re.DOTALL)


def stream_query(
    text: str,
    on_sentence: Callable[[str], None] | None = None,
    assistant: str | None = None,
    engine: str | None = None,
    skip_history: bool = False,
    mode: str = "voice",
) -> tuple[str, str]:
    """
    Stream LLM tokens and invoke on_sentence() as complete clauses/sentences arrive.
    Falls back cleanly if a provider fails before producing output.
    Returns (full_response, engine_used).
    """
    asst = (assistant or _active_assistant).lower()
    preferred = (engine or _active_engine).lower()
    eng = engine.lower() if engine else _smart_select_engine(text, preferred)

    if not skip_history:
        add_to_history("user", text)
        _log_conversation(asst, "user", text)

    if eng in _engine_stats:
        _engine_stats[eng] += 1

    log.info(f"[Engine:Stream] {eng.upper()} | {asst.upper()} <- {text[:60]}")

    full_response = ""
    used_engine = eng

    from core.reply_context import get_reply_context
    from core.voice import is_turn_aborted
    rctx = get_reply_context()
    active_turn_id = rctx.turn_id if rctx else None

    for attempt in _FALLBACK_CHAIN.get(eng, [eng]):
        stream_fn = _STREAM_FN.get(attempt)
        if not stream_fn:
            continue
        buffer = ""
        collected: list[str] = []
        try:
            for token in stream_fn(text, asst, mode=mode):
                if is_turn_aborted(active_turn_id):
                    log.info(f"[Engine:Stream] Turn aborted mid-explanation ({attempt.upper()}).")
                    break
                collected.append(token)
                buffer += token
                if on_sentence:
                    while True:
                        m = _SENTENCE_END_RE.match(buffer)
                        if not m:
                            break
                        sentence, rest = m.group(1).strip(), m.group(2)
                        if len(sentence) < 35:
                            break
                        on_sentence(sentence)
                        buffer = rest
            full_response = "".join(collected).strip()
            if full_response:
                if on_sentence and buffer.strip() and not is_turn_aborted(active_turn_id):
                    on_sentence(buffer.strip())
                if attempt != eng:
                    log.warning(f"[Engine:Stream] Fell back to {attempt.upper()}")
                used_engine = attempt
                break
        except Exception as e:
            _log_engine_error(attempt, str(e))
            if collected:
                # Already emitted partial speech — return what we got cleanly
                if on_sentence and buffer.strip():
                    on_sentence(buffer.strip())
                full_response = "".join(collected).strip()
                used_engine = attempt
                break
            continue

    if not full_response:
        full_response = "I am having trouble connecting right now. Please try again."
        if on_sentence:
            on_sentence(full_response)

    perf.mark("llm")

    if not skip_history:
        add_to_history("assistant", full_response)
        _log_conversation(asst, "assistant", full_response, used_engine)

    return full_response, used_engine
