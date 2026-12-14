# core/intent.py
"""
Fast 3-tier intent classifier:
  1. Pre-compiled regex fast path (<1ms, zero API cost)
  2. Persistent normalized JSON cache (atomic writes, self-healing)
  3. Structured JSON-mode Groq classifier (llama-3.1-8b-instant -> fallback -> keywords)
"""
import re
import json
import threading
from config import user_config
from config.settings import BASE_DIR, GROQ_API_KEY, GROQ_INTENT_MODEL, GROQ_MODEL
from core.logger import log
from core import perf
from core.storage import atomic_write_json, read_json

_CACHE_FILE = BASE_DIR / "data" / "intent_cache.json"
_cache: dict[str, dict] = {}
_cache_lock = threading.Lock()
_last_category = "general"

VALID_CATEGORIES = frozenset({
    "spotify", "weather", "news", "reminder", "todo", "whatsapp",
    "system", "window", "focus", "dictation", "youtube", "files", "code", "search",
    "memory", "vision", "desktop", "browser", "calendar", "email",
    "clipboard", "macro", "journal", "general",
})


def _normalize_key(text: str) -> str:
    t = re.sub(r"\s+", " ", text.lower().strip())
    return t.strip(".,!?;: ")


# ── Fast path — ordered from most specific to most general ───
_RAW_FAST_INTENTS: list[tuple] = [
    # Journal — first so "note" doesn't collide with todo
    (r"^(add |record |start |new )?(a )?(voice note|voice journal|journal entry)$", "journal", "add", {}),
    (r"^voice note[,:]? ?(.*)$",                                                  "journal", "add", {}),
    (r"^add (a )?note[,:]? ?(.*)$",                                               "journal", "add", {}),
    (r"^(read |open |show )?(my )?(journal|voice notes?|today'?s? notes?|yesterday'?s? (notes?|journal))$", "journal", "read", {}),
    (r"^(what did i note|what did i write about|search my (?:journal|notes) for|did i write about)\b", "journal", "read", {}),

    # Macros & Smart Desktop Profiles
    (r"^record\s+.+",                                                             "macro", "record", {}),
    (r"^(stop|done|finish) recording$",                                           "macro", "stop",   {}),
    (r"^(list|show) (my )?(routines?|macros?|profiles?|desktop profiles?)$",      "macro", "list",   {}),
    (r"^(delete|remove) (the )?(routine|macro)\b",                                "macro", "delete", {}),
    (r"^(run|execute) .+ (routine|macro)$",                                       "macro", "run",    {}),
    (r"^(?:(?:activate|enable|switch to|enter|start|turn on|run)\s+)?(work mode|study mode|night wind-?down)$", "macro", "profile", {}),
    (r"^(conditional routines|run active profiles|auto routines)$",               "macro", "profile", {}),

    # Clipboard & Opt-in History Ring
    (r"^(see|check|read|show|analyze|analyse|what'?s? in|what is in) (my |the )?clipboard$", "clipboard", "check", {}),
    (r"^(what did i copy|what have i copied|what else did i copy|smart clipboard|clipboard history|recent copies|show copied items)$", "clipboard", "check", {}),
    (r"^(enable|disable|turn on|turn off|clear) clipboard history$",              "clipboard", "history", {}),
    (r"^(paste|copy|restore|use|summarize|summarise)\s+(clipboard\s+)?(item\s+|copy\s+|number\s+)?(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|last|\d{1,2})\b", "clipboard", "history", {}),

    # Calendar & Email — before generic "open" or "check"
    (r"^(what'?s?|what is|do i have|check) (on )?(my )?(calendar|schedule)\b",    "calendar", "read",   {}),
    (r"^(my|today'?s?|tomorrow'?s?) (schedule|calendar)\??$",                     "calendar", "read",   {}),
    (r"^(what do i have|do i have anything) (today|tomorrow|this week)",          "calendar", "read",   {}),
    (r"^(any|my|upcoming) (meetings?|events?|appointments?)",                     "calendar", "read",   {}),
    (r"^(join|open) (my |the |next )?meeting( link)?$",                           "calendar", "join",   {}),
    (r"^(add|create|schedule|book) (a |an )?(meeting|event|appointment)",         "calendar", "create", {}),
    (r"^(what'?s? my next|next) (meeting|event)$",                                "calendar", "read",   {}),

    (r"^(check|read|get|open) (in )?(my )?(emails?|inbox|gmail|mail)\b",          "email", "read",   {}),
    (r"^(any|do i have|check for) (new |unread )?(emails?|mail)",                 "email", "read",   {}),
    (r"^(send|write|compose) (an? )?email",                                       "email", "send",   {}),
    (r"^(summarize|summarise|read) (that |my |the )?(last |latest )?email",       "email", "read",   {}),
    (r"^emails? from\b",                                                          "email", "search", {}),

    # Reminders & Todos
    (r"^(remind me|set (a )?reminder|show (my )?reminders?|list reminders?)",     "reminder", "set",  {}),
    (r"^(show|read|list|what'?s? on|what is on) my (to.?do|list|tasks)",        "todo",     "read", {}),
    (r"^add .+ to my (to.?do|list|tasks)",                                        "todo",     "add",  {}),
    (r"^how many (tasks|items|things) (are )?on",                                 "todo",     "count", {}),

    # Spotify & YouTube — before generic "play" or "open"
    (r"(youtu\.be/|youtube\.com/)",                                               "youtube", "summarize", {}),
    (r"^(summarize|summarise) (this |the )?(youtube )?video",                     "youtube", "summarize", {}),
    (r"^trending on youtube$",                                                    "youtube", "trending",  {}),
    (r"\bon youtube$",                                                            "youtube", "play",      {}),

    (r"^(pause|stop) (music|spotify|song|the music)$",                            "spotify", "pause",    {}),
    (r"^(resume|continue|unpause)( music| spotify)?$",                            "spotify", "resume",   {}),
    (r"^(next|skip)( song| track| one)?$",                                        "spotify", "next",     {}),
    (r"^(previous|last|go back)( song| track)?$",                                 "spotify", "previous", {}),
    (r"^what'?s? (playing|on spotify|the song)$",                                 "spotify", "current",  {}),
    (r"^play\b",                                                                  "spotify", "play",     {}),
    (r".+\bon spotify$",                                                          "spotify", "play",     {}),

    # Browser — before generic "open" so websites go to browser/search
    (r"^browse to\b",                                                             "browser", "navigate", {}),
    (r"^(search|find) (jobs )?on (amazon|flipkart|linkedin|github|wikipedia)",    "browser", "search",   {}),
    (r"^open (amazon|flipkart|linkedin|github|wikipedia)\b",                      "browser", "open",     {}),
    (r"^close (the )?browser$",                                                   "browser", "close",    {}),
    (r"^(what'?s?|what is) on this page",                                         "browser", "read",     {}),
    (r"^(summarize|summarise|read) this page$",                                   "browser", "read",     {}),
    (r"^click (on|the)\s+.+",                                                     "browser", "click",    {}),
    (r"^(open|go to)\s+.+\b(website|site|webpage)\b",                             "browser", "navigate", {}),
    (r"^(open|go to)\s+\S+\.(com|org|net|in|io|ai|dev)\b",                        "browser", "navigate", {}),

    # Weather & News
    (r"^(what'?s?|what is|how'?s?|how is) the weather",                           "weather", "current",  {}),
    (r"^weather( today| now| forecast)?$",                                        "weather", "current",  {}),
    (r"^is it (raining|sunny|cold|hot)",                                          "weather", "current",  {}),
    (r"^(today'?s?|latest|top|any)? ?(news|headlines)$",                          "news",    "general",  {}),
    (r"^(tech|technology|sports?|business|health|science|world) news$",           "news",    "category", {}),

    # Memory & Vision
    (r"^(what do you know|what do you remember)",                                 "memory",  "read",     {}),
    (r"^remember (that )?",                                                       "memory",  "save",     {}),
    (r"^(clear|wipe|erase|forget) (my )?memory$",                                 "memory",  "clear",    {}),
    (r"^(what'?s?|what is) on (my )?screen|look at my screen",                    "vision",  "describe", {}),
    (r"^(describe|analyse|analyze|read) (my )?screen$",                           "vision",  "describe", {}),
    (r"^(describe this window|explain (this|the) error|what'?s? wrong here|fix (this|the) error|summarize what i'?m reading|summarise what i'?m reading|summarize this window|copy text from (my )?screen|grab text from screen|ocr screen|extract text from screen)\b", "vision", "analyze", {}),

    # Focus / Pomodoro timer — before window so "focus session" never clashes with window focus
    (r".*\b(focus session|focus timer|pomodoro|deep work|break timer|focus time left|focus status)\b", "focus", "manage", {}),
    (r"^(pause|resume|stop|end|cancel) focus$",                                   "focus",  "manage", {}),
    (r"^(take|start|begin) (a )?(\d+[-\s]*(?:min|mins|minute|minutes|m)\s+)?break$", "focus", "break", {}),

    # Code generation — before system so "build calculator in python" never opens calc.exe
    (r"^(write|create|build|make|generate|develop)\s+.*\b(in python|python|html|css|js|javascript|typescript|java|sql|code|script|program|website|webpage|calculator|form|game|api|bot)\b", "code", "write", {}),
    (r"^(run|fix|debug|explain|open|list)\s+(my |the )?(code|codes|script|program)s?\b", "code", "manage", {}),

    # Dictation & Type-to-app
    (r"^(dictat(?:ion|e) mode|(?:start|begin|enable) dictat(?:ion|ing)|start typing|voice typing|type mode|dictate\b)", "dictation", "start", {}),
    (r"^type\s+(?!of\b)(?:in\s+\S+|this[:,]?|.+)",                               "dictation", "type",  {}),

    # Window, Per-App Audio, Media & OS Power
    (r"^(focus|bring up)\s+.+",                                                    "window", "focus",  {}),
    (r"^(minimize|minimise|maximize|maximise)\s+.+",                               "window", "manage", {}),
    (r"^snap(?:\s+.+?)?\s+(left|right)$",                                          "window", "snap",   {}),
    (r"^(minimize everything|minimise everything|show desktop|close this window|close window|next window)$", "window", "manage", {}),
    (r"^(next|previous)\s+(virtual\s+)?desktop$",                                  "window", "desktop", {}),
    (r"^(new tab|close tab|reopen tab|next tab|previous tab|refresh page|reload page|go back|go forward|scroll down|scroll up|scroll to top|scroll to bottom|page down|page up|zoom in|zoom out)$", "window", "nav", {}),
    (r"^(pause media|resume media|play pause|next track|previous track)$",        "window", "media",  {}),
    (r"^(lock my pc|lock pc|lock screen|lock computer|sleep my pc|sleep pc|put pc to sleep|shut down my pc|shutdown my pc|shutdown pc|shut down pc|restart my pc|restart pc|reboot pc|cancel shutdown|empty recycle bin)$", "window", "power", {}),
    (r"^(kill|terminate|end task|force close)\s+.+",                               "window", "kill",   {}),
    (r"^(delete|remove)\s+(?:the\s+)?file\b",                                      "files",  "delete", {}),
    (r"^(?:find|search|locate)\s+(?:the\s+|a\s+)?(?:file|folder|document)s?\b",    "files",  "find",   {}),
    (r"^(?:find|where\s+is)\s+my\s+(?!.*\b(?:phone|location|ip|meeting|schedule|calendar|email|flight|package|order)\b).+", "files", "find", {}),
    (r"^(?:find|where\s+is|open)\s+.*\.(?:pdf|docx?|xlsx?|pptx?|txt|csv|md|py|zip)\b", "files", "find", {}),
    (r"^(mute|unmute)\s+(?!mic|microphone|system\b).+",                            "window", "audio",  {}),
    (r"^set\s+(?!the\s+|system\s+|my\s+).+?\s+volume\s+to\s+\d+\s*(?:%|percent)?$", "window", "audio",  {}),

    # System
    (r"^(what'?s?|what is|tell me) (the )?time\??$|^what time (is it|it is)\??$|^current time\??$", "system", "time", {}),
    (r"^(what'?s?|what is) (today'?s? )?date\??$",                                "system",  "date",       {}),
    (r"^(check |my )?battery\??$",                                                "system",  "battery",    {}),
    (r"^(take a? |capture )?screenshot$",                                         "system",  "screenshot", {}),
    (r"^(mute|unmute)$",                                                          "system",  "volume",     {}),
    (r"^(volume (up|down)|louder|quieter)$",                                      "system",  "volume",     {}),
    (r"^set volume to \d+%?$",                                                    "system",  "volume",     {}),
    (r"^brightness (up|down)$",                                                   "system",  "brightness", {}),
    (r"^(set |increase |decrease |raise |lower )?(volume|brightness)\b",          "system",  "control",    {}),
    (r"^(system alerts?|alert status|check alerts?)$",                            "system",  "alerts",     {}),
    (r"^(open|launch|start) (?!.*\b(website|site|webpage)\b).+",                  "system",  "open",       {}),
    (r"^(close|quit|exit) \w+",                                                   "system",  "close",      {}),

    # Search
    (r"^(who|what|where|when|why|how) (is|are|was|were|did)\b",                   "search",  "query",      {}),
    (r"^(tell me|find|look up|search)\b",                                         "search",  "query",      {}),
    (r"\b(latest score|live score|cricket score|match score|vs)\b",               "search",  "query",      {}),
]

