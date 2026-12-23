"""
Movable, frameless, always-on-top iOS Liquid Glass Dynamic Island HUD pill for VISION.

Supports 3 switchable size modes:
- small : Compact pill with status glyph + minimal audio waveform only
- medium: Default pill with state badge, waveform, PTT, Mute, Screenshot
- large : Expanded pill adding a live status/reminder/task snippet row

Zero third-party dependencies — built with PyQt6 + gui/neuron_theme.py tokens.
"""
from __future__ import annotations

import math
import random

from PyQt6.QtCore import QPoint, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .neuron_theme import (
    NEURON_THEME,
    build_badge_stylesheet,
    build_button_stylesheet,
    get_state_badge,
    mono_font,
    qcol,
    resolve_hud_state,
    ui_font,
)

ISLAND_MODES: tuple[str, ...] = ("small", "medium", "large")
_MODE_SIZES: dict[str, tuple[int, int]] = {
    "small": (156, 36),
    "medium": (438, 46),
    "large": (472, 114),
}


class _MiniWaveform(QWidget):
    """Compact reactive waveform painted inside the Dynamic Island pill."""

    def __init__(self, theme: dict[str, str], bar_count: int = 12, parent: QWidget | None = None):
        super().__init__(parent)
        self._theme = dict(theme)
        self._hud_state = "STANDBY"
        self._tick = 0
        self._bar_count = bar_count
        self._bars = [0.2] * bar_count
        self.setFixedSize(56, 22)

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(45)

    def set_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.update()

    def set_hud_state(self, hud_state: str) -> None:
        self._hud_state = hud_state

    def stop(self) -> None:
        self._tmr.stop()

    def _step(self) -> None:
        if not self.isVisible():
            return
        self._tick += 1
        st = self._hud_state
        n = len(self._bars)
        for i in range(n):
            if st == "MUTED":
                tgt = 0.1
            elif st == "SPEAKING":
                tgt = random.uniform(0.25, 1.0)
            elif st in ("PTT", "WAKE"):
                tgt = 0.45 + 0.45 * math.sin(self._tick * 0.35 + i * 0.6)
            elif st == "LISTENING":
                tgt = 0.3 + 0.28 * math.sin(self._tick * 0.18 + i * 0.55)
            else:
                tgt = 0.16 + 0.12 * math.sin(self._tick * 0.1 + i * 0.5)
            self._bars[i] += (tgt - self._bars[i]) * 0.38
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        badge = get_state_badge(self._hud_state, theme=self._theme)
        col = badge["core_accent"]
        sec = badge["secondary"]

        w, h = float(self.width()), float(self.height())
        n = len(self._bars)
        gap = 2.0
        bw = max(2.0, (w - (n - 1) * gap) / n)
        mid = h / 2.0

        p.setPen(Qt.PenStyle.NoPen)
        for i, amp in enumerate(self._bars):
            bh = max(3.0, amp * (h - 4.0))
            x = i * (bw + gap)
            y = mid - bh / 2.0
            c = col if (self._hud_state != "SPEAKING" or i % 2 == 0) else sec
            p.setBrush(QBrush(qcol(c, 130 if self._hud_state == "MUTED" else 225)))
            p.drawRoundedRect(QRectF(x, y, bw, bh), 1.2, 1.2)


class _IslandPTTButton(QPushButton):
    """Hold-to-talk PTT button inside the Dynamic Island pill."""

    ptt_pressed = pyqtSignal()
    ptt_released = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__("PTT", parent)
        self._pressed_mouse = False
        self.setFixedSize(46, 26)
        self.setFont(mono_font(7, bold=True))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Hold for Push-to-Talk")

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self._pressed_mouse = True
            self.ptt_pressed.emit()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self._pressed_mouse:
            self._pressed_mouse = False
            self.ptt_released.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)


