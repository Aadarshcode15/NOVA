# ui/settings_panel.py
"""Unified themed Settings dialog with live runtime config propagation."""
import os
import sys
from PyQt6.QtCore import Qt, QTime, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from config.settings import APP_VERSION, BASE_DIR, GEMINI_MODEL, GROQ_INTENT_MODEL, GROQ_MODEL, OLLAMA_MODEL
from core.engine import get_assistant
from ui.styles import PALETTE, build_stylesheet


class SettingsPanel(QDialog):
    settings_applied = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("N.O.V.A — Settings")
        self.setMinimumSize(640, 600)
        self.resize(660, 620)
        self.setStyleSheet(build_stylesheet(get_assistant()))
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.WindowCloseButtonHint)

        from config.user_config import load
        self._cfg = load()
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setObjectName("dialogHeader")
        header.setFixedHeight(48)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(18, 0, 18, 0)
        title = QLabel("SETTINGS")
        title.setObjectName("brandTitle")
        title.setStyleSheet(f"font-size:13px; letter-spacing:3px;")
        hl.addWidget(title)
        hl.addStretch()
        root.addWidget(header)

        body = QWidget()
        body.setObjectName("dialogBody")
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(14, 12, 14, 12)
        body_lay.setSpacing(0)

        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(False)
        self._tabs.addTab(self._wrap_scroll(self._tab_ai()), "AI · Models")
        self._tabs.addTab(self._wrap_scroll(self._tab_voice()), "Voice · Audio")
        self._tabs.addTab(self._wrap_scroll(self._tab_briefing()), "Briefing")
        self._tabs.addTab(self._wrap_scroll(self._tab_apikeys()), "API Keys")
        self._tabs.addTab(self._wrap_scroll(self._tab_general()), "General")
        body_lay.addWidget(self._tabs)
        root.addWidget(body, 1)

        footer = QWidget()
        footer.setObjectName("dialogFooter")
        footer.setFixedHeight(58)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(18, 0, 18, 0)
        fl.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("secondaryBtn")
        save_btn = QPushButton("Save && Apply")
        save_btn.setObjectName("primaryBtn")
        cancel_btn.clicked.connect(self.reject)
        save_btn.clicked.connect(self._save_and_apply)
        fl.addWidget(cancel_btn)
        fl.addSpacing(8)
        fl.addWidget(save_btn)
        root.addWidget(footer)

    def _wrap_scroll(self, content: QWidget) -> QScrollArea:
        content.setStyleSheet(f"background-color: {PALETTE['bg_rail']};")
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.viewport().setStyleSheet(f"background-color: {PALETTE['bg_rail']};")
        sc.setWidget(content)
        return sc

    # ── Tab 1: AI & Models ──────────────────────────────────
    def _tab_ai(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        ai = self._cfg.get("ai", {})

        lay.addWidget(self._section("ROUTING BEHAVIOR"))
        self._routing_combo = QComboBox()
        self._routing_combo.addItem("Smart Auto-Routing (recommended)", "smart")
        self._routing_combo.addItem("Manual Pin (always use selected engine)", "manual")
        idx = 0 if ai.get("routing_mode", "smart") == "smart" else 1
        self._routing_combo.setCurrentIndex(idx)
        lay.addWidget(self._row("Routing mode", self._routing_combo))

        self._engine_combo = QComboBox()
        self._engine_combo.addItems(["groq", "gemini", "ollama"])
        self._engine_combo.setCurrentText(ai.get("default_engine", "groq"))
        lay.addWidget(self._row("Preferred engine", self._engine_combo))

        lay.addWidget(self._divider())
        lay.addWidget(self._section("MODEL SELECTION"))

        self._groq_model = QLineEdit(ai.get("groq_model", GROQ_MODEL))
        self._groq_intent_model = QLineEdit(ai.get("groq_intent_model", GROQ_INTENT_MODEL))
        self._gemini_model = QLineEdit(ai.get("gemini_model", GEMINI_MODEL))
        self._ollama_model = QLineEdit(ai.get("ollama_model", OLLAMA_MODEL))

        lay.addWidget(self._row("Groq chat model", self._groq_model))
        lay.addWidget(self._row("Groq intent model", self._groq_intent_model))
        lay.addWidget(self._row("Gemini model", self._gemini_model))
        lay.addWidget(self._row("Ollama local model", self._ollama_model))

        note = QLabel("All AI routing and model changes take effect immediately on next command.")
        note.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px;")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch()
        return w

    # ── Tab 2: Voice & Audio ────────────────────────────────
    def _tab_voice(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        v = self._cfg.get("voice", {})

        lay.addWidget(self._section("LANGUAGE & RESPONSES"))
        self._lang_combo = QComboBox()
        self._lang_combo.addItem("English", "en")
        self._lang_combo.addItem("Hindi (Romanized)", "hi")
        self._lang_combo.addItem("Marathi (Romanized)", "mr")
        lang_idx = max(0, self._lang_combo.findData(v.get("language", "en")))
        self._lang_combo.setCurrentIndex(lang_idx)
        lay.addWidget(self._row("Response language", self._lang_combo))

        self._speak_typed_cb = QCheckBox("Speak typed UI responses aloud (voice commands always speak)")
        self._speak_typed_cb.setChecked(bool(v.get("speak_typed_responses", False)))
        lay.addWidget(self._speak_typed_cb)

        lay.addWidget(self._divider())
        lay.addWidget(self._section("MICROPHONE & HOTKEY"))

        self._mic_combo = QComboBox()
        self._mic_combo.addItem("System Default Microphone", None)
        try:
            from core.voice import list_input_devices
            for dev_idx, dev_name in list_input_devices():
                self._mic_combo.addItem(f"[{dev_idx}] {dev_name}", dev_idx)
        except Exception:
            pass
        saved_mic = v.get("mic_device_index", None)
        mic_pos = self._mic_combo.findData(saved_mic)
        self._mic_combo.setCurrentIndex(mic_pos if mic_pos >= 0 else 0)
        lay.addWidget(self._row("Input device", self._mic_combo))

        self._ptt_combo = QComboBox()
        self._ptt_combo.addItems(["Ctrl+Space", "Alt+Space", "F8", "F9"])
        self._ptt_combo.setCurrentText(v.get("ptt_hotkey", "Ctrl+Space"))
        lay.addWidget(self._row("Push-to-Talk hotkey", self._ptt_combo))

        self._active_win_combo = QComboBox()
        for secs, label in [(60, "1 minute"), (180, "3 minutes"), (300, "5 minutes"), (600, "10 minutes")]:
            self._active_win_combo.addItem(label, secs)
        win_idx = max(0, self._active_win_combo.findData(int(v.get("active_duration_secs", 300))))
        self._active_win_combo.setCurrentIndex(win_idx)
        lay.addWidget(self._row("Active auto-sleep", self._active_win_combo))

        lay.addWidget(self._divider())
        lay.addWidget(self._section("SPEECH RECOGNITION & TTS"))

        self._stt_mode_combo = QComboBox()
        for val, label in [
            ("smart", "Cloud Smart (Groq large-v3 -> Gemini 3 Flash -> Moonshine)"),
            ("local_first", "Local Fast First (Moonshine -> Groq -> Gemini)"),
            ("offline", "Offline Only (Moonshine / Whisper)"),
        ]:
            self._stt_mode_combo.addItem(label, val)
        stt_idx = max(0, self._stt_mode_combo.findData(str(v.get("stt_mode", "smart"))))
        self._stt_mode_combo.setCurrentIndex(stt_idx)
        lay.addWidget(self._row("STT pipeline", self._stt_mode_combo))

        self._vad_cb = QCheckBox("Use neural Silero VAD speech gate (blocks noise and clipping)")
        self._vad_cb.setChecked(bool(v.get("vad_enabled", True)))
        lay.addWidget(self._row("Neural Silero VAD", self._vad_cb))

        self._whisper_combo = QComboBox()
        self._whisper_combo.addItems(["tiny.en", "base.en", "small.en", "medium.en"])
        self._whisper_combo.setCurrentText(v.get("whisper_model", "small.en"))
        lay.addWidget(self._row("Local Whisper backup", self._whisper_combo))

        self._nova_tts_combo = QComboBox()
        self._nova_tts_combo.addItem("Edge Neural (Natural Male, Default)", "edge")
        self._nova_tts_combo.addItem("Kokoro ONNX (Local Offline)", "kokoro")
        nt_idx = max(0, self._nova_tts_combo.findData(str(v.get("nova_tts_engine", "edge"))))
        self._nova_tts_combo.setCurrentIndex(nt_idx)
        lay.addWidget(self._row("NOVA voice engine", self._nova_tts_combo))

        self._nova_edge_combo = QComboBox()
        for vid, label in [
            ("en-US-AndrewNeural", "Andrew — Warm Natural Male (en-US)"),
            ("en-US-SteffanNeural", "Steffan — Crisp Clear Male (en-US)"),
            ("en-IN-PrabhatNeural", "Prabhat — Indian English Male (en-IN)"),
            ("en-US-BrianNeural", "Brian — Steady Male (en-US)"),
            ("en-GB-RyanNeural", "Ryan — British Male (en-GB)"),
            ("en-US-AndrewMultilingualNeural", "Andrew Multilingual (High Expressiveness)"),
        ]:
            self._nova_edge_combo.addItem(label, vid)
        ne_idx = max(0, self._nova_edge_combo.findData(str(v.get("nova_edge_voice", "en-US-AndrewNeural"))))
        self._nova_edge_combo.setCurrentIndex(ne_idx)
        lay.addWidget(self._row("NOVA Edge voice", self._nova_edge_combo))

        self._nova_kokoro_combo = QComboBox()
        for vid, label in [
            ("am_michael+am_fenrir", "Michael + Fenrir Blend (Warm Offline)"),
            ("am_michael", "Michael — Smooth Conversational (en-US)"),
            ("am_fenrir", "Fenrir — Deep Expressive (en-US)"),
            ("am_puck", "Puck — Bright Energetic (en-US)"),
            ("bm_fable", "Fable — Expressive British (en-GB)"),
            ("bm_george", "George — Classic British (en-GB)"),
        ]:
            self._nova_kokoro_combo.addItem(label, vid)
        nk_idx = max(0, self._nova_kokoro_combo.findData(str(v.get("nova_kokoro_voice", "am_michael+am_fenrir"))))
        self._nova_kokoro_combo.setCurrentIndex(nk_idx)
        lay.addWidget(self._row("NOVA Kokoro voice", self._nova_kokoro_combo))

        self._sora_tts_combo = QComboBox()
        self._sora_tts_combo.addItem("Kokoro ONNX (af_heart, Default)", "kokoro")
        self._sora_tts_combo.addItem("Edge Neural (Ava / Aria)", "edge")
        st_idx = max(0, self._sora_tts_combo.findData(str(v.get("sora_tts_engine", "kokoro"))))
        self._sora_tts_combo.setCurrentIndex(st_idx)
        lay.addWidget(self._row("SORA voice engine", self._sora_tts_combo))

        # Sensitivity slider
        sens_row = QHBoxLayout()
        self._threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self._threshold_slider.setRange(200, 2000)
        self._threshold_slider.setValue(int(v.get("energy_threshold", 600)))
        self._threshold_label = QLabel(str(self._threshold_slider.value()))
        self._threshold_label.setObjectName("monoValue")
        self._threshold_label.setFixedWidth(48)
        self._threshold_slider.valueChanged.connect(lambda val: self._threshold_label.setText(str(val)))
        sens_row.addWidget(self._threshold_slider)
        sens_row.addWidget(self._threshold_label)
        sens_wrap = QWidget()
        sens_wrap.setLayout(sens_row)
        lay.addWidget(self._row("Mic sensitivity", sens_wrap))

        # TTS Speed slider (80..150 -> 0.80..1.50)
        spd_row = QHBoxLayout()
        self._tts_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self._tts_speed_slider.setRange(80, 150)
        self._tts_speed_slider.setValue(int(round(float(v.get("tts_speed", 1.05)) * 100)))
        self._tts_speed_label = QLabel(f"{self._tts_speed_slider.value() / 100:.2f}x")
        self._tts_speed_label.setObjectName("monoValue")
        self._tts_speed_label.setFixedWidth(48)
        self._tts_speed_slider.valueChanged.connect(lambda val: self._tts_speed_label.setText(f"{val / 100:.2f}x"))
        spd_row.addWidget(self._tts_speed_slider)
        spd_row.addWidget(self._tts_speed_label)
        spd_wrap = QWidget()
        spd_wrap.setLayout(spd_row)
        lay.addWidget(self._row("Voice speed", spd_wrap))

        lay.addWidget(self._divider())
        lay.addWidget(self._section("HANDS-FREE & MINI HUD"))

        self._earcons_cb = QCheckBox("Play subtle audio chimes (wake, ok, dictate, confirm)")
        self._earcons_cb.setChecked(bool(v.get("earcons_enabled", True)))
        lay.addWidget(self._row("Audio earcons", self._earcons_cb))

        self._hud_mode_combo = QComboBox()
        for val, label in [
            ("auto", "Auto (show when N.O.V.A is unfocused & active)"),
            ("always", "Always visible"),
            ("off", "Off (manual toggle only)"),
        ]:
            self._hud_mode_combo.addItem(label, val)
        hud_idx = max(0, self._hud_mode_combo.findData(str(v.get("floating_hud_mode", "auto"))))
        self._hud_mode_combo.setCurrentIndex(hud_idx)
        lay.addWidget(self._row("Floating Mini HUD", self._hud_mode_combo))

        self._barge_in_cb = QCheckBox("Interrupt assistant speech by talking over playback")
        self._barge_in_cb.setChecked(bool(v.get("barge_in_enabled", True)))
        lay.addWidget(self._row("Voice barge-in", self._barge_in_cb))

        self._followup_combo = QComboBox()
        for secs, label in [(0, "Disabled"), (5, "5 seconds"), (8, "8 seconds (recommended)"), (12, "12 seconds")]:
            self._followup_combo.addItem(label, secs)
        fu_idx = max(0, self._followup_combo.findData(int(v.get("followup_window_secs", 8))))
        self._followup_combo.setCurrentIndex(fu_idx)
        lay.addWidget(self._row("Hot follow-up", self._followup_combo))

        lay.addStretch()
        return w

    # ── Tab 3: Briefing & Location ──────────────────────────
    def _tab_briefing(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        b = self._cfg.get("briefing", {})
        g = self._cfg.get("general", {})

        lay.addWidget(self._section("DAILY BRIEFING SCHEDULE"))
        t_str = b.get("time", "08:00")
        try:
            h, m = map(int, t_str.split(":"))
        except Exception:
            h, m = 8, 0
        self._briefing_time = QTimeEdit()
        self._briefing_time.setTime(QTime(h, m))
        self._briefing_time.setDisplayFormat("HH:mm")
        self._briefing_time.setFixedWidth(90)
        lay.addWidget(self._row("Trigger time (24h)", self._briefing_time))

        self._city_input = QLineEdit(g.get("city", ""))
        self._city_input.setPlaceholderText("Auto-detect via IP if blank (e.g. Mumbai)")
        lay.addWidget(self._row("Weather city override", self._city_input))

        lay.addWidget(self._divider())
        lay.addWidget(self._section("INCLUDED SECTIONS"))
        self._brief_weather = QCheckBox("Weather forecast")
        self._brief_calendar = QCheckBox("Calendar events")
        self._brief_todo = QCheckBox("To-do list")
        self._brief_news = QCheckBox("Top news headlines")

        self._brief_weather.setChecked(bool(b.get("weather", True)))
        self._brief_calendar.setChecked(bool(b.get("calendar", True)))
        self._brief_todo.setChecked(bool(b.get("todo", True)))
        self._brief_news.setChecked(bool(b.get("news", False)))

        for cb in (self._brief_weather, self._brief_calendar, self._brief_todo, self._brief_news):
            lay.addWidget(cb)

        lay.addStretch()
        return w

    # ── Tab 4: API Keys ─────────────────────────────────────
    def _tab_apikeys(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(12)

        from config.settings import (
            GEMINI_API_KEY, GROQ_API_KEY, NEWS_API_KEY,
            SPOTIFY_CLIENT_ID, WEATHER_API_KEY,
        )

        keys = [
            ("Gemini API", GEMINI_API_KEY),
            ("Groq API", GROQ_API_KEY),
            ("OpenWeatherMap", WEATHER_API_KEY),
            ("GNews", NEWS_API_KEY),
            ("Spotify Client", SPOTIFY_CLIENT_ID),
        ]

        lay.addWidget(self._section("CONFIGURED KEYS"))
        for name, value in keys:
            row = QHBoxLayout()
            ok = bool(value)
            dot = QLabel("●" if ok else "○")
            dot.setFixedWidth(18)
            dot.setStyleSheet(f"color:{PALETTE['success'] if ok else PALETTE['danger']}; font-size:13px;")
            lbl = QLabel(name)
            lbl.setFixedWidth(160)
            masked = ("*" * 8 + value[-4:]) if len(value) > 4 else ("Not set" if not value else value)
            val = QLabel(masked)
            val.setStyleSheet(f"color:{PALETTE['text_muted']}; font-family:'Cascadia Mono','Consolas',monospace; font-size:11px;")
            row.addWidget(dot)
            row.addWidget(lbl)
            row.addWidget(val, 1)
            lay.addLayout(row)

        lay.addWidget(self._divider())
        env_btn = QPushButton("Open .env in Editor")
        env_btn.setObjectName("secondaryBtn")
        env_btn.clicked.connect(self._open_env)
        lay.addWidget(env_btn)

        note = QLabel("Edit .env and restart N.O.V.A to apply new API keys.")
        note.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px;")
        lay.addWidget(note)
        lay.addStretch()
        return w

    # ── Tab 5: General ──────────────────────────────────────
    def _tab_general(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(14)

        lay.addWidget(self._section("WINDOW & STARTUP"))
        self._minimize_tray = QCheckBox("Minimize to system tray when window is closed")
        self._minimize_tray.setChecked(bool(self._cfg.get("general", {}).get("minimize_to_tray", True)))
        lay.addWidget(self._minimize_tray)

        from config.autostart import is_enabled as _autostart_on
        self._autostart_cb = QCheckBox("Launch N.O.V.A automatically when Windows starts")
        try:
            self._autostart_cb.setChecked(_autostart_on())
        except Exception:
            self._autostart_cb.setChecked(False)
        lay.addWidget(self._autostart_cb)

        self._clip_hist_cb = QCheckBox("Record clipboard history ring (up to 15 copied items — opt-in)")
        self._clip_hist_cb.setChecked(bool(self._cfg.get("general", {}).get("clipboard_history_enabled", False)))
        lay.addWidget(self._clip_hist_cb)

        lay.addWidget(self._divider())
        lay.addWidget(self._section("SYSTEM INFO"))
        for label, value in [
            ("Version", f"N.O.V.A v{APP_VERSION}"),
            ("Python", sys.version.split()[0]),
            ("Log directory", str(BASE_DIR / "logs")),
        ]:
            row = QHBoxLayout()
            lbl = QLabel(label)
            lbl.setFixedWidth(120)
            lbl.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:11px;")
            val = QLabel(value)
            val.setObjectName("monoValue")
            row.addWidget(lbl)
            row.addWidget(val, 1)
            lay.addLayout(row)

        open_log_btn = QPushButton("Open Latest Log File")
        open_log_btn.setObjectName("secondaryBtn")
        open_log_btn.clicked.connect(self._open_latest_log)
        lay.addWidget(open_log_btn)

        lay.addWidget(self._divider())
        lay.addWidget(self._section("CONVERSATION DATA"))
        try:
            from core.conversation_log import get_stats
            stats = get_stats()
            hist_text = f"{stats['total']} messages stored in SQLite (WAL)"
        except Exception:
            hist_text = "No conversation data yet."
        self._hist_lbl = QLabel(hist_text)
        self._hist_lbl.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:11px;")
        lay.addWidget(self._hist_lbl)

        clear_btn = QPushButton("Clear All Conversation History")
        clear_btn.setObjectName("dangerBtn")
        clear_btn.clicked.connect(self._clear_history)
        lay.addWidget(clear_btn)

        lay.addStretch()
        return w

    # ── Save & Apply ────────────────────────────────────────
    def _save_and_apply(self) -> None:
        from config import user_config as uc

        old_mic = self._cfg.get("voice", {}).get("mic_device_index")
        new_mic = self._mic_combo.currentData()

        t = self._briefing_time.time()
        time_str = f"{t.hour():02d}:{t.minute():02d}"

        new_cfg = {
            "ai": {
                "routing_mode":      self._routing_combo.currentData(),
                "default_engine":    self._engine_combo.currentText(),
                "groq_model":        self._groq_model.text().strip() or GROQ_MODEL,
                "groq_intent_model": self._groq_intent_model.text().strip() or GROQ_INTENT_MODEL,
                "groq_vision_model": self._cfg.get("ai", {}).get("groq_vision_model", ""),
                "gemini_model":      self._gemini_model.text().strip() or GEMINI_MODEL,
                "ollama_model":      self._ollama_model.text().strip() or OLLAMA_MODEL,
            },
            "voice": {
                "language":              self._lang_combo.currentData(),
                "stt_mode":              self._stt_mode_combo.currentData(),
                "groq_stt_model":        self._cfg.get("voice", {}).get("groq_stt_model", "whisper-large-v3"),
                "gemini_stt_model":      self._cfg.get("voice", {}).get("gemini_stt_model", "gemini-3-flash-preview"),
                "moonshine_arch":        self._cfg.get("voice", {}).get("moonshine_arch", "medium-streaming"),
                "vad_enabled":           self._vad_cb.isChecked(),
                "whisper_model":         self._whisper_combo.currentText(),
                "nova_tts_engine":       self._nova_tts_combo.currentData(),
                "sora_tts_engine":       self._sora_tts_combo.currentData(),
                "nova_edge_voice":       self._nova_edge_combo.currentData(),
                "nova_kokoro_voice":     self._nova_kokoro_combo.currentData(),
                "sora_kokoro_voice":     self._cfg.get("voice", {}).get("sora_kokoro_voice", "af_heart"),
                "sora_edge_voice":       self._cfg.get("voice", {}).get("sora_edge_voice", "en-US-AvaNeural"),
                "energy_threshold":      self._threshold_slider.value(),
                "mic_device_index":      new_mic,
                "tts_speed":             round(self._tts_speed_slider.value() / 100.0, 2),
                "speak_typed_responses": self._speak_typed_cb.isChecked(),
                "ptt_hotkey":            self._ptt_combo.currentText(),
                "active_duration_secs":  self._active_win_combo.currentData(),
                "earcons_enabled":       self._earcons_cb.isChecked(),
                "floating_hud_mode":     self._hud_mode_combo.currentData(),
                "barge_in_enabled":      self._barge_in_cb.isChecked(),
                "followup_window_secs":  self._followup_combo.currentData(),
            },
            "briefing": {
                "time":     time_str,
                "weather":  self._brief_weather.isChecked(),
                "calendar": self._brief_calendar.isChecked(),
                "todo":     self._brief_todo.isChecked(),
                "news":     self._brief_news.isChecked(),
            },
            "general": {
                "minimize_to_tray":          self._minimize_tray.isChecked(),
                "city":                      self._city_input.text().strip(),
                "clipboard_history_enabled": self._clip_hist_cb.isChecked(),
            },
        }

        uc.save(new_cfg)
        uc.apply_routing_mode(new_cfg["ai"]["routing_mode"])
        uc.apply_engine(
            new_cfg["ai"]["default_engine"],
            manual=(new_cfg["ai"]["routing_mode"] == "manual"),
        )
        uc.apply_language(new_cfg["voice"]["language"])
        uc.apply_energy_threshold(new_cfg["voice"]["energy_threshold"])
        uc.apply_briefing_time(time_str)
        uc.apply_briefing_config(new_cfg)
        uc.apply_clipboard_history(new_cfg["general"]["clipboard_history_enabled"])

        if old_mic != new_mic:
            try:
                from core.voice import restart_audio_stream
                restart_audio_stream()
            except Exception:
                pass

        try:
            from config.autostart import enable as _en, disable as _dis
            _en() if self._autostart_cb.isChecked() else _dis()
        except Exception:
            pass

        self.settings_applied.emit(new_cfg)
        self.accept()

    # ── Helpers ─────────────────────────────────────────────
    def _section(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("sectionHeader")
        return lbl

    def _divider(self) -> QFrame:
        f = QFrame()
        f.setFrameShape(QFrame.Shape.HLine)
        f.setStyleSheet(f"background:{PALETTE['border_soft']}; max-height:1px; border:none;")
        return f

    def _row(self, label: str, widget: QWidget) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel(label)
        lbl.setFixedWidth(190)
        lbl.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:12px;")
        lay.addWidget(lbl)
        lay.addWidget(widget, 1)
        return w

    def _open_env(self) -> None:
        env_path = BASE_DIR / ".env"
        if not env_path.exists():
            env_path.write_text("# NOVA environment variables\n", encoding="utf-8")
        os.startfile(str(env_path))

    def _open_latest_log(self) -> None:
        log_dir = BASE_DIR / "logs"
        logs = sorted(log_dir.glob("session_*.log"))
        if logs:
            os.startfile(str(logs[-1]))

    def _clear_history(self) -> None:
        try:
            from core.conversation_log import clear_all
            count = clear_all()
        except Exception:
            count = 0
        self._hist_lbl.setText(f"Cleared {count} stored messages.")