_FAST_INTENTS: list[tuple[re.Pattern, str, str, dict]] = [
    (re.compile(pat, re.IGNORECASE), cat, act, ent)
    for pat, cat, act, ent in _RAW_FAST_INTENTS
]


def _fast_classify(text: str) -> dict | None:
    clean = re.sub(r"\s+", " ", text.strip()).rstrip(".,!?;: ")
    for pattern, category, action, entities in _FAST_INTENTS:
        if pattern.search(clean):
            return {
                "category": category,
                "confidence": 0.99,
                "action": action,
                "target": "",
                "entities": entities,
                "context_dependent": False,
            }
    return None


def _load_cache() -> None:
    global _cache
    raw = read_json(_CACHE_FILE, {})
    if not isinstance(raw, dict):
        _cache = {}
        return

    cleaned: dict[str, dict] = {}
    dirty = False
    for raw_key, val in raw.items():
        if not isinstance(val, dict):
            dirty = True
            continue
        cat = val.get("category", "")
        if cat not in VALID_CATEGORIES:
            dirty = True
            continue
        norm = _normalize_key(raw_key)
        if not norm or _fast_classify(norm) is not None or val.get("confidence", 0) < 0.6:
            dirty = True
            continue
        cleaned[norm] = val

    _cache = cleaned
    if dirty:
        try:
            atomic_write_json(_CACHE_FILE, _cache, indent=2)
        except Exception:
            pass
    log.info(f"[Intent] Loaded {len(_cache)} cached patterns.")


