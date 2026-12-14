# ui/styles.py
"""Unified design tokens, dynamic NOVA/SORA stylesheet builder, and vector icon renderer."""
import math
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

from config.settings import C_NOVA, C_SORA

PALETTE = {
    "bg_canvas":    "#060a12",
    "bg_rail":      "#0a101b",
    "bg_surface":   "#0f1726",
    "bg_elevated":  "#142033",
    "bg_hover":     "#19283f",
    "border":       "#1c3048",
    "border_soft":  "#132236",
    "text_primary": "#e4eff7",
    "text_muted":   "#90acc2",
    "text_dim":     "#628098",
    "success":      "#22c55e",
    "warning":      "#fbbf24",
    "danger":       "#f43f5e",
    "nova":         C_NOVA,     # #00d4ff
    "sora":         C_SORA,     # #c084fc
}


def rgba(hex_color: str, alpha: float) -> str:
    """Convert #RRGGBB + float alpha (0..1) into valid Qt QSS rgba(r,g,b,a)."""
    c = QColor(hex_color)
    a = int(max(0.0, min(1.0, alpha)) * 255)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {a})"


def accent_for(assistant: str) -> str:
    return PALETTE["sora"] if (assistant or "").lower() == "sora" else PALETTE["nova"]


def build_stylesheet(assistant: str = "nova") -> str:
    """Build cohesive QSS across main window, drawers, and dialogs for active persona."""
    accent = accent_for(assistant)
    p = PALETTE
    return f"""
* {{
    font-family: 'Segoe UI', 'Inter', sans-serif;
    color: {p['text_primary']};
    selection-background-color: {rgba(accent, 0.28)};
    selection-color: {p['text_primary']};
}}
QMainWindow, QDialog, QWidget#centralWidget {{
    background-color: {p['bg_canvas']};
}}
QWidget {{
    background-color: transparent;
}}

/* ── Structural Surfaces ── */
QWidget#leftPanel {{
    background-color: {p['bg_rail']};
    border-right: 1px solid {p['border_soft']};
}}
QWidget#rightPanel {{
    background-color: {p['bg_rail']};
    border-left: 1px solid {p['border_soft']};
}}
QWidget#centerPanel {{
    background-color: {p['bg_canvas']};
}}
QWidget#topBar {{
    background-color: {p['bg_rail']};
    border-bottom: 1px solid {p['border_soft']};
}}
QWidget#bottomBar {{
    background-color: {p['bg_rail']};
    border-top: 1px solid {p['border_soft']};
}}
QWidget#dialogHeader {{
    background-color: {p['bg_rail']};
    border-bottom: 1px solid {p['border']};
}}
QWidget#dialogFooter {{
    background-color: {p['bg_rail']};
    border-top: 1px solid {p['border']};
}}
QWidget#dialogBody {{
    background-color: {p['bg_canvas']};
}}

/* ── Typography ── */
QLabel#brandTitle {{
    color: {accent};
    font-size: 18px;
    font-weight: 800;
    letter-spacing: 3px;
}}
QLabel#brandSubtitle {{
    color: {p['text_dim']};
    font-size: 9px;
    font-weight: 600;
    letter-spacing: 1.5px;
}}
QLabel#greetingLabel {{
    color: {p['text_primary']};
    font-size: 14px;
    font-weight: 700;
}}
QLabel#statusLabel {{
    color: {p['text_muted']};
    font-size: 11px;
}}
QLabel#clockLabel {{
    color: {p['text_primary']};
    font-family: 'Cascadia Mono', 'Consolas', monospace;
    font-size: 18px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QLabel#dateLabel {{
    color: {p['text_muted']};
    font-size: 10px;
}}
QLabel#sectionHeader {{
    color: {p['text_dim']};
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.5px;
}}
QLabel#monoValue {{
    font-family: 'Cascadia Mono', 'Consolas', monospace;
    color: {p['text_primary']};
    font-size: 11px;
}}

/* ── Scroll Areas & Viewports (prevent Fusion light background) ── */
QScrollArea, QAbstractScrollArea {{
    border: none;
    background-color: transparent;
}}
QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 7px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {p['border']};
    border-radius: 3px;
    min-height: 28px;
}}
QScrollBar::handle:vertical:hover {{
    background: {rgba(accent, 0.55)};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

/* ── Inputs & Controls ── */
QLineEdit, QComboBox, QTimeEdit {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    color: {p['text_primary']};
    padding: 7px 11px;
    font-size: 12px;
}}
QLineEdit:focus, QComboBox:focus, QTimeEdit:focus {{
    border: 1px solid {accent};
}}
QLineEdit::placeholder {{
    color: {p['text_dim']};
}}
QLineEdit#commandInput {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    border-radius: 10px;
    color: {p['text_primary']};
    font-size: 13px;
    padding: 10px 14px;
}}
QLineEdit#commandInput:focus {{
    border: 1px solid {accent};
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox QAbstractItemView {{
    background-color: {p['bg_elevated']};
    border: 1px solid {p['border']};
    color: {p['text_primary']};
    selection-background-color: {rgba(accent, 0.25)};
    outline: none;
}}

/* ── Checkboxes & Sliders ── */
QCheckBox {{
    color: {p['text_primary']};
    font-size: 12px;
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {p['border']};
    background-color: {p['bg_surface']};
}}
QCheckBox::indicator:hover {{
    border: 1px solid {accent};
}}
QCheckBox::indicator:checked {{
    background-color: {accent};
    border: 1px solid {accent};
}}
QSlider::groove:horizontal {{
    background: {p['border']};
    height: 4px;
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {accent};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}}
QSlider::sub-page:horizontal {{
    background: {accent};
    border-radius: 2px;
}}

/* ── Tabs (Settings & Workspace Drawer) ── */
QTabWidget {{
    background-color: {p['bg_canvas']};
}}
QTabWidget::pane {{
    border: 1px solid {p['border_soft']};
    background-color: {p['bg_rail']};
    border-radius: 8px;
}}
QTabBar {{
    background-color: {p['bg_canvas']};
}}
QTabBar::tab {{
    background-color: {p['bg_surface']};
    color: {p['text_muted']};
    border: 1px solid {p['border_soft']};
    border-radius: 6px;
    padding: 6px 12px;
    margin-right: 4px;
    font-size: 11px;
    font-weight: 600;
}}
QTabBar::tab:selected {{
    background-color: {"#1c162e" if (assistant or "").lower() == "sora" else "#0c2233"};
    color: {accent};
    border: 1px solid {rgba(accent, 0.58)};
}}
QTabBar::tab:hover:!selected {{
    background-color: {p['bg_hover']};
    color: {p['text_primary']};
}}

/* ── Buttons ── */
QPushButton {{
    border-radius: 8px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#primaryBtn, QPushButton#sendButton {{
    background-color: {rgba(accent, 0.16)};
    border: 1px solid {rgba(accent, 0.55)};
    color: {accent};
    padding: 7px 14px;
}}
QPushButton#primaryBtn:hover, QPushButton#sendButton:hover {{
    background-color: {rgba(accent, 0.28)};
    border: 1px solid {accent};
}}
QPushButton#secondaryBtn, QPushButton#outlineBtn {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    color: {p['text_primary']};
    padding: 6px 13px;
}}
QPushButton#secondaryBtn:hover, QPushButton#outlineBtn:hover {{
    background-color: {p['bg_hover']};
    border: 1px solid {rgba(accent, 0.55)};
    color: {accent};
}}
QPushButton#iconButton {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    color: {p['text_muted']};
}}
QPushButton#iconButton:hover {{
    background-color: {p['bg_hover']};
    border: 1px solid {rgba(accent, 0.55)};
    color: {accent};
}}
QPushButton#quickAction {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    border-radius: 8px;
    color: {p['text_primary']};
    font-size: 11px;
    font-weight: 600;
    padding: 5px 12px;
}}
QPushButton#quickAction:hover {{
    background-color: {p['bg_hover']};
    border: 1px solid {rgba(accent, 0.55)};
    color: {accent};
}}
QPushButton#navItem {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    color: {p['text_muted']};
    text-align: left;
    padding: 6px 10px;
}}
QPushButton#navItem:hover {{
    background-color: {p['bg_surface']};
    color: {p['text_primary']};
}}
QPushButton#engineRow {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border_soft']};
    border-radius: 8px;
    color: {p['text_muted']};
    font-size: 11px;
    font-weight: 600;
    text-align: left;
    padding: 7px 12px;
}}
QPushButton#engineRow:hover {{
    background-color: {p['bg_hover']};
    color: {p['text_primary']};
}}
QPushButton#engineRowActive {{
    background-color: {rgba(accent, 0.16)};
    border: 1px solid {rgba(accent, 0.58)};
    border-radius: 8px;
    color: {accent};
    font-size: 11px;
    font-weight: 700;
    text-align: left;
    padding: 7px 12px;
}}
QPushButton#micPill {{
    background-color: {rgba(p['success'], 0.13)};
    border: 1px solid {rgba(p['success'], 0.45)};
    border-radius: 16px;
    color: #4ade80;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.8px;
    padding: 6px 15px;
}}
QPushButton#micPill:hover {{
    background-color: {rgba(p['success'], 0.22)};
}}
QPushButton#micPillMuted {{
    background-color: {rgba(p['danger'], 0.13)};
    border: 1px solid {rgba(p['danger'], 0.45)};
    border-radius: 16px;
    color: #fb7185;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.8px;
    padding: 6px 15px;
}}
QPushButton#stopSpeakBtn {{
    background-color: {rgba(p['warning'], 0.14)};
    border: 1px solid {rgba(p['warning'], 0.50)};
    border-radius: 16px;
    color: #fbbf24;
    font-size: 11px;
    font-weight: 700;
    padding: 6px 14px;
}}
QPushButton#stopSpeakBtn:hover {{
    background-color: {rgba(p['warning'], 0.25)};
}}
QPushButton#dangerBtn {{
    background-color: {rgba(p['danger'], 0.12)};
    border: 1px solid {rgba(p['danger'], 0.38)};
    color: #fb7185;
    padding: 5px 11px;
    font-size: 11px;
}}
QPushButton#dangerBtn:hover {{
    background-color: {rgba(p['danger'], 0.22)};
}}
QPushButton#compactPrimaryBtn {{
    background-color: {rgba(accent, 0.16)};
    border: 1px solid {rgba(accent, 0.55)};
    color: {accent};
    border-radius: 6px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#compactPrimaryBtn:hover {{
    background-color: {rgba(accent, 0.28)};
    border: 1px solid {accent};
}}
QPushButton#compactSecondaryBtn, QPushButton#clipItemBtn {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border']};
    color: {p['text_primary']};
    border-radius: 6px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#clipItemBtn {{
    text-align: left;
    font-weight: 500;
}}
QPushButton#compactSecondaryBtn:hover, QPushButton#clipItemBtn:hover {{
    background-color: {p['bg_hover']};
    border: 1px solid {rgba(accent, 0.55)};
    color: {accent};
}}
QPushButton#compactDangerBtn {{
    background-color: {rgba(p['danger'], 0.12)};
    border: 1px solid {rgba(p['danger'], 0.38)};
    color: #fb7185;
    border-radius: 6px;
    padding: 2px 10px;
    font-size: 11px;
    font-weight: 600;
}}
QPushButton#compactDangerBtn:hover {{
    background-color: {rgba(p['danger'], 0.22)};
}}
QFrame#fileChip {{
    background-color: {rgba(accent, 0.12)};
    border: 1px solid {rgba(accent, 0.45)};
    border-radius: 8px;
}}
QFrame#drawerCard {{
    background-color: {p['bg_surface']};
    border: 1px solid {p['border_soft']};
    border-radius: 8px;
}}

/* ── Progress & Tooltips ── */
QProgressBar {{
    background-color: {p['bg_surface']};
    border: none;
    border-radius: 3px;
}}
QProgressBar::chunk {{
    border-radius: 3px;
}}
QToolTip {{
    background-color: {p['bg_elevated']};
    border: 1px solid {p['border']};
    color: {p['text_primary']};
    font-size: 11px;
    padding: 5px 8px;
    border-radius: 6px;
}}
"""


