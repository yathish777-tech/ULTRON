"""
Center Stage Neuron / Holographic Sphere Reactor core and paired audio waveform bar widgets.

Painted cleanly with PyQt6 QPainter; reacts smoothly to HUD states:
STANDBY, LISTENING, PTT, WAKE, SPEAKING, THINKING, PROCESSING, MUTED, ERROR,
and live audio RMS levels.
"""
from __future__ import annotations

import io
import math
import random
import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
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


def _project_3d(
    x: float,
    y: float,
    z: float,
    cx: float,
    cy: float,
    radius: float,
    yaw: float,
    pitch: float,
    fov: float = 3.2,
) -> tuple[float, float, float]:
    """Rotate (x, y, z) by yaw/pitch and project onto 2D screen coordinates."""
    cyw, syw = math.cos(yaw), math.sin(yaw)
    x1 = x * cyw + z * syw
    z1 = -x * syw + z * cyw

    cp, sp = math.cos(pitch), math.sin(pitch)
    y2 = y * cp - z1 * sp
    z2 = y * sp + z1 * cp

    denom = max(0.6, fov + z2)
    persp = fov / denom
    return cx + x1 * radius * persp, cy + y2 * radius * persp, z2


class NeuronReactorWidget(QWidget):
    """
    Animated 3D Holographic Sphere / Neuron Reactor core painted with QPainter.

    Features:
    - 3D-projected wireframe sphere (meridians & parallels) with perspective tilt
    - Nested 3D orbital rings with segmented glowing arcs and leading energy nodes
    - Outer holographic telemetry ticks, radial spike bursts, and CPU/MEM/NET readouts
    - Deterministic seeded glowing particle trails via pre-rendered radial glow sprites
    - State-reactive and audio-RMS-reactive core bloom, rotation speed, and expansion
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

        # Audio RMS reactivity (0.0 .. 1.0)
        self._rms_raw = 0.0
        self._rms_smooth = 0.0

        # Animation state
        self._tick = 0
        self._scale = 1.0
        self._tgt_scale = 1.0
        self._halo = 70.0
        self._tgt_halo = 70.0
        self._last_t = time.monotonic()
        self._sphere_yaw = 0.0
        self._scan = 0.0
        self._scan2 = 180.0
        self._rings = [0.0, 120.0, 240.0, 60.0]
        self._pulses: list[float] = [0.0, 55.0]
        self._particles: list[list[float]] = []

        # Pre-rendered radial glow sprite cache: (hex_color, size_px) -> QPixmap
        self._glow_cache: dict[tuple[str, int], QPixmap] = {}

        # Deterministic outer radial spike pattern (72 sectors)
        rng = random.Random(42)
        self._outer_spikes: list[tuple[float, float]] = [
            (
                rng.uniform(0.012, 0.052) if i % 2 == 0 else rng.uniform(0.005, 0.022),
                rng.uniform(0.35, 1.0),
            )
            for i in range(72)
        ]

        # Deterministic 3D orbital particle trails: (orbit_tilt_x, orbit_tilt_z, phase, radius_norm, speed)
        self._orbit_particles: list[tuple[float, float, float, float, float]] = [
            (
                rng.uniform(-1.15, 1.15),
                rng.uniform(-1.15, 1.15),
                rng.uniform(0.0, 2.0 * math.pi),
                rng.uniform(0.68, 1.04),
                rng.uniform(0.018, 0.048) * (1 if i % 2 == 0 else -1),
            )
            for i in range(34)
        ]

        # Subtle radiating synaptic filaments (left & right wings fanning from the sphere)
        self._syn_wings: list[tuple[list[tuple[float, float]], list[tuple[int, int]]]] = self._build_synaptic_wings()

        # Precomputed curved Bezier dendrite pathways: (inner_ang, outer_ang, ctrl_ang_off)
        d_rng = random.Random(2027)
        self._dendrites: list[tuple[float, float, float]] = [
            (
                (i / 14.0) * 2.0 * math.pi + d_rng.uniform(-0.10, 0.10),
                (i / 14.0) * 2.0 * math.pi + d_rng.uniform(-0.26, 0.26),
                d_rng.uniform(-0.34, 0.34),
            )
            for i in range(14)
        ]
        # Traveling action-potential impulses along dendrites: [dendrite_idx, t, dir, speed]
        self._impulses: list[list[float]] = [
            [float(i * 2 % len(self._dendrites)), d_rng.random(), 1.0 if i % 2 == 0 else -1.0, 0.025]
            for i in range(4)
        ]

        self._face_px: QPixmap | None = None
        if face_path:
            self._load_face(face_path)

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(33)  # ~30 FPS bounded interval

    def set_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self._glow_cache.clear()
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

    def set_audio_level(self, rms: float) -> None:
        """Update normalized audio RMS level in [0.0, 1.0] (thread-safe float write)."""
        try:
            val = float(rms)
        except (TypeError, ValueError):
            val = 0.0
        self._rms_raw = max(0.0, min(1.0, val))

    def set_rms(self, rms: float) -> None:
        """Alias for set_audio_level."""
        self.set_audio_level(rms)

    def stop(self) -> None:
        """Stop animation timer cleanly."""
        if self._tmr.isActive():
            self._tmr.stop()

    def hideEvent(self, event) -> None:
        if self._tmr.isActive():
            self._tmr.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        if not self._tmr.isActive():
            self._tmr.start(33)
        super().showEvent(event)

    def _build_synaptic_wings(
        self,
    ) -> list[tuple[list[tuple[float, float]], list[tuple[int, int]]]]:
        """Build dense deterministic left/right radiating neural filament graphs in normalized offsets."""
        rng = random.Random(77)
        wings: list[tuple[list[tuple[float, float]], list[tuple[int, int]]]] = []
        for side in (-1.0, 1.0):
            # 4 layered columns fanning outward from sphere edge toward canvas margins
            col_specs = [
                (0.37, 7, (-0.34, 0.34)),
                (0.53, 6, (-0.42, 0.42)),
                (0.70, 5, (-0.38, 0.38)),
                (0.86, 4, (-0.28, 0.28)),
            ]
            nodes: list[tuple[float, float]] = []
            col_ranges: list[tuple[int, int]] = []
            for base_x, count, (y_lo, y_hi) in col_specs:
                start = len(nodes)
                for i in range(count):
                    t_frac = i / max(1, count - 1)
                    ny = y_lo + (y_hi - y_lo) * t_frac + rng.uniform(-0.035, 0.035)
                    nx = side * (base_x + rng.uniform(-0.025, 0.025))
                    nodes.append((nx, ny))
                col_ranges.append((start, len(nodes)))

            edges: list[tuple[int, int]] = []
            for c_idx in range(len(col_ranges) - 1):
                s0, e0 = col_ranges[c_idx]
                s1, e1 = col_ranges[c_idx + 1]
                for i in range(s0, e0):
                    for j in range(s1, e1):
                        if abs(nodes[i][1] - nodes[j][1]) < 0.24:
                            edges.append((i, j))
            # Subtle intra-column vertical links for neural lattice richness
            for s, e in col_ranges[:2]:
                for i in range(s, e - 1):
                    if rng.random() < 0.45:
                        edges.append((i, i + 1))
            wings.append((nodes, edges))
        return wings

    def _paint_dendrites_and_impulses(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        fw: float,
        core_col: str,
        sec_col: str,
        hud_state: str,
    ) -> None:
        """Draw curved quadratic-Bezier dendrites and glowing action-potential impulses."""
        r_in = fw * 0.215
        r_out = fw * 0.445
        r_ctrl = (r_in + r_out) * 0.52
        rot = self._sphere_yaw * 0.35
        base_alpha = 20 if hud_state == "MUTED" else int(52 + self._rms_smooth * 44)
        node_spr = self._get_glow_sprite(core_col, 10)
        imp_spr = self._get_glow_sprite(self._theme["WHITE"] if hud_state == "SPEAKING" else core_col, 14)

        geom: list[tuple[QPointF, QPointF, QPointF]] = []
        p.setBrush(Qt.BrushStyle.NoBrush)
        for idx, (a_in, a_out, a_off) in enumerate(self._dendrites):
            ai = a_in + rot
            ao = a_out + rot * 0.6
            ac = (ai + ao) * 0.5 + a_off
            p0 = QPointF(cx + math.cos(ai) * r_in, cy + math.sin(ai) * r_in)
            pc = QPointF(cx + math.cos(ac) * r_ctrl, cy + math.sin(ac) * r_ctrl)
            p1 = QPointF(cx + math.cos(ao) * r_out, cy + math.sin(ao) * r_out)
            geom.append((p0, pc, p1))

            pulse = 0.55 + 0.45 * math.sin(self._tick * 0.07 + idx * 0.85)
            path = QPainterPath(p0)
            path.quadTo(pc, p1)
            p.setPen(QPen(qcol(core_col if idx % 2 == 0 else sec_col, int(base_alpha * pulse)), 0.95))
            p.drawPath(path)

            if hud_state != "MUTED":
                p.setOpacity(0.45 + 0.35 * pulse)
                p.drawPixmap(int(p1.x() - 5), int(p1.y() - 5), node_spr)

        # Draw traveling impulse packets along the exact quadratic Bezier curves
        if hud_state != "MUTED" and geom:
            for d_idx, t_pos, _direction, _spd in self._impulses:
                gi = int(d_idx) % len(geom)
                p0, pc, p1 = geom[gi]
                tt = max(0.0, min(1.0, t_pos))
                omt = 1.0 - tt
                ix = omt * omt * p0.x() + 2.0 * omt * tt * pc.x() + tt * tt * p1.x()
                iy = omt * omt * p0.y() + 2.0 * omt * tt * pc.y() + tt * tt * p1.y()
                p.setOpacity(0.88 if hud_state != "STANDBY" else 0.62)
                p.drawPixmap(int(ix - 7), int(iy - 7), imp_spr)
        p.setOpacity(1.0)

    def _paint_synaptic_wings(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        w: float,
        h: float,
        fw: float,
        core_col: str,
        sec_col: str,
        hud_state: str,
    ) -> None:
        """Draw crisp amber/gold radiating synaptic filaments fanning out from the neural sphere."""
        if w < fw * 1.15:
            return
        span_x = min(w * 0.49, fw * 0.92)
        span_y = min(h * 0.86, fw * 0.92)
        line_alpha = 26 if hud_state == "MUTED" else int(62 + self._rms_smooth * 46)
        node_alpha = 0.30 if hud_state == "MUTED" else min(0.95, 0.62 + self._rms_smooth * 0.32)
        spr_main = self._get_glow_sprite(core_col, 14)
        spr_hot = self._get_glow_sprite(self._theme["WHITE"], 10)

        for nodes, edges in self._syn_wings:
            pts = [QPointF(cx + nx * span_x, cy + ny * span_y) for nx, ny in nodes]
            for e_idx, (i, j) in enumerate(edges):
                pulse = 0.50 + 0.50 * math.sin(self._tick * 0.065 + e_idx * 0.6)
                a = int(line_alpha * pulse)
                p.setPen(QPen(qcol(core_col if e_idx % 3 != 2 else sec_col, a), 1.0 if e_idx % 5 == 0 else 0.85))
                p.drawLine(pts[i], pts[j])

            for n_idx, pt in enumerate(pts):
                pulse = 0.55 + 0.45 * math.sin(self._tick * 0.085 + n_idx * 0.8)
                p.setOpacity(node_alpha * pulse)
                p.drawPixmap(int(pt.x() - 7), int(pt.y() - 7), spr_main)
                if n_idx % 3 == 0:
                    p.drawPixmap(int(pt.x() - 5), int(pt.y() - 5), spr_hot)
        p.setOpacity(1.0)

    def _get_glow_sprite(self, hex_color: str, size_px: int = 18) -> QPixmap:
        """Return a cached soft radial glow sprite to keep particle rendering fast."""
        key = (hex_color.lower(), size_px)
        px = self._glow_cache.get(key)
        if px is not None:
            return px

        px = QPixmap(size_px, size_px)
        px.fill(Qt.GlobalColor.transparent)
        gp = QPainter(px)
        gp.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = size_px / 2.0
        grad = QRadialGradient(QPointF(c, c), c)
        grad.setColorAt(0.0, qcol("#ffffff", 240))
        grad.setColorAt(0.28, qcol(hex_color, 210))
        grad.setColorAt(0.65, qcol(hex_color, 75))
        grad.setColorAt(1.0, qcol(hex_color, 0))
        gp.setPen(Qt.PenStyle.NoPen)
        gp.setBrush(QBrush(grad))
        gp.drawEllipse(QRectF(0.0, 0.0, float(size_px), float(size_px)))
        gp.end()
        if len(self._glow_cache) > 24:
            self._glow_cache.clear()
        self._glow_cache[key] = px
        return px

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
        win = self.window()
        if not self.isVisible() or (win is not None and win.isMinimized()):
            return

        self._tick += 1
        hud_state = resolve_hud_state(self.state, muted=self.muted, speaking=self.speaking)
        now = time.monotonic()

        # Smooth RMS decay so voice spikes feel organic
        self._rms_smooth += (self._rms_raw - self._rms_smooth) * 0.32
        self._rms_raw *= 0.88
        rms_boost = self._rms_smooth

        interval = 0.14 if hud_state in ("SPEAKING", "PTT", "WAKE") else 0.45
        if now - self._last_t > interval:
            if hud_state == "SPEAKING":
                self._tgt_scale = random.uniform(1.04, 1.12) + rms_boost * 0.06
                self._tgt_halo = random.uniform(155, 205) + rms_boost * 40.0
            elif hud_state in ("PTT", "WAKE"):
                self._tgt_scale = random.uniform(1.02, 1.07) + rms_boost * 0.08
                self._tgt_halo = random.uniform(135, 175) + rms_boost * 45.0
            elif hud_state == "LISTENING":
                self._tgt_scale = random.uniform(1.005, 1.028) + rms_boost * 0.04
                self._tgt_halo = random.uniform(90, 120) + rms_boost * 25.0
            elif hud_state in ("THINKING", "PROCESSING"):
                self._tgt_scale = random.uniform(1.01, 1.04)
                self._tgt_halo = random.uniform(100, 140)
            elif hud_state == "MUTED":
                self._tgt_scale = 0.985
                self._tgt_halo = 30.0
            elif hud_state == "ERROR":
                self._tgt_scale = random.uniform(1.0, 1.04)
                self._tgt_halo = random.uniform(95, 155)
            else:  # STANDBY
                self._tgt_scale = random.uniform(0.998, 1.010)
                self._tgt_halo = random.uniform(64, 88)
            self._last_t = now

        lerp = 0.34 if hud_state in ("SPEAKING", "PTT", "WAKE") else 0.16
        self._scale += (self._tgt_scale - self._scale) * lerp
        self._halo += (self._tgt_halo - self._halo) * lerp

        rms_spd = 1.0 + rms_boost * 0.95
        if hud_state == "SPEAKING":
            speeds = [2.2 * rms_spd, -1.6 * rms_spd, 3.1 * rms_spd, -1.1 * rms_spd]
            scan_spd = (4.2, -2.8)
            yaw_spd = 0.028 * rms_spd
        elif hud_state in ("PTT", "WAKE"):
            speeds = [1.8 * rms_spd, -1.3 * rms_spd, 2.5 * rms_spd, -0.95 * rms_spd]
            scan_spd = (3.4, -2.2)
            yaw_spd = 0.024 * rms_spd
        elif hud_state in ("THINKING", "PROCESSING"):
            speeds = [1.5, -1.1, 2.1, -0.8]
            scan_spd = (3.1, -1.9)
            yaw_spd = 0.022
        elif hud_state == "LISTENING":
            speeds = [1.05 * rms_spd, -0.7 * rms_spd, 1.55 * rms_spd, -0.55]
            scan_spd = (2.1, -1.3)
            yaw_spd = 0.014 * rms_spd
        elif hud_state == "MUTED":
            speeds = [0.25, -0.18, 0.38, -0.12]
            scan_spd = (0.45, -0.3)
            yaw_spd = 0.004
        else:  # STANDBY / ERROR
            speeds = [0.65, -0.45, 1.0, -0.38]
            scan_spd = (1.35, -0.85)
            yaw_spd = 0.010

        for i, spd in enumerate(speeds):
            self._rings[i] = (self._rings[i] + spd) % 360.0

        self._sphere_yaw = (self._sphere_yaw + yaw_spd) % (2.0 * math.pi)
        self._scan = (self._scan + scan_spd[0]) % 360.0
        self._scan2 = (self._scan2 + scan_spd[1]) % 360.0

        fw = min(self.width(), self.height())
        lim = fw * 0.54
        p_spd = (5.2 if hud_state in ("SPEAKING", "PTT", "WAKE") else 2.4) * rms_spd
        self._pulses = [r + p_spd for r in self._pulses if r + p_spd < lim]
        spawn_prob = (
            0.10 if hud_state == "SPEAKING"
            else 0.075 if hud_state in ("PTT", "WAKE", "LISTENING")
            else 0.022
        )
        if hud_state != "MUTED" and len(self._pulses) < 3 and random.random() < spawn_prob:
            self._pulses.append(fw * 0.14)

        if hud_state in ("SPEAKING", "PTT", "WAKE") and (random.random() < 0.35 or rms_boost > 0.3):
            cx, cy = self.width() / 2.0, self.height() / 2.0
            ang = random.uniform(0, 2.0 * math.pi)
            r_s = fw * 0.21
            self._particles.append([
                cx + math.cos(ang) * r_s,
                cy + math.sin(ang) * r_s,
                math.cos(ang) * random.uniform(1.1, 2.8) * rms_spd,
                math.sin(ang) * random.uniform(1.1, 2.8) * rms_spd - 0.25,
                1.0,
            ])
        self._particles = [
            [pt[0] + pt[2], pt[1] + pt[3], pt[2] * 0.96, pt[3] * 0.96, pt[4] - 0.045]
            for pt in self._particles
            if pt[4] > 0
        ]

        # Advance traveling action-potential impulses along Bezier dendrites
        if hud_state != "MUTED":
            imp_spd_base = (
                0.048 + rms_boost * 0.045 if hud_state == "SPEAKING"
                else 0.056 if hud_state in ("THINKING", "PROCESSING")
                else 0.036 + rms_boost * 0.030 if hud_state in ("LISTENING", "PTT", "WAKE")
                else 0.016
            )
            target_count = (
                12 if hud_state in ("THINKING", "PROCESSING")
                else 10 if hud_state == "SPEAKING"
                else 8 if hud_state in ("LISTENING", "PTT", "WAKE")
                else 3
            )
            next_imps: list[list[float]] = []
            for imp in self._impulses:
                imp[1] += imp[2] * imp[3]
                if 0.0 <= imp[1] <= 1.0:
                    next_imps.append(imp)
            while len(next_imps) < target_count:
                d_idx = float(random.randrange(len(self._dendrites)))
                if hud_state in ("LISTENING", "PTT", "WAKE"):
                    direction, start_t = -1.0, 1.0  # converge inward on nucleus
                elif hud_state == "SPEAKING":
                    direction, start_t = 1.0, 0.0   # rhythmic outward waves
                elif hud_state in ("THINKING", "PROCESSING"):
                    direction = 1.0 if random.random() < 0.5 else -1.0
                    start_t = 0.0 if direction > 0 else 1.0
                else:
                    direction = 1.0 if random.random() < 0.5 else -1.0
                    start_t = 0.0 if direction > 0 else 1.0
                next_imps.append([d_idx, start_t, direction, imp_spd_base * random.uniform(0.8, 1.25)])
            self._impulses = next_imps
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        t = self._theme
        badge = get_state_badge(self.state, muted=self.muted, speaking=self.speaking, theme=t)
        hud_state = badge["key"]
        core_col = badge["core_accent"]
        sec_col = badge["secondary"]
        is_holo = t.get("NAME") == "holo-amber"

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        fw = min(w, h)
        rms_boost = self._rms_smooth

        # Deep backdrop + volumetric radial glow
        p.fillRect(self.rect(), qcol(t["BG"]))
        glow_alpha = (54 if is_holo else 38) if hud_state != "MUTED" else 16
        glow_alpha = min(115, int(glow_alpha + rms_boost * 42))
        bg_glow = QRadialGradient(QPointF(cx, cy), fw * 0.62)
        bg_glow.setColorAt(0.0, qcol(core_col, glow_alpha))
        bg_glow.setColorAt(0.38, qcol(sec_col, glow_alpha // 2))
        bg_glow.setColorAt(0.68, qcol(t["PANEL"], 90))
        bg_glow.setColorAt(1.0, qcol(t["BG"], 0))
        p.fillRect(self.rect(), QBrush(bg_glow))

        # Subtle synaptic grid dots
        p.setPen(QPen(qcol(t["GRID"], 160), 1))
        for gx in range(16, w, 36):
            for gy in range(16, h, 36):
                p.drawPoint(gx, gy)

        # Subtle radiating synaptic filaments behind the sphere
        self._paint_synaptic_wings(p, cx, cy, float(w), float(h), float(fw), core_col, sec_col, hud_state)

        # Curved Bezier dendrites + traveling action-potential impulses
        self._paint_dendrites_and_impulses(p, cx, cy, float(fw), core_col, sec_col, hud_state)

        # Outer radial holographic telemetry spikes & brackets
        self._paint_outer_holo_spikes(p, cx, cy, fw, t, core_col, sec_col, hud_state)

        # Expanding pulse ripples
        for pr in self._pulses:
            fade = max(0.0, 1.0 - pr / (fw * 0.54))
            p.setPen(QPen(qcol(core_col, int(175 * fade)), 1.3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx - pr, cy - pr, pr * 2.0, pr * 2.0))

        # 3D-projected holographic wireframe sphere (meridians & parallels)
        sphere_r = fw * 0.345 * (0.98 + 0.04 * (self._scale - 1.0) + rms_boost * 0.03)
        self._paint_3d_sphere_wireframe(p, cx, cy, sphere_r, core_col, sec_col, hud_state)

        # Nested 3D-projected tilted orbital rings
        self._paint_3d_orbital_rings(p, cx, cy, sphere_r * 1.12, core_col, sec_col, hud_state)

        # Outer radial telemetry arcs: CPU (top-left), MEM (top-right), NET (bottom)
        self._paint_radial_readouts(p, cx, cy, fw, t, core_col)

        # Layered flat HUD scanner arcs & perimeter degree ticks
        arc_specs = [
            (0.41, 2.4, 96, 68, core_col),
            (0.36, 1.6, 68, 44, sec_col if hud_state in ("SPEAKING", "THINKING", "PTT", "WAKE") or is_holo else t["PRI_DIM"]),
        ]
        for idx, (r_frac, width_r, arc_len, gap, col_hex) in enumerate(arc_specs):
            ring_r = fw * r_frac
            base = self._rings[idx]
            alpha = max(35, min(230, int(self._halo * (0.95 - idx * 0.16))))
            pen = QPen(qcol(col_hex, alpha), width_r)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            rect = QRectF(cx - ring_r, cy - ring_r, ring_r * 2.0, ring_r * 2.0)
            angle = base
            while angle < base + 360.0:
                p.drawArc(rect, int(angle * 16), int(arc_len * 16))
                angle += arc_len + gap

        sr = fw * 0.435
        sa = max(40, min(245, int(self._halo * 1.35)))
        ex = 76 if hud_state in ("SPEAKING", "PTT", "WAKE") else 48
        srect = QRectF(cx - sr, cy - sr, sr * 2.0, sr * 2.0)
        p.setPen(QPen(qcol(core_col, sa), 2.2))
        p.drawArc(srect, int(self._scan * 16), int(ex * 16))
        p.setPen(QPen(qcol(sec_col, sa // 2), 1.4))
        p.drawArc(srect, int(self._scan2 * 16), int(ex * 16))

        # Deterministic 3D orbital particle trails with pre-rendered glow sprites
        self._paint_orbital_particles(p, cx, cy, sphere_r, core_col, sec_col, hud_state)

        # Central luminous core (face image if available, else holographic reactor core)
        self._paint_core(p, cx, cy, fw, t, core_col, sec_col, hud_state)

        # Energetic radial burst particles
        if self._particles:
            sprite = self._get_glow_sprite(sec_col if hud_state == "SPEAKING" else core_col, 14)
            for pt in self._particles:
                p.setOpacity(max(0.0, min(1.0, pt[4])))
                p.drawPixmap(int(pt[0] - 7), int(pt[1] - 7), sprite)
            p.setOpacity(1.0)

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

    def _paint_outer_holo_spikes(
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
        """Draw segmented outer holographic telemetry ticks and radial spike bursts."""
        base_r = fw * 0.395
        rot_deg = self._rings[0] * 0.35
        rms_scale = 1.0 + self._rms_smooth * 0.55
        base_alpha = 70 if hud_state == "MUTED" else 165

        for idx, (spike_len_norm, intensity) in enumerate(self._outer_spikes):
            deg = idx * 5.0 + rot_deg
            rad = math.radians(deg)
            ca, sa = math.cos(rad), math.sin(rad)
            r_in = base_r
            r_out = base_r + fw * spike_len_norm * rms_scale
            col = core_col if idx % 3 != 0 else sec_col
            p.setPen(QPen(qcol(col, int(base_alpha * intensity)), 1.3 if idx % 6 == 0 else 0.9))
            p.drawLine(
                QPointF(cx + r_in * ca, cy - r_in * sa),
                QPointF(cx + r_out * ca, cy - r_out * sa),
            )

    def _paint_3d_sphere_wireframe(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        radius: float,
        core_col: str,
        sec_col: str,
        hud_state: str,
    ) -> None:
        """Draw 3D-projected latitude parallels and longitude meridians."""
        yaw = self._sphere_yaw
        pitch = 0.28 + 0.08 * math.sin(self._tick * 0.025)
        front_alpha = 45 if hud_state == "MUTED" else 125
        back_alpha = 18 if hud_state == "MUTED" else 42
        steps = 28

        # Latitude parallels
        for lat_deg in (-52, -26, 0, 26, 52):
            lat = math.radians(lat_deg)
            clat, slat = math.cos(lat), math.sin(lat)
            col = core_col if lat_deg == 0 else sec_col
            prev = None
            for s in range(steps + 1):
                lon = (s / steps) * 2.0 * math.pi
                px, py, pz = _project_3d(
                    clat * math.cos(lon),
                    slat,
                    clat * math.sin(lon),
                    cx, cy, radius, yaw, pitch,
                )
                if prev is not None:
                    alpha = front_alpha if pz >= 0 else back_alpha
                    p.setPen(QPen(qcol(col, alpha), 1.05 if lat_deg == 0 else 0.8))
                    p.drawLine(QPointF(prev[0], prev[1]), QPointF(px, py))
                prev = (px, py, pz)

        # Longitude meridians
        for m in range(6):
            lon = m * (math.pi / 3.0)
            clon, slon = math.cos(lon), math.sin(lon)
            prev = None
            for s in range(steps + 1):
                lat = (s / steps) * 2.0 * math.pi
                clat, slat = math.cos(lat), math.sin(lat)
                px, py, pz = _project_3d(
                    clat * clon,
                    slat,
                    clat * slon,
                    cx, cy, radius, yaw, pitch,
                )
                if prev is not None:
                    alpha = front_alpha if pz >= 0 else back_alpha
                    p.setPen(QPen(qcol(core_col, alpha), 0.85))
                    p.drawLine(QPointF(prev[0], prev[1]), QPointF(px, py))
                prev = (px, py, pz)

    def _paint_3d_orbital_rings(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        radius: float,
        core_col: str,
        sec_col: str,
        hud_state: str,
    ) -> None:
        """Draw nested 3D-tilted orbital rings with glowing leading nodes."""
        orbits = [
            (0.24, 0.16, 0, core_col, 1.8),
            (-0.58, 0.42, 1, sec_col, 1.4),
            (0.84, -0.50, 2, core_col, 1.3),
            (-1.05, -0.25, 3, sec_col, 1.1),
        ]
        steps = 40
        alpha_front = 65 if hud_state == "MUTED" else 205
        alpha_back = 25 if hud_state == "MUTED" else 65
        glow_sprite = self._get_glow_sprite(core_col, 18)

        for tilt_x, tilt_z, r_idx, col, pen_w in orbits:
            phase = math.radians(self._rings[r_idx])
            cx_t, sx_t = math.cos(tilt_x), math.sin(tilt_x)
            cz_t, sz_t = math.cos(tilt_z), math.sin(tilt_z)
            prev = None
            lead_pt = None

            for s in range(steps + 1):
                ang = phase + (s / steps) * 2.0 * math.pi
                lx = math.cos(ang)
                lz = math.sin(ang)
                # Tilt around X then Z
                y1 = -lz * sx_t
                z1 = lz * cx_t
                x2 = lx * cz_t - y1 * sz_t
                y2 = lx * sz_t + y1 * cz_t
                px, py, pz = _project_3d(x2, y2, z1, cx, cy, radius, 0.0, 0.0)
                if s == 0:
                    lead_pt = (px, py, pz)
                if prev is not None and (s % 9 != 8):
                    alpha = alpha_front if pz >= 0 else alpha_back
                    p.setPen(QPen(qcol(col, alpha), pen_w))
                    p.drawLine(QPointF(prev[0], prev[1]), QPointF(px, py))
                prev = (px, py, pz)

            if lead_pt is not None and hud_state != "MUTED":
                p.setOpacity(0.95 if lead_pt[2] >= 0 else 0.45)
                p.drawPixmap(int(lead_pt[0] - 9), int(lead_pt[1] - 9), glow_sprite)
                p.setOpacity(1.0)

    def _paint_orbital_particles(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        radius: float,
        core_col: str,
        sec_col: str,
        hud_state: str,
    ) -> None:
        """Draw deterministic seeded 3D orbital particle trails using glow sprites."""
        if hud_state == "MUTED":
            return
        spd_mult = 1.6 if hud_state in ("SPEAKING", "PTT", "WAKE") else 1.0
        spd_mult += self._rms_smooth * 0.8
        spr_main = self._get_glow_sprite(core_col, 14)
        spr_sec = self._get_glow_sprite(sec_col, 14)

        for idx, (tilt_x, tilt_z, phase0, r_norm, spd) in enumerate(self._orbit_particles):
            cx_t, sx_t = math.cos(tilt_x), math.sin(tilt_x)
            cz_t, sz_t = math.cos(tilt_z), math.sin(tilt_z)
            ang = phase0 + self._tick * spd * spd_mult

            # Short 2-segment trail behind the particle
            trail_pts: list[tuple[float, float, float]] = []
            for k in range(3):
                a = ang - k * (0.11 if spd >= 0 else -0.11)
                lx, lz = math.cos(a), math.sin(a)
                y1 = -lz * sx_t
                z1 = lz * cx_t
                x2 = lx * cz_t - y1 * sz_t
                y2 = lx * sz_t + y1 * cz_t
                trail_pts.append(_project_3d(x2, y2, z1, cx, cy, radius * r_norm, 0.0, 0.0))

            head = trail_pts[0]
            depth_alpha = 0.9 if head[2] >= 0 else 0.38
            p.setPen(QPen(qcol(core_col if idx % 2 == 0 else sec_col, int(140 * depth_alpha)), 1.1))
            p.drawLine(QPointF(trail_pts[0][0], trail_pts[0][1]), QPointF(trail_pts[1][0], trail_pts[1][1]))
            p.setPen(QPen(qcol(sec_col, int(70 * depth_alpha)), 0.8))
            p.drawLine(QPointF(trail_pts[1][0], trail_pts[1][1]), QPointF(trail_pts[2][0], trail_pts[2][1]))

            p.setOpacity(depth_alpha)
            p.drawPixmap(int(head[0] - 7), int(head[1] - 7), spr_main if idx % 3 != 0 else spr_sec)
        p.setOpacity(1.0)

    def _paint_radial_readouts(
        self,
        p: QPainter,
        cx: float,
        cy: float,
        fw: float,
        t: dict[str, str],
        core_col: str,
    ) -> None:
        r_arc = fw * 0.462
        rect = QRectF(cx - r_arc, cy - r_arc, r_arc * 2.0, r_arc * 2.0)

        readouts = [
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
                fill_pen = QPen(qcol(col_hex, 220), 3.2)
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
            fsz = int(fw * 0.40 * self._scale)
            scaled = self._face_px.scaled(
                fsz,
                fsz,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(int(cx - fsz / 2.0), int(cy - fsz / 2.0), scaled)
            return

        orb_r = fw * 0.185 * (self._scale + self._rms_smooth * 0.06)

        # Volumetric luminous core bloom
        core_grad = QRadialGradient(QPointF(cx, cy), orb_r * 1.35)
        white_a = 125 if hud_state != "MUTED" else 28
        core_a = min(230, int((155 if hud_state != "MUTED" else 45) + self._rms_smooth * 60))
        core_grad.setColorAt(0.0, qcol(t["WHITE"], white_a))
        core_grad.setColorAt(0.28, qcol(core_col, core_a))
        core_grad.setColorAt(0.65, qcol(sec_col, core_a // 2))
        core_grad.setColorAt(1.0, qcol(t["BG"], 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(core_grad))
        p.drawEllipse(QRectF(cx - orb_r * 1.35, cy - orb_r * 1.35, orb_r * 2.7, orb_r * 2.7))

        # Inner reactor housing rings
        p.setBrush(QBrush(qcol(t["PANEL"], 185)))
        p.setPen(QPen(qcol(core_col, 225), 1.8))
        p.drawEllipse(QRectF(cx - orb_r, cy - orb_r, orb_r * 2.0, orb_r * 2.0))

        inner_r = orb_r * 0.82
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(sec_col, 165), 1.1))
        p.drawEllipse(QRectF(cx - inner_r, cy - inner_r, inner_r * 2.0, inner_r * 2.0))

        # Subtle luminous specular rim arc for sharper lens depth
        spec_r = orb_r * 0.94
        p.setPen(QPen(qcol(t["WHITE"], 95 if hud_state != "MUTED" else 28), 1.4))
        p.drawArc(QRectF(cx - spec_r, cy - spec_r, spec_r * 2.0, spec_r * 2.0), 42 * 16, 78 * 16)

        # Inner geometric synaptic hexagon lattice
        hex_r = orb_r * 0.68
        rot = math.radians(self._rings[0] * 0.5)
        hex_pts: list[QPointF] = []
        for i in range(6):
            a = rot + i * (math.pi / 3.0)
            hex_pts.append(QPointF(cx + hex_r * math.cos(a), cy + hex_r * math.sin(a)))

        p.setPen(QPen(qcol(sec_col, 130), 1.0))
        hex_path = QPainterPath()
        hex_path.moveTo(hex_pts[0])
        for pt in hex_pts[1:]:
            hex_path.lineTo(pt)
        hex_path.closeSubpath()
        p.drawPath(hex_path)

        p.setPen(QPen(qcol(core_col, 95), 0.9))
        for i in range(3):
            p.drawLine(hex_pts[i], hex_pts[i + 3])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(t["WHITE"], 220)))
        for pt in hex_pts:
            p.drawEllipse(pt, 2.0, 2.0)

        # Central assistant label with subtle obsidian backing for high legibility
        pill_w = min(orb_r * 1.55, 112.0)
        pill_h = 24.0
        pill_rect = QRectF(cx - pill_w / 2.0, cy - pill_h / 2.0, pill_w, pill_h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(t["BG"], 165)))
        p.drawRoundedRect(pill_rect, 6.0, 6.0)
        p.setPen(QPen(qcol(t["WHITE"], 250 if hud_state != "MUTED" else 145), 1))
        p.setFont(ui_font(10, bold=True))
        p.drawText(
            pill_rect,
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
        self._rms = 0.0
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

    def set_audio_level(self, rms: float) -> None:
        try:
            self._rms = max(0.0, min(1.0, float(rms)))
        except (TypeError, ValueError):
            self._rms = 0.0

    def stop(self) -> None:
        if self._tmr.isActive():
            self._tmr.stop()

    def hideEvent(self, event) -> None:
        if self._tmr.isActive():
            self._tmr.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        if not self._tmr.isActive():
            self._tmr.start(33)
        super().showEvent(event)

    def _step(self) -> None:
        win = self.window()
        if not self.isVisible() or (win is not None and win.isMinimized()):
            return
        self._tick += 1
        self._rms *= 0.88
        n = len(self._bars)
        st = self._hud_state
        rms_b = self._rms * 0.45
        for i in range(n):
            if st == "MUTED":
                target = 0.08
            elif st == "SPEAKING":
                env = 0.45 + 0.55 * math.sin((i / (n - 1)) * math.pi)
                target = max(0.14, min(1.0, random.uniform(0.2, 1.0) * env + rms_b))
            elif st in ("PTT", "WAKE"):
                target = max(0.18, min(1.0, 0.42 + 0.38 * math.sin(self._tick * 0.25 + i * 0.45) + rms_b))
            elif st == "LISTENING":
                target = max(0.14, min(0.85, 0.30 + 0.24 * math.sin(self._tick * 0.14 + i * 0.5) + rms_b))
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

    def set_audio_level(self, rms: float) -> None:
        self._canvas.set_audio_level(rms)

    def stop(self) -> None:
        self._canvas.stop()

    def _refresh_badge(self) -> None:
        badge = get_state_badge(self._hud_state, theme=self._theme)
        self._badge_lbl.setText(badge["bracketed"])
        self._badge_lbl.setStyleSheet(build_badge_stylesheet(badge, radius=4))
        self._sub_lbl.setText(badge["subtitle"])
        self._sub_lbl.setStyleSheet(
            f"color: {self._theme['TEXT_DIM']}; background: transparent; border: none;"
        )
