# actions/screen_vision.py
"""In-memory screenshot capture + compressed vision analysis."""
import io
import pyautogui
from core.engine import prepare_image_for_vision, query_vision_groq
from core.logger import log
from core.voice import speak

TRIGGERS = (
    "what's on my screen", "describe my screen", "what do you see",
    "look at my screen", "read my screen", "analyse my screen",
    "analyze my screen", "what is on screen", "screen description",
    "what's on screen",
)


def handle_vision(command: str) -> bool:
    c = command.lower()
    if not any(t in c for t in TRIGGERS):
        return False

    speak("Let me take a look.")
    try:
        screenshot = pyautogui.screenshot()
        buf = io.BytesIO()
        screenshot.save(buf, format="PNG")
        img_b64, _ = prepare_image_for_vision(buf.getvalue())

        prompt = (
            "You are NOVA, a voice assistant. "
            "Describe what is on this screen in 2 to 3 short spoken sentences. "
            "Be concise — this will be spoken aloud. "
            "No markdown, no bullet points."
        )
        description = query_vision_groq(img_b64, prompt)
        speak(description)
    except Exception as e:
        log.error(f"[Vision Error] {e}")
        speak("Sorry, I couldn't analyse the screen right now.")
    return True
