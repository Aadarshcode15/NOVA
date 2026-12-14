# core/stt_engine.py
"""
Multi-Tier Speech-to-Text & Neural VAD Pipeline ($0 Free Stack):
  - Audio front-end : DC removal, 80 Hz Butterworth high-pass, peak-limited AGC
  - Speech gate     : Silero VAD (ONNX, 32 ms @ 16 kHz)
  - Cloud Tier 1    : Groq whisper-large-v3 (32-layer) with dynamic vocabulary prompt
  - Cloud Tier 2    : Google Gemini 3 Flash Preview -> Gemini 2.5 Flash native audio failover
  - Local Tier 3    : Moonshine v2 Streaming (CPU ONNX + keyterm biasing, ~200 ms)
  - Local Tier 4    : faster-whisper (int8 CPU) fallback for multilingual / offline safety
"""
from collections import Counter
import io
import os
import re
import threading
import time
import wave

import numpy as np
import speech_recognition as sr

from config import user_config
from config.settings import CONTACTS_FILE, GEMINI_API_KEY, GROQ_API_KEY
from core.lang_state import get_lang
from core.logger import log
from core.storage import read_json

_COMPUTE_TYPE = "int8"
_DEVICE = "cpu"

# ── Lazy Model State ────────────────────────────────────────
_model = None
_loaded_model_size: str = ""
_model_lock = threading.Lock()

_moonshine_tr = None
_moonshine_arch_loaded: str = ""
_moonshine_lock = threading.Lock()
_moonshine_terms_sig: str = ""

_vad_stream_model = None
_vad_stream_lock = threading.Lock()
_vad_check_model = None
_vad_check_lock = threading.Lock()
_vad_failed: bool = False

_hp_sos = None
_MIN_RMS_ENERGY = 0.0045

_groq_cooldown_until: float = 0.0
_gemini_cooldown_until: float = 0.0


# ── Audio Normalization & DSP Front-End ─────────────────────

def _rms_energy(samples: np.ndarray) -> float:
    if len(samples) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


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
    """Convert sr.AudioData or numpy array -> in-memory 16 kHz 16-bit PCM WAV bytes."""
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


def clean_speech_audio(samples_f32: np.ndarray, sr: int = 16000) -> np.ndarray:
    """Strip DC offset & low-frequency rumble (<80 Hz) and normalize quiet mic levels."""
    global _hp_sos
    if len(samples_f32) < 160:
        return samples_f32.astype(np.float32, copy=False)

    x = samples_f32.astype(np.float32, copy=True)
    x -= float(np.mean(x))

    try:
        from scipy.signal import butter, sosfilt
        if _hp_sos is None:
            _hp_sos = butter(2, 80.0, btype="highpass", fs=sr, output="sos")
        x = sosfilt(_hp_sos, x).astype(np.float32, copy=False)
    except Exception:
        pass

    rms = _rms_energy(x)
    if 0.004 <= rms < 0.075:
        gain = min(4.5, 0.080 / rms)
        peak = float(np.max(np.abs(x)))
        if peak > 1e-5:
            gain = min(gain, 0.90 / peak)
        if gain > 1.05:
            x *= gain

    return np.clip(x, -1.0, 1.0).astype(np.float32, copy=False)


# ── Neural Silero VAD (ONNX) ────────────────────────────────

def load_vad() -> bool:
    """Lazily initialize Silero VAD ONNX models (streaming + stateless verifier)."""
    global _vad_stream_model, _vad_check_model, _vad_failed
    if _vad_stream_model is not None:
        return True
    if _vad_failed:
        return False
    with _vad_stream_lock:
        if _vad_stream_model is not None:
            return True
        try:
            from silero_vad import load_silero_vad
            _vad_stream_model = load_silero_vad(onnx=True)
            _vad_check_model = load_silero_vad(onnx=True)
            log.info("[VAD] Silero VAD (ONNX) ready.")
            return True
        except Exception as e:
            _vad_failed = True
            log.debug(f"[VAD] Silero VAD unavailable, using RMS gate fallback: {e}")
            return False


def reset_vad() -> None:
    if _vad_stream_model is None:
        return
    with _vad_stream_lock:
        try:
            _vad_stream_model.reset_states()
        except Exception:
            pass


