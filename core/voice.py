# core/voice.py
"""
Persistent low-latency voice I/O pipeline:
  - Continuous sounddevice InputStream with pre-speech ring buffer & dynamic RMS gating
  - Real-time audio amplitude stream for UI orb & waveform
  - Zero-temp-file Kokoro TTS (in-memory WAV via pygame) + Edge TTS fallback
  - Self-echo text guard + TTS barge-in / interrupt + Push-to-Talk (PTT) trigger
"""
import asyncio
from collections import deque
from difflib import SequenceMatcher
import io
import os
import queue as _queue
import re
import tempfile
import threading
import time
import wave

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import numpy as np
import pygame
import speech_recognition as sr

from config import user_config
from config.settings import (
    ACTIVE_DURATION_SECS,
    GEMINI_API_KEY,
    MIC_DEVICE_INDEX,
    NOVA_NAME,
    NOVA_VOICE_EDGE,
    NOVA_VOICE_EDGE_HI,
    NOVA_VOICE_EDGE_MR,
    SAMPLE_RATE,
    SORA_NAME,
    SORA_VOICE_EDGE,
    SORA_VOICE_EDGE_HI,
    SORA_VOICE_EDGE_MR,
    TTS_SPEED,
)
from core import perf, stt_engine
from core.engine import get_assistant, set_assistant
from core.lang_state import get_lang, set_lang
from core.logger import log
from core.reply_context import get_reply_context


# ── States ──────────────────────────────────────────────────
class VoiceState:
    IDLE      = "idle"
    LISTENING = "listening"
    THINKING  = "thinking"
    SPEAKING  = "speaking"
    SLEEPING  = "sleeping"
    MUTED     = "muted"


class NovaState:
    SLEEP  = "sleep"
    ACTIVE = "active"


_state: str = VoiceState.IDLE
_nova_state: str = NovaState.SLEEP
_active_until: float = 0.0

_hot_followup_lock = threading.Lock()
_hot_followup_until: float = 0.0
_followup_active_flag: bool = False

_cb_lock = threading.RLock()
_callbacks: dict[str, callable] = {}


def open_followup_window(secs: float | None = None) -> None:
    """Keep an 8s hot follow-up window open after spoken replies/questions."""
    global _hot_followup_until, _followup_active_flag
    try:
        dur = float(secs if secs is not None else user_config.get("voice.followup_window_secs", 8))
    except Exception:
        dur = 8.0
    if dur <= 0:
        return
    with _hot_followup_lock:
        _hot_followup_until = max(_hot_followup_until, time.time() + dur)
        changed = not _followup_active_flag
        _followup_active_flag = True
    if changed:
        _fire("followup_state", True)


def clear_followup_window() -> None:
    global _hot_followup_until, _followup_active_flag
    with _hot_followup_lock:
        _hot_followup_until = 0.0
        changed = _followup_active_flag
        _followup_active_flag = False
    if changed:
        _fire("followup_state", False)


def is_followup_active() -> bool:
    global _followup_active_flag
    now = time.time()
    expired_fire = False
    with _hot_followup_lock:
        active = now < _hot_followup_until
        if not active and _followup_active_flag:
            _followup_active_flag = False
            expired_fire = True
    if expired_fire:
        _fire("followup_state", False)
    return active


def get_state() -> str:
    return _state


def get_nova_state() -> str:
    return _nova_state


def get_active_remaining() -> int:
    if _nova_state != NovaState.ACTIVE:
        return 0
    return max(0, int(_active_until - time.time()))


def on(event: str, fn) -> None:
    with _cb_lock:
        _callbacks[event] = fn


def clear_callbacks() -> None:
    with _cb_lock:
        _callbacks.clear()


def _fire(event: str, data=None) -> None:
    with _cb_lock:
        fn = _callbacks.get(event)
    if fn:
        try:
            fn(data)
        except Exception as e:
            log.debug(f"[Voice] Callback error on '{event}': {e}")


def set_state(s: str) -> None:
    global _state
    if _state == s:
        return
    _state = s
    _fire("state_change", s)


# ── Wake & Sleep detectors ──────────────────────────────────

def _is_wake_word(text: str) -> bool:
    t_clean = re.sub(r"[.,!?;:\-]", " ", text.lower().strip())
    variants = ("nova", "noba", "nava", "novo", "nora", "noah", "no va", "n o v a")
    return any(v in t_clean for v in variants)


def _is_sleep_command(text: str) -> bool:
    t = re.sub(r"[.,!?;:\-]", " ", text.lower().strip())
    triggers = (
        "nova sleep", "sleep nova", "nova go to sleep", "go to sleep",
        "nova stop", "stop listening", "nova rest",
        "noah sleep", "noah go to sleep", "noah stop", "noah rest",
        "no asleep", "noah leap",
    )
    return any(trigger in t for trigger in triggers)


def _active_window_secs() -> int:
    val = user_config.get("voice.active_duration_secs", ACTIVE_DURATION_SECS)
    try:
        return max(30, int(val))
    except Exception:
        return ACTIVE_DURATION_SECS


def _reset_activity_timer() -> None:
    global _active_until
    _active_until = time.time() + _active_window_secs()


def _wake_up(silent: bool = False) -> None:
    global _nova_state
    _nova_state = NovaState.ACTIVE
    _reset_activity_timer()
    set_state(VoiceState.LISTENING)
    _fire("nova_state", NovaState.ACTIVE)
    try:
        from core.earcons import play_earcon
        play_earcon("wake")
    except Exception:
        pass
    if not silent:
        asst = get_assistant()
        speak("Neural Operative Voice Assistant online. I am ready for your command.", asst)
    log.info(f"[Wake] NOVA activated ({_active_window_secs() // 60}m window)")


def _go_to_sleep(reason: str = "command") -> None:
    global _nova_state
    clear_followup_window()
    try:
        from actions.dictation import stop_dictation
        stop_dictation(announce=False)
    except Exception:
        pass
    _nova_state = NovaState.SLEEP
    set_state(VoiceState.SLEEPING)
    _fire("nova_state", NovaState.SLEEP)
    if reason == "timeout":
        speak("No activity detected. Going to sleep. Say Nova to wake me up.", get_assistant())
        log.info("[Sleep] NOVA sleeping — inactivity timeout")
    else:
        speak("Going to sleep. Say Nova to wake me up.", get_assistant())
        log.info("[Sleep] NOVA sleeping — manual command")


# ── Language switch triggers ────────────────────────────────
LANG_TRIGGERS = {
    "switch to hindi": "hi", "speak in hindi": "hi", "hindi mein baat": "hi",
    "hindi me baat": "hi", "hindi mein": "hi", "bolo hindi": "hi",
    "switch to marathi": "mr", "speak in marathi": "mr", "marathi mein baat": "mr",
    "marathi mein": "mr", "switch to english": "en", "speak in english": "en",
    "back to english": "en", "english mein baat": "en", "english mein": "en",
}