def _save_to_cache(key: str, value: dict) -> None:
    norm = _normalize_key(key)
    if not norm:
        return
    with _cache_lock:
        _cache[norm] = value
        try:
            atomic_write_json(_CACHE_FILE, _cache, indent=2)
        except Exception as e:
            log.warning(f"[Intent] Cache write failed: {e}")


_load_cache()


_PROMPT = """\
Classify this assistant command into a single JSON object.

Categories (pick exactly one):
  spotify   - music playback, songs, playlists, artists
  weather   - weather conditions, temperature, forecast
  news      - headlines, current events, news topics
  reminder  - set/list reminders, alarms, countdowns
  todo      - to-do list, tasks
  calendar  - calendar events, schedule, meetings, appointments
  email     - read, search, summarize, send Gmail/email
  whatsapp  - send WhatsApp messages/texts to contacts
  system    - open local apps, volume, brightness, screenshot, battery
  youtube   - play/search/summarize YouTube videos
  files     - create/find/read files and folders
  code      - write, run, explain, fix code
  search    - factual questions, web lookups, general knowledge
  memory    - remember/forget personal info about the user
  vision    - describe or analyze the screen
  desktop   - wallpaper, organize desktop
  browser   - browse websites, Amazon/Flipkart/LinkedIn/GitHub searches, click page elements
  clipboard - check/analyze/act on clipboard content
  macro     - record, run, list, delete command routines
  journal   - voice notes, personal journal entries
  general   - general chat, greetings, conversation, or anything else

JSON schema:
{
  "category": "<one category>",
  "confidence": <float 0.0-1.0>,
  "action": "<main verb>",
  "target": "<main noun>",
  "entities": {"time": "", "contact": "", "mood": "", "value": ""},
  "context_dependent": <boolean>
}

Previous category: %s
Command: %s"""


