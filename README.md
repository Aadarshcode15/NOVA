# N.O.V.A — Neural Operative Virtual Assistant

A Windows-first, hands-free desktop AI assistant built with **Python** and **PyQt6**. N.O.V.A pairs dual AI personas (**NOVA** & **SORA**) with a `$0` multi-tier speech recognition & neural voice synthesis pipeline, smart multi-provider LLM routing (**Groq**, **Google Gemini**, **Ollama**), a multi-step tool-calling agent, and full OS, browser, media, productivity, and screen-vision automation.

---

## Key Highlights

- **Dual Switchable Personas (`NOVA` & `SORA`)**: Distinct prompt styles, UI accents (`#00d4ff` Cyan for NOVA, `#c084fc` Purple for SORA), and tailored multilingual voices across **English**, **Hindi**, and **Marathi**.
- **High-Accuracy `$0` Speech-to-Text Pipeline**:
  - DSP audio front-end (DC offset removal, 80 Hz Butterworth high-pass filter, peak-limited AGC) + **Silero VAD** (ONNX, 32 ms frames @ 16 kHz).
  - Automatic cascade: **Groq `whisper-large-v3`** (dynamic command & contact prompt) → **Google Gemini (`gemini-3-flash-preview` → `gemini-2.5-flash`)** → local **Moonshine v2 Streaming** ONNX (keyterm boosting) → **`faster-whisper`** (`int8` CPU) offline safety fallback.
- **Natural Multilingual Text-to-Speech (EN / HI / MR)**:
  - **NOVA (English)**: **Edge Neural** (`en-US-AndrewNeural` default, live-toggleable in Settings) → blended offline **Kokoro ONNX** (`am_michael+am_fenrir`) → **Gemini TTS** (`gemini-2.5-flash-preview-tts`, `Charon`).
  - **SORA (English)**: Preserves warm **Kokoro ONNX** (`af_heart`) default → Edge Neural (`en-US-AvaNeural`) → Gemini TTS (`Aoede`).
  - **Hindi & Marathi (NOVA & SORA)**: Devanagari native Edge Neural voices (`hi-IN-MadhurNeural` / `hi-IN-SwaraNeural`, `mr-IN-ManoharNeural` / `mr-IN-AarohiNeural`) → Gemini TTS → Kokoro offline fallback, decoded zero-disk in memory at `24 kHz` via PyAV.
- **Smart LLM Routing & Multi-Step Agent**:
  - `<1 ms` 3-tier intent classifier (pre-compiled regex fast-path → normalized JSON cache → Groq classifier).
  - Smart latency/quota routing or manual pinning between **Groq** (`openai/gpt-oss-20b`), **Google Gemini** (`gemini-2.5-flash`), and **Ollama** (`gemma4:e4b` offline mode).
  - ReAct multi-step tool-calling agent (`MAX_AGENT_STEPS = 6`) for compound and conditional requests.
- **Truly Hands-Free Experience**:
  - Wake word (`Hey Nova` / `Nova`), automatic **Hot Follow-Up window**, **Acoustic Voice Barge-In** (`Stop talking` or speak over playback), and global Push-to-Talk hotkey (`Ctrl+Space` default).
  - Non-blocking **Dual Confirmation** (say `yes` / `cancel` or click on UI/HUD) before sensitive actions such as sending emails, killing processes, moving files to Recycle Bin, or PC shutdown/restart.
- **3-Pane PyQt6 Command Center & Floating Mini HUD**:
  - Audio-reactive orbital visualizer + waveform, message stream with one-click TTS replay, interactive right workspace drawer (**Tasks**, **Journal**, **Memory**, **Macros**, **Perf**), always-on-top **Floating Mini HUD Pill** with Pomodoro countdown, and **System Tray** integration.

---

## Architecture Overview

```text
Mic Audio (16 kHz / resampled native rate)
   └─▶ DSP Front-End + Silero VAD Gate (core/stt_engine.py)
         └─▶ Groq whisper-large-v3 ──▶ Gemini 3/2.5 Flash ──▶ Moonshine v2 / faster-whisper
               │
               ▼
      Voice Loop & State Machine (core/voice.py)
      [Wake / Hot Follow-Up / Acoustic Barge-In / Stop Interrupt]
               │
               ▼
      Command Router & ThreadPool (core/command_router.py)
         ├──▶ Fast-Path Action Dispatch (actions/*)
         ├──▶ 3-Tier Intent Classifier (core/intent.py)
         ├──▶ Multi-Step ReAct Agent (core/agent.py)
         └──▶ Multi-Engine Streaming LLM (core/engine.py: Groq / Gemini / Ollama)
               │
               ▼
      TTS Synthesis Plan (Edge Neural ⇄ Kokoro ONNX ──▶ Gemini 2.5 Flash TTS)
               │
               ▼
      PyQt6 Command Center + Floating Mini HUD + System Tray (ui/*)
```

---

## Features & Subsystems