def detect_lang_switch(command: str):
    c = command.lower().strip()
    for trigger, lang in sorted(LANG_TRIGGERS.items(), key=lambda x: len(x[0]), reverse=True):
        if trigger in c:
            return lang
    return None


# ── TTS Voices & Engine ─────────────────────────────────────
KOKORO_VOICE_NOVA_EN = "am_michael+am_fenrir"
KOKORO_VOICE_SORA_EN = "af_heart"
KOKORO_VOICE_NOVA_HI = "hm_omega"
KOKORO_VOICE_SORA_HI = "hf_alpha"
GEMINI_VOICE_NOVA    = "Charon"
GEMINI_VOICE_SORA    = "Aoede"

_edge_cooldown_until: float = 0.0
_gemini_tts_cooldown_until: float = 0.0
_kokoro_blend_cache: dict[str, np.ndarray] = {}


def get_voice_ids(asst: str) -> tuple[str, str]:
    lang = get_lang()
    if lang == "hi":
        k_id = KOKORO_VOICE_NOVA_HI if asst == "nova" else KOKORO_VOICE_SORA_HI
        e_id = NOVA_VOICE_EDGE_HI if asst == "nova" else SORA_VOICE_EDGE_HI
        return k_id, e_id
    if lang == "mr":
        k_id = KOKORO_VOICE_NOVA_HI if asst == "nova" else KOKORO_VOICE_SORA_HI
        e_id = NOVA_VOICE_EDGE_MR if asst == "nova" else SORA_VOICE_EDGE_MR
        return k_id, e_id
    if asst == "nova":
        k_id = str(user_config.get("voice.nova_kokoro_voice", KOKORO_VOICE_NOVA_EN) or KOKORO_VOICE_NOVA_EN).strip()
        e_id = str(user_config.get("voice.nova_edge_voice", NOVA_VOICE_EDGE) or NOVA_VOICE_EDGE).strip()
    else:
        k_id = str(user_config.get("voice.sora_kokoro_voice", KOKORO_VOICE_SORA_EN) or KOKORO_VOICE_SORA_EN).strip()
        e_id = str(user_config.get("voice.sora_edge_voice", SORA_VOICE_EDGE) or SORA_VOICE_EDGE).strip()
    return k_id, e_id


def get_tts_plan(asst: str) -> list[tuple[str, str]]:
    """Return ordered [(provider, voice_id), ...] respecting language & persona TTS settings."""
    lang = get_lang()
    k_id, e_id = get_voice_ids(asst)
    g_id = GEMINI_VOICE_NOVA if asst == "nova" else GEMINI_VOICE_SORA
    if lang in ("hi", "mr"):
        return [("edge", e_id), ("gemini", g_id), ("kokoro", k_id)]
    if asst == "nova":
        pref = str(user_config.get("voice.nova_tts_engine", "edge") or "edge").strip().lower()
    else:
        pref = str(user_config.get("voice.sora_tts_engine", "kokoro") or "kokoro").strip().lower()
    if pref == "edge":
        return [("edge", e_id), ("kokoro", k_id), ("gemini", g_id)]
    return [("kokoro", k_id), ("edge", e_id), ("gemini", g_id)]


_kokoro_model = None
_kokoro_lock = threading.Lock()


def _init_kokoro() -> bool:
    global _kokoro_model
    if _kokoro_model is not None:
        return True
    try:
        from kokoro_onnx import Kokoro
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        onnx = os.path.join(base, "kokoro-v1.0.onnx")
        bins = os.path.join(base, "voices-v1.0.bin")
        log.info("[TTS] Loading Kokoro...")
        _kokoro_model = Kokoro(onnx, bins)
        log.info("[TTS] Kokoro ready.")
        return True
    except Exception as e:
        log.error(f"[Kokoro Init Error] {e}")
        return False


def _clean_for_tts(text: str, keep_unicode: bool = False) -> str:
    cleaned = re.sub(r"[*_`~#>]+", " ", text or "")
    if not keep_unicode:
        cleaned = re.sub(r"[\u0900-\u097F]+", "", cleaned)
        cleaned = re.sub(r"[^\x00-\x7F]+", " ", cleaned)
    else:
        # Strip emojis/control chars while preserving Latin + Devanagari script & basic punctuation
        cleaned = re.sub(r"[^\w\s.,!?;:'\"()\-\u0900-\u097F]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned if cleaned else "Sorry, I could not process that."


def _kokoro_lang_for(voice_id: str, lang_mode: str) -> str:
    if lang_mode in ("hi", "mr") or voice_id.startswith(("hm_", "hf_")):
        return "hi"
    if voice_id.startswith(("bm_", "bf_")):
        return "en-gb"
    return "en-us"


def _resolve_kokoro_voice(voice_id: str):
    """Resolve single Kokoro voice string or '+' blended vector (e.g. 'am_michael+am_fenrir')."""
    if "+" not in voice_id or _kokoro_model is None:
        return voice_id
    if voice_id in _kokoro_blend_cache:
        return _kokoro_blend_cache[voice_id]
    parts = [p.strip() for p in voice_id.split("+") if p.strip()]
    vecs = []
    for p in parts:
        try:
            vecs.append(_kokoro_model.get_voice_style(p))
        except Exception:
            pass
    if not vecs:
        return parts[0] if parts else "am_michael"
    if len(vecs) == 2:
        blended = (0.60 * vecs[0] + 0.40 * vecs[1]).astype(np.float32)
    else:
        blended = np.mean(vecs, axis=0).astype(np.float32)
    _kokoro_blend_cache[voice_id] = blended
    return blended


try:
    pygame.mixer.init()
except Exception as _mixer_err:
    log.warning(f"[TTS] pygame.mixer.init warning: {_mixer_err}")

_tts_queue: _queue.Queue = _queue.Queue()
_tts_thread: threading.Thread | None = None
_tts_abort = threading.Event()
_tts_last_ended_at: float = 0.0
_tts_output_rms: float = 0.0
_TTS_POST_BUFFER: float = 0.18

_active_tts_turn_id: str | None = None
_aborted_turns_lock = threading.Lock()
_aborted_turn_ids: deque[str] = deque(maxlen=16)
_global_abort_until: float = 0.0


def is_turn_aborted(turn_id: str | None = None) -> bool:
    """True when the given turn (or active stream) was interrupted by user speech/stop."""
    with _aborted_turns_lock:
        if turn_id and turn_id in _aborted_turn_ids:
            return True
        if time.time() < _global_abort_until:
            return True
    return False


def clear_abort_for_new_turn() -> None:
    """Reset short global abort window when a fresh user command starts."""
    global _global_abort_until
    with _aborted_turns_lock:
        _global_abort_until = 0.0
    _tts_abort.clear()


def should_barge_in(mic_rms: float, tts_rms: float, active_thresh: float) -> bool:
    """Detect user speech over playback cleanly at normal laptop mic volume."""
    barge_thresh = max(0.020, active_thresh * 1.15)
    return mic_rms >= barge_thresh

# Recent spoken phrases for self-echo text suppression
_recent_spoken_lock = threading.Lock()
_recent_spoken: deque[tuple[float, str]] = deque(maxlen=8)


def _record_spoken(text: str) -> None:
    clean = re.sub(r"[^\w\s]", "", text.lower()).strip()
    if clean:
        with _recent_spoken_lock:
            _recent_spoken.append((time.time(), clean))


def _is_self_echo(heard: str) -> bool:
    """Detect if transcribed speech is echo of NOVA's own just-spoken TTS output."""
    norm = re.sub(r"[^\w\s]", "", heard.lower()).strip()
    if len(norm) < 14:
        return False
    heard_words = set(norm.split())
    heard_nums = re.findall(r"\d+", norm)
    now = time.time()
    with _recent_spoken_lock:
        recent = [s for ts, s in _recent_spoken if now - ts <= 4.0]
    for spoken in recent:
        if norm == spoken:
            return True
        if len(heard_words) < 4:
            continue
        spoken_nums = re.findall(r"\d+", spoken)
        if heard_nums and spoken_nums and heard_nums != spoken_nums:
            continue
        if norm in spoken:
            return True
        if SequenceMatcher(None, norm, spoken).ratio() >= 0.80:
            return True
        spoken_words = set(spoken.split())
        overlap = len(heard_words & spoken_words) / len(heard_words)
        if overlap >= 0.65 and SequenceMatcher(None, norm, spoken[: len(norm) + 12]).ratio() >= 0.72:
            return True
    return False


def _play_samples_with_meter(samples: np.ndarray, sr_rate: int) -> None:
    """Load in-memory WAV into pygame mixer and stream output RMS to UI while playing."""
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr_rate)
        wf.writeframes(pcm.tobytes())
    buf.seek(0)
    if _tts_abort.is_set():
        return

    pygame.mixer.music.load(buf, "wav")
    pygame.mixer.music.play()
    start_t = time.perf_counter()
    total_samples = len(samples)

    while pygame.mixer.music.get_busy():
        global _tts_output_rms
        if _tts_abort.is_set():
            pygame.mixer.music.stop()
            break
        pos = int((time.perf_counter() - start_t) * sr_rate)
        if 0 <= pos < total_samples:
            window = samples[pos:pos + int(sr_rate * 0.04)]
            rms = float(np.sqrt(np.mean(np.square(window)))) if len(window) else 0.0
            _tts_output_rms = rms
            _fire("audio_level", min(1.0, rms * 3.8))
        time.sleep(0.035)

    _tts_output_rms = 0.0
    _fire("audio_level", 0.0)
    try:
        pygame.mixer.music.unload()
    except Exception:
        pass