MAIN_STYLESHEET = build_stylesheet("nova")


def vector_icon(name: str, color: str = "#90acc2", size: int = 16) -> QIcon:
    """Render clean, uniform-stroke geometric icons into QIcon."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(
        QColor(color),
        max(1.4, size / 10.5),
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    u = float(size) / 16.0

    def pt(x: float, y: float) -> QPointF:
        return QPointF(x * u, y * u)

    path = QPainterPath()

    if name == "mic":
        painter.drawRoundedRect(QRectF(5.5 * u, 2.0 * u, 5.0 * u, 7.5 * u), 2.5 * u, 2.5 * u)
        path.moveTo(3.5 * u, 7.5 * u)
        path.cubicTo(3.5 * u, 11.8 * u, 12.5 * u, 11.8 * u, 12.5 * u, 7.5 * u)
        painter.drawPath(path)
        painter.drawLine(pt(8, 11.2), pt(8, 14))
        painter.drawLine(pt(5.5, 14), pt(10.5, 14))

    elif name == "mic_off":
        painter.drawRoundedRect(QRectF(5.5 * u, 2.0 * u, 5.0 * u, 7.5 * u), 2.5 * u, 2.5 * u)
        path.moveTo(3.5 * u, 7.5 * u)
        path.cubicTo(3.5 * u, 11.8 * u, 12.5 * u, 11.8 * u, 12.5 * u, 7.5 * u)
        painter.drawPath(path)
        painter.drawLine(pt(8, 11.2), pt(8, 14))
        painter.drawLine(pt(2.5, 2.5), pt(13.5, 13.5))

    elif name == "send":
        path.moveTo(2.5 * u, 8.0 * u)
        path.lineTo(13.5 * u, 3.0 * u)
        path.lineTo(10.0 * u, 13.5 * u)
        path.lineTo(7.8 * u, 9.2 * u)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "stop":
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(4.0 * u, 4.0 * u, 8.0 * u, 8.0 * u), 1.5 * u, 1.5 * u)

    elif name == "settings":
        painter.drawEllipse(QRectF(5.5 * u, 5.5 * u, 5.0 * u, 5.0 * u))
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            painter.drawLine(
                pt(8 + math.cos(rad) * 4.2, 8 + math.sin(rad) * 4.2),
                pt(8 + math.cos(rad) * 6.3, 8 + math.sin(rad) * 6.3),
            )

    elif name == "history":
        painter.drawArc(QRectF(2.5 * u, 2.5 * u, 11 * u, 11 * u), 40 * 16, 285 * 16)
        painter.drawLine(pt(8, 5), pt(8, 8.2))
        painter.drawLine(pt(8, 8.2), pt(10.5, 9.8))

    elif name == "folder":
        path.moveTo(2.2 * u, 4.2 * u)
        path.lineTo(6.2 * u, 4.2 * u)
        path.lineTo(7.6 * u, 5.6 * u)
        path.lineTo(13.8 * u, 5.6 * u)
        path.lineTo(13.8 * u, 12.6 * u)
        path.lineTo(2.2 * u, 12.6 * u)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "chat":
        path.addRoundedRect(QRectF(2.2 * u, 2.6 * u, 11.6 * u, 8.6 * u), 2.0 * u, 2.0 * u)
        painter.drawPath(path)
        painter.drawLine(pt(5.2, 11.2), pt(4.0, 13.8))
        painter.drawLine(pt(4.0, 13.8), pt(7.8, 11.2))

    elif name == "fullscreen":
        for sx, sy, dx, dy in [(2.5, 2.5, 3, 3), (13.5, 2.5, -3, 3), (2.5, 13.5, 3, -3), (13.5, 13.5, -3, -3)]:
            painter.drawLine(pt(sx, sy), pt(sx + dx, sy))
            painter.drawLine(pt(sx, sy), pt(sx, sy + dy))

    elif name == "sun":
        painter.drawEllipse(QRectF(5.5 * u, 5.5 * u, 5.0 * u, 5.0 * u))
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            painter.drawLine(
                pt(8 + math.cos(rad) * 4.4, 8 + math.sin(rad) * 4.4),
                pt(8 + math.cos(rad) * 6.4, 8 + math.sin(rad) * 6.4),
            )

    elif name == "copy":
        painter.drawRoundedRect(QRectF(5.5 * u, 5.5 * u, 7.5 * u, 8.0 * u), 1.3 * u, 1.3 * u)
        painter.drawRoundedRect(QRectF(3.0 * u, 2.5 * u, 7.5 * u, 8.0 * u), 1.3 * u, 1.3 * u)

    elif name == "speaker":
        path.moveTo(2.8 * u, 6.2 * u)
        path.lineTo(5.6 * u, 6.2 * u)
        path.lineTo(9.0 * u, 3.2 * u)
        path.lineTo(9.0 * u, 12.8 * u)
        path.lineTo(5.6 * u, 9.8 * u)
        path.lineTo(2.8 * u, 9.8 * u)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawArc(QRectF(9.5 * u, 5.0 * u, 3.5 * u, 6.0 * u), -55 * 16, 110 * 16)

    elif name == "play":
        path.moveTo(4.5 * u, 3.0 * u)
        path.lineTo(12.5 * u, 8.0 * u)
        path.lineTo(4.5 * u, 13.0 * u)
        path.closeSubpath()
        painter.drawPath(path)

    elif name == "trash":
        painter.drawLine(pt(3.0, 4.5), pt(13.0, 4.5))
        painter.drawLine(pt(6.2, 4.5), pt(6.2, 3.0))
        painter.drawLine(pt(9.8, 4.5), pt(9.8, 3.0))
        painter.drawLine(pt(6.2, 3.0), pt(9.8, 3.0))
        painter.drawRoundedRect(QRectF(4.2 * u, 4.5 * u, 7.6 * u, 8.8 * u), 1.0 * u, 1.0 * u)

    elif name == "plus":
        painter.drawLine(pt(8, 3.2), pt(8, 12.8))
        painter.drawLine(pt(3.2, 8), pt(12.8, 8))

    elif name == "check":
        painter.drawLine(pt(3.2, 8.5), pt(6.4, 11.8))
        painter.drawLine(pt(6.4, 11.8), pt(12.8, 4.6))

    elif name == "close":
        painter.drawLine(pt(4.0, 4.0), pt(12.0, 12.0))
        painter.drawLine(pt(12.0, 4.0), pt(4.0, 12.0))

    elif name == "search":
        painter.drawEllipse(QRectF(2.8 * u, 2.8 * u, 7.6 * u, 7.6 * u))
        painter.drawLine(pt(9.6, 9.6), pt(13.4, 13.4))

    elif name == "bolt":
        path.moveTo(9.0 * u, 2.0 * u)
        path.lineTo(4.2 * u, 8.8 * u)
        path.lineTo(8.0 * u, 8.8 * u)
        path.lineTo(7.0 * u, 14.0 * u)
        path.lineTo(11.8 * u, 7.2 * u)
        path.lineTo(8.0 * u, 7.2 * u)
        path.closeSubpath()
        painter.drawPath(path)

    painter.end()
    return QIcon(pm)
