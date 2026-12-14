# actions/web_search.py
"""Web search via browser or DuckDuckGo + LLM factual synthesis."""
import re
import webbrowser
from core.logger import log
from core.voice import speak

TRIGGERS = (
    "search for", "search", "look up", "find", "browse",
    "google", "what is", "who is", "how to", "tell me about",
    "latest score", "live score", "cricket score", "match score",
)


def handle_search(command: str) -> bool:
    c = command.lower().strip()
    has_live_score = bool(re.search(r"\b(latest score|live score|cricket score|match score)\b", c)) or (
        "score" in c and " vs " in c
    )
    if not (any(t in c for t in TRIGGERS) or has_live_score):
        return False

    # ── Open Google in browser ──
    if any(k in c for k in ("google", "search for", "search")):
        q = c
        for filler in sorted([
            "search on google for", "search on google", "google search for",
            "google search", "search for", "on google", "search", "google",
        ], key=len, reverse=True):
            q = q.replace(filler, " ")
        q = re.sub(r"\s+", " ", q).strip(" .!?,")
        if q:
            speak(f"Searching for {q}.")
            webbrowser.open(f"https://www.google.com/search?q={q.replace(' ', '+')}")
            return True

    # ── AI-powered answer using DuckDuckGo + LLM ──
    if has_live_score or any(k in c for k in ("what is", "who is", "how to", "tell me about", "look up", "find")):
        search_q = c
        for filler in sorted([
            "tell me about", "tell me the", "tell me", "look up", "find out about",
            "what is", "who is", "how to", "find",
        ], key=len, reverse=True):
            search_q = search_q.replace(filler, " ")
        search_q = re.sub(r"\s+", " ", search_q).strip(" .!?,")

        if not search_q:
            return False

        speak("Let me find that for you.")
        try:
            from ddgs import DDGS
            results = list(DDGS().text(search_q, max_results=4))
            if results:
                context = "\n".join(
                    f"{r.get('title', '')}: {r.get('body', '')}" for r in results
                )
                from core.engine import raw_query
                answer = raw_query(
                    f"Answer this question in 2-3 spoken sentences based only on the "
                    f"search results below. No markdown, no bullet points.\n"
                    f"Question: {search_q}\n"
                    f"Search results: {context[:2400]}",
                    system=(
                        "You are a factual assistant. Answer the question using only "
                        "the provided search results. Be concise and spoken-friendly."
                    ),
                )
                speak(answer or results[0].get("body", "I found some results online."))
            else:
                speak(f"I couldn't find anything about {search_q}.")
        except Exception as e:
            log.error(f"[Search Error] {e}")
            speak("Sorry, I couldn't complete that search.")
        return True

    return False