def _speak_kokoro(text: str, voice_id: str) -> bool:
    with _kokoro_lock:
        if _kokoro_model is None and not _init_kokoro():
            return False
    try:
        k_lang = _kokoro_lang_for(voice_id, get_lang())
        clean = _clean_for_tts(text, keep_unicode=(k_lang == "hi"))
        speed = float(user_config.get("voice.tts_speed", TTS_SPEED) or TTS_SPEED)
        style = _resolve_kokoro_voice(voice_id)
        samples, sr_rate = _kokoro_model.create(
            clean, voice=style, speed=max(0.75, min(1.55, speed)), lang=k_lang
        )
        _play_samples_with_meter(np.asarray(samples, dtype=np.float32), sr_rate)
        return True
    except Exception as e:
        log.error(f"[Kokoro Error] {e}")
        return False


def _decode_mp3_bytes_to_pcm(mp3_bytes: bytes, target_sr: int = 24000) -> tuple[np.ndarray, int] | None:
    try:
        import av
        with av.open(io.BytesIO(mp3_bytes), format="mp3") as container:
            st = container.streams.audio[0]
            resampler = av.AudioResampler(format="flt", layout="mono", rate=target_sr)
            chunks = [
                frame_out.to_ndarray().reshape(-1)
                for pkt in container.demux(st)
                for dec in pkt.decode()
                for frame_out in resampler.resample(dec)
            ]
            # Flush resampler tail cleanly
            for frame_out in resampler.resample(None):
                chunks.append(frame_out.to_ndarray().reshape(-1))
        if not chunks:
            return None
        return np.concatenate(chunks).astype(np.float32), target_sr
    except Exception:
        return None


def _speak_edge(text: str, voice: str) -> bool:
    global _edge_cooldown_until
    if time.time() < _edge_cooldown_until:
        return False
    clean = _clean_for_tts(text, keep_unicode=True)
    if not clean:
        return False
    speed = float(user_config.get("voice.tts_speed", TTS_SPEED) or TTS_SPEED)
    rate_pct = max(-35, min(50, int(round((speed - 1.0) * 100))))
    rate_str = f"{rate_pct:+d}%"

    async def _fetch_mp3() -> bytes:
        import edge_tts
        buf = io.BytesIO()
        async for chunk in edge_tts.Communicate(clean, voice, rate=rate_str).stream():
            if _tts_abort.is_set():
                return b""
            if chunk.get("type") == "audio":
                buf.write(chunk["data"])
        return buf.getvalue()

    try:
        loop = asyncio.new_event_loop()
        try:
            mp3_bytes = loop.run_until_complete(asyncio.wait_for(_fetch_mp3(), timeout=12.0))
        finally:
            loop.close()

        if _tts_abort.is_set():
            return True
        if not mp3_bytes:
            return False

        decoded = _decode_mp3_bytes_to_pcm(mp3_bytes, target_sr=24000)
        if decoded is not None:
            samples, sr_rate = decoded
            _play_samples_with_meter(samples, sr_rate)
            return True

        # Fallback: direct in-memory MP3 playback in pygame if PyAV unavailable
        buf = io.BytesIO(mp3_bytes)
        pygame.mixer.music.load(buf, "mp3")
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            if _tts_abort.is_set():
                pygame.mixer.music.stop()
                break
            _fire("audio_level", 0.45)
            time.sleep(0.04)
        _fire("audio_level", 0.0)
        try:
            pygame.mixer.music.unload()
        except Exception:
            pass
        return True
    except Exception as e:
        _edge_cooldown_until = time.time() + 20.0
        log.warning(f"[Edge TTS] Unavailable ({e}) — switching to fallback for 20s")
        return False


