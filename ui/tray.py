# ui/tray.py
"""System tray integration with synchronized mute/speaking state and clamped hover flyout."""
from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtGui import QAction, QColor, QCursor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QMenu, QPushButton, QSystemTrayIcon, QVBoxLayout

from core.logger import log
from ui.styles import PALETTE, rgba


def _make_icon(color: str = "#00d4ff") -> QIcon:
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(4, 4, size - 8, size - 8)
    painter.setPen(QColor("#060a12"))
    painter.setFont(QFont("Segoe UI", 28, QFont.Weight.Bold))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "N")
    painter.end()
    return QIcon(pixmap)


def _flyout_btn_style(color: str) -> str:
    return (
        f"QPushButton{{background-color:{rgba(color, 0.12)}; border:1px solid {rgba(color, 0.42)}; border-radius:6px;"
        f"color:{color}; font-size:11px; font-weight:600; padding:6px 10px; text-align:left;}}"
        f"QPushButton:hover{{background-color:{rgba(color, 0.24)};}}"
    )


class _HoverFlyout(QFrame):
    def __init__(self, owner):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self._owner = owner
        self.setStyleSheet(
            f"QFrame{{background:{PALETTE['bg_rail']}; border:1px solid {PALETTE['border']}; border-radius:10px;}}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        title = QLabel("N.O.V.A")
        title.setStyleSheet(f"color:{PALETTE['nova']}; font-size:11px; font-weight:800; letter-spacing:2px;")
        lay.addWidget(title)

        ptt_btn = QPushButton("Push-to-Talk")
        ptt_btn.setStyleSheet(_flyout_btn_style(PALETTE["success"]))
        ptt_btn.clicked.connect(self._owner._trigger_ptt)
        lay.addWidget(ptt_btn)

        show_btn = QPushButton("Show / Hide Window")
        show_btn.setStyleSheet(_flyout_btn_style(PALETTE["nova"]))
        show_btn.clicked.connect(self._owner._toggle_window)
        lay.addWidget(show_btn)

        quit_btn = QPushButton("Quit N.O.V.A")
        quit_btn.setStyleSheet(_flyout_btn_style(PALETTE["danger"]))
        quit_btn.clicked.connect(self._owner._quit)
        lay.addWidget(quit_btn)

        self.setFixedWidth(176)
        self.adjustSize()

    def enterEvent(self, event):
        self._owner._mouse_over_flyout = True
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._owner._mouse_over_flyout = False
        super().leaveEvent(event)


class NovaTray:
    ICON_ACTIVE = PALETTE["nova"]
    ICON_MUTED = PALETTE["danger"]
    ICON_SPEAK = PALETTE["success"]

    def __init__(self, window):
        self.window = window
        self._muted = False
        self._mouse_over_flyout = False

        self.tray = QSystemTrayIcon()
        self.tray.setIcon(_make_icon(self.ICON_ACTIVE))
        self.tray.setToolTip("N.O.V.A — Neural Operative Virtual Assistant")
        self._build_menu()
        self.tray.activated.connect(self._on_activate)
        self.tray.show()

        self._flyout = _HoverFlyout(self)
        self._flyout.hide()

        self._hover_timer = QTimer()
        self._hover_timer.timeout.connect(self._check_hover)
        self._hover_timer.start(220)

        log.info("[Tray] System tray icon active.")

    def _build_menu(self) -> None:
        menu = QMenu()
        self._show_action = QAction("Show / Hide N.O.V.A")
        self._show_action.triggered.connect(self._toggle_window)
        menu.addAction(self._show_action)

        ptt_action = QAction("Push-to-Talk (Listen Now)")
        ptt_action.triggered.connect(self._trigger_ptt)
        menu.addAction(ptt_action)

        hud_action = QAction("Toggle Mini HUD")
        hud_action.triggered.connect(self._toggle_hud)
        menu.addAction(hud_action)

        dictate_action = QAction("Toggle Dictation Mode")
        dictate_action.triggered.connect(self._toggle_dictation)
        menu.addAction(dictate_action)

        menu.addSeparator()
        self._mic_action = QAction("Microphone: Active")
        self._mic_action.triggered.connect(self._toggle_mic)
        menu.addAction(self._mic_action)

        briefing_action = QAction("Run Morning Briefing")
        briefing_action.triggered.connect(self._run_briefing)
        menu.addAction(briefing_action)

        menu.addSeparator()
        quit_action = QAction("Quit N.O.V.A")
        quit_action.triggered.connect(self._quit)
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)

    def _on_activate(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._toggle_window()

    def _check_hover(self) -> None:
        try:
            tray_rect = self.tray.geometry()
            if tray_rect.isNull():
                return
            expanded = tray_rect.adjusted(-6, -6, 6, 6)
            over_icon = expanded.contains(QCursor.pos())

            if over_icon and not self._flyout.isVisible():
                screen = QApplication.screenAt(tray_rect.center()) or QApplication.primaryScreen()
                avail = screen.availableGeometry()
                fw, fh = self._flyout.width(), self._flyout.height()
                x = max(avail.left() + 8, min(avail.right() - fw - 8, tray_rect.center().x() - fw // 2))
                y = tray_rect.top() - fh - 8
                if y < avail.top() + 8:
                    y = tray_rect.bottom() + 8
                self._flyout.move(QPoint(x, y))
                self._flyout.show()
            elif not over_icon and not self._mouse_over_flyout and self._flyout.isVisible():
                self._flyout.hide()
        except Exception:
            pass

    def _toggle_window(self) -> None:
        self._flyout.hide()
        if self.window.isVisible():
            self.window.hide()
        else:
            self.window.showNormal()
            self.window.raise_()
            self.window.activateWindow()

    def _trigger_ptt(self) -> None:
        self._flyout.hide()
        from core.voice import trigger_ptt
        trigger_ptt()

    def _toggle_hud(self) -> None:
        self._flyout.hide()
        if hasattr(self.window, "_toggle_hud"):
            self.window._toggle_hud()

    def _toggle_dictation(self) -> None:
        self._flyout.hide()
        if hasattr(self.window, "_toggle_dictation"):
            self.window._toggle_dictation()

    def _toggle_mic(self) -> None:
        self.window._on_mute()

    def sync_muted(self, muted: bool) -> None:
        self._muted = muted
        if muted:
            self._mic_action.setText("Microphone: Muted")
            self.tray.setIcon(_make_icon(self.ICON_MUTED))
        else:
            self._mic_action.setText("Microphone: Active")
            self.tray.setIcon(_make_icon(self.ICON_ACTIVE))

    def _run_briefing(self) -> None:
        import threading
        from memory.proactive import morning_briefing
        threading.Thread(target=morning_briefing, daemon=True, name="TrayBriefing").start()

    def _quit(self) -> None:
        self._flyout.hide()
        log.info("[Tray] Quit requested.")
        self.window.force_quit()

    def notify(self, title: str, message: str, duration_ms: int = 3000) -> None:
        self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, duration_ms)

    def set_speaking(self, is_speaking: bool) -> None:
        if self._muted:
            return
        self.tray.setIcon(_make_icon(self.ICON_SPEAK if is_speaking else self.ICON_ACTIVE))