def _call_groq(command: str, prev_category: str) -> dict:
    from core.engine import get_groq_client
    client = get_groq_client()
    intent_model = user_config.get("ai.groq_intent_model", GROQ_INTENT_MODEL) or GROQ_INTENT_MODEL
    fallback_model = user_config.get("ai.groq_model", GROQ_MODEL) or GROQ_MODEL
    prompt_body = _PROMPT % (prev_category, command)

    last_err = None
    for model in dict.fromkeys([intent_model, GROQ_INTENT_MODEL, fallback_model]):
        extra = {"reasoning_effort": "low", "max_tokens": 420} if "gpt-oss" in model.lower() else {"max_tokens": 220}
        for use_json_mode in (True, False):
            try:
                kwargs = dict(extra)
                if use_json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                resp = client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": prompt_body}],
                    temperature=0.0,
                    **kwargs,
                )
                raw = (resp.choices[0].message.content or "").strip()
                raw = re.sub(r"^```(?:json)?|```$", "", raw).strip()
                m = re.search(r"\{[\s\S]*\}", raw)
                if m:
                    raw = m.group(0)
                parsed = json.loads(raw)
                if parsed.get("category") not in VALID_CATEGORIES:
                    parsed["category"] = "general"
                return parsed
            except Exception as e:
                last_err = e
                if use_json_mode and "json_validate_failed" in str(e):
                    continue
                break
    raise last_err if last_err else ValueError("Groq intent failed")


