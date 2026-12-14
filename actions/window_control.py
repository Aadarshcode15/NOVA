# actions/window_control.py
"""
Hands-free Windows OS, Window, Per-App Audio, Browser Navigation & Power Control.
Uses win32gui/win32api/pycaw/pyautogui without external dependencies.
"""
import ctypes
import re
import subprocess
import time

import psutil
import pyautogui
import win32api
import win32con
import win32gui
import win32process

from core.confirm import request_confirmation
from core.earcons import play_earcon
from core.logger import log
from core.voice import speak

_APP_ALIASES = {
    "vs code": "code",
    "visual studio code": "code",
    "google chrome": "chrome",
    "microsoft edge": "msedge",
    "edge": "msedge",
    "file explorer": "explorer",
    "explorer": "explorer",
    "terminal": "windowsterminal",
    "cmd": "cmd",
    "powershell": "powershell",
    "chat gpt": "chatgpt",
    "chatgpt": "chatgpt",
}

_EXCLUDED_SWITCH = ("nova", "sora", "gemini", "groq", "ollama", "hindi", "marathi", "english")

_PROTECTED_PROCESSES = frozenset({
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "services.exe",
    "lsass.exe", "winlogon.exe", "dwm.exe", "explorer.exe", "svchost.exe",
})

_VK_MEDIA_NEXT = 0xB0
_VK_MEDIA_PREV = 0xB1
_VK_MEDIA_STOP = 0xB2
_VK_MEDIA_PLAY_PAUSE = 0xB3


def _send_vk(vk_code: int) -> None:
    win32api.keybd_event(vk_code, 0, 0, 0)
    time.sleep(0.02)
    win32api.keybd_event(vk_code, 0, win32con.KEYEVENTF_KEYUP, 0)


def get_foreground_info() -> tuple[int, str]:
    try:
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd) or ""
        return hwnd, title
    except Exception:
        return 0, ""


def list_windows() -> list[dict]:
    """Return visible top-level windows [{'hwnd', 'title', 'proc'}]."""
    results: list[dict] = []

    def _cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            if not title or title == "N.O.V.A":
                return
            if win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW:
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            proc_name = ""
            try:
                proc_name = psutil.Process(pid).name().lower()
            except Exception:
                pass
            results.append({"hwnd": hwnd, "title": title, "proc": proc_name})
        except Exception:
            pass

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception as e:
        log.debug(f"[Window] EnumWindows failed: {e}")
    return results


def find_window(query: str) -> dict | None:
    q = query.lower().strip()
    if not q:
        return None
    alias = _APP_ALIASES.get(q, q)
    q_compact = re.sub(r"[\s.\-_]+", "", q)
    alias_compact = re.sub(r"[\s.\-_]+", "", alias)
    windows = list_windows()
    # Exact / prefix process name match first
    for w in windows:
        stem = w["proc"].removesuffix(".exe")
        if stem == alias or stem == q:
            return w
    for w in windows:
        if alias in w["proc"] or q in w["proc"]:
            return w
    for w in windows:
        title_low = w["title"].lower()
        if q in title_low or alias in title_low:
            return w
    for w in windows:
        proc_compact = re.sub(r"[\s.\-_]+", "", w["proc"].removesuffix(".exe"))
        title_compact = re.sub(r"[\s.\-_]+", "", w["title"].lower())
        if (q_compact and (q_compact in proc_compact or q_compact in title_compact)) or (
            alias_compact and (alias_compact in proc_compact or alias_compact in title_compact)
        ):
            return w
    return None


def focus_hwnd(hwnd: int) -> bool:
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        fg = win32gui.GetForegroundWindow()
        cur_tid = win32api.GetCurrentThreadId()
        fg_tid, _ = win32process.GetWindowThreadProcessId(fg) if fg else (0, 0)
        attached = False
        if fg_tid and fg_tid != cur_tid:
            try:
                ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, True)
                attached = True
            except Exception:
                pass
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        finally:
            if attached:
                try:
                    ctypes.windll.user32.AttachThreadInput(fg_tid, cur_tid, False)
                except Exception:
                    pass
        return True
    except Exception as e:
        log.debug(f"[Window] Focus failed: {e}")
        return False


def focus_window_by_name(query: str) -> tuple[bool, str]:
    win = find_window(query)
    if not win:
        return False, ""
    ok = focus_hwnd(win["hwnd"])
    return ok, win["title"]


