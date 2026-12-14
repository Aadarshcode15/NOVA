# core/conversation_log.py
"""Persistent SQLite conversation log with WAL concurrency and filtered search."""
import threading
from datetime import datetime, timedelta
from config.settings import DATA_DIR
from core.logger import log
from core.storage import get_sqlite_conn

DB_PATH = DATA_DIR / "conversations.db"
_lock = threading.Lock()


def init_db() -> None:
    """Create the messages table and indexes if missing."""
    with _lock:
        conn = get_sqlite_conn(DB_PATH)
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id        INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    assistant TEXT NOT NULL,
                    role      TEXT NOT NULL,
                    content   TEXT NOT NULL,
                    engine    TEXT
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_timestamp ON messages(timestamp)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_role_ts ON messages(role, timestamp)")
            conn.commit()
            log.info(f"[ConvLog] Database ready (WAL): {DB_PATH}")
        finally:
            conn.close()


def log_message(assistant: str, role: str, content: str, engine: str = "") -> None:
    """Insert one conversation turn. Silently no-ops on empty content."""
    if not content or not content.strip():
        return
    with _lock:
        conn = get_sqlite_conn(DB_PATH)
        try:
            conn.execute(
                "INSERT INTO messages (timestamp, assistant, role, content, engine) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    datetime.now().isoformat(timespec="seconds"),
                    assistant,
                    role,
                    content.strip(),
                    engine,
                ),
            )
            conn.commit()
        except Exception as e:
            log.error(f"[ConvLog] Insert failed: {e}")
        finally:
            conn.close()


def search(
    query_text: str,
    limit: int = 20,
    assistant: str | None = None,
    role: str | None = None,
) -> list:
    """Substring search across logged messages, most recent first."""
    clauses = ["content LIKE ?"]
    params: list = [f"%{query_text}%"]
    if assistant and assistant.lower() in ("nova", "sora"):
        clauses.append("LOWER(assistant) = ?")
        params.append(assistant.lower())
    if role and role.lower() in ("user", "assistant"):
        clauses.append("LOWER(role) = ?")
        params.append(role.lower())
    params.append(limit)
    sql = (
        "SELECT timestamp, assistant, role, content FROM messages "
        f"WHERE {' AND '.join(clauses)} ORDER BY timestamp DESC LIMIT ?"
    )
    with _lock:
        conn = get_sqlite_conn(DB_PATH)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()


def get_recent(limit: int = 20, assistant: str | None = None) -> list:
    clauses = []
    params: list = []
    if assistant and assistant.lower() in ("nova", "sora"):
        clauses.append("LOWER(assistant) = ?")
        params.append(assistant.lower())
    where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
    params.append(limit)
    with _lock:
        conn = get_sqlite_conn(DB_PATH)
        try:
            return conn.execute(
                f"SELECT timestamp, assistant, role, content FROM messages "
                f"{where}ORDER BY timestamp DESC LIMIT ?",
                params,
            ).fetchall()
        finally:
            conn.close()


def get_stats() -> dict:
    with _lock:
        conn = get_sqlite_conn(DB_PATH)
        try:
            total = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            first = conn.execute("SELECT MIN(timestamp) FROM messages").fetchone()[0]
            return {"total": total, "since": first}
        finally:
            conn.close()


def clear_all() -> int:
    """Delete all logged conversations and reset behavioral brain cache."""
    with _lock:
        conn = get_sqlite_conn(DB_PATH)
        try:
            cur = conn.execute("DELETE FROM messages")
            conn.commit()
            deleted = cur.rowcount
        finally:
            conn.close()
    try:
        from core.brain import reset_cache
        reset_cache()
    except Exception:
        pass
    return deleted


def prune_older_than(days: int = 90) -> int:
    """Prune messages older than N days."""
    with _lock:
        conn = get_sqlite_conn(DB_PATH)
        try:
            cutoff = (datetime.now() - timedelta(days=days)).isoformat()
            cur = conn.execute("DELETE FROM messages WHERE timestamp < ?", (cutoff,))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()
