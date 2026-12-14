# ui/history_search.py
"""Unified themed Conversation History search dialog with assistant/role filters."""
from datetime import datetime
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.engine import get_assistant
from ui.styles import PALETTE, accent_for, build_stylesheet, rgba, vector_icon


def _format_time(ts_str: str) -> str:
    try:
        dt = datetime.fromisoformat(ts_str)
        now = datetime.now()
        if dt.date() == now.date():
            return dt.strftime("Today, %I:%M %p").replace(" 0", " ")
        if (now.date() - dt.date()).days == 1:
            return dt.strftime("Yesterday, %I:%M %p").replace(" 0", " ")
        return dt.strftime("%b %d, %I:%M %p").replace(" 0", " ")
    except Exception:
        return ts_str


class _ResultCard(QFrame):
    def __init__(self, timestamp: str, assistant: str, role: str, content: str):
        super().__init__()
        self._content = content
        self.setObjectName("drawerCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(5)

        header = QHBoxLayout()
        who_color = (
            PALETTE["success"] if role == "user"
            else (PALETTE["nova"] if assistant == "nova" else PALETTE["sora"])
        )
        who_text = "YOU" if role == "user" else assistant.upper()
        who_lbl = QLabel(who_text)
        who_lbl.setStyleSheet(
            f"background-color:{rgba(who_color, 0.16)}; border:1px solid {rgba(who_color, 0.45)}; border-radius:4px;"
            f"color:{who_color}; font-size:9px; font-weight:700; padding:1px 6px;"
        )
        time_lbl = QLabel(_format_time(timestamp))
        time_lbl.setStyleSheet(
            f"color:{PALETTE['text_dim']}; font-family:'Cascadia Mono','Consolas',monospace; font-size:10px;"
        )
        copy_btn = QPushButton()
        copy_btn.setIcon(vector_icon("copy", PALETTE["text_muted"], 12))
        copy_btn.setObjectName("iconButton")
        copy_btn.setFixedSize(22, 22)
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self._content))

        header.addWidget(who_lbl)
        header.addStretch()
        header.addWidget(time_lbl)
        header.addWidget(copy_btn)
        lay.addLayout(header)

        preview = content[:420] + ("..." if len(content) > 420 else "")
        content_lbl = QLabel(preview)
        content_lbl.setWordWrap(True)
        content_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content_lbl.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:12px;")
        lay.addWidget(content_lbl)


class HistorySearchPanel(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("N.O.V.A — Conversation History")
        self.setMinimumSize(600, 600)
        self.resize(640, 640)
        self.setStyleSheet(build_stylesheet(get_assistant()))
        self._build_ui()
        self._do_search()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QWidget()
        header.setObjectName("dialogHeader")
        header.setFixedHeight(48)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(18, 0, 18, 0)
        title = QLabel("CONVERSATION HISTORY")
        title.setObjectName("brandTitle")
        title.setStyleSheet("font-size:13px; letter-spacing:3px;")
        hl.addWidget(title)
        hl.addStretch()
        root.addWidget(header)

        body = QWidget()
        body.setObjectName("dialogBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._search_box = QLineEdit()
        self._search_box.setPlaceholderText("Search past messages...")
        self._search_box.returnPressed.connect(self._do_search)

        self._filter_combo = QComboBox()
        self._filter_combo.addItem("All", ("", ""))
        self._filter_combo.addItem("NOVA", ("nova", ""))
        self._filter_combo.addItem("SORA", ("sora", ""))
        self._filter_combo.addItem("You only", ("", "user"))
        self._filter_combo.currentIndexChanged.connect(self._do_search)

        search_btn = QPushButton("Search")
        search_btn.setIcon(vector_icon("search", accent_for(get_assistant()), 14))
        search_btn.setObjectName("primaryBtn")
        search_btn.clicked.connect(self._do_search)

        row.addWidget(self._search_box, 1)
        row.addWidget(self._filter_combo)
        row.addWidget(search_btn)
        lay.addLayout(row)

        self._stats_lbl = QLabel("")
        self._stats_lbl.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px;")
        lay.addWidget(self._stats_lbl)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.viewport().setStyleSheet(f"background-color:{PALETTE['bg_canvas']};")
        self._results_widget = QWidget()
        self._results_widget.setStyleSheet(f"background-color:{PALETTE['bg_canvas']};")
        self._results_layout = QVBoxLayout(self._results_widget)
        self._results_layout.setSpacing(8)
        self._results_layout.addStretch()
        self._scroll.setWidget(self._results_widget)
        lay.addWidget(self._scroll, 1)

        root.addWidget(body, 1)

    def _clear_results(self) -> None:
        while self._results_layout.count() > 1:
            item = self._results_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _do_search(self) -> None:
        from core.conversation_log import get_recent, get_stats, search

        text = self._search_box.text().strip()
        asst, role = self._filter_combo.currentData()

        if not text and not role:
            rows = get_recent(limit=30, assistant=asst or None)
            stats = get_stats()
            since = f" since {stats['since'][:10]}" if stats.get("since") else ""
            self._stats_lbl.setText(f"{stats['total']} messages logged{since} (showing latest {len(rows)})")
            self._populate(rows, "No conversation history yet.")
            return

        rows = search(text, limit=35, assistant=asst or None, role=role or None)
        label = f' for "{text}"' if text else ""
        self._stats_lbl.setText(f'{len(rows)} result{"s" if len(rows) != 1 else ""}{label}')
        self._populate(rows, f'No results found{label}.')

    def _populate(self, rows: list, empty_msg: str) -> None:
        self._clear_results()
        if not rows:
            empty = QLabel(empty_msg)
            empty.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:12px; padding:24px;")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._results_layout.insertWidget(0, empty)
            return
        for ts, assistant, role, content in rows:
            card = _ResultCard(ts, assistant, role, content)
            self._results_layout.insertWidget(self._results_layout.count() - 1, card)
