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
    MIC_DEVICE_INDEX,
    NOVA_NAME,
    NOVA_VOICE_EDGE,
    SAMPLE_RATE,
    SORA_NAME,
    SORA_VOICE_EDGE,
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

_cb_lock = threading.RLock()
_callbacks: dict[str, callable] = {}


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
    if not silent:
        asst = get_assistant()
        speak("Neural Operative Voice Assistant online. I am ready for your command.", asst)
    log.info(f"[Wake] NOVA activated ({_active_window_secs() // 60}m window)")


def _go_to_sleep(reason: str = "command") -> None:
    global _nova_state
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
KOKORO_VOICE_NOVA_EN = "bm_george"
KOKORO_VOICE_SORA_EN = "af_heart"
KOKORO_VOICE_NOVA_HI = "hm_omega"
KOKORO_VOICE_SORA_HI = "hf_alpha"


def get_voice_ids(asst: str) -> tuple[str, str]:
    lang = get_lang()
    is_indic = lang in ("hi", "mr")
    kokoro_id = (
        (KOKORO_VOICE_NOVA_HI if asst == "nova" else KOKORO_VOICE_SORA_HI) if is_indic
        else (KOKORO_VOICE_NOVA_EN if asst == "nova" else KOKORO_VOICE_SORA_EN)
    )
    if lang == "hi":
        from config.settings import NOVA_VOICE_EDGE_HI, SORA_VOICE_EDGE_HI
        edge_id = NOVA_VOICE_EDGE_HI if asst == "nova" else SORA_VOICE_EDGE_HI
    elif lang == "mr":
        from config.settings import NOVA_VOICE_EDGE_MR, SORA_VOICE_EDGE_MR
        edge_id = NOVA_VOICE_EDGE_MR if asst == "nova" else SORA_VOICE_EDGE_MR
    else:
        edge_id = NOVA_VOICE_EDGE if asst == "nova" else SORA_VOICE_EDGE
    return kokoro_id, edge_id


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