def _speak_gemini_tts(text: str, voice_name: str) -> bool:
    global _gemini_tts_cooldown_until
    if not GEMINI_API_KEY or time.time() < _gemini_tts_cooldown_until:
        return False
    if _tts_abort.is_set():
        return True
    clean = _clean_for_tts(text, keep_unicode=True)
    if not clean:
        return False
    lang = get_lang()
    prefix = (
        "Speak naturally in conversational Hindi without adding extra words: " if lang == "hi"
        else "Speak naturally in conversational Marathi without adding extra words: " if lang == "mr"
        else "Read aloud naturally and concisely without adding extra words: "
    )
    try:
        from google.genai import types
        from core.engine import get_gemini_client
        client = get_gemini_client()
        resp = client.models.generate_content(
            model="gemini-2.5-flash-preview-tts",
            contents=f"{prefix}{clean}",
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
                    )
                ),
            ),
        )
        if _tts_abort.is_set():
            return True
        cands = getattr(resp, "candidates", None) or []
        parts = getattr(cands[0].content, "parts", None) if cands else None
        inline = getattr(parts[0], "inline_data", None) if parts else None
        pcm_bytes = getattr(inline, "data", None) if inline else None
        if not pcm_bytes:
            return False
        mime = str(getattr(inline, "mime_type", "") or "")
        m_rate = re.search(r"rate=(\d+)", mime)
        sr_rate = int(m_rate.group(1)) if m_rate else 24000
        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        _play_samples_with_meter(samples, sr_rate)
        return True
    except Exception as e:
        err = str(e)
        if "429" in err or "resource_exhausted" in err.lower() or "quota" in err.lower():
            _gemini_tts_cooldown_until = time.time() + 45.0
        log.warning(f"[Gemini TTS] Fallback error: {err[:120]}")
        return False


def _speak_with_plan(text: str, asst: str) -> None:
    for provider, voice_id in get_tts_plan(asst):
        if _tts_abort.is_set():
            return
        if provider == "edge" and _speak_edge(text, voice_id):
            return
        if provider == "kokoro" and _speak_kokoro(text, voice_id):
            return
        if provider == "gemini" and _speak_gemini_tts(text, voice_id):
            return


def _tts_worker() -> None:
    global _tts_last_ended_at, _active_tts_turn_id
    while True:
        try:
            text, asst, turn_id = _tts_queue.get(timeout=1.0)
        except _queue.Empty:
            continue

        if _tts_abort.is_set() or is_turn_aborted(turn_id):
            _tts_queue.task_done()
            if _tts_queue.empty():
                _tts_abort.clear()
            continue

        _active_tts_turn_id = turn_id
        who = NOVA_NAME if asst == "nova" else SORA_NAME
        log.info(f"[{who}] {text}")
        set_state(VoiceState.SPEAKING)
        _record_spoken(text)

        is_first_audio = perf.mark_once("first_audio", turn_id=turn_id)
        if is_first_audio:
            perf.end_turn(turn_id=turn_id)

        try:
            _speak_with_plan(text, asst)
        except Exception as e:
            log.error(f"[TTS Worker Error] {e}")
        finally:
            aborted = _tts_abort.is_set() or is_turn_aborted(turn_id)
            _active_tts_turn_id = None
            _tts_last_ended_at = 0.0 if aborted else time.time()
            _tts_queue.task_done()
            if _tts_queue.empty():
                _tts_abort.clear()
                target = (
                    VoiceState.MUTED if _muted
                    else (VoiceState.LISTENING if _nova_state == NovaState.ACTIVE else VoiceState.SLEEPING)
                )
                set_state(target)
                if not aborted and not _muted and _audio_loop_running:
                    open_followup_window()


def _start_tts_worker() -> None:
    global _tts_thread
    if _tts_thread and _tts_thread.is_alive():
        return
    _tts_thread = threading.Thread(target=_tts_worker, daemon=True, name="TTS-Worker")
    _tts_thread.start()
    log.info("[TTS] Worker thread started.")


def stop_speaking() -> None:
    """Immediately interrupt TTS playback, drain queued speech, and cancel active turn stream."""
    global _tts_output_rms, _tts_last_ended_at, _global_abort_until
    with _aborted_turns_lock:
        if _active_tts_turn_id:
            _aborted_turn_ids.append(_active_tts_turn_id)
        _global_abort_until = time.time() + 1.5
    _tts_abort.set()
    _tts_output_rms = 0.0
    _tts_last_ended_at = 0.0
    try:
        pygame.mixer.music.stop()
    except Exception:
        pass
    while True:
        try:
            _tts_queue.get_nowait()
            _tts_queue.task_done()
        except _queue.Empty:
            break
    _fire("audio_level", 0.0)
    if _muted:
        set_state(VoiceState.MUTED)
    elif _nova_state == NovaState.ACTIVE:
        set_state(VoiceState.LISTENING)
    else:
        set_state(VoiceState.SLEEPING)
    log.info("[TTS] Playback interrupted.")


_MAX_TTS_CHARS = 450
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def _split_for_tts(text: str) -> list[str]:
    if len(text) <= 160:
        return [text]
    raw_parts = _SENTENCE_SPLIT.split(text)
    result, buffer = [], ""
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        candidate = f"{buffer} {part}".strip() if buffer else part
        if len(candidate) >= 150:
            result.append(candidate)
            buffer = ""
        else:
            buffer = candidate
    if buffer:
        result.append(buffer)
    return result or [text]


def _strip_preamble(text: str) -> str:
    stripped = text.strip()
    for preamble in (
        "Sure! ", "Sure, ", "Of course! ", "Of course, ",
        "Certainly! ", "Certainly, ", "Great! ", "Great, ",
        "Absolutely! ", "Absolutely, ", "Happy to help! ",
    ):
        if stripped.startswith(preamble):
            return stripped[len(preamble):].strip()
    return stripped


def emit_response(
    who: str,
    text: str,
    source: str = "voice",
    engine: str = "",
    turn_id: str | None = None,
) -> None:
    """Emit assistant response payload to UI listeners."""
    ctx = get_reply_context()
    if ctx:
        ctx.emitted = True
        if engine:
            ctx.engine = engine
    _fire("response", {
        "who": who.lower(),
        "text": text.strip(),
        "source": source,
        "engine": engine,
        "turn_id": turn_id,
    })


def speak_tts_chunk(text: str, assistant: str | None = None, turn_id: str | None = None) -> None:
    """Queue a chunk for TTS playback without emitting another UI chat bubble."""
    if not text or not text.strip():
        return
    if is_turn_aborted(turn_id):
        return
    _start_tts_worker()
    _tts_abort.clear()
    asst = (assistant or get_assistant()).lower()
    cleaned = _strip_preamble(text)
    if len(cleaned) > _MAX_TTS_CHARS:
        cleaned = cleaned[:_MAX_TTS_CHARS].rsplit(" ", 1)[0] + "."
    for chunk in _split_for_tts(cleaned):
        if chunk.strip():
            _tts_queue.put((chunk.strip(), asst, turn_id))


def speak(text: str, assistant: str | None = None) -> None:
    """
    Hybrid response emitter:
      - Always displays message in UI via 'response' event
      - Speaks aloud when source is voice, global/background, or speak_typed_responses is enabled
    """
    if not text or not text.strip():
        return

    ctx = get_reply_context()
    if ctx and ctx.capture is not None:
        ctx.capture.append(text.strip())
        ctx.emitted = True
        return

    asst = (assistant or (ctx.assistant if ctx else get_assistant())).lower()
    source = ctx.source if ctx else "voice"
    turn_id = ctx.turn_id if ctx else None
    should_speak = ctx.speak_enabled if ctx else True

    cleaned = _strip_preamble(text) if should_speak else text.strip()
    emit_response(asst, cleaned, source=source, engine=(ctx.engine if ctx else ""), turn_id=turn_id)

    if should_speak and not is_turn_aborted(turn_id):
        tts_text = cleaned
        if len(tts_text) > _MAX_TTS_CHARS:
            tts_text = tts_text[:_MAX_TTS_CHARS].rsplit(" ", 1)[0] + "."
        _start_tts_worker()
        _tts_abort.clear()
        for chunk in _split_for_tts(tts_text):
            if chunk.strip():
                _tts_queue.put((chunk.strip(), asst, turn_id))


