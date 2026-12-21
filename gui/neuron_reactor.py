"""
Center Stage Neuron / Arc-Reactor core and paired audio waveform bar widgets.

Painted cleanly with PyQt6 QPainter; reacts smoothly to HUD states:
STANDBY, LISTENING, PTT, SPEAKING, THINKING, PROCESSING, MUTED, ERROR.
"""
from __future__ import annotations

import io
import math
import random
import time
from typing import Any

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QPixmap,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .neuron_theme import (
    NEURON_THEME,
    build_badge_stylesheet,
    build_panel_stylesheet,
    get_state_badge,
    mono_font,
    qcol,
    resolve_hud_state,
    ui_font,
)


class NeuronReactorWidget(QWidget):
    """
    Animated Neuron / Arc-Reactor core painted with QPainter.

    Features:
    - Layered concentric rotating segmented arcs
    - Neural-node constellation dots & synaptic connecting lines
    - Radial CPU / MEM / NET arc readouts around the outer ring
    - State-reactive color, halo, and speed shifts
    """

    def __init__(
        self,
        face_path: str = "",
        assistant_name: str = "VISION",
        theme: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(300, 280)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._theme = dict(theme or NEURON_THEME)
        self.muted = False
        self.speaking = False
        self.state = "STANDBY"
        self._assistant_name = assistant_name

        # Radial telemetry values
        self._cpu_pct = 0.0
        self._mem_pct = 0.0
        self._net_pct = 0.0
        self._net_label = "0KB/s"

        # Animation state
        self._tick = 0
        self._scale = 1.0
        self._tgt_scale = 1.0
        self._halo = 65.0
        self._tgt_halo = 65.0
        self._last_t = time.monotonic()
        self._scan = 0.0
        self._scan2 = 180.0
        self._rings = [0.0, 120.0, 240.0]
        self._pulses: list[float] = [0.0, 55.0]
        self._particles: list[list[float]] = []

        # Deterministic neural constellation nodes: (base_angle_rad, radius_norm, phase, speed)
        rng = random.Random(42)
        self._nodes: list[tuple[float, float, float, float]] = [
            (
                (i / 18.0) * 2.0 * math.pi + rng.uniform(-0.14, 0.14),
                rng.uniform(0.36, 0.56),
                rng.uniform(0.0, 2.0 * math.pi),
                rng.uniform(0.008, 0.022) * (1 if i % 2 == 0 else -1),
            )
            for i in range(18)
        ]

        self._face_px: QPixmap | None = None
        if face_path:
            self._load_face(face_path)

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(16)

    def set_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.update()

    def set_telemetry(self, cpu: float, mem: float, net_pct: float, net_label: str = "") -> None:
        self._cpu_pct = max(0.0, min(100.0, float(cpu)))
        self._mem_pct = max(0.0, min(100.0, float(mem)))
        self._net_pct = max(0.0, min(100.0, float(net_pct)))
        if net_label:
            self._net_label = net_label

    def set_state(self, state: str, muted: bool | None = None, speaking: bool | None = None) -> None:
        if muted is not None:
            self.muted = muted
        if speaking is not None:
            self.speaking = speaking
        self.state = state

    def _load_face(self, path: str) -> None:
        try:
            from PIL import Image, ImageDraw

            img = Image.open(path).convert("RGBA")
            sz = min(img.size)
            img = img.resize((sz, sz), Image.LANCZOS)
            mk = Image.new("L", (sz, sz), 0)
            ImageDraw.Draw(mk).ellipse((2, 2, sz - 2, sz - 2), fill=255)
            img.putalpha(mk)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            px = QPixmap()
            px.loadFromData(buf.getvalue())
            self._face_px = px if not px.isNull() else None
        except Exception:
            self._face_px = None

    def _step(self) -> None:
        self._tick += 1
        hud_state = resolve_hud_state(self.state, muted=self.muted, speaking=self.speaking)
        now = time.monotonic()

        interval = 0.12 if hud_state in ("SPEAKING", "PTT") else 0.45
        if now - self._last_t > interval:
            if hud_state == "SPEAKING":
                self._tgt_scale = random.uniform(1.05, 1.13)
                self._tgt_halo = random.uniform(145, 195)
            elif hud_state == "PTT":
                self._tgt_scale = random.uniform(1.03, 1.08)
                self._tgt_halo = random.uniform(125, 165)
            elif hud_state == "LISTENING":
                self._tgt_scale = random.uniform(1.005, 1.028)
                self._tgt_halo = random.uniform(85, 115)
            elif hud_state in ("THINKING", "PROCESSING"):
                self._tgt_scale = random.uniform(1.01, 1.04)
                self._tgt_halo = random.uniform(95, 130)
            elif hud_state == "MUTED":
                self._tgt_scale = 0.985
                self._tgt_halo = 26.0
            elif hud_state == "ERROR":
                self._tgt_scale = random.uniform(1.0, 1.04)
                self._tgt_halo = random.uniform(90, 155)
            else:  # STANDBY
                self._tgt_scale = random.uniform(0.998, 1.008)
                self._tgt_halo = random.uniform(52, 74)
            self._last_t = now

        lerp = 0.34 if hud_state in ("SPEAKING", "PTT") else 0.14
        self._scale += (self._tgt_scale - self._scale) * lerp
        self._halo += (self._tgt_halo - self._halo) * lerp

        if hud_state == "SPEAKING":
            speeds = [1.45, -1.05, 2.2]
            scan_spd = (3.1, -2.1)
        elif hud_state == "PTT":
            speeds = [1.15, -0.85, 1.75]
            scan_spd = (2.4, -1.5)
        elif hud_state in ("THINKING", "PROCESSING"):
            speeds = [1.0, -0.75, 1.4]
            scan_spd = (2.2, -1.4)
        elif hud_state == "LISTENING":
            speeds = [0.7, -0.45, 1.05]
            scan_spd = (1.5, -0.9)
        elif hud_state == "MUTED":
            speeds = [0.18, -0.12, 0.28]
            scan_spd = (0.35, -0.25)
        else:  # STANDBY / ERROR
            speeds = [0.42, -0.28, 0.68]
            scan_spd = (0.95, -0.55)

        for i, spd in enumerate(speeds):
            self._rings[i] = (self._rings[i] + spd) % 360.0

        self._scan = (self._scan + scan_spd[0]) % 360.0
        self._scan2 = (self._scan2 + scan_spd[1]) % 360.0

        fw = min(self.width(), self.height())
        lim = fw * 0.56
        p_spd = 3.8 if hud_state in ("SPEAKING", "PTT") else 1.7
        self._pulses = [r + p_spd for r in self._pulses if r + p_spd < lim]
        spawn_prob = (
            0.075 if hud_state == "SPEAKING"
            else 0.05 if hud_state in ("PTT", "LISTENING")
            else 0.015
        )
        if hud_state != "MUTED" and len(self._pulses) < 3 and random.random() < spawn_prob:
            self._pulses.append(fw * 0.14)

        if hud_state in ("SPEAKING", "PTT") and random.random() < 0.28:
            cx, cy = self.width() / 2.0, self.height() / 2.0
            ang = random.uniform(0, 2.0 * math.pi)
            r_s = fw * 0.22
            self._particles.append([
                cx + math.cos(ang) * r_s,
                cy + math.sin(ang) * r_s,
                math.cos(ang) * random.uniform(0.8, 2.1),
                math.sin(ang) * random.uniform(0.8, 2.1) - 0.25,
                1.0,
            ])
        self._particles = [
            [pt[0] + pt[2], pt[1] + pt[3], pt[2] * 0.97, pt[3] * 0.97, pt[4] - 0.03]
            for pt in self._particles
            if pt[4] > 0
        ]
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        t = self._theme
        badge = get_state_badge(self.state, muted=self.muted, speaking=self.speaking, theme=t)
        hud_state = badge["key"]
        core_col = badge["core_accent"]
        sec_col = badge["secondary"]

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        fw = min(w, h)

        # Deep slate/navy backdrop + subtle central radial glow
        p.fillRect(self.rect(), qcol(t["BG"]))
        bg_glow = QRadialGradient(QPointF(cx, cy), fw * 0.62)
        bg_glow.setColorAt(0.0, qcol(core_col, 34 if hud_state != "MUTED" else 14))
        bg_glow.setColorAt(0.55, qcol(t["PANEL"], 80))
        bg_glow.setColorAt(1.0, qcol(t["BG"], 0))
        p.fillRect(self.rect(), QBrush(bg_glow))

        # Subtle synaptic grid dots
        p.setPen(QPen(qcol(t["GRID"], 170), 1))
        for gx in range(16, w, 36):
            for gy in range(16, h, 36):
                p.drawPoint(gx, gy)

        # Neural-node constellation & synaptic connecting lines
        speed_mult = badge["pulse_speed"]
        node_pts: list[QPointF] = []
        for idx, (base_ang, r_norm, phase, ang_spd) in enumerate(self._nodes):
            ang = base_ang + self._tick * ang_spd * 0.28 * speed_mult
            rad = fw * (r_norm + 0.015 * math.sin(self._tick * 0.04 + phase))
            node_pts.append(QPointF(cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))

        max_dist = fw * 0.29
        for i in range(len(node_pts)):
            for j in range(i + 1, len(node_pts)):
                dx = node_pts[i].x() - node_pts[j].x()
                dy = node_pts[i].y() - node_pts[j].y()
                dist = math.hypot(dx, dy)
                if dist < max_dist:
                    strength = 1.0 - (dist / max_dist)
                    alpha = int((48 if hud_state == "MUTED" else 110) * strength)
                    p.setPen(QPen(qcol(core_col if (i + j) % 3 == 0 else t["SYNAPSE"], alpha), 1.0))
                    p.drawLine(node_pts[i], node_pts[j])

        for idx, pt in enumerate(node_pts):
            pulse = 0.5 + 0.5 * math.sin(self._tick * 0.07 * speed_mult + idx)
            alpha = int((70 if hud_state == "MUTED" else 185) * (0.45 + 0.55 * pulse))
            dot_col = sec_col if (hud_state in ("SPEAKING", "PTT") and idx % 4 == 0) else core_col
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(dot_col, alpha // 3)))
            p.drawEllipse(pt, 4.2, 4.2)
            p.setBrush(QBrush(qcol(dot_col, alpha)))
            p.drawEllipse(pt, 2.0, 2.0)

        # Expanding pulse ripples
        for pr in self._pulses:
            fade = max(0.0, 1.0 - pr / (fw * 0.56))
            p.setPen(QPen(qcol(core_col, int(190 * fade)), 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx - pr, cy - pr, pr * 2.0, pr * 2.0))

        # Outer radial telemetry arcs: CPU (top-left), MEM (top-right), NET (bottom)
        self._paint_radial_readouts(p, cx, cy, fw, t, core_col)

        # Layered concentric rotating arcs
        arc_specs = [
            (0.39, 2.8, 105, 75, core_col),
            (0.33, 2.0, 74, 46, sec_col if hud_state in ("SPEAKING", "THINKING", "PTT") else t["PRI_DIM"]),
            (0.27, 1.4, 54, 36, core_col),
        ]
        for idx, (r_frac, width_r, arc_len, gap, col_hex) in enumerate(arc_specs):
            ring_r = fw * r_frac
            base = self._rings[idx]
            alpha = max(35, min(240, int(self._halo * (1.05 - idx * 0.16))))
            pen = QPen(qcol(col_hex, alpha), width_r)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            rect = QRectF(cx - ring_r, cy - ring_r, ring_r * 2.0, ring_r * 2.0)
            angle = base
            while angle < base + 360.0:
                p.drawArc(rect, int(angle * 16), int(arc_len * 16))
                angle += arc_len + gap

        # Dual scanner arcs
        sr = fw * 0.42
        sa = max(40, min(245, int(self._halo * 1.35)))
        ex = 74 if hud_state in ("SPEAKING", "PTT") else 46
        srect = QRectF(cx - sr, cy - sr, sr * 2.0, sr * 2.0)
        p.setPen(QPen(qcol(core_col, sa), 2.2))
        p.drawArc(srect, int(self._scan * 16), int(ex * 16))
        p.setPen(QPen(qcol(sec_col, sa // 2), 1.4))
        p.drawArc(srect, int(self._scan2 * 16), int(ex * 16))

        # Degree tick marks on perimeter ring
        t_out, t_in = fw * 0.415, fw * 0.398
        p.setPen(QPen(qcol(t["BORDER_B"], 190), 1))
        for deg in range(0, 360, 10):
            rad = math.radians(deg)
            inn = t_in - 3.0 if deg % 30 == 0 else t_in
            p.drawLine(
                QPointF(cx + t_out * math.cos(rad), cy - t_out * math.sin(rad)),
                QPointF(cx + inn * math.cos(rad), cy - inn * math.sin(rad)),
            )

        # Central core (face image if available, else Neuron synaptic core)
        self._paint_core(p, cx, cy, fw, t, core_col, sec_col, hud_state)

        # Energetic particles
        for pt in self._particles:
            alpha = max(0, min(255, int(pt[4] * 240)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(sec_col if hud_state == "SPEAKING" else core_col, alpha)))
            p.drawEllipse(QPointF(pt[0], pt[1]), 2.2, 2.2)

        # Subtle HUD corner brackets
        margin = 14.0
        bl = 18.0
        p.setPen(QPen(qcol(t["BORDER_B"], 190), 1.5))
        for bx, by, dx, dy in (
            (margin, margin, 1, 1),
            (w - margin, margin, -1, 1),
            (margin, h - margin, 1, -1),
            (w - margin, h - margin, -1, -1),
        ):
            p.drawLine(QPointF(bx, by), QPointF(bx + dx * bl, by))
            p.drawLine(QPointF(bx, by), QPointF(bx, by + dy * bl))

    def _paint_radial_readouts(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        fw: float,
        t: dict[str, str],
        core_col: str,
    ) -> None:
        r_arc = fw * 0.455
        rect = QRectF(cx - r_arc, cy - r_arc, r_arc * 2.0, r_arc * 2.0)

        readouts = [
            # (start_deg_qt, span_deg_qt, value_pct, label, color, label_angle_deg)
            (160, -56, self._cpu_pct, f"CPU {self._cpu_pct:.0f}%", t["PRI"], 132),
            (76, -56, self._mem_pct, f"MEM {self._mem_pct:.0f}%", t["ACC2"], 48),
            (-62, -56, self._net_pct, f"NET {self._net_label}", t["GREEN"], -90),
        ]

        p.setFont(mono_font(7, bold=True))
        for start_deg, span_deg, pct, label, col_hex, mid_deg in readouts:
            track_pen = QPen(qcol(t["BORDER_A"], 150), 3.0)
            track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(track_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(rect, int(start_deg * 16), int(span_deg * 16))

            if pct > 0.5:
                fill_span = span_deg * (pct / 100.0)
                fill_pen = QPen(qcol(col_hex, 215), 3.2)
                fill_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(fill_pen)
                p.drawArc(rect, int(start_deg * 16), int(fill_span * 16))

            rad = math.radians(mid_deg)
            lbl_r = r_arc + (24.0 if mid_deg != -90 else 16.0)
            lx = cx + lbl_r * math.cos(rad)
            ly = cy - lbl_r * math.sin(rad)
            p.setPen(QPen(qcol(col_hex, 230), 1))
            p.drawText(
                QRectF(lx - 44, ly - 8, 88, 16),
                Qt.AlignmentFlag.AlignCenter,
                label,
            )

    def _paint_core(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        fw: float,
        t: dict[str, str],
        core_col: str,
        sec_col: str,
        hud_state: str,
    ) -> None:
        if self._face_px:
            fsz = int(fw * 0.42 * self._scale)
            scaled = self._face_px.scaled(
                fsz,
                fsz,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(int(cx - fsz / 2.0), int(cy - fsz / 2.0), scaled)
            return

        orb_r = fw * 0.205 * self._scale

        # Layered atmospheric core glow
        core_grad = QRadialGradient(QPointF(cx, cy), orb_r * 1.15)
        core_grad.setColorAt(0.0, qcol(t["WHITE"], 45 if hud_state != "MUTED" else 18))
        core_grad.setColorAt(0.45, qcol(core_col, 95 if hud_state != "MUTED" else 35))
        core_grad.setColorAt(0.82, qcol(t["PANEL2"], 220))
        core_grad.setColorAt(1.0, qcol(t["BG"], 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(core_grad))
        p.drawEllipse(QRectF(cx - orb_r * 1.15, cy - orb_r * 1.15, orb_r * 2.3, orb_r * 2.3))

        # Inner reactor housing ring
        p.setBrush(QBrush(qcol(t["PANEL"], 220)))
        p.setPen(QPen(qcol(core_col, 210), 1.8))
        p.drawEllipse(QRectF(cx - orb_r, cy - orb_r, orb_r * 2.0, orb_r * 2.0))

        # Inner geometric synaptic hexagon lattice
        hex_r = orb_r * 0.72
        rot = math.radians(self._rings[0] * 0.5)
        hex_pts: list[QPointF] = []
        for i in range(6):
            a = rot + i * (math.pi / 3.0)
            hex_pts.append(QPointF(cx + hex_r * math.cos(a), cy + hex_r * math.sin(a)))

        p.setPen(QPen(qcol(sec_col, 110), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        hex_path = QPainterPath()
        hex_path.moveTo(hex_pts[0])
        for pt in hex_pts[1:]:
            hex_path.lineTo(pt)
        hex_path.closeSubpath()
        p.drawPath(hex_path)

        # Diagonal synaptic spokes + nodes
        p.setPen(QPen(qcol(core_col, 75), 0.9))
        for i in range(3):
            p.drawLine(hex_pts[i], hex_pts[i + 3])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(core_col, 200)))
        for pt in hex_pts:
            p.drawEllipse(pt, 2.2, 2.2)

        # Central assistant label
        p.setPen(QPen(qcol(t["WHITE"], 235 if hud_state != "MUTED" else 130), 1))
        p.setFont(ui_font(11, bold=True))
        p.drawText(
            QRectF(cx - orb_r, cy - 12, orb_r * 2.0, 24),
            Qt.AlignmentFlag.AlignCenter,
            self._assistant_name.upper(),
        )


class _WaveformCanvas(QWidget):
    """Animated 36-bar reactive audio spectrum bar painted with QPainter."""

    def __init__(self, theme: dict[str, str], parent: QWidget | None = None):
        super().__init__(parent)
        self._theme = dict(theme)
        self._hud_state = "STANDBY"
        self._tick = 0
        self._bars = [0.15] * 36
        self.setMinimumHeight(28)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(33)

    def set_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.update()

    def set_hud_state(self, hud_state: str) -> None:
        self._hud_state = hud_state

    def _step(self) -> None:
        self._tick += 1
        n = len(self._bars)
        st = self._hud_state
        for i in range(n):
            if st == "MUTED":
                target = 0.08
            elif st == "SPEAKING":
                env = 0.45 + 0.55 * math.sin((i / (n - 1)) * math.pi)
                target = max(0.14, min(1.0, random.uniform(0.2, 1.0) * env))
            elif st == "PTT":
                target = max(0.18, min(0.95, 0.48 + 0.42 * math.sin(self._tick * 0.25 + i * 0.45)))
            elif st == "LISTENING":
                target = max(0.14, min(0.72, 0.34 + 0.26 * math.sin(self._tick * 0.14 + i * 0.5)))
            elif st in ("THINKING", "PROCESSING"):
                wave = 0.5 + 0.5 * math.sin(self._tick * 0.28 - i * 0.38)
                target = 0.18 + 0.65 * wave
            elif st == "ERROR":
                target = 0.2 + 0.5 * abs(math.sin(self._tick * 0.3 + i * 0.2))
            else:  # STANDBY
                target = 0.14 + 0.14 * math.sin(self._tick * 0.08 + i * 0.42)
            self._bars[i] += (target - self._bars[i]) * 0.35
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = float(self.width()), float(self.height())
        t = self._theme
        badge = get_state_badge(self._hud_state, theme=t)
        col_main = badge["core_accent"]
        col_sec = badge["secondary"]

        n = len(self._bars)
        gap = 3.0
        bar_w = max(2.0, (w - (n - 1) * gap) / n)
        mid_y = h / 2.0
        max_bar_h = max(6.0, h - 6.0)

        p.setPen(Qt.PenStyle.NoPen)
        for i, amp in enumerate(self._bars):
            bh = max(3.0, amp * max_bar_h)
            x = i * (bar_w + gap)
            y = mid_y - bh / 2.0
            color = col_main if (self._hud_state != "SPEAKING" or i % 2 == 0) else col_sec
            alpha = 115 if self._hud_state == "MUTED" else int(145 + 100 * amp)
            p.setBrush(QBrush(qcol(color, alpha)))
            p.drawRoundedRect(QRectF(x, y, bar_w, bh), 1.5, 1.5)


class WaveformBarWidget(QFrame):
    """
    Audio waveform bar directly underneath the Neuron Reactor, paired with
    the active state badge and telemetry subtitle.
    """

    def __init__(self, theme: dict[str, str] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._theme = dict(theme or NEURON_THEME)
        self._hud_state = "STANDBY"
        self.setObjectName("NeuronWaveformBar")
        self.setFixedHeight(58)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(12)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)

        self._badge_lbl = QLabel("[ STANDBY ]")
        self._badge_lbl.setFont(mono_font(8, bold=True))
        self._badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(self._badge_lbl)

        self._sub_lbl = QLabel("NEURON CORE · READY")
        self._sub_lbl.setFont(mono_font(7))
        self._sub_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addWidget(self._sub_lbl)

        lay.addLayout(left)

        self._canvas = _WaveformCanvas(self._theme)
        lay.addWidget(self._canvas, stretch=1)

        self.apply_theme(self._theme)
        self.set_state("STANDBY")

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.setStyleSheet(
            build_panel_stylesheet(theme, object_name="NeuronWaveformBar", radius=8)
        )
        self._canvas.set_theme(theme)
        self._refresh_badge()

    def set_state(self, state: str, muted: bool = False, speaking: bool = False) -> None:
        self._hud_state = resolve_hud_state(state, muted=muted, speaking=speaking)
        self._canvas.set_hud_state(self._hud_state)
        self._refresh_badge()

    def _refresh_badge(self) -> None:
        badge = get_state_badge(self._hud_state, theme=self._theme)
        self._badge_lbl.setText(badge["bracketed"])
        self._badge_lbl.setStyleSheet(build_badge_stylesheet(badge, radius=4))
        self._sub_lbl.setText(badge["subtitle"])
        self._sub_lbl.setStyleSheet(
            f"color: {self._theme['TEXT_DIM']}; background: transparent; border: none;"
        )