def vad_prob(frame_f32: np.ndarray, sample_rate: int = 16000) -> float | None:
    """Return speech probability (0.0..1.0) for a 512-sample (32 ms) frame at 16 kHz."""
    if not bool(user_config.get("voice.vad_enabled", True)):
        return None
    if sample_rate != 16000 or len(frame_f32) != 512 or not load_vad():
        return None
    try:
        import torch
        t = torch.from_numpy(np.ascontiguousarray(frame_f32, dtype=np.float32))
        with _vad_stream_lock:
            prob = float(_vad_stream_model(t, sample_rate).item())
        return prob
    except Exception:
        return None


def has_speech(samples_f32: np.ndarray, threshold: float = 0.35, sample_rate: int = 16000) -> bool:
    """Statelessly check if a buffered clip contains real human speech via Silero VAD."""
    if not bool(user_config.get("voice.vad_enabled", True)) or sample_rate != 16000:
        return True
    if len(samples_f32) < 512 or not load_vad() or _vad_check_model is None:
        return True
    try:
        import torch
        x = np.ascontiguousarray(samples_f32, dtype=np.float32)
        with _vad_check_lock:
            _vad_check_model.reset_states()
            try:
                max_prob = 0.0
                for start in range(0, len(x) - 511, 512):
                    chunk = torch.from_numpy(x[start:start + 512])
                    p = float(_vad_check_model(chunk, sample_rate).item())
                    if p > max_prob:
                        max_prob = p
                    if max_prob >= threshold:
                        return True
                return False
            finally:
                _vad_check_model.reset_states()
    except Exception:
        return True


# ── Vocabulary Context & Hallucination Filtering ────────────

_BASE_VOCAB: tuple[str, ...] = (
    "NOVA", "Sora", "ChatGPT", "YouTube", "WhatsApp", "VS Code", "Spotify",
    "Chrome", "Discord", "Notepad", "Gemini", "Groq", "Ollama",
    "Pomodoro", "Focus session", "Dictation mode", "Work mode", "Study mode",
    "Night wind-down", "Join meeting", "Clipboard history", "Morning briefing",
    "Stop talking", "Pause focus", "Resume focus", "Take a break",
)

_vocab_cache_ts: float = 0.0
_vocab_cache_terms: list[str] = list(_BASE_VOCAB)


def _build_vocabulary_terms() -> list[str]:
    """Build deduplicated comma-free command & contact vocabulary (refreshed every 60s)."""
    global _vocab_cache_ts, _vocab_cache_terms
    now = time.time()
    if now - _vocab_cache_ts < 60.0 and _vocab_cache_terms:
        return _vocab_cache_terms

    terms: list[str] = list(_BASE_VOCAB)
    seen = {t.lower() for t in terms}
    try:
        contacts = read_json(CONTACTS_FILE, {})
        if isinstance(contacts, dict):
            for key, val in contacts.items():
                cand = ""
                if isinstance(val, dict):
                    cand = str(val.get("name") or key)
                elif isinstance(key, str):
                    cand = key
                clean = re.sub(r"[,;]+", " ", cand).strip()
                if clean and clean.lower() not in seen and len(terms) < 48:
                    seen.add(clean.lower())
                    terms.append(clean)
    except Exception:
        pass

    _vocab_cache_terms = terms
    _vocab_cache_ts = now
    return terms


def _build_stt_prompt() -> str:
    terms = _build_vocabulary_terms()
    return (
        "NOVA personal voice assistant in India. Prefer exact names and commands: "
        + ", ".join(terms)
        + "."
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
    "empty", "empty.", "[silence]", "(silence)",
})

_SILENCE_ARTIFACTS = frozenset({
    "trial", "trials", "you", "thank you", "bye", "empty", "",
})

_SINGLE_WORD_ALLOWLIST = frozenset({
    "nova", "sora", "mute", "unmute", "pause", "resume", "next", "stop",
    "wait", "hold", "quiet", "silence", "enough", "hush", "first", "second", "third",
    "weather", "time", "date", "battery", "help", "briefing", "pomodoro",
    "send", "submit", "confirm", "cancel", "abort", "yes", "no", "undo", "dictate",
})