def speak_nova(text: str) -> None:
    speak(text, "nova")


def speak_sora(text: str) -> None:
    speak(text, "sora")


# ── Microphone & Sensitivity Controls ───────────────────────
_recognizer = sr.Recognizer()
_muted: bool = False
_audio_loop_running: bool = False
_restart_stream_flag: bool = False
_ptt_event = threading.Event()
_command_callback = None

# RMS threshold derived from user_config slider (200..2000) -> ~0.006..0.055
_user_rms_threshold: float = 0.017


def set_energy_threshold(value: int) -> None:
    global _user_rms_threshold
    clamped = max(150, min(2500, int(value)))
    _user_rms_threshold = clamped / 35000.0
    _recognizer.energy_threshold = clamped
    log.debug(f"[Voice] Sensitivity threshold updated: {clamped} (RMS {_user_rms_threshold:.4f})")


def is_muted() -> bool:
    return _muted


def set_muted(muted: bool) -> None:
    global _muted
    _muted = bool(muted)
    if _muted:
        _fire("audio_level", 0.0)
        set_state(VoiceState.MUTED)
        log.info("[Voice] Microphone muted.")
    else:
        set_state(VoiceState.LISTENING if _nova_state == NovaState.ACTIVE else VoiceState.SLEEPING)
        log.info("[Voice] Microphone active.")


def trigger_ptt() -> None:
    """Wake NOVA (without announcement) and immediately open a listening capture."""
    if _muted:
        set_muted(False)
    if _tts_queue.qsize() > 0 or _state == VoiceState.SPEAKING:
        stop_speaking()
    if _nova_state != NovaState.ACTIVE:
        _wake_up(silent=True)
    else:
        _reset_activity_timer()
    _ptt_event.set()
    log.info("[Voice] Push-to-Talk triggered.")


def restart_audio_stream() -> None:
    """Signal audio_loop to reopen sounddevice InputStream (e.g. mic device changed)."""
    global _restart_stream_flag
    _restart_stream_flag = True


def set_command_callback(fn) -> None:
    global _command_callback
    _command_callback = fn


def list_input_devices() -> list[tuple[int, str]]:
    """Return available audio input devices as [(index, name), ...]."""
    devices: list[tuple[int, str]] = []
    try:
        import sounddevice as sd
        for idx, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0:
                devices.append((idx, dev.get("name", f"Device {idx}")))
    except Exception as e:
        log.debug(f"[Voice] Device list error: {e}")
    return devices


def _log_microphone_info(selected_idx: int | None) -> None:
    try:
        import sounddevice as sd
        default_in = sd.default.device[0]
        devs = sd.query_devices()
        if isinstance(default_in, int) and 0 <= default_in < len(devs):
            log.info(f"[Voice] Default input device: '{devs[default_in]['name']}' (index {default_in})")
        inputs = [(i, d["name"]) for i, d in enumerate(devs) if d.get("max_input_channels", 0) > 0]
        log.info(f"[Voice] Available input devices ({len(inputs)}):")
        for i, name in inputs:
            log.info(f"[Voice]   [{i}] {name}")
        if selected_idx is not None:
            log.info(f"[Voice] Mic override active: index {selected_idx}")
    except Exception as e:
        log.warning(f"[Voice] Device enumeration error: {e}")


# ── Mishear correction & filters ───────────────────────────
SORA_MISHEARS = ("chhora", "chora", "tora", "tura", "shora", "zora", "hora", "sara", "sarah")
NOVA_MISHEARS = ("innova", "inova", "naova", "nava", "noa")
_KNOWN_ARTIFACTS = frozenset({"trial", "trials"})
_BRAND_FIXES: tuple[tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bchat\s+g\.?\s*p\.?\s*t\.?\b", re.IGNORECASE), "ChatGPT"),
    (re.compile(r"\byou\s+tube\b", re.IGNORECASE), "YouTube"),
    (re.compile(r"\bwhats\s+app\b", re.IGNORECASE), "WhatsApp"),
    (re.compile(r"\bv\s*\.?\s*s\s*\.?\s*code\b", re.IGNORECASE), "VS Code"),
)


def _correct_mishears(text: str) -> str:
    words = text.split()
    for i in range(min(2, len(words))):
        w = words[i].lower()
        if w in SORA_MISHEARS:
            words[i] = "sora"
        elif w in NOVA_MISHEARS:
            words[i] = "nova"
    out = " ".join(words)
    for pat, repl in _BRAND_FIXES:
        out = pat.sub(repl, out)
    return out


# ── Persistent Audio Loop (sounddevice ring buffer) ────────

def _open_input_stream(device_idx: int | None, block_q: _queue.Queue):
    import sounddevice as sd

    def _make_callback(native_sr: int):
        import math
        try:
            from scipy.signal import resample_poly as _resample_poly
        except Exception:
            _resample_poly = None
        gcd = math.gcd(SAMPLE_RATE, native_sr) if native_sr != SAMPLE_RATE else 1
        up = SAMPLE_RATE // gcd
        down = native_sr // gcd

        def _callback(indata, frames, time_info, status):
            raw_bytes = bytes(indata)
            if native_sr != SAMPLE_RATE and len(raw_bytes) >= 2:
                arr = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32)
                target_len = max(1, int(round(len(arr) * (SAMPLE_RATE / native_sr))))
                if _resample_poly is not None and len(arr) >= 16:
                    res = _resample_poly(arr, up, down)
                    if len(res) > target_len:
                        res = res[:target_len]
                    elif len(res) < target_len:
                        res = np.pad(res, (0, target_len - len(res)), mode="edge")
                else:
                    xp = np.linspace(0.0, 1.0, len(arr), endpoint=False)
                    x_new = np.linspace(0.0, 1.0, target_len, endpoint=False)
                    res = np.interp(x_new, xp, arr)
                raw_bytes = np.clip(res, -32768.0, 32767.0).astype(np.int16).tobytes()
            try:
                block_q.put_nowait(raw_bytes)
            except _queue.Full:
                try:
                    block_q.get_nowait()
                    block_q.put_nowait(raw_bytes)
                except Exception:
                    pass
        return _callback

    def _try_open(idx: int | None):
        try:
            st = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=512,       # 32ms frames at 16 kHz
                channels=1,
                dtype="int16",
                device=idx,
                callback=_make_callback(SAMPLE_RATE),
            )
            st.start()
            return st
        except Exception:
            if idx is None:
                raise
            dev_info = sd.query_devices(idx)
            native_sr = int(round(float(dev_info.get("default_samplerate") or SAMPLE_RATE)))
            if native_sr == SAMPLE_RATE or native_sr <= 0:
                raise
            native_block = max(256, int(round(native_sr * 0.032)))
            st = sd.RawInputStream(
                samplerate=native_sr,
                blocksize=native_block,
                channels=1,
                dtype="int16",
                device=idx,
                callback=_make_callback(native_sr),
            )
            st.start()
            log.info(f"[Voice] Opened device {idx} at native {native_sr} Hz -> 16 kHz resample")
            return st

    try:
        return _try_open(device_idx)
    except Exception as e:
        if device_idx is not None:
            log.error(f"[Voice] Mic index {device_idx} failed ({e}); falling back to default.")
            return _try_open(None)
        raise


