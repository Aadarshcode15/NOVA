# core/prompt.py
"""Mode-aware system prompt builder for voice (concise TTS) and chat (rich UI)."""
from core.lang_state import get_lang
from memory.memory_manager import load_memory, format_memory_for_prompt

_PERSONA_HEADER = {
    "nova": "You are NOVA (Neural Operative Virtual Assistant), a highly intelligent male AI assistant. Personality: calm, precise, slightly formal but warm.",
    "sora": "You are SORA, a highly intelligent female AI assistant. Personality: warm, energetic, friendly.",
}

_VOICE_RULES = """Voice style: MAXIMUM 2 sentences. Never more. Be extremely concise.
No markdown, no bullet points, no special characters — your output is spoken aloud.
No preamble: never start with "Sure!", "Of course!", "Great!", "Certainly!", "I would be happy to". Answer directly.
CRITICAL LANGUAGE RULE:
- If language mode is English: ALWAYS respond in English only.
- If language mode is Hindi: respond in natural conversational Hindi using Devanagari script (keep short English tech/app names like ChatGPT, YouTube, VS Code as-is when natural).
  Example: "आपका काम हो गया है।"
- If language mode is Marathi: respond in natural conversational Marathi using Devanagari script (keep short English tech/app names as-is when natural).
  Example: "तुमचं काम झालं आहे."
Keep spoken phrasing smooth, warm, and natural."""

_CHAT_RULES = """Chat style: Respond directly and clearly in clean Markdown (use concise lists or fenced code blocks only when genuinely useful).
Skip empty filler preambles ("Sure!", "Of course!", "Happy to help!"). Keep answers focused, accurate, and easy to scan.
CRITICAL LANGUAGE RULE:
- If language mode is English: respond in English.
- If language mode is Hindi: respond in clear Hindi (Romanized Hinglish preferred unless user asks for Devanagari).
- If language mode is Marathi: respond in clear Marathi (Romanized preferred unless user asks for Devanagari)."""

NOVA_BASE = f"{_PERSONA_HEADER['nova']}\n{_VOICE_RULES}"
SORA_BASE = f"{_PERSONA_HEADER['sora']}\n{_VOICE_RULES}"


def build_prompt(assistant: str = "nova", mode: str = "voice") -> str:
    from datetime import datetime
    asst_key = "nova" if assistant.lower() == "nova" else "sora"
    persona = _PERSONA_HEADER[asst_key]
    rules = _VOICE_RULES if mode == "voice" else _CHAT_RULES
    now_str = datetime.now().strftime("%A, %B %d, %Y at %I:%M %p").lstrip("0")

    lang = get_lang()
    memory = load_memory()
    mem_str = format_memory_for_prompt(memory)

    lang_instruction = {
        "en": "Current language mode: ENGLISH. Respond in natural, conversational English.",
        "hi": "Current language mode: HINDI. Respond in natural Hindi (Devanagari script for voice clarity).",
        "mr": "Current language mode: MARATHI. Respond in natural Marathi (Devanagari script for voice clarity).",
    }.get(lang, "")

    try:
        from core.brain import get_full_brain_context
        brain_ctx = get_full_brain_context(include_voice_examples=(mode == "voice"))
    except Exception:
        brain_ctx = ""

    parts = []
    if mem_str:
        parts.append(mem_str)
    if brain_ctx:
        parts.append(brain_ctx)
    parts.append(f"{persona}\n{rules}")
    parts.append(f"Current local date & time: {now_str}.")
    if lang_instruction:
        parts.append(lang_instruction)
    return "\n".join(parts)
