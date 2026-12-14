# core/brain.py
"""
NOVA Behavioral Intelligence Layer.

Mines conversation history in a single SQLite pass to build a dynamic
behavioral context injected into prompts, cached for the session.
"""
import threading
from collections import Counter
from datetime import datetime, timedelta
from config.settings import DATA_DIR
from core.logger import log
from core.storage import get_sqlite_conn

DB_PATH = DATA_DIR / "conversations.db"
_lock = threading.Lock()
_cache: str = ""
_built = False

_STOPWORDS = frozenset({
    'what', 'who', 'how', 'is', 'the', 'a', 'an', 'in', 'on', 'at', 'to',
    'for', 'of', 'and', 'or', 'me', 'my', 'i', 'do', 'does', 'can', 'you',
    'tell', 'please', 'nova', 'sora', 'okay', 'yes', 'no', 'it', 'that',
    'this', 'are', 'was', 'were', 'be', 'been', 'have', 'has', 'had',
})

_CATEGORY_HINTS = {
    "music":    ("play", "song", "music", "spotify", "pause", "next"),
    "search":   ("who is", "what is", "tell me", "search", "find"),
    "weather":  ("weather", "temperature", "rain"),
    "code":     ("code", "write", "create", "build", "html", "python"),
    "calendar": ("calendar", "schedule", "meeting", "event"),
    "email":    ("email", "gmail", "inbox", "mail"),
    "news":     ("news", "headline"),
    "reminder": ("remind", "reminder", "alarm"),
}


def _fmt_hour(h: int) -> str:
    period = "AM" if h < 12 else "PM"
    display = 12 if h % 12 == 0 else h % 12
    return f"{display}{period}"


def _mine_history() -> tuple[int, list[str], list[str], list[int]]:
    """Collect total count, top topics (30d), categories (14d), and peak hours in one connection."""
    conn = get_sqlite_conn(DB_PATH)
    try:
        total = conn.execute("SELECT COUNT(*) FROM messages WHERE role='user'").fetchone()[0]
        if total < 5:
            return total, [], [], []

        cutoff_30 = (datetime.now() - timedelta(days=30)).isoformat()
        cutoff_14 = (datetime.now() - timedelta(days=14)).isoformat()

        rows = conn.execute(
            "SELECT timestamp, content FROM messages WHERE role='user' "
            "ORDER BY timestamp DESC LIMIT 500"
        ).fetchall()
    finally:
        conn.close()

    words: list[str] = []
    hours: list[int] = []
    cat_counts: Counter = Counter()

    for ts, content in rows:
        if len(ts) > 13:
            try:
                hours.append(int(ts[11:13]))
            except ValueError:
                pass
        if ts > cutoff_30:
            for w in content.lower().split():
                clean = w.strip(".,!?\"'")
                if len(clean) > 3 and clean not in _STOPWORDS:
                    words.append(clean)
        if ts > cutoff_14:
            cl = content.lower()
            for cat, hints in _CATEGORY_HINTS.items():
                if any(h in cl for h in hints):
                    cat_counts[cat] += 1

    topics = [word for word, _ in Counter(words).most_common(6) if len(word) > 3]
    cats = [cat for cat, _ in cat_counts.most_common(5)]
    peak_hours = sorted(h for h, _ in Counter(hours).most_common(3))
    return total, topics, cats, peak_hours


def build_behavioral_context() -> str:
    """Build and cache behavioral context from conversation history once per session."""
    global _cache, _built
    with _lock:
        if _built:
            return _cache
        try:
            total, topics, cats, peak_hours = _mine_history()
        except Exception as e:
            log.debug(f"[Brain] Mining skipped: {e}")
            _built = True
            _cache = ""
            return ""

        if total < 5:
            _built = True
            _cache = ""
            return ""

        lines = [
            "[BEHAVIORAL CONTEXT — learned from usage history]",
            f"Total interactions logged: {total}",
        ]
        if topics:
            lines.append(f"Frequent topics (last 30 days): {', '.join(topics)}")
        if cats:
            lines.append(f"Most used features (last 14 days): {', '.join(cats)}")
        if peak_hours:
            lines.append(f"Typically active at: {', '.join(_fmt_hour(h) for h in peak_hours)}")

        _cache = "\n".join(lines)
        _built = True
        log.info(f"[Brain] Behavioral context built ({total} interactions, {len(cats)} categories)")
        return _cache


NOVA_FEW_SHOT = """
[NOVA RESPONSE EXAMPLES — follow this format exactly]

User: play something chill
NOVA: Playing a chill playlist on Spotify for you.

User: who is Sachin Tendulkar
NOVA: Sachin Tendulkar is a legendary Indian cricketer widely regarded as one of the greatest batsmen of all time, with 100 international centuries to his name.

User: what is machine learning
NOVA: Machine learning is a branch of AI where systems learn patterns from data to make predictions or decisions without being explicitly programmed for each task.

User: open youtube and play lo-fi music
NOVA: Opening YouTube and searching for lo-fi music now.

User: remind me to call mom at 6 PM
NOVA: Done, I will remind you to call mom at 6 PM today.

User: write code for a login form in HTML
NOVA: Writing a complete HTML login form with styling. One moment.

User: what is on my calendar today
NOVA: You have two events today: standup at 10 AM and gym at 6 PM.

User: summarize my emails
NOVA: You have 3 unread emails. One from Raj about the project update, one newsletter, and one from Google about your account.
[END EXAMPLES]
"""


def get_few_shot_examples() -> str:
    return NOVA_FEW_SHOT


def get_full_brain_context(include_voice_examples: bool = True) -> str:
    behavioral = build_behavioral_context()
    parts = []
    if behavioral:
        parts.append(behavioral)
    if include_voice_examples:
        parts.append(NOVA_FEW_SHOT)
    return "\n\n".join(parts)


def reset_cache() -> None:
    global _built, _cache
    with _lock:
        _built = False
        _cache = ""
