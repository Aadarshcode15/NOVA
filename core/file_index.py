# core/file_index.py
"""
Instant Local Search via SQLite FTS5 (WAL mode):
  - Incrementally indexes Desktop, Documents, Nova Code Helper, and data/journal/
  - Supports millisecond full-text queries ("resume PDF", "what did I write about transformers?")
"""
from pathlib import Path
import re
import threading
import time

from config.settings import DATA_DIR
from core.logger import log
from core.storage import get_sqlite_conn, get_windows_folder

INDEX_DB = DATA_DIR / "local_index.db"

_lock = threading.RLock()
_init_done = False

_TEXT_EXTS = frozenset({
    ".md", ".txt", ".py", ".json", ".csv", ".log", ".ini", ".yaml", ".yml",
    ".html", ".css", ".js", ".ts", ".sql",
})
_SKIP_DIRS = frozenset({
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache",
    "AppData", "site-packages", "dist", "build",
})
_MAX_FILE_BYTES = 160_000
_MAX_TEXT_CHARS = 18_000


def _ensure_schema() -> None:
    global _init_done
    with _lock:
        if _init_done:
            return
        conn = get_sqlite_conn(INDEX_DB)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS file_meta ("
                "path TEXT PRIMARY KEY, mtime REAL NOT NULL, kind TEXT NOT NULL)"
            )
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5("
                "path UNINDEXED, title, kind, content, tokenize='porter unicode61')"
            )
            conn.commit()
            _init_done = True
        finally:
            conn.close()


def _tokenize_title(p: Path) -> str:
    stem_tokens = re.sub(r"[_\-\.]+", " ", p.name)
    return f"{p.name} {stem_tokens}".strip()


def _extract_content(p: Path) -> str:
    try:
        if p.suffix.lower() not in _TEXT_EXTS:
            return f"{_tokenize_title(p)} {p.parent.name}"
        if p.stat().st_size > _MAX_FILE_BYTES:
            return _tokenize_title(p)
        text = p.read_text(encoding="utf-8", errors="ignore")
        return text[:_MAX_TEXT_CHARS]
    except Exception:
        return _tokenize_title(p)


def default_index_roots() -> list[tuple[Path, str]]:
    """Return deduplicated (directory, kind) pairs for local indexing."""
    roots: list[tuple[Path, str]] = []
    seen: set[Path] = set()

    def _add(p: Path, kind: str) -> None:
        try:
            rp = p.resolve()
            if rp.exists() and rp.is_dir() and rp not in seen:
                seen.add(rp)
                roots.append((rp, kind))
        except Exception:
            pass

    desk = get_windows_folder("desktop")
    docs = get_windows_folder("documents")
    _add(DATA_DIR / "journal", "journal")
    _add(desk / "Nova Code Helper", "code")
    _add(desk, "file")
    _add(docs, "file")
    return roots


def index_file(p: Path, kind: str = "file") -> bool:
    """Insert or update a single file in the FTS5 index if its mtime changed."""
    _ensure_schema()
    try:
        if not p.is_file():
            return False
        rp = str(p.resolve())
        mtime = p.stat().st_mtime
    except Exception:
        return False

    conn = get_sqlite_conn(INDEX_DB)
    try:
        row = conn.execute("SELECT mtime FROM file_meta WHERE path=?", (rp,)).fetchone()
        if row and abs(float(row[0]) - mtime) < 0.001:
            return False

        title = _tokenize_title(p)
        content = _extract_content(p)
        conn.execute("DELETE FROM docs_fts WHERE path=?", (rp,))
        conn.execute(
            "INSERT INTO docs_fts (path, title, kind, content) VALUES (?, ?, ?, ?)",
            (rp, title, kind, content),
        )
        conn.execute(
            "INSERT OR REPLACE INTO file_meta (path, mtime, kind) VALUES (?, ?, ?)",
            (rp, mtime, kind),
        )
        conn.commit()
        return True
    except Exception as e:
        log.debug(f"[FileIndex] Failed indexing '{p}': {e}")
        return False
    finally:
        conn.close()


def refresh_index(roots: list[tuple[Path, str]] | None = None, max_files: int = 2500) -> int:
    """Incrementally scan target roots and update modified/new files."""
    _ensure_schema()
    scan_roots = roots if roots is not None else default_index_roots()
    updated = 0
    seen_total = 0

    for root, kind in scan_roots:
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack and seen_total < max_files:
            cur_dir, depth = stack.pop()
            try:
                entries = list(cur_dir.iterdir())
            except Exception:
                continue
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                if entry.is_dir():
                    if entry.name not in _SKIP_DIRS and depth < 4:
                        stack.append((entry, depth + 1))
                elif entry.is_file():
                    seen_total += 1
                    file_kind = "code" if entry.suffix.lower() in (".py", ".js", ".ts", ".html") and kind != "journal" else kind
                    if index_file(entry, kind=file_kind):
                        updated += 1
                    if seen_total >= max_files:
                        break

    if updated:
        log.info(f"[FileIndex] Indexed/updated {updated} local items ({seen_total} scanned).")
    return updated


def search_index(query: str, kind: str | None = None, limit: int = 8) -> list[dict]:
    """Full-text FTS5 search over filenames, notes, code, and documents."""
    _ensure_schema()
    tokens = [t for t in re.findall(r"[a-zA-Z0-9]+", (query or "").lower()) if len(t) >= 2]
    if not tokens:
        return []

    fts_expr = " ".join(f"{tok}*" for tok in tokens[:8])
    conn = get_sqlite_conn(INDEX_DB)
    try:
        sql = (
            "SELECT path, title, kind, snippet(docs_fts, 3, '', '', '...', 18) AS snip "
            "FROM docs_fts WHERE docs_fts MATCH ?"
        )
        params: list = [fts_expr]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [
            {"path": r[0], "title": r[1], "kind": r[2], "snippet": (r[3] or "").strip()}
            for r in rows
        ]
    except Exception as e:
        log.debug(f"[FileIndex] FTS fallback for {query!r}: {e}")
        return []
    finally:
        conn.close()


def start_background_indexer(delay_secs: float = 5.0) -> None:
    def _runner():
        time.sleep(delay_secs)
        try:
            refresh_index()
        except Exception as e:
            log.debug(f"[FileIndex] Background index skipped: {e}")

    threading.Thread(target=_runner, daemon=True, name="Local-FTS5-Index").start()