def _snap_hwnd(hwnd: int, mode: str) -> bool:
    try:
        if mode == "minimize":
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            return True
        if mode == "maximize":
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
            return True
        if mode == "restore":
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            return True
        if mode in ("left", "right"):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            mon = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
            work = win32api.GetMonitorInfo(mon)["Work"]
            wx, wy, wr, wb = work
            ww = (wr - wx) // 2
            wh = wb - wy
            x = wx if mode == "left" else wx + ww
            win32gui.MoveWindow(hwnd, x, wy, ww, wh, True)
            return True
    except Exception as e:
        log.debug(f"[Window] Snap '{mode}' failed: {e}")
    return False


# ── Per-App Audio Control (pycaw sessions) ─────────────────

def _control_app_audio(app_hint: str, mode: str, level: int | None = None) -> tuple[bool, str]:
    target = _APP_ALIASES.get(app_hint.lower().strip(), app_hint.lower().strip())
    if not target:
        return False, "Which app's audio should I adjust?"
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    try:
        from pycaw.pycaw import AudioUtilities
        sessions = AudioUtilities.GetAllSessions()
        matched = 0
        for s in sessions:
            proc = getattr(s, "Process", None)
            if not proc:
                continue
            pname = proc.name().lower()
            if target in pname or pname.removesuffix(".exe") == target:
                vol = getattr(s, "SimpleAudioVolume", None)
                if not vol:
                    continue
                if mode == "mute":
                    vol.SetMute(1, None)
                elif mode == "unmute":
                    vol.SetMute(0, None)
                elif mode == "set" and level is not None:
                    vol.SetMasterVolume(max(0.0, min(1.0, level / 100.0)), None)
                elif mode == "lower":
                    cur = vol.GetMasterVolume()
                    vol.SetMasterVolume(max(0.0, cur - 0.2), None)
                elif mode == "raise":
                    cur = vol.GetMasterVolume()
                    vol.SetMasterVolume(min(1.0, cur + 0.2), None)
                matched += 1
        if matched:
            if mode == "mute":
                return True, f"Muted {app_hint}."
            if mode == "unmute":
                return True, f"Unmuted {app_hint}."
            if mode == "set" and level is not None:
                return True, f"Set {app_hint} volume to {level} percent."
            return True, f"Adjusted {app_hint} volume."
        return False, f"No active audio stream found for {app_hint}."
    except Exception as e:
        log.warning(f"[AppAudio] Error: {e}")
        return False, f"Couldn't adjust {app_hint} audio right now."


# ── Universal Media Controls ───────────────────────────────

def trigger_media_action(kind: str) -> bool:
    if kind == "play_pause":
        _send_vk(_VK_MEDIA_PLAY_PAUSE)
        return True
    if kind == "next":
        _send_vk(_VK_MEDIA_NEXT)
        return True
    if kind == "previous":
        _send_vk(_VK_MEDIA_PREV)
        return True
    if kind == "stop":
        _send_vk(_VK_MEDIA_STOP)
        return True
    return False


# ── Triggers & Router Entry ────────────────────────────────

TRIGGERS = (
    "focus ", "switch to ", "bring up ", "minimize ", "minimise ", "maximize ", "maximise ",
    "snap ", "close this window", "close window", "minimize everything", "show desktop",
    "next window", "next desktop", "previous desktop", "next virtual desktop", "previous virtual desktop",
    "new tab", "close tab", "reopen tab", "next tab", "previous tab", "refresh page",
    "reload page", "go back", "go forward", "scroll down", "scroll up", "scroll to top",
    "scroll to bottom", "page down", "page up", "zoom in", "zoom out",
    "pause media", "resume media", "play pause", "next track", "previous track",
    "lock my pc", "lock pc", "lock screen", "lock computer",
    "sleep my pc", "sleep pc", "put pc to sleep", "shut down my pc", "shutdown my pc",
    "shutdown pc", "shut down pc", "restart my pc", "restart pc", "reboot pc",
    "cancel shutdown", "empty recycle bin", "kill ", "terminate ", "end task ", "force close ",
)


