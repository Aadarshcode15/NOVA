# core/stt_engine.py
"""
Hybrid Speech-to-Text engine:
  - Primary (active): Groq whisper-large-v3-turbo via pooled client + in-memory WAV
  - Fallback / Wake-word: Local faster-whisper (int8 CPU, VAD filtered)
"""
from collections import Counter
import io
import re
import threading
import time
import wave
import numpy as np
import speech_recognition as sr

from config import user_config
from config.settings import GROQ_API_KEY
from core.logger import log

_COMPUTE_TYPE = "int8"
_DEVICE = "cpu"

_model = None
_loaded_model_size: str = ""
_model_lock = threading.Lock()


def _target_model_size() -> str:
    val = user_config.get("voice.whisper_model", "small.en")
    return val.strip() if isinstance(val, str) and val.strip() else "small.en"


def load_model() -> bool:
    global _model, _loaded_model_size
    target = _target_model_size()
    with _model_lock:
        if _model is not None and _loaded_model_size == target:
            return True
        try:
            from faster_whisper import WhisperModel
            log.info(f"[STT] Loading faster-whisper '{target}' ({_COMPUTE_TYPE})...")
            _model = WhisperModel(
                target,
                device=_DEVICE,
                compute_type=_COMPUTE_TYPE,
            )
            _loaded_model_size = target
            log.info(f"[STT] Whisper ready ({target}).")
            return True
        except Exception as e:
            log.error(f"[STT] Failed to load Whisper '{target}': {e}")
            return False


def preload() -> None:
    threading.Thread(target=load_model, daemon=True, name="Whisper-Loader").start()


def is_ready() -> bool:
    return _model is not None


# ── Audio normalization helpers ─────────────────────────────

def _to_numpy(audio: sr.AudioData | np.ndarray) -> np.ndarray:
    """Convert sr.AudioData or numpy array -> float32 mono array in [-1.0, 1.0]."""
    if isinstance(audio, np.ndarray):
        if audio.dtype == np.float32:
            return audio
        if audio.dtype == np.int16:
            return audio.astype(np.float32) / 32768.0
        return audio.astype(np.float32)
    wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
    samples = np.frombuffer(wav_bytes, dtype=np.int16).astype(np.float32)
    return samples / 32768.0


