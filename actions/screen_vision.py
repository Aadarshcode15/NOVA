# actions/screen_vision.py
"""Active-Window Smart Vision, Error Explainer, Reading Summarizer, and Screen OCR -> Clipboard."""
import io
import re
import pyautogui
import pyperclip

from core.earcons import play_earcon
from core.engine import prepare_image_for_vision, query_vision_groq
from core.logger import log
from core.voice import speak

TRIGGERS = (
    "what's on my screen", "describe my screen", "what do you see",
    "look at my screen", "read my screen", "analyse my screen",
    "analyze my screen", "what is on screen", "screen description",
    "what's on screen", "describe this window", "explain this error",
    "explain the error", "what's wrong here", "fix this error",
    "summarize what i'm reading", "summarise what i'm reading",
    "summarize this window", "summarise this window", "summarize my screen",
    "copy text from my screen", "copy text from screen", "grab text from screen",
    "ocr screen", "extract text from screen",
)


def capture_active_window() -> tuple[bytes, str]:
    """
    Capture ONLY the active foreground window for sharper OCR/readability and smaller payloads.
    Falls back cleanly to full-screen capture if no valid non-NOVA window rect exists.
    Returns (png_bytes, window_title).
    """
    win_title = ""
    bbox = None
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if hwnd:
            title = (win32gui.GetWindowText(hwnd) or "").strip()
            rect = win32gui.GetWindowRect(hwnd)
            # Only crop when foreground window isn't N.O.V.A itself and has sensible dimensions
            if rect and len(rect) == 4 and title and "N.O.V.A" not in title:
                l, t, r, b = rect
                sw, sh = pyautogui.size()
                l = max(0, l)
                t = max(0, t)
                r = min(sw, r)
                b = min(sh, b)
                if (r - l) >= 180 and (b - t) >= 120:
                    bbox = (l, t, r - l, b - t)
                    win_title = title
    except Exception as e:
        log.debug(f"[Vision] Active window lookup skipped: {e}")

    img = pyautogui.screenshot(region=bbox) if bbox else pyautogui.screenshot()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), win_title


def _detect_vision_mode(command: str) -> str:
    c = command.lower()
    if any(k in c for k in ("copy text", "grab text", "extract text", "ocr")):
        return "ocr"
    if any(k in c for k in ("error", "wrong", "exception", "traceback", "bug", "crash")):
        return "error"
    if any(k in c for k in ("summarize", "summarise", "summary", "reading")):
        return "summarize"
    return "describe"


def handle_vision(command: str) -> bool:
    c = command.lower()
    if not any(t in c for t in TRIGGERS) and not re.search(
        r"\b(explain|fix)\s+(?:this|the)\s+error\b", c
    ):
        return False

    mode = _detect_vision_mode(c)
    if mode == "ocr":
        speak("Reading text from your active window.")
    elif mode == "error":
        speak("Checking the error on your screen.")
    elif mode == "summarize":
        speak("Summarizing what you are viewing.")
    else:
        speak("Let me take a look.")

    try:
        raw_png, win_title = capture_active_window()
        img_b64, _ = prepare_image_for_vision(raw_png)
        ctx_line = f"Active window title: '{win_title}'. " if win_title else ""

        if mode == "ocr":
            prompt = (
                f"{ctx_line}Transcribe ALL clearly visible readable text from this window verbatim. "
                "Preserve paragraph breaks. Return ONLY the extracted text, no commentary or markdown fences."
            )
            extracted = (query_vision_groq(img_b64, prompt) or "").strip()
            if not extracted or extracted == "Vision analysis failed.":
                speak("I couldn't extract readable text from that window.")
                return True
            pyperclip.copy(extracted)
            play_earcon("ok")
            lines = [ln for ln in extracted.splitlines() if ln.strip()]
            speak(f"Copied {len(extracted)} characters across {len(lines)} lines to your clipboard.")
            return True

        if mode == "error":
            prompt = (
                f"{ctx_line}You are NOVA, a developer assistant. Identify the exact error, stack trace, "
                "or warning shown in this window and explain the root cause plus the fix in 2 to 3 crisp spoken sentences. "
                "No markdown, no bullet points."
            )
        elif mode == "summarize":
            prompt = (
                f"{ctx_line}You are NOVA, a voice assistant. Summarize the key takeaways of the article, document, "
                "or content visible in this window in 2 to 3 clear spoken sentences. No markdown, no bullet points."
            )
        else:
            prompt = (
                f"{ctx_line}You are NOVA, a voice assistant. Describe what is shown in this window "
                "in 2 to 3 short spoken sentences. Be concise — no markdown or bullet points."
            )

        description = query_vision_groq(img_b64, prompt)
        speak(description)
    except Exception as e:
        log.error(f"[Vision Error] {e}")
        speak("Sorry, I couldn't analyse the screen right now.")
    return True
