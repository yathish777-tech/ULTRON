"""
Movable, frameless, always-on-top Dynamic Island HUD pill for VISION.

Zero third-party dependencies — built with PyQt6 + gui/neuron_theme.py tokens.
"""
from __future__ import annotations

import math
import random
from typing import Any, Optional

from PyQt6.QtCore import QPoint, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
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


class _MiniWaveform(QWidget):
    """Compact 12-bar reactive waveform painted inside the Dynamic Island pill."""

    def __init__(self, theme: dict[str, str], parent: QWidget | None = None):
        super().__init__(parent)
        self._theme = dict(theme)
        self._hud_state = "STANDBY"
        self._tick = 0
        self._bars = [0.2] * 12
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
    Compact, frameless, always-on-top movable Dynamic Island pill for VISION.

    Features:
    - Drag-to-move with monitor-edge snapping and strict on-screen clamping
    - Double-click to restore/focus the main VISION HUD
    - Live state badge, mini waveform, and quick PTT / Mute / Screenshot controls
    """

    ptt_pressed = pyqtSignal()
    ptt_released = pyqtSignal()
    mute_toggled = pyqtSignal()
    screenshot_requested = pyqtSignal()
    restore_requested = pyqtSignal()
    position_changed = pyqtSignal(int, int)

    _state_sig = pyqtSignal(str, bool, bool)

    _W, _H = 408, 46
    _SNAP_PX = 14

    def __init__(self, theme: dict[str, str] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self._theme = dict(theme or NEURON_THEME)
        self._hud_state = "STANDBY"
        self._muted = False
        self._speaking = False
        self._dragging = False
        self._drag_offset = QPoint()

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(self._W, self._H)
        self.setToolTip("Drag to move · Double-click to open VISION HUD")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 10, 6)
        lay.setSpacing(8)

        self._dot_lbl = QLabel("●")
        self._dot_lbl.setFont(mono_font(9, bold=True))
        lay.addWidget(self._dot_lbl)

        self._badge_lbl = QLabel("[ STANDBY ]")
        self._badge_lbl.setFont(mono_font(8, bold=True))
        self._badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge_lbl.setFixedHeight(26)
        lay.addWidget(self._badge_lbl)

        self._wave = _MiniWaveform(self._theme)
        lay.addWidget(self._wave)
        lay.addStretch(1)

        self._ptt_btn = _IslandPTTButton()
        self._ptt_btn.ptt_pressed.connect(self.ptt_pressed.emit)
        self._ptt_btn.ptt_released.connect(self.ptt_released.emit)
        lay.addWidget(self._ptt_btn)

        self._mute_btn = QPushButton("🎙")
        self._mute_btn.setFixedSize(32, 26)
        self._mute_btn.setFont(ui_font(9, bold=True))
        self._mute_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.setToolTip("Toggle Mute [F4]")
        self._mute_btn.clicked.connect(self.mute_toggled.emit)
        lay.addWidget(self._mute_btn)

        self._shot_btn = QPushButton("📷")
        self._shot_btn.setFixedSize(32, 26)
        self._shot_btn.setFont(ui_font(9, bold=True))
        self._shot_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._shot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._shot_btn.setToolTip("Capture Screenshot")
        self._shot_btn.clicked.connect(self.screenshot_requested.emit)
        lay.addWidget(self._shot_btn)

        self._state_sig.connect(self.set_state)
        self.apply_theme(self._theme)
        self.set_state("STANDBY", muted=False, speaking=False)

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
        self._refresh_visuals()
        self.update()

    def _refresh_visuals(self) -> None:
        badge = get_state_badge(self._hud_state, theme=self._theme)
        self._dot_lbl.setStyleSheet(f"color: {badge['core_accent']}; background: transparent;")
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
            # Center-top horizontal snap
            center_x = avail.left() + (avail.width() - self.width()) // 2
            if abs(x - center_x) <= self._SNAP_PX:
                x = center_x

        return QPoint(x, y)

    def place_default(self) -> None:
        """Place centered near the top of the primary screen."""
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

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        radius = (self.height() - 2.0) / 2.0

        p.setBrush(QBrush(qcol(t["DARK"], 238)))
        p.setPen(QPen(qcol(badge["border"], 220), 1.4))
        p.drawRoundedRect(rect, radius, radius)

    def closeEvent(self, event) -> None:
        self._wave.stop()
        super().closeEvent(event)
