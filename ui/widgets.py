# ui/widgets.py
"""
High-FPS, non-blocking custom PyQt6 widgets:
  - CircularVisualizer: audio-reactive orb with pause-aware timer & cached geometry
  - WaveformBar: audio-reactive equalizer driven by live mic/TTS RMS
  - SystemMonitor: background QThread telemetry (CPU, RAM, real Network KB/s, GPU, Temp)
  - MessageCard: rich conversation card with Markdown/code formatting, Copy & Replay-TTS
"""
import html
import math
import os
import platform
import re
import subprocess
import time
from datetime import datetime

import psutil
from PyQt6.QtCore import Qt, QPointF, QRectF, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QRadialGradient
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from config.settings import C_NOVA, C_SORA
from ui.styles import PALETTE, rgba, vector_icon


def _hex(c: str) -> QColor:
    return QColor(c)


# ═══════════════════════════════════════════════════════════
# AUDIO-REACTIVE CIRCULAR VISUALIZER
# ═══════════════════════════════════════════════════════════
class CircularVisualizer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(220)
        self.setMinimumWidth(260)
        self._state = "idle"
        self._assistant = "nova"
        self._phase = 0.0
        self._audio_level = 0.0
        self._target_level = 0.0
        self._bars = [0.0] * 60
        self._rings = [
            {"r": 84, "speed": 0.45, "w": 1.1, "alpha": 70, "dash": 6, "gap": 4},
            {"r": 74, "speed": -0.65, "w": 1.0, "alpha": 50, "dash": 3, "gap": 7},
            {"r": 96, "speed": 0.25, "w": 0.9, "alpha": 35, "dash": 10, "gap": 6},
        ]
        self._ring_angles = [0.0] * len(self._rings)
        self._dots = [
            {"angle": i * 72.0, "r": 88, "phase": i * 1.1, "size": 2.4}
            for i in range(5)
        ]
        self._name_font = QFont("Segoe UI", 13, QFont.Weight.Bold)
        self._name_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 5)
        self._sub_font = QFont("Segoe UI", 7, QFont.Weight.DemiBold)
        self._sub_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.8)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    def set_compact(self, compact: bool) -> None:
        self.setFixedHeight(140 if compact else 220)
        self.update()

    def set_state(self, s: str) -> None:
        self._state = s
        # Throttle timer when sleeping/muted/idle to save CPU
        interval = 33 if s in ("listening", "speaking", "thinking") else 90
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)

    def set_assistant(self, a: str) -> None:
        self._assistant = (a or "nova").lower()
        self.update()

    def set_audio_level(self, level: float) -> None:
        self._target_level = max(0.0, min(1.0, float(level)))

    def set_paused(self, paused: bool) -> None:
        if paused:
            self._timer.stop()
        elif not self._timer.isActive():
            self._timer.start()

    def _color(self) -> QColor:
        if self._state == "muted":
            return _hex(PALETTE["danger"])
        if self._state == "sleeping":
            return _hex(PALETTE["warning"])
        return _hex(C_NOVA if self._assistant == "nova" else C_SORA)

    def _tick(self) -> None:
        self._phase += 0.045
        self._audio_level += (self._target_level - self._audio_level) * 0.35
        self._target_level *= 0.88

        for i, ring in enumerate(self._rings):
            mult = 1.6 if self._state == "speaking" else (1.1 if self._state == "listening" else 0.45)
            self._ring_angles[i] = (self._ring_angles[i] + ring["speed"] * mult) % 360

        amp = self._audio_level
        n = len(self._bars)
        for i in range(n):
            if self._state in ("listening", "speaking"):
                wave = math.sin(self._phase * 2.6 + i * 0.32) * 0.5 + 0.5
                base = 0.14 if self._state == "listening" else 0.20
                target = base + wave * (0.25 + amp * 0.72)
            elif self._state == "thinking":
                wave = math.sin(self._phase * 1.4 + i * 0.45) * 0.5 + 0.5
                target = 0.08 + wave * 0.25
            else:
                target = 0.03 + 0.03 * (math.sin(self._phase * 0.6 + i * 0.2) * 0.5 + 0.5)
            self._bars[i] += (target - self._bars[i]) * 0.28

        for d in self._dots:
            spd = 1.4 if self._state in ("listening", "speaking") else (0.5 if self._state == "thinking" else 0.15)
            d["angle"] = (d["angle"] + spd) % 360

        self.update()

    def paintEvent(self, event) -> None:
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        scale = min(1.0, (h - 14) / 206.0)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        col = self._color()

        p.save()
        p.translate(cx, cy)
        p.scale(scale, scale)

        # Ambient radial glow
        if self._state not in ("idle", "muted"):
            g = QRadialGradient(0, 0, 102)
            gc = QColor(col)
            gc.setAlpha(int(18 + self._audio_level * 40))
            g.setColorAt(0, gc)
            g.setColorAt(1, QColor(0, 0, 0, 0))
            p.setBrush(QBrush(g))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QRectF(-102, -102, 204, 204))

        # Rotating dashed telemetry rings
        for i, ring in enumerate(self._rings):
            rc = QColor(col)
            rc.setAlpha(ring["alpha"] if self._state != "idle" else ring["alpha"] // 2)
            pen = QPen(rc, ring["w"])
            pen.setStyle(Qt.PenStyle.DashLine)
            pen.setDashPattern([ring["dash"], ring["gap"]])
            pen.setDashOffset(self._ring_angles[i])
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            r = ring["r"]
            p.drawEllipse(QRectF(-r, -r, r * 2, r * 2))

        # Audio-reactive radial spectrum bars
        n = len(self._bars)
        inner_r = 49.0
        max_h = 26.0
        for i, val in enumerate(self._bars):
            ang = math.radians((360.0 / n) * i - 90.0)
            hl = val * max_h
            x1 = math.cos(ang) * inner_r
            y1 = math.sin(ang) * inner_r
            x2 = math.cos(ang) * (inner_r + hl)
            y2 = math.sin(ang) * (inner_r + hl)
            bc = QColor(col)
            bc.setAlpha(int(70 + min(1.0, val) * 185))
            p.setPen(QPen(bc, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

        # Core orb plate
        core_grad = QRadialGradient(0, 0, 46)
        core_bg = QColor("#070c16")
        core_grad.setColorAt(0, core_bg)
        core_grad.setColorAt(0.78, core_bg)
        edge_col = QColor(col)
        edge_col.setAlpha(48)
        core_grad.setColorAt(1, edge_col)
        p.setBrush(QBrush(core_grad))
        ring_col = QColor(col)
        ring_col.setAlpha(135)
        p.setPen(QPen(ring_col, 1.2))
        p.drawEllipse(QRectF(-46, -46, 92, 92))

        # Center persona label
        name = "N.O.V.A" if self._assistant == "nova" else "S.O.R.A"
        p.setFont(self._name_font)
        nc = QColor(col)
        nc.setAlpha(240)
        p.setPen(nc)
        p.drawText(QRectF(-50, -14, 100, 20), Qt.AlignmentFlag.AlignCenter, name)

        p.setFont(self._sub_font)
        sc = QColor(PALETTE["text_muted"])
        p.setPen(sc)
        state_lbl = self._state.upper()
        p.drawText(QRectF(-50, 7, 100, 14), Qt.AlignmentFlag.AlignCenter, state_lbl)

        # Orbiting dots
        for d in self._dots:
            ang = math.radians(d["angle"])
            dx = math.cos(ang) * d["r"]
            dy = math.sin(ang) * d["r"]
            pulse = math.sin(self._phase * 2.4 + d["phase"]) * 0.5 + 0.5
            dc = QColor(col)
            dc.setAlpha(int(80 + pulse * 165))
            dr = d["size"] + pulse * 1.1
            p.setBrush(QBrush(dc))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(dx, dy), dr, dr)

        p.restore()
        p.end()


# ═══════════════════════════════════════════════════════════
# AUDIO-REACTIVE WAVEFORM BAR
# ═══════════════════════════════════════════════════════════
class WaveformBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(28)
        self._state = "idle"
        self._assistant = "nova"
        self._phase = 0.0
        self._audio_level = 0.0
        self._target_level = 0.0
        self._bars = [0.0] * 48
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(35)

    def set_state(self, s: str) -> None:
        self._state = s
        interval = 35 if s in ("listening", "speaking", "thinking") else 95
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)

    def set_assistant(self, a: str) -> None:
        self._assistant = (a or "nova").lower()
        self.update()

    def set_audio_level(self, level: float) -> None:
        self._target_level = max(0.0, min(1.0, float(level)))

    def set_paused(self, paused: bool) -> None:
        if paused:
            self._timer.stop()
        elif not self._timer.isActive():
            self._timer.start()

    def _tick(self) -> None:
        self._phase += 0.12
        self._audio_level += (self._target_level - self._audio_level) * 0.35
        self._target_level *= 0.85
        amp = self._audio_level

        for i in range(len(self._bars)):
            if self._state in ("listening", "speaking"):
                wave = math.sin(self._phase + i * 0.36) * 0.5 + 0.5
                t = 0.12 + wave * (0.20 + amp * 0.80)
            elif self._state == "thinking":
                t = 0.12 + (math.sin(self._phase * 0.6 + i * 0.5) * 0.5 + 0.5) * 0.25
            else:
                t = 0.04
            self._bars[i] += (t - self._bars[i]) * 0.32
        self.update()

    def paintEvent(self, event) -> None:
        w, h = self.width(), self.height()
        mid = h / 2.0
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._state == "muted":
            col = _hex(PALETTE["danger"])
        elif self._state == "sleeping":
            col = _hex(PALETTE["warning"])
        else:
            col = _hex(C_NOVA if self._assistant == "nova" else C_SORA)

        n = len(self._bars)
        gap = 2
        bw = max(2, min(5, (w - n * gap) // n))
        tw = n * (bw + gap)
        ox = (w - tw) // 2
        for i, val in enumerate(self._bars):
            bh = max(1, int(min(1.0, val) * (mid - 2)))
            x = ox + i * (bw + gap)
            c = QColor(col)
            c.setAlpha(int(65 + min(1.0, val) * 190))
            p.setBrush(QBrush(c))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(x, mid - bh, bw, bh * 2), 1.5, 1.5)
        p.end()


# ═══════════════════════════════════════════════════════════
# OFF-THREAD SYSTEM TELEMETRY WORKER & WIDGET
# ═══════════════════════════════════════════════════════════
class _TelemetryWorker(QThread):
    metrics_ready = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = True
        self._start_t = time.time()
        self._last_net_bytes = 0
        self._last_net_t = 0.0
        self._has_nvidia_smi = True

    def stop(self) -> None:
        self._running = False
        self.wait(1500)

    def run(self) -> None:
        psutil.cpu_percent(interval=None)
        net0 = psutil.net_io_counters()
        self._last_net_bytes = net0.bytes_sent + net0.bytes_recv
        self._last_net_t = time.time()
        time.sleep(0.25)

        while self._running:
            data = self._collect()
            if self._running:
                self.metrics_ready.emit(data)
            for _ in range(20):
                if not self._running:
                    break
                time.sleep(0.1)

    def _collect(self) -> dict:
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory().percent

        now = time.time()
        net_now = psutil.net_io_counters()
        cur_bytes = net_now.bytes_sent + net_now.bytes_recv
        dt = max(0.2, now - self._last_net_t)
        net_kbps = max(0.0, (cur_bytes - self._last_net_bytes) / dt / 1024.0)
        self._last_net_bytes = cur_bytes
        self._last_net_t = now

        gpu = 0
        if self._has_nvidia_smi:
            try:
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                r = subprocess.run(
                    ["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=1.0,
                    creationflags=creationflags,
                )
                if r.returncode == 0 and r.stdout.strip():
                    gpu = int(r.stdout.strip().splitlines()[0])
                else:
                    self._has_nvidia_smi = False
            except Exception:
                self._has_nvidia_smi = False

        temp_c = 0.0
        try:
            temps = psutil.sensors_temperatures()
            if temps:
                temp_c = float(list(temps.values())[0][0].current)
        except Exception:
            pass

        up = int(now - self._start_t)
        try:
            procs = len(psutil.pids())
        except Exception:
            procs = 0

        return {
            "cpu": int(cpu),
            "mem": int(mem),
            "net_kbps": round(net_kbps, 1),
            "gpu": gpu,
            "temp": temp_c,
            "up": f"{up // 3600:02d}:{(up % 3600) // 60:02d}:{up % 60:02d}",
            "procs": str(procs),
            "os": platform.system().upper()[:3],
        }


class SystemMonitor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)
        self._bars: dict[str, QProgressBar] = {}
        self._vals: dict[str, QLabel] = {}

        stats = [
            ("CPU",     "#00d4ff", "%"),
            ("MEMORY",  "#fbbf24", "%"),
            ("NETWORK", "#22c55e", "KB/s"),
            ("GPU",     "#fb7185", "%"),
            ("TEMP",    "#f43f5e", "°C"),
        ]
        for name, color, unit in stats:
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(6)
            nl = QLabel(name)
            nl.setStyleSheet(f"color:{PALETTE['text_muted']}; font-size:9px; font-weight:700; letter-spacing:1px;")
            nl.setFixedWidth(56)
            vl = QLabel(f"0{unit}")
            vl.setStyleSheet(f"color:{color}; font-family:'Cascadia Mono','Consolas',monospace; font-size:10px; font-weight:700;")
            vl.setFixedWidth(64)
            vl.setAlignment(Qt.AlignmentFlag.AlignRight)
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setStyleSheet(
                f"QProgressBar{{background:{PALETTE['bg_surface']};border:none;border-radius:2px;}}"
                f"QProgressBar::chunk{{background:{color};border-radius:2px;}}"
            )
            rl.addWidget(nl)
            rl.addWidget(bar, 1)
            rl.addWidget(vl)
            self._bars[name] = bar
            self._vals[name] = vl
            self._layout.addWidget(row)

        div = QFrame()
        div.setFrameShape(QFrame.Shape.HLine)
        div.setStyleSheet(f"background:{PALETTE['border_soft']}; max-height:1px; border:none; margin:4px 0;")
        self._layout.addWidget(div)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(8)
        self._extra: dict[str, QLabel] = {}
        for key, label in [("UP", "UPTIME"), ("PROC", "PROCS"), ("OS", "OS")]:
            col = QVBoxLayout()
            col.setSpacing(1)
            kl = QLabel(label)
            kl.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:8px; font-weight:700; letter-spacing:1px;")
            vl = QLabel("—")
            vl.setStyleSheet(f"color:{PALETTE['text_primary']}; font-family:'Cascadia Mono','Consolas',monospace; font-size:11px; font-weight:700;")
            col.addWidget(kl)
            col.addWidget(vl)
            self._extra[key] = vl
            bottom_row.addLayout(col)
        self._layout.addLayout(bottom_row)

        self._worker = _TelemetryWorker(self)
        self._worker.metrics_ready.connect(self._apply_metrics)
        self._worker.start()

    def _apply_metrics(self, d: dict) -> None:
        self._bars["CPU"].setValue(d["cpu"])
        self._bars["MEMORY"].setValue(d["mem"])
        net_kbps = d["net_kbps"]
        self._bars["NETWORK"].setValue(min(100, int(net_kbps / 10)))
        self._bars["GPU"].setValue(d["gpu"])
        temp_c = d["temp"]
        self._bars["TEMP"].setValue(min(100, int(temp_c)))

        self._vals["CPU"].setText(f"{d['cpu']}%")
        self._vals["MEMORY"].setText(f"{d['mem']}%")
        self._vals["NETWORK"].setText(f"{net_kbps:.0f}KB/s" if net_kbps >= 10 else f"{net_kbps:.1f}KB/s")
        self._vals["GPU"].setText(f"{d['gpu']}%")
        self._vals["TEMP"].setText(f"{temp_c:.0f}°C" if temp_c else "N/A")

        temp_color = (
            PALETTE["success"] if temp_c < 60
            else (PALETTE["warning"] if temp_c < 80 else PALETTE["danger"])
        )
        self._bars["TEMP"].setStyleSheet(
            f"QProgressBar{{background:{PALETTE['bg_surface']};border:none;border-radius:2px;}}"
            f"QProgressBar::chunk{{background:{temp_color};border-radius:2px;}}"
        )
        self._vals["TEMP"].setStyleSheet(
            f"color:{temp_color}; font-family:'Cascadia Mono','Consolas',monospace; font-size:10px; font-weight:700;"
        )

        self._extra["UP"].setText(d["up"])
        self._extra["PROC"].setText(d["procs"])
        self._extra["OS"].setText(d["os"])

    def shutdown(self) -> None:
        self._worker.stop()


# ═══════════════════════════════════════════════════════════
# RICH MESSAGE CARD (Markdown/code + Copy + Replay TTS)
# ═══════════════════════════════════════════════════════════
def _format_rich_html(text: str) -> str:
    """Convert basic Markdown (code fences, inline code, bold, lists) to clean Qt RichText."""
    escaped = html.escape(text.strip())

    # Fenced code blocks
    def _code_block(match):
        code = match.group(2).strip("\n")
        return (
            f"<pre style='background:#080e18; border:1px solid #1a2c42; "
            f"padding:8px 10px; margin:6px 0; font-family:Cascadia Mono,Consolas,monospace; "
            f"font-size:11px; color:#d8eefc; white-space:pre-wrap;'>{code}</pre>"
        )

    escaped = re.sub(r"```(\w*)\n?([\s\S]*?)```", _code_block, escaped)
    escaped = re.sub(
        r"`([^`\n]+)`",
        r"<code style='background:#132033; padding:1px 4px; font-family:Cascadia Mono,Consolas,monospace; color:#7ee8ff;'>\1</code>",
        escaped,
    )
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", escaped)
    escaped = escaped.replace("\n", "<br>")
    return escaped


class MessageCard(QFrame):
    _TAG_STYLES = {
        "nova": ("NOVA",   PALETTE["nova"]),
        "sora": ("SORA",   PALETTE["sora"]),
        "user": ("YOU",    PALETTE["success"]),
        "sys":  ("SYSTEM", PALETTE["warning"]),
    }

    def __init__(
        self,
        who: str,
        text: str,
        source: str = "",
        engine: str = "",
        on_speak=None,
        parent=None,
    ):
        super().__init__(parent)
        self._raw_text = text
        self._who = who
        tag, color = self._TAG_STYLES.get(who, ("SYSTEM", PALETTE["text_muted"]))
        ts = datetime.now().strftime("%H:%M:%S")

        bg = "#0c1422" if who in ("nova", "sora") else ("#0b1915" if who == "user" else "#12151f")
        border = rgba(color, 0.32) if who in ("nova", "sora") else PALETTE["border_soft"]
        self.setStyleSheet(
            f"QFrame#msgCard{{background-color:{bg}; border:1px solid {border}; border-radius:10px;}}"
        )
        self.setObjectName("msgCard")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 10)
        lay.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(8)

        badge = QLabel(tag)
        badge.setStyleSheet(
            f"background-color:{rgba(color, 0.14)}; border:1px solid {rgba(color, 0.42)}; border-radius:5px;"
            f"color:{color}; font-size:9px; font-weight:700; padding:2px 7px;"
        )
        header.addWidget(badge)

        if engine:
            eng_lbl = QLabel(engine.upper())
            eng_lbl.setStyleSheet(
                f"background:{PALETTE['bg_surface']}; border:1px solid {PALETTE['border']};"
                f"border-radius:5px; color:{PALETTE['text_muted']}; font-size:9px; font-weight:600; padding:1px 6px;"
            )
            header.addWidget(eng_lbl)

        if source and who == "user":
            src_lbl = QLabel(source.upper())
            src_lbl.setStyleSheet(f"color:{PALETTE['text_dim']}; font-size:9px; font-weight:600;")
            header.addWidget(src_lbl)

        header.addStretch()

        ts_lbl = QLabel(ts)
        ts_lbl.setStyleSheet(
            f"color:{PALETTE['text_dim']}; font-family:'Cascadia Mono','Consolas',monospace; font-size:9px;"
        )
        header.addWidget(ts_lbl)

        if who in ("nova", "sora") and on_speak:
            speak_btn = QPushButton()
            speak_btn.setIcon(vector_icon("speaker", PALETTE["text_muted"], 13))
            speak_btn.setToolTip("Read aloud")
            speak_btn.setFixedSize(22, 22)
            speak_btn.setObjectName("iconButton")
            speak_btn.clicked.connect(lambda: on_speak(self._raw_text, self._who))
            header.addWidget(speak_btn)

        if who in ("nova", "sora", "user"):
            copy_btn = QPushButton()
            copy_btn.setIcon(vector_icon("copy", PALETTE["text_muted"], 13))
            copy_btn.setToolTip("Copy text")
            copy_btn.setFixedSize(22, 22)
            copy_btn.setObjectName("iconButton")
            copy_btn.clicked.connect(self._copy_text)
            header.addWidget(copy_btn)

        lay.addLayout(header)

        body = QLabel()
        body.setTextFormat(Qt.TextFormat.RichText)
        body.setText(_format_rich_html(text))
        body.setWordWrap(True)
        body.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        body.setStyleSheet(f"color:{PALETTE['text_primary']}; font-size:12.5px; line-height:1.45;")
        lay.addWidget(body)

    def _copy_text(self) -> None:
        cb = QApplication.clipboard()
        if cb:
            cb.setText(self._raw_text)


# Backward-compatible alias
LogEntry = MessageCard
