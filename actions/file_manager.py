# actions/file_manager.py — file operations with dual-confirmed Recycle Bin deletion
import ctypes
from ctypes import wintypes
import os
import re
import shutil
from pathlib import Path
from core.confirm import request_confirmation
from core.voice import speak
from core.engine import query
from core.logger import log

TRIGGERS = (
    "file", "folder", "directory", "create file", "move file",
    "copy file", "rename file", "read file", "list files",
    "find file", "find my", "where is my", "search file", "search files",
    "locate file", "open file", "delete file", "remove file",
    "make folder", "create folder",
)


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_uint16),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def _send_to_recycle_bin(fpath: Path) -> bool:
    """Move a file safely to Windows Recycle Bin instead of permanent deletion."""
    FO_DELETE = 3
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMATION = 0x0010
    FOF_NOERRORUI = 0x0400
    FOF_SILENT = 0x0004
    op = _SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = str(fpath.resolve()) + "\0\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return res == 0 and not op.fAnyOperationsAborted


def _resolve_existing_file(raw_target: str) -> Path | None:
    cleaned = raw_target.strip().strip("\"'.,!? ")
    if not cleaned:
        return None
    for prefix in ("called ", "named "):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix):].strip()

    # Check explicit location suffixes like "notes.txt on desktop" / "in downloads"
    m_loc = re.match(r"^(.+?)\s+(?:on|in|from)\s+(?:my\s+|the\s+)?(desktop|downloads|documents|pictures|music|videos)$", cleaned, re.IGNORECASE)
    if m_loc:
        fname, loc = m_loc.group(1).strip(), m_loc.group(2).lower()
        cand = _resolve(loc) / fname
        return cand if cand.is_file() else None

    p = Path(cleaned)
    if p.is_absolute() and p.is_file():
        return p

    for folder_name in ("desktop", "downloads", "documents"):
        cand = _resolve(folder_name) / cleaned
        if cand.is_file():
            return cand
    return None

def _shell_folder(name: str) -> Path:
    from core.storage import get_windows_folder
    return get_windows_folder(name)


def _resolve(path_str: str) -> Path:
    p = path_str.strip().lower()
    replacements = {
        "desktop":   str(_shell_folder("desktop")),
        "downloads": os.path.join(os.path.expanduser("~"), "Downloads"),
        "documents": str(_shell_folder("documents")),
        "pictures":  os.path.join(os.path.expanduser("~"), "Pictures"),
        "music":     os.path.join(os.path.expanduser("~"), "Music"),
        "videos":    os.path.join(os.path.expanduser("~"), "Videos"),
    }
    for key, real in replacements.items():
        if key in p:
            p = p.replace(key, real)
    return Path(p)