| Category | Capabilities |
|---|---|
| **OS & Window Control** | Launch apps/sites, focus/snap/minimize/maximize/close windows, virtual desktop switching, per-app Windows Mixer volume & mute (`pycaw`), master volume/brightness, lock/sleep/restart/shutdown, Recycle Bin actions |
| **Hands-Free Dictation** | Continuous dictation mode or one-shot `Type in [app]: [text]` with clipboard preservation (`Send it`, `New line`, `Clear that`, `Undo`, `Stop typing`) |
| **Focus & Productivity** | Pomodoro Focus/Break timer synced to the Floating HUD & Workspace Tasks tab, Google Calendar integration, Pre-Meeting Radar with one-command `Join meeting`, Reminders, To-Do list, scheduled Morning Briefing |
| **Files, Vision & Docs** | SQLite FTS5 instant search across Desktop, Documents, Nova Code Helper & Journal; safe Recycle Bin deletion; Desktop organizer & wallpaper switcher; Active-Window Screen Vision & OCR (`copy text from my screen`, `explain this error`); PDF, DOCX, XLSX & image upload analysis |
| **Clipboard, Journal & Profiles** | Strictly opt-in 15-item Clipboard History Ring, SQLite FTS5-searchable Voice Journal, long-term personal memory, Voice Macros, and conditional Smart Desktop Profiles (`Work Mode`, `Study Mode`, `Night Wind-Down`) |
| **Communication & Web** | Gmail inbox read/search/summarize/draft-send, WhatsApp messaging (`pywhatkit`), Spotify playback + universal OS media keys, YouTube search/playback/URL summaries, DuckDuckGo web lookup & live scores, Playwright browser automation, Code Helper generator/runner/fixer |

See **[COMMANDS.md](COMMANDS.md)** for the full voice & text command reference with examples.

---

## Project Structure

```text
NOVA/
├── main.py                     # App startup: config, WAL SQLite DB, alerts, FTS5 indexer, audio loop & PyQt6 UI
├── Start_NOVA.bat              # Windows one-click launcher (.venv)
├── COMMANDS.md                 # Complete voice & text command reference
├── requirements.txt            # Python package dependencies
├── actions/                    # 24 modular action & automation handlers
│   ├── browser.py              # Keyboard browser control + Playwright web automation
│   ├── calendar.py             # Google Calendar events & meeting link joiner
│   ├── clipboard_assistant.py  # Smart clipboard inspection & opt-in 15-item history ring
│   ├── code_helper.py          # Generate, run, explain & fix code in Desktop\Nova Code Helper
│   ├── desktop.py              # Desktop file organizer & wallpaper setter
│   ├── dictation.py            # Hands-free continuous dictation & type-to-app
│   ├── email.py                # Gmail inbox reader, search, summarizer & confirmed send
│   ├── file_analyzer.py        # Uploaded PDF (PyMuPDF/pdfplumber + OCR), DOCX, XLSX, image & text analysis
│   ├── file_manager.py         # FTS5-backed file finder, reader, creator & Recycle Bin delete
│   ├── focus.py                # Pomodoro focus/break countdown timer
│   ├── journal.py              # Voice journal notes & FTS5 search
│   ├── macros.py               # Voice macro recorder & Smart Desktop Profiles
│   ├── memory_handler.py       # Voice interface to long-term user memory
│   ├── reminder.py             # Exact & relative-time background reminders
│   ├── screen_vision.py        # Active-window capture, vision Q&A, error fixing & screen OCR
│   ├── spotify.py              # Spotify Web API playback & universal media keys
│   ├── system_control.py       # App launcher, master audio, brightness, battery, power & screenshots
│   ├── todo.py                 # Persistent to-do manager synced with Workspace drawer
│   ├── weather_news.py         # Weather & categorized news briefings
│   ├── web_search.py           # Google search, DuckDuckGo spoken answers & live sports scores
│   ├── whatsapp.py             # Contact-mapped WhatsApp messaging
│   ├── window_control.py       # Win32 window manipulation, per-app mixer & process termination
│   └── youtube.py              # YouTube search, trending & video transcript/URL summaries
├── core/                       # Core audio, AI orchestration, telemetry & storage
│   ├── voice.py                # Persistent audio capture loop, wake/sleep, barge-in & multi-backend TTS worker
│   ├── stt_engine.py           # Silero VAD + Groq / Gemini / Moonshine v2 / faster-whisper cascade
│   ├── engine.py               # Pooled Groq, Gemini & Ollama clients + smart router & streaming
│   ├── command_router.py       # Bounded executor, fast-path dispatch, macro/dictation/confirm intercepts
│   ├── intent.py               # 3-tier intent classifier (regex fast-path -> JSON cache -> Groq)
│   ├── agent.py                # Multi-step ReAct tool-calling agent
│   ├── confirm.py              # Voice + UI non-blocking dual confirmation gate
│   ├── brain.py                # Behavioral interaction context builder
│   ├── conversation_log.py     # WAL-mode SQLite conversation history & search
│   ├── file_index.py           # Background SQLite FTS5 file & journal indexer
│   ├── alerts.py               # Proactive hardware monitors (battery, RAM, disk, CPU)
│   ├── earcons.py              # Non-blocking synthesized audio feedback cues
│   ├── perf.py                 # Turn-level latency & engine usage telemetry
│   ├── prompt.py               # Persona & multilingual (EN/HI/MR) prompt builder
│   └── reply_context.py        # Thread-safe intermediate tool output capture
├── config/                     # Settings, user preferences & Windows startup registration
│   ├── settings.py             # Defaults, API env loading, model constants & palette
│   ├── user_config.py          # Atomic JSON config store & live runtime appliers
│   └── autostart.py            # Windows Registry auto-start helper
├── memory/                     # Long-term JSON memory & proactive briefing/meeting radar schedulers
└── ui/                         # PyQt6 desktop interface, Settings tabs, Floating HUD & Tray
```