def _is_repetitive(text: str) -> bool:
    words = text.split()
    if len(words) < 12:
        return False
    chunk = max(4, len(words) // 3)
    first = " ".join(words[:chunk]).lower()
    remainder = " ".join(words[chunk:]).lower()
    return first in remainder


def _allow_arbitrary_single_word() -> bool:
    try:
        from actions.dictation import is_dictating
        if is_dictating():
            return True
    except Exception:
        pass
    try:
        from core.voice import is_followup_active
        if is_followup_active():
            return True
    except Exception:
        pass
    return False


def _filter_transcript(text: str, backend: str = "STT") -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip().strip("\"'"))
    if not clean:
        return ""
    norm = clean.lower().rstrip(".!? ")
    if norm in _HALLUCINATIONS:
        log.debug(f"[STT] {backend}: filtered hallucination '{clean[:40]}'")
        return ""

    words = clean.split()
    if len(words) == 1 and len(norm) <= 2 and norm not in {"ok", "no", "hi"}:
        log.debug(f"[STT] {backend}: ignored micro-token '{clean}'")
        return ""
    if len(words) > 30:
        log.debug(f"[STT] {backend}: too long ({len(words)} words), likely noise")
        return ""

    counts = Counter(w.lower().strip(".,!?") for w in words)
    if counts.most_common(1)[0][1] / len(words) > 0.38 and len(words) >= 5:
        log.debug(f"[STT] {backend}: repetition loop detected '{clean[:50]}'")
        return ""
    if _is_repetitive(clean):
        log.debug(f"[STT] {backend}: repetitive pattern detected")
        return ""
    return clean


# ── Model Preload & Legacy Whisper Loader ───────────────────

def _target_model_size() -> str:
    val = user_config.get("voice.whisper_model", "small.en")
    return val.strip() if isinstance(val, str) and val.strip() else "small.en"


def load_model() -> bool:
    """Load local faster-whisper backup model (used for offline multilingual / Whisper fallback)."""
    global _model, _loaded_model_size
    target = _target_model_size()
    with _model_lock:
        if _model is not None and _loaded_model_size == target:
            return True
        try:
            from faster_whisper import WhisperModel
            threads = min(8, os.cpu_count() or 4)
            log.info(f"[STT] Loading faster-whisper '{target}' ({_COMPUTE_TYPE}, threads={threads})...")
            _model = WhisperModel(
                target,
                device=_DEVICE,
                compute_type=_COMPUTE_TYPE,
                cpu_threads=threads,
            )
            _loaded_model_size = target
            log.info(f"[STT] Whisper ready ({target}).")
            return True
        except Exception as e:
            log.error(f"[STT] Failed to load Whisper '{target}': {e}")
            return False


def _resolve_moonshine_arch(mv, name: str):
    key = (name or "medium-streaming").strip().lower()
    mapping = {
        "tiny": mv.ModelArch.TINY,
        "base": mv.ModelArch.BASE,
        "tiny-streaming": mv.ModelArch.TINY_STREAMING,
        "base-streaming": mv.ModelArch.BASE_STREAMING,
        "small-streaming": mv.ModelArch.SMALL_STREAMING,
        "medium-streaming": mv.ModelArch.MEDIUM_STREAMING,
    }
    return mapping.get(key, mv.ModelArch.MEDIUM_STREAMING)


def _find_cached_moonshine_dir(mv, target_name: str, arch) -> str | None:
    """Resolve locally cached Moonshine ONNX weights without hitting the network."""
    from config.settings import DATA_DIR
    slug_map = {
        "medium-streaming": "medium-streaming-en",
        "small-streaming": "small-streaming-en",
        "base-streaming": "base-streaming-en",
        "tiny-streaming": "tiny-streaming-en",
        "base": "base-en",
        "tiny": "tiny-en",
    }
    slug = slug_map.get(target_name, "medium-streaming-en")
    roots = [
        DATA_DIR / "models" / "moonshine" / slug,
        DATA_DIR / "models" / "moonshine",
    ]
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        roots.append(os.path.join(local_app, "moonshine_voice", "moonshine_voice", "Cache", "download.moonshine.ai", "model", slug))
    for base in roots:
        try:
            p = os.fspath(base)
            if not os.path.isdir(p):
                continue
            # Check direct folder or single quantized_* subdir
            candidates = [p] + [
                os.path.join(p, sub)
                for sub in sorted(os.listdir(p), reverse=True)
                if os.path.isdir(os.path.join(p, sub))
            ]
            for cand in candidates:
                has_enc = os.path.isfile(os.path.join(cand, "encoder.ort")) or os.path.isfile(os.path.join(cand, "encoder_model.ort"))
                has_tok = os.path.isfile(os.path.join(cand, "tokenizer.bin"))
                if has_enc and has_tok:
                    return cand
        except Exception:
            continue
    return None


