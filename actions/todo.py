# actions/todo.py
"""Persistent To-Do list supporting legacy strings and interactive UI checkboxes."""
import threading
from config.settings import TODO_FILE
from core.logger import log
from core.storage import atomic_write_json, read_json
from core.voice import speak

_lock = threading.RLock()

TRIGGERS = (
    "to do", "todo", "to-do", "my list", "note", "notes",
    "add to", "remind me to", "remember to", "task", "tasks",
)


def _normalize(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append({"text": item.strip(), "done": False})
        elif isinstance(item, dict) and item.get("text"):
            out.append({"text": str(item["text"]).strip(), "done": bool(item.get("done", False))})
    return out


def _load() -> list[str]:
    """Legacy string list view (kept for morning_briefing compatibility)."""
    return [t["text"] for t in get_todos() if not t["done"]]


def get_todos() -> list[dict]:
    with _lock:
        return _normalize(read_json(TODO_FILE, []))


def _save_items(items: list[dict]) -> None:
    with _lock:
        atomic_write_json(TODO_FILE, items, indent=2)


def add_todo_item(text: str) -> dict | None:
    clean = text.strip()
    if not clean:
        return None
    clean = clean[0].upper() + clean[1:] if len(clean) > 1 else clean.upper()
    with _lock:
        items = get_todos()
        entry = {"text": clean, "done": False}
        items.append(entry)
        _save_items(items)
        return entry


def toggle_todo_item(index: int, done: bool | None = None) -> bool:
    with _lock:
        items = get_todos()
        if 0 <= index < len(items):
            items[index]["done"] = (not items[index]["done"]) if done is None else bool(done)
            _save_items(items)
            return True
    return False


def delete_todo_item(index: int) -> str | None:
    with _lock:
        items = get_todos()
        if 0 <= index < len(items):
            removed = items.pop(index)
            _save_items(items)
            return removed["text"]
    return None


def clear_todos() -> None:
    _save_items([])


def handle_todo(command: str) -> bool:
    c = command.lower()
    if not any(t in c for t in TRIGGERS):
        return False

    items = get_todos()
    pending = [t["text"] for t in items if not t["done"]]

    if any(k in c for k in ("read", "show", "what's on", "list", "tell me my")):
        if not pending:
            speak("Your to-do list is empty.")
        else:
            listing = ". ".join(f"{i}. {t}" for i, t in enumerate(pending[:6], 1))
            extra = f" And {len(pending) - 6} more." if len(pending) > 6 else ""
            speak(f"You have {len(pending)} item{'s' if len(pending) != 1 else ''} on your list. {listing}.{extra}")
        return True

    if "how many" in c and ("task" in c or "todo" in c or "list" in c):
        speak(f"You have {len(pending)} pending item{'s' if len(pending) != 1 else ''} on your list.")
        return True

    if any(k in c for k in ("clear my list", "clear all", "delete all tasks", "remove all")):
        clear_todos()
        speak("Your to-do list has been cleared.")
        return True

    if any(k in c for k in ("delete", "remove", "done with", "complete", "finished")):
        for w in c.split():
            if w.isdigit():
                removed = delete_todo_item(int(w) - 1)
                if removed is not None:
                    speak(f"Removed: {removed}")
                else:
                    speak(f"There is no item number {w} on your list.")
                return True
        speak("Please say the number of the item you want to remove. For example, remove item 2.")
        return True

    item = command
    for filler in sorted([
        "add to my to do list", "add to my todo list", "add to my list",
        "add to my notes", "add to list", "add a task", "add note",
        "add task", "remind me to", "remember to", "note that",
        "nova add", "sora add", "add", "note", "todo", "to do", "task",
    ], key=len, reverse=True):
        item = item.lower().replace(filler, "")
    item = item.strip().strip(".,!?")

    if not item:
        speak("What would you like to add to your list?")
        return True

    added = add_todo_item(item)
    pending_count = len([t for t in get_todos() if not t["done"]])
    speak(f"Added to your list: {added['text']}. You now have {pending_count} item{'s' if pending_count != 1 else ''}.")
    return True
