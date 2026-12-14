# ui/main_window.py
"""
N.O.V.A Command Center Window:
  - Left Rail: Persona toggle (NOVA/SORA), Live state & active countdown, Smart/Pinned Engine controls, Off-thread SystemMonitor
  - Center Stage: Compact/Expandable Audio-Reactive Orb + Waveform, Hybrid Rich Conversation Stream, History-aware Composer
  - Right Workspace Drawer: Live interactive Tasks & Reminders, Journal, Memory & File Context, Macros, and Perf Telemetry
"""
import ctypes
from ctypes import wintypes
import datetime
from pathlib import Path
import threading

from PyQt6.QtCore import QAbstractNativeEventFilter, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from actions.dictation import is_dictating, start_dictation, stop_dictation
from config import user_config
from config.settings import APP_VERSION, UI_HEIGHT, UI_TITLE, UI_WIDTH
from core import confirm
from core.command_router import submit_command
from core.engine import (
    Engine,
    get_assistant,
    get_engine,
    get_routing_mode,
    set_assistant,
    set_engine,
    set_routing_mode,
)
from core.logger import log
from core.voice import (
    NovaState,
    VoiceState,
    get_active_remaining,
    get_nova_state,
    is_muted,
    on as voice_on,
    set_muted,
    speak,
    speak_nova,
    speak_sora,
    stop_speaking,
    trigger_ptt,
)
from ui.floating_hud import FloatingHUD
from ui.styles import PALETTE, accent_for, build_stylesheet, rgba, vector_icon
from ui.widgets import CircularVisualizer, MessageCard, SystemMonitor, WaveformBar
from ui.workspace_drawer import WorkspaceDrawer


# ── Windows Global Push-to-Talk Hotkey Filter ───────────────
_WM_HOTKEY = 0x0312
_MOD_CONTROL = 0x0002
_MOD_ALT = 0x0001
_HOTKEY_ID = 0x4E56

_HOTKEY_MAP = {
    "Ctrl+Space": (_MOD_CONTROL, 0x20),
    "Alt+Space":  (_MOD_ALT, 0x20),
    "F8":         (0, 0x77),
    "F9":         (0, 0x78),
}


class _GlobalHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_trigger):
        super().__init__()
        self._on_trigger = on_trigger

    def nativeEventFilter(self, eventType, message):
        try:
            if eventType == b"windows_generic_MSG":
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == _WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    self._on_trigger()
                    return True, 0
        except Exception:
            pass
        return False, 0


