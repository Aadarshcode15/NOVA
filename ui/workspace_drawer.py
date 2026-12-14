# ui/workspace_drawer.py
"""
Interactive Right Workspace Drawer with live feature tabs:
  - Tasks & Reminders (CRUD checkboxes, quick add, upcoming reminders)
  - Journal (today's notes, quick add, morning briefing trigger)
  - Memory & Context (long-term memory facts + active file / clipboard inspect)
  - Macros (run/delete saved command routines)
  - Perf (live session latency metrics & engine call counts)
"""
from datetime import datetime, timedelta
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.styles import PALETTE, accent_for, rgba, vector_icon


class WorkspaceDrawer(QWidget):
    request_command = pyqtSignal(str)     # emit a command into main window router
    request_upload = pyqtSignal()
    request_clear_file = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("rightPanel")
        self.setFixedWidth(356)
        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        title = QLabel("WORKSPACE")
        title.setObjectName("sectionHeader")
        refresh_btn = QPushButton("Refresh")
        refresh_btn.setObjectName("secondaryBtn")
        refresh_btn.setFixedHeight(26)
        refresh_btn.clicked.connect(self.refresh_all)
        head.addWidget(title)
        head.addStretch()
        head.addWidget(refresh_btn)
        root.addLayout(head)

        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._tabs.addTab(self._build_tasks_tab(), "Tasks")
        self._tabs.addTab(self._build_journal_tab(), "Journal")
        self._tabs.addTab(self._build_memory_tab(), "Memory")
        self._tabs.addTab(self._build_macros_tab(), "Macros")
        self._tabs.addTab(self._build_perf_tab(), "Perf")
        self._tabs.currentChanged.connect(lambda _: self.refresh_all())
        root.addWidget(self._tabs, 1)

    # ── Helpers ─────────────────────────────────────────────
    def _scroll_container(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.viewport().setStyleSheet(f"background-color:{PALETTE['bg_rail']};")
        inner = QWidget()
        inner.setStyleSheet(f"background-color:{PALETTE['bg_rail']};")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 4, 2, 4)
        lay.setSpacing(6)
        lay.addStretch()
        scroll.setWidget(inner)
        return scroll, lay

    def _clear_box(self, lay: QVBoxLayout, keep_tail: int = 0) -> None:
        """Detach and hide child widgets immediately so re-renders never leave ghost frames."""
        while lay.count() > keep_tail:
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _clear_layout(self, lay: QVBoxLayout) -> None:
        self._clear_box(lay, keep_tail=1)

    # ── Tab 1: Tasks & Reminders ────────────────────────────
    def _build_tasks_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        # Compact Pomodoro Focus Timer card
        focus_card = QFrame()
        focus_card.setObjectName("drawerCard")
        fc_lay = QVBoxLayout(focus_card)
        fc_lay.setContentsMargins(9, 8, 9, 8)
        fc_lay.setSpacing(5)
        fc_top = QHBoxLayout()
        fc_hdr = QLabel("FOCUS TIMER")
        fc_hdr.setObjectName("sectionHeader")
        self._focus_count_lbl = QLabel("0 today")
        self._focus_count_lbl.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:10px;")
        fc_top.addWidget(fc_hdr)
        fc_top.addStretch()
        fc_top.addWidget(self._focus_count_lbl)
        fc_lay.addLayout(fc_top)

        self._focus_lbl = QLabel("Idle · 25:00 Pomodoro")
        self._focus_lbl.setStyleSheet(f"color:{PALETTE['text_primary']}; font-family:'Cascadia Mono','Consolas',monospace; font-size:11.5px; font-weight:700;")
        fc_lay.addWidget(self._focus_lbl)

        fc_btns = QHBoxLayout()
        fc_btns.setSpacing(5)
        self._focus_start_b = QPushButton("25m Focus")
        self._focus_start_b.setObjectName("compactPrimaryBtn")
        self._focus_start_b.setFixedHeight(26)
        self._focus_start_b.clicked.connect(self._on_focus_start)
        self._focus_pause_b = QPushButton("Pause")
        self._focus_pause_b.setObjectName("compactSecondaryBtn")
        self._focus_pause_b.setFixedHeight(26)
        self._focus_pause_b.clicked.connect(self._on_focus_pause_resume)
        self._focus_stop_b = QPushButton("Stop")
        self._focus_stop_b.setObjectName("compactDangerBtn")
        self._focus_stop_b.setFixedHeight(26)
        self._focus_stop_b.clicked.connect(self._on_focus_stop)
        fc_btns.addWidget(self._focus_start_b, 1)
        fc_btns.addWidget(self._focus_pause_b)
        fc_btns.addWidget(self._focus_stop_b)
        fc_lay.addLayout(fc_btns)
        lay.addWidget(focus_card)

        # Quick add task
        t_lbl = QLabel("TO-DO LIST")
        t_lbl.setObjectName("sectionHeader")
        lay.addWidget(t_lbl)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self._todo_input = QLineEdit()
        self._todo_input.setPlaceholderText("Add a task...")
        self._todo_input.returnPressed.connect(self._on_add_todo)
        self._todo_add_btn = QPushButton()
        self._todo_add_btn.setIcon(vector_icon("plus", PALETTE["nova"], 14))
        self._todo_add_btn.setObjectName("primaryBtn")
        self._todo_add_btn.setFixedSize(34, 34)
        self._todo_add_btn.clicked.connect(self._on_add_todo)
        add_row.addWidget(self._todo_input, 1)
        add_row.addWidget(self._todo_add_btn)
        lay.addLayout(add_row)

        self._todo_scroll, self._todo_lay = self._scroll_container()
        lay.addWidget(self._todo_scroll, 1)

        # Reminders
        r_lbl = QLabel("UPCOMING REMINDERS")
        r_lbl.setObjectName("sectionHeader")
        lay.addWidget(r_lbl)

        rem_row = QHBoxLayout()
        rem_row.setSpacing(6)
        self._rem_input = QLineEdit()
        self._rem_input.setPlaceholderText("Remind me to...")
        self._rem_mins = QComboBox()
        self._rem_mins.addItems(["10m", "30m", "1h", "3h"])
        self._rem_mins.setFixedWidth(68)
        self._rem_add_btn = QPushButton()
        self._rem_add_btn.setIcon(vector_icon("plus", PALETTE["nova"], 14))
        self._rem_add_btn.setObjectName("primaryBtn")
        self._rem_add_btn.setFixedSize(34, 34)
        self._rem_add_btn.clicked.connect(self._on_add_reminder)
        rem_row.addWidget(self._rem_input, 1)
        rem_row.addWidget(self._rem_mins)
        rem_row.addWidget(self._rem_add_btn)
        lay.addLayout(rem_row)

        self._rem_scroll, self._rem_lay = self._scroll_container()
        lay.addWidget(self._rem_scroll, 1)
        return w

    def _refresh_tasks(self) -> None:
        from actions.focus import get_focus_state
        from actions.todo import get_todos, toggle_todo_item, delete_todo_item
        from actions.reminder import list_reminders, delete_reminder

        self.update_focus_ui(get_focus_state())

        self._clear_layout(self._todo_lay)
        todos = get_todos()
        if not todos:
            empty = QLabel("No tasks yet. Type one above or say 'add buy milk to my to-do'.")
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px; padding:6px;")
            self._todo_lay.insertWidget(0, empty)
        else:
            for idx, item in enumerate(todos):
                card = QFrame()
                card.setObjectName("drawerCard")
                row = QHBoxLayout(card)
                row.setContentsMargins(8, 6, 8, 6)
                row.setSpacing(6)
                cb = QCheckBox(item["text"])
                cb.setChecked(item["done"])
                if item["done"]:
                    cb.setStyleSheet(f"color:{PALETTE['text_dim']}; text-decoration:line-through;")
                cb.toggled.connect(lambda state, i=idx: self._toggle_todo(i, state))
                del_btn = QPushButton()
                del_btn.setIcon(vector_icon("trash", PALETTE["text_dim"], 12))
                del_btn.setFixedSize(22, 22)
                del_btn.setObjectName("iconButton")
                del_btn.clicked.connect(lambda _, i=idx: self._delete_todo(i))
                row.addWidget(cb, 1)
                row.addWidget(del_btn)
                self._todo_lay.insertWidget(self._todo_lay.count() - 1, card)

        self._clear_layout(self._rem_lay)
        rems = list_reminders()
        if not rems:
            empty_r = QLabel("No upcoming reminders.")
            empty_r.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px; padding:6px;")
            self._rem_lay.insertWidget(0, empty_r)
        else:
            for r in rems:
                card = QFrame()
                card.setObjectName("drawerCard")
                row = QHBoxLayout(card)
                row.setContentsMargins(8, 6, 8, 6)
                col = QVBoxLayout()
                col.setSpacing(1)
                msg = QLabel(r["message"])
                msg.setWordWrap(True)
                msg.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:11px; font-weight:600;")
                try:
                    due_str = datetime.fromisoformat(r["due_at"]).strftime("%b %d, %I:%M %p").lstrip("0")
                except Exception:
                    due_str = r.get("due_at", "")
                due_lbl = QLabel(due_str)
                due_lbl.setStyleSheet(f"color:{PALETTE['warning']}; font-size:10px;")
                col.addWidget(msg)
                col.addWidget(due_lbl)
                del_r = QPushButton()
                del_r.setIcon(vector_icon("close", PALETTE["text_dim"], 12))
                del_r.setFixedSize(22, 22)
                del_r.setObjectName("iconButton")
                del_r.clicked.connect(lambda _, rid=r["id"]: self._delete_reminder(rid))
                row.addLayout(col, 1)
                row.addWidget(del_r)
                self._rem_lay.insertWidget(self._rem_lay.count() - 1, card)

    def update_focus_ui(self, st: dict) -> None:
        status = str((st or {}).get("status", "idle")).lower()
        rem = int((st or {}).get("remaining_secs", 0) or 0)
        sessions = int((st or {}).get("sessions_today", 0) or 0)
        self._focus_count_lbl.setText(f"{sessions} done today")
        if status == "idle":
            self._focus_lbl.setText("Idle · 25:00 ready")
            self._focus_lbl.setStyleSheet(f"color:{PALETTE['text_muted']}; font-family:'Cascadia Mono','Consolas',monospace; font-size:11.5px;")
            self._focus_pause_b.setText("Pause")
            self._focus_pause_b.setEnabled(False)
            self._focus_stop_b.setEnabled(False)
        else:
            mins, secs = rem // 60, rem % 60
            tag = "BREAK" if status == "break" else ("PAUSED" if status == "paused" else "FOCUS")
            col = PALETTE["success"] if status == "break" else (PALETTE["warning"] if status == "paused" else PALETTE["nova"])
            self._focus_lbl.setText(f"{tag} · {mins:02d}:{secs:02d}")
            self._focus_lbl.setStyleSheet(f"color:{col}; font-family:'Cascadia Mono','Consolas',monospace; font-size:12px; font-weight:700;")
            self._focus_pause_b.setText("Resume" if status == "paused" else "Pause")
            self._focus_pause_b.setEnabled(True)
            self._focus_stop_b.setEnabled(True)

    def _on_focus_start(self) -> None:
        from actions.focus import start_focus
        self.update_focus_ui(start_focus(25, "Focus (25m)"))

    def _on_focus_pause_resume(self) -> None:
        from actions.focus import get_focus_state, pause_focus, resume_focus
        if get_focus_state().get("status") == "paused":
            resume_focus()
        else:
            pause_focus()
        self.update_focus_ui(get_focus_state())

    def _on_focus_stop(self) -> None:
        from actions.focus import get_focus_state, stop_focus
        stop_focus()
        self.update_focus_ui(get_focus_state())

    def _on_add_todo(self) -> None:
        text = self._todo_input.text().strip()
        if not text:
            return
        from actions.todo import add_todo_item
        add_todo_item(text)
        self._todo_input.clear()
        self._refresh_tasks()

    def _toggle_todo(self, idx: int, state: bool) -> None:
        from actions.todo import toggle_todo_item
        toggle_todo_item(idx, state)
        self._refresh_tasks()

    def _delete_todo(self, idx: int) -> None:
        from actions.todo import delete_todo_item
        delete_todo_item(idx)
        self._refresh_tasks()

    def _on_add_reminder(self) -> None:
        msg = self._rem_input.text().strip()
        if not msg:
            return
        from actions.reminder import add_reminder, start_reminder_scheduler
        start_reminder_scheduler()
        mins_map = {"10m": 10, "30m": 30, "1h": 60, "3h": 180}
        mins = mins_map.get(self._rem_mins.currentText(), 15)
        add_reminder(msg, datetime.now() + timedelta(minutes=mins))
        self._rem_input.clear()
        self._refresh_tasks()

    def _delete_reminder(self, rem_id: str) -> None:
        from actions.reminder import delete_reminder
        delete_reminder(rem_id)
        self._refresh_tasks()

    # ── Tab 2: Journal ──────────────────────────────────────
    def _build_journal_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        lbl = QLabel("TODAY'S JOURNAL")
        lbl.setObjectName("sectionHeader")
        lay.addWidget(lbl)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self._journal_input = QLineEdit()
        self._journal_input.setPlaceholderText("Write a quick note...")
        self._journal_input.returnPressed.connect(self._on_add_journal)
        self._journal_add_btn = QPushButton()
        self._journal_add_btn.setIcon(vector_icon("plus", PALETTE["nova"], 14))
        self._journal_add_btn.setObjectName("primaryBtn")
        self._journal_add_btn.setFixedSize(34, 34)
        self._journal_add_btn.clicked.connect(self._on_add_journal)
        add_row.addWidget(self._journal_input, 1)
        add_row.addWidget(self._journal_add_btn)
        lay.addLayout(add_row)

        self._journal_scroll, self._journal_lay = self._scroll_container()
        lay.addWidget(self._journal_scroll, 1)

        brief_btn = QPushButton("Run Morning Briefing")
        brief_btn.setIcon(vector_icon("sun", PALETTE["nova"], 14))
        brief_btn.setObjectName("secondaryBtn")
        brief_btn.clicked.connect(lambda: self.request_command.emit("morning briefing"))
        lay.addWidget(brief_btn)
        return w

    def _refresh_journal(self) -> None:
        from actions.journal import get_entries_list
        self._clear_layout(self._journal_lay)
        entries = get_entries_list()
        if not entries:
            empty = QLabel("No journal notes today. Add one above or say 'add a voice note'.")
            empty.setWordWrap(True)
            empty.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px; padding:6px;")
            self._journal_lay.insertWidget(0, empty)
            return
        for e in reversed(entries):
            card = QFrame()
            card.setObjectName("drawerCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(9, 7, 9, 7)
            cl.setSpacing(2)
            tl = QLabel(e["time"])
            tl.setStyleSheet(f"color:{PALETTE['nova']}; font-family:'Cascadia Mono','Consolas',monospace; font-size:9px;")
            txt = QLabel(e["text"])
            txt.setWordWrap(True)
            txt.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:11px;")
            cl.addWidget(tl)
            cl.addWidget(txt)
            self._journal_lay.insertWidget(self._journal_lay.count() - 1, card)

    def _on_add_journal(self) -> None:
        text = self._journal_input.text().strip()
        if not text:
            return
        from actions.journal import add_entry_direct
        add_entry_direct(text)
        self._journal_input.clear()
        self._refresh_journal()

    # ── Tab 3: Memory & Active Context ──────────────────────
    def _build_memory_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        # Active file drop/upload box
        flbl = QLabel("ACTIVE FILE CONTEXT")
        flbl.setObjectName("sectionHeader")
        lay.addWidget(flbl)

        self._file_card = QFrame()
        self._file_card.setObjectName("drawerCard")
        fc_lay = QVBoxLayout(self._file_card)
        fc_lay.setContentsMargins(10, 8, 10, 8)
        fc_lay.setSpacing(6)
        self._file_status = QLabel("No file loaded")
        self._file_status.setWordWrap(True)
        self._file_status.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:11px;")
        fc_lay.addWidget(self._file_status)

        f_btns = QHBoxLayout()
        f_btns.setSpacing(6)
        upload_b = QPushButton("Upload File")
        upload_b.setObjectName("secondaryBtn")
        upload_b.clicked.connect(self.request_upload.emit)
        sum_b = QPushButton("Summarize")
        sum_b.setObjectName("primaryBtn")
        sum_b.clicked.connect(lambda: self.request_command.emit("summarize it"))
        clr_b = QPushButton("Clear")
        clr_b.setObjectName("dangerBtn")
        clr_b.clicked.connect(self.request_clear_file.emit)
        f_btns.addWidget(upload_b)
        f_btns.addWidget(sum_b)
        f_btns.addWidget(clr_b)
        fc_lay.addLayout(f_btns)
        lay.addWidget(self._file_card)

        # Opt-in Clipboard History Ring (last 15 copied items)
        clip_card = QFrame()
        clip_card.setObjectName("drawerCard")
        cl_lay = QVBoxLayout(clip_card)
        cl_lay.setContentsMargins(9, 8, 9, 8)
        cl_lay.setSpacing(5)
        cl_top = QHBoxLayout()
        cl_hdr = QLabel("CLIPBOARD RING")
        cl_hdr.setObjectName("sectionHeader")
        cl_clr = QPushButton("Clear")
        cl_clr.setObjectName("compactSecondaryBtn")
        cl_clr.setFixedHeight(24)
        cl_clr.clicked.connect(self._on_clear_clip_ring)
        cl_top.addWidget(cl_hdr)
        cl_top.addStretch()
        cl_top.addWidget(cl_clr)
        cl_lay.addLayout(cl_top)

        self._clip_ring_cb = QCheckBox("Record copied items (opt-in)")
        self._clip_ring_cb.toggled.connect(self._on_toggle_clip_ring)
        cl_lay.addWidget(self._clip_ring_cb)

        self._clip_ring_box = QVBoxLayout()
        self._clip_ring_box.setSpacing(3)
        cl_lay.addLayout(self._clip_ring_box)
        lay.addWidget(clip_card)

        mlbl = QLabel("LONG-TERM MEMORY")
        mlbl.setObjectName("sectionHeader")
        lay.addWidget(mlbl)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self._mem_input = QLineEdit()
        self._mem_input.setPlaceholderText("Remember that...")
        self._mem_input.returnPressed.connect(self._on_add_memory)
        self._mem_add_btn = QPushButton()
        self._mem_add_btn.setIcon(vector_icon("plus", PALETTE["nova"], 14))
        self._mem_add_btn.setObjectName("primaryBtn")
        self._mem_add_btn.setFixedSize(34, 34)
        self._mem_add_btn.clicked.connect(self._on_add_memory)
        add_row.addWidget(self._mem_input, 1)
        add_row.addWidget(self._mem_add_btn)
        lay.addLayout(add_row)

        self._mem_scroll, self._mem_lay = self._scroll_container()
        lay.addWidget(self._mem_scroll, 1)
        return w

    def _refresh_memory(self) -> None:
        from actions.file_analyzer import get_active
        from memory.memory_manager import list_memories

        act = get_active()
        if act.get("path"):
            self._file_status.setText(f"Loaded: {act['name']} ({act['type'] or 'file'})")
            self._file_status.setStyleSheet(f"color:{PALETTE['nova']}; font-size:11px; font-weight:600;")
        else:
            self._file_status.setText("No file loaded. Drop a file anywhere or click Upload.")
            self._file_status.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px;")

        self._refresh_clipboard_ring()
        self._clear_layout(self._mem_lay)
        mems = list_memories()
        if not mems:
            empty = QLabel("No stored facts yet.")
            empty.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px; padding:6px;")
            self._mem_lay.insertWidget(0, empty)
            return
        for m in mems:
            card = QFrame()
            card.setObjectName("drawerCard")
            row = QHBoxLayout(card)
            row.setContentsMargins(8, 6, 8, 6)
            col = QVBoxLayout()
            col.setSpacing(1)
            cat = QLabel(m["category"].upper())
            cat.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:8px; font-weight:700; letter-spacing:1px;")
            val = QLabel(m["value"])
            val.setWordWrap(True)
            val.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:11px;")
            col.addWidget(cat)
            col.addWidget(val)
            del_b = QPushButton()
            del_b.setIcon(vector_icon("trash", PALETTE["text_dim"], 12))
            del_b.setFixedSize(22, 22)
            del_b.setObjectName("iconButton")
            del_b.clicked.connect(lambda _, c=m["category"], k=m["key"]: self._delete_memory(c, k))
            row.addLayout(col, 1)
            row.addWidget(del_b)
            self._mem_lay.insertWidget(self._mem_lay.count() - 1, card)

    def _refresh_clipboard_ring(self) -> None:
        from actions.clipboard_assistant import get_clipboard_history, is_history_enabled
        from config import user_config
        enabled = bool(user_config.get("general.clipboard_history_enabled", False)) or is_history_enabled()
        self._clip_ring_cb.blockSignals(True)
        self._clip_ring_cb.setChecked(enabled)
        self._clip_ring_cb.blockSignals(False)

        self._clear_box(self._clip_ring_box, keep_tail=0)

        items = get_clipboard_history()[:4]
        if not items:
            lbl = QLabel("No items captured yet." if enabled else "Disabled — toggle above to save last 15 copies.")
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:10px;")
            self._clip_ring_box.addWidget(lbl)
            return

        for idx, item in enumerate(items, 1):
            b = QPushButton(f"{idx}. {item['preview'][:34]}")
            b.setObjectName("clipItemBtn")
            b.setFixedHeight(26)
            b.setToolTip("Copy back to clipboard")
            b.clicked.connect(lambda _, txt=item["text"]: self._copy_ring_item(txt))
            self._clip_ring_box.addWidget(b)

    def _on_toggle_clip_ring(self, checked: bool) -> None:
        from actions.clipboard_assistant import set_history_enabled
        from config import user_config
        user_config.set_value("general.clipboard_history_enabled", bool(checked))
        set_history_enabled(bool(checked))
        self._refresh_clipboard_ring()

    def _on_clear_clip_ring(self) -> None:
        from actions.clipboard_assistant import clear_clipboard_history
        clear_clipboard_history()
        self._refresh_clipboard_ring()

    def _copy_ring_item(self, txt: str) -> None:
        try:
            import pyperclip
            pyperclip.copy(txt)
        except Exception:
            pass

    def _on_add_memory(self) -> None:
        text = self._mem_input.text().strip()
        if not text:
            return
        from actions.memory_handler import _detect_category
        from memory.memory_manager import _make_memory_key, update_memory
        cat = _detect_category(text.lower())
        update_memory(cat, _make_memory_key(text), text)
        self._mem_input.clear()
        self._refresh_memory()

    def _delete_memory(self, category: str, key: str) -> None:
        from memory.memory_manager import forget_memory
        forget_memory(category, key)
        self._refresh_memory()

    # ── Tab 4: Profiles & Macros ────────────────────────────
    def _build_macros_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        lbl = QLabel("SMART PROFILES & ROUTINES")
        lbl.setObjectName("sectionHeader")
        lay.addWidget(lbl)

        # Inline Profile / Routine editor
        ed = QFrame()
        ed.setObjectName("drawerCard")
        ed_lay = QVBoxLayout(ed)
        ed_lay.setContentsMargins(8, 7, 8, 7)
        ed_lay.setSpacing(5)
        r1 = QHBoxLayout()
        r1.setSpacing(5)
        self._prof_name = QLineEdit()
        self._prof_name.setPlaceholderText("Profile name (e.g. Work Mode)")
        self._prof_after = QLineEdit()
        self._prof_after.setPlaceholderText("After 09:00")
        self._prof_after.setFixedWidth(96)
        r1.addWidget(self._prof_name, 1)
        r1.addWidget(self._prof_after)
        ed_lay.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(5)
        self._prof_steps = QLineEdit()
        self._prof_steps.setPlaceholderText("Steps: mute spotify; focus vs code")
        save_p = QPushButton("Save")
        save_p.setObjectName("primaryBtn")
        save_p.setFixedHeight(28)
        save_p.clicked.connect(self._on_save_profile)
        r2.addWidget(self._prof_steps, 1)
        r2.addWidget(save_p)
        ed_lay.addLayout(r2)
        lay.addWidget(ed)

        self._macro_scroll, self._macro_lay = self._scroll_container()
        lay.addWidget(self._macro_scroll, 1)
        return w

    def _on_save_profile(self) -> None:
        from actions.macros import save_profile
        name = self._prof_name.text().strip()
        raw_steps = self._prof_steps.text().strip()
        steps = [s.strip() for s in raw_steps.replace(";", "\n").splitlines() if s.strip()]
        if not name or not steps:
            return
        after = self._prof_after.text().strip()
        cond = {"after": after} if after else {}
        save_profile(name, steps, condition=cond)
        self._prof_name.clear()
        self._prof_steps.clear()
        self._prof_after.clear()
        self._refresh_macros()

    def _load_profile_into_editor(self, name: str, data: dict) -> None:
        self._prof_name.setText(name.title())
        self._prof_steps.setText("; ".join(data.get("steps") or []))
        cond = data.get("condition") or {}
        self._prof_after.setText(str(cond.get("after", "")))

    def _refresh_macros(self) -> None:
        from actions.macros import (
            delete_macro,
            delete_profile,
            list_macros,
            list_profiles,
            run_macro_by_name,
            run_profile_by_name,
        )
        self._clear_layout(self._macro_lay)
        profiles = list_profiles()
        macros = list_macros()

        for name, pdata in profiles.items():
            steps = pdata.get("steps") or []
            cond = pdata.get("condition") or {}
            card = QFrame()
            card.setObjectName("drawerCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(9, 8, 9, 8)
            cl.setSpacing(4)
            top = QHBoxLayout()
            nm = QLabel(name.title())
            nm.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:12px; font-weight:700;")
            edit_b = QPushButton("Edit")
            edit_b.setObjectName("compactSecondaryBtn")
            edit_b.setFixedHeight(26)
            edit_b.clicked.connect(lambda _, n=name, d=pdata: self._load_profile_into_editor(n, d))
            run_b = QPushButton("Run")
            run_b.setIcon(vector_icon("play", PALETTE["nova"], 12))
            run_b.setObjectName("compactPrimaryBtn")
            run_b.setFixedHeight(26)
            run_b.clicked.connect(lambda _, n=name: run_profile_by_name(n, source="text"))
            del_b = QPushButton()
            del_b.setIcon(vector_icon("trash", PALETTE["text_dim"], 12))
            del_b.setObjectName("iconButton")
            del_b.setFixedSize(26, 26)
            del_b.clicked.connect(lambda _, n=name: (delete_profile(n), self._refresh_macros()))
            top.addWidget(nm, 1)
            top.addWidget(edit_b)
            top.addWidget(run_b)
            top.addWidget(del_b)
            cl.addLayout(top)

            if cond:
                c_parts = [f"{k}:{v}" for k, v in cond.items()]
                c_lbl = QLabel("PROFILE · " + " ".join(c_parts))
                c_lbl.setStyleSheet(f"color:{PALETTE['nova']}; font-size:9px; font-weight:700;")
                cl.addWidget(c_lbl)

            steps_lbl = QLabel("  ->  ".join(steps))
            steps_lbl.setWordWrap(True)
            steps_lbl.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:10px;")
            cl.addWidget(steps_lbl)
            self._macro_lay.insertWidget(self._macro_lay.count() - 1, card)

        if not macros and not profiles:
            empty = QLabel("No saved profiles or routines yet.")
            empty.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:11px; padding:6px;")
            self._macro_lay.insertWidget(0, empty)
            return

        for name, steps in macros.items():
            card = QFrame()
            card.setObjectName("drawerCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(9, 8, 9, 8)
            cl.setSpacing(4)
            top = QHBoxLayout()
            nm = QLabel(name.title())
            nm.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:12px; font-weight:700;")
            run_b = QPushButton("Run")
            run_b.setIcon(vector_icon("play", PALETTE["nova"], 12))
            run_b.setObjectName("compactPrimaryBtn")
            run_b.setFixedHeight(26)
            run_b.clicked.connect(lambda _, n=name: run_macro_by_name(n, source="text"))
            del_b = QPushButton()
            del_b.setIcon(vector_icon("trash", PALETTE["text_dim"], 12))
            del_b.setObjectName("iconButton")
            del_b.setFixedSize(26, 26)
            del_b.clicked.connect(lambda _, n=name: (delete_macro(n), self._refresh_macros()))
            top.addWidget(nm, 1)
            top.addWidget(run_b)
            top.addWidget(del_b)
            cl.addLayout(top)

            steps_lbl = QLabel("  ->  ".join(steps))
            steps_lbl.setWordWrap(True)
            steps_lbl.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:10px;")
            cl.addWidget(steps_lbl)
            self._macro_lay.insertWidget(self._macro_lay.count() - 1, card)

    # ── Tab 5: Performance & Telemetry ──────────────────────
    def _build_perf_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        lbl = QLabel("SESSION LATENCY & ENGINES")
        lbl.setObjectName("sectionHeader")
        lay.addWidget(lbl)

        self._perf_summary = QLabel("No commands executed this session yet.")
        self._perf_summary.setWordWrap(True)
        self._perf_summary.setStyleSheet(
            f"background:{PALETTE['bg_surface']}; border:1px solid {PALETTE['border_soft']};"
            f"border-radius:8px; padding:10px; font-family:'Cascadia Mono','Consolas',monospace;"
            f"font-size:10.5px; color:{PALETTE['text_primary']};"
        )
        lay.addWidget(self._perf_summary)

        rlbl = QLabel("RECENT TURNS")
        rlbl.setObjectName("sectionHeader")
        lay.addWidget(rlbl)

        self._perf_scroll, self._perf_lay = self._scroll_container()
        lay.addWidget(self._perf_scroll, 1)
        return w

    def _refresh_perf(self) -> None:
        from core.engine import get_engine_stats
        from core.perf import get_recent_turns, get_session_stats

        stats = get_session_stats()
        eng_stats = get_engine_stats()
        lines = [
            f"Calls  Gemini:{eng_stats.get('gemini', 0)}  Groq:{eng_stats.get('groq', 0)}  Ollama:{eng_stats.get('ollama', 0)}"
        ]
        if stats:
            for st in ("stt", "intent", "llm", "first_audio", "total"):
                if st in stats:
                    s = stats[st]
                    lines.append(f"{st:11s} avg {s['avg']:.0f}ms  (min {s['min']:.0f} / max {s['max']:.0f})")
        else:
            lines.append("Run voice or typed commands to measure stage timings.")
        self._perf_summary.setText("\n".join(lines))

        self._clear_layout(self._perf_lay)
        for t in reversed(get_recent_turns(limit=12)):
            card = QFrame()
            card.setObjectName("drawerCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 6, 8, 6)
            cl.setSpacing(2)
            head = QLabel(f"[{t.get('source', 'voice').upper()}] {t.get('total', 0):.0f}ms — {t.get('preview', '')}")
            head.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:10.5px; font-weight:600;")
            stages = " | ".join(f"{k}:{t[k]:.0f}ms" for k in ("stt", "intent", "llm", "first_audio") if k in t)
            sub = QLabel(stages or "instant")
            sub.setStyleSheet(f"color:{PALETTE['text_muted']}; font-family:'Cascadia Mono','Consolas',monospace; font-size:9.5px;")
            cl.addWidget(head)
            cl.addWidget(sub)
            self._perf_lay.insertWidget(self._perf_lay.count() - 1, card)

    def set_assistant(self, assistant: str) -> None:
        accent = accent_for(assistant)
        for btn in (self._todo_add_btn, self._rem_add_btn, self._journal_add_btn, self._mem_add_btn):
            btn.setIcon(vector_icon("plus", accent, 14))
        self.refresh_all()

    def refresh_all(self) -> None:
        idx = self._tabs.currentIndex()
        if idx == 0:
            self._refresh_tasks()
        elif idx == 1:
            self._refresh_journal()
        elif idx == 2:
            self._refresh_memory()
        elif idx == 3:
            self._refresh_macros()
        elif idx == 4:
            self._refresh_perf()