def handle_window_control(command: str) -> bool:
    c = re.sub(r"\s+", " ", command.lower().strip()).rstrip(".,!? ")

    # Never steal persona / engine / language switch commands
    if any(f"switch to {x}" in c for x in _EXCLUDED_SWITCH):
        return False

    # ── 1. Per-app audio ("mute chrome", "set spotify volume to 40") ──
    m_app_mute = re.match(r"^(mute|unmute)\s+(?!mic|microphone|system\b)(.+)$", c)
    if m_app_mute:
        action = m_app_mute.group(1)
        app_hint = m_app_mute.group(2).strip()
        if app_hint not in ("me", "sound", "audio", "volume"):
            ok, msg = _control_app_audio(app_hint, action)
            speak(msg)
            return True

    m_app_vol = re.match(r"^set\s+(.+?)\s+volume\s+to\s+(\d{1,3})\s*(?:%|percent)?$", c)
    if m_app_vol:
        app_hint = m_app_vol.group(1).strip()
        if app_hint not in ("the", "system", "my"):
            lvl = max(0, min(100, int(m_app_vol.group(2))))
            _, msg = _control_app_audio(app_hint, "set", lvl)
            speak(msg)
            return True

    m_app_rel = re.match(r"^(lower|decrease|raise|increase)\s+(.+?)\s+volume$", c)
    if m_app_rel:
        verb, app_hint = m_app_rel.group(1), m_app_rel.group(2).strip()
        if app_hint not in ("the", "system", "my"):
            mode = "lower" if verb in ("lower", "decrease") else "raise"
            _, msg = _control_app_audio(app_hint, mode)
            speak(msg)
            return True

    # ── 2. Universal Media Keys ──
    if c in ("pause media", "resume media", "play pause"):
        trigger_media_action("play_pause")
        play_earcon("ok")
        return True
    if c == "next track":
        trigger_media_action("next")
        play_earcon("ok")
        return True
    if c == "previous track":
        trigger_media_action("previous")
        play_earcon("ok")
        return True

    # ── 3. OS Power & Destructive Actions (Dual Confirm) ──
    if c in ("lock my pc", "lock pc", "lock screen", "lock computer"):
        speak("Locking your PC.")
        ctypes.windll.user32.LockWorkStation()
        return True

    if c == "cancel shutdown":
        subprocess.run(["shutdown", "/a"], capture_output=True)
        speak("Scheduled shutdown cancelled.")
        return True

    if any(k in c for k in ("shut down my pc", "shutdown my pc", "shutdown pc", "shut down pc")):
        ok = request_confirmation(
            "Shut Down PC",
            "Shut down Windows in 10 seconds?",
            "Shut down your PC? Say yes to confirm or cancel.",
        )
        if ok:
            speak("Shutting down your PC in 10 seconds.")
            subprocess.run(["shutdown", "/s", "/t", "10"], capture_output=True)
        else:
            speak("Shutdown cancelled.")
        return True

    if any(k in c for k in ("restart my pc", "restart pc", "reboot pc", "reboot my pc")):
        ok = request_confirmation(
            "Restart PC",
            "Restart Windows in 10 seconds?",
            "Restart your PC? Say yes to confirm or cancel.",
        )
        if ok:
            speak("Restarting your PC in 10 seconds.")
            subprocess.run(["shutdown", "/r", "/t", "10"], capture_output=True)
        else:
            speak("Restart cancelled.")
        return True

    if any(k in c for k in ("sleep my pc", "sleep pc", "put pc to sleep")):
        ok = request_confirmation(
            "Sleep PC",
            "Put Windows to sleep now?",
            "Put your PC to sleep? Say yes to confirm or cancel.",
        )
        if ok:
            speak("Putting PC to sleep.")
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        else:
            speak("Sleep cancelled.")
        return True

    if "empty recycle bin" in c:
        ok = request_confirmation(
            "Empty Recycle Bin",
            "Permanently delete all files in the Recycle Bin?",
            "Empty your Recycle Bin permanently? Say yes or cancel.",
        )
        if ok:
            try:
                ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7)
                speak("Recycle Bin emptied.")
            except Exception as e:
                log.error(f"[RecycleBin] Error: {e}")
                speak("Couldn't empty the Recycle Bin.")
        else:
            speak("Recycle Bin kept untouched.")
        return True

    # ── 4. Virtual Desktops & Desktop / Tab / Scroll Navigation ──
    if c in ("minimize everything", "minimise everything", "show desktop"):
        pyautogui.hotkey("win", "d")
        play_earcon("ok")
        return True
    if c == "next window":
        pyautogui.hotkey("alt", "tab")
        play_earcon("ok")
        return True
    if c in ("next desktop", "next virtual desktop"):
        pyautogui.hotkey("win", "ctrl", "right")
        play_earcon("ok")
        return True
    if c in ("previous desktop", "previous virtual desktop"):
        pyautogui.hotkey("win", "ctrl", "left")
        play_earcon("ok")
        return True

    nav_hotkeys = {
        "new tab":          ("ctrl", "t"),
        "close tab":        ("ctrl", "w"),
        "reopen tab":       ("ctrl", "shift", "t"),
        "next tab":         ("ctrl", "tab"),
        "previous tab":     ("ctrl", "shift", "tab"),
        "refresh page":     ("ctrl", "r"),
        "reload page":      ("ctrl", "r"),
        "go back":          ("alt", "left"),
        "go forward":       ("alt", "right"),
        "zoom in":          ("ctrl", "+"),
        "zoom out":         ("ctrl", "-"),
    }
    if c in nav_hotkeys:
        pyautogui.hotkey(*nav_hotkeys[c])
        play_earcon("ok")
        return True

    if c in ("scroll down", "page down"):
        pyautogui.scroll(-600)
        return True
    if c in ("scroll up", "page up"):
        pyautogui.scroll(600)
        return True
    if c == "scroll to top":
        pyautogui.press("home")
        return True
    if c == "scroll to bottom":
        pyautogui.press("end")
        return True

    # ── 5. Window Focus / Snap / Minimize / Maximize / Close ──
    if c in ("close this window", "close window"):
        hwnd, title = get_foreground_info()
        if hwnd and title != "N.O.V.A":
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            speak(f"Closed {title[:30]}.")
        return True

    m_kill = re.match(r"^(?:kill|terminate|end task|force close)\s+(?:process\s+)?(.+)$", c)
    if m_kill:
        hint = m_kill.group(1).strip()
        target = _APP_ALIASES.get(hint, hint).lower().removesuffix(".exe")
        if not target or f"{target}.exe" in _PROTECTED_PROCESSES or target in _PROTECTED_PROCESSES:
            speak(f"I won't terminate system process {hint}.")
            return True
        matches = []
        current_pid = ctypes.windll.kernel32.GetCurrentProcessId() if hasattr(ctypes, "windll") else -1
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pid = proc.info["pid"]
                pname = (proc.info["name"] or "").lower()
                if pid == current_pid or pname in _PROTECTED_PROCESSES:
                    continue
                base = pname.removesuffix(".exe")
                if base == target or target in base:
                    matches.append((proc, proc.info["name"] or pname))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        if not matches:
            speak(f"No running process found for {hint}.")
            return True
        sample_name = matches[0][1]
        ok = request_confirmation(
            "Kill Process",
            f"Force terminate {len(matches)} '{sample_name}' process(es)? Unsaved work may be lost.",
            f"Force close {hint}? Say yes to confirm or cancel.",
        )
        if ok:
            killed = 0
            for proc, _ in matches:
                try:
                    proc.terminate()
                    killed += 1
                except Exception:
                    pass
            speak(f"Terminated {killed} {sample_name} process{'es' if killed != 1 else ''}.")
        else:
            speak("Kill cancelled.")
        return True

    m_close_app = re.match(r"^close\s+(.+)$", c)
    if m_close_app:
        target = m_close_app.group(1).strip()
        if target not in ("the browser", "browser", "tab", "nova", "sora", "window", "this window"):
            win = find_window(target)
            if win:
                win32gui.PostMessage(win["hwnd"], win32con.WM_CLOSE, 0, 0)
                speak(f"Closed {target}.")
                return True

    m_focus = re.match(r"^(?:focus|switch to|bring up)\s+(.+)$", c)
    if m_focus:
        target = m_focus.group(1).strip()
        ok, title = focus_window_by_name(target)
        if ok:
            speak(f"Focused {target}.")
        else:
            speak(f"I couldn't find an open window for {target}.")
        return True

    m_snap = re.match(r"^snap(?:\s+(.+?))?\s+(left|right)$", c)
    if m_snap:
        target, side = (m_snap.group(1) or "").strip(), m_snap.group(2)
        if target and target not in ("window", "this window", "it"):
            win = find_window(target)
            hwnd = win["hwnd"] if win else 0
            if hwnd:
                focus_hwnd(hwnd)
        else:
            hwnd, _ = get_foreground_info()
        if hwnd and _snap_hwnd(hwnd, side):
            speak(f"Snapped {side}.")
        else:
            speak("Couldn't snap that window.")
        return True

    m_win_op = re.match(r"^(minimize|minimise|maximize|maximise)\s+(.+)$", c)
    if m_win_op:
        op = "minimize" if m_win_op.group(1).startswith("minim") else "maximize"
        target = m_win_op.group(2).strip()
        if target in ("window", "this window", "it"):
            hwnd, _ = get_foreground_info()
        else:
            win = find_window(target)
            hwnd = win["hwnd"] if win else 0
        if hwnd and _snap_hwnd(hwnd, op):
            play_earcon("ok")
        else:
            speak(f"Couldn't find window for {target}.")
        return True

    return False