def load_moonshine() -> bool:
    """Load local Moonshine v2 streaming ONNX transcriber with keyterm biasing."""
    global _moonshine_tr, _moonshine_arch_loaded, _moonshine_terms_sig
    from config.settings import DATA_DIR
    target_name = str(user_config.get("voice.moonshine_arch", "medium-streaming") or "medium-streaming").lower()
    with _moonshine_lock:
        if _moonshine_tr is not None and _moonshine_arch_loaded == target_name:
            return True
        try:
            import moonshine_voice as mv
            arch = _resolve_moonshine_arch(mv, target_name)
            m_path = _find_cached_moonshine_dir(mv, target_name, arch)
            m_arch = arch
            if not m_path:
                cache_dir = DATA_DIR / "models" / "moonshine_cache"
                cache_dir.mkdir(parents=True, exist_ok=True)
                m_path, m_arch = mv.get_model_for_language("en", arch, cache_root=cache_dir)
            tr = mv.Transcriber(model_path=m_path, model_arch=m_arch, options={"keyterm_boost": "2.5"})
            terms = _build_vocabulary_terms()
            try:
                tr.set_keyterms(terms)
                _moonshine_terms_sig = "|".join(terms)
            except Exception as e:
                log.debug(f"[STT] Moonshine set_keyterms skipped: {e}")
            if _moonshine_tr is not None:
                try:
                    _moonshine_tr.close()
                except Exception:
                    pass
            _moonshine_tr = tr
            _moonshine_arch_loaded = target_name
            log.info(f"[STT] Moonshine ready ({target_name}).")
            return True
        except Exception as e:
            log.debug(f"[STT] Moonshine unavailable: {e}")
            return False


def preload() -> None:
    def _warm():
        load_vad()
        ok = load_moonshine()
        if not ok or get_lang() != "en":
            load_model()
    threading.Thread(target=_warm, daemon=True, name="STT-Preloader").start()


def is_ready() -> bool:
    return (_moonshine_tr is not None) or (_model is not None)


# ── Backend Transcribers ────────────────────────────────────

def _transcribe_groq(audio: sr.AudioData | np.ndarray, wav_bytes: bytes | None = None) -> str:
    global _groq_cooldown_until
    if not GROQ_API_KEY or time.time() < _groq_cooldown_until:
        return ""

    if wav_bytes is None:
        wav_bytes = _to_wav_bytes(audio)
    if len(wav_bytes) < 14400:  # < ~0.45s PCM
        return ""

    lang = get_lang()
    whisper_lang = lang if lang in ("en", "hi", "mr") else "en"
    primary_model = str(user_config.get("voice.groq_stt_model", "whisper-large-v3") or "whisper-large-v3").strip()
    candidates = [primary_model]
    if primary_model != "whisper-large-v3-turbo":
        candidates.append("whisper-large-v3-turbo")

    try:
        from core.engine import get_groq_client
        client = get_groq_client()
        prompt = _build_stt_prompt()

        for gmodel in candidates:
            try:
                response = client.audio.transcriptions.create(
                    file=("audio.wav", wav_bytes),
                    model=gmodel,
                    language=whisper_lang,
                    prompt=prompt,
                    response_format="text",
                )
                text = (response if isinstance(response, str) else getattr(response, "text", "")).strip()
                if text:
                    log.debug(f"[STT] Groq ({gmodel}): '{text}'")
                    return _filter_transcript(text, backend="Groq")
                return ""
            except Exception as e:
                err = str(e)
                if "model_not_found" in err.lower() or "decommissioned" in err.lower():
                    log.warning(f"[STT] Groq model '{gmodel}' unavailable, trying fallback")
                    continue
                if "429" in err or "rate_limit" in err.lower():
                    wait_match = re.search(r"Please try again in ([\d.]+)s", err)
                    wait = float(wait_match.group(1)) if wait_match else 30.0
                    _groq_cooldown_until = time.time() + max(2.0, wait)
                    log.warning(f"[STT] Groq rate limited — switching to fallback for {wait:.0f}s")
                    return ""
                if "401" in err or "authentication" in err.lower():
                    log.error("[STT] Groq API key invalid — check GROQ_API_KEY in .env")
                    return ""
                if "400" in err or "invalid_request" in err.lower():
                    log.debug(f"[STT] Groq 400 (bad audio): {err[:80]}")
                    return ""
                log.debug(f"[STT] Groq unavailable ({gmodel}): {err[:80]}")
                return ""
    except Exception as e:
        log.debug(f"[STT] Groq client error: {e}")
    return ""