def _to_wav_bytes(audio: sr.AudioData | np.ndarray, sample_rate: int = 16000) -> bytes:
    """Convert sr.AudioData or numpy array -> in-memory 16kHz 16-bit PCM WAV bytes."""
    if not isinstance(audio, np.ndarray):
        return audio.get_wav_data(convert_rate=sample_rate, convert_width=2)
    if audio.dtype == np.int16:
        pcm = audio
    else:
        clipped = np.clip(audio, -1.0, 1.0)
        pcm = (clipped * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def to_sr_audio(audio: sr.AudioData | np.ndarray, sample_rate: int = 16000) -> sr.AudioData:
    """Convert numpy array -> sr.AudioData for SpeechRecognition Google fallback."""
    if isinstance(audio, sr.AudioData):
        return audio
    if audio.dtype == np.int16:
        pcm = audio
    else:
        pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
    return sr.AudioData(pcm.tobytes(), sample_rate, 2)


# ── Energy gate ─────────────────────────────────────────────
_MIN_RMS_ENERGY = 0.0045


def _rms_energy(samples: np.ndarray) -> float:
    if len(samples) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


# ── Vocabulary prompt (local Whisper only) ──────────────────
CONTACT_NAMES = "Raj, Priya, Amit, Rohan, Ananya"

_NOVA_PROMPT = (
    f"NOVA voice assistant. Mumbai, India. Contacts: {CONTACT_NAMES}. "
    "Commands: open Chrome, Spotify, WhatsApp, VS Code, Discord, YouTube, "
    "volume up, volume down, set volume to fifty, brightness, screenshot, "
    "what is the weather, what time is it, check battery, "
    "play music, pause music, next song, previous song, "
    "morning briefing, daily briefing, check my emails, send email, "
    "what's on my calendar, add to my calendar, write code, run code, "
    "remind me to, add to my to-do list, search Amazon for, "
    "see the clipboard, record morning routine, stop recording, "
    "add a voice note, read my journal, switch to Gemini, Groq, Ollama."
)

_HALLUCINATIONS = frozenset({
    "", ".", "..", "...", "you", "thank you", "thanks",
    "thank you.", "thanks.", "bye", "bye.", "okay", "ok",
    "thank you for watching.", "thanks for watching.",
    "please subscribe.", "like and subscribe.",
    "mumbai, india.", "mumbai, india", "contacts.", "contacts",
    "mailand, the", "mardi, india.", "mardi, india",
    "and the", "and the.", "i'm going to go.", "i'm going to go",
    "be your name", "maddin", "mailand", "trial", "trial.", "trials",
})

_SILENCE_ARTIFACTS = frozenset({
    "trial", "trials", "you", "thank you", "bye", "",
})


def _is_repetitive(text: str) -> bool:
    words = text.split()
    if len(words) < 12:
        return False
    chunk = max(4, len(words) // 3)
    first = " ".join(words[:chunk]).lower()
    remainder = " ".join(words[chunk:]).lower()
    return first in remainder


# ── Groq hosted Whisper (primary, online, zero disk I/O) ─────

_groq_cooldown_until: float = 0.0


def _transcribe_groq(audio: sr.AudioData | np.ndarray) -> str:
    global _groq_cooldown_until
    if not GROQ_API_KEY:
        return ""
    if time.time() < _groq_cooldown_until:
        return ""

    wav_bytes = _to_wav_bytes(audio)
    if len(wav_bytes) < 14400:   # < ~0.45s PCM
        return ""

    try:
        from core.engine import get_groq_client
        client = get_groq_client()
        response = client.audio.transcriptions.create(
            file=("audio.wav", wav_bytes),
            model="whisper-large-v3-turbo",
            language="en",
            response_format="text",
        )

        text = (
            response if isinstance(response, str) else getattr(response, "text", "")
        ).strip()

        if not text:
            return ""

        normalised = text.lower().rstrip(".!? ")
        if normalised in _HALLUCINATIONS:
            log.debug(f"[STT] Groq: filtered hallucination '{text[:40]}'")
            return ""

        words = text.split()
        if len(words) < 2:
            # Allow recognized 1-word commands ("nova", "send", "confirm", "cancel", etc.)
            if normalised not in {
                "nova", "sora", "mute", "unmute", "pause", "resume", "next", "stop",
                "wait", "hold", "quiet", "silence", "enough", "hush", "first", "second", "third",
                "weather", "time", "date", "battery", "help", "briefing",
                "send", "submit", "confirm", "cancel", "abort", "yes", "no", "undo", "dictate",
            }:
                log.debug(f"[STT] Groq: too short ({len(words)} words) '{text}'")
                return ""
        if len(words) > 25:
            log.debug(f"[STT] Groq: too long ({len(words)} words), likely noise")
            return ""

        word_counts = Counter(w.lower().strip(".,!?") for w in words)
        _, top_ct = word_counts.most_common(1)[0]
        if top_ct / len(words) > 0.35 and len(words) >= 4:
            log.debug(f"[STT] Groq: repetition loop detected '{text[:50]}'")
            return ""

        if _is_repetitive(text):
            log.debug("[STT] Groq: repetitive pattern detected")
            return ""

        log.debug(f"[STT] Groq Whisper: '{text}'")
        return text

    except Exception as e:
        err = str(e)
        if "400" in err or "invalid_request" in err.lower():
            log.debug(f"[STT] Groq 400 (bad audio): {err[:80]}")
        elif "429" in err or "rate_limit" in err.lower():
            wait_match = re.search(r"Please try again in ([\d.]+)s", err)
            wait = float(wait_match.group(1)) if wait_match else 30.0
            _groq_cooldown_until = time.time() + max(2.0, wait)
            log.warning(f"[STT] Groq rate limited — using local Whisper for {wait:.0f}s")
        elif "401" in err or "authentication" in err.lower():
            log.error("[STT] Groq API key invalid — check GROQ_API_KEY in .env")
        elif "503" in err or "502" in err or "unavailable" in err.lower():
            log.debug("[STT] Groq server unavailable — using local Whisper")
        else:
            log.debug(f"[STT] Groq unavailable: {err[:80]}")
        return ""


# ── Main command transcription (active mode) ────────────────

def transcribe(audio: sr.AudioData | np.ndarray) -> str:
    audio_np = _to_numpy(audio)
    rms = _rms_energy(audio_np)
    if rms < _MIN_RMS_ENERGY:
        log.debug(f"[STT] Rejected: audio too quiet (RMS {rms:.4f} < {_MIN_RMS_ENERGY})")
        return ""

    text = _transcribe_groq(audio)
    if text:
        log.info(f"[STT] Groq ✓ '{text}'")
        return text

    log.debug("[STT] Groq unavailable — using local Whisper")
    if not load_model():
        return ""

    try:
        if len(audio_np) < 6400:
            return ""

        with _model_lock:
            segments, _ = _model.transcribe(
                audio_np,
                language="en",
                beam_size=2,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=300, speech_pad_ms=250),
                condition_on_previous_text=False,
                temperature=0.0,
                initial_prompt=_NOVA_PROMPT,
            )

        parts = [
            seg.text.strip()
            for seg in segments
            if seg.avg_logprob >= -1.0 and seg.no_speech_prob <= 0.80
        ]
        text = " ".join(parts).strip()

        if text.lower().rstrip(".!? ") in _HALLUCINATIONS:
            return ""
        if len(text.split()) > 25 or _is_repetitive(text):
            return ""

        if text:
            log.info(f"[STT] Local ✓ '{text}'")
        else:
            log.debug(f"[STT] Local empty (samples={len(audio_np)}, rms={rms:.4f})")
        return text

    except Exception as e:
        log.error(f"[STT] Local Whisper error: {e}")
        return ""


# ── Wake word transcription (sleep mode, local only) ────────

def transcribe_wake_word(audio: sr.AudioData | np.ndarray) -> str:
    if not load_model():
        return ""

    try:
        audio_np = _to_numpy(audio)
        if len(audio_np) < 6400:
            return ""

        rms = _rms_energy(audio_np)
        if rms < _MIN_RMS_ENERGY:
            return ""

        with _model_lock:
            segments, _ = _model.transcribe(
                audio_np,
                language="en",
                beam_size=3,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=300, speech_pad_ms=100),
                condition_on_previous_text=False,
                temperature=0.0,
                no_speech_threshold=0.6,
            )

        parts = [seg.text.strip() for seg in segments if seg.no_speech_prob <= 0.5]
        text = " ".join(parts).strip().lower()

        if text in _SILENCE_ARTIFACTS:
            return ""

        if text:
            log.info(f"[STT] Wake Whisper: '{text}'")
        return text

    except Exception as e:
        log.debug(f"[STT] Wake word transcription error: {e}")
        return ""