def _probe_device_nonzero(dev_idx: int, duration: float = 0.28) -> bool:
    """Open a candidate audio input briefly to see if it yields non-zero signal."""
    probe_q: _queue.Queue[bytes] = _queue.Queue(maxsize=32)
    st = None
    try:
        st = _open_input_stream(dev_idx, probe_q)
        deadline = time.time() + duration
        while time.time() < deadline:
            try:
                raw = probe_q.get(timeout=0.08)
                arr = np.frombuffer(raw, dtype=np.int16)
                if arr.size and int(np.max(np.abs(arr))) > 0:
                    return True
            except _queue.Empty:
                pass
    except Exception:
        pass
    finally:
        if st is not None:
            try:
                st.stop()
                st.close()
            except Exception:
                pass
    return False


def _find_working_input_device(exclude_idx: int | None = None) -> tuple[int, str] | None:
    """Find an alternative non-loopback Windows mic API (WASAPI/DirectSound) with non-zero audio."""
    try:
        import sounddevice as sd
        devs = sd.query_devices()
        hostapis = sd.query_hostapis()
        default_in = sd.default.device[0]
        default_name = (
            devs[default_in]["name"].lower()[:18]
            if isinstance(default_in, int) and 0 <= default_in < len(devs)
            else ""
        )
        candidates: list[tuple[int, int, str]] = []
        for idx, d in enumerate(devs):
            if idx == exclude_idx or d.get("max_input_channels", 0) <= 0:
                continue
            name = d.get("name", "")
            low = name.lower()
            if "stereo mix" in low or "loopback" in low or "pc speaker" in low or "sound mapper" in low:
                continue
            api_idx = d.get("hostapi", -1)
            api_name = hostapis[api_idx]["name"].lower() if 0 <= api_idx < len(hostapis) else ""
            # Prefer matching mic over WASAPI / DirectSound first
            prio = 2
            if default_name and default_name in low:
                prio = 0 if "wasapi" in api_name else 1
            elif "wasapi" in api_name or "directsound" in api_name:
                prio = 1
            candidates.append((prio, idx, name))

        candidates.sort(key=lambda item: (item[0], item[1]))
        for _, idx, name in candidates[:6]:
            if _probe_device_nonzero(idx):
                return idx, name
    except Exception as e:
        log.debug(f"[Voice] Fallback mic probe error: {e}")
    return None


def _drain_queue(q: _queue.Queue) -> None:
    while True:
        try:
            q.get_nowait()
        except _queue.Empty:
            break


