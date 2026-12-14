# core/perf.py
"""Thread-safe per-turn latency tracker for STT, intent, LLM/action, and TTS."""
import threading
import time
import uuid
from collections import deque
from core.logger import log

_lock = threading.Lock()
_tls = threading.local()

# Active turns keyed by turn_id -> { "_start": float, stage: ms, ... }
_active_turns: dict[str, dict] = {}
_latest_turn_id: str | None = None

# Rolling history of completed turns for session-level averages
_history: deque[dict] = deque(maxlen=100)

STAGES = ["stt", "intent", "llm", "queued", "first_audio"]


def _resolve_turn_id(turn_id: str | None = None) -> str | None:
    if turn_id:
        return turn_id
    tls_id = getattr(_tls, "turn_id", None)
    if tls_id and tls_id in _active_turns:
        return tls_id
    return _latest_turn_id


def set_current_turn(turn_id: str | None) -> None:
    """Bind a turn_id to the current thread (used across worker handoffs)."""
    _tls.turn_id = turn_id


def get_current_turn() -> str | None:
    return getattr(_tls, "turn_id", None)


def start_turn(source: str = "voice", preview: str = "") -> str:
    """Start tracking a new turn and return its unique turn_id."""
    global _latest_turn_id
    tid = uuid.uuid4().hex[:10]
    with _lock:
        # Evict stale orphaned turns > 120s
        now = time.perf_counter()
        stale = [k for k, v in _active_turns.items() if now - v["_start"] > 120.0]
        for k in stale:
            _active_turns.pop(k, None)

        _active_turns[tid] = {
            "_start": now,
            "_source": source,
            "_preview": preview,
        }
        _latest_turn_id = tid
    _tls.turn_id = tid
    return tid


def mark(stage: str, turn_id: str | None = None) -> None:
    """Record elapsed ms since turn start for a stage."""
    with _lock:
        tid = _resolve_turn_id(turn_id)
        turn = _active_turns.get(tid) if tid else None
        if not turn:
            return
        turn[stage] = (time.perf_counter() - turn["_start"]) * 1000.0


def mark_once(stage: str, turn_id: str | None = None) -> bool:
    """Record elapsed ms only on the first call for this stage on the turn."""
    with _lock:
        tid = _resolve_turn_id(turn_id)
        turn = _active_turns.get(tid) if tid else None
        if not turn or stage in turn:
            return False
        turn[stage] = (time.perf_counter() - turn["_start"]) * 1000.0
        return True


def end_turn(command_preview: str = "", turn_id: str | None = None) -> dict:
    """Finalize turn, compute per-stage deltas, record in rolling history, and log."""
    with _lock:
        tid = _resolve_turn_id(turn_id)
        turn = _active_turns.pop(tid, None) if tid else None
        if not turn:
            return {}

        total_ms = (time.perf_counter() - turn["_start"]) * 1000.0
        preview = command_preview or turn.get("_preview", "")
        source = turn.get("_source", "voice")

        ordered = [s for s in STAGES if s in turn]
        breakdown: dict = {"source": source, "preview": preview[:50]}
        prev = 0.0
        for stage in ordered:
            val = float(turn[stage])
            breakdown[stage] = round(max(0.0, val - prev), 0)
            prev = val
        breakdown["total"] = round(total_ms, 0)
        _history.append(breakdown)

    if getattr(_tls, "turn_id", None) == tid:
        _tls.turn_id = None

    parts = " | ".join(f"{k}:{breakdown[k]:.0f}ms" for k in ordered)
    suffix = f" — '{preview[:40]}'" if preview else ""
    log.info(f"[Perf] ({source}) {parts} | TOTAL:{breakdown['total']:.0f}ms{suffix}")
    return breakdown


def get_recent_turns(limit: int = 15) -> list[dict]:
    with _lock:
        return list(_history)[-limit:]


def get_session_stats() -> dict:
    """Avg/min/max/count per stage across rolling session history."""
    with _lock:
        if not _history:
            return {}
        stats = {}
        for stage in STAGES + ["total"]:
            values = [h[stage] for h in _history if stage in h]
            if values:
                stats[stage] = {
                    "avg":   round(sum(values) / len(values), 0),
                    "min":   round(min(values), 0),
                    "max":   round(max(values), 0),
                    "count": len(values),
                }
        return stats


def log_session_stats() -> None:
    stats = get_session_stats()
    if not stats:
        return
    log.info("[Perf] ── Session Performance Summary ──")
    for stage, s in stats.items():
        log.info(
            f"[Perf]   {stage:12s} avg:{s['avg']:.0f}ms  "
            f"min:{s['min']:.0f}ms  max:{s['max']:.0f}ms  (n={s['count']})"
        )
