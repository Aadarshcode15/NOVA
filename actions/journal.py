# actions/journal.py
"""Voice Journal with Markdown storage and UI inspection helpers."""
import re
from datetime import datetime, timedelta
from pathlib import Path
from config.settings import DATA_DIR
from core.engine import raw_query
from core.logger import log
from core.voice import speak

JOURNAL_DIR = DATA_DIR / "journal"
JOURNAL_DIR.mkdir(parents=True, exist_ok=True)

_awaiting_note: bool = False


def is_awaiting_note() -> bool:
    return _awaiting_note


def capture_and_save(transcribed_text: str) -> None:
    global _awaiting_note
    _awaiting_note = False
    _write_entry(transcribed_text)
    speak("Voice note saved to your journal.")
    log.info(f"[Journal] Entry saved: '{transcribed_text[:60]}'")


def _journal_path(date: datetime | None = None) -> Path:
    d = date or datetime.now()
    return JOURNAL_DIR / f"{d.strftime('%Y-%m-%d')}.md"


def _write_entry(text: str, date: datetime | None = None) -> None:
    path = _journal_path(date)
    timestamp = datetime.now().strftime("%H:%M")
    if path.exists():
        existing = path.read_text(encoding="utf-8")
    else:
        d_str = (date or datetime.now()).strftime("%A, %B %d %Y")
        existing = f"# Journal — {d_str}\n\n"
    entry = f"**[{timestamp}]** {text.strip()}\n\n"
    path.write_text(existing + entry, encoding="utf-8")
    try:
        from core.file_index import index_file
        index_file(path, kind="journal")
    except Exception:
        pass


def add_entry_direct(text: str) -> None:
    """Save a journal entry directly (used by UI panel)."""
    if text and text.strip():
        _write_entry(text)


def get_entries_list(date: datetime | None = None) -> list[dict]:
    """Return structured entries [{'time': 'HH:MM', 'text': '...'}] for UI."""
    path = _journal_path(date)
    if not path.exists():
        return []
    content = path.read_text(encoding="utf-8")
    entries = []
    for match in re.finditer(r"\*\*\[([\d:]+)\]\*\*\s*(.+)", content):
        entries.append({"time": match.group(1), "text": match.group(2).strip()})
    return entries


def list_journal_dates(limit: int = 14) -> list[str]:
    files = sorted(JOURNAL_DIR.glob("*.md"), reverse=True)
    return [f.stem for f in files[:limit]]


def _read_entries(date: datetime | None = None) -> str:
    path = _journal_path(date)
    if not path.exists():
        return ""
    content = path.read_text(encoding="utf-8")
    content = re.sub(r"#+ ", "", content)
    content = re.sub(r"\*\*\[[\d:]+\]\*\* ", "", content)
    return content.strip()


def _count_entries(date: datetime | None = None) -> int:
    path = _journal_path(date)
    if not path.exists():
        return 0
    return path.read_text(encoding="utf-8").count("**[")


TRIGGERS = (
    "voice note", "journal", "add a note", "add note",
    "record a note", "start a note", "new note",
    "read my journal", "what did i note", "what did i write",
    "search my notes", "search my journal", "journal entry",
    "open journal", "today's notes", "yesterday's notes",
)

_ADD_TRIGGERS = (
    "add a voice note", "add a note", "add note",
    "record a note", "start a note", "new note",
    "voice note", "add to journal", "journal entry",
    "start voice note",
)

_READ_TRIGGERS = (
    "read my journal", "what did i note", "read journal",
    "today's notes", "open journal", "show my journal",
    "read today's journal",
)

_YESTERDAY_TRIGGERS = (
    "yesterday", "yesterday's notes", "yesterday's journal",
)


def handle_journal(command: str) -> bool:
    global _awaiting_note
    c = command.lower().strip()
    if not any(t in c for t in TRIGGERS):
        return False

    if any(k in c for k in ("what did i write about", "search my journal for", "search my notes for", "did i write about")):
        topic = re.sub(
            r"^(?:what did i write about|search my journal for|search my notes for|did i write about)\s*",
            "",
            c,
        ).strip(" .?!")
        if not topic:
            speak("What topic should I look up in your notes?")
            return True
        from core.file_index import search_index
        hits = search_index(topic, kind="journal", limit=5)
        if not hits:
            speak(f"I couldn't find anything about {topic} in your journal notes.")
            return True
        excerpts = "\n\n".join(f"[{Path(h['path']).stem}]: {h['snippet']}" for h in hits)
        summary = raw_query(
            f"Answer briefly in 2-3 spoken sentences what the user wrote about '{topic}' based on these journal excerpts:\n\n{excerpts}",
            system="Summarize personal notes concisely for voice. No markdown.",
        )
        speak(summary or f"Found {len(hits)} journal notes mentioning {topic}: {hits[0]['snippet']}")
        return True

    if any(t in c for t in _YESTERDAY_TRIGGERS):
        yesterday = datetime.now() - timedelta(days=1)
        entries = _read_entries(yesterday)
        count = _count_entries(yesterday)
        if not entries:
            speak("No journal entries from yesterday.")
            return True
        speak(f"Yesterday you noted {count} thing{'s' if count != 1 else ''}.")
        summary = raw_query(
            f"Summarize these journal entries briefly in 2-3 spoken sentences:\n\n{entries[:2000]}",
            system="Summarize personal journal entries for a voice assistant. Be natural.",
        )
        speak(summary or entries[:300])
        return True

    if any(t in c for t in _READ_TRIGGERS):
        entries = _read_entries()
        count = _count_entries()
        if not entries:
            speak("No journal entries for today yet. Say 'add a voice note' to create one.")
            return True
        if count <= 3:
            clean = re.sub(r"\n{2,}", ". ", entries).strip()
            speak(f"You have {count} note{'s' if count != 1 else ''} today. {clean[:600]}")
        else:
            summary = raw_query(
                f"Summarize these journal entries in 3 spoken sentences:\n\n{entries[:2000]}",
                system="Summarize personal journal notes for a voice assistant.",
            )
            speak(f"You have {count} notes today. {summary or entries[:300]}")
        return True

    if any(t in c for t in _ADD_TRIGGERS):
        inline = ""
        for sep in [":", " that ", " saying ", " to say "]:
            if sep in command:
                inline = command.split(sep, 1)[1].strip()
                break
        if not inline:
            remaining = c
            for trigger in sorted(_ADD_TRIGGERS, key=len, reverse=True):
                remaining = remaining.replace(trigger, "").strip()
            remaining = remaining.strip(".,!?:- ")
            if len(remaining) > 5:
                inline = remaining

        if inline:
            _write_entry(inline)
            speak(f"Noted: {inline}")
        else:
            _awaiting_note = True
            speak("Recording. Say your note now.")
        return True

    return False
