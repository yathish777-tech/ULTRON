"""
BOSS-level 3D holographic command-center reactor core and 64px mirrored waveform.

Features:
1. Real 3D rotating wireframe sphere (bright front hemisphere, faint back hemisphere)
2. Three tilted 3D orbit rings with glowing satellites and fading trails
3. Pulsing plasma core with rotating geometric lattice and crisp VISION label
4. 128 audio-reactive radial bars + shockwave rings on loud speech
5. Outer synaptic particle network + data packets flowing into the core (speed tied to net rates)
6. Six larger glass module nodes (Voice, Vision, Memory, Plugins, Web, System) with circuit pulses
7. Animated CPU, MEM, GPU, NET telemetry arcs with clear 13px non-overlapping labels
8. Tall 64px mirrored multi-layer gradient waveform
9. Distinct states (idle, listening, thinking, speaking, muted, error)
10. Smooth boot-up assembly animation (rings & nodes assemble around the core)
11. Cached static grid & corner brackets, adaptive 60/15 FPS, respects Calm mode.
"""
from __future__ import annotations

import io
import math
import random

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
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
    DESIGN_TOKENS,
    FONT_UI_FAMILY,
    NEURON_THEME,
    build_chip_stylesheet,
    get_motion_interval_ms,
    get_semantic_colors,
    get_state_badge,
    normalize_core_state,
    qcol,
    resolve_hud_state,
)

_MODULES: tuple[tuple[str, float], ...] = (
    ("Voice", 180.0),
    ("Vision", 138.0),
    ("Memory", 42.0),
    ("Plugins", 0.0),
    ("Web", -42.0),
    ("System", -138.0),
)


def _pixel_font(family: str, px: int, bold: bool = False) -> QFont:
    f = QFont(family)
    f.setPixelSize(max(12, int(px)))
    f.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return f


def _project_3d(
    x: float, y: float, z: float,
    cx: float, cy: float, radius: float,
    yaw: float, pitch: float, fov: float = 3.2,
) -> tuple[float, float, float]:
    cyw, syw = math.cos(yaw), math.sin(yaw)
    x1 = x * cyw + z * syw
    z1 = -x * syw + z * cyw
    cp, sp = math.cos(pitch), math.sin(pitch)
    y2 = y * cp - z1 * sp
    z2 = y * sp + z1 * cp
    persp = fov / max(0.6, fov + z2)
    return cx + x1 * radius * persp, cy + y2 * radius * persp, z2


def _draw_module_icon(p: QPainter, name: str, cx: float, cy: float, r: float, col: QColor) -> None:
    """Minimal consistent 1.3px geometric line-icon (no emoji)."""
    p.save()
    p.setBrush(Qt.BrushStyle.NoBrush)
    pen = QPen(col, 1.35)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    if name == "Voice":
        p.drawRoundedRect(QRectF(cx - r * 0.35, cy - r * 0.72, r * 0.7, r * 0.95), r * 0.35, r * 0.35)
        p.drawArc(QRectF(cx - r * 0.62, cy - r * 0.38, r * 1.24, r * 0.95), 180 * 16, 180 * 16)
        p.drawLine(QPointF(cx, cy + r * 0.56), QPointF(cx, cy + r * 0.85))
    elif name == "Vision":
        path = QPainterPath(QPointF(cx - r * 0.9, cy))
        path.quadTo(QPointF(cx, cy - r * 0.72), QPointF(cx + r * 0.9, cy))
        path.quadTo(QPointF(cx, cy + r * 0.72), QPointF(cx - r * 0.9, cy))
        p.drawPath(path)
        p.drawEllipse(QPointF(cx, cy), r * 0.28, r * 0.28)
    elif name == "Memory":
        p.drawRoundedRect(QRectF(cx - r * 0.62, cy - r * 0.62, r * 1.24, r * 1.24), 2.0, 2.0)
        p.drawLine(QPointF(cx - r * 0.3, cy - r * 0.2), QPointF(cx + r * 0.3, cy - r * 0.2))
        p.drawLine(QPointF(cx - r * 0.3, cy + r * 0.22), QPointF(cx + r * 0.3, cy + r * 0.22))
    elif name == "Plugins":
        pts = [
            QPointF(cx + r * 0.78 * math.cos(i * math.pi / 3.0), cy + r * 0.78 * math.sin(i * math.pi / 3.0))
            for i in range(6)
        ]
        hp = QPainterPath(pts[0])
        for pt in pts[1:]:
            hp.lineTo(pt)
        hp.closeSubpath()
        p.drawPath(hp)
        p.drawEllipse(QPointF(cx, cy), r * 0.22, r * 0.22)
    elif name == "Web":
        p.drawEllipse(QPointF(cx, cy), r * 0.78, r * 0.78)
        p.drawEllipse(QPointF(cx, cy), r * 0.36, r * 0.78)
        p.drawLine(QPointF(cx - r * 0.76, cy), QPointF(cx + r * 0.76, cy))
    else:  # System
        p.drawRect(QRectF(cx - r * 0.52, cy - r * 0.52, r * 1.04, r * 1.04))
        for off in (-0.25, 0.25):
            p.drawLine(QPointF(cx + off * r, cy - r * 0.85), QPointF(cx + off * r, cy - r * 0.52))
            p.drawLine(QPointF(cx + off * r, cy + r * 0.52), QPointF(cx + off * r, cy + r * 0.85))
            p.drawLine(QPointF(cx - r * 0.85, cy + off * r), QPointF(cx - r * 0.52, cy + off * r))
            p.drawLine(QPointF(cx + r * 0.52, cy + off * r), QPointF(cx + r * 0.85, cy + off * r))
    p.restore()