def audio_loop() -> None:
    """Always-on persistent audio loop with ring-buffered VAD, echo guard, and PTT."""
    global _audio_loop_running, _nova_state, _restart_stream_flag
    _audio_loop_running = True

    set_energy_threshold(user_config.get("voice.energy_threshold", 600) or 600)
    selected_idx = user_config.get("voice.mic_device_index", MIC_DEVICE_INDEX)
    _log_microphone_info(selected_idx)

    _start_tts_worker()
    stt_engine.preload()

    block_q: _queue.Queue[bytes] = _queue.Queue(maxsize=256)
    stream = None
    try:
        stream = _open_input_stream(selected_idx, block_q)
    except Exception as e:
        log.error(f"[Voice] Could not open any microphone stream: {e}")
        _audio_loop_running = False
        return

    # ── Quick ambient calibration from live stream (~0.7s) ──
    ambient_samples = []
    cal_deadline = time.time() + 0.7
    while time.time() < cal_deadline:
        try:
            raw = block_q.get(timeout=0.2)
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            ambient_samples.append(float(np.sqrt(np.mean(np.square(arr)))))
        except _queue.Empty:
            pass
    ambient_rms = float(np.median(ambient_samples)) if ambient_samples else 0.005
    log.info(f"[Voice] Calibrated persistent stream (ambient RMS: {ambient_rms:.4f})")

    # Start in ACTIVE mode
    _nova_state = NovaState.ACTIVE
    _reset_activity_timer()
    set_state(VoiceState.LISTENING)
    _fire("nova_state", NovaState.ACTIVE)
    speak("Neural Operative Voice Assistant online. I am ready for your command.", get_assistant())
    log.info(f"[Voice] NOVA active on startup — {_active_window_secs() // 60}m window")

    # Ring buffer retains ~480ms pre-speech so initial consonants / wake words aren't clipped
    pre_roll: deque[np.ndarray] = deque(maxlen=15)
    barge_frames: deque[np.ndarray] = deque(maxlen=28)
    barge_hits: deque[int] = deque(maxlen=6)
    recording = False
    recorded_frames: list[np.ndarray] = []
    rec_start_t = 0.0
    last_voice_t = 0.0
    vad_hits = 0

    _was_speaking = False
    _last_routed_text = ""
    _last_routed_time = 0.0
    _DEDUP_WINDOW = 6.0
    zero_streak = 0
    silence_warned = False

    try:
        while _audio_loop_running:
            if _restart_stream_flag:
                _restart_stream_flag = False
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
                _drain_queue(block_q)
                selected_idx = user_config.get("voice.mic_device_index", MIC_DEVICE_INDEX)
                try:
                    stream = _open_input_stream(selected_idx, block_q)
                    log.info(f"[Voice] Switched audio input stream (device={selected_idx})")
                except Exception as e:
                    log.error(f"[Voice] Stream reopen failed: {e}")

            followup_now = is_followup_active()

            # Auto-sleep check when active and idle (paused during hot follow-up)
            if _nova_state == NovaState.ACTIVE and not recording and not followup_now:
                if _active_until - time.time() <= 0:
                    _go_to_sleep(reason="timeout")
                    continue

            # Mute gate
            if _muted:
                _drain_queue(block_q)
                barge_frames.clear()
                barge_hits.clear()
                recording = False
                vad_hits = 0
                recorded_frames.clear()
                pre_roll.clear()
                stt_engine.reset_vad()
                time.sleep(0.08)
                continue

            # Echo guard with acoustic + Silero VAD barge-in detection during TTS playback
            # Never hijack an active recording already started by barge-in or PTT
            now = time.time()
            tts_active = (
                not _tts_queue.empty()
                or _state == VoiceState.SPEAKING
                or (now - _tts_last_ended_at) < _TTS_POST_BUFFER
            )
            active_thresh = max(_user_rms_threshold, ambient_rms * 2.4, 0.014)
            if tts_active and not _ptt_event.is_set() and not recording:
                _was_speaking = True
                if bool(user_config.get("voice.barge_in_enabled", True)):
                    try:
                        raw_b = block_q.get(timeout=0.05)
                    except _queue.Empty:
                        continue
                    pcm_b = np.frombuffer(raw_b, dtype=np.int16)
                    f32_b = pcm_b.astype(np.float32) / 32768.0
                    mic_b = float(np.sqrt(np.mean(np.square(f32_b)))) if len(f32_b) else 0.0
                    vad_b = stt_engine.vad_prob(f32_b)
                    barge_ok = should_barge_in(mic_b, _tts_output_rms, active_thresh) and (
                        vad_b is None or vad_b >= 0.42
                    )
                    barge_frames.append(pcm_b)
                    barge_hits.append(1 if barge_ok else 0)
                    if sum(barge_hits) >= 3:
                        log.info(
                            f"[Voice] Barge-in detected (mic_rms={mic_b:.3f}, "
                            f"thresh={max(0.020, active_thresh * 1.15):.3f}) -> interrupting TTS"
                        )
                        stop_speaking()
                        _was_speaking = False
                        barge_hits.clear()
                        recording = True
                        recorded_frames = list(barge_frames)
                        barge_frames.clear()
                        rec_start_t = now
                        last_voice_t = now
                        if _nova_state != NovaState.ACTIVE:
                            _wake_up(silent=True)
                        else:
                            set_state(VoiceState.LISTENING)
                    continue
                _drain_queue(block_q)
                recording = False
                recorded_frames.clear()
                pre_roll.clear()
                time.sleep(0.05)
                continue

            if _was_speaking and not recording:
                if sum(barge_hits) >= 1 and barge_frames:
                    # Preserve onset of speech started at the end of TTS playback
                    pre_roll.extend(list(barge_frames)[-15:])
                else:
                    _drain_queue(block_q)
                    stt_engine.reset_vad()
                barge_frames.clear()
                barge_hits.clear()
                vad_hits = 0
                _was_speaking = False
                if _nova_state == NovaState.ACTIVE and _state != VoiceState.LISTENING:
                    set_state(VoiceState.LISTENING)
                log.debug("[Voice] Echo guard complete — mic open")

            # Read next 32ms block
            try:
                raw = block_q.get(timeout=0.15)
            except _queue.Empty:
                continue

            pcm_i16 = np.frombuffer(raw, dtype=np.int16)
            max_abs = int(np.max(np.abs(pcm_i16))) if pcm_i16.size else 0
            if max_abs == 0:
                zero_streak += 1
                if zero_streak == 160:  # ~5.1s continuous exact digital zeros
                    log.warning("[Voice] Input stream delivering continuous digital silence (0.0000 RMS); probing fallback mics...")
                    alt = _find_working_input_device(exclude_idx=selected_idx) if selected_idx is None else None
                    if alt:
                        alt_idx, alt_name = alt
                        try:
                            if stream:
                                stream.stop()
                                stream.close()
                        except Exception:
                            pass
                        _drain_queue(block_q)
                        try:
                            stream = _open_input_stream(alt_idx, block_q)
                            selected_idx = alt_idx
                            zero_streak = 0
                            silence_warned = False
                            log.info(f"[Voice] Recovered audio on alternate device [{alt_idx}] {alt_name}")
                            emit_response("sys", f"Switched microphone stream to [{alt_idx}] {alt_name}.")
                            continue
                        except Exception as e:
                            log.error(f"[Voice] Fallback mic open failed: {e}")
                    if not silence_warned:
                        silence_warned = True
                        emit_response(
                            "sys",
                            "Microphone input is silent (0.0000 RMS). Check your laptop's physical Mic Mute key / Windows Sound Privacy, "
                            "or pick an active mic in Settings -> Voice & Audio.",
                        )
            else:
                zero_streak = 0
                silence_warned = False

            samples_f32 = pcm_i16.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(np.square(samples_f32)))) if len(samples_f32) else 0.0
            vad_p = stt_engine.vad_prob(samples_f32) if max_abs > 0 else 0.0

            # Stream live microphone meter to UI when not speaking
            _fire("audio_level", min(1.0, rms * 8.0))

            followup_now = is_followup_active()
            is_active = (_nova_state == NovaState.ACTIVE)
            listen_active = is_active or followup_now
            noise_floor = max(0.0042, ambient_rms * 1.4)
            sleep_thresh = max(0.011, min(ambient_rms * 2.2, 0.025))
            thresh = active_thresh if listen_active else sleep_thresh

            ptt_forced = _ptt_event.is_set()
            if ptt_forced and not recording:
                _ptt_event.clear()
                recording = True
                vad_hits = 0
                recorded_frames = list(pre_roll) + [pcm_i16]
                rec_start_t = now
                last_voice_t = now
                set_state(VoiceState.LISTENING)
                continue

            if not recording:
                pre_roll.append(pcm_i16)
                if vad_p is not None:
                    vad_start = 0.42 if listen_active else 0.55
                    if vad_p >= vad_start and rms >= noise_floor:
                        vad_hits += 1
                    else:
                        vad_hits = 0
                    speech_started = (
                        (vad_hits >= 2)
                        or (vad_p >= 0.72 and rms >= noise_floor)
                        or (rms >= max(thresh * 1.7, 0.042))
                    )
                else:
                    speech_started = rms >= thresh
                if speech_started:
                    recording = True
                    vad_hits = 0
                    recorded_frames = list(pre_roll) + [pcm_i16]
                    rec_start_t = now
                    last_voice_t = now
            else:
                recorded_frames.append(pcm_i16)
                still_speaking = (
                    (vad_p is not None and vad_p >= 0.28 and rms >= noise_floor * 0.65)
                    or (rms >= thresh * 0.78)
                )
                if still_speaking:
                    last_voice_t = now

                try:
                    from actions.dictation import is_dictating
                    dictating_now = is_dictating()
                except Exception:
                    dictating_now = False
                try:
                    from core.confirm import has_pending
                    confirming_now = has_pending()
                except Exception:
                    confirming_now = False

                pause_limit = (
                    0.55 if confirming_now
                    else (0.62 if followup_now and not dictating_now else (0.85 if is_active else 0.55))
                )
                max_len = 18.0 if dictating_now else (10.0 if listen_active else 4.0)
                elapsed = now - rec_start_t
                silence = now - last_voice_t

                if (silence >= pause_limit and elapsed >= 0.45) or elapsed >= max_len:
                    recording = False
                    vad_hits = 0
                    stt_engine.reset_vad()
                    utterance = np.concatenate(recorded_frames)
                    recorded_frames.clear()
                    pre_roll.clear()
                    _fire("audio_level", 0.0)

                    # Skip micro-clicks under 0.35s
                    if len(utterance) < int(SAMPLE_RATE * 0.35):
                        continue

                    try:
                        if not listen_active:
                            _process_sleep_utterance(utterance)
                        else:
                            if not is_active and followup_now:
                                _wake_up(silent=True)
                            _last_routed_text, _last_routed_time = _process_active_utterance(
                                utterance, _last_routed_text, _last_routed_time, _DEDUP_WINDOW, in_followup=followup_now
                            )
                    except Exception:
                        import traceback
                        log.error(f"[Voice] Utterance processing error:\n{traceback.format_exc()}")
                        set_state(VoiceState.LISTENING if _nova_state == NovaState.ACTIVE else VoiceState.SLEEPING)
    except Exception:
        import traceback
        log.error(f"[Voice] Audio loop fatal error:\n{traceback.format_exc()}")
    finally:
        try:
            if stream:
                stream.stop()
                stream.close()
        except Exception:
            pass
        _fire("audio_level", 0.0)


