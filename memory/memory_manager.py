# memory/memory_manager.py
"""Long-term JSON memory with in-memory caching, atomic writes, and CRUD helpers."""
import copy
import hashlib as _hashlib
import json
import re as _re
import time as _time
from datetime import datetime
from threading import RLock
from config.settings import MEMORY_FILE
from core.logger import log
from core.storage import atomic_write_json, read_json

_lock = RLock()
MAX_VALUE_LENGTH = 380
MEMORY_MAX_CHARS = 2200

_mem_cache: dict | None = None
_prompt_cache: str | None = None

_MEMORY_STOPWORDS = frozenset({
    'i', 'my', 'me', 'the', 'a', 'an', 'is', 'am', 'are', 'was', 'were',
    'have', 'has', 'had', 'like', 'love', 'hate', 'want', 'live', 'work',
    'that', 'this', 'it', 'in', 'on', 'at', 'to', 'for', 'of', 'and',
    'so', 'do', 'did', 'be', 'been', 'being', 'also', 'just', 'really',
})

VALID_CATEGORIES = ("identity", "preferences", "projects", "relationships", "wishes", "notes")


def _make_memory_key(text: str) -> str:
    """Generate a collision-resistant, human-readable memory key."""
    words = _re.sub(r"[^\w\s]", "", text.lower()).split()
    meaningful = [w for w in words if w not in _MEMORY_STOPWORDS and len(w) > 2]
    base = "_".join(meaningful[:3]) if meaningful else "note"
    suffix = _hashlib.md5(f"{text}{_time.time()}".encode()).hexdigest()[:4]
    return f"{base}_{suffix}"


def migrate_v1_to_v2(memory: dict) -> dict:
    """Idempotent v1->v2 migration re-keying stopword keys."""
    changed = False
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue
        to_rekey = {k: v for k, v in items.items() if k in _MEMORY_STOPWORDS}
        for old_key, entry in to_rekey.items():
            val = entry.get("value", "") if isinstance(entry, dict) else str(entry)
            new_key = _make_memory_key(val)
            memory[cat][new_key] = entry
            del memory[cat][old_key]
            log.info(f"[Memory Migration] {cat}/{old_key} -> {cat}/{new_key}")
            changed = True
    if changed:
        log.info("[Memory Migration] Keys updated.")
    return memory


def _empty_memory() -> dict:
    return {cat: {} for cat in VALID_CATEGORIES}


def load_memory(force_reload: bool = False) -> dict:
    global _mem_cache
    with _lock:
        if _mem_cache is not None and not force_reload:
            return copy.deepcopy(_mem_cache)
        if not MEMORY_FILE.exists():
            _mem_cache = _empty_memory()
            return copy.deepcopy(_mem_cache)
        data = read_json(MEMORY_FILE, None)
        if isinstance(data, dict):
            base = _empty_memory()
            for key in base:
                if key not in data or not isinstance(data[key], dict):
                    data[key] = {}
            _mem_cache = data
        else:
            log.warning("[Memory] Corrupted or unreadable memory file; using empty schema.")
            _mem_cache = _empty_memory()
        return copy.deepcopy(_mem_cache)