def _clean_for_tts(text: str) -> str:
    text = re.sub(r"[\u0900-\u097F]+", "", text)
    text = re.sub(r"[^\x00-\x7F]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if text else "Sorry, I could not process that."


try:
    pygame.mixer.init()
except Exception as _mixer_err:
    log.warning(f"[TTS] pygame.mixer.init warning: {_mixer_err}")

_tts_queue: _queue.Queue = _queue.Queue()
_tts_thread: threading.Thread | None = None
_tts_abort = threading.Event()
_tts_last_ended_at: float = 0.0
_TTS_POST_BUFFER: float = 0.75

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

    pygame.mixer.music.load(buf, "wav")
    pygame.mixer.music.play()
    start_t = time.perf_counter()
    total_samples = len(samples)

    while pygame.mixer.music.get_busy():
        if _tts_abort.is_set():
            pygame.mixer.music.stop()
            break
        pos = int((time.perf_counter() - start_t) * sr_rate)
        if 0 <= pos < total_samples:
            window = samples[pos:pos + int(sr_rate * 0.04)]
            rms = float(np.sqrt(np.mean(np.square(window)))) if len(window) else 0.0
            _fire("audio_level", min(1.0, rms * 3.8))
        time.sleep(0.035)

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
        clean = _clean_for_tts(text)
        speed = float(user_config.get("voice.tts_speed", TTS_SPEED) or TTS_SPEED)
        samples, sr_rate = _kokoro_model.create(
            clean, voice=voice_id, speed=max(0.7, min(1.6, speed)), lang="en-us"
        )
        _play_samples_with_meter(np.asarray(samples, dtype=np.float32), sr_rate)
        return True
    except Exception as e:
        log.error(f"[Kokoro Error] {e}")
        return False


def _speak_edge(text: str, voice: str) -> None:
    import edge_tts

    async def _synth() -> str:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as f:
            tmp = f.name
        await edge_tts.Communicate(text, voice).save(tmp)
        return tmp

    tmp = None
    try:
        loop = asyncio.new_event_loop()
        try:
            tmp = loop.run_until_complete(_synth())
        finally:
            loop.close()

        pygame.mixer.music.load(tmp)
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            if _tts_abort.is_set():
                pygame.mixer.music.stop()
                break
            _fire("audio_level", 0.55)
            time.sleep(0.04)
        _fire("audio_level", 0.0)
        try:
            pygame.mixer.music.unload()
        except Exception:
            pass
    except Exception as e:
        log.error(f"[Edge TTS Error] {e}")
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def _tts_worker() -> None:
    global _tts_last_ended_at
    while True:
        try:
            text, asst, turn_id = _tts_queue.get(timeout=1.0)
        except _queue.Empty:
            continue

        if _tts_abort.is_set():
            _tts_queue.task_done()
            if _tts_queue.empty():
                _tts_abort.clear()
            continue

        kokoro_v, edge_v = get_voice_ids(asst)
        who = NOVA_NAME if asst == "nova" else SORA_NAME
        log.info(f"[{who}] {text}")
        set_state(VoiceState.SPEAKING)
        _record_spoken(text)

        is_first_audio = perf.mark_once("first_audio", turn_id=turn_id)
        if is_first_audio:
            perf.end_turn(turn_id=turn_id)

        try:
            if not _speak_kokoro(text, kokoro_v):
                _speak_edge(text, edge_v)
        except Exception as e:
            log.error(f"[TTS Worker Error] {e}")
        finally:
            _tts_last_ended_at = time.time()
            _tts_queue.task_done()
            if _tts_queue.empty():
                _tts_abort.clear()
                target = (
                    VoiceState.MUTED if _muted
                    else (VoiceState.LISTENING if _nova_state == NovaState.ACTIVE else VoiceState.SLEEPING)
                )
                set_state(target)


def _start_tts_worker() -> None:
    global _tts_thread
    if _tts_thread and _tts_thread.is_alive():
        return
    _tts_thread = threading.Thread(target=_tts_worker, daemon=True, name="TTS-Worker")
    _tts_thread.start()
    log.info("[TTS] Worker thread started.")


def stop_speaking() -> None:
    """Immediately interrupt TTS playback and drain queued speech."""
    _tts_abort.set()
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
    if len(text) <= 90:
        return [text]
    raw_parts = _SENTENCE_SPLIT.split(text)
    result, buffer = [], ""
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        candidate = f"{buffer} {part}".strip() if buffer else part
        if len(candidate) >= 50:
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
    asst = (assistant or (ctx.assistant if ctx else get_assistant())).lower()
    source = ctx.source if ctx else "voice"
    turn_id = ctx.turn_id if ctx else None
    should_speak = ctx.speak_enabled if ctx else True

    cleaned = _strip_preamble(text) if should_speak else text.strip()
    emit_response(asst, cleaned, source=source, engine=(ctx.engine if ctx else ""), turn_id=turn_id)

    if should_speak:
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


def _correct_mishears(text: str) -> str:
    words = text.split()
    for i in range(min(2, len(words))):
        w = words[i].lower()
        if w in SORA_MISHEARS:
            words[i] = "sora"
        elif w in NOVA_MISHEARS:
            words[i] = "nova"
    return " ".join(words)


# ── Persistent Audio Loop (sounddevice ring buffer) ────────

def _open_input_stream(device_idx: int | None, block_q: _queue.Queue):
    import sounddevice as sd

    def _callback(indata, frames, time_info, status):
        try:
            block_q.put_nowait(bytes(indata))
        except _queue.Full:
            try:
                block_q.get_nowait()
                block_q.put_nowait(bytes(indata))
            except Exception:
                pass

    try:
        stream = sd.RawInputStream(
            samplerate=SAMPLE_RATE,
            blocksize=512,       # 32ms frames
            channels=1,
            dtype="int16",
            device=device_idx,
            callback=_callback,
        )
        stream.start()
        return stream
    except Exception as e:
        if device_idx is not None:
            log.error(f"[Voice] Mic index {device_idx} failed ({e}); falling back to default.")
            stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=512,
                channels=1,
                dtype="int16",
                device=None,
                callback=_callback,
            )
            stream.start()
            return stream
        raise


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

    # Ring buffer retains ~380ms pre-speech so wake words / first syllables aren't clipped
    pre_roll: deque[np.ndarray] = deque(maxlen=12)
    recording = False
    recorded_frames: list[np.ndarray] = []
    rec_start_t = 0.0
    last_voice_t = 0.0

    _was_speaking = False
    _last_routed_text = ""
    _last_routed_time = 0.0
    _DEDUP_WINDOW = 6.0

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

            # Auto-sleep check when active and idle
            if _nova_state == NovaState.ACTIVE and not recording:
                if _active_until - time.time() <= 0:
                    _go_to_sleep(reason="timeout")
                    continue

            # Mute gate
            if _muted:
                _drain_queue(block_q)
                recording = False
                recorded_frames.clear()
                pre_roll.clear()
                time.sleep(0.08)
                continue

            # Echo guard: drop frames while TTS is speaking + post-buffer tail
            now = time.time()
            tts_active = (
                not _tts_queue.empty()
                or _state == VoiceState.SPEAKING
                or (now - _tts_last_ended_at) < _TTS_POST_BUFFER
            )
            if tts_active and not _ptt_event.is_set():
                _was_speaking = True
                _drain_queue(block_q)
                recording = False
                recorded_frames.clear()
                pre_roll.clear()
                time.sleep(0.05)
                continue

            if _was_speaking:
                _drain_queue(block_q)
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
            samples_f32 = pcm_i16.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(np.square(samples_f32)))) if len(samples_f32) else 0.0

            # Stream live microphone meter to UI when not speaking
            _fire("audio_level", min(1.0, rms * 8.0))

            is_active = (_nova_state == NovaState.ACTIVE)
            sleep_thresh = max(0.011, min(ambient_rms * 2.2, 0.025))
            active_thresh = max(_user_rms_threshold, ambient_rms * 2.4, 0.014)
            thresh = active_thresh if is_active else sleep_thresh

            ptt_forced = _ptt_event.is_set()
            if ptt_forced and not recording:
                _ptt_event.clear()
                recording = True
                recorded_frames = list(pre_roll) + [pcm_i16]
                rec_start_t = now
                last_voice_t = now
                set_state(VoiceState.LISTENING)
                continue

            if not recording:
                pre_roll.append(pcm_i16)
                if rms >= thresh:
                    recording = True
                    recorded_frames = list(pre_roll) + [pcm_i16]
                    rec_start_t = now
                    last_voice_t = now
            else:
                recorded_frames.append(pcm_i16)
                if rms >= thresh * 0.78:
                    last_voice_t = now

                pause_limit = 0.80 if is_active else 0.55
                max_len = 10.0 if is_active else 4.0
                elapsed = now - rec_start_t
                silence = now - last_voice_t

                if (silence >= pause_limit and elapsed >= 0.45) or elapsed >= max_len:
                    recording = False
                    utterance = np.concatenate(recorded_frames)
                    recorded_frames.clear()
                    pre_roll.clear()
                    _fire("audio_level", 0.0)

                    # Skip micro-clicks under 0.35s
                    if len(utterance) < int(SAMPLE_RATE * 0.35):
                        continue

                    if not is_active:
                        _process_sleep_utterance(utterance)
                    else:
                        _last_routed_text, _last_routed_time = _process_active_utterance(
                            utterance, _last_routed_text, _last_routed_time, _DEDUP_WINDOW
                        )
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
        _wake_up(silent=False)


def _process_active_utterance(
    utterance: np.ndarray,
    last_routed_text: str,
    last_routed_time: float,
    dedup_window: float,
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
        msg = (
            "Theek hai, ab main Hindi mein baat karunga." if new_lang == "hi"
            else "Theek aahe, aata mi Marathi madhye bolto." if new_lang == "mr"
            else "Switched back to English."
        )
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
        "stop", "yes", "no", "ok", "okay", "sure", "pause", "resume", "next",
        "briefing", "calendar", "emails", "schedule", "mute", "unmute",
    }
    if len(words) == 1 and words[0].rstrip(".,!?") not in known_single:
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