def _transcribe_gemini(audio_np: np.ndarray, wav_bytes: bytes) -> str:
    global _gemini_cooldown_until
    if not GEMINI_API_KEY or time.time() < _gemini_cooldown_until:
        return ""
    if len(wav_bytes) < 14400:
        return ""
    if not has_speech(audio_np, threshold=0.30):
        return ""

    primary = str(user_config.get("voice.gemini_stt_model", "gemini-3-flash-preview") or "gemini-3-flash-preview").strip()
    models = [primary] + (["gemini-2.5-flash"] if primary != "gemini-2.5-flash" else [])
    vocab = ", ".join(_build_vocabulary_terms()[:28])
    lang = get_lang()
    lang_hint = "Hindi or Indian English" if lang == "hi" else ("Marathi or Indian English" if lang == "mr" else "Indian or standard English")
    asr_prompt = (
        f"Transcribe ONLY the exact spoken words verbatim in plain text ({lang_hint}). "
        f"Use exact spellings for known terms when matching sound: {vocab}. "
        "Do not add quotes, labels, punctuation fixes beyond normal spelling, or commentary. "
        "If no intelligible speech exists, reply EMPTY."
    )

    try:
        from google.genai import types
        from core.engine import get_gemini_client

        client = get_gemini_client()
        part = types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav")

        for gmodel in models:
            try:
                try:
                    cfg = types.GenerateContentConfig(
                        temperature=0.0,
                        max_output_tokens=96,
                        thinking_config=types.ThinkingConfig(thinking_budget=0),
                    )
                    resp = client.models.generate_content(model=gmodel, contents=[part, asr_prompt], config=cfg)
                except Exception as inner_e:
                    if "thinking" in str(inner_e).lower() or "400" in str(inner_e):
                        cfg = types.GenerateContentConfig(temperature=0.0, max_output_tokens=96)
                        resp = client.models.generate_content(model=gmodel, contents=[part, asr_prompt], config=cfg)
                    else:
                        raise

                raw = (getattr(resp, "text", None) or "").strip()
                cleaned = _filter_transcript(raw, backend=f"Gemini({gmodel})")
                if cleaned:
                    log.info(f"[STT] Gemini ({gmodel}) ✓ '{cleaned}'")
                    return cleaned
                return ""
            except Exception as e:
                err = str(e)
                if "429" in err or "resource_exhausted" in err.lower() or "quota" in err.lower():
                    log.debug(f"[STT] Gemini '{gmodel}' rate limited: {err[:100]}")
                    if gmodel == models[-1]:
                        _gemini_cooldown_until = time.time() + 45.0
                    continue
                if "404" in err or "not found" in err.lower():
                    log.debug(f"[STT] Gemini '{gmodel}' unavailable, trying fallback")
                    continue
                log.debug(f"[STT] Gemini ({gmodel}) error: {err[:100]}")
                continue
    except Exception as e:
        log.debug(f"[STT] Gemini STT init error: {e}")
    return ""


def _transcribe_moonshine(audio_np: np.ndarray, filter_output: bool = True) -> str:
    global _moonshine_terms_sig
    if len(audio_np) < 4800 or not load_moonshine() or _moonshine_tr is None:
        return ""
    try:
        terms = _build_vocabulary_terms()
        sig = "|".join(terms)
        with _moonshine_lock:
            if sig != _moonshine_terms_sig:
                try:
                    _moonshine_tr.set_keyterms(terms)
                    _moonshine_terms_sig = sig
                except Exception:
                    pass
            res = _moonshine_tr.transcribe_without_streaming(audio_np.tolist(), 16000)
        raw = " ".join(ln.text.strip() for ln in getattr(res, "lines", []) if getattr(ln, "text", "")).strip()
        if not raw:
            return ""
        if not filter_output:
            low = raw.lower().rstrip(".!? ")
            return "" if low in _SILENCE_ARTIFACTS else raw.lower()
        return _filter_transcript(raw, backend="Moonshine")
    except Exception as e:
        log.debug(f"[STT] Moonshine error: {e}")
        return ""