def _trim_to_limit(memory: dict) -> dict:
    if len(json.dumps(memory, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
        return memory
    entries = []
    for cat, items in memory.items():
        if not isinstance(items, dict):
            continue
        for key, entry in items.items():
            if isinstance(entry, dict) and "value" in entry:
                entries.append((cat, key, entry))
    entries.sort(key=lambda t: t[2].get("updated", "0000-00-00"))
    for cat, key, _ in entries:
        if len(json.dumps(memory, ensure_ascii=False)) <= MEMORY_MAX_CHARS:
            break
        del memory[cat][key]
    return memory


def save_memory(memory: dict) -> None:
    global _mem_cache, _prompt_cache
    if not isinstance(memory, dict):
        return
    with _lock:
        trimmed = _trim_to_limit(copy.deepcopy(memory))
        atomic_write_json(MEMORY_FILE, trimmed, indent=2)
        _mem_cache = trimmed
        _prompt_cache = None


def update_memory(category: str, key: str, value: str) -> None:
    if category not in VALID_CATEGORIES:
        category = "notes"
    with _lock:
        memory = load_memory()
        new_val = value.strip()[:MAX_VALUE_LENGTH]
        if not new_val:
            return
        entry = {"value": new_val, "updated": datetime.now().strftime("%Y-%m-%d")}
        if memory[category].get(key, {}).get("value") != new_val:
            memory[category][key] = entry
            save_memory(memory)
            log.info(f"[Memory] Saved -> {category}/{key}: {new_val}")


def forget_memory(category: str, key: str) -> bool:
    """Forget by exact key in category, or fallback to matching key/value across categories."""
    with _lock:
        memory = load_memory()
        if key in memory.get(category, {}):
            del memory[category][key]
            save_memory(memory)
            return True
        needle = key.replace("_", " ").lower().strip()
        if needle:
            for cat in VALID_CATEGORIES:
                items = memory.get(cat, {})
                for k, entry in list(items.items()):
                    val = entry.get("value", "") if isinstance(entry, dict) else str(entry)
                    if needle in k.lower() or needle in val.lower():
                        del items[k]
                        save_memory(memory)
                        return True
        return False


def clear_memory() -> None:
    save_memory(_empty_memory())


def list_memories() -> list[dict]:
    """Return flat list of memory entries for UI management."""
    memory = load_memory()
    rows = []
    for cat in VALID_CATEGORIES:
        items = memory.get(cat, {})
        for key, entry in items.items():
            val = entry.get("value", "") if isinstance(entry, dict) else str(entry)
            updated = entry.get("updated", "") if isinstance(entry, dict) else ""
            if val:
                rows.append({"category": cat, "key": key, "value": val, "updated": updated})
    return rows


def format_memory_for_prompt(memory: dict | None = None) -> str:
    global _prompt_cache
    with _lock:
        if memory is None and _prompt_cache is not None:
            return _prompt_cache
        mem = memory if memory is not None else load_memory()
        if not mem:
            return ""
        lines = []
        identity = mem.get("identity", {})
        id_fields = ["name", "age", "birthday", "city", "job", "language", "nationality"]
        for field in id_fields:
            entry = identity.get(field)
            if entry:
                val = entry.get("value") if isinstance(entry, dict) else entry
                if val:
                    lines.append(f"{field.title()}: {val}")
        for key, entry in identity.items():
            if key in id_fields:
                continue
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                lines.append(f"{key.replace('_', ' ').title()}: {val}")

        sections = [
            ("preferences", "Preferences", 15, True),
            ("projects", "Active Projects", 8, True),
            ("relationships", "People", 10, True),
            ("wishes", "Wishes / Plans", 8, True),
            ("notes", "Notes", 8, False),
        ]
        for cat, heading, limit, title_key in sections:
            items = mem.get(cat, {})
            if items:
                lines.append(f"\n{heading}:")
                for key, entry in list(items.items())[:limit]:
                    val = entry.get("value") if isinstance(entry, dict) else entry
                    if val:
                        label = key.replace("_", " ").title() if title_key else key
                        lines.append(f"  - {label}: {val}")

        result = ("[WHAT YOU KNOW ABOUT THIS PERSON]\n" + "\n".join(lines))[:2000] + "\n" if lines else ""
        if memory is None:
            _prompt_cache = result
        return result


def get_memory_summary() -> str:
    memory = load_memory()
    parts = []
    for cat, items in memory.items():
        if not isinstance(items, dict) or not items:
            continue
        entries = []
        for key, entry in items.items():
            val = entry.get("value") if isinstance(entry, dict) else entry
            if val:
                entries.append(f"{key.replace('_', ' ')}: {val}")
        if entries:
            parts.append(f"{cat.title()} — " + ", ".join(entries))
    if not parts:
        return "I don't have anything saved in memory yet."
    return "Here is what I remember. " + ". ".join(parts) + "."
