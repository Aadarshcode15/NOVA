# N.O.V.A — Command Reference

**Neural Operative Virtual Assistant**  
Complete reference of voice & text commands, hands-free controls, and examples.

---

## Table of Contents

- [Wake, Sleep & Interrupts](#wake-sleep--interrupts)
- [Hands-Free Confirmations](#hands-free-confirmations)
- [Hands-Free Dictation & Type-to-App](#hands-free-dictation--type-to-app)
- [Window Management, Per-App Audio & OS Power](#window-management-per-app-audio--os-power)
- [Focus & Pomodoro Timer](#focus--pomodoro-timer)
- [System Control](#system-control)
- [Music (Spotify) & Media Keys](#music-spotify--media-keys)
- [Communication](#communication)
- [Calendar & Pre-Meeting Join](#calendar--pre-meeting-join)
- [Web Search & Live Scores](#web-search--live-scores)
- [Browser Navigation & Automation](#browser-navigation--automation)
- [YouTube](#youtube)
- [Code Helper](#code-helper)
- [Files, Instant FTS5 Search & Safe Delete](#files-instant-fts5-search--safe-delete)
- [Desktop Organizer & Wallpaper](#desktop-organizer--wallpaper)
- [File Upload & Analysis](#file-upload--analysis)
- [Smart Clipboard & Clipboard History Ring](#smart-clipboard--clipboard-history-ring)
- [Memory](#memory)
- [Voice Journal & Search](#voice-journal--search)
- [Smart Profiles & Command Macros](#smart-profiles--command-macros)
- [Morning Briefing](#morning-briefing)
- [Reminders & To-Do](#reminders--to-do)
- [Weather & News](#weather--news)
- [Active-Window Screen Vision & OCR](#active-window-screen-vision--ocr)
- [Multi-Step Agent](#multi-step-agent)
- [Language, Persona & AI Engine](#language-persona--ai-engine)
- [Utility](#utility)
- [Automatic Hands-Free Features](#automatic-hands-free-features)

---

## Wake, Sleep & Interrupts

NOVA wakes via the `"Nova"` (or `"Hey Nova"`) wake word, stays active for continuous conversation, and opens a **Hot Follow-Up window** after each reply so you can speak naturally without repeating `"Nova"`.

| Command | Example | Action |
|---|---|---|
| `Nova` | `Hey Nova` | Wakes NOVA from sleep mode |
| `Nova sleep` / `Nova stop` | `Nova sleep` | Puts NOVA to sleep immediately |
| `Stop talking` / `Wait` / `Hold on` | `Stop talking` / `Be quiet` | Immediately aborts speech playback and cancels streaming |
| `Shut down Nova` | `Shut down Nova` | Exits the application cleanly |

> **Tip (Voice Barge-In):** When **Barge-In** is enabled in **Settings → Voice**, speaking normally while NOVA is speaking automatically interrupts playback and listens to your new question.

---

## Hands-Free Confirmations

Sensitive actions (sending emails, killing processes, moving files to Recycle Bin, emptying Recycle Bin, shutdown, restart, sleep) trigger a non-blocking **Dual Confirmation** prompt in both the main window and Floating Mini HUD.

| Response | Example | Action |
|---|---|---|
| `Yes` / `Confirm` / `Proceed` / `Do it` | `Yes, confirm` | Approves the pending action by voice (or click **Confirm**) |
| `Cancel` / `No` / `Abort` / `Stop` | `Cancel` | Cancels the pending action safely (or click **Cancel**) |

---

## Hands-Free Dictation & Type-to-App

Type directly into any focused Windows app (ChatGPT, Chrome, VS Code, Gmail, WhatsApp, Discord) with automatic clipboard preservation.

| Command | Example | Action |
|---|---|---|
| `Dictation mode` / `Start typing` | `Start dictating` | Enters continuous dictation mode in the active window |
| `Dictate in [app]` | `Dictate in Chrome` | Focuses `[app]` and enters continuous dictation mode |
| `Type [text]` / `Type this: [text]` | `Type hello team` | One-shot paste into the current input box |
| `Type in [app]: [text]` | `Type in ChatGPT: explain quicksort` | Focuses `[app]` and pastes text into its input field |
| `Type [text] and send` | `Type thanks and send` | Types text and presses **Enter** |
| `Send it` / `Submit` / `Press enter` | `Send it` | Sends/submits within the active follow-up window or dictation |
| `New line` | `New line` | Inserts `Shift+Enter` while dictating |
| `Clear that` / `Undo` / `Delete last word` | `Clear that` / `Undo` | Edits the active input field while dictating |
| `Stop typing` / `Exit dictation` | `Stop typing` | Exits dictation mode and restores command mode |

---

## Window Management, Per-App Audio & OS Power

Control open apps, layouts, per-application Windows Mixer audio levels, and PC power states hands-free.

| Command | Example | Action |
|---|---|---|
| `Focus [app]` / `Bring up [app]` | `Focus VS Code` | Brings the matching app window to the foreground |
| `Snap [app] left` / `right` | `Snap Chrome left` / `Snap right` | Snaps the target (or active) window to half-screen |
| `Minimize [app]` / `Maximize [app]` | `Maximize Chrome` / `Minimize this window` | Minimizes or maximizes the target or active window |
| `Show desktop` / `Minimize everything` | `Show desktop` | Minimizes all windows (`Win+D`) |
| `Next window` | `Next window` | Switches to the previous window (`Alt+Tab`) |
| `Next desktop` / `Previous desktop` | `Next virtual desktop` | Switches Windows virtual desktops |
| `Close window` / `Close [app]` | `Close Notepad` | Gracefully closes the active window or `[app]` |
| `Kill [app]` / `Force close [app]` | `Kill Notepad` *(dual-confirmed)* | Terminates non-system processes after confirmation |
| `Mute [app]` / `Unmute [app]` | `Mute Spotify` / `Unmute Discord` | Mutes or unmutes a specific app's audio session |
| `Set [app] volume to [0–100]` | `Set Chrome volume to 40 percent` | Sets per-app Windows Mixer volume |
| `Lower [app] volume` / `Raise [app] volume` | `Lower Spotify volume` | Nudges an app's volume down or up |
| `Lock my PC` | `Lock screen` | Locks Windows immediately |
| `Sleep my PC` / `Restart my PC` / `Shut down my PC` | `Restart my PC` *(dual-confirmed)* | Triggers Windows power action after confirmation |
| `Cancel shutdown` | `Cancel shutdown` | Aborts a scheduled Windows shutdown |
| `Empty recycle bin` | `Empty recycle bin` *(dual-confirmed)* | Empties the Windows Recycle Bin after confirmation |

---

## Focus & Pomodoro Timer

Tracked live in the **Floating Mini HUD** pill (`FOC MM:SS` / `BRK MM:SS`) and the **Workspace → Tasks** tab with daily session counts.

| Command | Example | Action |
|---|---|---|
| `Start a [N]-minute focus session` | `Start a 25-minute focus session` | Starts a timed focus block (default 25 min; alerts when done) |
| `Start a 1-hour deep work` / `Pomodoro` | `Pomodoro` | Starts a focus session (`min`, `hr` supported) |
| `Take a [N]-minute break` | `Take a 5-minute break` | Starts a timed break countdown (default 5 min) |
| `Pause focus` / `Resume focus` | `Pause focus` | Pauses or resumes the active timer |
| `Stop focus` / `End focus` | `Stop focus` | Cancels the current session |
| `Focus status` / `Focus time left` | `How much focus time is left` | Reads remaining time and completed sessions today |

---

## System Control

| Command | Example | Action |
|---|---|---|
| `Open [app / site name]` | `Open Chrome` / `Open VS Code` / `Open YouTube` | Opens configured apps, Windows-searched apps, or common sites |
| `Volume up` / `Volume down` | `Volume up` | Adjusts master system volume |
| `Set volume to [0–100]` | `Set volume to 50` | Sets exact master volume level |
| `Mute` / `Unmute` | `Mute` | Toggles system audio mute |
| `Brightness up` / `Brightness down` | `Brightness down` | Adjusts screen brightness |
| `Set brightness to [0–100]` | `Set brightness to 70` | Sets exact screen brightness level |
| `Take a screenshot` | `Take a screenshot` | Captures and saves a desktop screenshot |
| `Check battery` | `Check battery` | Reports battery percentage and charging state |
| `What time is it` / `What's the date` | `What time is it` | Reports current time or date |

---

## Music (Spotify) & Media Keys

| Command | Example | Action |
|---|---|---|
| `Play [song/artist]` | `Play Starboy` | Plays a track on Spotify |
| `Play something chill` | `Play something chill` | Mood-based Spotify playback |
| `Pause music` / `Resume music` | `Pause music` | Controls Spotify playback |
| `Next song` / `Previous song` | `Next song` | Skips tracks in Spotify |
| `What's playing` | `What's playing` | Reports the active Spotify track |
| `Pause media` / `Resume media` / `Play pause` | `Pause media` | Universal OS media play/pause key (YouTube, browser, VLC, Spotify) |
| `Next track` / `Previous track` | `Next track` | Universal OS media next/previous key |

---

## Communication

| Command | Example | Action |
|---|---|---|
| `Message [contact] saying [text]` | `Message Alex saying I am on my way` | Sends a WhatsApp message |
| `Check my emails` / `Any new emails` | `Check my emails` | Lists unread Gmail messages |
| `Summarize that email` | `Summarize that email` | Summarizes the recent or specified email |
| `Emails from [name]` / `Search emails [query]` | `Emails from Rohan` | Searches inbox by sender or topic |
| `Send an email to [contact] saying [msg]` | `Send email to bob@example.com saying Hi` | Shows draft confirmation (`yes`/`cancel`) before sending |

---

## Calendar & Pre-Meeting Join

| Command | Example | Action |
|---|---|---|
| `What's on my calendar today` | `What's on my calendar today` | Lists today's Google Calendar events |
| `My schedule tomorrow` | `My schedule tomorrow` | Lists tomorrow's events |
| `Schedule a meeting with [name] tomorrow at [time]` | `Schedule a meeting with Sam tomorrow at 3 PM` | Creates a calendar event |
| `What's my next meeting` | `What's my next meeting` | Reports the next upcoming event |
| `Join meeting` / `Open meeting link` | `Join meeting` | Opens the active/upcoming Meet, Zoom, or Teams link in your browser |

---

## Web Search & Live Scores

| Command | Example | Action |
|---|---|---|
| `Search for [topic]` / `Google [topic]` | `Search for FastAPI tutorials` | Opens Google Search results in your default browser |
| `What is` / `Who is` / `How to` / `Look up [topic]` | `Look up quantum computing` | Searches DuckDuckGo and reads a concise spoken summary |
| `Live score` / `Cricket score` / `[A] vs [B]` | `Cricket score` | Fetches live match score and reads an update |

---

## Browser Navigation & Automation

**Fast Keyboard Navigation (any open browser):**

| Command | Example | Action |
|---|---|---|
| `New tab` / `Close tab` / `Reopen tab` | `Reopen tab` | Opens, closes, or restores tabs (`Ctrl+T/W/Shift+T`) |
| `Next tab` / `Previous tab` | `Next tab` | Switches browser tabs |
| `Refresh page` / `Reload page` | `Refresh page` | Reloads the active page |
| `Go back` / `Go forward` | `Go back` | Navigates browser history |
| `Scroll up` / `Scroll down` / `Scroll to top` / `bottom` | `Scroll down` | Scrolls the active page |
| `Zoom in` / `Zoom out` | `Zoom in` | Adjusts browser zoom |

**Playwright Browser Automation:**

| Command | Example | Action |
|---|---|---|
| `Search on Amazon for [product]` | `Search on Amazon for mechanical keyboard` | Opens Amazon and searches |
| `Search on LinkedIn for [job title]` | `Search on LinkedIn for Python developer` | Opens LinkedIn and searches |
| `Browse to [website]` / `Open [site].com` | `Browse to github.com` | Navigates to a URL |
| `What's on this page` / `Summarize this page` | `Summarize this page` | Summarizes the automated browser page |
| `Click on [text]` | `Click on Sign In` | Clicks the matching page element |
| `Close the browser` | `Close the browser` | Closes the Playwright session |

---

## YouTube

| Command | Example | Action |
|---|---|---|
| `Play [video] on YouTube` | `Play lo-fi beats on YouTube` | Searches and plays on YouTube |
| *(paste a YouTube URL)* | `https://youtu.be/...` | Summarizes the video in 3–4 sentences |
| `Long summary` | `Long summary` | Follow-up for a detailed video breakdown |
| `Trending on YouTube` | `Trending on YouTube` | Opens YouTube Trending |

---

## Code Helper

All generated files are saved in **Desktop → Nova Code Helper**, with automatic backups before edits.

| Command | Example | Action |
|---|---|---|
| `Write code for [task]` | `Write a Python script to rename photos` | Generates code from natural language |
| `Build [project] in [language]` | `Build a calculator in Python` | Creates runnable code files |
| `List my codes` | `List my codes` | Lists saved helper scripts |
| `Run the code` / `Explain the code` / `Fix the code` | `Fix the code` | Runs, explains, or repairs with backup |

---

## Files, Instant FTS5 Search & Safe Delete

Powered by a background SQLite FTS5 index over **Desktop**, **Documents**, **Nova Code Helper**, and **Journal notes**, with safe Recycle Bin deletion.

| Command | Example | Action |
|---|---|---|
| `Find my [query]` / `Find file [name]` | `Find my resume pdf` | Instant FTS5 search with `os.walk` fallback |
| `List files in [folder]` | `List files in downloads` | Lists items in Desktop, Downloads, Documents, etc. |
| `Create file [name]` / `Create folder [name]` | `Create file notes.txt` | Creates a file or folder on Desktop |
| `Read file [name]` | `Read file budget.txt` | Reads text from Desktop or Documents |
| `Delete file [name]` / `Remove file [name]` | `Delete file draft.txt` *(dual-confirmed)* | Moves file to the **Windows Recycle Bin** after confirmation |

---

## Desktop Organizer & Wallpaper

| Command | Example | Action |
|---|---|---|
| `Organize desktop` / `Clean desktop` | `Organize desktop` | Sorts desktop files into Images, Videos, Audio, Documents, Code, Archives, and Others folders |
| `List desktop` / `What's on my desktop` | `What's on my desktop` | Counts and lists desktop files and folders |
| `Set wallpaper to [name]` / `Change wallpaper to [name]` | `Set wallpaper to sunset` | Sets desktop wallpaper from Desktop or Pictures |

---

## File Upload & Analysis

Drag and drop files into the **Memory** drawer tab or click **Upload File**.

- **Images** — vision description + OCR text extraction
- **PDFs** — text extraction with OCR fallback for scanned PDFs
- **Word / Excel / Code / Text** — structured extraction and summary

| Follow-up Command | Example | Action |
|---|---|---|
| `Summarize it` | `Summarize it` | Summarizes the uploaded file |
| `Explain it` / `Fix it` | `Explain it` | Explains or debugs uploaded code |
| `Read the text` | `Read the text` | Reads extracted content aloud |

---

## Smart Clipboard & Clipboard History Ring

The **15-item Clipboard History Ring** is **off by default** and strictly opt-in (toggle via voice, **Settings → General**, or **Workspace → Memory**).

| Command | Example | Action |
|---|---|---|
| `See the clipboard` / `What did I copy` | `See the clipboard` | Analyzes the current clipboard item |
| `Open it` / `Summarize it` / `Explain it` / `Fix it` / `Save it` / `Translate it` | `Summarize it` | Contextual follow-up on the active clipboard item |
| `Enable clipboard history` / `Disable clipboard history` | `Enable clipboard history` | Enables or disables recording your last 15 copies |
| `Clipboard history` / `What else did I copy` | `Clipboard history` | Reads the top 5 recorded clipboard items |
| `Copy item [N]` / `Paste item [N]` | `Copy item 2` / `Paste item first` | Restores or pastes the Nth item (`1–15`, `first`–`fifth`, `last`) |
| `Summarize item [N]` | `Summarize item 1` | Summarizes the Nth clipboard item in 2 sentences |
| `Clear clipboard history` | `Clear clipboard history` | Clears all stored clipboard history items |

---

## Memory

| Command | Example | Action |
|---|---|---|
| `Remember that [fact]` | `Remember that my favorite IDE is VS Code` | Saves a persistent personal fact |
| `What do you know about me` | `What do you know about me` | Recalls stored long-term memories |
| `Forget [thing]` | `Forget my favorite IDE` | Deletes matching memory entries |

---

## Voice Journal & Search

| Command | Example | Action |
|---|---|---|
| `Add a voice note` | `Add a voice note` | Prompts for and saves your next spoken sentence |
| `Add a voice note: [text]` | `Add a voice note: finish system design review` | Saves an inline entry immediately |
| `Read my journal` | `Read my journal` | Reads or summarizes today's entries |
| `What did I note yesterday` | `What did I note yesterday` | Summarizes yesterday's journal |
| `What did I write about [topic]` / `Search my journal for [topic]` | `What did I write about transformers` | Searches past journal entries via SQLite FTS5 and summarizes matches |

---

## Smart Profiles & Command Macros

Combine multiple actions into reusable **Routines** or time/battery-aware **Smart Desktop Profiles** (`Work Mode`, `Study Mode`, `Night Wind-Down`), editable in **Workspace → Macros**.

| Command | Example | Action |
|---|---|---|
| `Work mode` / `Activate study mode` / `Night wind-down` | `Activate study mode` | Runs a Smart Desktop Profile |
| `Run active profiles` / `Auto routines` | `Run active profiles` | Runs all profiles whose time/battery conditions currently match |
| `Record [name]` | `Record morning routine` | Starts capturing voice commands without running them |
| `Stop recording` | `Stop recording` | Saves the recorded command sequence |
| `Run [name]` | `Run morning routine` | Executes all saved steps sequentially |
| `List my routines` / `List profiles` | `List profiles` | Lists saved macros and desktop profiles |
| `Delete routine [name]` | `Delete routine test` | Deletes a saved macro |

---

## Morning Briefing

| Command | Example | Action |
|---|---|---|
| `Morning briefing` | `Morning briefing` | Speaks weather, calendar, tasks, and headlines on demand |

Runs daily at your configured time in **Settings → Briefing**.

---

## Reminders & To-Do

| Command | Example | Action |
|---|---|---|
| `Remind me to [task] at [time]` | `Remind me to call Dad at 7 PM` | Schedules an exact-time reminder |
| `Remind me in [duration]` | `Remind me in 30 minutes to stretch` | Sets a relative-time reminder |
| `Add [item] to my to-do list` | `Add buy coffee to my to-do list` | Adds a task to **Workspace → Tasks** |
| `Show my tasks` | `Show my tasks` | Reads out pending to-do items |

---

## Weather & News

| Command | Example | Action |
|---|---|---|
| `What's the weather` | `What's the weather` | Current local weather report |
| `Tech news` / `Sports news` / `Business news` | `Tech news` | Reads category headlines |

---

## Active-Window Screen Vision & OCR

Captures **only the active foreground window** (falls back to full screen when needed) for sharper text and error analysis.

| Command | Example | Action |
|---|---|---|
| `What's on my screen` / `Describe this window` | `What's on my screen` | Describes what is shown in the active window |
| `Explain this error` / `Fix this error` / `What's wrong here` | `Explain this error` | Reads visible stack traces/errors and gives a root cause + fix |
| `Summarize what I'm reading` / `Summarize this window` | `Summarize what I'm reading` | Summarizes the visible article, document, or page |
| `Copy text from my screen` / `Grab text from screen` / `OCR screen` | `Copy text from my screen` | Transcribes visible window text directly to your clipboard |

---

## Multi-Step Agent

Compound requests with conditionals or multiple tools automatically run through NOVA's ReAct tool-calling agent (Groq → Gemini → Ollama fallback).

| Example Prompt | How NOVA Executes It |
|---|---|
| `Check my calendar tomorrow, and if I'm free at 4 PM, add gym` | Checks tomorrow's schedule, verifies availability, then creates the event |
| `Mute Spotify and kill Notepad` | Mutes Spotify via Windows Mixer, then prompts dual confirmation before closing Notepad |
| `Set volume to 40 and start a 25-minute focus session` | Sets system volume, then starts a Pomodoro focus countdown |

---

## Language, Persona & AI Engine

| Command | Example | Action |
|---|---|---|
| `Switch to Hindi` / `Marathi` / `English` | `Switch to Hindi` | Sets response language |
| `Switch to Sora` / `Switch to Nova` | `Switch to Sora` | Switches assistant persona & voice |
| `Smart routing` | `Enable smart routing` | Enables automatic latency/quota-aware AI routing |
| `Switch to Gemini` / `Groq` / `Ollama` | `Switch to Ollama` | Pins the AI engine manually (`go offline` uses Ollama) |

---

## Utility

| Command | Example | Action |
|---|---|---|
| `Open settings` | `Open settings` | Opens the Settings window |
| `Search my history for [topic]` | `Search my history for Python` | Searches past conversation logs |
| `Performance stats` | `Performance stats` | Reports latency and engine call counts |

---

## Automatic Hands-Free Features

These run automatically in the background without requiring a trigger command:

- **Hot Follow-Up Window** — keeps listening briefly after NOVA finishes speaking (`Settings → Voice`) so you don't need to repeat `"Nova"`.
- **Acoustic Voice Barge-In** — stops speech immediately when you talk over NOVA (`Settings → Voice`).
- **Floating Mini HUD Pill & System Tray** — stays on top when working in other apps, displaying active status (`LISTENING`, `THINKING`, `SPEAKING`, `DICTATING`, `CONFIRM`), live Pomodoro countdown (`FOC` / `BRK`), and inline `Confirm` / `Cancel` buttons (`Settings → Voice → Floating HUD Mode`).
- **Pre-Meeting Radar** — checks upcoming Google Calendar events once per minute (when Calendar credentials & token already exist) and speaks/shows an alert 5 minutes before meetings with a video link.
- **SQLite FTS5 Background Indexer** — keeps Desktop, Documents, Nova Code Helper, and `data/journal/` searchable instantly.
- **Proactive Hardware Alerts** — spoken warnings for low battery, high RAM, low disk space, or high CPU/temperature while NOVA is active.
- **Windows Auto-Start** — toggle startup launch in **Settings → General**.

---

*Updated for N.O.V.A — Neural Operative Virtual Assistant*
