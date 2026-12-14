# core/storage.py
"""Shared atomic JSON persistence and WAL-configured SQLite helpers."""
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text to a sibling temporary file and atomically replace target."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.stem}_",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "w", encoding=encoding) as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any, indent: int = 2) -> None:
    """Serialize data as UTF-8 JSON and write atomically."""
    payload = json.dumps(data, indent=indent, ensure_ascii=False)
    atomic_write_text(path, payload, encoding="utf-8")


def read_json(path: Path, default: Any = None) -> Any:
    """Read JSON from path, returning default if missing or malformed."""
    path = Path(path)
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def get_sqlite_conn(db_path: Path) -> sqlite3.Connection:
    """Open SQLite connection configured for concurrent reads/writes (WAL + busy timeout)."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def get_windows_folder(name: str = "Desktop") -> Path:
    """
    Resolve actual Windows Shell Folder path (e.g. Desktop, Personal/Documents),
    correctly handling OneDrive folder redirection.
    """
    reg_key_map = {
        "desktop": "Desktop",
        "documents": "Personal",
        "personal": "Personal",
        "pictures": "My Pictures",
        "music": "My Music",
        "videos": "My Video",
    }
    reg_name = reg_key_map.get(name.lower(), name)
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
        ) as key:
            val = Path(winreg.QueryValueEx(key, reg_name)[0])
            if val.exists():
                return val
    except Exception:
        pass
    fallback_name = "Documents" if name.lower() == "personal" else name.capitalize()
    p = Path.home() / fallback_name
    p.mkdir(parents=True, exist_ok=True)
    return p

