# actions/system_control.py
import os
import re
import time
import shutil
import subprocess
import datetime
import winreg
from pathlib import Path
import psutil
import pyautogui
import pyperclip
import screen_brightness_control as sbc
from core.voice import speak
from core.logger import log

_APP_CACHE: dict[str, str] = {}


def _resolve_windows_app(app_name: str) -> str | None:
    """Resolve installed Windows app via PATH, Registry App Paths, or Start Menu shortcuts."""
    key = app_name.lower().strip()
    if key in _APP_CACHE:
        return _APP_CACHE[key]

    # 1. Executable on PATH
    found = shutil.which(key) or shutil.which(f"{key}.exe")
    if found:
        _APP_CACHE[key] = found
        return found

    # 2. Windows Registry App Paths
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for exe_name in (f"{key}.exe", key):
            try:
                subkey = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
                with winreg.OpenKey(root, subkey) as reg:
                    val, _ = winreg.QueryValueEx(reg, "")
                    if val and os.path.exists(val.strip('"')):
                        _APP_CACHE[key] = val.strip('"')
                        return _APP_CACHE[key]
            except OSError:
                continue

    # 3. Start Menu .lnk shortcuts
    start_dirs = [
        Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for base in start_dirs:
        if not base.exists():
            continue
        for lnk in base.rglob("*.lnk"):
            if key in lnk.stem.lower():
                _APP_CACHE[key] = str(lnk)
                return _APP_CACHE[key]
    return None

# ── App registry ───────────────────────────────────────────
# exe       = direct executable (must be in PATH)
# start X   = Windows shell "start" command (works for Chrome etc.)
# ms-X:     = Windows URI scheme
# search    = Windows Start-menu search (most reliable fallback)

APPS = {
    # Always-available Windows built-ins
    "notepad":             "notepad.exe",
    "calculator":          "calc.exe",
    "paint":               "mspaint.exe",
    "task manager":        "taskmgr.exe",
    "file explorer":       "search",       # special handler below
    "camera":              "microsoft.windows.camera:",
    "settings":            "ms-settings:",

    # Office — not in PATH on most machines, use Start search
    "word":                "search",
    "microsoft word":      "search",
    "excel":               "search",
    "microsoft excel":     "search",
    "powerpoint":          "search",
    "microsoft powerpoint":"search",

    # Dev tools
    "vs code":             "code",
    "visual studio code":  "code",

    # Browsers
    "chrome":              "start chrome",   # Chrome registers itself with shell
    "brave":               "search",         # not reliably in PATH
    "edge":                "start msedge",

    # Communication / Media — use search (installation paths vary per user)
    "discord":             "search",
    "spotify":             "search",
    "whatsapp":            "search",
    "telegram":            "search",
    "zoom":                "search",
    "teams":               "search",
    "microsoft teams":     "search",
    "slack":               "search",
    "vlc":                 "search",
    "chatgpt":             "search",
    "chat gpt":            "search",

}


# ── Windows Start-menu search (universal opener) ───────────
def _open_via_windows_search(app_name: str) -> None:
    """
    Opens any app by name using the Windows Start menu.
    Works for any installed app regardless of PATH.
    """
    pyautogui.hotkey("win")
    time.sleep(0.8)
    pyautogui.write(app_name, interval=0.06)
    time.sleep(1.2)
    pyautogui.press("enter")
    time.sleep(0.4)


def _open_app(app_name: str, exe: str) -> None:
    try:
        if exe == "search":
            resolved = _resolve_windows_app(app_name)
            if resolved:
                os.startfile(resolved)
                log.info(f"[System] Direct launch {app_name} -> {resolved}")
            else:
                _open_via_windows_search(app_name)

        elif exe.startswith("start "):
            result = subprocess.run(exe, shell=True, capture_output=True, text=True)
            if result.returncode != 0:
                resolved = _resolve_windows_app(app_name)
                if resolved:
                    os.startfile(resolved)
                else:
                    log.warning(f"[System] 'start' failed for {app_name}, trying Windows search")
                    _open_via_windows_search(app_name)

        elif exe.endswith(":"):
            os.startfile(exe)

        else:
            try:
                subprocess.Popen(exe, shell=True)
            except Exception:
                resolved = _resolve_windows_app(app_name)
                if resolved:
                    os.startfile(resolved)
                else:
                    log.warning(f"[System] Direct exe failed for {app_name}, trying Windows search")
                    _open_via_windows_search(app_name)

    except Exception as e:
        log.error(f"[App Open Error] {app_name}: {e}")
        raise


# ── Volume helpers ─────────────────────────────────────────
def _extract_level(command: str) -> int | None:
    """
    Extract a 0-100 level from a command. Handles:
      - digits: "50", "set volume to 75"
      - percent sign: "70%"
      - spelled out: "fifty", "seventy five"  (common when STT writes words)
    Returns None if nothing found.
    """
    c = command.lower().replace("%", "")

    digit_match = re.search(r'\b(\d{1,3})\b', c)
    if digit_match:
        return max(0, min(100, int(digit_match.group(1))))

    try:
        from word2number import w2n
        words = c.split()
        for size in (3, 2, 1):
            for i in range(len(words) - size + 1):
                phrase = " ".join(words[i:i + size])
                try:
                    val = w2n.word_to_num(phrase)
                    return max(0, min(100, int(val)))
                except ValueError:
                    continue
    except ImportError:
        log.warning("[System] word2number not installed — spelled-out numbers won't parse")

    return None

def _set_volume_exact(level: int) -> None:
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass

    try:
        from pycaw.pycaw import AudioUtilities
        devices = AudioUtilities.GetSpeakers()
        if hasattr(devices, "EndpointVolume"):
            devices.EndpointVolume.SetMasterVolumeLevelScalar(level / 100.0, None)
        else:
            from ctypes import cast, POINTER
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import IAudioEndpointVolume
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
            volume.SetMasterVolumeLevelScalar(level / 100.0, None)
        log.info(f"[Volume] Set to {level}% via pycaw")
    except Exception as e:
        log.warning(f"[Volume] pycaw failed ({e}), using keypress fallback")
        pyautogui.press("volumedown", presses=50)
        time.sleep(0.3)
        if int(level / 2) > 0:
            pyautogui.press("volumeup", presses=int(level / 2))


# ── Main handler ───────────────────────────────────────────
def handle_system(command: str) -> bool:
    c = command.lower().strip()

    # ── Volume ──
    if "volume" in c or "mute" in c:
        if "unmute" in c:
            pyautogui.press("volumemute")
            speak("Unmuted.")
            return True
        if "mute" in c:
            pyautogui.press("volumemute")
            speak("Muted.")
            return True

        level = _extract_level(c)
        if level is not None:
            _set_volume_exact(level)
            speak(f"Volume set to {level}.")
            return True

        if any(k in c for k in ("up", "increase", "raise", "louder")):
            pyautogui.press("volumeup", presses=5)
            speak("Volume up.")
            return True
        if any(k in c for k in ("down", "decrease", "lower", "quieter")):
            pyautogui.press("volumedown", presses=5)
            speak("Volume down.")
            return True

        speak("Did you want me to turn the volume up, down, or set it to a specific level?")
        return True

    # ── Brightness ──
    if "brightness" in c:
        try:
            cur = sbc.get_brightness(display=0)
            cur = cur[0] if isinstance(cur, list) else cur   # handles version differences

            level = _extract_level(c)
            if level is not None:
                sbc.set_brightness(level, display=0)
                speak(f"Brightness set to {level}.")
                return True

            if any(k in c for k in ("up", "increase", "raise")):
                sbc.set_brightness(min(100, cur + 10), display=0)
                speak("Brightness increased.")
                return True
            if any(k in c for k in ("down", "decrease", "lower")):
                sbc.set_brightness(max(0, cur - 10), display=0)
                speak("Brightness decreased.")
                return True

            speak("Did you want me to turn the brightness up, down, or set it to a specific level?")
            return True
        except Exception as e:
            log.error(f"[Brightness Error] {e}")
            speak("Couldn't control brightness. Your display may not support software brightness control.")
        return True

    # ── Screenshot ──
    if "screenshot" in c or "capture screen" in c:
        try:
            from core.storage import get_windows_folder
            desktop = get_windows_folder("desktop")
            fname   = f"NOVA_Screenshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
            fpath   = desktop / fname
            pyautogui.screenshot(str(fpath))
            speak("Screenshot saved to your desktop.")
            log.info(f"[Screenshot] Saved: {fpath}")
        except Exception as e:
            log.error(f"[Screenshot Error] {e}")
            speak("Couldn't take the screenshot.")
        return True

    # ── Clipboard ──
    if "clipboard" in c:
        try:
            if any(k in c for k in ("read", "what", "paste", "show")):
                content = pyperclip.paste()
                if not content.strip():
                    speak("Your clipboard is empty.")
                else:
                    snippet = content[:200] + ("..." if len(content) > 200 else "")
                    speak(f"Clipboard contains: {snippet}")
            elif "clear" in c:
                pyperclip.copy("")
                speak("Clipboard cleared.")
        except Exception as e:
            log.error(f"[Clipboard Error] {e}")
            speak("Couldn't access clipboard.")
        return True

    # ── Battery ──
    if "battery" in c:
        try:
            bat = psutil.sensors_battery()
            if bat is None:
                speak("No battery detected on this device.")
                return True
            pct = int(bat.percent)
            if bat.power_plugged:
                status = "charging" if pct < 100 else "fully charged"
            elif bat.secsleft in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN):
                status = "on battery"
            else:
                h, m   = bat.secsleft // 3600, (bat.secsleft % 3600) // 60
                status = f"on battery, about {h} hours {m} minutes remaining"
            speak(f"Battery is at {pct} percent, {status}.")
        except Exception as e:
            log.error(f"[Battery Error] {e}")
            speak("Couldn't read battery status.")
        return True

    # ── Open known app (APPS registry) ──
    # Require explicit app-launch intent (or standalone app name) so phrases
    # like "build calculator in python" don't launch calc.exe.
    has_launch_verb = bool(re.match(r"^(?:open|launch|start|run|hope\s+and)\b", c))
    is_exact_app = c.strip(".,!?") in APPS
    if has_launch_verb or is_exact_app:
        for app_name, exe in APPS.items():
            if re.search(r"\b" + re.escape(app_name) + r"\b", c):
                speak(f"Opening {app_name}.")
                try:
                    _open_app(app_name, exe)
                except Exception as e:
                    speak(f"Couldn't open {app_name}.")
                    log.error(f"[App Error] {app_name}: {e}")
                return True

    # ── Open known website ──
    import webbrowser
    SITES = {
        "google":    "https://google.com",
        "youtube":   "https://youtube.com",
        "github":    "https://github.com",
        "facebook":  "https://facebook.com",
        "instagram": "https://instagram.com",
        "twitter":   "https://twitter.com",
        "linkedin":  "https://linkedin.com",
        "reddit":    "https://reddit.com",
        "netflix":   "https://netflix.com",
        "gmail":     "https://mail.google.com",
    }
    for site, url in SITES.items():
        if f"open {site}" in c:
            speak(f"Opening {site}.")
            webbrowser.open(url)
            return True

    # ── Open ANY app via direct resolution / Windows search ──
    open_match = re.match(r"^(?:open|launch|start)\s+(.+)$", c)
    if open_match:
        app_query = open_match.group(1).strip()
        skip_words = ("file", "folder", "document", "my ", "the ")
        is_web_target = bool(re.search(r"\b(website|site|webpage)\b|\.(com|org|net|in|io|ai|dev)\b", app_query))
        if not is_web_target and not any(app_query.startswith(w) for w in skip_words):
            speak(f"Opening {app_query}.")
            try:
                resolved = _resolve_windows_app(app_query)
                if resolved:
                    os.startfile(resolved)
                    log.info(f"[System] Direct launch: {app_query} -> {resolved}")
                else:
                    _open_via_windows_search(app_query)
                    log.info(f"[System] Opened via Windows search: {app_query}")
            except Exception as e:
                speak(f"Couldn't find {app_query}.")
                log.error(f"[System] App open failed for '{app_query}': {e}")
            return True

    return False