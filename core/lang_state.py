# core/lang_state.py
"""Thread-safe shared language state with automatic Indic-mode timeout."""
import threading
import time
from core.logger import log

LANG_NAMES = {"en": "English", "hi": "Hindi", "mr": "Marathi"}

_lock = threading.Lock()
_current_lang = "en"
_lang_set_time: float = 0.0
_AUTO_RESET_SECS = 300.0


def set_lang(lang: str) -> None:
    global _current_lang, _lang_set_time
    lang = (lang or "").lower()
    if lang in LANG_NAMES:
        with _lock:
            _current_lang = lang
            _lang_set_time = time.time()
        log.info(f"[Voice] Language -> {LANG_NAMES[lang]}")


def get_lang() -> str:
    global _current_lang
    with _lock:
        if _current_lang != "en" and _lang_set_time > 0:
            if time.time() - _lang_set_time > _AUTO_RESET_SECS:
                _current_lang = "en"
                log.info("[Voice] Language auto-reset to English (5min timeout).")
        return _current_lang