def _process_sleep_utterance(utterance: np.ndarray) -> None:
    text = stt_engine.transcribe_wake_word(utterance)
    if not text:
        try:
            text = _recognizer.recognize_google(stt_engine.to_sr_audio(utterance)).lower()
        except Exception:
            return
    if not text:
        return
    log.info(f"[Sleep] Heard: '{text}'")
    if _is_wake_word(text):
        log.info("[Wake] Wake word detected!")
        tail = re.sub(
            r"^(?:hey\s+)?(?:nova|noba|nava|novo|nora|noah|no va|n o v a)\b[\s,]*",
            "",
            _correct_mishears(text).strip(),
            flags=re.IGNORECASE,
        ).strip(" .,!?")
        if _command_callback and tail and (len(tail.split()) >= 2 or tail.lower() in {"time", "date", "weather", "news", "battery", "briefing"}):
            _wake_up(silent=True)
            turn_id = perf.start_turn(source="voice")
            _fire("transcript", {"who": "user", "text": tail, "source": "voice"})
            _command_callback(get_assistant(), tail, "voice", turn_id)
        else:
            _wake_up(silent=False)


def _process_active_utterance(
    utterance: np.ndarray,
    last_routed_text: str,
    last_routed_time: float,
    dedup_window: float,
    in_followup: bool = False,
) -> tuple[str, float]:
    set_state(VoiceState.THINKING)
    turn_id = perf.start_turn(source="voice")

    command = stt_engine.transcribe(utterance)
    if not command:
        try:
            command = _recognizer.recognize_google(stt_engine.to_sr_audio(utterance))
            log.debug("[STT] Google STT fallback used")
        except (sr.UnknownValueError, sr.RequestError):
            perf.end_turn(turn_id=turn_id)
            set_state(VoiceState.LISTENING)
            return last_routed_text, last_routed_time

    perf.mark("stt", turn_id=turn_id)
    command = _correct_mishears(command.strip())
    cl = command.lower().strip()

    if cl.rstrip(".,!?") in _KNOWN_ARTIFACTS or len(cl) < 2:
        perf.end_turn(turn_id=turn_id)
        set_state(VoiceState.LISTENING)
        return last_routed_text, last_routed_time

    if _is_self_echo(cl):
        log.debug(f"[Voice] Suppressed self-echo: '{cl[:50]}'")
        perf.end_turn(turn_id=turn_id)
        set_state(VoiceState.LISTENING)
        return last_routed_text, last_routed_time

    log.info(f"[Voice] Heard: {cl}")
    _fire("transcript", {"who": "user", "text": command, "source": "voice"})

    if _is_sleep_command(cl):
        perf.end_turn(command_preview=command, turn_id=turn_id)
        _go_to_sleep(reason="command")
        return last_routed_text, last_routed_time

    new_lang = detect_lang_switch(cl)
    if new_lang is not None:
        set_lang(new_lang)
        asst = get_assistant()
        if new_lang == "hi":
            msg = "ठीक है, अब मैं हिंदी में बात करूँगा।" if asst == "nova" else "ठीक है, अब मैं हिंदी में बात करूँगी।"
        elif new_lang == "mr":
            msg = "ठीक आहे, आता मी मराठीत बोलतो." if asst == "nova" else "ठीक आहे, आता मी मराठीत बोलते."
        else:
            msg = "Switched back to English."
        speak(msg, asst)
        _reset_activity_timer()
        set_state(VoiceState.LISTENING)
        return last_routed_text, last_routed_time

    to_nova = (
        cl.startswith("hey nova") or cl.startswith("nova ") or cl == "nova"
        or "switch to nova" in cl or "change to nova" in cl
    )
    to_sora = (
        cl.startswith("hey sora") or cl.startswith("sora ") or cl == "sora"
        or "switch to sora" in cl or "change to sora" in cl
    )
    if to_nova:
        set_assistant("nova")
        for p in ("hey nova", "switch to nova", "change to nova", "nova"):
            command = command.lower().replace(p, "").strip()
        if not command:
            speak_nova("Yes Boss?")
            _reset_activity_timer()
            set_state(VoiceState.LISTENING)
            return last_routed_text, last_routed_time
    elif to_sora:
        set_assistant("sora")
        for p in ("hey sora", "switch to sora", "change to sora", "sora"):
            command = command.lower().replace(p, "").strip()
        if not command:
            speak_sora("Yes Boss?")
            _reset_activity_timer()
            set_state(VoiceState.LISTENING)
            return last_routed_text, last_routed_time

    words = cl.split()
    known_single = {
        "nova", "sora", "time", "date", "news", "weather", "battery", "help",
        "stop", "wait", "hold", "quiet", "silence", "enough", "hush",
        "yes", "no", "ok", "okay", "sure", "pause", "resume", "next",
        "briefing", "calendar", "emails", "schedule", "mute", "unmute",
        "send", "submit", "confirm", "cancel", "abort", "proceed", "undo", "dictate",
    }
    try:
        from actions.dictation import is_dictating
        in_dictation = is_dictating()
    except Exception:
        in_dictation = False
    try:
        from core.confirm import has_pending
        has_confirm = has_pending()
    except Exception:
        has_confirm = False
    if (
        not in_dictation
        and not in_followup
        and not has_confirm
        and len(words) == 1
        and words[0].rstrip(".,!?") not in known_single
    ):
        log.debug(f"[Voice] Noise ignored: {command}")
        perf.end_turn(turn_id=turn_id)
        set_state(VoiceState.LISTENING)
        return last_routed_text, last_routed_time

    now = time.time()
    if cl == last_routed_text and (now - last_routed_time) < dedup_window:
        log.debug(f"[Voice] Duplicate suppressed: '{command[:40]}'")
        perf.end_turn(turn_id=turn_id)
        set_state(VoiceState.LISTENING)
        return last_routed_text, last_routed_time

    last_routed_text = cl
    last_routed_time = now

    if _command_callback and command:
        _reset_activity_timer()
        _command_callback(get_assistant(), command, "voice", turn_id)

    return last_routed_text, last_routed_time


def stop_audio_loop() -> None:
    global _audio_loop_running
    _audio_loop_running = False
    stop_speaking()
