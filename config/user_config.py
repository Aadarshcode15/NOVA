# config/user_config.py
import copy
import threading
from typing import Any, Callable
from config.settings import (
    BASE_DIR,
    GROQ_MODEL,
    GROQ_INTENT_MODEL,
    GROQ_VISION_MODEL,
    GEMINI_MODEL,
    OLLAMA_MODEL,
    ACTIVE_DURATION_SECS,
    MIC_DEVICE_INDEX,
    DEFAULT_PTT_HOTKEY,
    TTS_SPEED,
)
from core.storage import atomic_write_json, read_json

CONFIG_FILE = BASE_DIR / "config" / "user_config.json"

_cfg_lock = threading.RLock()
_cfg_cache: dict | None = None
_listeners: list[Callable[[dict], None]] = []

# ── Defaults ───────────────────────────────────────────────
DEFAULTS: dict[str, Any] = {
    "ai": {
        "routing_mode":      "smart",   # "smart" | "manual"
        "default_engine":    "groq",
        "groq_model":        GROQ_MODEL,
        "groq_intent_model": GROQ_INTENT_MODEL,
        "groq_vision_model": GROQ_VISION_MODEL,
        "gemini_model":      GEMINI_MODEL,
        "ollama_model":      OLLAMA_MODEL,
    },
    "voice": {
        "language":              "en",
        "stt_mode":              "smart",   # "smart" | "local_first" | "offline"
        "groq_stt_model":        "whisper-large-v3",
        "gemini_stt_model":      "gemini-3-flash-preview",
        "moonshine_arch":        "medium-streaming",
        "vad_enabled":           True,
        "whisper_model":         "small.en",
        "nova_tts_engine":       "edge",        # "edge" | "kokoro"
        "sora_tts_engine":       "kokoro",      # "kokoro" | "edge"
        "nova_edge_voice":       "en-US-AndrewNeural",
        "nova_kokoro_voice":     "am_michael+am_fenrir",
        "sora_kokoro_voice":     "af_heart",
        "sora_edge_voice":       "en-US-AvaNeural",
        "energy_threshold":      600,
        "mic_device_index":      MIC_DEVICE_INDEX,
        "tts_speed":             TTS_SPEED,
        "speak_typed_responses": False,
        "ptt_hotkey":            DEFAULT_PTT_HOTKEY,
        "active_duration_secs":  ACTIVE_DURATION_SECS,
        "earcons_enabled":       True,
        "floating_hud_mode":     "auto",   # "auto" | "always" | "off"
        "barge_in_enabled":      True,
        "followup_window_secs":  8,
    },
    "briefing": {
        "time":     "08:00",
        "weather":  True,
        "calendar": True,
        "todo":     True,
        "news":     False,
    },
    "general": {
        "minimize_to_tray":          True,
        "city":                      "",
        "clipboard_history_enabled": False,
    },
}


def _merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _merge(result[k], v)
        else:
            result[k] = v
    return result


# ── Load / Save ────────────────────────────────────────────

def load(force_reload: bool = False) -> dict:
    """Load config, filling missing keys with defaults and caching in memory."""
    global _cfg_cache
    with _cfg_lock:
        if _cfg_cache is not None and not force_reload:
            return copy.deepcopy(_cfg_cache)
        raw = read_json(CONFIG_FILE, None)
        if isinstance(raw, dict):
            ai_raw = raw.get("ai", {})
            if isinstance(ai_raw, dict):
                if ai_raw.get("ollama_model") == "gemma4:4eb":
                    ai_raw["ollama_model"] = OLLAMA_MODEL
                if ai_raw.get("groq_intent_model") == "llama-3.1-8b-instant":
                    ai_raw["groq_intent_model"] = GROQ_INTENT_MODEL
                if ai_raw.get("groq_vision_model") == "qwen/qwen3.6-27b":
                    ai_raw["groq_vision_model"] = GROQ_VISION_MODEL
            merged = _merge(DEFAULTS, raw)
        else:
            merged = copy.deepcopy(DEFAULTS)
        _cfg_cache = merged
        return copy.deepcopy(merged)