def _transcribe_whisper(audio_np: np.ndarray, lang: str = "en") -> str:
    if len(audio_np) < 6400 or not load_model():
        return ""
    try:
        whisper_lang = lang if (lang in ("hi", "mr") and not _loaded_model_size.endswith(".en")) else "en"
        with _model_lock:
            segments, _ = _model.transcribe(
                audio_np,
                language=whisper_lang,
                beam_size=2,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=300, speech_pad_ms=250),
                condition_on_previous_text=False,
                temperature=0.0,
                initial_prompt=_build_stt_prompt(),
            )
        parts = [
            seg.text.strip()
            for seg in segments
            if seg.avg_logprob >= -1.0 and seg.no_speech_prob <= 0.80
        ]
        raw = " ".join(parts).strip()
        return _filter_transcript(raw, backend="Whisper")
    except Exception as e:
        log.error(f"[STT] Local Whisper error: {e}")
        return ""


# ── Main Command Transcription (Active Mode) ────────────────

def transcribe(audio: sr.AudioData | np.ndarray) -> str:
    audio_np = _to_numpy(audio)
    rms = _rms_energy(audio_np)
    if rms < _MIN_RMS_ENERGY:
        log.debug(f"[STT] Rejected: audio too quiet (RMS {rms:.4f} < {_MIN_RMS_ENERGY})")
        return ""

    cleaned_np = clean_speech_audio(audio_np, sr=16000)
    wav_bytes = _to_wav_bytes(cleaned_np, sample_rate=16000) if isinstance(audio, np.ndarray) else _to_wav_bytes(audio)

    mode = str(user_config.get("voice.stt_mode", "smart") or "smart").lower()
    lang = get_lang()

    if mode == "offline":
        if lang == "en":
            txt = _transcribe_moonshine(cleaned_np)
            if txt:
                log.info(f"[STT] Moonshine ✓ '{txt}'")
                return txt
        txt = _transcribe_whisper(cleaned_np, lang=lang)
        if txt:
            log.info(f"[STT] Local Whisper ✓ '{txt}'")
        return txt

    if mode == "local_first" and lang == "en":
        txt = _transcribe_moonshine(cleaned_np)
        if txt:
            log.info(f"[STT] Moonshine ✓ '{txt}'")
            return txt

    # Cloud Tier 1: Groq whisper-large-v3 (32-layer + vocabulary prompt)
    txt = _transcribe_groq(audio, wav_bytes=wav_bytes)
    if txt:
        log.info(f"[STT] Groq ✓ '{txt}'")
        return txt

    # Cloud Tier 2: Gemini 3 Flash Preview -> 2.5 Flash native audio failover
    txt = _transcribe_gemini(cleaned_np, wav_bytes)
    if txt:
        return txt

    # Local Tier 3: Moonshine v2 Streaming (~200 ms CPU with keyterms)
    if lang == "en":
        txt = _transcribe_moonshine(cleaned_np)
        if txt:
            log.info(f"[STT] Moonshine ✓ '{txt}'")
            return txt

    # Local Tier 4: faster-whisper fallback (supports non-English & safety net)
    txt = _transcribe_whisper(cleaned_np, lang=lang)
    if txt:
        log.info(f"[STT] Local Whisper ✓ '{txt}'")
    else:
        log.debug(f"[STT] All tiers empty (samples={len(audio_np)}, rms={rms:.4f})")
    return txt


# ── Wake Word Transcription (Sleep Mode, Local Only) ────────

def transcribe_wake_word(audio: sr.AudioData | np.ndarray) -> str:
    audio_np = _to_numpy(audio)
    if len(audio_np) < 4800 or _rms_energy(audio_np) < _MIN_RMS_ENERGY:
        return ""

    cleaned = clean_speech_audio(audio_np, sr=16000)

    # Fast ~200 ms wake check via Moonshine first
    txt = _transcribe_moonshine(cleaned, filter_output=False)
    if txt:
        log.info(f"[STT] Wake Moonshine: '{txt}'")
        return txt

    # Fallback to local faster-whisper if Moonshine isn't loaded
    if not load_model():
        return ""
    try:
        with _model_lock:
            segments, _ = _model.transcribe(
                cleaned,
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