# ── Composer Input with Up/Down Command History ────────────
class CommandLineEdit(QLineEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._history: list[str] = []
        self._hist_idx: int = -1

    def record(self, text: str) -> None:
        if text and (not self._history or self._history[-1] != text):
            self._history.append(text)
            if len(self._history) > 50:
                self._history.pop(0)
        self._hist_idx = -1

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Up and self._history:
            if self._hist_idx == -1:
                self._hist_idx = len(self._history) - 1
            elif self._hist_idx > 0:
                self._hist_idx -= 1
            self.setText(self._history[self._hist_idx])
            return
        if event.key() == Qt.Key.Key_Down and self._history:
            if self._hist_idx != -1:
                self._hist_idx += 1
                if self._hist_idx >= len(self._history):
                    self._hist_idx = -1
                    self.clear()
                else:
                    self.setText(self._history[self._hist_idx])
            return
        super().keyPressEvent(event)


class NovaWindow(QMainWindow):
    sig_log          = pyqtSignal(str, str)
    sig_state        = pyqtSignal(str)
    sig_transcript   = pyqtSignal(dict)
    sig_response     = pyqtSignal(dict)
    sig_nova_mode    = pyqtSignal(str)
    sig_audio_level  = pyqtSignal(float)
    sig_open_settings   = pyqtSignal()
    sig_shutdown        = pyqtSignal()
    sig_reminder_due    = pyqtSignal(dict)
    sig_dictation_state = pyqtSignal(dict)
    sig_confirm_request = pyqtSignal(dict)
    sig_confirm_cleared = pyqtSignal(dict)
    sig_followup_state  = pyqtSignal(bool)
    sig_focus_state     = pyqtSignal(dict)
    sig_meeting_alert   = pyqtSignal(dict)
    sig_clipboard_ring  = pyqtSignal(list)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(UI_TITLE)
        self.resize(max(UI_WIDTH, 1360), max(UI_HEIGHT, 840))
        self.setMinimumSize(1160, 720)

        self._tray = None
        self._hud = None
        self._hud_manual: bool | None = None
        self._dictating = False
        self._focus_active = False
        self._active_confirm_id = ""
        self._msg_count = 0
        self._orb_compact = False
        self._hotkey_filter = None
        self._ptt_shortcut = None
        self._last_greet_hour = -1

        from core.voice import get_state
        self._current_voice_state = get_state()
        self._build_ui()
        self._build_hud()
        self._apply_persona_theme(get_assistant())
        self._on_state(self._current_voice_state)
        self._start_timers()
        self._connect_signals()
        self._register_voice_callbacks()
        self._setup_hotkeys()
        app = QApplication.instance()
        if app is not None:
            app.focusWindowChanged.connect(lambda _w: self._sync_hud_visibility())

        from actions.reminder import on_reminder_due
        on_reminder_due(lambda rem: self.sig_reminder_due.emit(rem))

    def attach_tray(self, tray) -> None:
        self._tray = tray

    # ── UI Construction ─────────────────────────────────────
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralWidget")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)
        body_lay.addWidget(self._build_left_rail())

        right_col = QWidget()
        rc_lay = QVBoxLayout(right_col)
        rc_lay.setContentsMargins(0, 0, 0, 0)
        rc_lay.setSpacing(0)
        rc_lay.addWidget(self._build_topbar())

        mid = QWidget()
        mid_lay = QHBoxLayout(mid)
        mid_lay.setContentsMargins(0, 0, 0, 0)
        mid_lay.setSpacing(0)
        mid_lay.addWidget(self._build_center(), 1)

        self._drawer = WorkspaceDrawer()
        self._drawer.request_command.connect(self._submit_text_command)
        self._drawer.request_upload.connect(self._on_upload)
        self._drawer.request_clear_file.connect(self._on_clear_file)
        mid_lay.addWidget(self._drawer)

        rc_lay.addWidget(mid, 1)
        body_lay.addWidget(right_col, 1)
        outer.addWidget(body, 1)
        outer.addWidget(self._build_bottombar())

    # ── Left Rail ───────────────────────────────────────────
    def _build_left_rail(self) -> QWidget:
        p = QWidget()
        p.setObjectName("leftPanel")
        p.setFixedWidth(268)
        lay = QVBoxLayout(p)
        lay.setContentsMargins(16, 16, 16, 14)
        lay.setSpacing(12)

        # Brand
        header = QHBoxLayout()
        header.setSpacing(10)
        badge = QFrame()
        badge.setFixedSize(40, 40)
        badge.setStyleSheet(
            f"background-color:{rgba(PALETTE['nova'], 0.12)}; border:1px solid {rgba(PALETTE['nova'], 0.45)}; border-radius:10px;"
        )
        bl = QVBoxLayout(badge)
        bl.setContentsMargins(0, 0, 0, 0)
        b_lbl = QLabel("N")
        b_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b_lbl.setStyleSheet(f"color:{PALETTE['nova']}; font-size:17px; font-weight:800;")
        bl.addWidget(b_lbl)
        self._brand_badge = badge
        self._brand_glyph = b_lbl

        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        t1 = QLabel("N.O.V.A")
        t1.setObjectName("brandTitle")
        t2 = QLabel("NEURAL OPERATIVE ASSISTANT")
        t2.setObjectName("brandSubtitle")
        t_col.addWidget(t1)
        t_col.addWidget(t2)
        header.addWidget(badge)
        header.addLayout(t_col)
        header.addStretch()
        lay.addLayout(header)

        # Voice State + Active Countdown
        lay.addWidget(self._section_label("VOICE STATE"))
        state_box = QFrame()
        state_box.setObjectName("drawerCard")
        sb_lay = QVBoxLayout(state_box)
        sb_lay.setContentsMargins(10, 8, 10, 8)
        sb_lay.setSpacing(3)
        self._state_lbl = QLabel("LISTENING")
        self._state_lbl.setStyleSheet(f"color:{PALETTE['nova']}; font-size:15px; font-weight:800; letter-spacing:1px;")
        self._state_sub = QLabel("Active — 5:00 remaining")
        self._state_sub.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:10.5px;")
        sb_lay.addWidget(self._state_lbl)
        sb_lay.addWidget(self._state_sub)
        lay.addWidget(state_box)

        # AI Engine & Smart Routing
        eng_head = QHBoxLayout()
        eng_head.addWidget(self._section_label("AI ENGINE"))
        eng_head.addStretch()
        self._route_pill = QPushButton("SMART AUTO")
        self._route_pill.setFixedHeight(22)
        self._route_pill.setToolTip("Toggle between Smart Auto-Routing and Manual Pinning")
        self._route_pill.clicked.connect(self._toggle_routing_mode)
        eng_head.addWidget(self._route_pill)
        lay.addLayout(eng_head)

        self._btn_gemini = self._eng_btn("GEMINI 2.5 FLASH", Engine.GEMINI)
        self._btn_groq = self._eng_btn("GROQ FAST", Engine.GROQ)
        self._btn_ollama = self._eng_btn("OLLAMA LOCAL", Engine.OLLAMA)
        lay.addWidget(self._btn_groq)
        lay.addWidget(self._btn_gemini)
        lay.addWidget(self._btn_ollama)
        self._refresh_engine_btns()

        lay.addWidget(self._divider())

        # Navigation
        self._nav_chat = self._nav_item("Chat Focus", "chat")
        self._nav_files = self._nav_item("Upload File", "folder")
        self._nav_history = self._nav_item("History Search", "history")
        self._nav_settings = self._nav_item("Settings", "settings")
        self._nav_chat.clicked.connect(lambda: self._cmd.setFocus())
        self._nav_files.clicked.connect(self._on_upload)
        self._nav_history.clicked.connect(self._open_history)
        self._nav_settings.clicked.connect(self._open_settings)
        for btn in (self._nav_chat, self._nav_files, self._nav_history, self._nav_settings):
            lay.addWidget(btn)

        lay.addWidget(self._divider())

        # System Telemetry (off-thread)
        lay.addWidget(self._section_label("SYSTEM TELEMETRY"))
        self._sys_mon = SystemMonitor()
        lay.addWidget(self._sys_mon)

        lay.addStretch()

        self._sora_btn = QPushButton("Switch to SORA")
        self._sora_btn.setObjectName("outlineBtn")
        self._sora_btn.setFixedHeight(34)
        self._sora_btn.clicked.connect(self._toggle_assistant)
        lay.addWidget(self._sora_btn)
        return p

    # ── Top Bar ─────────────────────────────────────────────
    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("topBar")
        bar.setFixedHeight(60)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(20, 0, 18, 0)
        lay.setSpacing(12)

        self._top_dot = QLabel("●")
        self._top_dot.setStyleSheet(f"color:{PALETTE['nova']}; font-size:12px;")
        lay.addWidget(self._top_dot)

        greet_col = QVBoxLayout()
        greet_col.setSpacing(1)
        self._greeting_lbl = QLabel("Ready.")
        self._greeting_lbl.setObjectName("greetingLabel")
        self._status_text = QLabel("Listening for voice or typed commands.")
        self._status_text.setObjectName("statusLabel")
        greet_col.addWidget(self._greeting_lbl)
        greet_col.addWidget(self._status_text)
        lay.addLayout(greet_col)
        lay.addStretch()

        time_col = QVBoxLayout()
        time_col.setSpacing(0)
        time_col.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._clock = QLabel("00:00:00")
        self._clock.setObjectName("clockLabel")
        self._clock.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._date = QLabel("—")
        self._date.setObjectName("dateLabel")
        self._date.setAlignment(Qt.AlignmentFlag.AlignRight)
        time_col.addWidget(self._clock)
        time_col.addWidget(self._date)
        lay.addLayout(time_col)

        self._hud_top_btn = QPushButton("Mini HUD")
        self._hud_top_btn.setObjectName("secondaryBtn")
        self._hud_top_btn.setFixedHeight(30)
        self._hud_top_btn.setToolTip("Show or hide the always-on-top Floating Mini HUD")
        self._hud_top_btn.clicked.connect(self._toggle_hud)
        lay.addWidget(self._hud_top_btn)

        brief_btn = self._icon_btn("sun", "Run Morning Briefing")
        brief_btn.clicked.connect(lambda: self._submit_text_command("morning briefing"))
        drawer_btn = self._icon_btn("chat", "Toggle Workspace Drawer")
        drawer_btn.clicked.connect(self._toggle_drawer)
        hist_btn = self._icon_btn("history", "Conversation History")
        hist_btn.clicked.connect(self._open_history)
        sett_btn = self._icon_btn("settings", "Settings")
        sett_btn.clicked.connect(self._open_settings)
        fs_btn = self._icon_btn("fullscreen", "Fullscreen (F11)")
        fs_btn.clicked.connect(self._toggle_fs)

        for b in (brief_btn, drawer_btn, hist_btn, sett_btn, fs_btn):
            lay.addWidget(b)
        return bar

    # ── Center Stage (Orb + Conversation Stream + Composer) ─
    def _build_center(self) -> QWidget:
        p = QWidget()
        p.setObjectName("centerPanel")
        lay = QVBoxLayout(p)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(10)

        # Interactive Orb + Voice Controls Card
        orb_card = QFrame()
        orb_card.setObjectName("drawerCard")
        orb_lay = QVBoxLayout(orb_card)
        orb_lay.setContentsMargins(14, 10, 14, 10)
        orb_lay.setSpacing(6)

        orb_top = QHBoxLayout()
        self._vis = CircularVisualizer()
        orb_top.addWidget(self._vis, 1)

        # Compact toggle button in corner of orb panel
        self._orb_size_btn = QPushButton("Compact")
        self._orb_size_btn.setObjectName("secondaryBtn")
        self._orb_size_btn.setFixedHeight(26)
        self._orb_size_btn.clicked.connect(self._toggle_orb_size)
        orb_top.addWidget(self._orb_size_btn, 0, Qt.AlignmentFlag.AlignTop)
        orb_lay.addLayout(orb_top)

        self._wave = WaveformBar()
        orb_lay.addWidget(self._wave)

        # Voice control strip
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)

        self._mic_btn = QPushButton("Mic Active (F4)")
        self._mic_btn.setIcon(vector_icon("mic", "#4ade80", 14))
        self._mic_btn.setObjectName("micPill")
        self._mic_btn.setFixedHeight(32)
        self._mic_btn.clicked.connect(self._on_mute)

        self._ptt_btn = QPushButton("PTT")
        self._ptt_btn.setIcon(vector_icon("bolt", PALETTE["nova"], 14))
        self._ptt_btn.setObjectName("primaryBtn")
        self._ptt_btn.setFixedHeight(32)
        self._ptt_btn.setToolTip("Push-to-Talk (Ctrl+Space)")
        self._ptt_btn.clicked.connect(trigger_ptt)

        self._stop_btn = QPushButton("Stop Speaking")
        self._stop_btn.setIcon(vector_icon("stop", PALETTE["warning"], 13))
        self._stop_btn.setObjectName("stopSpeakBtn")
        self._stop_btn.setFixedHeight(32)
        self._stop_btn.clicked.connect(stop_speaking)
        self._stop_btn.setVisible(False)

        self._dictate_btn = QPushButton("Dictate")
        self._dictate_btn.setIcon(vector_icon("chat", PALETTE["nova"], 13))
        self._dictate_btn.setObjectName("secondaryBtn")
        self._dictate_btn.setFixedHeight(32)
        self._dictate_btn.setToolTip("Type what you speak into any focused app ('send', 'new line', 'stop typing')")
        self._dictate_btn.clicked.connect(self._toggle_dictation)

        self._speak_typed_cb = QCheckBox("Speak typed replies")
        self._speak_typed_cb.setChecked(bool(user_config.get("voice.speak_typed_responses", False)))
        self._speak_typed_cb.toggled.connect(
            lambda checked: user_config.set_value("voice.speak_typed_responses", checked)
        )

        ctrl_row.addWidget(self._mic_btn)
        ctrl_row.addWidget(self._ptt_btn)
        ctrl_row.addWidget(self._stop_btn)
        ctrl_row.addWidget(self._dictate_btn)
        ctrl_row.addStretch()
        ctrl_row.addWidget(self._speak_typed_cb)
        orb_lay.addLayout(ctrl_row)
        lay.addWidget(orb_card)

        # Inline Confirmation Banner (Voice + UI dual confirmation gate)
        self._confirm_banner = QFrame()
        self._confirm_banner.setObjectName("confirmBanner")
        self._confirm_banner.setVisible(False)
        self._confirm_banner.setStyleSheet(
            f"#confirmBanner {{ background-color: {rgba(PALETTE['warning'], 0.12)}; "
            f"border: 1px solid {rgba(PALETTE['warning'], 0.55)}; border-radius: 10px; }}"
        )
        cb_lay = QHBoxLayout(self._confirm_banner)
        cb_lay.setContentsMargins(14, 10, 14, 10)
        cb_lay.setSpacing(10)
        cb_txt = QVBoxLayout()
        cb_txt.setSpacing(2)
        self._confirm_title = QLabel("CONFIRMATION REQUIRED")
        self._confirm_title.setStyleSheet(f"color:{PALETTE['warning']}; font-size:11px; font-weight:800;")
        self._confirm_detail = QLabel("")
        self._confirm_detail.setWordWrap(True)
        self._confirm_detail.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:12px;")
        cb_hint = QLabel("Say 'Confirm' / 'Cancel' by voice or choose below:")
        cb_hint.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:10px;")
        cb_txt.addWidget(self._confirm_title)
        cb_txt.addWidget(self._confirm_detail)
        cb_txt.addWidget(cb_hint)
        cb_lay.addLayout(cb_txt, 1)

        self._confirm_yes_btn = QPushButton("Confirm")
        self._confirm_yes_btn.setObjectName("primaryBtn")
        self._confirm_yes_btn.setFixedHeight(32)
        self._confirm_yes_btn.clicked.connect(lambda: confirm.resolve(True, self._active_confirm_id))
        self._confirm_no_btn = QPushButton("Cancel")
        self._confirm_no_btn.setObjectName("dangerBtn")
        self._confirm_no_btn.setFixedHeight(32)
        self._confirm_no_btn.clicked.connect(lambda: confirm.resolve(False, self._active_confirm_id))
        cb_lay.addWidget(self._confirm_yes_btn)
        cb_lay.addWidget(self._confirm_no_btn)
        lay.addWidget(self._confirm_banner)

        # Conversation Feed
        feed_head = QHBoxLayout()
        feed_lbl = self._section_label("CONVERSATION STREAM")
        self._msg_badge = QLabel("0 messages")
        self._msg_badge.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:10px;")
        clear_btn = QPushButton("Clear")
        clear_btn.setObjectName("secondaryBtn")
        clear_btn.setFixedHeight(24)
        clear_btn.clicked.connect(self._clear_log)
        feed_head.addWidget(feed_lbl)
        feed_head.addSpacing(8)
        feed_head.addWidget(self._msg_badge)
        feed_head.addStretch()
        feed_head.addWidget(clear_btn)
        lay.addLayout(feed_head)

        self._chat_scroll = QScrollArea()
        self._chat_scroll.setWidgetResizable(True)
        self._chat_container = QWidget()
        self._chat_lay = QVBoxLayout(self._chat_container)
        self._chat_lay.setContentsMargins(2, 4, 6, 4)
        self._chat_lay.setSpacing(8)
        self._chat_lay.addStretch()
        self._chat_scroll.setWidget(self._chat_container)
        lay.addWidget(self._chat_scroll, 1)

        # Attached File Chip (hidden until a file is loaded)
        self._file_chip = QFrame()
        self._file_chip.setObjectName("fileChip")
        self._file_chip.setVisible(False)
        fc_lay = QHBoxLayout(self._file_chip)
        fc_lay.setContentsMargins(10, 5, 8, 5)
        self._file_chip_lbl = QLabel("")
        self._file_chip_lbl.setStyleSheet(f"color:{PALETTE['nova']}; font-size:11px; font-weight:600;")
        fc_clear = QPushButton()
        fc_clear.setIcon(vector_icon("close", PALETTE["text_muted"], 12))
        fc_clear.setObjectName("iconButton")
        fc_clear.setFixedSize(20, 20)
        fc_clear.setToolTip("Detach file")
        fc_clear.clicked.connect(self._on_clear_file)
        fc_lay.addWidget(self._file_chip_lbl, 1)
        fc_lay.addWidget(fc_clear)
        lay.addWidget(self._file_chip)

        # Quick Actions Row
        qa_row = QHBoxLayout()
        qa_row.setSpacing(8)
        for label, fn in [
            ("System Summary", lambda: self._quick_summarize_system()),
            ("Check Weather", lambda: self._submit_text_command("what's the weather")),
            ("Clipboard", lambda: self._submit_text_command("see the clipboard")),
            ("Diagnostics", lambda: self._quick_run_diagnostics()),
        ]:
            b = QPushButton(label)
            b.setObjectName("quickAction")
            b.setFixedHeight(30)
            b.clicked.connect(fn)
            qa_row.addWidget(b)
        lay.addLayout(qa_row)

        # Composer Bar
        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        upload_icon_btn = self._icon_btn("folder", "Attach File (or drag & drop)")
        upload_icon_btn.setFixedSize(42, 42)
        upload_icon_btn.clicked.connect(self._on_upload)

        self._cmd = CommandLineEdit()
        self._cmd.setObjectName("commandInput")
        self._cmd.setPlaceholderText("Ask anything, give a command, or press Up for previous commands...")
        self._cmd.returnPressed.connect(self._on_send)

        self._send_btn = QPushButton()
        self._send_btn.setIcon(vector_icon("send", PALETTE["nova"], 16))
        self._send_btn.setObjectName("sendButton")
        self._send_btn.setFixedSize(46, 42)
        self._send_btn.clicked.connect(self._on_send)

        input_row.addWidget(upload_icon_btn)
        input_row.addWidget(self._cmd, 1)
        input_row.addWidget(self._send_btn)
        lay.addLayout(input_row)
        return p

    # ── Bottom Bar ──────────────────────────────────────────
    def _build_bottombar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("bottomBar")
        bar.setFixedHeight(30)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(18, 0, 18, 0)

        v_lbl = QLabel(f"N.O.V.A Core v{APP_VERSION}")
        v_lbl.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:10px;")
        self._bottom_mode_lbl = QLabel("Hybrid Voice/Chat")
        self._bottom_mode_lbl.setStyleSheet(f"color:{PALETTE['success']}; font-size:10px; font-weight:600;")

        lay.addWidget(v_lbl)
        lay.addSpacing(12)
        lay.addWidget(self._bottom_mode_lbl)
        lay.addStretch()

        ptt_hint = QLabel(f"PTT Hotkey: {user_config.get('voice.ptt_hotkey', 'Ctrl+Space')}   |   F4: Mute   |   F11: Fullscreen")
        ptt_hint.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:10px;")
        self._bottom_hint = ptt_hint
        lay.addWidget(ptt_hint)
        return bar

    # ── Widget Factories ────────────────────────────────────
    def _section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("sectionHeader")
        return lbl

    def _divider(self) -> QFrame:
        f = QFrame()
        f.setFrameShape(QFrame.Shape.HLine)
        f.setStyleSheet(f"background:{PALETTE['border_soft']}; max-height:1px; border:none;")
        return f

    def _icon_btn(self, icon_name: str, tooltip: str) -> QPushButton:
        btn = QPushButton()
        btn.setIcon(vector_icon(icon_name, PALETTE["text_muted"], 15))
        btn.setToolTip(tooltip)
        btn.setObjectName("iconButton")
        btn.setFixedSize(34, 34)
        return btn

    def _nav_item(self, text: str, icon_name: str) -> QPushButton:
        btn = QPushButton(f"  {text}")
        btn.setIcon(vector_icon(icon_name, PALETTE["text_muted"], 14))
        btn.setObjectName("navItem")
        btn.setFixedHeight(32)
        return btn

    def _eng_btn(self, label: str, engine_val: str) -> QPushButton:
        btn = QPushButton(label)
        btn.setFixedHeight(31)
        btn.clicked.connect(lambda _, e=engine_val: self._on_engine(e))
        return btn

    # ── Theme & State Updates ───────────────────────────────
    def _apply_persona_theme(self, assistant: str) -> None:
        asst = (assistant or "nova").lower()
        accent = accent_for(asst)
        self.setStyleSheet(build_stylesheet(asst))
        self._brand_badge.setStyleSheet(
            f"background-color:{rgba(accent, 0.12)}; border:1px solid {rgba(accent, 0.45)}; border-radius:10px;"
        )
        self._brand_glyph.setText("N" if asst == "nova" else "S")
        self._brand_glyph.setStyleSheet(f"color:{accent}; font-size:17px; font-weight:800;")
        self._ptt_btn.setIcon(vector_icon("bolt", accent, 14))
        self._send_btn.setIcon(vector_icon("send", accent, 16))
        self._vis.set_assistant(asst)
        self._wave.set_assistant(asst)
        self._drawer.set_assistant(asst)
        if not self._dictating:
            self._dictate_btn.setIcon(vector_icon("chat", accent, 13))
        if self._hud:
            self._hud.set_assistant(asst)
        self._sora_btn.setText("Switch to N.O.V.A" if asst == "sora" else "Switch to S.O.R.A")
        self._refresh_engine_btns()

    def _build_hud(self) -> None:
        self._hud = FloatingHUD()
        self._hud.ptt_requested.connect(trigger_ptt)
        self._hud.mute_requested.connect(self._on_mute)
        self._hud.stop_speaking_requested.connect(stop_speaking)
        self._hud.exit_dictation_requested.connect(lambda: stop_dictation(announce=True))
        self._hud.restore_window_requested.connect(self._restore_from_hud)
        self._hud.confirm_decision.connect(lambda ok, rid: confirm.resolve(ok, rid))
        self._sync_hud_visibility()

    def _restore_from_hud(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self._sync_hud_visibility()

    def _toggle_hud(self) -> None:
        if not self._hud:
            return
        currently_shown = self._hud.isVisible()
        self._hud_manual = not currently_shown
        self._sync_hud_visibility()

    def _toggle_dictation(self) -> None:
        if is_dictating():
            stop_dictation(announce=True)
        else:
            start_dictation()

    def _sync_hud_visibility(self) -> None:
        if not self._hud:
            return
        mode = str(user_config.get("voice.floating_hud_mode", "auto") or "auto").lower()
        app = QApplication.instance()
        active_win = app.activeWindow() if app else None
        main_has_focus = (
            active_win is not None
            and active_win is not self._hud
            and self.isVisible()
            and not self.isMinimized()
        )

        if self._active_confirm_id and not main_has_focus:
            should_show = True
        elif self._hud_manual is not None:
            should_show = self._hud_manual
        elif mode == "off":
            should_show = False
        elif mode == "always":
            should_show = True
        else:  # "auto"
            if main_has_focus:
                should_show = False
            else:
                should_show = bool(
                    self._dictating
                    or self._focus_active
                    or self._active_confirm_id
                    or self._current_voice_state in (VoiceState.LISTENING, VoiceState.THINKING, VoiceState.SPEAKING)
                )

        if should_show and not self._hud.isVisible():
            self._hud.ensure_positioned()
            self._hud.show()
        elif not should_show and self._hud.isVisible():
            self._hud.hide()

    def _refresh_engine_btns(self) -> None:
        eng = get_engine()
        mode = get_routing_mode()
        accent = accent_for(get_assistant())
        if mode == "smart":
            self._route_pill.setText("SMART AUTO")
            self._route_pill.setStyleSheet(
                f"background-color:{rgba(accent, 0.15)}; border:1px solid {rgba(accent, 0.48)}; border-radius:5px;"
                f"color:{accent}; font-size:9px; font-weight:700; padding:0 7px;"
            )
        else:
            self._route_pill.setText("PINNED")
            self._route_pill.setStyleSheet(
                f"background-color:{rgba(PALETTE['warning'], 0.15)}; border:1px solid {rgba(PALETTE['warning'], 0.48)}; border-radius:5px;"
                f"color:{PALETTE['warning']}; font-size:9px; font-weight:700; padding:0 7px;"
            )

        mapping = {Engine.GEMINI: self._btn_gemini, Engine.GROQ: self._btn_groq, Engine.OLLAMA: self._btn_ollama}
        for e, btn in mapping.items():
            btn.setObjectName("engineRowActive" if e == eng else "engineRow")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    # ── Signals & Timers ────────────────────────────────────
    def _connect_signals(self) -> None:
        self.sig_log.connect(lambda who, text: self._append_card(who, text))
        self.sig_state.connect(self._on_state)
        self.sig_transcript.connect(self._on_transcript_received)
        self.sig_response.connect(self._on_response_received)
        self.sig_nova_mode.connect(self._on_nova_mode_change)
        self.sig_audio_level.connect(self._on_audio_level)
        self.sig_open_settings.connect(self._open_settings)
        self.sig_shutdown.connect(self.force_quit)
        self.sig_reminder_due.connect(self._on_reminder_due)
        self.sig_dictation_state.connect(self._on_dictation_state)
        self.sig_confirm_request.connect(self._on_confirm_request)
        self.sig_confirm_cleared.connect(self._on_confirm_cleared)
        self.sig_followup_state.connect(self._on_followup_state)
        self.sig_focus_state.connect(self._on_focus_state)
        self.sig_meeting_alert.connect(self._on_meeting_alert)
        self.sig_clipboard_ring.connect(self._on_clipboard_ring)

    def _register_voice_callbacks(self) -> None:
        voice_on("state_change",      lambda s: self.sig_state.emit(s))
        voice_on("transcript",        lambda d: self.sig_transcript.emit(d))
        voice_on("response",          lambda d: self.sig_response.emit(d))
        voice_on("nova_state",        lambda s: self.sig_nova_mode.emit(s))
        voice_on("audio_level",       lambda lvl: self.sig_audio_level.emit(lvl))
        voice_on("open_settings",     lambda _=None: self.sig_open_settings.emit())
        voice_on("shutdown",          lambda _=None: self.sig_shutdown.emit())
        voice_on("dictation_state",   lambda d: self.sig_dictation_state.emit(d))
        voice_on("confirm_request",   lambda d: self.sig_confirm_request.emit(d))
        voice_on("confirm_cleared",   lambda d: self.sig_confirm_cleared.emit(d))
        voice_on("followup_state",    lambda a: self.sig_followup_state.emit(bool(a)))
        voice_on("focus_state",       lambda d: self.sig_focus_state.emit(d))
        voice_on("meeting_alert",     lambda d: self.sig_meeting_alert.emit(d))
        voice_on("clipboard_history", lambda lst: self.sig_clipboard_ring.emit(list(lst)))

    def _start_timers(self) -> None:
        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._tick_clock)
        self._clock_timer.start(1000)
        self._tick_clock()

    def _tick_clock(self) -> None:
        now = datetime.datetime.now()
        self._clock.setText(now.strftime("%H:%M:%S"))
        self._date.setText(now.strftime("%a, %d %b %Y"))
        if now.hour != self._last_greet_hour:
            self._last_greet_hour = now.hour
            self._update_greeting(now.hour)
        self._update_countdown()

    def _update_greeting(self, hour: int) -> None:
        if hour < 12:
            prefix = "Good morning"
        elif hour < 17:
            prefix = "Good afternoon"
        else:
            prefix = "Good evening"
        try:
            from memory.proactive import _get_user_name
            name = _get_user_name()
        except Exception:
            name = ""
        self._greeting_lbl.setText(f"{prefix}, {name}." if name else f"{prefix}.")

    def _update_countdown(self) -> None:
        if is_muted():
            self._state_sub.setText("Microphone muted")
            return
        if get_nova_state() == NovaState.ACTIVE:
            rem = get_active_remaining()
            self._state_sub.setText(f"Active — {rem // 60}:{rem % 60:02d} until sleep")
        else:
            self._state_sub.setText("Sleeping — say 'Nova' or press PTT")

    def _setup_hotkeys(self) -> None:
        hotkey_str = user_config.get("voice.ptt_hotkey", "Ctrl+Space") or "Ctrl+Space"
        if self._ptt_shortcut:
            self._ptt_shortcut.setKey(QKeySequence())
            self._ptt_shortcut.deleteLater()
        self._ptt_shortcut = QShortcut(QKeySequence(hotkey_str), self)
        self._ptt_shortcut.activated.connect(trigger_ptt)
        self._ptt_btn.setText(f"PTT ({hotkey_str})")
        self._ptt_btn.setToolTip(f"Push-to-Talk ({hotkey_str})")
        self._bottom_hint.setText(f"PTT Hotkey: {hotkey_str}   |   F4: Mute   |   F11: Fullscreen")

        # Global Windows RegisterHotKey so PTT works even in tray/background
        app = QApplication.instance()
        try:
            user32 = ctypes.windll.user32
            user32.UnregisterHotKey(None, _HOTKEY_ID)
            mods, vk = _HOTKEY_MAP.get(hotkey_str, (_MOD_CONTROL, 0x20))
            if user32.RegisterHotKey(None, _HOTKEY_ID, mods, vk):
                if self._hotkey_filter is None:
                    self._hotkey_filter = _GlobalHotkeyFilter(trigger_ptt)
                    app.installNativeEventFilter(self._hotkey_filter)
        except Exception as e:
            log.debug(f"[Hotkey] Global registration skipped: {e}")

    # ── Conversation Stream ─────────────────────────────────
    def _append_card(self, who: str, text: str, source: str = "", engine: str = "") -> None:
        card = MessageCard(
            who=who,
            text=text,
            source=source,
            engine=engine,
            on_speak=self._replay_card_tts,
        )
        self._chat_lay.insertWidget(self._chat_lay.count() - 1, card)
        self._msg_count += 1
        self._msg_badge.setText(f"{self._msg_count} message{'s' if self._msg_count != 1 else ''}")

        while self._chat_lay.count() > 121:
            item = self._chat_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        QTimer.singleShot(
            15,
            lambda: self._chat_scroll.verticalScrollBar().setValue(
                self._chat_scroll.verticalScrollBar().maximum()
            ),
        )

    def _replay_card_tts(self, text: str, who: str) -> None:
        from core.voice import speak_tts_chunk
        speak_tts_chunk(text, who)

    def _clear_log(self) -> None:
        while self._chat_lay.count() > 1:
            item = self._chat_lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._msg_count = 0
        self._msg_badge.setText("0 messages")

    def _on_transcript_received(self, d: dict) -> None:
        text = d.get("text", "")
        self._append_card(d["who"], text, source=d.get("source", "voice"))
        if self._hud and text:
            self._hud.set_caption(text, is_user=True)

    def _on_response_received(self, d: dict) -> None:
        text = d.get("text", "")
        self._append_card(
            d.get("who", "nova"),
            text,
            source=d.get("source", ""),
            engine=d.get("engine", ""),
        )
        if self._hud and text:
            self._hud.set_caption(text, is_user=False)
        self._drawer.refresh_all()

    def _on_dictation_state(self, d: dict) -> None:
        active = bool(d.get("active", False))
        target = str(d.get("window") or d.get("target") or "")
        self._dictating = active
        accent = accent_for(get_assistant())
        if active:
            self._dictate_btn.setText("Stop Dictating")
            self._dictate_btn.setIcon(vector_icon("stop", PALETTE["warning"], 13))
            self._dictate_btn.setStyleSheet(
                f"background-color:{rgba(PALETTE['warning'], 0.16)}; border:1px solid {rgba(PALETTE['warning'], 0.55)}; "
                f"color:{PALETTE['warning']}; border-radius:8px; padding:0 12px; font-weight:700;"
            )
            self._hud_manual = None  # let auto mode surface HUD if user switches to target app
        else:
            self._dictate_btn.setText("Dictate")
            self._dictate_btn.setIcon(vector_icon("chat", accent, 13))
            self._dictate_btn.setStyleSheet("")
        if self._hud:
            self._hud.set_dictation_state(active, target)
        self._sync_hud_visibility()

    def _on_confirm_request(self, d: dict) -> None:
        rid = str(d.get("id", ""))
        title = str(d.get("title", "Confirm Action"))
        detail = str(d.get("detail", ""))
        self._active_confirm_id = rid
        self._confirm_title.setText(f"CONFIRMATION REQUIRED: {title}")
        self._confirm_detail.setText(detail)
        self._confirm_banner.setVisible(True)
        if self._hud:
            self._hud.show_confirmation(rid, title, detail)
        self._sync_hud_visibility()

    def _on_confirm_cleared(self, _d: dict) -> None:
        self._active_confirm_id = ""
        self._confirm_banner.setVisible(False)
        if self._hud:
            self._hud.clear_confirmation()
        self._sync_hud_visibility()

    def _on_followup_state(self, active: bool) -> None:
        if self._hud:
            self._hud.set_followup_state(active)

    def _on_focus_state(self, d: dict) -> None:
        self._focus_active = str((d or {}).get("status", "idle")).lower() != "idle"
        if self._hud:
            self._hud.set_focus_state(d)
        self._drawer.update_focus_ui(d)
        self._sync_hud_visibility()

    def _on_meeting_alert(self, d: dict) -> None:
        summary = d.get("summary", "Calendar Meeting")
        mins = d.get("minutes", 0)
        url = d.get("url", "")
        msg = f"Meeting Radar: '{summary}' starts in {mins}m." + (" Say 'join meeting' to open it." if url else "")
        self._append_card("sys", msg)
        if self._tray:
            self._tray.notify("N.O.V.A Meeting Radar", msg)

    def _on_clipboard_ring(self, _items: list) -> None:
        self._drawer._refresh_clipboard_ring()

    # ── Event Handlers ──────────────────────────────────────
    def _on_audio_level(self, lvl: float) -> None:
        self._vis.set_audio_level(lvl)
        self._wave.set_audio_level(lvl)

    def _on_state(self, state: str) -> None:
        self._current_voice_state = state
        asst = get_assistant()
        accent = accent_for(asst)
        name = asst.upper()
        status_map = {
            VoiceState.LISTENING: ("LISTENING", f"{name} is listening.", accent),
            VoiceState.SPEAKING:  ("SPEAKING",  f"{name} is speaking...", PALETTE["success"]),
            VoiceState.THINKING:  ("THINKING",  f"{name} is processing...", PALETTE["warning"]),
            VoiceState.IDLE:      ("STANDBY",   f"{name} is on standby.", PALETTE["text_muted"]),
            VoiceState.SLEEPING:  ("SLEEPING",  "Say 'Nova' or press Push-to-Talk.", PALETTE["warning"]),
            VoiceState.MUTED:     ("MUTED",     "Microphone is muted.", PALETTE["danger"]),
        }
        label, status_text, color = status_map.get(state, ("STANDBY", "Standby.", PALETTE["text_muted"]))
        self._state_lbl.setText(label)
        self._state_lbl.setStyleSheet(f"color:{color}; font-size:15px; font-weight:800; letter-spacing:1px;")
        self._status_text.setText(status_text)
        self._top_dot.setStyleSheet(f"color:{color}; font-size:12px;")

        self._stop_btn.setVisible(state == VoiceState.SPEAKING)
        self._vis.set_state(state)
        self._vis.set_assistant(asst)
        self._wave.set_state(state)
        self._wave.set_assistant(asst)
        if self._hud:
            self._hud.set_voice_state(state)
            self._hud.set_assistant(asst)
        self._sync_hud_visibility()

        if self._tray:
            self._tray.set_speaking(state == VoiceState.SPEAKING)

    def _on_nova_mode_change(self, mode: str) -> None:
        if mode == NovaState.SLEEP:
            self._on_state(VoiceState.SLEEPING)
            self._append_card("sys", "Entered sleep mode. Say 'Nova' or press Push-to-Talk to wake.")
        else:
            self._on_state(VoiceState.LISTENING)
        self._update_countdown()

    def _on_reminder_due(self, rem: dict) -> None:
        msg = rem.get("message", "Reminder")
        self._append_card("sys", f"Reminder due: {msg}")
        self._drawer.refresh_all()
        if self._tray:
            self._tray.notify("N.O.V.A Reminder", msg)

    def _toggle_routing_mode(self) -> None:
        new_mode = "manual" if get_routing_mode() == "smart" else "smart"
        set_routing_mode(new_mode)
        user_config.set_value("ai.routing_mode", new_mode)
        self._refresh_engine_btns()
        desc = "Smart Auto-Routing enabled." if new_mode == "smart" else f"Pinned to {get_engine().upper()}."
        self._append_card("sys", desc)

    def _on_engine(self, engine: str) -> None:
        set_engine(engine, manual=True)
        user_config.set_value("ai.default_engine", engine)
        user_config.set_value("ai.routing_mode", "manual")
        self._refresh_engine_btns()
        self._append_card("sys", f"Engine pinned to {engine.upper()}.")

    def _toggle_assistant(self) -> None:
        if get_assistant() == "nova":
            set_assistant("sora")
            self._apply_persona_theme("sora")
            self._append_card("sys", "Switched persona to SORA.")
            if user_config.get("voice.speak_typed_responses", False):
                speak_sora("SORA online.")
        else:
            set_assistant("nova")
            self._apply_persona_theme("nova")
            self._append_card("sys", "Switched persona to N.O.V.A.")
            if user_config.get("voice.speak_typed_responses", False):
                speak_nova("NOVA online.")

    def _toggle_orb_size(self) -> None:
        self._orb_compact = not self._orb_compact
        self._vis.set_compact(self._orb_compact)
        self._orb_size_btn.setText("Expand" if self._orb_compact else "Compact")

    def _toggle_drawer(self) -> None:
        self._drawer.setVisible(not self._drawer.isVisible())

    # ── Text Command Execution ──────────────────────────────
    def _on_send(self) -> None:
        text = self._cmd.text().strip()
        if not text:
            return
        self._cmd.record(text)
        self._cmd.clear()
        self._submit_text_command(text)

    def _submit_text_command(self, text: str) -> None:
        self._append_card("user", text, source="text")
        asst = get_assistant()
        submit_command(asst, text, source="text")

    # ── File Upload ─────────────────────────────────────────
    def _on_upload(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Attach File",
            str(Path.home()),
            "All Files (*.*);;Images (*.jpg *.jpeg *.png *.gif *.bmp *.webp);;"
            "PDFs (*.pdf);;Word (*.docx);;Excel (*.xlsx);;"
            "Code (*.py *.js *.html *.css *.java *.cpp *.ts *.sql);;"
            "Text (*.txt *.md *.csv *.json)",
        )
        if path:
            self._set_uploaded(path)

    def _set_uploaded(self, path: str) -> None:
        fname = Path(path).name
        self._file_chip_lbl.setText(f"Attached: {fname}")
        self._file_chip.setVisible(True)
        self._append_card("sys", f"Loaded file: {fname}")

        def _analyze():
            from actions.file_analyzer import load_and_announce
            from core.reply_context import ReplyContext, push_reply_context
            ctx = ReplyContext(
                source="text",
                assistant=get_assistant(),
                speak_enabled=bool(user_config.get("voice.speak_typed_responses", False)),
            )
            with push_reply_context(ctx):
                load_and_announce(path)

        threading.Thread(target=_analyze, daemon=True, name="FileAnalyzer").start()

    def _on_clear_file(self) -> None:
        from actions.file_analyzer import clear_active
        clear_active()
        self._file_chip.setVisible(False)
        self._file_chip_lbl.setText("")
        self._drawer.refresh_all()

    # ── Quick Actions ───────────────────────────────────────
    def _quick_summarize_system(self) -> None:
        def _run():
            import psutil
            from core.reply_context import ReplyContext, push_reply_context
            cpu = psutil.cpu_percent(interval=0.25)
            mem = psutil.virtual_memory().percent
            ctx = ReplyContext(source="text", assistant=get_assistant(), speak_enabled=bool(user_config.get("voice.speak_typed_responses", False)))
            with push_reply_context(ctx):
                speak(f"System summary: CPU at {int(cpu)}%, memory at {int(mem)}%. All systems nominal.")
        threading.Thread(target=_run, daemon=True).start()

    def _quick_run_diagnostics(self) -> None:
        def _run():
            import socket
            import psutil
            from core.reply_context import ReplyContext, push_reply_context
            cpu = psutil.cpu_percent(interval=0.25)
            mem = psutil.virtual_memory().percent
            disk = psutil.disk_usage("C:\\").percent
            bat = psutil.sensors_battery()
            bat_txt = f", battery {int(bat.percent)}%" if bat else ""
            try:
                socket.create_connection(("8.8.8.8", 53), timeout=1.5).close()
                net = "online"
            except OSError:
                net = "offline"
            ctx = ReplyContext(source="text", assistant=get_assistant(), speak_enabled=bool(user_config.get("voice.speak_typed_responses", False)))
            with push_reply_context(ctx):
                speak(f"Diagnostics: CPU {int(cpu)}%, RAM {int(mem)}%, disk {int(disk)}% used{bat_txt}, network {net}.")
        threading.Thread(target=_run, daemon=True).start()

    # ── Mute Toggle (thread-safe flag, no duplicate threads) ─
    def _on_mute(self) -> None:
        muted = not is_muted()
        set_muted(muted)
        if muted:
            self._mic_btn.setText("Mic Muted (F4)")
            self._mic_btn.setIcon(vector_icon("mic_off", "#fb7185", 14))
            self._mic_btn.setObjectName("micPillMuted")
            self._append_card("sys", "Microphone muted.")
        else:
            self._mic_btn.setText("Mic Active (F4)")
            self._mic_btn.setIcon(vector_icon("mic", "#4ade80", 14))
            self._mic_btn.setObjectName("micPill")
            self._append_card("sys", "Microphone active.")
        self._mic_btn.style().unpolish(self._mic_btn)
        self._mic_btn.style().polish(self._mic_btn)
        if self._tray:
            self._tray.sync_muted(muted)
        self._update_countdown()

    # ── Panels & Window Controls ────────────────────────────
    def _toggle_fs(self) -> None:
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def _open_settings(self) -> None:
        from ui.settings_panel import SettingsPanel
        dlg = SettingsPanel(self)
        dlg.settings_applied.connect(self._on_settings_applied)
        dlg.exec()

    def _on_settings_applied(self, cfg: dict) -> None:
        self._speak_typed_cb.setChecked(bool(cfg.get("voice", {}).get("speak_typed_responses", False)))
        self._hud_manual = None
        self._refresh_engine_btns()
        self._setup_hotkeys()
        self._sync_hud_visibility()
        self._append_card("sys", "Settings updated and applied.")

    def _open_history(self) -> None:
        from ui.history_search import HistorySearchPanel
        HistorySearchPanel(self).exec()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_F11:
            self._toggle_fs()
        elif event.key() == Qt.Key.Key_F4:
            self._on_mute()
        elif event.key() == Qt.Key.Key_Escape:
            if self.isFullScreen():
                self.showNormal()
            else:
                stop_speaking()
        else:
            super().keyPressEvent(event)

    # ── Visibility & Close Lifecycle ────────────────────────
    def hideEvent(self, event) -> None:
        self._vis.set_paused(True)
        self._wave.set_paused(True)
        super().hideEvent(event)
        self._sync_hud_visibility()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.setAcceptDrops(True)
        self._vis.set_paused(False)
        self._wave.set_paused(False)
        self._sync_hud_visibility()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls()
        if urls:
            local = urls[0].toLocalFile()
            if local:
                self._set_uploaded(local)

    def closeEvent(self, event) -> None:
        minimize = bool(user_config.get("general.minimize_to_tray", True))
        if minimize and self._tray:
            event.ignore()
            self.hide()
            self._tray.notify("N.O.V.A", "Running in the background. Double-click the tray icon to restore.")
        else:
            self._cleanup_before_exit()
            event.accept()
            QApplication.instance().quit()

    def force_quit(self) -> None:
        self._cleanup_before_exit()
        QApplication.instance().quit()

    def _cleanup_before_exit(self) -> None:
        try:
            from core.voice import clear_callbacks
            clear_callbacks()
        except Exception:
            pass
        try:
            ctypes.windll.user32.UnregisterHotKey(None, _HOTKEY_ID)
        except Exception:
            pass
        try:
            if self._hud:
                self._hud.close()
        except Exception:
            pass
        self._vis.set_paused(True)
        self._wave.set_paused(True)
        self._sys_mon.shutdown()