def handle_files(command: str) -> bool:
    c = command.lower().strip()
    if not any(t in c for t in TRIGGERS):
        return False

    # ── Dual-confirmed Recycle Bin deletion ──
    m_del = re.match(r"^(?:delete|remove)\s+(?:the\s+)?file\s+(.+)$", command.strip(), re.IGNORECASE)
    if m_del:
        target_str = m_del.group(1).strip()
        fpath = _resolve_existing_file(target_str)
        if not fpath:
            speak(f"I couldn't find the file {target_str} in Desktop, Downloads, or Documents.")
            return True
        ok = request_confirmation(
            "Delete File",
            f"Move to Recycle Bin:\n{fpath}",
            f"Move file {fpath.name} to the Recycle Bin? Say yes to confirm or cancel.",
        )
        if not ok:
            speak("File deletion cancelled.")
            return True
        try:
            if _send_to_recycle_bin(fpath):
                speak(f"Moved {fpath.name} to the Recycle Bin.")
                log.info(f"[Files] Recycled: {fpath}")
            else:
                speak(f"Couldn't move {fpath.name} to the Recycle Bin.")
        except Exception as e:
            log.error(f"[Delete File Error] {e}")
            speak(f"Couldn't delete {fpath.name}.")
        return True

    # ── List files ──
    if any(k in c for k in ("list files", "list folder", "what's in", "show files", "show folder")):
        for loc in ("desktop", "downloads", "documents", "pictures", "music", "videos"):
            if loc in c:
                folder = _resolve(loc)
                try:
                    files = list(folder.iterdir())
                    if not files:
                        speak(f"The {loc} folder is empty.")
                        return True
                    names = [f.name for f in files[:10]]
                    speak(f"The {loc} folder has {len(files)} items. First ones: {', '.join(names)}.")
                except Exception as e:
                    speak(f"Couldn't read the {loc} folder.")
                    log.error(f"[Files Error] {e}")
                return True
        speak("Which folder? Try desktop, downloads, or documents.")
        return True

    # ── Find file (FTS5 instant index -> os.walk fallback) ──
    if any(k in c for k in ("find file", "find my", "find ", "search file", "search files", "locate file", "where is")):
        query_str = c
        for filler in sorted([
            "find the file", "find file", "find my", "where is the file",
            "where is my", "where is", "search files for", "search file for",
            "search files", "search file", "locate file", "locate my", "locate", "find",
        ], key=len, reverse=True):
            query_str = re.sub(rf"\b{re.escape(filler)}\b", "", query_str)
        query_str = re.sub(r"\s+", " ", query_str).strip(" .,!?")
        if not query_str:
            speak("What file are you looking for?")
            return True
        try:
            from core.file_index import search_index
            fts_hits = search_index(query_str, limit=5)
            if fts_hits:
                found_paths = [h["path"] for h in fts_hits]
                names = ", ".join(Path(p).name for p in found_paths[:3])
                speak(f"Found {len(found_paths)} instant match{'es' if len(found_paths) > 1 else ''}: {names}.")
                log.info(f"[FileIndex] Instant hit for {query_str!r} -> {found_paths[0]}")
                return True
        except Exception as e:
            log.debug(f"[Files] FTS5 fallback: {e}")

        speak(f"Searching for {query_str}.")
        try:
            home  = Path.home()
            found = []
            for root, dirs, files in os.walk(home):
                dirs[:] = [d for d in dirs if not d.startswith(".")
                           and d not in ("AppData", "__pycache__", "node_modules")]
                for f in files:
                    if query_str.lower() in f.lower():
                        found.append(os.path.join(root, f))
                if len(found) >= 5:
                    break
            if found:
                speak(f"Found {len(found)} match{'es' if len(found) > 1 else ''}.")
                for f in found[:3]:
                    speak(f)
            else:
                speak(f"Couldn't find any file named {query_str}.")
        except Exception as e:
            log.error(f"[Find File Error] {e}")
            speak("File search failed.")
        return True

    # ── Create file ──
    if any(k in c for k in ("create file", "make file", "new file")):
        fname = c
        for filler in sorted(["create a file called", "create file called",
                               "make a file called", "new file called",
                               "create file", "make file", "new file"], key=len, reverse=True):
            fname = fname.replace(filler, "")
        fname = fname.strip().strip(".,!?")
        if not fname:
            speak("What should I name the file?")
            return True
        desktop = _shell_folder("desktop")
        fpath   = desktop / fname
        try:
            fpath.touch()
            speak(f"Created {fname} on your desktop.")
        except Exception as e:
            log.error(f"[Create File Error] {e}")
            speak(f"Couldn't create {fname}.")
        return True

    # ── Create folder ──
    if any(k in c for k in ("create folder", "make folder", "new folder")):
        fname = c
        for filler in sorted(["create a folder called", "create folder called",
                               "make a folder called", "new folder called",
                               "create folder", "make folder", "new folder"], key=len, reverse=True):
            fname = fname.replace(filler, "")
        fname = fname.strip().strip(".,!?")
        if not fname:
            speak("What should I name the folder?")
            return True
        desktop = _shell_folder("desktop")
        fpath   = desktop / fname
        try:
            fpath.mkdir(parents=True, exist_ok=True)
            speak(f"Created folder {fname} on your desktop.")
        except Exception as e:
            log.error(f"[Create Folder Error] {e}")
            speak(f"Couldn't create folder {fname}.")
        return True

    # ── Read file ──
    if any(k in c for k in ("read file", "open file", "read the file")):
        fname = c
        for filler in sorted(["read the contents of", "read the file called",
                               "open the file called", "read file called",
                               "read the file", "read file", "open file"], key=len, reverse=True):
            fname = fname.replace(filler, "")
        fname = fname.strip().strip(".,!?")
        if not fname:
            speak("Which file would you like me to read?")
            return True
        try:
            desktop = _shell_folder("desktop")
            fpath   = desktop / fname
            if not fpath.exists():
                fpath = _shell_folder("documents") / fname
            if fpath.exists():
                content = fpath.read_text(encoding="utf-8", errors="ignore")
                if len(content) > 500:
                    speak(f"The file is long. Here are the first few lines.")
                    speak(content[:500])
                else:
                    speak(content)
            else:
                speak(f"Couldn't find {fname}.")
        except Exception as e:
            log.error(f"[Read File Error] {e}")
            speak(f"Couldn't read {fname}.")
        return True

    return False