class DynamicIslandWidget(QWidget):
    """
    Movable, frameless, always-on-top iOS Liquid Glass Dynamic Island pill.

    Features:
    - 3 switchable sizes: Small / Medium / Large
    - Layered translucent glass backdrop + specular top sheen + crisp rim
    - Drag-to-move with monitor-edge snapping and strict on-screen clamping
    - Double-click to restore/focus the main VISION HUD
    """

    ptt_pressed = pyqtSignal()
    ptt_released = pyqtSignal()
    mute_toggled = pyqtSignal()
    screenshot_requested = pyqtSignal()
    restore_requested = pyqtSignal()
    work_modes_requested = pyqtSignal()
    ambient_sound_requested = pyqtSignal(str)
    position_changed = pyqtSignal(int, int)
    mode_changed = pyqtSignal(str)

    _state_sig = pyqtSignal(str, bool, bool)
    _toast_sig = pyqtSignal(str)
    _media_sig = pyqtSignal(str, bool)

    _SNAP_PX = 14

    def __init__(
        self,
        theme: dict[str, str] | None = None,
        mode: str = "medium",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._theme = dict(theme or NEURON_THEME)
        self._hud_state = "STANDBY"
        self._muted = False
        self._speaking = False
        self._dragging = False
        self._drag_offset = QPoint()
        self._mode = mode if mode in _MODE_SIZES else "medium"
        self._status_text = "VISION · Ready"

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setToolTip("Drag to move · Double-click to open VISION HUD")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 6, 10, 6)
        outer.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(7)

        self._dot_lbl = QLabel("●")
        self._dot_lbl.setFont(mono_font(9, bold=True))
        top.addWidget(self._dot_lbl)

        self._glyph_lbl = QLabel("👂")
        self._glyph_lbl.setFont(ui_font(10))
        top.addWidget(self._glyph_lbl)

        self._badge_lbl = QLabel("[ STANDBY ]")
        self._badge_lbl.setFont(mono_font(8, bold=True))
        self._badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge_lbl.setFixedHeight(26)
        top.addWidget(self._badge_lbl)

        self._wave = _MiniWaveform(self._theme)
        top.addWidget(self._wave)
        top.addStretch(1)

        self._ptt_btn = _IslandPTTButton()
        self._ptt_btn.ptt_pressed.connect(self.ptt_pressed.emit)
        self._ptt_btn.ptt_released.connect(self.ptt_released.emit)
        top.addWidget(self._ptt_btn)

        self._mute_btn = QPushButton("🎙")
        self._mute_btn.setFixedSize(30, 26)
        self._mute_btn.setFont(ui_font(9, bold=True))
        self._mute_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.setToolTip("Toggle Mute [F4]")
        self._mute_btn.clicked.connect(self.mute_toggled.emit)
        top.addWidget(self._mute_btn)

        self._shot_btn = QPushButton("📷")
        self._shot_btn.setFixedSize(30, 26)
        self._shot_btn.setFont(ui_font(9, bold=True))
        self._shot_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._shot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._shot_btn.setToolTip("Capture Screenshot")
        self._shot_btn.clicked.connect(self.screenshot_requested.emit)
        top.addWidget(self._shot_btn)

        self._size_btn = QPushButton("M")
        self._size_btn.setFixedSize(24, 24)
        self._size_btn.setFont(mono_font(7, bold=True))
        self._size_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._size_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._size_btn.setToolTip("Cycle Island Size (Small / Medium / Large)")
        self._size_btn.clicked.connect(self.cycle_mode)
        top.addWidget(self._size_btn)

        outer.addLayout(top)

        # Expanded detail strip (shown in 'large' mode)
        self._detail_row = QWidget()
        detail_lay = QHBoxLayout(self._detail_row)
        detail_lay.setContentsMargins(2, 0, 2, 0)
        detail_lay.setSpacing(8)

        self._status_lbl = QLabel(self._status_text)
        self._status_lbl.setFont(mono_font(7))
        self._status_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        detail_lay.addWidget(self._status_lbl, stretch=1)

        self._expand_btn = QPushButton("OPEN HUD")
        self._expand_btn.setFixedHeight(20)
        self._expand_btn.setFont(mono_font(7, bold=True))
        self._expand_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._expand_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._expand_btn.clicked.connect(self.restore_requested.emit)
        detail_lay.addWidget(self._expand_btn)

        outer.addWidget(self._detail_row)

        # Now-Playing media strip (shown ONLY in 'large' mode, zero overhead otherwise)
        self._media_row = QWidget()
        media_lay = QHBoxLayout(self._media_row)
        media_lay.setContentsMargins(2, 0, 2, 0)
        media_lay.setSpacing(6)

        self._track_lbl = QLabel("No media playing")
        self._track_lbl.setFont(mono_font(7))
        self._track_lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        media_lay.addWidget(self._track_lbl, stretch=1)

        def _mbtn(text: str, tip: str, cmd: str) -> QPushButton:
            b = QPushButton(text)
            b.setFixedSize(26, 20)
            b.setFont(ui_font(8, bold=True))
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(tip)
            b.clicked.connect(lambda: self._dispatch_media(cmd))
            media_lay.addWidget(b)
            return b

        self._prev_btn = _mbtn("⏮", "Previous track", "prev")
        self._play_btn = _mbtn("▶", "Play / Pause", "play_pause")
        self._next_btn = _mbtn("⏭", "Next track", "next")

        self._ambient_idx = 0
        self._ambient_choices = ("off", "rain", "brown_noise", "lofi_hum")
        self._ambient_btn = QPushButton("🔇")
        self._ambient_btn.setFixedSize(26, 20)
        self._ambient_btn.setFont(ui_font(8, bold=True))
        self._ambient_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._ambient_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ambient_btn.setToolTip("Cycle ambient sound: Off / Rain / Brown Noise / Lo-Fi Hum")
        self._ambient_btn.clicked.connect(self._cycle_ambient_sound)
        media_lay.addWidget(self._ambient_btn)

        self._modes_btn = QPushButton("MODES")
        self._modes_btn.setFixedHeight(20)
        self._modes_btn.setFont(mono_font(7, bold=True))
        self._modes_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._modes_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._modes_btn.setToolTip("Open Work Modes & Routines")
        self._modes_btn.clicked.connect(self.work_modes_requested.emit)
        detail_lay.addWidget(self._modes_btn)

        outer.addWidget(self._media_row)

        self._media_tmr = QTimer(self)
        self._media_tmr.setInterval(2500)
        self._media_tmr.timeout.connect(self._poll_now_playing)
        self._media_sig.connect(self._apply_now_playing)

        self._state_sig.connect(self.set_state)
        self._toast_sig.connect(self.set_status_text)

        self.apply_theme(self._theme)
        self.set_mode(self._mode, emit=False)
        self.set_state("STANDBY", muted=False, speaking=False)

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str, emit: bool = True) -> str:
        """Switch Dynamic Island size between 'small', 'medium', and 'large'."""
        norm = (mode or "medium").strip().lower()
        if norm not in _MODE_SIZES:
            norm = "medium"
        self._mode = norm
        w, h = _MODE_SIZES[norm]
        self.setFixedSize(w, h)

        is_small = norm == "small"
        is_large = norm == "large"

        self._glyph_lbl.setVisible(is_small)
        self._badge_lbl.setVisible(not is_small)
        self._ptt_btn.setVisible(not is_small)
        self._mute_btn.setVisible(not is_small)
        self._shot_btn.setVisible(not is_small)
        self._detail_row.setVisible(is_large)
        self._media_row.setVisible(is_large)
        self._size_btn.setText({"small": "S", "medium": "M", "large": "L"}[norm])
        self._wave.setFixedSize(62 if is_small else 56, 20 if is_small else 22)
        if is_large and self.isVisible():
            if not self._media_tmr.isActive():
                self._media_tmr.start()
            self._poll_now_playing()
        elif self._media_tmr.isActive():
            self._media_tmr.stop()

        self.move(self.clamp_and_snap_pos(self.pos(), snap=False))
        self.update()
        if emit:
            self.mode_changed.emit(norm)
        return norm

    def cycle_mode(self) -> str:
        idx = ISLAND_MODES.index(self._mode) if self._mode in ISLAND_MODES else 1
        nxt = ISLAND_MODES[(idx + 1) % len(ISLAND_MODES)]
        return self.set_mode(nxt, emit=True)

    def set_status_text(self, text: str) -> None:
        self._status_text = (text or "").strip()[:64] or "VISION · Ready"
        self._status_lbl.setText(self._status_text)

    def show_toast_threadsafe(self, text: str) -> None:
        self._toast_sig.emit(str(text))

    def set_state_threadsafe(self, state: str, muted: bool = False, speaking: bool = False) -> None:
        """Thread-safe state sync helper."""
        self._state_sig.emit(state, bool(muted), bool(speaking))

    def set_state(self, state: str, muted: bool = False, speaking: bool = False) -> None:
        self._muted = bool(muted)
        self._speaking = bool(speaking)
        self._hud_state = resolve_hud_state(state, muted=self._muted, speaking=self._speaking)
        self._wave.set_hud_state(self._hud_state)
        self._refresh_visuals()
        self.update()

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self._wave.set_theme(self._theme)
        self._shot_btn.setStyleSheet(build_button_stylesheet(self._theme, "utility", radius=13, padding="0"))
        self._size_btn.setStyleSheet(build_button_stylesheet(self._theme, "ghost", radius=12, padding="0"))
        self._expand_btn.setStyleSheet(build_button_stylesheet(self._theme, "ghost", radius=8, padding="0 6px"))
        self._status_lbl.setStyleSheet(f"color: {self._theme['TEXT_MED']}; background: transparent;")
        self._track_lbl.setStyleSheet(f"color: {self._theme['PRI']}; background: transparent;")
        m_css = build_button_stylesheet(self._theme, "utility", radius=6, padding="0")
        for b in (self._prev_btn, self._play_btn, self._next_btn, self._ambient_btn):
            b.setStyleSheet(m_css)
        self._modes_btn.setStyleSheet(build_button_stylesheet(self._theme, "ghost", radius=8, padding="0 6px"))
        self._refresh_visuals()
        self.update()

    def _refresh_visuals(self) -> None:
        badge = get_state_badge(self._hud_state, theme=self._theme)
        self._dot_lbl.setStyleSheet(f"color: {badge['core_accent']}; background: transparent;")
        glyph_map = {
            "STANDBY": "✨",
            "LISTENING": "👂",
            "PTT": "🎙",
            "WAKE": "⚡",
            "SPEAKING": "🔊",
            "THINKING": "🧠",
            "PROCESSING": "⚙",
            "MUTED": "🔇",
            "ERROR": "⚠",
        }
        self._glyph_lbl.setText(glyph_map.get(self._hud_state, "●"))
        self._glyph_lbl.setStyleSheet("background: transparent;")
        self._badge_lbl.setText(badge["bracketed"])
        self._badge_lbl.setStyleSheet(build_badge_stylesheet(badge, radius=12))

        is_ptt = self._hud_state == "PTT"
        self._ptt_btn.setText("LIVE" if is_ptt else "PTT")
        self._ptt_btn.setStyleSheet(
            build_button_stylesheet(self._theme, "ptt_active" if is_ptt else "ptt", radius=13, padding="0")
        )

        if self._muted:
            self._mute_btn.setText("🔇")
            self._mute_btn.setStyleSheet(build_button_stylesheet(self._theme, "muted", radius=13, padding="0"))
        else:
            self._mute_btn.setText("🎙")
            self._mute_btn.setStyleSheet(build_button_stylesheet(self._theme, "success", radius=13, padding="0"))

    def clamp_and_snap_pos(self, pos: QPoint, snap: bool = True) -> QPoint:
        """Clamp position inside available screen geometry and snap near edges."""
        app = QApplication.instance()
        screen = app.screenAt(pos) if app else None
        if screen is None and app is not None:
            screen = app.primaryScreen()
        if screen is None:
            return QPoint(max(0, pos.x()), max(0, pos.y()))

        avail = screen.availableGeometry()
        min_x = avail.left()
        max_x = max(min_x, avail.right() - self.width() + 1)
        min_y = avail.top()
        max_y = max(min_y, avail.bottom() - self.height() + 1)

        x = max(min_x, min(max_x, pos.x()))
        y = max(min_y, min(max_y, pos.y()))

        if snap:
            if abs(x - min_x) <= self._SNAP_PX:
                x = min_x + 6
            elif abs(x - max_x) <= self._SNAP_PX:
                x = max_x - 6
            if abs(y - min_y) <= self._SNAP_PX:
                y = min_y + 6
            elif abs(y - max_y) <= self._SNAP_PX:
                y = max_y - 6
            center_x = avail.left() + (avail.width() - self.width()) // 2
            if abs(x - center_x) <= self._SNAP_PX:
                x = center_x

        return QPoint(x, y)

    def place_default(self) -> None:
        app = QApplication.instance()
        screen = app.primaryScreen() if app else None
        if screen is None:
            self.move(100, 12)
            return
        avail = screen.availableGeometry()
        x = avail.left() + (avail.width() - self.width()) // 2
        y = avail.top() + 10
        self.move(self.clamp_and_snap_pos(QPoint(x, y), snap=False))

    def set_position_clamped(self, x: int, y: int) -> QPoint:
        pt = self.clamp_and_snap_pos(QPoint(int(x), int(y)), snap=False)
        self.move(pt)
        return pt

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_offset = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._dragging and (e.buttons() & Qt.MouseButton.LeftButton):
            target = e.globalPosition().toPoint() - self._drag_offset
            self.move(self.clamp_and_snap_pos(target, snap=True))
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if self._dragging and e.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            pos = self.pos()
            self.position_changed.emit(pos.x(), pos.y())
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self.restore_requested.emit()
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._theme
        badge = get_state_badge(self._hud_state, theme=t)

        w, h = float(self.width()), float(self.height())
        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        radius = min(24.0, (h - 2.0) / 2.0)

        # Layered iOS Liquid Glass translucent backdrop
        bg_grad = QLinearGradient(0.0, 0.0, 0.0, h)
        bg_grad.setColorAt(0.0, qcol(t["PANEL2"], 226))
        bg_grad.setColorAt(0.45, qcol(t["DARK"], 216))
        bg_grad.setColorAt(1.0, qcol(t["BG"], 236))
        p.setBrush(QBrush(bg_grad))
        p.setPen(QPen(qcol(badge["border"], 205), 1.3))
        p.drawRoundedRect(rect, radius, radius)

        # Subtle frosted specular inner highlight along upper glass edge
        sheen_rect = QRectF(3.5, 2.5, w - 7.0, max(10.0, (h - 4.0) * 0.44))
        sheen = QLinearGradient(0.0, sheen_rect.top(), 0.0, sheen_rect.bottom())
        sheen.setColorAt(0.0, QColor(255, 255, 255, 36))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(sheen))
        p.drawRoundedRect(sheen_rect, max(6.0, radius - 3.0), max(6.0, radius - 3.0))

        # Crisp inner hairline rim
        inner = QRectF(2.2, 2.2, w - 4.4, h - 4.4)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 26), 0.8))
        p.drawRoundedRect(inner, max(6.0, radius - 1.2), max(6.0, radius - 1.2))

    def _poll_now_playing(self) -> None:
        if self._mode != "large" or not self.isVisible():
            return
        import threading

        def _worker() -> None:
            try:
                from actions.computer_settings import get_now_playing

                info = get_now_playing()
                title = str(info.get("title") or "").strip()
                playing = bool(info.get("playing", False))
                self._media_sig.emit(title, playing)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_now_playing(self, title: str, playing: bool) -> None:
        if title:
            clipped = title if len(title) <= 34 else title[:32] + "…"
            self._track_lbl.setText(f"♪ {clipped}")
            self._track_lbl.setToolTip(title)
        else:
            self._track_lbl.setText("No media playing")
            self._track_lbl.setToolTip("")
        self._play_btn.setText("⏸" if playing else "▶")

    def _cycle_ambient_sound(self) -> None:
        self._ambient_idx = (self._ambient_idx + 1) % len(self._ambient_choices)
        choice = self._ambient_choices[self._ambient_idx]
        self.set_ambient_sound_label(choice)
        self.ambient_sound_requested.emit(choice)

    def set_ambient_sound_label(self, sound: str) -> None:
        norm = (sound or "off").strip().lower()
        glyphs = {"off": "🔇", "rain": "🌧", "brown_noise": "🌊", "lofi_hum": "🎧"}
        self._ambient_btn.setText(glyphs.get(norm, "🔊"))
        if norm in self._ambient_choices:
            self._ambient_idx = self._ambient_choices.index(norm)

    def _dispatch_media(self, command: str) -> None:
        import threading

        def _worker() -> None:
            try:
                from actions.computer_settings import media_next, media_play_pause, media_prev

                if command == "prev":
                    media_prev()
                elif command == "next":
                    media_next()
                else:
                    media_play_pause()
            except Exception:
                pass
            self._poll_now_playing()

        threading.Thread(target=_worker, daemon=True).start()

    def showEvent(self, event) -> None:
        if self._mode == "large" and not self._media_tmr.isActive():
            self._media_tmr.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        if self._media_tmr.isActive():
            self._media_tmr.stop()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        if self._media_tmr.isActive():
            self._media_tmr.stop()
        self._wave.stop()
        super().closeEvent(event)
