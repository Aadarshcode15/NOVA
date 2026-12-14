# actions/weather_news.py
"""Weather (with city override + 6h location cache) and News fetcher."""
import re
import time
import requests

from config import user_config
from config.settings import MAX_NEWS, NEWS_API_KEY, WEATHER_API_KEY
from core.logger import log
from core.voice import speak

NEWS_CATEGORIES = {
    "technology":    "technology",
    "tech":          "technology",
    "sport":         "sports",
    "sports":        "sports",
    "cricket":       "sports",
    "football":      "sports",
    "business":      "business",
    "finance":       "business",
    "economy":       "business",
    "health":        "health",
    "medical":       "health",
    "science":       "science",
    "space":         "science",
    "entertainment": "entertainment",
    "movies":        "entertainment",
    "bollywood":     "entertainment",
    "general":       "general",
    "world":         "general",
    "top":           "general",
}

_geo_cache: dict = {"city": "", "expires_at": 0.0}
_GEO_TTL_SECS = 6 * 3600


def _resolve_city(command: str) -> str:
    m = re.search(r"\bweather\s+(?:in|for|at)\s+([a-zA-Z\s]+)", command, re.IGNORECASE)
    if m:
        explicit = m.group(1).strip(" .?!,")
        if explicit and explicit.lower() not in ("today", "now", "tomorrow"):
            return explicit

    configured = (user_config.get("general.city", "") or "").strip()
    if configured:
        return configured

    now = time.time()
    if _geo_cache["city"] and now < _geo_cache["expires_at"]:
        return _geo_cache["city"]

    loc = requests.get("http://ip-api.com/json/", timeout=4).json()
    city = loc.get("city", "Mumbai")
    _geo_cache["city"] = city
    _geo_cache["expires_at"] = now + _GEO_TTL_SECS
    return city


def handle_weather(command: str) -> bool:
    if "weather" not in command.lower():
        return False
    try:
        if not WEATHER_API_KEY:
            speak("Weather API key not set. Please add it to your .env file.")
            return True
        city = _resolve_city(command)
        resp = requests.get(
            "https://api.openweathermap.org/data/2.5/weather",
            params={"q": city, "appid": WEATHER_API_KEY, "units": "metric"},
            timeout=5,
        )
        resp.raise_for_status()
        data = resp.json()
        temp = round(data["main"]["temp"])
        feels = round(data["main"]["feels_like"])
        desc = data["weather"][0]["description"]
        hum = data["main"]["humidity"]
        resolved_name = data.get("name") or city
        speak(
            f"In {resolved_name}, it is {temp} degrees Celsius with {desc}. "
            f"Feels like {feels} degrees, humidity at {hum} percent."
        )
    except Exception as e:
        log.error(f"[Weather Error] {e}")
        speak("Sorry, I couldn't fetch the weather right now.")
    return True


def _fetch_news(category: str = "general") -> None:
    try:
        if not NEWS_API_KEY:
            speak("News API key not set. Please add it to your .env file.")
            return
        resp = requests.get(
            "https://gnews.io/api/v4/top-headlines",
            params={
                "category": category,
                "lang": "en",
                "country": "in",
                "max": MAX_NEWS,
                "apikey": NEWS_API_KEY,
            },
            timeout=6,
        )
        resp.raise_for_status()
        articles = resp.json().get("articles", [])
        if not articles:
            speak(f"No {category} news found right now.")
            return
        label = category.capitalize() if category != "general" else "top"
        headlines = ". ".join(f"Headline {i}. {a['title']}" for i, a in enumerate(articles, 1))
        speak(f"Here are {len(articles)} {label} headlines. {headlines}")
    except Exception as e:
        log.error(f"[News Error] {e}")
        speak("Couldn't fetch the news.")


def handle_news_command(command: str) -> bool:
    c = command.lower()
    triggers = ("news", "headlines", "headline")
    if not any(t in c for t in triggers):
        return False
    detected = "general"
    for keyword in sorted(NEWS_CATEGORIES.keys(), key=len, reverse=True):
        if keyword in c:
            detected = NEWS_CATEGORIES[keyword]
            break
    _fetch_news(detected)
    return True
