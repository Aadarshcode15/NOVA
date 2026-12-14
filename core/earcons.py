# core/earcons.py
"""Synthesized non-blocking audio earcons (chimes) played via pygame.mixer.Sound."""
import io
import os
import threading
import wave

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import numpy as np
import pygame

from config import user_config
from core.logger import log

_SAMPLE_RATE = 22050
_lock = threading.Lock()
_cache: dict[str, pygame.mixer.Sound] = {}


def _tone(freq_hz: float, duration_s: float, volume: float = 0.22) -> np.ndarray:
    n = max(1, int(_SAMPLE_RATE * duration_s))
    t = np.linspace(0.0, duration_s, n, endpoint=False, dtype=np.float32)
    wave_arr = np.sin(2.0 * np.pi * freq_hz * t) + 0.25 * np.sin(4.0 * np.pi * freq_hz * t)
    attack = min(n // 4, int(_SAMPLE_RATE * 0.008))
    env = np.exp(-t * (5.5 / max(0.02, duration_s)))
    if attack > 0:
        env[:attack] *= np.linspace(0.0, 1.0, attack, dtype=np.float32)
    return (wave_arr * env * volume).astype(np.float32)


def _to_sound(samples: np.ndarray) -> pygame.mixer.Sound:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    buf.seek(0)
    return pygame.mixer.Sound(file=buf)


def _build_sounds() -> None:
    specs = {
        "wake":    np.concatenate([_tone(523.25, 0.065, 0.20), _tone(783.99, 0.095, 0.22)]),
        "ok":      _tone(659.25, 0.055, 0.16),
        "dictate": _tone(880.00, 0.028, 0.10),
        "confirm": np.concatenate([_tone(587.33, 0.065, 0.22), _tone(880.00, 0.095, 0.24)]),
        "error":   np.concatenate([_tone(329.63, 0.075, 0.20), _tone(246.94, 0.105, 0.20)]),
    }
    for name, arr in specs.items():
        _cache[name] = _to_sound(arr)


def play_earcon(kind: str) -> None:
    """Play a crisp synthesized audio chime asynchronously (non-blocking)."""
    if not user_config.get("voice.earcons_enabled", True):
        return
    try:
        if not pygame.mixer.get_init():
            pygame.mixer.init()
        with _lock:
            if not _cache:
                _build_sounds()
            snd = _cache.get(kind)
        if snd is not None:
            snd.play()
    except Exception as e:
        log.debug(f"[Earcon] Skipped '{kind}': {e}")
