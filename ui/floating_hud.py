# ui/floating_hud.py
"""
Always-on-top draggable Floating Mini HUD Pill.
Shows live voice/dictation state, transcript/reply toast, quick actions,
and inline Confirm/Cancel buttons for email & destructive OS confirmations.
"""
from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.styles import PALETTE, accent_for, rgba, vector_icon


class FloatingHUD(QWidget):
    ptt_requested = pyqtSignal()
    mute_requested = pyqtSignal()
    stop_speaking_requested = pyqtSignal()
    exit_dictation_requested = pyqtSignal()
    restore_window_requested = pyqtSignal()
    confirm_decision = pyqtSignal(bool, str)

    def __init__(self, parent=None):
        super().__init__(
            parent,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedWidth(440)

        self._assistant = "nova"
        self._state = "idle"
        self._dictating = False
        self._dict_window = ""
        self._muted = False
        self._followup = False
        self._pending_req_id = ""
        self._drag_offset: QPoint | None = None
        self._positioned = False

        self._build_ui()
        self._apply_style()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)

        self._frame = QFrame()
        self._frame.setObjectName("hudFrame")
        lay = QVBoxLayout(self._frame)
        lay.setContentsMargins(14, 10, 12, 10)
        lay.setSpacing(7)

        # Row 1: Orb Dot + State + Target + Quick Controls
        top = QHBoxLayout()
        top.setSpacing(8)

        self._dot = QLabel("●")
        self._dot.setStyleSheet(f"color:{PALETTE['nova']}; font-size:12px;")
        top.addWidget(self._dot)

        self._state_lbl = QLabel("N.O.V.A  ·  LISTENING")
        self._state_lbl.setStyleSheet(
            f"color:{PALETTE['text_primary']}; font-size:11px; font-weight:800; letter-spacing:1px;"
        )
        top.addWidget(self._state_lbl)

        self._focus_pill = QLabel("")
        self._focus_pill.setVisible(False)
        top.addWidget(self._focus_pill)

        top.addStretch()

        self._stop_btn = self._hud_icon_btn("stop", PALETTE["warning"], "Stop speaking")
        self._stop_btn.clicked.connect(self.stop_speaking_requested.emit)
        self._stop_btn.setVisible(False)
        top.addWidget(self._stop_btn)

        self._ptt_btn = self._hud_icon_btn("bolt", PALETTE["nova"], "Push-to-Talk")
        self._ptt_btn.clicked.connect(self.ptt_requested.emit)
        top.addWidget(self._ptt_btn)

        self._mic_btn = self._hud_icon_btn("mic", PALETTE["success"], "Mute / Unmute")
        self._mic_btn.clicked.connect(self.mute_requested.emit)
        top.addWidget(self._mic_btn)

        self._restore_btn = self._hud_icon_btn("fullscreen", PALETTE["text_muted"], "Open Main Window")
        self._restore_btn.clicked.connect(self.restore_window_requested.emit)
        top.addWidget(self._restore_btn)

        self._hide_btn = self._hud_icon_btn("close", PALETTE["text_dim"], "Hide Mini HUD")
        self._hide_btn.clicked.connect(self.hide)
        top.addWidget(self._hide_btn)

        lay.addLayout(top)

        # Row 1b: Active Dictation Strip (shown only in Dictation Mode)
        self._dict_bar = QFrame()
        self._dict_bar.setObjectName("dictBar")
        self._dict_bar.setVisible(False)
        d_lay = QHBoxLayout(self._dict_bar)
        d_lay.setContentsMargins(0, 0, 0, 0)
        d_lay.setSpacing(8)
        self._target_lbl = QLabel("")
        d_lay.addWidget(self._target_lbl)
        d_lay.addStretch()
        self._exit_dict_btn = QPushButton("Stop Typing")
        self._exit_dict_btn.setFixedHeight(22)
        self._exit_dict_btn.clicked.connect(self.exit_dictation_requested.emit)
        d_lay.addWidget(self._exit_dict_btn)
        lay.addWidget(self._dict_bar)

        # Row 2: Live Caption / Transcript / Reply Toast
        self._caption_lbl = QLabel("Ready — say a command or 'dictation mode' to type anywhere.")
        self._caption_lbl.setWordWrap(True)
        self._caption_lbl.setMaximumHeight(42)
        self._caption_lbl.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:11.5px;")
        lay.addWidget(self._caption_lbl)

        # Row 3: Dual Confirmation Bar (hidden until confirm_request)
        self._confirm_box = QFrame()
        self._confirm_box.setObjectName("confirmBox")
        self._confirm_box.setVisible(False)
        self._confirm_box.setStyleSheet(
            f"QFrame#confirmBox{{background-color:{rgba(PALETTE['warning'], 0.10)}; "
            f"border:1px solid {rgba(PALETTE['warning'], 0.48)}; border-radius:8px;}}"
        )
        c_lay = QVBoxLayout(self._confirm_box)
        c_lay.setContentsMargins(10, 8, 10, 8)
        c_lay.setSpacing(5)

        self._confirm_title = QLabel("Confirm Action")
        self._confirm_title.setStyleSheet(f"color:{PALETTE['warning']}; font-size:11px; font-weight:700; border:none; background:transparent;")
        self._confirm_detail = QLabel("")
        self._confirm_detail.setWordWrap(True)
        self._confirm_detail.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:11px; border:none; background:transparent;")
        c_lay.addWidget(self._confirm_title)
        c_lay.addWidget(self._confirm_detail)

        c_btns = QHBoxLayout()
        c_btns.setSpacing(8)
        c_btns.addStretch()
        cancel_b = QPushButton("Cancel")
        cancel_b.setFixedHeight(26)
        cancel_b.setStyleSheet(
            f"QPushButton{{background-color:{rgba(PALETTE['danger'], 0.16)}; "
            f"border:1px solid {rgba(PALETTE['danger'], 0.50)}; border-radius:6px; "
            f"color:#fb7185; font-size:11px; font-weight:600; padding:0 12px;}}"
            f"QPushButton:hover{{background-color:{rgba(PALETTE['danger'], 0.28)};}}"
        )
        cancel_b.clicked.connect(lambda: self.confirm_decision.emit(False, self._pending_req_id))

        yes_b = QPushButton("Yes, Confirm")
        yes_b.setFixedHeight(26)
        yes_b.setStyleSheet(
            f"QPushButton{{background-color:{rgba(PALETTE['success'], 0.18)}; "
            f"border:1px solid {rgba(PALETTE['success'], 0.55)}; border-radius:6px; "
            f"color:#4ade80; font-size:11px; font-weight:700; padding:0 12px;}}"
            f"QPushButton:hover{{background-color:{rgba(PALETTE['success'], 0.30)};}}"
        )
        yes_b.clicked.connect(lambda: self.confirm_decision.emit(True, self._pending_req_id))
        c_btns.addWidget(cancel_b)
        c_btns.addWidget(yes_b)
        c_lay.addLayout(c_btns)

        lay.addWidget(self._confirm_box)
        outer.addWidget(self._frame)
        self.adjustSize()

    def _hud_icon_btn(self, icon_name: str, color: str, tooltip: str) -> QPushButton:
        btn = QPushButton()
        btn.setIcon(vector_icon(icon_name, color, 13))
        btn.setToolTip(tooltip)
        btn.setFixedSize(24, 24)
        btn.setStyleSheet(
            f"QPushButton{{background-color:{PALETTE['bg_surface']}; border:1px solid {PALETTE['border']}; border-radius:6px;}}"
            f"QPushButton:hover{{background-color:{PALETTE['bg_hover']}; border-color:{PALETTE['nova']};}}"
        )
        return btn

    def _apply_style(self) -> None:
        accent = accent_for(self._assistant)
        if self._pending_req_id:
            border = rgba(PALETTE["warning"], 0.72)
        elif self._dictating:
            border = rgba(PALETTE["success"], 0.72)
        else:
            border = rgba(accent, 0.50)

        self._frame.setStyleSheet(
            f"QFrame#hudFrame{{background-color:rgba(10, 16, 27, 242); "
            f"border:1px solid {border}; border-radius:14px;}}"
        )
        self._ptt_btn.setIcon(vector_icon("bolt", accent, 13))
        self._exit_dict_btn.setStyleSheet(
            f"QPushButton{{background-color:{rgba(PALETTE['success'], 0.16)}; "
            f"border:1px solid {rgba(PALETTE['success'], 0.50)}; border-radius:6px; "
            f"color:#4ade80; font-size:10px; font-weight:700; padding:0 8px;}}"
        )
        self._target_lbl.setStyleSheet(
            f"background-color:{rgba(PALETTE['success'], 0.14)}; border:1px solid {rgba(PALETTE['success'], 0.42)}; "
            f"border-radius:5px; color:#4ade80; font-size:10px; font-weight:600; padding:1px 6px;"
        )

    def ensure_positioned(self) -> None:
        if self._positioned:
            return
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            x = avail.center().x() - self.width() // 2
            y = avail.bottom() - self.height() - 18
            self.move(x, y)
            self._positioned = True

    def set_assistant(self, assistant: str) -> None:
        self._assistant = (assistant or "nova").lower()
        self._refresh_header()
        self._apply_style()

    def set_voice_state(self, state: str) -> None:
        self._state = state
        self._stop_btn.setVisible(state == "speaking")
        self._muted = (state == "muted")
        self._mic_btn.setIcon(
            vector_icon("mic_off" if self._muted else "mic", PALETTE["danger"] if self._muted else PALETTE["success"], 13)
        )
        self._refresh_header()

    def set_followup_state(self, active: bool) -> None:
        self._followup = bool(active)
        self._refresh_header()

    def set_focus_state(self, st: dict) -> None:
        status = str((st or {}).get("status", "idle")).lower()
        rem = int((st or {}).get("remaining_secs", 0) or 0)
        if status == "idle" or rem <= 0:
            self._focus_pill.setVisible(False)
            return
        mins, secs = rem // 60, rem % 60
        prefix = "BRK" if status == "break" else ("PAU" if status == "paused" else "FOC")
        color = PALETTE["success"] if status == "break" else (PALETTE["warning"] if status == "paused" else accent_for(self._assistant))
        self._focus_pill.setText(f"{prefix} {mins:02d}:{secs:02d}")
        self._focus_pill.setStyleSheet(
            f"background-color:{rgba(color, 0.14)}; border:1px solid {rgba(color, 0.48)}; "
            f"border-radius:5px; color:{color}; font-family:'Cascadia Mono','Consolas',monospace; "
            f"font-size:10px; font-weight:700; padding:1px 6px;"
        )
        self._focus_pill.setVisible(True)

    def set_dictation_state(self, active: bool, window_title: str = "") -> None:
        self._dictating = active
        self._dict_window = window_title
        self._dict_bar.setVisible(active)
        if active:
            label_win = window_title or "Focused App"
            short = label_win[:36] + ("..." if len(label_win) > 36 else "")
            self._target_lbl.setText(f"Typing -> {short}")
        self._refresh_header()
        self._apply_style()
        self.adjustSize()

    def set_caption(self, text: str, is_user: bool = False) -> None:
        clean = " ".join((text or "").split())
        if len(clean) > 130:
            clean = clean[:127] + "..."
        prefix = "You: " if is_user else ""
        self._caption_lbl.setText(f"{prefix}{clean}")
        self._caption_lbl.setStyleSheet(
            f"color:{PALETTE['text_primary'] if not is_user else PALETTE['text_muted']}; font-size:11.5px;"
        )

    def show_confirmation(self, req_id: str, title: str, detail: str) -> None:
        self._pending_req_id = req_id
        self._confirm_title.setText(f"Confirm: {title}  (say 'yes' or 'cancel')")
        self._confirm_detail.setText(detail)
        self._confirm_box.setVisible(True)
        self._refresh_header()
        self._apply_style()
        self.adjustSize()

    def clear_confirmation(self) -> None:
        self._pending_req_id = ""
        self._confirm_box.setVisible(False)
        self._refresh_header()
        self._apply_style()
        self.adjustSize()

    def _refresh_header(self) -> None:
        accent = accent_for(self._assistant)
        asst_label = "N.O.V.A" if self._assistant == "nova" else "S.O.R.A"
        if self._pending_req_id:
            color = PALETTE["warning"]
            mode = "CONFIRM"
        elif self._dictating:
            color = PALETTE["success"]
            mode = "DICTATING"
        elif self._state == "muted":
            color = PALETTE["danger"]
            mode = "MUTED"
        elif self._state == "sleeping":
            if self._followup:
                color = accent
                mode = "FOLLOW-UP"
            else:
                color = PALETTE["warning"]
                mode = "SLEEPING"
        elif self._state == "speaking":
            color = PALETTE["success"]
            mode = "SPEAKING"
        elif self._state == "thinking":
            color = PALETTE["warning"]
            mode = "THINKING"
        else:
            color = accent
            mode = "LISTENING"
        self._dot.setStyleSheet(f"color:{color}; font-size:12px;")
        self._state_lbl.setText(f"{asst_label}  ·  {mode}")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)