class NeuronReactorWidget(QWidget):
    """BOSS-level 3D holographic command-center reactor core painted with QPainter."""

    def __init__(
        self,
        face_path: str = "",
        assistant_name: str = "VISION",
        theme: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(360, 320)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._theme = dict(theme or NEURON_THEME)
        self.muted = False
        self.speaking = False
        self.state = "STANDBY"
        self._assistant_name = assistant_name

        # Telemetry
        self._cpu_pct = 0.0
        self._mem_pct = 0.0
        self._gpu_pct = -1.0
        self._net_pct = 0.0
        self._net_rx_kbps = 0.0
        self._net_tx_kbps = 0.0
        self._net_label = "0KB/s"

        # Audio & motion
        self._reduced_motion = False
        self._rms_raw = 0.0
        self._rms_smooth = 0.0
        self._tick = 0
        self._phase = 0.0
        self._yaw = 0.0
        self._breath = 0.0
        self._boot = 0.0  # 0.0 -> 1.0 assembly animation
        self._orbit_angles = [0.0, 120.0, 240.0]
        self._bars = [0.06] * 128
        self._shockwaves: list[float] = []
        self._active_module: str = ""
        self._module_pulses: dict[str, float] = {}

        # Caches
        self._bg_cache: QPixmap | None = None
        self._glow_cache: dict[tuple[str, int], QPixmap] = {}

        # Outer particle network nodes: (angle, r_norm, speed, depth)
        rng = random.Random(2027)
        self._net_nodes: list[tuple[float, float, float, float]] = [
            (
                (i / 24.0) * 2.0 * math.pi + rng.uniform(-0.12, 0.12),
                rng.uniform(0.38, 0.62),
                rng.uniform(0.002, 0.0055) * (1 if i % 2 == 0 else -1),
                rng.uniform(0.4, 1.0),
            )
            for i in range(24)
        ]
        # Flowing data packets toward core: [node_idx, t (1.0 -> 0.0), speed]
        self._data_packets: list[list[float]] = [
            [float(i * 3 % len(self._net_nodes)), rng.random(), rng.uniform(0.014, 0.028)]
            for i in range(10)
        ]

        self._face_px: QPixmap | None = None
        if face_path:
            self._load_face(face_path)

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(get_motion_interval_ms(self.state))

    def _pair_colors(self, t: dict[str, str], core: str) -> tuple[str, str, str]:
        """Return (primary, secondary, highlight) matching each theme's core palette."""
        sem = get_semantic_colors(t)
        if core == "error":
            return sem["error"], "#f97316", "#fecaca"
        if core == "muted":
            return sem["muted"], "#64748b", "#cbd5e1"
        name = t.get("NAME", "neuron")
        if name == "holo-amber":
            # Dark Blue + Yellow command-center palette
            return "#facc15", "#2563eb", "#fef9c3"
        if name == "arc-cyan":
            return "#00d4ff", "#ff6b00", "#d8f8ff"
        return "#22d3ee", "#f59e0b", "#f1f5f9"

    def _tri_colors(self, t: dict[str, str], core: str) -> tuple[str, str, str, str]:
        """Return (yellow_or_pri, deep_blue_or_acc, bright_blue_or_sec, highlight)."""
        pri, sec, hi = self._pair_colors(t, core)
        if core in ("error", "muted"):
            return pri, pri, sec, hi
        if t.get("NAME") == "holo-amber":
            return "#facc15", "#1d4ed8", "#3b82f6", "#fef9c3"
        if t.get("NAME") == "arc-cyan":
            return "#00d4ff", "#ff6b00", "#38bdf8", "#d8f8ff"
        return "#22d3ee", "#f59e0b", "#38bdf8", "#f1f5f9"

    def set_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self._bg_cache = None
        self._glow_cache.clear()
        self.update()

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        self._sync_timer_interval()

    def replay_boot(self) -> None:
        self._boot = 0.0

    def set_active_module(self, module_name: str) -> None:
        self._active_module = (module_name or "").strip().title()
        if self._active_module:
            self._module_pulses[self._active_module] = 0.0

    def pulse_module(self, module_name: str) -> None:
        name = (module_name or "").strip().title()
        if name:
            self._module_pulses[name] = 0.0

    def trigger_sonar_ripple(self) -> None:
        fw = min(self.width(), self.height())
        if len(self._shockwaves) < 4:
            self._shockwaves.append(fw * 0.14)

    def set_network_rates(self, rx_kbps: float, tx_kbps: float) -> None:
        prev = self._net_rx_kbps + self._net_tx_kbps
        self._net_rx_kbps = max(0.0, float(rx_kbps))
        self._net_tx_kbps = max(0.0, float(tx_kbps))
        cur = self._net_rx_kbps + self._net_tx_kbps
        if cur > 350.0 and cur > max(160.0, prev * 2.2):
            self.trigger_sonar_ripple()

    def set_telemetry(
        self, cpu: float, mem: float, net_pct: float, net_label: str = "", gpu: float = -1.0
    ) -> None:
        self._cpu_pct = max(0.0, min(100.0, float(cpu)))
        self._mem_pct = max(0.0, min(100.0, float(mem)))
        self._net_pct = max(0.0, min(100.0, float(net_pct)))
        self._gpu_pct = float(gpu)
        if net_label:
            self._net_label = net_label

    def set_state(self, state: str, muted: bool | None = None, speaking: bool | None = None) -> None:
        if muted is not None:
            self.muted = muted
        if speaking is not None:
            self.speaking = speaking
        self.state = state
        core = normalize_core_state(self.state, muted=self.muted, speaking=self.speaking)
        if core in ("listening", "speaking"):
            self._active_module = "Voice"
            if "Voice" not in self._module_pulses:
                self._module_pulses["Voice"] = 0.0
        elif core == "idle" and self._active_module == "Voice":
            self._active_module = ""
        self._sync_timer_interval()

    def set_audio_level(self, rms: float) -> None:
        try:
            self._rms_raw = max(0.0, min(1.0, float(rms)))
        except (TypeError, ValueError):
            self._rms_raw = 0.0

    def set_rms(self, rms: float) -> None:
        self.set_audio_level(rms)

    def stop(self) -> None:
        if self._tmr.isActive():
            self._tmr.stop()

    def hideEvent(self, event) -> None:
        if self._tmr.isActive():
            self._tmr.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        self._sync_timer_interval()
        if not self._tmr.isActive():
            self._tmr.start()
        super().showEvent(event)

    def resizeEvent(self, event) -> None:
        self._bg_cache = None
        super().resizeEvent(event)

    def _sync_timer_interval(self) -> None:
        if not hasattr(self, "_tmr"):
            return
        want = get_motion_interval_ms(
            self.state, muted=self.muted, speaking=self.speaking, reduced_motion=self._reduced_motion
        )
        if self._tmr.interval() != want:
            self._tmr.setInterval(want)

    def _get_glow_sprite(self, hex_color: str, size_px: int = 16) -> QPixmap:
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
        grad.setColorAt(0.32, qcol(hex_color, 195))
        grad.setColorAt(1.0, qcol(hex_color, 0))
        gp.setPen(Qt.PenStyle.NoPen)
        gp.setBrush(QBrush(grad))
        gp.drawEllipse(QRectF(0.0, 0.0, float(size_px), float(size_px)))
        gp.end()
        if len(self._glow_cache) > 20:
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

    def _ensure_bg_cache(self, w: int, h: int, pri: str, sec: str) -> QPixmap:
        """Cache background grid, corner brackets, and deep tri-color ambient glow."""
        if self._bg_cache is not None and self._bg_cache.width() == w and self._bg_cache.height() == h:
            return self._bg_cache
        px = QPixmap(max(1, w), max(1, h))
        px.fill(QColor(self._theme.get("BG", "#040711")))
        bp = QPainter(px)
        bp.setRenderHint(QPainter.RenderHint.Antialiasing)

        cx, cy = w / 2.0, h / 2.0
        c_yel, c_dblue, c_blu, _hi = self._tri_colors(self._theme, "idle")
        # Deep dark-blue + warm yellow radial ambient wash
        g1 = QRadialGradient(QPointF(cx, cy), max(w, h) * 0.50)
        g1.setColorAt(0.0, qcol(c_yel, 34))
        g1.setColorAt(0.45, qcol(c_dblue, 44))
        g1.setColorAt(1.0, qcol(c_dblue, 0))
        bp.fillRect(px.rect(), QBrush(g1))

        g2 = QRadialGradient(QPointF(cx - w * 0.14, cy + h * 0.08), max(w, h) * 0.48)
        g2.setColorAt(0.0, qcol(c_blu, 42))
        g2.setColorAt(1.0, qcol(c_blu, 0))
        bp.fillRect(px.rect(), QBrush(g2))

        g3 = QRadialGradient(QPointF(cx + w * 0.14, cy - h * 0.06), max(w, h) * 0.44)
        g3.setColorAt(0.0, qcol(c_dblue, 48))
        g3.setColorAt(1.0, qcol(c_dblue, 0))
        bp.fillRect(px.rect(), QBrush(g3))

        # Subtle background grid
        bp.setPen(QPen(qcol(c_blu, 24), 0.7))
        for gx in range(0, w, 32):
            bp.drawLine(gx, 0, gx, h)
        for gy in range(0, h, 32):
            bp.drawLine(0, gy, w, gy)

        # Crisp corner brackets
        m, bl = 14.0, 22.0
        bp.setPen(QPen(qcol(c_yel, 185), 1.5))
        for bx, by, dx, dy in (
            (m, m, 1, 1), (w - m, m, -1, 1), (m, h - m, 1, -1), (w - m, h - m, -1, -1)
        ):
            bp.drawLine(QPointF(bx, by), QPointF(bx + dx * bl, by))
            bp.drawLine(QPointF(bx, by), QPointF(bx, by + dy * bl))
        bp.end()
        self._bg_cache = px
        return px

    def _step(self) -> None:
        win = self.window()
        if not self.isVisible() or (win is not None and win.isMinimized()):
            return

        self._tick += 1
        core = normalize_core_state(self.state, muted=self.muted, speaking=self.speaking)
        motion = 0.35 if self._reduced_motion else 1.0

        # Boot-up assembly easing (0 -> 1)
        if self._boot < 1.0:
            self._boot = min(1.0, self._boot + (0.045 if not self._reduced_motion else 0.15))

        attack = float(DESIGN_TOKENS["motion"]["attack"])
        release = float(DESIGN_TOKENS["motion"]["release"])
        self._rms_smooth += (self._rms_raw - self._rms_smooth) * (attack if self._rms_raw > self._rms_smooth else release)
        self._rms_raw *= 0.87
        rms = self._rms_smooth

        yaw_spd = {
            "idle": 0.008, "listening": 0.014, "thinking": 0.036,
            "speaking": 0.020, "muted": 0.002, "error": 0.018,
        }.get(core, 0.008)
        self._yaw = (self._yaw + yaw_spd * motion) % (2.0 * math.pi)
        self._phase += 0.055 * motion
        self._breath = 0.5 + 0.5 * math.sin(self._phase * 0.9)

        orbit_spds = [1.4, -1.05, 1.85]
        mult = 2.1 if core == "thinking" else 1.45 if core == "speaking" else 1.15 if core == "listening" else 0.25 if core == "muted" else 0.7
        for i, sp in enumerate(orbit_spds):
            self._orbit_angles[i] = (self._orbit_angles[i] + sp * mult * motion) % 360.0

        # 128 audio-reactive radial bars
        n = len(self._bars)
        for i in range(n):
            if core == "muted":
                tgt = 0.02
            elif core == "speaking":
                env = 0.40 + 0.60 * abs(math.sin((i / n) * math.pi * 6.0 + self._phase * 1.9))
                tgt = min(1.0, 0.14 + (0.48 + rms * 0.58) * env)
            elif core == "listening":
                wave = 0.5 + 0.5 * math.sin(i * 0.22 + self._phase * 1.6)
                tgt = min(1.0, 0.12 + rms * 0.88 * (0.45 + 0.55 * wave))
            elif core == "thinking":
                tgt = 0.09 + 0.34 * (0.5 + 0.5 * math.sin(i * 0.18 - self._phase * 2.8))
            elif core == "error":
                tgt = 0.12 + 0.32 * abs(math.sin(i * 0.25 + self._phase * 2.4))
            else:
                tgt = 0.05 + 0.04 * (0.5 + 0.5 * math.sin(i * 0.16 + self._phase * 0.6))
            cur = self._bars[i]
            self._bars[i] = cur + (tgt - cur) * (attack if tgt > cur else release)

        # Shockwave rings on loud speech
        fw = min(self.width(), self.height())
        lim = fw * 0.50
        self._shockwaves = [r + 4.4 * motion for r in self._shockwaves if r + 4.4 * motion < lim]
        if core == "speaking" and rms > 0.52 and len(self._shockwaves) < 3 and (self._tick % 14 == 0):
            self._shockwaves.append(fw * 0.16)

        # Flowing data packets tied to real network rates
        net_total = self._net_rx_kbps + self._net_tx_kbps
        net_mult = 1.0 + min(3.2, net_total / 350.0)
        for pkt in self._data_packets:
            pkt[1] -= pkt[2] * net_mult * motion
            if pkt[1] <= 0.0:
                pkt[1] = 1.0
                pkt[0] = float(random.randrange(len(self._net_nodes)))

        # Active module circuit pulses
        if self._module_pulses:
            done = []
            for m_name, pos in self._module_pulses.items():
                nxt = pos + 0.032 * motion
                if nxt >= 1.0:
                    if m_name == self._active_module and core != "muted":
                        self._module_pulses[m_name] = 0.0
                    else:
                        done.append(m_name)
                else:
                    self._module_pulses[m_name] = nxt
            for m_name in done:
                del self._module_pulses[m_name]

        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        t = self._theme
        core = normalize_core_state(self.state, muted=self.muted, speaking=self.speaking)
        pri, sec, hi = self._pair_colors(t, core)
        boot_ease = 1.0 - (1.0 - self._boot) ** 3

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        fw = min(w, h)

        # 1. Cached dual-tone backdrop, grid & corner brackets
        p.drawPixmap(0, 0, self._ensure_bg_cache(w, h, pri, sec))

        # 2. Outer particle network + flowing data packets into the core
        self._paint_particle_network(p, cx, cy, fw, pri, sec, hi, core)

        # 3. Shockwave rings on loud speech / network spikes
        for sr in self._shockwaves:
            fade = max(0.0, 1.0 - sr / (fw * 0.50))
            p.setPen(QPen(qcol(pri if core == "speaking" else sec, int(185 * fade)), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx - sr, cy - sr, sr * 2.0, sr * 2.0))

        # 4. Real 3D rotating wireframe sphere (bright front, faint back)
        expand = 1.08 if core == "listening" else 1.04 + self._rms_smooth * 0.06 if core == "speaking" else 1.0 + 0.02 * self._breath
        sphere_r = fw * 0.285 * expand * (0.45 + 0.55 * boot_ease)
        self._paint_3d_sphere(p, cx, cy, sphere_r, pri, sec, core)

        # 5. Three tilted 3D orbit rings with glowing satellites & trails
        self._paint_orbit_rings(p, cx, cy, sphere_r * 1.18, pri, sec, hi, core)

        # 6. 128 audio-reactive radial bars
        self._paint_voice_bars(p, cx, cy, fw * (0.55 + 0.45 * boot_ease), pri, sec, hi, core)

        # 7. Telemetry arcs (CPU, MEM, GPU, NET) with crisp 13px non-overlapping labels
        self._paint_telemetry_arcs(p, cx, cy, float(h), fw, t, pri, sec, core)

        # 8. Six larger glass module nodes with active circuit pulses
        self._paint_module_nodes(p, cx, cy, float(w), float(h), fw, t, pri, sec, hi, core, boot_ease)

        # 9. Pulsing plasma core with rotating lattice and VISION text
        self._paint_plasma_core(p, cx, cy, fw, pri, sec, hi, core)

    def _paint_particle_network(
        self, p: QPainter, cx: float, cy: float, fw: float,
        pri: str, sec: str, hi: str, core: str,
    ) -> None:
        pts: list[QPointF] = []
        for ang0, r_norm, spd, depth in self._net_nodes:
            ang = ang0 + self._tick * spd * (0.35 if self._reduced_motion else 1.0)
            pts.append(QPointF(cx + math.cos(ang) * fw * r_norm * 1.16, cy + math.sin(ang) * fw * r_norm * 0.90))

        link_alpha = 18 if core == "muted" else 56
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                if math.hypot(pts[i].x() - pts[j].x(), pts[i].y() - pts[j].y()) < fw * 0.28:
                    p.setPen(QPen(qcol(pri if (i + j) % 2 == 0 else sec, link_alpha), 0.8))
                    p.drawLine(pts[i], pts[j])

        # Faint spokes + glowing packets flowing INTO the core
        spr = self._get_glow_sprite(sec, 12)
        for idx, t_pos, _spd in self._data_packets:
            ni = int(idx) % len(pts)
            outer = pts[ni]
            p.setPen(QPen(qcol(sec, 24 if core == "muted" else 42), 0.7))
            p.drawLine(outer, QPointF(cx, cy))
            if core != "muted":
                px = cx + (outer.x() - cx) * t_pos
                py = cy + (outer.y() - cy) * t_pos
                p.setOpacity(0.85)
                p.drawPixmap(int(px - 6), int(py - 6), spr)
        p.setOpacity(1.0)

        p.setPen(Qt.PenStyle.NoPen)
        for i, pt in enumerate(pts):
            p.setBrush(QBrush(qcol(pri if i % 2 == 0 else sec, 70 if core == "muted" else 165)))
            p.drawEllipse(pt, 2.1, 2.1)

    def _paint_3d_sphere(
        self, p: QPainter, cx: float, cy: float, radius: float,
        pri: str, sec: str, core: str,
    ) -> None:
        pitch = 0.30 + 0.06 * math.sin(self._phase * 0.4)
        front_a = 45 if core == "muted" else 165
        back_a = 16 if core == "muted" else 38
        steps = 28

        for lat_deg in (-54, -27, 0, 27, 54):
            lat = math.radians(lat_deg)
            cl, sl = math.cos(lat), math.sin(lat)
            col = pri if lat_deg == 0 else sec
            prev = None
            for s in range(steps + 1):
                lon = (s / steps) * 2.0 * math.pi
                px, py, pz = _project_3d(cl * math.cos(lon), sl, cl * math.sin(lon), cx, cy, radius, self._yaw, pitch)
                if prev is not None:
                    p.setPen(QPen(qcol(col, front_a if pz >= 0 else back_a), 1.25 if pz >= 0 else 0.75))
                    p.drawLine(QPointF(prev[0], prev[1]), QPointF(px, py))
                prev = (px, py, pz)

        for m in range(6):
            lon = m * (math.pi / 3.0)
            clon, slon = math.cos(lon), math.sin(lon)
            prev = None
            for s in range(steps + 1):
                lat = (s / steps) * 2.0 * math.pi
                cl, sl = math.cos(lat), math.sin(lat)
                px, py, pz = _project_3d(cl * clon, sl, cl * slon, cx, cy, radius, self._yaw, pitch)
                if prev is not None:
                    p.setPen(QPen(qcol(pri if m % 2 == 0 else sec, front_a if pz >= 0 else back_a), 1.1 if pz >= 0 else 0.7))
                    p.drawLine(QPointF(prev[0], prev[1]), QPointF(px, py))
                prev = (px, py, pz)

    def _paint_orbit_rings(
        self, p: QPainter, cx: float, cy: float, radius: float,
        pri: str, sec: str, hi: str, core: str,
    ) -> None:
        c_yel, c_red, c_blu, _hi = self._tri_colors(self._theme, core)
        orbits = ((0.32, 0.24, 0, c_yel), (-0.64, 0.45, 1, c_red), (0.88, -0.48, 2, c_blu))
        steps = 44
        sprites = (
            self._get_glow_sprite(c_yel, 18),
            self._get_glow_sprite(c_red, 18),
            self._get_glow_sprite(c_blu, 18),
        )

        for tx, tz, idx, col in orbits:
            cxt, sxt = math.cos(tx), math.sin(tx)
            czt, szt = math.cos(tz), math.sin(tz)
            phase = math.radians(self._orbit_angles[idx])
            prev = None
            sat_trail: list[tuple[float, float, float]] = []

            for s in range(steps + 1):
                ang = phase + (s / steps) * 2.0 * math.pi
                lx, lz = math.cos(ang), math.sin(ang)
                y1, z1 = -lz * sxt, lz * cxt
                x2, y2 = lx * czt - y1 * szt, lx * szt + y1 * czt
                pt = _project_3d(x2, y2, z1, cx, cy, radius, 0.0, 0.0)
                if s < 5:
                    sat_trail.append(pt)
                if prev is not None:
                    alpha = (195 if pt[2] >= 0 else 52) if core != "muted" else 38
                    p.setPen(QPen(qcol(col, alpha), 1.6 if pt[2] >= 0 else 0.9))
                    p.drawLine(QPointF(prev[0], prev[1]), QPointF(pt[0], pt[1]))
                prev = pt

            if core != "muted" and sat_trail:
                for ti in range(len(sat_trail) - 1, 0, -1):
                    a = int(180 * (1.0 - ti / len(sat_trail)))
                    p.setPen(QPen(qcol(hi, a), 2.2))
                    p.drawLine(QPointF(sat_trail[ti][0], sat_trail[ti][1]), QPointF(sat_trail[ti - 1][0], sat_trail[ti - 1][1]))
                head = sat_trail[0]
                p.drawPixmap(int(head[0] - 9), int(head[1] - 9), sprites[idx])

    def _paint_voice_bars(
        self, p: QPainter, cx: float, cy: float, fw: float,
        pri: str, sec: str, hi: str, core: str,
    ) -> None:
        r_base = fw * 0.215
        max_len = fw * 0.080
        n = len(self._bars)
        dim = core == "muted"
        tri = self._tri_colors(self._theme, core)[:3]
        for i, amp in enumerate(self._bars):
            ang = (i / n) * 2.0 * math.pi - math.pi / 2.0
            ca, sa = math.cos(ang), math.sin(ang)
            blen = max(2.2, amp * max_len)
            col = tri[i % 3]
            p.setPen(QPen(qcol(hi if (amp > 0.62 and not dim) else col, 65 if dim else int(125 + 125 * amp)), 1.45))
            p.drawLine(
                QPointF(cx + r_base * ca, cy + r_base * sa),
                QPointF(cx + (r_base + blen) * ca, cy + (r_base + blen) * sa),
            )

    def _paint_telemetry_arcs(
        self, p: QPainter, cx: float, cy: float, h: float, fw: float,
        t: dict[str, str], pri: str, sec: str, core: str,
    ) -> None:
        r_arc = fw * 0.415
        rect = QRectF(cx - r_arc, cy - r_arc, r_arc * 2.0, r_arc * 2.0)
        sem = get_semantic_colors(t)
        gpu_pct = self._gpu_pct if self._gpu_pct >= 0 else 0.0
        gpu_lbl = f"GPU {self._gpu_pct:.0f}%" if self._gpu_pct >= 0 else "GPU N/A"

        c_yel, c_red, c_blu, _hi = self._tri_colors(t, core)
        items = (
            (156, -42, self._cpu_pct, f"CPU {self._cpu_pct:.0f}%", c_blu, 126),
            (110, -40, gpu_pct, gpu_lbl, c_red, 90),
            (66, -42, self._mem_pct, f"MEM {self._mem_pct:.0f}%", c_yel, 54),
            (-64, -52, self._net_pct, f"NET {self._net_label}", sem["success"], -90),
        )
        p.setFont(_pixel_font(FONT_UI_FAMILY, 13, bold=True))
        for start, span, pct, label, col, mid in items:
            pen = QPen(qcol(t["BORDER"], 150), 3.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(rect, int(start * 16), int(span * 16))
            if pct > 0.5:
                fp = QPen(qcol(col, 230), 3.4)
                fp.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(fp)
                p.drawArc(rect, int(start * 16), int(span * (pct / 100.0) * 16))
            rad = math.radians(mid)
            lr = r_arc + (22.0 if mid != -90 else 18.0)
            lx = cx + lr * math.cos(rad)
            ly = min(h - 14.0, max(14.0, cy - lr * math.sin(rad)))
            p.setPen(QPen(qcol(col, 240), 1))
            p.drawText(QRectF(lx - 60, ly - 10, 120, 20), Qt.AlignmentFlag.AlignCenter, label)

    def _paint_module_nodes(
        self, p: QPainter, cx: float, cy: float, w: float, h: float, fw: float,
        t: dict[str, str], pri: str, sec: str, hi: str, core: str, boot_ease: float,
    ) -> None:
        if w < 420 or h < 300:
            return
        r_inner = fw * 0.27
        rx = min(w * 0.42, fw * 0.72) * boot_ease
        ry = min(h * 0.36, fw * 0.46) * boot_ease
        p.setFont(_pixel_font(FONT_UI_FAMILY, 12, bold=True))

        for label, deg in _MODULES:
            rad = math.radians(deg)
            ca, sa = math.cos(rad), math.sin(rad)
            p0 = QPointF(cx + r_inner * ca, cy - r_inner * sa)
            nx = max(68.0, min(w - 68.0, cx + rx * ca))
            ny = max(34.0, min(h - 38.0, cy - ry * sa))
            elbow = QPointF(cx + (nx - cx) * 0.65, ny)
            node_pt = QPointF(nx, ny)

            is_active = (label == self._active_module) and (core != "muted")
            has_pulse = (label in self._module_pulses) and (core != "muted")

            path = QPainterPath(p0)
            path.lineTo(elbow)
            path.lineTo(node_pt)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(qcol(pri if (is_active or has_pulse) else sec, 195 if is_active else 65), 1.3 if is_active else 0.9))
            p.drawPath(path)

            if has_pulse:
                tt = self._module_pulses[label]
                if tt < 0.5:
                    f = tt * 2.0
                    px, py = p0.x() + (elbow.x() - p0.x()) * f, p0.y() + (elbow.y() - p0.y()) * f
                else:
                    f = (tt - 0.5) * 2.0
                    px, py = elbow.x() + (node_pt.x() - elbow.x()) * f, elbow.y() + (node_pt.y() - elbow.y()) * f
                p.drawPixmap(int(px - 8), int(py - 8), self._get_glow_sprite(pri, 16))

            pw, ph = 112.0, 38.0
            pill = QRectF(nx - pw / 2.0, ny - ph / 2.0, pw, ph)
            g = QLinearGradient(pill.left(), pill.top(), pill.left(), pill.bottom())
            g.setColorAt(0.0, qcol(t["PANEL2"], 230 if is_active else 198))
            g.setColorAt(1.0, QColor(9, 11, 18, 232))
            p.setBrush(QBrush(g))
            p.setPen(QPen(qcol(pri if is_active else sec, 220 if is_active else 72), 1.15))
            p.drawRoundedRect(pill, 12.0, 12.0)

            p.setPen(QPen(QColor(255, 255, 255, 45 if is_active else 24), 0.9))
            p.drawLine(QPointF(pill.left() + 10, pill.top() + 1), QPointF(pill.right() - 10, pill.top() + 1))

            _draw_module_icon(p, label, pill.left() + 22.0, ny, 8.0, qcol(hi if is_active else sec, 240))
            p.setPen(QPen(qcol(hi if is_active else t["TEXT"], 245), 1))
            p.drawText(QRectF(pill.left() + 38.0, pill.top(), pw - 44.0, ph), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

    def _paint_plasma_core(
        self, p: QPainter, cx: float, cy: float, fw: float,
        pri: str, sec: str, hi: str, core: str,
    ) -> None:
        if self._face_px:
            fsz = int(fw * 0.34 * (1.0 + self._breath * 0.02))
            scaled = self._face_px.scaled(fsz, fsz, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(int(cx - fsz / 2.0), int(cy - fsz / 2.0), scaled)
            return

        pulse = 1.0 + (0.045 * self._breath) + (self._rms_smooth * 0.085)
        r = fw * 0.16 * (0.95 if core == "muted" else pulse)

        c_yel, c_red, c_blu, _hi = self._tri_colors(self._theme, core)
        # Plasma aura (blue outer -> red mid -> yellow inner)
        aura = QRadialGradient(QPointF(cx, cy), r * 1.95)
        aa = 28 if core == "muted" else int(95 + self._breath * 35 + self._rms_smooth * 60)
        aura.setColorAt(0.0, qcol(c_yel, aa))
        aura.setColorAt(0.42, qcol(c_red, aa // 2))
        aura.setColorAt(0.76, qcol(c_blu, aa // 3))
        aura.setColorAt(1.0, qcol(c_blu, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(aura))
        p.drawEllipse(QRectF(cx - r * 1.95, cy - r * 1.95, r * 3.9, r * 3.9))

        # Core orb (warm ivory -> luminous yellow -> crimson red -> deep blue edge)
        orb = QRadialGradient(QPointF(cx - r * 0.2, cy - r * 0.2), r * 1.15)
        orb.setColorAt(0.0, qcol(hi, 235 if core != "muted" else 75))
        orb.setColorAt(0.32, qcol(c_yel, 195 if core != "muted" else 55))
        orb.setColorAt(0.66, qcol(c_red, 165 if core != "muted" else 35))
        orb.setColorAt(0.92, qcol(c_blu, 145 if core != "muted" else 28))
        orb.setColorAt(1.0, QColor("#06070c"))
        p.setBrush(QBrush(orb))
        p.setPen(QPen(qcol(c_yel, 210 if core != "muted" else 80), 1.4))
        p.drawEllipse(QRectF(cx - r, cy - r, r * 2.0, r * 2.0))

        # Rotating geometric lattice inside
        hex_r = r * 0.72
        pts = [QPointF(cx + hex_r * math.cos(self._yaw + i * math.pi / 3.0), cy + hex_r * math.sin(self._yaw + i * math.pi / 3.0)) for i in range(6)]
        hp = QPainterPath(pts[0])
        for pt in pts[1:]:
            hp.lineTo(pt)
        hp.closeSubpath()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(hi, 95 if core != "muted" else 35), 1.0))
        p.drawPath(hp)
        for i in range(3):
            p.drawLine(pts[i], pts[i + 3])

        # Crisp VISION text
        pill = QRectF(cx - 46, cy - 13, 92, 26)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(8, 10, 16, 175)))
        p.drawRoundedRect(pill, 6.0, 6.0)
        p.setPen(QPen(qcol(hi, 250 if core != "muted" else 140), 1))
        p.setFont(_pixel_font(FONT_UI_FAMILY, 14, bold=True))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, self._assistant_name.upper())


class _WaveformCanvas(QWidget):
    """64px mirrored multi-layer waveform with dual-tone gradients and centre glow."""

    _SAMPLES = 88

    def __init__(self, theme: dict[str, str], parent: QWidget | None = None):
        super().__init__(parent)
        self._theme = dict(theme)
        self._hud_state = "STANDBY"
        self._reduced_motion = False
        self._phase = 0.0
        self._rms_raw = 0.0
        self._rms_smooth = 0.0
        self._amp = [0.06] * self._SAMPLES
        self.setFixedHeight(64)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(get_motion_interval_ms(self._hud_state))

    def _sync_interval(self) -> None:
        want = get_motion_interval_ms(self._hud_state, reduced_motion=self._reduced_motion)
        if self._tmr.interval() != want:
            self._tmr.setInterval(want)

    def set_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.update()

    def set_reduced_motion(self, enabled: bool) -> None:
        self._reduced_motion = bool(enabled)
        self._sync_interval()

    def set_hud_state(self, hud_state: str) -> None:
        self._hud_state = hud_state
        self._sync_interval()

    def set_audio_level(self, rms: float) -> None:
        try:
            self._rms_raw = max(0.0, min(1.0, float(rms)))
        except (TypeError, ValueError):
            self._rms_raw = 0.0

    def stop(self) -> None:
        if self._tmr.isActive():
            self._tmr.stop()

    def hideEvent(self, event) -> None:
        if self._tmr.isActive():
            self._tmr.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        self._sync_interval()
        if not self._tmr.isActive():
            self._tmr.start()
        super().showEvent(event)

    def _step(self) -> None:
        win = self.window()
        if not self.isVisible() or (win is not None and win.isMinimized()):
            return
        core = normalize_core_state(self._hud_state)
        attack = float(DESIGN_TOKENS["motion"]["attack"])
        release = float(DESIGN_TOKENS["motion"]["release"])
        self._rms_smooth += (self._rms_raw - self._rms_smooth) * (attack if self._rms_raw > self._rms_smooth else release)
        self._rms_raw *= 0.86
        spd = {"idle": 0.06, "listening": 0.14, "thinking": 0.24, "speaking": 0.22, "muted": 0.0, "error": 0.16}.get(core, 0.08)
        self._phase += spd * (0.35 if self._reduced_motion else 1.0)

        n = len(self._amp)
        rms = self._rms_smooth
        for i in range(n):
            u = i / max(1, n - 1)
            env = math.sin(u * math.pi) ** 1.05
            if core == "muted":
                target = 0.015
            elif core == "speaking":
                mod = 0.55 + 0.45 * math.sin(u * 18.0 + self._phase * 2.2) * math.cos(u * 7.0 - self._phase)
                target = min(1.0, (0.55 + rms * 0.52) * mod * env)
            elif core == "listening":
                target = min(0.96, (0.24 + rms * 0.78) * (0.55 + 0.45 * math.sin(u * 14.0 + self._phase * 1.6)) * env)
            elif core == "thinking":
                pulse = math.exp(-((u - ((self._phase * 0.14) % 1.0)) * 5.8) ** 2)
                target = (0.05 + 0.68 * pulse) * env
            elif core == "error":
                target = (0.12 + 0.30 * abs(math.sin(u * 20.0 + self._phase * 2.4))) * env
            else:
                target = (0.08 + 0.06 * math.sin(u * 8.0 + self._phase)) * env
            cur = self._amp[i]
            self._amp[i] = cur + (target - cur) * (attack if target > cur else release)
        self.update()

    def _build_path(self, w: float, mid_y: float, max_h: float, scale: float) -> QPainterPath:
        n = len(self._amp)
        xs = [(i / max(1, n - 1)) * w for i in range(n)]
        top = [QPointF(xs[i], mid_y - self._amp[i] * max_h * scale) for i in range(n)]
        bot = [QPointF(xs[i], mid_y + self._amp[i] * max_h * scale) for i in range(n)]
        path = QPainterPath(top[0])
        for i in range(1, n):
            prev, cur = top[i - 1], top[i]
            path.quadTo(prev, QPointF((prev.x() + cur.x()) * 0.5, (prev.y() + cur.y()) * 0.5))
        path.lineTo(top[-1])
        for i in range(n - 1, 0, -1):
            cur, prev = bot[i], bot[i - 1]
            path.quadTo(cur, QPointF((cur.x() + prev.x()) * 0.5, (cur.y() + prev.y()) * 0.5))
        path.lineTo(bot[0])
        path.closeSubpath()
        return path

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        mid_y, max_h = h / 2.0, h / 2.0 - 3.0
        t = self._theme
        core = normalize_core_state(self._hud_state)
        sem = get_semantic_colors(t)

        if core == "muted":
            p.setPen(QPen(qcol(sem["muted"], 145), 1.4))
            p.drawLine(QPointF(0.0, mid_y), QPointF(w, mid_y))
            return

        name = t.get("NAME", "neuron")
        if core == "error":
            c_out, c_mid, c_in, hi = "#f97316", sem["error"], "#fecaca", "#fecaca"
        elif name == "holo-amber":
            c_out, c_mid, c_in, hi = "#1d4ed8", "#3b82f6", "#facc15", "#fef9c3"
        elif name == "arc-cyan":
            c_out, c_mid, c_in, hi = "#38bdf8", "#ff6b00", "#00d4ff", "#d8f8ff"
        else:
            c_out, c_mid, c_in, hi = "#22d3ee", "#f59e0b", "#f1f5f9", "#f1f5f9"

        for scale, col, alpha, pw in ((1.0, c_out, 66, 1.1), (0.74, c_mid, 108, 1.3), (0.44, c_in, 165, 1.45)):
            path = self._build_path(w, mid_y, max_h, scale)
            grad = QLinearGradient(0.0, mid_y - max_h * scale, 0.0, mid_y + max_h * scale)
            grad.setColorAt(0.0, qcol(col, 14))
            grad.setColorAt(0.5, qcol(col, alpha))
            grad.setColorAt(1.0, qcol(col, 14))
            p.setBrush(QBrush(grad))
            p.setPen(QPen(qcol(col, min(235, alpha + 50)), pw))
            p.drawPath(path)

        cg = QLinearGradient(0.0, mid_y, w, mid_y)
        cg.setColorAt(0.0, qcol(c_out, 0))
        cg.setColorAt(0.5, qcol(hi, 200))
        cg.setColorAt(1.0, qcol(c_out, 0))
        p.setPen(QPen(QBrush(cg), 1.3))
        p.drawLine(QPointF(0.0, mid_y), QPointF(w, mid_y))


class WaveformBarWidget(QFrame):
    """Waveform card pairing ONE crisp status chip with the 64px mirrored waveform."""

    def __init__(self, theme: dict[str, str] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._theme = dict(theme or NEURON_THEME)
        self._hud_state = "STANDBY"
        self.setObjectName("NeuronWaveformBar")
        self.setFixedHeight(104)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(6)

        row = QHBoxLayout()
        row.addStretch(1)
        self._badge_lbl = QLabel("STANDBY")
        self._badge_lbl.setFont(_pixel_font(FONT_UI_FAMILY, 12, bold=True))
        self._badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self._badge_lbl)
        row.addStretch(1)
        lay.addLayout(row)

        self._canvas = _WaveformCanvas(self._theme)
        lay.addWidget(self._canvas)

        self.apply_theme(self._theme)
        self.set_state("STANDBY")

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.setStyleSheet(
            f"QFrame#NeuronWaveformBar {{"
            f"  background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 {theme['PANEL2_SURFACE']}, stop:1 {theme['PANEL_SURFACE']});"
            f"  border: 1px solid {theme['BORDER']}; border-radius: 12px;"
            f"}}"
        )
        self._canvas.set_theme(theme)
        self._refresh_badge()

    def set_state(self, state: str, muted: bool = False, speaking: bool = False) -> None:
        self._hud_state = resolve_hud_state(state, muted=muted, speaking=speaking)
        self._canvas.set_hud_state(self._hud_state)
        self._refresh_badge()

    def set_audio_level(self, rms: float) -> None:
        self._canvas.set_audio_level(rms)

    def set_reduced_motion(self, enabled: bool) -> None:
        self._canvas.set_reduced_motion(enabled)

    def stop(self) -> None:
        self._canvas.stop()

    def _refresh_badge(self) -> None:
        badge = get_state_badge(self._hud_state, theme=self._theme)
        self._badge_lbl.setText(badge["label"])
        self._badge_lbl.setStyleSheet(build_chip_stylesheet(badge, radius=10))