def save(config: dict) -> None:
    """Persist config atomically, refresh cache, and notify listeners."""
    global _cfg_cache
    merged = _merge(DEFAULTS, config or {})
    with _cfg_lock:
        atomic_write_json(CONFIG_FILE, merged, indent=2)
        _cfg_cache = merged
        listeners = list(_listeners)
    for fn in listeners:
        try:
            fn(copy.deepcopy(merged))
        except Exception:
            pass


def on_change(fn: Callable[[dict], None]) -> None:
    """Register callback invoked whenever config is saved."""
    with _cfg_lock:
        if fn not in _listeners:
            _listeners.append(fn)


def get(key_path: str, default: Any = None) -> Any:
    """Read a nested value with dot notation, e.g. get('voice.language')."""
    cfg = load()
    for k in key_path.split("."):
        if not isinstance(cfg, dict) or k not in cfg:
            return default
        cfg = cfg[k]
    return cfg


def set_value(key_path: str, value: Any) -> None:
    """Write a nested value with dot notation and save."""
    with _cfg_lock:
        cfg = load()
        keys = key_path.split(".")
        node = cfg
        for k in keys[:-1]:
            if not isinstance(node.get(k), dict):
                node[k] = {}
            node = node[k]
        node[keys[-1]] = value
        save(cfg)


# ── Apply settings to running system ──────────────────────

def apply_all() -> None:
    """Call once at startup to apply saved settings."""
    cfg = load()
    ai = cfg.get("ai", {})
    routing_mode = ai.get("routing_mode", "smart")
    apply_engine(ai.get("default_engine", "groq"), manual=(routing_mode == "manual"))
    apply_language(cfg.get("voice", {}).get("language", "en"))
    apply_energy_threshold(cfg.get("voice", {}).get("energy_threshold", 600))
    apply_briefing_config(cfg)
    apply_clipboard_history(bool(cfg.get("general", {}).get("clipboard_history_enabled", False)))


def apply_engine(engine_str: str, manual: bool | None = None) -> None:
    from core.engine import set_engine, Engine
    mapping = {"gemini": Engine.GEMINI, "groq": Engine.GROQ, "ollama": Engine.OLLAMA}
    e = mapping.get((engine_str or "").lower())
    if e:
        if manual is None:
            manual = get("ai.routing_mode", "smart") == "manual"
        set_engine(e, manual=manual)


def apply_routing_mode(mode: str) -> None:
    from core.engine import set_routing_mode
    set_routing_mode(mode)


def apply_language(lang: str) -> None:
    from core.lang_state import set_lang
    set_lang(lang)


def apply_energy_threshold(value: int) -> None:
    """Update mic sensitivity in the running voice pipeline."""
    try:
        import core.voice as voice_module
        if hasattr(voice_module, "set_energy_threshold"):
            voice_module.set_energy_threshold(int(value))
    except Exception:
        pass


def apply_briefing_time(new_time: str) -> None:
    """Reschedule the morning briefing without restarting."""
    try:
        from memory.proactive import reschedule_briefing
        reschedule_briefing(new_time)
    except Exception:
        pass


def apply_briefing_sections(sections: dict) -> None:
    """Toggle briefing sections (weather/calendar/todo/news) at runtime."""
    try:
        from memory.proactive import BRIEFING_CONFIG
        BRIEFING_CONFIG.update(sections)
    except Exception:
        pass


def apply_briefing_config(cfg: dict) -> None:
    b = cfg.get("briefing", {})
    apply_briefing_sections({
        "weather":  b.get("weather",  True),
        "calendar": b.get("calendar", True),
        "todo":     b.get("todo",     True),
        "news":     b.get("news",     False),
    })


def apply_clipboard_history(enabled: bool) -> None:
    """Enable or disable the opt-in 15-item clipboard history ring."""
    try:
        from actions.clipboard_assistant import set_history_enabled
        set_history_enabled(bool(enabled))
    except Exception:
        pass