def classify(command: str) -> dict:
    global _last_category
    text = command.strip()
    cache_key = _normalize_key(text)

    fast = _fast_classify(text)
    if fast:
        _last_category = fast["category"]
        log.debug(f"[Intent] Fast: {fast['category']} ({fast['confidence']:.0%})")
        perf.mark("intent")
        return fast

    with _cache_lock:
        if cache_key in _cache:
            cached = _cache[cache_key]
            _last_category = cached["category"]
            log.debug(f"[Intent] Cache: {cached['category']} ({cached.get('confidence', 0.9):.0%})")
            perf.mark("intent")
            return cached

    if GROQ_API_KEY:
        try:
            result = _call_groq(text, _last_category)
            if result.get("context_dependent") and result.get("confidence", 0) < 0.75:
                result["category"] = _last_category
                result["confidence"] = 0.80
                log.debug(f"[Intent] Context inherited: {_last_category}")

            _last_category = result["category"]
            if not result.get("context_dependent"):
                _save_to_cache(cache_key, result)
            log.info(f"[Intent] Groq: {result['category']} ({result.get('confidence', 0):.0%}) <- {text[:50]}")
            perf.mark("intent")
            return result
        except Exception as e:
            log.warning(f"[Intent] Groq classification failed: {e}")

    fallback = _keyword_fallback(cache_key)
    _last_category = fallback["category"]
    perf.mark("intent")
    return fallback


def _keyword_fallback(text: str) -> dict:
    rules = [
        (("play", "song", "music", "spotify", "playlist"),             "spotify"),
        (("weather", "temperature", "forecast", "raining"),            "weather"),
        (("news", "headline"),                                         "news"),
        (("remind", "reminder", "alarm"),                              "reminder"),
        (("voice note", "journal", "voice journal"),                   "journal"),
        (("todo", "to do", "to-do", "task"),                           "todo"),
        (("calendar", "schedule", "meeting", "appointment", "event"),  "calendar"),
        (("browse", "amazon", "flipkart", "linkedin", "website"),      "browser"),
        (("email", "gmail", "inbox", "mail", "unread"),                "email"),
        (("whatsapp", "message", "send", "text"),                      "whatsapp"),
        (("open", "launch", "volume", "brightness", "battery"),        "system"),
        (("youtube", "video", "watch"),                                "youtube"),
        (("file", "folder", "document"),                               "files"),
        (("code", "script", "program"),                                "code"),
        (("what is", "who is", "how to", "search", "find"),            "search"),
        (("remember", "forget", "memory"),                             "memory"),
        (("screen", "look at"),                                        "vision"),
        (("clipboard", "copied", "what did i copy"),                   "clipboard"),
        (("record routine", "run routine", "macro"),                   "macro"),
    ]
    for keywords, category in rules:
        if any(k in text for k in keywords):
            return {
                "category": category,
                "confidence": 0.60,
                "action": "",
                "target": "",
                "entities": {},
                "context_dependent": False,
            }
    return {
        "category": "general",
        "confidence": 0.50,
        "action": "",
        "target": "",
        "entities": {},
        "context_dependent": False,
    }


def get_last_category() -> str:
    return _last_category