---

## Installation & Setup (Windows)

### Prerequisites
- **Windows 10 / 11** (Windows audio mixer, Win32 window controls, Registry autostart, and global hotkeys target Windows).
- **Python 3.12** recommended.
- A working microphone.
- *(Optional)* **[Ollama](https://ollama.com/)** running locally (`http://localhost:11434`) with `gemma4:e4b` (`ollama pull gemma4:e4b`) for fully offline LLM responses.
- *(Optional)* **Tesseract OCR** installed on `PATH` for scanned PDF & screen OCR fallbacks.

### 1. Clone & Create Virtual Environment
```powershell
git clone https://github.com/Aadarshcode15/NOVA.git
cd NOVA
python -m venv .venv
.venv\Scripts\activate
```

### 2. Install Dependencies
```powershell
pip install -r requirements.txt
```
Install the neural VAD / streaming STT / in-memory audio decoding packages used by the speech pipeline if not already included in your environment:
```powershell
pip install moonshine-voice silero-vad onnxruntime av scipy
```
*(Optional, for browser automation commands)* Install Chromium for Playwright:
```powershell
playwright install chromium
```

### 3. Local Voice Assets *(Optional Offline TTS/STT)*
- Place `kokoro-v1.0.onnx` and `voices-v1.0.bin` in the project root (`NOVA/`) to enable local **Kokoro ONNX** TTS (used by SORA's default English voice and NOVA's offline Kokoro toggle).
- **Silero VAD** and **Moonshine v2** ONNX assets cache automatically inside `data/models/` on first run.

### 4. Configure Environment Variables (`.env`)
Create a `.env` file in the project root (ignored by `.gitignore`):

```env
# Primary AI & Speech Engines
GROQ_API_KEY=your_groq_api_key
GEMINI_API_KEY=your_gemini_api_key

# Optional Integrations
WEATHER_API_KEY=your_weather_api_key
NEWS_API_KEY=your_news_api_key
SPOTIFY_CLIENT_ID=your_spotify_client_id
SPOTIFY_CLIENT_SECRET=your_spotify_client_secret

# Optional Behavior Overrides
MORNING_BRIEFING_TIME=08:00
NOVA_ACTIVE_SECS=300
# MIC_DEVICE_INDEX=1
```

### 5. Optional Google Workspace Setup (Calendar & Gmail)
1. Place your Google OAuth desktop client file at `config/credentials.json`.
2. On first Calendar or Gmail command, follow the OAuth prompt to authorize access; tokens are saved locally under `data/` (`token_calendar.json`, `token_gmail.json`).

### 6. Run N.O.V.A
```powershell
python main.py
```
Or double-click **`Start_NOVA.bat`**.

---

## Controls & Shortcuts

| Shortcut / Phrase | Action |
|---|---|
| `Ctrl+Space` *(configurable: `Alt+Space`, `F8`, `F9`)* | Global Windows **Push-to-Talk** hotkey (works even when minimized to Tray) |
| `F4` | Toggle microphone mute |
| `F11` | Toggle Fullscreen |
| `"Hey Nova"` / `"Nova"` | Wake assistant from sleep mode |
| `"Stop talking"` / `"Wait"` / `"Hold on"` / speak over playback | Immediately interrupts TTS & cancels response streaming |
| `"Nova sleep"` | Return assistant to sleep mode |
| `"Yes"` / `"Cancel"` | Approve or cancel pending Dual Confirmation actions hands-free |

Most engine choices, voice engines (`Edge Neural` vs `Kokoro ONNX`), STT models, hotkeys, Floating HUD mode, Briefing schedule, and privacy toggles (like Clipboard History) can be adjusted live in **Settings** without restarting.

---

## Privacy & Git Hygiene

Personal `.env` secrets, Google OAuth credentials/tokens (`config/credentials.json`, `data/token_*.json`), contacts, long-term memory, local SQLite databases (`*.db`), Playwright browser profiles (`data/browser_profile/`), logs, and large local model binaries are excluded in `.gitignore`.
