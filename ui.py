from __future__ import annotations

import json
import math
import os
import platform
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
from PyQt6.QtCore import (
    QEvent,
    QPointF,
    QRectF,
    QThread,
    QTimer,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QConicalGradient,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.clipboard_history import ClipboardHistory
from core.ptt import PTTController

from gui.dynamic_island import DynamicIslandWidget
from gui.neuron_reactor import NeuronReactorWidget, WaveformBarWidget
from gui.neuron_theme import (
    ARC_CYAN_THEME,
    HOLO_AMBER_THEME,
    NEURON_THEME,
    build_badge_stylesheet,
    build_chip_stylesheet,
    build_button_stylesheet,
    build_dialog_stylesheet,
    build_input_stylesheet,
    build_panel_stylesheet,
    build_scrollbar_stylesheet,
    build_window_stylesheet,
    get_state_badge,
    get_theme,
    mono_font,
    qcol,
    shift_theme_accent,
    ui_font,
)
from gui.telemetry_panels import (
    NetworkSparklineWidget,
    NeuronPanelCard,
    StoragePanelWidget,
    SystemMetricsCollector,
    SystemsPanelWidget,
    TasksPanelWidget,
    WindowsPanelWidget,
)

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


BASE_DIR = _base_dir()
CONFIG_DIR = BASE_DIR / "config"
API_FILE = CONFIG_DIR / "api_keys.json"


def _read_full_config() -> dict:
    """Read api_keys.json config dict. Returns {} on any error."""
    try:
        return json.loads(API_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


_DEFAULT_W, _DEFAULT_H = 1260, 790
_MIN_W, _MIN_H = 1000, 640
_LEFT_W = 260
_RIGHT_W = 360

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

_ACTIVE_THEME: dict[str, str] = get_theme("neuron")


class C:
    BG = NEURON_THEME["BG"]
    PANEL = NEURON_THEME["PANEL"]
    PANEL2 = NEURON_THEME["PANEL2"]
    BORDER = NEURON_THEME["BORDER"]
    BORDER_B = NEURON_THEME["BORDER_B"]
    BORDER_A = NEURON_THEME["BORDER_A"]
    PRI = NEURON_THEME["PRI"]
    PRI_DIM = NEURON_THEME["PRI_DIM"]
    PRI_GHO = NEURON_THEME["PRI_GHO"]
    SYNAPSE = NEURON_THEME["SYNAPSE"]
    GRID = NEURON_THEME["GRID"]
    ACC = NEURON_THEME["ACC"]
    ACC2 = NEURON_THEME["ACC2"]
    GREEN = NEURON_THEME["GREEN"]
    GREEN_D = NEURON_THEME["GREEN_D"]
    RED = NEURON_THEME["RED"]
    MUTED_C = NEURON_THEME["MUTED_C"]
    TEXT = NEURON_THEME["TEXT"]
    TEXT_DIM = NEURON_THEME["TEXT_DIM"]
    TEXT_MED = NEURON_THEME["TEXT_MED"]
    WHITE = NEURON_THEME["WHITE"]
    DARK = NEURON_THEME["DARK"]
    BAR_BG = NEURON_THEME["BAR_BG"]


_HUE_LINKED = (
    "BG", "PANEL", "PANEL2", "BORDER", "BORDER_B", "BORDER_A",
    "PRI", "PRI_DIM", "PRI_GHO", "SYNAPSE", "GRID",
    "TEXT", "TEXT_DIM", "TEXT_MED", "WHITE", "DARK", "BAR_BG",
)
_PALETTE_DEFAULTS: dict[str, str] = {k: getattr(C, k) for k in _HUE_LINKED}

DEFAULT_UI_COLOR = _PALETTE_DEFAULTS["PRI"]


def apply_ui_theme(theme_name: str) -> bool:
    """Switch the active HUD palette to a named theme preset ('neuron', 'holo-amber', 'arc-cyan')."""
    global _ACTIVE_THEME
    t = get_theme(theme_name)
    _ACTIVE_THEME = t
    for key in _HUE_LINKED:
        if key in t:
            setattr(C, key, t[key])
    return True


def apply_ui_accent(accent_hex: str) -> bool:
    """Shift hue-linked palette tokens toward `accent_hex` while preserving semantics."""
    global _ACTIVE_THEME
    shifted = shift_theme_accent(get_theme("neuron"), accent_hex)
    if not shifted:
        return False
    _ACTIVE_THEME = shifted
    for key in _HUE_LINKED:
        if key in shifted:
            setattr(C, key, shifted[key])
    return True


def current_palette() -> dict[str, str]:
    """Return a copy of the active hue-linked color palette."""
    return {k: getattr(C, k) for k in _HUE_LINKED}


def retheme_all_widgets(old: dict[str, str], new: dict[str, str]) -> None:
    """Apply live theme updates across all Qt widgets and custom Neuron panels."""
    mapping = {
        old[k].lower(): new[k].lower()
        for k in old
        if old[k].lower() != new.get(k, old[k]).lower()
    }
    app = QApplication.instance()
    if app is None:
        return
    for w in app.allWidgets():
        try:
            if hasattr(w, "apply_theme"):
                w.apply_theme(_ACTIVE_THEME)
            elif hasattr(w, "set_theme"):
                w.set_theme(_ACTIVE_THEME)
            elif mapping:
                ss = w.styleSheet()
                if ss:
                    s2 = ss
                    for o, n in mapping.items():
                        if o in s2:
                            s2 = s2.replace(o, n)
                    if s2 != ss:
                        w.setStyleSheet(s2)
            w.update()
        except Exception:
            pass


_metrics = SystemMetricsCollector()

# Backward-compatible export expected by any external UI consumers
HudCanvas = NeuronReactorWidget


def _render_fallback_icon() -> QIcon:
    """Paint an in-memory Neuron/Arc-Reactor QIcon when no .ico is loaded."""
    sz = 64
    pm = QPixmap(sz, sz)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    cx = cy = sz / 2.0

    grad = QRadialGradient(QPointF(cx, cy), sz * 0.48)
    grad.setColorAt(0.0, qcol(C.PRI, 220))
    grad.setColorAt(0.45, qcol(C.PANEL2, 245))
    grad.setColorAt(1.0, qcol(C.BG, 255))
    p.setPen(QPen(qcol(C.PRI), 2.5))
    p.setBrush(QBrush(grad))
    p.drawEllipse(QRectF(4, 4, sz - 8, sz - 8))

    p.setPen(QPen(qcol(C.PRI_DIM), 1.6))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(14, 14, sz - 28, sz - 28))

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(qcol(C.WHITE)))
    p.drawEllipse(QPointF(cx, cy), 5.5, 5.5)
    p.end()
    return QIcon(pm)


def _load_app_icon() -> QIcon:
    """Load icon from config/*.ico (preferring VISION.ico), with QPainter fallback."""
    candidates: list[Path] = [
        CONFIG_DIR / "VISION.ico",
        CONFIG_DIR / "vision.ico",
    ]
    if CONFIG_DIR.is_dir():
        for p in sorted(CONFIG_DIR.glob("*.ico")):
            if p not in candidates:
                candidates.append(p)
    for path in candidates:
        if path.is_file():
            ico = QIcon(str(path))
            if not ico.isNull():
                return ico
    return _render_fallback_icon()


class LogWidget(QTextEdit):
    """Thread-safe COMMUNICATIONS log preserving speaker tags and smooth auto-scroll."""

    _sig = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFont(ui_font(9))
        self.apply_theme(_ACTIVE_THEME)
        self._queue: list[str] = []
        self._typing = False
        self._text = ""
        self._pos = 0
        self._tag = "sys"
        self._ai_name_lc = "vision"
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._sig.connect(self._enqueue)

    def apply_theme(self, theme: dict[str, str]) -> None:
        self.setStyleSheet(
            f"""
            QTextEdit {{
                background: {theme['BG']};
                color: {theme['TEXT']};
                border: 1px solid {theme['BORDER']};
                border-radius: 6px;
                padding: 8px;
                selection-background-color: {theme['PRI_GHO']};
            }}
            {build_scrollbar_stylesheet(theme, width=6)}
            """
        )

    def append_log(self, text: str) -> None:
        self._sig.emit(text)

    def _enqueue(self, text: str) -> None:
        self._queue.append(text)
        if not self._typing:
            self._next()

    def _classify(self, text: str) -> tuple[str, str]:
        tl = text.lower().strip()
        ai_pfx = f"{self._ai_name_lc}:"
        if tl.startswith("you:"):
            return "you", f"USER: {text[4:].strip()}"
        if tl.startswith("user:"):
            return "you", text
        if tl.startswith("[web]:"):
            return "you", f"USER [WEB]: {text[6:].strip()}"
        if tl.startswith(ai_pfx) or tl.startswith("vision:"):
            return "ai", text
        if tl.startswith("file:"):
            return "file", text
        if tl.startswith("err:") or "err:" in tl or "failed" in tl:
            return "err", text
        if tl.startswith("net:"):
            return "net", text
        if tl.startswith("sys:"):
            return "sys", text
        return "act", text

    def _color_for_tag(self, tag: str) -> QColor:
        return {
            "you":  qcol(C.WHITE),
            "ai":   qcol(C.PRI),
            "err":  qcol(C.RED),
            "file": qcol(C.GREEN),
            "net":  qcol(C.TEXT_MED),
            "sys":  qcol(C.TEXT_DIM),
            "act":  qcol(C.TEXT_MED),
        }.get(tag, qcol(C.TEXT))

    def _apply_block_spacing(self, cur, is_sys: bool = False) -> None:
        bf = cur.blockFormat()
        bf.setBottomMargin(4.0 if is_sys else 8.0)
        cur.setBlockFormat(bf)

    def _next(self) -> None:
        if not self._queue:
            self._typing = False
            return
        self._typing = True
        raw = self._queue.pop(0)
        self._tag, self._text = self._classify(raw)
        self._pos = 0

        # Long messages insert immediately so backlog never delays live logs.
        if len(self._text) > 160:
            cur = self.textCursor()
            cur.movePosition(cur.MoveOperation.End)
            self._apply_block_spacing(cur, is_sys=(self._tag == "sys"))
            fmt = cur.charFormat()
            fmt.setForeground(QBrush(self._color_for_tag(self._tag)))
            fmt.setFontWeight(QFont.Weight.DemiBold if self._tag == "ai" else QFont.Weight.Normal)
            cur.insertText(self._text + "\n", fmt)
            self.setTextCursor(cur)
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
            QTimer.singleShot(12, self._next)
            return

        cur = self.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        self._apply_block_spacing(cur, is_sys=(self._tag == "sys"))
        self.setTextCursor(cur)
        self._tmr.start(6)

    def _step(self) -> None:
        if self._pos < len(self._text):
            chunk = self._text[self._pos : self._pos + 3]
            cur = self.textCursor()
            fmt = cur.charFormat()
            fmt.setForeground(QBrush(self._color_for_tag(self._tag)))
            fmt.setFontWeight(QFont.Weight.DemiBold if self._tag == "ai" else QFont.Weight.Normal)
            cur.movePosition(cur.MoveOperation.End)
            cur.insertText(chunk, fmt)
            self.setTextCursor(cur)
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
            self._pos += len(chunk)
        else:
            self._tmr.stop()
            cur = self.textCursor()
            cur.movePosition(cur.MoveOperation.End)
            cur.insertText("\n")
            self.setTextCursor(cur)
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
            QTimer.singleShot(16, self._next)


_FILE_ICONS = {
    "image":   ("🖼", "#22d3ee"),
    "video":   ("🎬", "#f59e0b"),
    "audio":   ("🎵", "#a855f7"),
    "pdf":     ("📄", "#ef4444"),
    "word":    ("📝", "#38bdf8"),
    "excel":   ("📊", "#10b981"),
    "code":    ("💻", "#fbbf24"),
    "archive": ("📦", "#fb923c"),
    "pptx":    ("📊", "#f97316"),
    "text":    ("📃", "#94a3b8"),
    "data":    ("🔧", "#38bdf8"),
    "folder":  ("📁", "#fbbf24"),
    "unknown": ("📎", "#64748b"),
}
_EXT_TO_CAT = {
    **dict.fromkeys(["jpg", "jpeg", "png", "gif", "webp", "bmp", "tiff", "svg", "ico"], "image"),
    **dict.fromkeys(["mp4", "avi", "mov", "mkv", "wmv", "flv", "webm", "m4v"], "video"),
    **dict.fromkeys(["mp3", "wav", "ogg", "m4a", "aac", "flac", "wma", "opus"], "audio"),
    **dict.fromkeys(["pdf"], "pdf"),
    **dict.fromkeys(["doc", "docx"], "word"),
    **dict.fromkeys(["xls", "xlsx", "ods"], "excel"),
    **dict.fromkeys(["ppt", "pptx"], "pptx"),
    **dict.fromkeys([
        "py", "js", "ts", "jsx", "tsx", "html", "css", "java", "c", "cpp",
        "cs", "go", "rs", "rb", "php", "swift", "kt", "sh", "sql", "lua",
    ], "code"),
    **dict.fromkeys(["zip", "rar", "tar", "gz", "7z", "bz2", "xz"], "archive"),
    **dict.fromkeys(["txt", "md", "rst", "log"], "text"),
    **dict.fromkeys(["csv", "tsv", "json", "xml"], "data"),
}


def _file_category(path: Path) -> str:
    if path.is_dir():
        return "folder"
    return _EXT_TO_CAT.get(path.suffix.lower().lstrip("."), "unknown")


def _fmt_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024**2:
        return f"{size / 1024:.1f} KB"
    if size < 1024**3:
        return f"{size / 1024**2:.1f} MB"
    return f"{size / 1024**3:.1f} GB"


class FileDropZone(QWidget):
    """Drag-and-drop / click-to-browse zone for files and folders."""

    file_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(78)
        self._current_file: str | None = None
        self._hovering = False
        self._drag_over = False
        self._dash_offset = 0.0
        self._anim_tmr = QTimer(self)
        self._anim_tmr.timeout.connect(self._animate)
        self._anim_tmr.start(45)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._canvas = _DropCanvas(self)
        layout.addWidget(self._canvas)

    def _animate(self) -> None:
        self._dash_offset = (self._dash_offset + 0.7) % 20
        self._canvas.update()

    def dragEnterEvent(self, e: QDragEnterEvent) -> None:
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._drag_over = True
            self._canvas.update()

    def dragLeaveEvent(self, e) -> None:
        self._drag_over = False
        self._canvas.update()

    def dropEvent(self, e: QDropEvent) -> None:
        self._drag_over = False
        urls = e.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if path and Path(path).exists():
                self._set_file(path)
        self._canvas.update()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._browse()

    def enterEvent(self, e) -> None:
        self._hovering = True
        self._canvas.update()

    def leaveEvent(self, e) -> None:
        self._hovering = False
        self._canvas.update()

    def current_file(self) -> str | None:
        return self._current_file

    def clear_file(self) -> None:
        self._current_file = None
        self._canvas.update()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select a file for VISION",
            str(Path.home()),
            "All Files (*.*);;"
            "Images (*.jpg *.jpeg *.png *.gif *.webp *.bmp *.svg);;"
            "Documents (*.pdf *.docx *.txt *.md *.pptx);;"
            "Data (*.csv *.xlsx *.json *.xml);;"
            "Code (*.py *.js *.ts *.html *.css *.java *.cpp *.go);;"
            "Audio (*.mp3 *.wav *.ogg *.m4a *.aac *.flac);;"
            "Video (*.mp4 *.avi *.mov *.mkv *.wmv *.webm);;"
            "Archives (*.zip *.rar *.tar *.gz *.7z)",
        )
        if path:
            self._set_file(path)

    def _set_file(self, path: str) -> None:
        self._current_file = path
        self._canvas.update()
        self.file_selected.emit(path)


class _DropCanvas(QWidget):
    def __init__(self, zone: FileDropZone):
        super().__init__(zone)
        self._z = zone

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        z = self._z
        w, h = self.width(), self.height()
        pad = 3
        rect = QRectF(pad, pad, w - pad * 2, h - pad * 2)

        bg_hex = C.PRI_GHO if z._drag_over else (C.PANEL2 if z._hovering else C.BG)
        p.setBrush(QBrush(qcol(bg_hex, 210)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 6, 6)

        if z._current_file:
            border_col = qcol(C.GREEN, 210)
        elif z._drag_over:
            border_col = qcol(C.PRI, 240)
        elif z._hovering:
            border_col = qcol(C.BORDER_B, 220)
        else:
            border_col = qcol(C.BORDER_A, 180)

        pen = QPen(border_col, 1.3, Qt.PenStyle.DashLine)
        pen.setDashOffset(z._dash_offset)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 6, 6)

        if z._current_file:
            self._paint_file(p, w, h)
        elif z._drag_over:
            self._paint_drag_over(p, w, h)
        else:
            self._paint_idle(p, w, h, z._hovering)

    def _paint_idle(self, p: QPainter, w: int, h: int, hover: bool) -> None:
        cx, cy = w / 2.0, h / 2.0
        col = qcol(C.PRI if hover else C.PRI_DIM)
        p.setPen(QPen(col, 1.8))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(cx, cy - 16), QPointF(cx, cy - 2))
        p.drawLine(QPointF(cx - 6, cy - 10), QPointF(cx, cy - 16))
        p.drawLine(QPointF(cx + 6, cy - 10), QPointF(cx, cy - 16))
        p.drawLine(QPointF(cx - 12, cy - 1), QPointF(cx + 12, cy - 1))

        p.setFont(ui_font(8, bold=True))
        p.setPen(QPen(qcol(C.TEXT if hover else C.TEXT_MED), 1))
        p.drawText(
            QRectF(8, cy + 4, w - 16, 16),
            Qt.AlignmentFlag.AlignCenter,
            "Drop file / folder · Click to browse",
        )
        p.setFont(mono_font(7))
        p.setPen(QPen(qcol(C.TEXT_DIM), 1))
        p.drawText(
            QRectF(8, cy + 20, w - 16, 14),
            Qt.AlignmentFlag.AlignCenter,
            "Images · Video · Audio · PDF · Code · Data",
        )

    def _paint_drag_over(self, p: QPainter, w: int, h: int) -> None:
        cy = h / 2.0
        p.setFont(mono_font(16, bold=True))
        p.setPen(QPen(qcol(C.PRI), 1))
        p.drawText(QRectF(0, cy - 22, w, 26), Qt.AlignmentFlag.AlignCenter, "⬇")
        p.setFont(ui_font(8, bold=True))
        p.drawText(QRectF(0, cy + 6, w, 16), Qt.AlignmentFlag.AlignCenter, "Release to load")

    def _paint_file(self, p: QPainter, w: int, h: int) -> None:
        path = Path(self._z._current_file)
        cat = _file_category(path)
        icon, icon_col = _FILE_ICONS.get(cat, _FILE_ICONS["unknown"])
        if path.is_dir():
            ext_str = "FOLDER"
            try:
                count = sum(1 for _ in path.iterdir())
                size_str = f"{count} items"
            except Exception:
                size_str = "Directory"
        else:
            ext_str = path.suffix.upper().lstrip(".") or "FILE"
            try:
                size_str = _fmt_size(path.stat().st_size)
            except Exception:
                size_str = "--"

        block_x, block_w = 8, 48
        p.setFont(QFont("Segoe UI Emoji", 18) if _OS == "Windows" else QFont("Arial", 18))
        p.setPen(QPen(qcol(icon_col), 1))
        p.drawText(QRectF(block_x, 0, block_w, h), Qt.AlignmentFlag.AlignCenter, icon)

        tx = block_x + block_w + 4
        tw = w - tx - 34

        p.setFont(mono_font(8, bold=True))
        p.setPen(QPen(qcol(C.WHITE), 1))
        name = path.name if len(path.name) <= 32 else path.name[:29] + "…"
        p.drawText(
            QRectF(tx, h * 0.16, tw, 16),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            name,
        )

        p.setFont(mono_font(7))
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(
            QRectF(tx, h * 0.16 + 17, tw, 14),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"{ext_str}  ·  {size_str}",
        )

        p.setFont(mono_font(6))
        p.setPen(QPen(qcol(C.TEXT_DIM), 1))
        par = str(path.parent)
        if len(par) > 40:
            par = "…" + par[-39:]
        p.drawText(
            QRectF(tx, h * 0.16 + 32, tw, 12),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            par,
        )

        p.setFont(mono_font(9, bold=True))
        p.setPen(QPen(qcol(C.RED, 200), 1))
        p.drawText(QRectF(w - 30, 0, 24, h), Qt.AlignmentFlag.AlignCenter, "✕")

    def mousePressEvent(self, e) -> None:
        z = self._z
        if z._current_file and e.pos().x() > self.width() - 32:
            z.clear_file()
        else:
            z.mousePressEvent(e)


class _CameraPreview(QWidget):
    """Floating overlay that briefly shows what the camera captured."""

    _W, _H = 244, 188

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.apply_theme(_ACTIVE_THEME)
        self.setFixedWidth(self._W)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 5, 6, 6)
        lay.setSpacing(4)

        hdr = QHBoxLayout()
        self._title = QLabel("◈  VISUAL INPUT")
        self._title.setFont(mono_font(7, bold=True))
        self._title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(self._title)
        hdr.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(16, 16)
        close_btn.setFont(mono_font(8))
        close_btn.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.hide)
        hdr.addWidget(close_btn)
        lay.addLayout(hdr)

        self._img_lbl = QLabel()
        self._img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._img_lbl.setStyleSheet("background: transparent;")
        lay.addWidget(self._img_lbl)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def apply_theme(self, theme: dict[str, str]) -> None:
        self.setStyleSheet(
            f"""
            _CameraPreview {{
                background: rgba(5, 10, 18, 244);
                border: 1px solid {theme['PRI']};
                border-radius: 8px;
            }}
            """
        )

    def show_frame(self, img_bytes: bytes) -> None:
        px = QPixmap()
        px.loadFromData(img_bytes)
        if not px.isNull():
            max_w = self._W - 12
            scaled = px.scaled(
                max_w,
                160,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._img_lbl.setPixmap(scaled)
            self._img_lbl.setFixedSize(scaled.width(), scaled.height())
            self.adjustSize()
        self.show()
        self.raise_()
        self._timer.start(6_000)


class SetupOverlay(QWidget):
    """First-time-only Name, Gemini API key, and OS setup overlay."""

    done = pyqtSignal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(build_dialog_stylesheet(_ACTIVE_THEME, "SetupOverlay"))

        detected = {"darwin": "mac", "windows": "windows"}.get(_OS.lower(), "linux")
        self._sel_os = detected

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 20, 30, 20)
        layout.setSpacing(7)

        def _lbl(txt, font_size=9, bold=False, color=C.PRI, align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(ui_font(font_size, bold=bold))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            return w

        layout.addWidget(_lbl("◈  FIRST-TIME SETUP", 13, True))
        layout.addWidget(_lbl("Shown once only — saved locally and never committed to Git.", 8, color=C.TEXT_MED))
        layout.addSpacing(4)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER};")
        layout.addWidget(sep)

        layout.addWidget(_lbl("YOUR NAME (OWNER / USER NAME)", 8, True, C.TEXT_DIM, Qt.AlignmentFlag.AlignLeft))
        self._owner_input = QLineEdit()
        self._owner_input.setPlaceholderText("e.g. Alex (can be changed anytime in Settings)")
        self._owner_input.setFont(mono_font(10))
        self._owner_input.setFixedHeight(32)
        self._owner_input.setStyleSheet(build_input_stylesheet(_ACTIVE_THEME))
        layout.addWidget(self._owner_input)

        layout.addSpacing(2)
        layout.addWidget(_lbl("GOOGLE AI STUDIO GEMINI API KEY", 8, True, C.TEXT_DIM, Qt.AlignmentFlag.AlignLeft))
        self._key_input = QLineEdit()
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setPlaceholderText("AIza…")
        self._key_input.setFont(mono_font(10))
        self._key_input.setFixedHeight(32)
        self._key_input.setStyleSheet(build_input_stylesheet(_ACTIVE_THEME))
        layout.addWidget(self._key_input)

        link_lbl = QLabel(
            'Get a free key: <a style="color:#22d3ee;" href="https://aistudio.google.com/apikey">'
            "https://aistudio.google.com/apikey</a>"
        )
        link_lbl.setOpenExternalLinks(True)
        link_lbl.setFont(mono_font(7))
        link_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        layout.addWidget(link_lbl)
        layout.addSpacing(4)

        sep2 = QFrame()
        sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet(f"color: {C.BORDER};")
        layout.addWidget(sep2)
        layout.addSpacing(4)

        layout.addWidget(_lbl("OPERATING SYSTEM", 8, True, C.TEXT_DIM, Qt.AlignmentFlag.AlignLeft))
        det_name = {"windows": "Windows", "mac": "macOS", "linux": "Linux"}[detected]
        layout.addWidget(_lbl(f"Auto-detected: {det_name}", 8, False, C.ACC2, Qt.AlignmentFlag.AlignLeft))

        os_row = QHBoxLayout()
        os_row.setSpacing(6)
        self._os_btns: dict[str, QPushButton] = {}
        for key, label in [("windows", "⊞  Windows"), ("mac", "⌘  macOS"), ("linux", "🐧  Linux")]:
            btn = QPushButton(label)
            btn.setFont(ui_font(9, bold=True))
            btn.setFixedHeight(32)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self._sel(k))
            os_row.addWidget(btn)
            self._os_btns[key] = btn
        layout.addLayout(os_row)
        self._sel(detected)
        layout.addSpacing(12)

        init_btn = QPushButton("▸  INITIALISE SYSTEMS")
        init_btn.setFont(ui_font(10, bold=True))
        init_btn.setFixedHeight(36)
        init_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        init_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "primary"))
        init_btn.clicked.connect(self._submit)
        layout.addWidget(init_btn)

    def _sel(self, key: str) -> None:
        self._sel_os = key
        pal = {
            "windows": (C.PRI, "#051a24"),
            "mac":     (C.ACC2, "#1f1503"),
            "linux":   (C.GREEN, "#041c13"),
        }
        for k, btn in self._os_btns.items():
            if k == key:
                fg, bg = pal[k]
                btn.setStyleSheet(
                    f"QPushButton {{ background: {fg}; color: {bg}; border: none; border-radius: 5px; font-weight: bold; }}"
                )
            else:
                btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost"))

    def _submit(self) -> None:
        key = self._key_input.text().strip()
        owner = self._owner_input.text().strip() or "User"
        if not key:
            self._key_input.setStyleSheet(
                build_input_stylesheet(_ACTIVE_THEME)
                + f" QLineEdit {{ border: 1px solid {C.RED}; }}"
            )
            return
        self.done.emit(key, self._sel_os, owner)


class HueWheel(QWidget):
    """Circular hue picker for live accent customization."""

    hue_picked = pyqtSignal(str)
    hue_committed = pyqtSignal(str)
    _RING = 16

    def __init__(self, initial_hex: str = DEFAULT_UI_COLOR, parent=None):
        super().__init__(parent)
        self.setFixedSize(148, 148)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hue = 0.52
        self._drag = False
        self.set_color(initial_hex)

    def color(self) -> str:
        return QColor.fromHsvF(self._hue, 1.0, 1.0).name()

    def set_color(self, hex_str: str) -> None:
        c = QColor((hex_str or "").strip())
        if c.isValid() and c.hsvHueF() >= 0:
            self._hue = c.hsvHueF()
            self.update()

    def _ring_rect(self) -> QRectF:
        m = self._RING / 2.0 + 3
        return QRectF(self.rect()).adjusted(m, m, -m, -m)

    def _hue_from_pos(self, pos: QPointF) -> float:
        c = QRectF(self.rect()).center()
        dx = pos.x() - c.x()
        dy = c.y() - pos.y()
        ang = math.atan2(dy, dx)
        return (ang / (2.0 * math.pi)) % 1.0

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self._ring_rect()
        center = rect.center()

        grad = QConicalGradient(center, 0)
        for i in range(0, 361, 20):
            grad.setColorAt(i / 360.0, QColor.fromHsvF((i % 360) / 360.0, 1.0, 1.0))
        p.setPen(QPen(QBrush(grad), self._RING))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

        preview = QColor.fromHsvF(self._hue, 1.0, 1.0)
        inner = rect.adjusted(30, 30, -30, -30)
        p.setPen(QPen(qcol(C.BORDER_B), 1))
        p.setBrush(QBrush(preview))
        p.drawEllipse(inner)

        r = rect.width() / 2.0
        ang = self._hue * 2.0 * math.pi
        hx = center.x() + r * math.cos(ang)
        hy = center.y() - r * math.sin(ang)
        p.setPen(QPen(QColor(C.BG), 2))
        p.setBrush(QBrush(QColor("#ffffff")))
        p.drawEllipse(QPointF(hx, hy), 7.5, 7.5)

    def mousePressEvent(self, e) -> None:
        self._drag = True
        self._hue = self._hue_from_pos(e.position())
        self.update()
        self.hue_picked.emit(self.color())

    def mouseMoveEvent(self, e) -> None:
        if self._drag:
            self._hue = self._hue_from_pos(e.position())
            self.update()
            self.hue_picked.emit(self.color())

    def mouseReleaseEvent(self, e) -> None:
        if self._drag:
            self._drag = False
            self.hue_committed.emit(self.color())


class CustomizeOverlay(QWidget):
    """Floating overlay — customize assistant name, owner name, and UI accent colour."""

    saved = pyqtSignal(str, str, str)
    _OW, _OH = 410, 510

    def __init__(
        self,
        assistant_name: str = "VISION",
        user_name: str = "",
        ui_color: str = DEFAULT_UI_COLOR,
        parent=None,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(build_dialog_stylesheet(_ACTIVE_THEME, "CustomizeOverlay"))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        lay.setSpacing(8)

        def _lbl(txt, fs=9, bold=False, color=C.PRI, align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(ui_font(fs, bold=bold))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            return w

        _fs = build_input_stylesheet(_ACTIVE_THEME)

        lay.addWidget(_lbl("⚙  CUSTOMISE ASSISTANT", 12, True))
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        lay.addWidget(_lbl("ASSISTANT NAME", 8, True, C.TEXT_DIM, Qt.AlignmentFlag.AlignLeft))
        self._name_input = QLineEdit(assistant_name)
        self._name_input.setFont(mono_font(10))
        self._name_input.setFixedHeight(32)
        self._name_input.setStyleSheet(_fs)
        lay.addWidget(self._name_input)

        lay.addSpacing(4)
        lay.addWidget(_lbl("OWNER / USER NAME", 8, True, C.TEXT_DIM, Qt.AlignmentFlag.AlignLeft))
        self._user_input = QLineEdit(user_name)
        self._user_input.setPlaceholderText("e.g. Alex (leave blank for User)")
        self._user_input.setFont(mono_font(10))
        self._user_input.setFixedHeight(32)
        self._user_input.setStyleSheet(_fs)
        lay.addWidget(self._user_input)

        lay.addSpacing(4)
        clr_hdr = QHBoxLayout()
        clr_hdr.addWidget(_lbl("UI ACCENT COLOUR", 8, True, C.TEXT_DIM, Qt.AlignmentFlag.AlignLeft))
        clr_hdr.addStretch()

        holo_btn = QPushButton("HOLO")
        holo_btn.setFixedSize(50, 22)
        holo_btn.setFont(mono_font(7, bold=True))
        holo_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        holo_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost", radius=4, padding="0 6px"))
        holo_btn.clicked.connect(lambda: self._select_preset("holo-amber", HOLO_AMBER_THEME["PRI"]))
        clr_hdr.addWidget(holo_btn)

        arc_btn = QPushButton("CYAN")
        arc_btn.setFixedSize(50, 22)
        arc_btn.setFont(mono_font(7, bold=True))
        arc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        arc_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost", radius=4, padding="0 6px"))
        arc_btn.clicked.connect(lambda: self._select_preset("arc-cyan", ARC_CYAN_THEME["PRI"]))
        clr_hdr.addWidget(arc_btn)

        df_btn = QPushButton("NEURON")
        df_btn.setFixedSize(62, 22)
        df_btn.setFont(mono_font(7, bold=True))
        df_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        df_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "primary", radius=4, padding="0 6px"))
        df_btn.clicked.connect(lambda: self._select_preset("neuron", DEFAULT_UI_COLOR))
        clr_hdr.addWidget(df_btn)
        lay.addLayout(clr_hdr)

        self._selected_theme = ""
        self._initial_color = (ui_color or DEFAULT_UI_COLOR).strip().lower()
        self._sel_color = self._initial_color
        self.on_preview = None

        self._wheel = HueWheel(self._sel_color)
        wheel_row = QHBoxLayout()
        wheel_row.addStretch()
        wheel_row.addWidget(self._wheel)
        wheel_row.addStretch()
        lay.addLayout(wheel_row)
        self._wheel.hue_picked.connect(self._on_wheel_pick)
        self._wheel.hue_committed.connect(self._on_wheel_commit)

        self._hex_input = QLineEdit(self._sel_color)
        self._hex_input.setPlaceholderText("#22d3ee  (custom hex colour)")
        self._hex_input.setFont(mono_font(10))
        self._hex_input.setFixedHeight(30)
        self._hex_input.setStyleSheet(_fs)
        self._hex_input.textEdited.connect(self._on_hex_edited)
        lay.addWidget(self._hex_input)

        lay.addSpacing(6)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        save_btn = QPushButton("▸  APPLY CHANGES")
        save_btn.setFixedHeight(34)
        save_btn.setFont(ui_font(9, bold=True))
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "primary"))
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)

        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFixedHeight(34)
        cancel_btn.setFont(ui_font(9))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost"))
        cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(cancel_btn)
        lay.addLayout(btn_row)

    def _select_preset(self, theme_name: str, pri_hex: str) -> None:
        self._selected_theme = theme_name
        self._set_color(pri_hex, update_wheel=True, preview=False)
        w = self.window()
        if hasattr(w, "set_theme"):
            w.set_theme(theme_name, persist=False)

    def _set_color(self, hx: str, update_wheel: bool = True, preview: bool = True) -> None:
        self._sel_color = hx.strip().lower()
        self._hex_input.blockSignals(True)
        self._hex_input.setText(self._sel_color)
        self._hex_input.blockSignals(False)
        if update_wheel:
            self._wheel.set_color(self._sel_color)
        if preview and self.on_preview:
            self.on_preview(self._sel_color)

    def _on_wheel_pick(self, hx: str) -> None:
        self._sel_color = hx
        self._hex_input.blockSignals(True)
        self._hex_input.setText(hx)
        self._hex_input.blockSignals(False)

    def _on_wheel_commit(self, hx: str) -> None:
        self._set_color(hx, update_wheel=False)

    def _on_hex_edited(self, text: str) -> None:
        t = text.strip().lower()
        if t.startswith("#") and len(t) == 7:
            try:
                int(t[1:], 16)
            except ValueError:
                return
            self._set_color(t, update_wheel=True, preview=True)

    def _cancel(self) -> None:
        if self.on_preview and self._sel_color != self._initial_color:
            self.on_preview(self._initial_color)
        self.hide()

    def _save(self) -> None:
        name = self._name_input.text().strip() or "VISION"
        user = self._user_input.text().strip()
        self.saved.emit(name, user, self._sel_color or DEFAULT_UI_COLOR)
        self.hide()


class PluginManagerOverlay(QWidget):
    """Floating overlay — lists discovered plugins with per-plugin ON/OFF toggles."""

    _OW = 430

    def __init__(self, plugins: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(build_dialog_stylesheet(_ACTIVE_THEME, "PluginManagerOverlay"))
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = QLabel("🧩  PLUGIN MANAGER")
        hdr.setFont(ui_font(12, bold=True))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        if not plugins:
            empty = QLabel("No plugins found in /plugins.")
            empty.setFont(mono_font(8))
            empty.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(empty)

        for p in plugins:
            lay.addLayout(self._build_row(p))

        lay.addSpacing(4)
        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(30)
        close_btn.setFont(ui_font(9, bold=True))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost"))
        close_btn.clicked.connect(self.hide)
        lay.addWidget(close_btn)
        self.adjustSize()

    def _build_row(self, p: dict) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)

        label_text = p["name"] if p["valid"] else f"{p['name']}  (⚠ {p['file']})"
        lbl = QLabel(label_text)
        lbl.setFont(mono_font(8))
        lbl.setStyleSheet(f"color: {C.TEXT if p['valid'] else C.TEXT_DIM}; background: transparent;")
        lbl.setToolTip(p["description"] if p["valid"] else p["error"])
        lbl.setWordWrap(False)
        row.addWidget(lbl, stretch=1)

        btn = QPushButton()
        btn.setFixedSize(74, 24)
        btn.setFont(mono_font(7, bold=True))
        if not p["valid"]:
            btn.setText("BROKEN")
            btn.setEnabled(False)
            btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost"))
        else:
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._style_toggle(btn, p["enabled"])
            btn.clicked.connect(lambda _, name=p["name"], b=btn: self._toggle(name, b))
        row.addWidget(btn)
        return row

    def _style_toggle(self, btn: QPushButton, enabled: bool) -> None:
        if enabled:
            btn.setText("ON")
            btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "success", radius=4))
        else:
            btn.setText("OFF")
            btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost", radius=4))

    def _toggle(self, name: str, btn: QPushButton) -> None:
        from memory.config_manager import get_plugin_enabled, save_plugin_enabled

        new_val = not get_plugin_enabled(name)
        save_plugin_enabled(name, new_val)
        self._style_toggle(btn, new_val)


class ClipboardPanel(QWidget):
    """Floating panel shown when text is copied — offers quick VISION actions."""

    action_requested = pyqtSignal(str)
    _W, _H = 340, 114

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.apply_theme(_ACTIVE_THEME)
        self.setFixedWidth(self._W)
        self._clip_text = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(5)

        hdr = QHBoxLayout()
        hdr.setSpacing(4)
        icon_lbl = QLabel("◈  CLIPBOARD DETECTED")
        icon_lbl.setFont(mono_font(7, bold=True))
        icon_lbl.setStyleSheet(f"color: {C.ACC2}; background: transparent;")
        hdr.addWidget(icon_lbl)
        hdr.addStretch()

        x_btn = QPushButton("✕")
        x_btn.setFixedSize(16, 16)
        x_btn.setFont(mono_font(8))
        x_btn.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        x_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        x_btn.clicked.connect(self.hide)
        hdr.addWidget(x_btn)
        lay.addLayout(hdr)

        self._preview = QLabel()
        self._preview.setFont(mono_font(8))
        self._preview.setStyleSheet(
            f"color: {C.TEXT}; background: {C.PANEL2}; border: 1px solid {C.BORDER}; border-radius: 4px; padding: 4px 6px;"
        )
        self._preview.setWordWrap(False)
        self._preview.setFixedHeight(28)
        lay.addWidget(self._preview)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        bs = build_button_stylesheet(_ACTIVE_THEME, "utility", radius=4, padding="0 4px")
        for label, cmd_fmt in [
            ("TRANSLATE", "Translate this text to English: {text}"),
            ("SUMMARISE", "Summarise this: {text}"),
            ("EXPLAIN", "Explain this: {text}"),
            ("FIX", "Fix grammar and spelling: {text}"),
        ]:
            b = QPushButton(label)
            b.setFixedHeight(24)
            b.setFont(mono_font(7, bold=True))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(bs)
            b.clicked.connect(lambda _, c=cmd_fmt: self._trigger(c))
            btn_row.addWidget(b)
        lay.addLayout(btn_row)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.hide)
        self.hide()

    def apply_theme(self, theme: dict[str, str]) -> None:
        self.setStyleSheet(build_dialog_stylesheet(theme, "ClipboardPanel", radius=8))

    def _trigger(self, cmd_fmt: str) -> None:
        if self._clip_text:
            self.action_requested.emit(cmd_fmt.format(text=self._clip_text[:800]))
        self.hide()

    def show_clipboard(self, text: str) -> None:
        self._clip_text = text
        preview = text[:58].replace("\n", " ")
        if len(text) > 58:
            preview += "…"
        self._preview.setText(f'"{preview}"')
        self.show()
        self.raise_()
        self._dismiss_timer.start(8000)


class ClipboardHistoryOverlay(QWidget):
    """Floating 'All Paste' picker displaying recent clipboard history entries."""

    copy_requested = pyqtSignal(str)
    paste_to_cmd_requested = pyqtSignal(str)
    clear_requested = pyqtSignal()
    _OW, _OH = 440, 360

    def __init__(self, entries: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.apply_theme(_ACTIVE_THEME)
        self.setFixedSize(self._OW, self._OH)
        self._entries = list(entries)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        hdr = QHBoxLayout()
        title = QLabel("📋  CLIPBOARD HISTORY  (ALL PASTE)")
        title.setFont(ui_font(10, bold=True))
        title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(title)
        hdr.addStretch()
        count_lbl = QLabel(f"{len(self._entries)}")
        count_lbl.setFont(mono_font(8, bold=True))
        count_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        hdr.addWidget(count_lbl)
        lay.addLayout(hdr)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER};")
        lay.addWidget(sep)

        self._list = QListWidget()
        self._list.setFont(mono_font(8))
        self._list.setStyleSheet(
            f"""
            QListWidget {{
                background: {C.BG};
                color: {C.TEXT};
                border: 1px solid {C.BORDER};
                border-radius: 5px;
                padding: 4px;
            }}
            QListWidget::item {{
                padding: 6px;
                border-radius: 4px;
            }}
            QListWidget::item:selected {{
                background: {C.PRI_GHO};
                color: {C.WHITE};
                border: 1px solid {C.PRI_DIM};
            }}
            {build_scrollbar_stylesheet(_ACTIVE_THEME, width=6)}
            """
        )
        self._populate(self._entries)
        self._list.itemDoubleClicked.connect(lambda _it: self._emit_copy())
        lay.addWidget(self._list, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        copy_btn = QPushButton("COPY")
        copy_btn.setFixedHeight(30)
        copy_btn.setFont(ui_font(8, bold=True))
        copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "primary", radius=4))
        copy_btn.clicked.connect(self._emit_copy)
        btn_row.addWidget(copy_btn)

        paste_btn = QPushButton("PASTE TO CMD")
        paste_btn.setFixedHeight(30)
        paste_btn.setFont(ui_font(8, bold=True))
        paste_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        paste_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "success", radius=4))
        paste_btn.clicked.connect(self._emit_paste_cmd)
        btn_row.addWidget(paste_btn)

        clear_btn = QPushButton("CLEAR")
        clear_btn.setFixedHeight(30)
        clear_btn.setFont(ui_font(8, bold=True))
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "danger", radius=4))
        clear_btn.clicked.connect(self._emit_clear)
        btn_row.addWidget(clear_btn)

        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(30)
        close_btn.setFont(ui_font(8))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost", radius=4))
        close_btn.clicked.connect(self.hide)
        btn_row.addWidget(close_btn)

        lay.addLayout(btn_row)

    def apply_theme(self, theme: dict[str, str]) -> None:
        self.setStyleSheet(build_dialog_stylesheet(theme, "ClipboardHistoryOverlay", radius=10))

    def _populate(self, entries: list[dict]) -> None:
        self._list.clear()
        self._entries = list(entries)
        if not self._entries:
            item = QListWidgetItem("(clipboard history is empty)")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._list.addItem(item)
            return
        for entry in self._entries:
            prefix = "🔒 " if entry.get("is_secret") else ""
            label = f"[{entry.get('ts', '--:--')}] {prefix}{entry.get('preview', '')}"
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, entry.get("text", ""))
            self._list.addItem(it)
        self._list.setCurrentRow(0)

    def _selected_text(self) -> str:
        it = self._list.currentItem()
        if it is None:
            return ""
        return str(it.data(Qt.ItemDataRole.UserRole) or "")

    def _emit_copy(self) -> None:
        txt = self._selected_text()
        if txt:
            self.copy_requested.emit(txt)
            self.hide()

    def _emit_paste_cmd(self) -> None:
        txt = self._selected_text()
        if txt:
            self.paste_to_cmd_requested.emit(txt)
            self.hide()

    def _emit_clear(self) -> None:
        self.clear_requested.emit()
        self._populate([])


class RemoteKeyOverlay(QWidget):
    """Floating overlay — QR code for instant phone pairing + manual key fallback."""

    closed = pyqtSignal()
    _OW, _OH = 410, 470

    def __init__(
        self,
        url: str,
        key: str,
        auto_login_url: str = "",
        manual_url: str = "",
        expiry_secs: int = 600,
        parent=None,
    ):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(build_dialog_stylesheet(_ACTIVE_THEME, "RemoteKeyOverlay", radius=12))
        self._expiry = time.time() + expiry_secs
        self._on_new_key = None
        self._auto_login_url = auto_login_url
        self._manual_url = manual_url or url

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16)
        lay.setSpacing(6)

        def _lbl(txt, fs=9, bold=False, color=C.PRI, align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(ui_font(fs, bold=bold))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            w.setWordWrap(True)
            return w

        lay.addWidget(_lbl("◈  REMOTE ACCESS", 12, True))
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 1px 0;")
        lay.addWidget(sep)

        self._qr_label = QLabel()
        self._qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_label.setFixedSize(176, 176)
        self._qr_label.setStyleSheet("background: white; border-radius: 10px; padding: 4px;")
        qr_row = QHBoxLayout()
        qr_row.addStretch()
        qr_row.addWidget(self._qr_label)
        qr_row.addStretch()
        lay.addLayout(qr_row)

        self._update_qr(auto_login_url)

        lay.addWidget(_lbl("Scan with phone camera to connect instantly", 8, False, C.TEXT_DIM))

        sep2 = QFrame()
        sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet(f"color: {C.BORDER}; margin: 1px 0;")
        lay.addWidget(sep2)

        lay.addWidget(_lbl("Or enter manually:", 7, False, C.TEXT_DIM, Qt.AlignmentFlag.AlignLeft))

        self._url_lbl = QLabel(self._manual_url)
        self._url_lbl.setFont(mono_font(8))
        self._url_lbl.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent;")
        self._url_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._url_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._url_lbl)

        self._key_lbl = QLabel(key)
        self._key_lbl.setFont(mono_font(26, bold=True))
        self._key_lbl.setStyleSheet(
            f"color: {C.ACC}; background: {C.PANEL2}; border: 1px solid {C.BORDER_B}; "
            f"border-radius: 8px; padding: 6px 4px; letter-spacing: 10px;"
        )
        self._key_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._key_lbl)

        self._timer_lbl = QLabel()
        self._timer_lbl.setFont(mono_font(8))
        self._timer_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        self._timer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._timer_lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        new_btn = QPushButton("NEW KEY")
        new_btn.setFixedHeight(32)
        new_btn.setFont(ui_font(8, bold=True))
        new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        new_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "primary"))
        new_btn.clicked.connect(self._refresh_key)
        btn_row.addWidget(new_btn)

        close_btn = QPushButton("DISMISS")
        close_btn.setFixedHeight(32)
        close_btn.setFont(ui_font(8, bold=True))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost"))
        close_btn.clicked.connect(self._do_close)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self._ctimer = QTimer(self)
        self._ctimer.timeout.connect(self._tick)
        self._ctimer.start(1000)
        self._tick()

    def set_new_key_callback(self, fn) -> None:
        self._on_new_key = fn

    def _update_qr(self, url: str) -> None:
        if not url:
            self._qr_label.setText("—")
            return
        try:
            from io import BytesIO
            import qrcode as _qrmod

            qr = _qrmod.QRCode(
                box_size=5,
                border=2,
                error_correction=_qrmod.constants.ERROR_CORRECT_M,
            )
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buf = BytesIO()
            img.save(buf, format="PNG")
            px = QPixmap()
            px.loadFromData(buf.getvalue())
            self._qr_label.setPixmap(
                px.scaled(
                    170,
                    170,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
        except ImportError:
            self._qr_label.setText("pip install\nqrcode[pil]")
            self._qr_label.setFont(mono_font(8))
            self._qr_label.setStyleSheet("color: #888; background: white; border-radius: 10px; padding: 4px;")
        except Exception:
            self._qr_label.setText(url[:28])
            self._qr_label.setFont(mono_font(7))
            self._qr_label.setStyleSheet(f"color: {C.PRI}; background: white; border-radius: 10px; padding: 4px;")

    def _tick(self) -> None:
        remaining = max(0, int(self._expiry - time.time()))
        m, s = divmod(remaining, 60)
        self._timer_lbl.setText(f"Key expires in  {m:02d}:{s:02d}")
        if remaining == 0:
            self._do_close()

    def mark_connected(self) -> None:
        self._ctimer.stop()
        self._key_lbl.setText("CONNECTED")
        self._key_lbl.setStyleSheet(
            f"color: {C.GREEN}; background: rgba(16, 185, 129, 0.10); "
            f"border: 2px solid {C.GREEN}; border-radius: 8px; padding: 6px 4px; letter-spacing: 4px;"
        )
        self._qr_label.setText("✓")
        self._qr_label.setFont(mono_font(54, bold=True))
        self._qr_label.setStyleSheet("color: #10b981; background: #041d15; border-radius: 10px;")
        self._timer_lbl.setText("Phone connected — VISION ready")
        self._timer_lbl.setStyleSheet(f"color: {C.GREEN}; background: transparent;")

    def _refresh_key(self) -> None:
        if self._on_new_key:
            result = self._on_new_key()
            if result:
                url = result[0]
                key = result[1]
                auto = result[2] if len(result) >= 3 else ""
                manual = result[3] if len(result) >= 4 else url
                self._manual_url = manual or url
                self._url_lbl.setText(self._manual_url)
                self._key_lbl.setText(key)
                self._auto_login_url = auto
                self._update_qr(auto or url)
                self._expiry = time.time() + 600
                self._key_lbl.setStyleSheet(
                    f"color: {C.ACC}; background: {C.PANEL2}; border: 1px solid {C.BORDER_B}; "
                    f"border-radius: 8px; padding: 6px 4px; letter-spacing: 10px;"
                )
                self._timer_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
                self._ctimer.start(1000)
                self._tick()

    def _do_close(self) -> None:
        self._ctimer.stop()
        self.hide()
        self.closed.emit()


def _is_text_input_widget(widget) -> bool:
    """Return True if focus is inside an editable text field where 'V' should type normally."""
    if widget is None:
        return False
    if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)):
        return True
    if isinstance(widget, QComboBox) and widget.isEditable():
        return True
    return False


class _PTTButton(QPushButton):
    """Hold-to-talk Push-to-Talk button emitting press/release signals cleanly."""

    ptt_pressed = pyqtSignal()
    ptt_released = pyqtSignal()

    def __init__(self, text: str = "V · PTT", parent=None):
        super().__init__(text, parent)
        self._active = False
        self._pressed_mouse = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("Hold [V] or press & hold for Push-to-Talk (interrupts active speech)")

    def set_ptt_active(self, active: bool, theme: dict[str, str] | None = None, tailing: bool = False) -> None:
        self._active = bool(active)
        t = theme or _ACTIVE_THEME
        if tailing:
            self.setText("… TAIL")
        elif self._active:
            self.setText("● PTT LIVE")
        else:
            self.setText("V · PTT")
        self.setStyleSheet(
            build_button_stylesheet(t, "ptt_active" if (self._active or tailing) else "ptt", radius=5, padding="0 6px")
        )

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


class MainWindow(QMainWindow):
    _log_sig = pyqtSignal(str)
    _state_sig = pyqtSignal(str)
    _mute_sig = pyqtSignal(bool)
    _ptt_sig = pyqtSignal(bool)               # thread-safe PTT start/stop signal
    _ptt_tail_sig = pyqtSignal(dict)          # thread-safe tail transition signal
    _ptt_complete_sig = pyqtSignal(object, str)  # (prior_muted, prior_state) after tail drain
    _wake_flash_sig = pyqtSignal()            # thread-safe [ WAKE ] badge pulse signal
    _content_sig = pyqtSignal(str, str)       # (title, text) — thread-safe content display
    _reconfig_sig = pyqtSignal()              # trigger setup overlay from any thread
    _camera_sig = pyqtSignal(bytes)           # show camera frame preview (small overlay)
    _cam_stream_sig = pyqtSignal(bool)        # True=start live stream, False=stop
    _cam_frame_sig = pyqtSignal(bytes)        # live camera frame -> HUD area
    _clipboard_sig = pyqtSignal(str)          # clipboard text changed (thread-safe)
    _phone_connected_sig = pyqtSignal()       # thread-safe remote connection indicator
    _island_mode_sig = pyqtSignal(str)        # thread-safe Dynamic Island mode switch
    _task_history_sig = pyqtSignal()          # thread-safe Task History refresh
    _work_modes_open_sig = pyqtSignal()       # thread-safe open Work Modes dialog

    def __init__(self, face_path: str):
        super().__init__()
        self._face_path = face_path

        _cfg = _read_full_config()
        self._assistant_name: str = (_cfg.get("assistant_name") or "VISION").strip()
        _display = self._assistant_name.upper()

        _ui_theme = (_cfg.get("ui_theme") or "neuron").strip().lower().replace("_", "-")
        _ui_color = (_cfg.get("ui_color") or "").strip()
        if _ui_theme in ("holo-amber", "arc-cyan"):
            apply_ui_theme(_ui_theme)
        elif _ui_color and _ui_color.lower() != DEFAULT_UI_COLOR:
            apply_ui_accent(_ui_color)

        self.setWindowTitle(f"{_display} — NEURON SYSTEMS")
        screen = QApplication.primaryScreen().availableGeometry()
        win_w = min(_DEFAULT_W, max(_MIN_W, screen.width() - 40))
        win_h = min(_DEFAULT_H, max(_MIN_H, screen.height() - 50))
        self.setMinimumSize(min(_MIN_W, screen.width()), min(_MIN_H, screen.height()))
        self.resize(win_w, win_h)
        self.move(
            screen.x() + max(0, (screen.width() - win_w) // 2),
            screen.y() + max(0, (screen.height() - win_h) // 2),
        )

        self._app_icon = _load_app_icon()
        self.setWindowIcon(self._app_icon)
        if QApplication.instance() is not None:
            QApplication.instance().setWindowIcon(self._app_icon)

        # Public callbacks wired by VISIONLive
        self.on_text_command = None
        self.on_remote_clicked = None
        self.on_interrupt = None
        self.on_ptt_start = None
        self.on_ptt_tail = None
        self.on_ptt_finalize = None
        self.on_ptt_end = None
        self.on_wake_suppress = None
        self.on_wake_toggle = None
        self.on_identity_updated = None
        self.get_plugins = None
        self._muted = False
        self._raw_state = "STANDBY"
        self._ptt_active = False
        self._wake_enabled = False
        self._island_enabled = False
        self._island: DynamicIslandWidget | None = None
        self._ptt = PTTController(
            release_tail_ms=300,
            on_barge_in=self._do_interrupt,
            on_ptt_start=lambda: self.on_ptt_start() if self.on_ptt_start else None,
            on_ptt_tail=lambda snap: (
                self._ptt_tail_sig.emit(snap),
                self.on_ptt_tail(snap) if self.on_ptt_tail else None,
            ),
            on_ptt_finalize=lambda snap: self.on_ptt_finalize(snap) if self.on_ptt_finalize else None,
            on_ptt_end=lambda: self.on_ptt_end() if self.on_ptt_end else None,
            on_ptt_complete=lambda pm, ps: self._ptt_complete_sig.emit(pm, ps),
            on_wake_suppress=lambda s: self.on_wake_suppress(s) if self.on_wake_suppress else None,
        )
        self._current_file: str | None = None
        self._remote_overlay: RemoteKeyOverlay | None = None
        self._customize_overlay: CustomizeOverlay | None = None
        self._plugin_manager_overlay: PluginManagerOverlay | None = None
        self._clipboard_history = ClipboardHistory(max_items=25)
        self._clipboard_history_overlay: ClipboardHistoryOverlay | None = None
        self._ignore_next_clipboard: str | None = None
        self._cam_streaming = False

        central = QWidget()
        central.setObjectName("NeuronCentral")
        central.setStyleSheet(build_window_stylesheet(_ACTIVE_THEME))
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        body = QHBoxLayout()
        body.setContentsMargins(10, 10, 10, 8)
        body.setSpacing(10)

        self._left_panel = self._build_left_panel()
        body.addWidget(self._left_panel, stretch=0)

        # Center stage: Neuron Reactor + Waveform Bar inside stack index 0, Live Camera inside index 1
        self.hud = NeuronReactorWidget(face_path, _display, theme=_ACTIVE_THEME)
        self._waveform_bar = WaveformBarWidget(theme=_ACTIVE_THEME)

        center_hud_page = QWidget()
        center_hud_page.setStyleSheet("background: transparent;")
        center_hud_lay = QVBoxLayout(center_hud_page)
        center_hud_lay.setContentsMargins(0, 0, 0, 0)
        center_hud_lay.setSpacing(8)
        center_hud_lay.addWidget(self.hud, stretch=1)
        center_hud_lay.addWidget(self._waveform_bar, stretch=0)

        _cam_cont = QWidget()
        _cam_cont.setStyleSheet(f"background: {C.BG}; border: 1px solid {C.BORDER_B}; border-radius: 8px;")
        _cam_v = QVBoxLayout(_cam_cont)
        _cam_v.setContentsMargins(0, 0, 0, 0)
        _cam_v.setSpacing(0)
        _cam_hdr = QHBoxLayout()
        _cam_hdr.setContentsMargins(10, 6, 10, 6)
        _cam_title = QLabel("◈  CAMERA FEED")
        _cam_title.setFont(mono_font(8, bold=True))
        _cam_title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        _cam_hdr.addWidget(_cam_title)
        _cam_hdr.addStretch()
        _cam_x = QPushButton("✕  CLOSE")
        _cam_x.setFont(mono_font(8, bold=True))
        _cam_x.setCursor(Qt.CursorShape.PointingHandCursor)
        _cam_x.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost", radius=4, padding="2px 8px"))
        _cam_x.clicked.connect(self.stop_camera_stream)
        _cam_hdr.addWidget(_cam_x)
        _cam_v.addLayout(_cam_hdr)

        self._cam_live_lbl = QLabel()
        self._cam_live_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cam_live_lbl.setStyleSheet("background: transparent;")
        self._cam_live_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        _cam_v.addWidget(self._cam_live_lbl, stretch=1)

        self._hud_cam_stack = QStackedWidget()
        self._hud_cam_stack.addWidget(center_hud_page)
        self._hud_cam_stack.addWidget(_cam_cont)

        self._content_panel = self._build_content_panel()

        self._center_split = QSplitter(Qt.Orientation.Vertical)
        self._center_split.setStyleSheet(
            f"""
            QSplitter::handle {{
                background: {C.BORDER};
                height: 4px;
            }}
            QSplitter::handle:hover {{
                background: {C.PRI_DIM};
            }}
            """
        )
        self._center_split.addWidget(self._hud_cam_stack)
        self._center_split.addWidget(self._content_panel)
        self._center_split.setStretchFactor(0, 3)
        self._center_split.setStretchFactor(1, 1)
        self._center_split.setCollapsible(0, False)
        body.addWidget(self._center_split, stretch=5)

        self._right_panel = self._build_right_panel()
        body.addWidget(self._right_panel, stretch=0)

        root.addLayout(body, stretch=1)
        root.addWidget(self._build_footer())

        # Quick-access drawer (toggled from header ⚙) + Bottom utility bar sync
        self._quick_drawer = self._build_quick_drawer()
        self._update_autostart_btn(self._check_autostart())
        from memory.config_manager import (
            get_brief_enabled as _gbe,
            get_dynamic_island_enabled as _gdie,
            get_wake_enabled as _gwe,
        )

        self._update_brief_btn(_gbe())
        self._wake_enabled = _gwe()
        self._update_wake_btn(self._wake_enabled)
        self._island_enabled = _gdie()
        self._update_island_btn(self._island_enabled)
        self._update_theme_btn(_ACTIVE_THEME.get("NAME", "neuron"))
        try:
            from memory.config_manager import get_reduced_motion as _grm

            self._reduced_motion = _grm()
        except Exception:
            self._reduced_motion = False
        self.hud.set_reduced_motion(self._reduced_motion)
        self._waveform_bar.set_reduced_motion(self._reduced_motion)
        self._update_motion_btn(self._reduced_motion)
        if self._island_enabled:
            self._set_dynamic_island_visible(True, persist=False)

        self._wake_flash_tmr = QTimer(self)
        self._wake_flash_tmr.setSingleShot(True)
        self._wake_flash_tmr.timeout.connect(self._on_wake_flash_timeout)

        self._clock_tmr = QTimer(self)
        self._clock_tmr.timeout.connect(self._tick_clock)
        self._clock_tmr.start(1000)
        self._tick_clock()

        self._metric_tmr = QTimer(self)
        self._metric_tmr.timeout.connect(self._update_metrics)
        self._metric_tmr.start(1500)
        self._update_metrics()

        self._log_sig.connect(self._log.append_log)
        self._state_sig.connect(self._apply_state)
        self._mute_sig.connect(self._set_muted)
        self._ptt_sig.connect(self._on_ptt_sig)
        self._ptt_tail_sig.connect(self._on_ptt_tail_ui)
        self._ptt_complete_sig.connect(self._on_ptt_complete_ui)
        self._wake_flash_sig.connect(self._on_wake_flash_ui)
        self._content_sig.connect(self._show_content)
        self._reconfig_sig.connect(self._show_setup)
        self._camera_sig.connect(self._show_camera_frame)
        self._cam_stream_sig.connect(self._on_cam_stream)
        self._cam_frame_sig.connect(self._on_cam_frame)
        self._clipboard_sig.connect(self._show_clipboard_panel)
        self._island_mode_sig.connect(self._apply_island_mode_slot)
        self._task_history_sig.connect(self._apply_refresh_task_history)
        self._work_modes_open_sig.connect(self._open_work_modes)
        self._phone_connected_sig.connect(self._on_phone_connected_slot)
        self._cam_stop = threading.Event()

        self._cam_preview = _CameraPreview(self.centralWidget())
        self._clipboard_panel = ClipboardPanel(self.centralWidget())
        self._clipboard_panel.action_requested.connect(self._on_clipboard_action)
        QApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)

        self._tray: QSystemTrayIcon | None = None
        self._setup_tray_icon()

        self._overlay: SetupOverlay | None = None
        self._ready = self._check_config()
        if not self._ready:
            self._show_setup()

        sc_mute = QShortcut(QKeySequence("F4"), self)
        sc_mute.activated.connect(self._toggle_mute)
        sc_full = QShortcut(QKeySequence("F11"), self)
        sc_full.activated.connect(self._toggle_fullscreen)
        sc_intr = QShortcut(QKeySequence("Escape"), self)
        sc_intr.activated.connect(self._do_interrupt)

        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)
            app_inst.aboutToQuit.connect(self._force_end_ptt)
            app_inst.aboutToQuit.connect(self._cleanup_island)

        self._apply_state("STANDBY")

    def _setup_tray_icon(self) -> None:
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            tray = QSystemTrayIcon(self._app_icon, self)
            tray.setToolTip(f"{self._assistant_name.upper()} · NEURON SYSTEMS")
            menu = QMenu(self)

            act_show = QAction("Show VISION", self)
            act_show.triggered.connect(self._restore_from_tray)
            menu.addAction(act_show)

            act_mute = QAction("Toggle Mute [F4]", self)
            act_mute.triggered.connect(self._toggle_mute)
            menu.addAction(act_mute)

            act_remote = QAction("Remote Control", self)
            act_remote.triggered.connect(self._open_remote)
            menu.addAction(act_remote)

            self._tray_island_act = QAction(
                "Hide Dynamic Island" if self._island_enabled else "Show Dynamic Island",
                self,
            )
            self._tray_island_act.triggered.connect(self._toggle_dynamic_island)
            menu.addAction(self._tray_island_act)

            act_settings = QAction("Settings", self)
            act_settings.triggered.connect(self._open_customize)
            menu.addAction(act_settings)

            menu.addSeparator()
            act_quit = QAction("Exit", self)
            act_quit.triggered.connect(self.close)
            menu.addAction(act_quit)

            tray.setContextMenu(menu)
            tray.activated.connect(self._on_tray_activated)
            tray.show()
            self._tray = tray
        except Exception:
            self._tray = None

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def closeEvent(self, event) -> None:
        self._force_end_ptt()
        self._cleanup_island()
        if hasattr(self, "hud") and hasattr(self.hud, "stop"):
            self.hud.stop()
        if hasattr(self, "_waveform_bar") and hasattr(self._waveform_bar, "stop"):
            self._waveform_bar.stop()
        if hasattr(self, "_wake_flash_tmr"):
            self._wake_flash_tmr.stop()
        app_inst = QApplication.instance()
        if app_inst is not None:
            try:
                app_inst.removeEventFilter(self)
            except Exception:
                pass
        self.stop_camera_stream()
        if self._tray is not None:
            self._tray.hide()
        super().closeEvent(event)

    def _should_ignore_ptt_key(self, event) -> bool:
        """Focus/modal/modifier guard so 'V' never hijacks typing or paste shortcuts."""
        if not self.isActiveWindow():
            return True
        if QApplication.activeModalWidget() is not None:
            return True
        mods = event.modifiers()
        if mods & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return True
        if _is_text_input_widget(QApplication.focusWidget()):
            return True
        return False

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if etype in (QEvent.Type.ApplicationDeactivate, QEvent.Type.WindowDeactivate):
            if self._ptt_active and (etype == QEvent.Type.ApplicationDeactivate or obj is self):
                self._force_end_ptt()
            return False

        if etype == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_V:
            if event.isAutoRepeat():
                return self._ptt_active
            if self._should_ignore_ptt_key(event):
                return False
            self._begin_ptt(source="key")
            return True

        if etype == QEvent.Type.KeyRelease and event.key() == Qt.Key.Key_V:
            if event.isAutoRepeat():
                return self._ptt_active
            if self._ptt_active:
                self._end_ptt(source="key")
                return True
            return False

        return super().eventFilter(obj, event)

    def _show_camera_frame(self, img_bytes: bytes) -> None:
        self._cam_preview.show_frame(img_bytes)
        cw = self.centralWidget()
        pw = _CameraPreview._W
        ph = self._cam_preview.height()
        self._cam_preview.setGeometry(
            cw.width() - _RIGHT_W - pw - 20,
            cw.height() - ph - 44,
            pw,
            ph,
        )

    def _on_cam_stream(self, start: bool) -> None:
        self._cam_streaming = start
        if start:
            self._hud_cam_stack.setCurrentIndex(1)
        else:
            self._hud_cam_stack.setCurrentIndex(0)
            self._cam_live_lbl.clear()

    def _on_cam_frame(self, data: bytes) -> None:
        px = QPixmap()
        px.loadFromData(data)
        if not px.isNull():
            w, h = self._cam_live_lbl.width(), self._cam_live_lbl.height()
            if w > 1 and h > 1:
                self._cam_live_lbl.setPixmap(
                    px.scaled(
                        w,
                        h,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )

    def start_camera_stream(self) -> None:
        self._cam_stop.clear()
        self._cam_stream_sig.emit(True)
        t = threading.Thread(target=self._cam_loop, daemon=True, name="cam-stream")
        t.start()

    def _cam_loop(self) -> None:
        try:
            import cv2

            cam_idx = 0
            try:
                cfg = json.loads((CONFIG_DIR / "api_keys.json").read_text(encoding="utf-8"))
                cam_idx = int(cfg.get("camera_index", 0))
            except Exception:
                pass
            try:
                backend = cv2.CAP_DSHOW if _OS == "Windows" else cv2.CAP_ANY
            except AttributeError:
                backend = 0
            cap = cv2.VideoCapture(cam_idx, backend)
            if not cap.isOpened():
                cap = cv2.VideoCapture(0)
            if not cap.isOpened():
                return
            for _ in range(5):
                cap.read()
            while not self._cam_stop.wait(0.033) and cap.isOpened():
                ret, frame = cap.read()
                if ret and frame is not None:
                    _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 65])
                    self._cam_frame_sig.emit(buf.tobytes())
            cap.release()
        except Exception as e:
            print(f"[Camera] Stream error: {e}")
        finally:
            self._cam_stream_sig.emit(False)

    def stop_camera_stream(self) -> None:
        self._cam_stop.set()

    @staticmethod
    def _build_VISION_icon(out_path: Path) -> bool:
        """Render a VISION arc-reactor icon at 4x resolution and save as multi-res .ico."""
        try:
            import PIL.Image
            import PIL.ImageDraw
            import PIL.ImageFilter
        except ImportError:
            return False

        CYAN = (34, 211, 238)
        DIM = (8, 145, 178)
        DARK = (5, 10, 18)
        GLOW = (56, 189, 248)
        WHITE = (241, 245, 249)

        def _render(sz: int) -> PIL.Image.Image:
            s = sz * 4
            img = PIL.Image.new("RGBA", (s, s), (0, 0, 0, 0))
            d = PIL.ImageDraw.Draw(img)
            cx = cy = s // 2

            r = s // 2 - 2
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*DARK, 255))
            lw = max(2, s // 40)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(*CYAN, 225), width=lw)

            r2 = int(r * 0.72)
            d.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], outline=(*DIM, 185), width=max(1, lw // 2))

            r_inner = int(r * 0.30)
            r_outer = int(r * 0.62)
            spoke_w = max(1, s // 80)
            for i in range(6):
                angle = math.radians(i * 60 - 30)
                x1 = cx + int(r_inner * math.cos(angle))
                y1 = cy + int(r_inner * math.sin(angle))
                x2 = cx + int(r_outer * math.cos(angle))
                y2 = cy + int(r_outer * math.sin(angle))
                d.line([x1, y1, x2, y2], fill=(*GLOW, 200), width=spoke_w)

            ri = int(r * 0.26)
            d.ellipse([cx - ri, cy - ri, cx + ri, cy + ri], outline=(*CYAN, 255), width=max(2, lw))

            glow_layer = PIL.Image.new("RGBA", (s, s), (0, 0, 0, 0))
            gd = PIL.ImageDraw.Draw(glow_layer)
            rc = int(r * 0.13)
            gd.ellipse([cx - rc * 2, cy - rc * 2, cx + rc * 2, cy + rc * 2], fill=(*CYAN, 110))
            glow_layer = glow_layer.filter(PIL.ImageFilter.GaussianBlur(s // 14))
            img = PIL.Image.alpha_composite(img, glow_layer)
            d = PIL.ImageDraw.Draw(img)
            d.ellipse([cx - rc, cy - rc, cx + rc, cy + rc], fill=(*WHITE, 255))
            return img.resize((sz, sz), PIL.Image.LANCZOS)

        try:
            sizes = [256, 128, 64, 48, 32, 16]
            frames = [_render(sz) for sz in sizes]
            frames[0].save(
                out_path,
                format="ICO",
                append_images=frames[1:],
                sizes=[(sz, sz) for sz in sizes],
            )
            return True
        except Exception as e:
            print(f"[Shortcut] Icon generation failed: {e}")
            return False

    @staticmethod
    def _create_lnk_windows(
        lnk: str,
        target: str,
        args: str,
        work_dir: str,
        icon_loc: str,
    ) -> None:
        try:
            from win32com.client import Dispatch  # type: ignore

            sh = Dispatch("WScript.Shell")
            sc = sh.CreateShortCut(lnk)
            sc.TargetPath = target
            sc.Arguments = f'"{args}"'
            sc.WorkingDirectory = work_dir
            sc.Description = "VISION AI Assistant"
            sc.IconLocation = icon_loc
            sc.save()
            return
        except ImportError:
            pass

        vbs = "\n".join([
            'Set ws = CreateObject("WScript.Shell")',
            f'Set sc = ws.CreateShortcut("{lnk}")',
            f'sc.TargetPath = "{target}"',
            f'sc.Arguments = Chr(34) & "{args}" & Chr(34)',
            f'sc.WorkingDirectory = "{work_dir}"',
            'sc.Description = "VISION AI Assistant"',
            f'sc.IconLocation = "{icon_loc}"',
            "sc.Save",
        ])
        import tempfile

        fd, tmp = tempfile.mkstemp(suffix=".vbs")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(vbs)
            proc = subprocess.Popen(
                ["wscript.exe", "/nologo", tmp],
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW,
            )
            proc.wait(timeout=10)
        finally:
            try:
                os.unlink(tmp)
            except Exception:
                pass

    @staticmethod
    def _get_desktop_dir() -> Path:
        home = Path.home()
        _os = platform.system()

        if _os == "Windows":
            try:
                import ctypes
                from ctypes import wintypes

                class _GUID(ctypes.Structure):
                    _fields_ = [
                        ("Data1", wintypes.DWORD),
                        ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8),
                    ]

                fid = _GUID(
                    0xB4BFCC3A,
                    0xDB2C,
                    0x424C,
                    (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41),
                )
                buf = ctypes.c_wchar_p()
                if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(buf)) == 0:
                    p = Path(buf.value)
                    ctypes.windll.ole32.CoTaskMemFree(buf)
                    if p.is_dir():
                        return p
            except Exception:
                pass

            try:
                import winreg

                with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
                ) as key:
                    val, _t = winreg.QueryValueEx(key, "Desktop")
                p = Path(os.path.expandvars(val))
                if p.is_dir():
                    return p
            except Exception:
                pass

        elif _os == "Linux":
            try:
                out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5)
                p = Path(out.stdout.strip())
                if out.stdout.strip() and p != home and p.is_dir():
                    return p
            except Exception:
                pass
            try:
                cfg = home / ".config" / "user-dirs.dirs"
                for line in cfg.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line.startswith("XDG_DESKTOP_DIR"):
                        val = line.split("=", 1)[1].strip().strip('"')
                        p = Path(val.replace("$HOME", str(home)))
                        if p != home and p.is_dir():
                            return p
            except Exception:
                pass

        return home / "Desktop"

    def _create_desktop_shortcut(self) -> None:
        import stat as _stat

        script = Path(__file__).resolve().parent / "main.py"
        python = Path(sys.executable)
        desktop = self._get_desktop_dir()

        ico_path = Path(__file__).resolve().parent / "config" / "VISION.ico"
        if not ico_path.exists():
            self._build_VISION_icon(ico_path)

        try:
            _os = platform.system()
            if _os == "Windows":
                pythonw = python.parent / "pythonw.exe"
                target = str(pythonw if pythonw.exists() else python)
                lnk = str(desktop / "VISION.lnk")
                icon_loc = str(ico_path) if ico_path.exists() else f"{target},0"
                self._create_lnk_windows(lnk, target, str(script), str(script.parent), icon_loc)
            elif _os == "Darwin":
                app = desktop / "VISION.app"
                mac_dir = app / "Contents" / "MacOS"
                res_dir = app / "Contents" / "Resources"
                mac_dir.mkdir(parents=True, exist_ok=True)
                res_dir.mkdir(exist_ok=True)

                launcher = mac_dir / "VISION"
                launcher.write_text(
                    "#!/usr/bin/env bash\n"
                    f'cd "{script.parent}"\n'
                    f'exec "{python}" "{script}"\n'
                )
                launcher.chmod(
                    launcher.stat().st_mode | _stat.S_IEXEC | _stat.S_IXGRP | _stat.S_IXOTH
                )
                (app / "Contents" / "Info.plist").write_text(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                    '<plist version="1.0"><dict>\n'
                    '  <key>CFBundleExecutable</key><string>VISION</string>\n'
                    '  <key>CFBundleIdentifier</key><string>com.VISION.assistant</string>\n'
                    '  <key>CFBundleName</key><string>VISION</string>\n'
                    '  <key>CFBundlePackageType</key><string>APPL</string>\n'
                    '  <key>CFBundleVersion</key><string>1.0</string>\n'
                    '</dict></plist>\n'
                )
                try:
                    import PIL.Image

                    icns = res_dir / "AppIcon.icns"
                    PIL.Image.open(ico_path).save(icns, format="ICNS")
                    plist = app / "Contents" / "Info.plist"
                    txt = plist.read_text()
                    plist.write_text(
                        txt.replace(
                            "</dict></plist>",
                            "  <key>CFBundleIconFile</key><string>AppIcon</string>\n</dict></plist>\n",
                        )
                    )
                except Exception:
                    pass
            else:
                png_path = ico_path.with_suffix(".png")
                if not png_path.exists() and ico_path.exists():
                    try:
                        import PIL.Image

                        PIL.Image.open(ico_path).resize((256, 256), PIL.Image.LANCZOS).save(
                            png_path, format="PNG"
                        )
                    except Exception:
                        png_path = ico_path

                icon_line = f"Icon={png_path}\n" if png_path.exists() else ""
                desk = desktop / "VISION.desktop"
                desk.write_text(
                    "[Desktop Entry]\n"
                    "Name=VISION\n"
                    f"Exec={python} {script}\n"
                    f"Path={script.parent}\n"
                    "Type=Application\n"
                    "Terminal=false\n"
                    "Categories=Utility;\n" + icon_line
                )
                desk.chmod(desk.stat().st_mode | 0o755)

            self._log.append_log("SYS: Desktop shortcut created.")
        except Exception as e:
            self._log.append_log(f"ERR: Shortcut failed — {e}")

    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cw = self.centralWidget()
        if self._overlay and self._overlay.isVisible():
            ow, oh = 460, 390
            self._overlay.setGeometry((cw.width() - ow) // 2, (cw.height() - oh) // 2, ow, oh)
        if self._remote_overlay and self._remote_overlay.isVisible():
            ow, oh = RemoteKeyOverlay._OW, RemoteKeyOverlay._OH
            self._remote_overlay.setGeometry((cw.width() - ow) // 2, (cw.height() - oh) // 2, ow, oh)
        if self._customize_overlay and self._customize_overlay.isVisible():
            ow, oh = CustomizeOverlay._OW, min(CustomizeOverlay._OH, cw.height() - 16)
            self._customize_overlay.setGeometry((cw.width() - ow) // 2, (cw.height() - oh) // 2, ow, oh)
        if self._plugin_manager_overlay and self._plugin_manager_overlay.isVisible():
            self._plugin_manager_overlay.setGeometry(
                (cw.width() - self._plugin_manager_overlay.width()) // 2,
                (cw.height() - self._plugin_manager_overlay.height()) // 2,
                self._plugin_manager_overlay.width(),
                self._plugin_manager_overlay.height(),
            )

        pw = _CameraPreview._W
        ph = self._cam_preview.height() or _CameraPreview._H
        self._cam_preview.setGeometry(cw.width() - _RIGHT_W - pw - 20, cw.height() - ph - 44, pw, ph)
        if hasattr(self, "_clipboard_panel") and self._clipboard_panel.isVisible():
            self._position_clipboard_panel()
        if hasattr(self, "_quick_drawer") and self._quick_drawer.isVisible():
            self._position_quick_drawer()

    def _collect_active_tasks(self) -> list[tuple[str, str]]:
        """Gather active HUD/background routines for the TASKS panel."""
        tasks: list[tuple[str, str]] = []
        if self._cam_streaming:
            tasks.append(("Camera Vision Feed", "LIVE"))
        if self._current_file:
            tasks.append((f"File: {Path(self._current_file).name}", "LOADED"))
        if self._remote_overlay and self._remote_overlay.isVisible():
            tasks.append(("Remote Pairing QR", "OPEN"))
        try:
            from actions.background_monitor import list_monitors

            for topic in list_monitors()[:3]:
                tasks.append((topic, "WATCH"))
        except Exception:
            pass
        return tasks

    def _update_metrics(self) -> None:
        snap = _metrics.snapshot()
        self._systems_panel.update_metrics(snap)
        if hasattr(self, "_storage_panel"):
            self._storage_panel.update_drives(snap.get("drives"))
        self._windows_panel.update_windows(snap.get("windows"))
        self._network_panel.update_network(snap)
        try:
            from memory.task_history import list_tasks as _list_tasks

            hist = _list_tasks(4)
            if hist:
                self._tasks_panel.update_history(hist)
            else:
                self._tasks_panel.update_tasks(self._collect_active_tasks())
        except Exception:
            self._tasks_panel.update_tasks(self._collect_active_tasks())

        net_mb = float(snap.get("net", 0.0))
        net_rx = float(snap.get("net_rx_kbps", 0.0))
        net_tx = float(snap.get("net_tx_kbps", 0.0))
        net_str = f"{net_mb * 1024:.0f}KB/s" if net_mb < 1.0 else f"{net_mb:.1f}MB/s"
        net_pct = min(100.0, net_mb * 10.0)
        self.hud.set_telemetry(
            snap.get("cpu", 0.0),
            snap.get("mem", 0.0),
            net_pct,
            net_str,
            gpu=float(snap.get("gpu", -1.0)),
        )
        self.hud.set_network_rates(net_rx, net_tx)

    def _build_header(self) -> QWidget:
        w = QWidget()
        w.setObjectName("NeuronHeader")
        w.setFixedHeight(58)
        w.setStyleSheet(
            f"QWidget#NeuronHeader {{ background: {C.DARK}; border-bottom: 1px solid {C.BORDER_B}; }}"
        )
        lay = QHBoxLayout(w)
        lay.setContentsMargins(16, 6, 16, 6)
        lay.setSpacing(12)

        # Left: Neuron emblem + Title + Subtitle + Quick drawer toggle
        left_wrap = QHBoxLayout()
        left_wrap.setSpacing(10)

        self._drawer_btn = QPushButton("⚙")
        self._drawer_btn.setFixedSize(28, 28)
        self._drawer_btn.setFont(ui_font(11, bold=True))
        self._drawer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._drawer_btn.setToolTip("Quick Controls & Settings")
        self._drawer_btn.setCheckable(True)
        self._drawer_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "utility", radius=6, padding="0"))
        self._drawer_btn.clicked.connect(self._toggle_drawer)
        left_wrap.addWidget(self._drawer_btn)

        brand_col = QVBoxLayout()
        brand_col.setSpacing(1)
        _disp = self._assistant_name.upper()
        self._title_lbl = QLabel(_disp)
        self._title_lbl.setFont(ui_font(14, bold=True))
        self._title_lbl.setStyleSheet(f"color: {C.WHITE}; background: transparent; letter-spacing: 2px;")
        brand_col.addWidget(self._title_lbl)

        self._sub_lbl = QLabel("NEURON SYSTEMS · PERSONAL AI")
        self._sub_lbl.setFont(mono_font(7, bold=True))
        self._sub_lbl.setStyleSheet(f"color: {C.PRI}; background: transparent; letter-spacing: 1px;")
        brand_col.addWidget(self._sub_lbl)
        left_wrap.addLayout(brand_col)
        left_wrap.addStretch(1)
        lay.addLayout(left_wrap, stretch=1)

        # Center: Compact header status chip (keeps muted status understated)
        self._header_badge = QLabel("STANDBY")
        self._header_badge.setFont(mono_font(7, bold=True))
        self._header_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._header_badge.setMinimumWidth(96)
        lay.addWidget(self._header_badge, stretch=0)

        # Right: Live clock + date
        right_wrap = QHBoxLayout()
        right_wrap.addStretch(1)
        right_col = QVBoxLayout()
        right_col.setSpacing(1)
        self._clock_lbl = QLabel("00:00:00")
        self._clock_lbl.setFont(mono_font(13, bold=True))
        self._clock_lbl.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        self._clock_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        right_col.addWidget(self._clock_lbl)

        self._date_lbl = QLabel("")
        self._date_lbl.setFont(mono_font(7))
        self._date_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        self._date_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        right_col.addWidget(self._date_lbl)
        right_wrap.addLayout(right_col)
        lay.addLayout(right_wrap, stretch=1)

        return w

    def _tick_clock(self) -> None:
        self._clock_lbl.setText(time.strftime("%H:%M:%S"))
        self._date_lbl.setText(time.strftime("%a %d %b %Y").upper())

    def _build_left_panel(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFixedWidth(_LEFT_W)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(
            f"QScrollArea {{ background: transparent; border: none; }} {build_scrollbar_stylesheet(_ACTIVE_THEME, 4)}"
        )

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(8)

        self._systems_panel = SystemsPanelWidget(theme=_ACTIVE_THEME)
        self._storage_panel = StoragePanelWidget(theme=_ACTIVE_THEME)
        self._windows_panel = WindowsPanelWidget(theme=_ACTIVE_THEME)
        self._network_panel = NetworkSparklineWidget(theme=_ACTIVE_THEME)
        self._tasks_panel = TasksPanelWidget(theme=_ACTIVE_THEME)

        lay.addWidget(self._systems_panel)
        lay.addWidget(self._storage_panel)
        lay.addWidget(self._windows_panel)
        lay.addWidget(self._network_panel)
        lay.addWidget(self._tasks_panel)
        lay.addStretch(1)

        scroll.setWidget(container)
        return scroll

    def _build_right_panel(self) -> QWidget:
        w = QWidget()
        w.setFixedWidth(_RIGHT_W)
        w.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # Top card: LOG / COMMUNICATIONS
        comm_card = NeuronPanelCard("COMMUNICATIONS", meta="LOG", theme=_ACTIVE_THEME)
        self._log = LogWidget()
        self._log._ai_name_lc = self._assistant_name.lower()
        comm_card.body_layout.addWidget(self._log, stretch=1)
        lay.addWidget(comm_card, stretch=1)

        # Bottom card: INPUT / COMMAND
        cmd_card = NeuronPanelCard("COMMAND", meta="READY", theme=_ACTIVE_THEME)

        self._drop_zone = FileDropZone()
        self._drop_zone.file_selected.connect(self._on_file_selected)
        cmd_card.body_layout.addWidget(self._drop_zone)

        self._file_hint = QLabel("No file loaded — drop or click above to upload")
        self._file_hint.setFont(mono_font(7))
        self._file_hint.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        self._file_hint.setWordWrap(True)
        cmd_card.body_layout.addWidget(self._file_hint)

        cmd_card.body_layout.addLayout(self._build_input_row())

        # Transport row: MIC ACTIVE / Mute toggle | V · PTT (hold-to-talk) | INTERRUPT
        transport = QHBoxLayout()
        transport.setSpacing(6)

        self._mute_btn = QPushButton("🎙 MIC ACTIVE")
        self._mute_btn.setFixedHeight(32)
        self._mute_btn.setFont(ui_font(8, bold=True))
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.setToolTip("Toggle Microphone Mute [F4]")
        self._mute_btn.clicked.connect(self._toggle_mute)
        self._style_mute_btn()
        transport.addWidget(self._mute_btn, stretch=4)

        self._ptt_btn = _PTTButton("V · PTT")
        self._ptt_btn.setFixedHeight(32)
        self._ptt_btn.setFont(mono_font(8, bold=True))
        self._ptt_btn.setEnabled(True)
        self._ptt_btn.set_ptt_active(False, _ACTIVE_THEME)
        self._ptt_btn.ptt_pressed.connect(lambda: self._begin_ptt(source="button"))
        self._ptt_btn.ptt_released.connect(lambda: self._end_ptt(source="button"))
        transport.addWidget(self._ptt_btn, stretch=2)

        self._interrupt_btn = QPushButton("✋ INTERRUPT")
        self._interrupt_btn.setFixedHeight(32)
        self._interrupt_btn.setFont(ui_font(8, bold=True))
        self._interrupt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._interrupt_btn.setToolTip("Interrupt speech immediately [ESC]")
        self._interrupt_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "danger", radius=5, padding="0 6px"))
        self._interrupt_btn.clicked.connect(self._do_interrupt)
        transport.addWidget(self._interrupt_btn, stretch=4)

        cmd_card.body_layout.addLayout(transport)
        lay.addWidget(cmd_card, stretch=0)

        return w

    def _build_quick_drawer(self) -> QWidget:
        """Floating overlay panel shown when the header ⚙ button is toggled."""
        btn_pri = build_button_stylesheet(_ACTIVE_THEME, "primary", radius=4, align="left", padding="0 8px")
        btn_dim = build_button_stylesheet(_ACTIVE_THEME, "ghost", radius=4, align="left", padding="0 8px")

        w = QWidget(self.centralWidget())
        w.setObjectName("QuickDrawer")
        w.setStyleSheet(
            f"""
            QWidget#QuickDrawer {{
                background: {C.DARK};
                border: 1px solid {C.BORDER_B};
                border-top: none;
                border-radius: 0 0 8px 8px;
            }}
            """
        )
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(5)

        hdr = QLabel("◈ CONTROLS")
        hdr.setFont(mono_font(7, bold=True))
        hdr.setStyleSheet(
            f"color: {C.PRI_DIM}; background: transparent; border-bottom: 1px solid {C.BORDER}; padding-bottom: 4px;"
        )
        lay.addWidget(hdr)

        remote_btn = QPushButton("◉  REMOTE CONTROL")
        remote_btn.setFixedHeight(30)
        remote_btn.setFont(ui_font(8, bold=True))
        remote_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        remote_btn.setStyleSheet(btn_pri)
        remote_btn.clicked.connect(self._open_remote)
        lay.addWidget(remote_btn)

        fs_btn = QPushButton("⛶  FULLSCREEN  [F11]")
        fs_btn.setFixedHeight(26)
        fs_btn.setFont(mono_font(7))
        fs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        fs_btn.setStyleSheet(btn_dim)
        fs_btn.clicked.connect(self._toggle_fullscreen)
        lay.addWidget(fs_btn)

        sc_btn = QPushButton("⊞  CREATE DESKTOP SHORTCUT")
        sc_btn.setFixedHeight(26)
        sc_btn.setFont(mono_font(7))
        sc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sc_btn.setStyleSheet(btn_dim)
        sc_btn.clicked.connect(self._create_desktop_shortcut)
        lay.addWidget(sc_btn)

        self._autostart_btn = QPushButton("⟳  AUTO-START: OFF")
        self._autostart_btn.setFixedHeight(26)
        self._autostart_btn.setFont(mono_font(7))
        self._autostart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._autostart_btn.clicked.connect(self._toggle_autostart)
        lay.addWidget(self._autostart_btn)

        cust_btn = QPushButton("⚙  CUSTOMISE ASSISTANT")
        cust_btn.setFixedHeight(26)
        cust_btn.setFont(mono_font(7))
        cust_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cust_btn.setStyleSheet(btn_dim)
        cust_btn.clicked.connect(self._open_customize)
        lay.addWidget(cust_btn)

        self._brief_btn = QPushButton()
        self._brief_btn.setFixedHeight(26)
        self._brief_btn.setFont(mono_font(7))
        self._brief_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._brief_btn.clicked.connect(self._toggle_brief)
        lay.addWidget(self._brief_btn)

        plugin_btn = QPushButton("🧩  PLUGINS")
        plugin_btn.setFixedHeight(26)
        plugin_btn.setFont(mono_font(7))
        plugin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        plugin_btn.setStyleSheet(btn_dim)
        plugin_btn.clicked.connect(self._open_plugin_manager)
        lay.addWidget(plugin_btn)

        clips_btn = QPushButton("📋  CLIPBOARD HISTORY")
        clips_btn.setFixedHeight(26)
        clips_btn.setFont(mono_font(7))
        clips_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clips_btn.setStyleSheet(btn_dim)
        clips_btn.clicked.connect(self._open_clipboard_history)
        lay.addWidget(clips_btn)

        modes_btn = QPushButton("⚡  WORK MODES")
        modes_btn.setFixedHeight(26)
        modes_btn.setFont(mono_font(7))
        modes_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        modes_btn.setStyleSheet(btn_dim)
        modes_btn.clicked.connect(self._open_work_modes)
        lay.addWidget(modes_btn)

        self._util_island_btn = QPushButton("🏝  ISLAND: OFF")
        self._util_island_btn.setFixedHeight(26)
        self._util_island_btn.setFont(mono_font(7))
        self._util_island_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._util_island_btn.clicked.connect(self._toggle_dynamic_island)
        lay.addWidget(self._util_island_btn)

        w.adjustSize()
        return w

    def _toggle_drawer(self, checked: bool) -> None:
        if checked:
            self._position_quick_drawer()
            self._quick_drawer.show()
            self._quick_drawer.raise_()
        else:
            self._quick_drawer.hide()

    def _position_quick_drawer(self) -> None:
        if not hasattr(self, "_quick_drawer"):
            return
        _W = 228
        self._quick_drawer.setFixedWidth(_W)
        self._quick_drawer.adjustSize()
        self._quick_drawer.setGeometry(14, 58, _W, self._quick_drawer.sizeHint().height())

    def _build_input_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self._input = QLineEdit()
        self._input.setPlaceholderText("> Type a command or question...")
        self._input.setFont(mono_font(9))
        self._input.setFixedHeight(32)
        self._input.setStyleSheet(build_input_stylesheet(_ACTIVE_THEME, radius=5))
        self._input.returnPressed.connect(self._send)
        row.addWidget(self._input)

        self._send_btn = QPushButton("▸")
        self._send_btn.setFixedSize(34, 32)
        self._send_btn.setFont(mono_font(12, bold=True))
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setToolTip("Send Command [Enter]")
        self._send_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "primary", radius=5, padding="0"))
        self._send_btn.clicked.connect(self._send)
        row.addWidget(self._send_btn)
        return row

    def _build_content_panel(self) -> QWidget:
        """Collapsible panel below the HUD showing search results, news, and briefings."""
        w = QWidget()
        w.setObjectName("ContentPanel")
        w.setStyleSheet(build_panel_stylesheet(_ACTIVE_THEME, object_name="ContentPanel", radius=8))
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(5)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)

        dot = QLabel("◈")
        dot.setFont(mono_font(9, bold=True))
        dot.setStyleSheet(f"color: {C.PRI}; background: transparent; border: none;")
        hdr.addWidget(dot)

        self._content_title_lbl = QLabel("BRIEFING")
        self._content_title_lbl.setFont(ui_font(8, bold=True))
        self._content_title_lbl.setStyleSheet(
            f"color: {C.PRI}; background: transparent; border: none; letter-spacing: 1px;"
        )
        hdr.addWidget(self._content_title_lbl)
        hdr.addStretch()

        self._content_ts_lbl = QLabel("")
        self._content_ts_lbl.setFont(mono_font(7))
        self._content_ts_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        hdr.addWidget(self._content_ts_lbl)

        dismiss = QPushButton("DISMISS  ✕")
        dismiss.setFont(mono_font(7))
        dismiss.setFixedHeight(20)
        dismiss.setCursor(Qt.CursorShape.PointingHandCursor)
        dismiss.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "ghost", radius=3, padding="0 6px"))
        dismiss.clicked.connect(w.hide)
        hdr.addWidget(dismiss)
        lay.addLayout(hdr)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER};")
        lay.addWidget(sep)

        self._content_display = QTextEdit()
        self._content_display.setReadOnly(True)
        self._content_display.setFont(mono_font(8))
        self._content_display.setMinimumHeight(60)
        self._content_display.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._content_display.setStyleSheet(
            f"""
            QTextEdit {{
                background: {C.BG};
                color: {C.TEXT};
                border: 1px solid {C.BORDER};
                border-radius: 4px;
                padding: 6px 8px;
                selection-background-color: {C.PRI_GHO};
            }}
            {build_scrollbar_stylesheet(_ACTIVE_THEME, width=6)}
            """
        )
        lay.addWidget(self._content_display)
        return w

    def _show_content(self, title: str, text: str) -> None:
        self._content_title_lbl.setText(title.upper()[:48])
        self._content_ts_lbl.setText(time.strftime("%H:%M:%S"))
        self._content_display.setPlainText(text)
        self._content_display.moveCursor(self._content_display.textCursor().MoveOperation.Start)
        first_show = not self._content_panel.isVisible()
        self._content_panel.show()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 220, 140), 220])

    def _build_footer(self) -> QWidget:
        """Bottom Utility Bar: compact icon buttons mapped to existing features + status hint."""
        w = QWidget()
        w.setObjectName("NeuronUtilityBar")
        w.setFixedHeight(36)
        w.setStyleSheet(
            f"QWidget#NeuronUtilityBar {{ background: {C.DARK}; border-top: 1px solid {C.BORDER}; }}"
        )
        lay = QHBoxLayout(w)
        lay.setContentsMargins(10, 4, 12, 4)
        lay.setSpacing(4)

        util_style = build_button_stylesheet(_ACTIVE_THEME, "utility", radius=4, padding="0 6px")

        def _ubtn(text: str, tip: str, cb=None, enabled: bool = True) -> QPushButton:
            b = QPushButton(text)
            b.setFixedHeight(25)
            b.setFont(ui_font(7, bold=True))
            b.setToolTip(tip)
            b.setStyleSheet(util_style)
            if enabled and cb is not None:
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(cb)
            else:
                b.setEnabled(False)
            lay.addWidget(b)
            return b

        self._util_brief_btn = _ubtn("☀ Brief", "Toggle Morning Briefing", self._toggle_brief)
        self._util_autostart_btn = _ubtn("⟳ Auto", "Toggle OS Auto-Start", self._toggle_autostart)
        self._util_wake_btn = _ubtn("🎙 Wake: OFF", "Toggle 'Hey VISION' / 'Hi VISION' wake word", self._toggle_wake, enabled=True)
        self._util_theme_btn = _ubtn(
            "◈ Theme: NEURON",
            "Cycle HUD Theme (Neuron / Holo Amber / Arc Cyan)",
            self._cycle_theme,
        )
        self._util_motion_btn = _ubtn("◌ Motion", "Toggle Reduced Motion Mode", self._toggle_reduced_motion, enabled=True)
        _ubtn("⚙ Settings", "Customise Assistant, Owner Name & HUD Colour", self._open_customize)
        _ubtn("⛶", "Toggle Fullscreen [F11]", self._toggle_fullscreen)
        _ubtn("—", "Minimize Window", self.showMinimized)

        lay.addStretch()

        try:
            from memory.config_manager import get_owner_name

            _owner_disp = get_owner_name().upper()
        except Exception:
            _owner_disp = "USER"
        self._footer_hint = QLabel(f"[F4] Mute · [ESC] Interrupt · [F11] Full · {_owner_disp}")
        self._footer_hint.setFont(mono_font(7))
        self._footer_hint.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addWidget(self._footer_hint)
        return w

    def _on_file_selected(self, path: str) -> None:
        self._current_file = path
        p = Path(path)
        cat = _file_category(p)
        icon, _ = _FILE_ICONS.get(cat, _FILE_ICONS["unknown"])
        if p.is_dir():
            size = "Folder"
        else:
            size = _fmt_size(p.stat().st_size)
        self._file_hint.setText(f"{icon}  {p.name}  ·  {size}  ·  Tell {self._assistant_name} what to do")
        self._log.append_log(f"FILE: {p.name} ({size}) loaded")
        if self.on_text_command:
            msg = (
                f"[FILE_UPLOADED] path={path} | name={p.name} | "
                f"type={p.suffix.lstrip('.') or ('folder' if p.is_dir() else 'file')} | size={size} | "
                f"Briefly tell the user you can see the {'folder' if p.is_dir() else 'file'} '{p.name}' "
                f"({size}) has been uploaded and ask what they'd like to do with it."
            )
            threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    def notify_phone_connected(self) -> None:
        """Thread-safe signal emission when a remote dashboard device connects."""
        self._phone_connected_sig.emit()

    def _on_phone_connected_slot(self) -> None:
        if self._remote_overlay and self._remote_overlay.isVisible():
            self._remote_overlay.mark_connected()

    def _open_remote(self) -> None:
        if not self.on_remote_clicked:
            self._log.append_log("SYS: Dashboard not running — remote unavailable.")
            return
        result = self.on_remote_clicked()
        if not result:
            self._log.append_log("SYS: Could not generate remote key.")
            return
        url = result[0]
        key = result[1]
        auto = result[2] if len(result) >= 3 else ""
        manual = result[3] if len(result) >= 4 else url
        if self._remote_overlay:
            self._remote_overlay._do_close()
        cw = self.centralWidget()
        ow, oh = RemoteKeyOverlay._OW, RemoteKeyOverlay._OH
        ov = RemoteKeyOverlay(
            url,
            key,
            auto_login_url=auto,
            manual_url=manual,
            expiry_secs=600,
            parent=cw,
        )
        ov.set_new_key_callback(self.on_remote_clicked)
        ov.setGeometry((cw.width() - ow) // 2, (cw.height() - oh) // 2, ow, oh)
        ov.closed.connect(lambda: setattr(self, "_remote_overlay", None))
        ov.show()
        ov.raise_()
        self._remote_overlay = ov
        self._log.append_log(f"SYS: Remote key generated — manual: {manual or url}")

    # ── Auto-start helpers (routed through core/autostart.py) ───────────────────

    def _check_autostart(self) -> bool:
        try:
            from core.autostart import is_autostart_enabled

            return is_autostart_enabled()
        except Exception:
            return False

    def _toggle_autostart(self) -> None:
        from core.autostart import disable_autostart, enable_autostart, is_autostart_enabled

        currently_on = is_autostart_enabled()
        try:
            if currently_on:
                ok, msg = disable_autostart()
            else:
                ok, msg = enable_autostart(assistant_name=self._assistant_name)
            enabled = is_autostart_enabled()
            self._update_autostart_btn(enabled)
            self._log.append_log(f"SYS: {msg}" if ok else f"ERR: {msg}")
        except Exception as e:
            self._log.append_log(f"ERR: Auto-start failed — {e}")

    def _update_autostart_btn(self, enabled: bool) -> None:
        tip = "Toggle Login Auto-Start"
        try:
            from core.autostart import get_autostart_status

            tip = get_autostart_status().get("message") or tip
        except Exception:
            pass
        if hasattr(self, "_autostart_btn"):
            if enabled:
                self._autostart_btn.setText("⟳  AUTO-START: ON")
                self._autostart_btn.setStyleSheet(
                    build_button_stylesheet(_ACTIVE_THEME, "success", radius=4, align="left", padding="0 8px")
                )
            else:
                self._autostart_btn.setText("⟳  AUTO-START: OFF")
                self._autostart_btn.setStyleSheet(
                    build_button_stylesheet(_ACTIVE_THEME, "ghost", radius=4, align="left", padding="0 8px")
                )
            self._autostart_btn.setToolTip(tip)
        if hasattr(self, "_util_autostart_btn"):
            self._util_autostart_btn.setText("⟳ Auto: ON" if enabled else "⟳ Auto: OFF")
            self._util_autostart_btn.setStyleSheet(
                build_button_stylesheet(
                    _ACTIVE_THEME,
                    "success" if enabled else "utility",
                    radius=4,
                    padding="0 7px",
                )
            )
            self._util_autostart_btn.setToolTip(tip)

    def _toggle_brief(self) -> None:
        from memory.config_manager import get_brief_enabled, save_brief_enabled

        new_val = not get_brief_enabled()
        save_brief_enabled(new_val)
        self._update_brief_btn(new_val)

    def _update_brief_btn(self, enabled: bool) -> None:
        if hasattr(self, "_brief_btn"):
            self._brief_btn.setText("☀  MORNING BRIEF: ON" if enabled else "☀  MORNING BRIEF: OFF")
            self._brief_btn.setStyleSheet(
                build_button_stylesheet(
                    _ACTIVE_THEME,
                    "success" if enabled else "ghost",
                    radius=4,
                    align="left",
                    padding="0 8px",
                )
            )
        if hasattr(self, "_util_brief_btn"):
            self._util_brief_btn.setText("☀ Brief: ON" if enabled else "☀ Brief: OFF")
            self._util_brief_btn.setStyleSheet(
                build_button_stylesheet(
                    _ACTIVE_THEME,
                    "success" if enabled else "utility",
                    radius=4,
                    padding="0 7px",
                )
            )

    def _toggle_wake(self) -> None:
        from memory.config_manager import save_wake_enabled

        new_val = not self._wake_enabled
        self._wake_enabled = new_val
        save_wake_enabled(new_val)
        self._update_wake_btn(new_val)
        self._log.append_log(f"SYS: [WAKE] WAKE_ENABLED={new_val}")
        if self.on_wake_toggle:
            try:
                self.on_wake_toggle(new_val)
            except Exception:
                pass

    def _update_wake_btn(self, enabled: bool) -> None:
        if hasattr(self, "_util_wake_btn"):
            self._util_wake_btn.setText("🎙 Wake: ON" if enabled else "🎙 Wake: OFF")
            self._util_wake_btn.setStyleSheet(
                build_button_stylesheet(
                    _ACTIVE_THEME,
                    "success" if enabled else "utility",
                    radius=4,
                    padding="0 7px",
                )
            )

    def trigger_wake_flash(self) -> None:
        """Thread-safe: pulse [ WAKE ] HUD feedback without overriding PTT or MUTED."""
        self._wake_flash_sig.emit()

    def _on_wake_flash_ui(self) -> None:
        if self._ptt_active or self._muted:
            return
        self._apply_state("WAKE")
        self._wake_flash_tmr.start(1100)

    def _on_wake_flash_timeout(self) -> None:
        if self._ptt_active or self._muted:
            return
        if (self._raw_state or "").strip().upper() == "WAKE":
            self._apply_state("LISTENING")

    def _ensure_island(self) -> DynamicIslandWidget:
        if self._island is not None:
            return self._island
        from memory.config_manager import (
            get_dynamic_island_mode,
            get_dynamic_island_pos,
            save_dynamic_island_mode,
            save_dynamic_island_pos,
        )

        island = DynamicIslandWidget(theme=_ACTIVE_THEME, mode=get_dynamic_island_mode())
        pos = get_dynamic_island_pos()
        if pos is not None:
            island.set_position_clamped(pos["x"], pos["y"])
        else:
            island.place_default()

        island.ptt_pressed.connect(lambda: self._begin_ptt(source="island"))
        island.ptt_released.connect(lambda: self._end_ptt(source="island"))
        island.mute_toggled.connect(self._toggle_mute)
        island.screenshot_requested.connect(self._island_take_screenshot)
        island.restore_requested.connect(self._restore_from_tray)
        island.work_modes_requested.connect(self._open_work_modes)
        island.ambient_sound_requested.connect(self._on_ambient_sound_cycle)
        island.position_changed.connect(lambda x, y: save_dynamic_island_pos(x, y))
        island.mode_changed.connect(lambda m: save_dynamic_island_mode(m))
        island.set_state(
            self._raw_state,
            muted=self._muted,
            speaking=(self._raw_state.strip().upper() == "SPEAKING"),
        )
        self._island = island
        return island

    def _set_dynamic_island_visible(self, visible: bool, persist: bool = True) -> None:
        self._island_enabled = bool(visible)
        if persist:
            from memory.config_manager import save_dynamic_island_enabled

            save_dynamic_island_enabled(self._island_enabled)
        if self._island_enabled:
            island = self._ensure_island()
            island.show()
            island.raise_()
        elif self._island is not None:
            self._island.hide()
        self._update_island_btn(self._island_enabled)

    def _apply_island_mode_slot(self, mode: str) -> str:
        island = self._ensure_island()
        resolved = island.set_mode(mode, emit=True)
        if not self._island_enabled:
            self._set_dynamic_island_visible(True, persist=True)
        return resolved

    def _apply_refresh_task_history(self) -> None:
        try:
            from memory.task_history import list_tasks

            hist = list_tasks(4)
            if hist:
                self._tasks_panel.update_history(hist)
        except Exception:
            pass

    def _open_work_modes(self) -> None:
        from gui.work_modes_panel import WorkModesDialog
        from memory.work_modes import run_mode

        def _exec(mode_name: str) -> str:
            amb = getattr(self, "_ambient_player", None)
            ui_ref = self._vision_ui_ref()
            summary = run_mode(mode_name, ui=ui_ref, ambient_player=amb)
            return summary

        dlg = WorkModesDialog(theme=_ACTIVE_THEME, on_run=_exec, parent=self)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        self._work_modes_dlg = dlg

    def _on_ambient_sound_cycle(self, sound: str) -> None:
        amb = getattr(self, "_ambient_player", None)
        if amb is not None:
            msg = amb.play(sound)
            self._log.append_log(f"SYS: [AMBIENT] {msg}")
            if self._island is not None:
                self._island.show_toast_threadsafe(msg[:48])

    def _vision_ui_ref(self):
        return getattr(self, "_ui_facade", self)

    def _toggle_dynamic_island(self) -> None:
        self._set_dynamic_island_visible(not self._island_enabled, persist=True)
        self._log.append_log(f"SYS: [HUD] Dynamic Island {'shown' if self._island_enabled else 'hidden'}.")

    def _update_island_btn(self, enabled: bool) -> None:
        if hasattr(self, "_util_island_btn"):
            self._util_island_btn.setText("🏝 Island: ON" if enabled else "🏝 Island: OFF")
            self._util_island_btn.setStyleSheet(
                build_button_stylesheet(
                    _ACTIVE_THEME,
                    "success" if enabled else "utility",
                    radius=4,
                    padding="0 7px",
                )
            )
        if hasattr(self, "_tray_island_act") and self._tray_island_act is not None:
            self._tray_island_act.setText("Hide Dynamic Island" if enabled else "Show Dynamic Island")

    def set_theme(self, theme_name: str, persist: bool = True) -> bool:
        """Switch HUD theme preset ('neuron', 'holo-amber', 'arc-cyan') at runtime."""
        old = current_palette()
        ok = apply_ui_theme(theme_name)
        if not ok:
            return False
        retheme_all_widgets(old, current_palette())
        resolved = _ACTIVE_THEME.get("NAME", "neuron")
        self._update_theme_btn(resolved)
        if persist:
            try:
                from memory.config_manager import save_ui_theme

                save_ui_theme(resolved)
            except Exception:
                pass
        return True

    def _cycle_theme(self) -> None:
        order = ("neuron", "holo-amber", "arc-cyan")
        cur = _ACTIVE_THEME.get("NAME", "neuron")
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "holo-amber"
        if self.set_theme(nxt, persist=True):
            self._log.append_log(f"SYS: HUD theme switched — {nxt.upper()}")

    def _update_theme_btn(self, theme_name: str) -> None:
        if hasattr(self, "_util_theme_btn"):
            short = {
                "neuron": "NEURON",
                "holo-amber": "HOLO",
                "arc-cyan": "CYAN",
            }.get(theme_name, theme_name.upper())
            self._util_theme_btn.setText(f"◈ Theme: {short}")
            self._util_theme_btn.setStyleSheet(
                build_button_stylesheet(
                    _ACTIVE_THEME,
                    "primary" if theme_name == "holo-amber" else "utility",
                    radius=4,
                    padding="0 6px",
                )
            )

    def _toggle_reduced_motion(self) -> None:
        self._reduced_motion = not getattr(self, "_reduced_motion", False)
        self.hud.set_reduced_motion(self._reduced_motion)
        self._waveform_bar.set_reduced_motion(self._reduced_motion)
        self._update_motion_btn(self._reduced_motion)
        try:
            from memory.config_manager import save_reduced_motion

            save_reduced_motion(self._reduced_motion)
        except Exception:
            pass
        self._log.append_log(
            f"SYS: Reduced motion {'enabled' if self._reduced_motion else 'disabled'}."
        )

    def _update_motion_btn(self, enabled: bool) -> None:
        if hasattr(self, "_util_motion_btn"):
            self._util_motion_btn.setText("◌ Calm" if enabled else "◌ Motion")
            self._util_motion_btn.setStyleSheet(
                build_button_stylesheet(
                    _ACTIVE_THEME,
                    "amber" if enabled else "utility",
                    radius=4,
                    padding="0 6px",
                )
            )

    def set_audio_level(self, rms: float) -> None:
        """Thread-safe audio RMS update (0.0..1.0) for the reactor and waveform bar."""
        if hasattr(self, "hud") and hasattr(self.hud, "set_audio_level"):
            self.hud.set_audio_level(rms)
        if hasattr(self, "_waveform_bar") and hasattr(self._waveform_bar, "set_audio_level"):
            self._waveform_bar.set_audio_level(rms)

    def _island_take_screenshot(self) -> None:
        def _worker():
            try:
                from actions.screenshot import capture_screenshot

                class _Proxy:
                    def __init__(self, win: MainWindow):
                        self._w = win

                    def write_log(self, txt: str) -> None:
                        self._w._log_sig.emit(txt)

                    def show_camera_frame(self, img_bytes: bytes) -> None:
                        self._w._camera_sig.emit(img_bytes)

                capture_screenshot(mode="fullscreen", player=_Proxy(self), show_preview=True)
            except Exception as exc:
                self._log_sig.emit(f"ERR: Screenshot failed — {exc}")

        threading.Thread(target=_worker, daemon=True, name="island-shot").start()

    def _cleanup_island(self) -> None:
        if self._island is not None:
            try:
                self._island.hide()
                self._island.close()
            except Exception:
                pass

    # ── Customization ─────────────────────────────────────────────────────────────

    def _open_customize(self) -> None:
        cfg = _read_full_config()
        if self._customize_overlay:
            self._customize_overlay.hide()
        cw = self.centralWidget()
        ov = CustomizeOverlay(
            cfg.get("assistant_name", "VISION") or "VISION",
            cfg.get("user_name", ""),
            cfg.get("ui_color", "") or DEFAULT_UI_COLOR,
            parent=cw,
        )
        ow, oh = CustomizeOverlay._OW, min(CustomizeOverlay._OH, cw.height() - 16)
        ov.setGeometry((cw.width() - ow) // 2, (cw.height() - oh) // 2, ow, oh)
        ov.on_preview = self._preview_ui_color
        ov.saved.connect(self._apply_name_update)
        ov.show()
        ov.raise_()
        self._customize_overlay = ov

    def _preview_ui_color(self, hex_color: str) -> None:
        old = current_palette()
        if apply_ui_accent(hex_color):
            retheme_all_widgets(old, current_palette())

    def _apply_name_update(self, name: str, user_name: str, ui_color: str = "") -> None:
        self._assistant_name = name.strip() or "VISION"
        display = self._assistant_name.upper()
        self.setWindowTitle(f"{display} — NEURON SYSTEMS")
        self._title_lbl.setText(display)
        self._sub_lbl.setText("NEURON SYSTEMS · PERSONAL AI")
        self._log._ai_name_lc = self._assistant_name.lower()
        self.hud._assistant_name = display
        if self._tray is not None:
            self._tray.setToolTip(f"{display} · NEURON SYSTEMS")

        color_changed = False
        selected_preset = getattr(self._customize_overlay, "_selected_theme", "")
        if selected_preset in ("neuron", "holo-amber", "arc-cyan"):
            self.set_theme(selected_preset, persist=True)
            color_changed = True
        elif ui_color:
            old = current_palette()
            if apply_ui_accent(ui_color):
                retheme_all_widgets(old, current_palette())
                color_changed = old["PRI"] != C.PRI
                try:
                    from memory.config_manager import save_ui_theme

                    save_ui_theme("neuron")
                except Exception:
                    pass

        try:
            clean_owner = user_name.strip()
            data = _read_full_config()
            data["assistant_name"] = self._assistant_name
            data["user_name"] = clean_owner
            if ui_color:
                data["ui_color"] = ui_color.strip().lower()
            API_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")
            self._update_footer_owner(clean_owner or "User")
            if callable(self.on_identity_updated):
                try:
                    self.on_identity_updated(self._assistant_name, clean_owner or "User")
                except Exception:
                    pass
            self._log.append_log(f"SYS: Identity updated — {display} / {clean_owner or 'User'}")
            if color_changed:
                self._log.append_log(f"SYS: UI colour applied — {ui_color}")
        except Exception as e:
            self._log.append_log(f"ERR: Config save failed — {e}")

    def _update_footer_owner(self, owner_name: str) -> None:
        if hasattr(self, "_footer_hint"):
            clean = (owner_name or "User").strip() or "User"
            self._footer_hint.setText(f"[F4] Mute · [ESC] Interrupt · [F11] Full · {clean.upper()}")

    def _open_plugin_manager(self) -> None:
        plugins = self.get_plugins() if self.get_plugins else []
        cw = self.centralWidget()
        ov = PluginManagerOverlay(plugins, parent=cw)
        ov.adjustSize()
        ov.setGeometry((cw.width() - ov.width()) // 2, (cw.height() - ov.height()) // 2, ov.width(), ov.height())
        ov.show()
        ov.raise_()
        self._plugin_manager_overlay = ov

    # ── Clipboard intelligence ────────────────────────────────────────────────────

    def _on_clipboard_changed(self) -> None:
        try:
            raw_text = QApplication.clipboard().text()
            if self._ignore_next_clipboard is not None and raw_text == self._ignore_next_clipboard:
                self._ignore_next_clipboard = None
                return
            self._ignore_next_clipboard = None
            text = raw_text.strip()
            if not text:
                return
            self._clipboard_history.add(raw_text, source="clipboard")
            if len(text) >= 10:
                self._clipboard_sig.emit(text)
        except Exception:
            pass

    def _open_clipboard_history(self) -> None:
        cw = self.centralWidget()
        if self._clipboard_history_overlay:
            self._clipboard_history_overlay.hide()
        ov = ClipboardHistoryOverlay(self._clipboard_history.items(), parent=cw)
        ov.copy_requested.connect(self._copy_history_item)
        ov.paste_to_cmd_requested.connect(self._paste_history_to_cmd)
        ov.clear_requested.connect(self._clipboard_history.clear)
        ow, oh = ClipboardHistoryOverlay._OW, ClipboardHistoryOverlay._OH
        ov.setGeometry((cw.width() - ow) // 2, (cw.height() - oh) // 2, ow, oh)
        ov.show()
        ov.raise_()
        self._clipboard_history_overlay = ov

    def _copy_history_item(self, text: str) -> None:
        self._ignore_next_clipboard = text
        QApplication.clipboard().setText(text)
        self._log.append_log("SYS: [Clipboard] Copied entry from history.")

    def _paste_history_to_cmd(self, text: str) -> None:
        self._ignore_next_clipboard = text
        QApplication.clipboard().setText(text)
        if hasattr(self, "_input"):
            self._input.setText(text.replace("\r\n", " ").replace("\n", " "))
            self._input.setFocus()
        self._log.append_log("SYS: [Clipboard] Pasted entry into COMMAND box.")

    def _show_clipboard_panel(self, text: str) -> None:
        self._clipboard_panel.show_clipboard(text)
        self._position_clipboard_panel()

    def _position_clipboard_panel(self) -> None:
        """Dock clipboard toast in the bottom-right corner so it never covers the news panel."""
        cw = self.centralWidget()
        pw = min(ClipboardPanel._W, max(260, cw.width() - 32))
        ph = self._clipboard_panel.sizeHint().height() or ClipboardPanel._H
        x = max(12, cw.width() - pw - 16)
        y = max(64, cw.height() - ph - 48)
        self._clipboard_panel.setGeometry(x, y, pw, ph)
        self._clipboard_panel.raise_()

    def _on_clipboard_action(self, cmd: str) -> None:
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(cmd,), daemon=True).start()

    # ── Transport & HUD State ─────────────────────────────────────────────────────

    def _do_interrupt(self) -> None:
        if self.on_interrupt:
            self.on_interrupt()

    def _on_ptt_sig(self, active: bool) -> None:
        if active:
            self._begin_ptt(source="global")
        else:
            self._end_ptt(source="global")

    def set_global_ptt_hint(self, binding_display: str) -> None:
        """Show the active global PTT hotkey in the V · PTT button tooltip."""
        if hasattr(self, "_ptt_btn") and binding_display:
            self._ptt_btn.setToolTip(
                f"Hold 'V', mouse, or global [{binding_display}] anywhere (even minimized)"
            )

    def _begin_ptt(self, source: str = "key") -> bool:
        was_speaking = (self._raw_state.strip().upper() == "SPEAKING") or self.hud.speaking
        started = self._ptt.start(
            current_muted=self._muted,
            current_state=self._raw_state,
            source=source,
            is_speaking=was_speaking,
        )
        if not started:
            return False

        self._ptt_active = True
        # Open mic capture temporarily while holding PTT.
        if self._muted:
            self._muted = False
            self.hud.muted = False
            self._style_mute_btn()
        if hasattr(self, "_ptt_btn"):
            self._ptt_btn.set_ptt_active(True, _ACTIVE_THEME)
        self._apply_state("PTT")
        self._log.append_log(
            "SYS: PTT barge-in — listening..." if was_speaking else "SYS: PTT active — listening..."
        )
        return True

    def _on_ptt_tail_ui(self, snap: dict) -> None:
        if hasattr(self, "_ptt_btn"):
            self._ptt_btn.set_ptt_active(True, _ACTIVE_THEME, tailing=True)
        self._log.append_log("SYS: [PTT] PTT_TAIL — finalizing audio...")

    def _on_ptt_complete_ui(self, prior_muted, prior_state: str) -> None:
        self._ptt_active = False
        if hasattr(self, "_ptt_btn"):
            self._ptt_btn.set_ptt_active(False, _ACTIVE_THEME, tailing=False)

        restored_muted = bool(prior_muted) if prior_muted is not None else self._muted
        if restored_muted != self._muted:
            self._muted = restored_muted
            self.hud.muted = self._muted
            self._style_mute_btn()

        if self._muted:
            next_state = "MUTED"
        elif prior_state in ("STANDBY", "SLEEPING", "IDLE", "INITIALISING"):
            next_state = "STANDBY"
        else:
            next_state = "LISTENING"
        self._apply_state(next_state)
        self._log.append_log(f"SYS: [PTT] PTT_END muted={self._muted}")

    def _end_ptt(self, source: str | None = None, force: bool = False) -> bool:
        transitioned, prior_muted, prior_state = self._ptt.stop(source=source, force=force)
        if not transitioned:
            return False
        # When tail grace is active, prior_muted is None and _on_ptt_complete_ui
        # runs once the tail timer expires. When force=True or tail=0, finalize now.
        if prior_muted is not None or force:
            self._on_ptt_complete_ui(prior_muted, prior_state)
        return True

    def _force_end_ptt(self) -> None:
        if self._ptt_active or self._ptt.active:
            self._end_ptt(force=True)

    def _set_muted(self, muted: bool) -> None:
        if muted == self._muted:
            return
        self._muted = muted
        self.hud.muted = self._muted
        self._style_mute_btn()
        if self._muted:
            self._apply_state("MUTED")
            self._log.append_log("SYS: Microphone muted.")
        else:
            self._apply_state("LISTENING")
            self._log.append_log("SYS: Microphone active.")

    def _toggle_mute(self) -> None:
        self._set_muted(not self._muted)

    def _style_mute_btn(self) -> None:
        if self._muted:
            self._mute_btn.setText("🔇 MIC MUTED")
            self._mute_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "muted", radius=5, padding="0 6px"))
        else:
            self._mute_btn.setText("🎙 MIC ACTIVE")
            self._mute_btn.setStyleSheet(build_button_stylesheet(_ACTIVE_THEME, "success", radius=5, padding="0 6px"))

    def _send(self) -> None:
        txt = self._input.text().strip()
        if not txt:
            return
        self._input.clear()
        self._log.append_log(f"You: {txt}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(txt,), daemon=True).start()

    def _apply_state(self, state: str) -> None:
        norm = (state or "").strip().upper()
        # Keep [ PTT ] locked visually while the user is holding PTT.
        if self._ptt_active and norm != "PTT":
            return
        self._raw_state = state
        speaking = norm == "SPEAKING"
        self.hud.set_state(state, muted=self._muted, speaking=speaking)
        self._waveform_bar.set_state(state, muted=self._muted, speaking=speaking)

        badge = get_state_badge(state, muted=self._muted, speaking=speaking, theme=_ACTIVE_THEME)
        self._header_badge.setText(badge["bracketed"])
        self._header_badge.setStyleSheet(build_chip_stylesheet(badge, radius=4))
        if self._island is not None:
            self._island.set_state(state, muted=self._muted, speaking=speaking)

    def _check_config(self) -> bool:
        try:
            from memory.config_manager import needs_first_time_setup

            return not needs_first_time_setup()
        except Exception:
            if not API_FILE.exists():
                return False
            try:
                d = json.loads(API_FILE.read_text(encoding="utf-8"))
                return bool(d.get("gemini_api_key"))
            except Exception:
                return False

    def _show_setup(self) -> None:
        ov = SetupOverlay(self.centralWidget())
        cw = self.centralWidget()
        ow, oh = 470, 445
        ov.setGeometry((cw.width() - ow) // 2, (cw.height() - oh) // 2, ow, oh)
        ov.done.connect(self._on_setup_done)
        ov.show()
        ov.raise_()
        self._overlay = ov

    def apply_theme(self, theme: dict[str, str]) -> None:
        """Refresh all MainWindow chrome and controls when theme/accent changes live."""
        cw = self.centralWidget()
        if cw is not None:
            cw.setStyleSheet(build_window_stylesheet(theme))
        hdr = self.findChild(QWidget, "NeuronHeader")
        if hdr is not None:
            hdr.setStyleSheet(
                f"QWidget#NeuronHeader {{ background: {theme['DARK']}; border-bottom: 1px solid {theme['BORDER_B']}; }}"
            )
        bar = self.findChild(QWidget, "NeuronUtilityBar")
        if bar is not None:
            bar.setStyleSheet(
                f"QWidget#NeuronUtilityBar {{ background: {theme['DARK']}; border-top: 1px solid {theme['BORDER']}; }}"
            )
            util_css = build_button_stylesheet(theme, "utility", radius=4, padding="0 6px")
            for btn in bar.findChildren(QPushButton):
                if btn not in (
                    getattr(self, "_util_brief_btn", None),
                    getattr(self, "_util_autostart_btn", None),
                    getattr(self, "_util_island_btn", None),
                    getattr(self, "_util_wake_btn", None),
                    getattr(self, "_util_theme_btn", None),
                    getattr(self, "_util_motion_btn", None),
                ):
                    btn.setStyleSheet(util_css)
        if hasattr(self, "_drawer_btn"):
            self._drawer_btn.setStyleSheet(build_button_stylesheet(theme, "utility", radius=6, padding="0"))
        if hasattr(self, "_title_lbl"):
            self._title_lbl.setStyleSheet(f"color: {theme['WHITE']}; background: transparent; letter-spacing: 2px;")
        if hasattr(self, "_sub_lbl"):
            self._sub_lbl.setStyleSheet(f"color: {theme['PRI']}; background: transparent; letter-spacing: 1px;")
        if hasattr(self, "_clock_lbl"):
            self._clock_lbl.setStyleSheet(f"color: {theme['PRI']}; background: transparent;")
        if hasattr(self, "_date_lbl"):
            self._date_lbl.setStyleSheet(f"color: {theme['TEXT_DIM']}; background: transparent;")
        if hasattr(self, "_input"):
            self._input.setStyleSheet(build_input_stylesheet(theme, radius=5))
        if hasattr(self, "_send_btn"):
            self._send_btn.setStyleSheet(build_button_stylesheet(theme, "primary", radius=5, padding="0"))
        if hasattr(self, "_interrupt_btn"):
            self._interrupt_btn.setStyleSheet(build_button_stylesheet(theme, "danger", radius=5, padding="0 6px"))
        if hasattr(self, "_ptt_btn"):
            self._ptt_btn.set_ptt_active(self._ptt_active, theme)
        if hasattr(self, "_mute_btn"):
            self._style_mute_btn()
        if hasattr(self, "_content_panel"):
            self._content_panel.setStyleSheet(build_panel_stylesheet(theme, object_name="ContentPanel", radius=8))
        if hasattr(self, "_content_display"):
            self._content_display.setStyleSheet(
                f"QTextEdit {{ background: {theme['BG']}; color: {theme['TEXT']}; border: 1px solid {theme['BORDER']}; "
                f"border-radius: 4px; padding: 6px 8px; selection-background-color: {theme['PRI_GHO']}; }} "
                f"{build_scrollbar_stylesheet(theme, width=6)}"
            )
        if hasattr(self, "_raw_state"):
            self._apply_state(self._raw_state)
        self._update_autostart_btn(self._check_autostart())
        try:
            from memory.config_manager import get_brief_enabled as _gbe

            self._update_brief_btn(_gbe())
        except Exception:
            pass
        if hasattr(self, "_wake_enabled"):
            self._update_wake_btn(self._wake_enabled)
        if hasattr(self, "_island_enabled"):
            self._update_island_btn(self._island_enabled)
        self._update_theme_btn(theme.get("NAME", "neuron"))
        if self._island is not None:
            self._island.apply_theme(theme)

    def _on_setup_done(self, key: str, os_name: str, owner_name: str = "User") -> None:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        existing = _read_full_config()
        clean_owner = (owner_name or "User").strip() or "User"
        existing["gemini_api_key"] = key.strip()
        existing["os_system"] = os_name
        existing["user_name"] = clean_owner
        existing.setdefault("assistant_name", "VISION")
        API_FILE.write_text(json.dumps(existing, indent=4), encoding="utf-8")
        self._ready = True
        if self._overlay:
            self._overlay.hide()
            self._overlay = None
        self._update_footer_owner(clean_owner)
        if callable(self.on_identity_updated):
            try:
                self.on_identity_updated(existing.get("assistant_name", "VISION") or "VISION", clean_owner)
            except Exception:
                pass
        self._apply_state("LISTENING")
        self._assistant_name = existing.get("assistant_name", "VISION") or "VISION"
        self._log.append_log(
            f"SYS: Initialised. OS={os_name.upper()}. Owner={clean_owner}. {self._assistant_name} online."
        )


class _RootShim:
    def __init__(self, app: QApplication):
        self._app = app

    def mainloop(self) -> None:
        self._app.exec()

    def protocol(self, *_) -> None:
        pass


class VISIONUI:
    """Thread-safe public UI facade imported by main.py, actions/, and plugins/."""

    def __init__(self, face_path: str, size=None):
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._app.setStyle("Fusion")
        self._win = MainWindow(face_path)
        self._win._ui_facade = self
        self._win.show()
        self.root = _RootShim(self._app)

    @property
    def muted(self) -> bool:
        return self._win._muted

    @muted.setter
    def muted(self, v: bool) -> None:
        desired = bool(v)
        if desired != self._win._muted:
            if QThread.currentThread() == self._win.thread():
                self._win._set_muted(desired)
            else:
                self._win._mute_sig.emit(desired)

    @property
    def current_file(self) -> str | None:
        return self._win._drop_zone.current_file()

    @property
    def clipboard_history(self):
        return self._win._clipboard_history

    @property
    def on_text_command(self):
        return self._win.on_text_command

    @on_text_command.setter
    def on_text_command(self, cb) -> None:
        self._win.on_text_command = cb

    @property
    def on_remote_clicked(self):
        return self._win.on_remote_clicked

    @on_remote_clicked.setter
    def on_remote_clicked(self, cb) -> None:
        self._win.on_remote_clicked = cb

    @property
    def on_interrupt(self):
        return self._win.on_interrupt

    @on_interrupt.setter
    def on_interrupt(self, cb) -> None:
        self._win.on_interrupt = cb

    @property
    def on_ptt_start(self):
        return self._win.on_ptt_start

    @on_ptt_start.setter
    def on_ptt_start(self, cb) -> None:
        self._win.on_ptt_start = cb

    @property
    def on_ptt_tail(self):
        return self._win.on_ptt_tail

    @on_ptt_tail.setter
    def on_ptt_tail(self, cb) -> None:
        self._win.on_ptt_tail = cb

    @property
    def on_ptt_finalize(self):
        return self._win.on_ptt_finalize

    @on_ptt_finalize.setter
    def on_ptt_finalize(self, cb) -> None:
        self._win.on_ptt_finalize = cb

    @property
    def on_ptt_end(self):
        return self._win.on_ptt_end

    @on_ptt_end.setter
    def on_ptt_end(self, cb) -> None:
        self._win.on_ptt_end = cb

    @property
    def on_wake_suppress(self):
        return self._win.on_wake_suppress

    @on_wake_suppress.setter
    def on_wake_suppress(self, cb) -> None:
        self._win.on_wake_suppress = cb

    @property
    def ptt_active(self) -> bool:
        return self._win._ptt_active

    @property
    def on_wake_toggle(self):
        return self._win.on_wake_toggle

    @on_wake_toggle.setter
    def on_wake_toggle(self, cb) -> None:
        self._win.on_wake_toggle = cb

    @property
    def wake_enabled(self) -> bool:
        return self._win._wake_enabled

    @property
    def dynamic_island_enabled(self) -> bool:
        return self._win._island_enabled

    def toggle_dynamic_island(self) -> None:
        self._win._toggle_dynamic_island()

    def trigger_wake_flash(self) -> None:
        """Thread-safe: show subtle [ WAKE ] HUD pulse (never overrides active PTT)."""
        self._win.trigger_wake_flash()

    @property
    def get_plugins(self):
        return self._win.get_plugins

    @get_plugins.setter
    def get_plugins(self, cb) -> None:
        self._win.get_plugins = cb

    def notify_phone_connected(self) -> None:
        self._win.notify_phone_connected()

    def set_state(self, state: str) -> None:
        self._win._state_sig.emit(state)

    def write_log(self, text: str) -> None:
        self._win._log_sig.emit(text)

    def wait_for_api_key(self) -> None:
        while not self._win._ready:
            time.sleep(0.1)

    def show_content(self, title: str, text: str) -> None:
        """Thread-safe: display content in the collapsible panel below the HUD."""
        self._win._content_sig.emit(title[:48], text[:4000])

    def prompt_reconfig(self) -> None:
        """Thread-safe: show the API key setup overlay (e.g., after an auth error)."""
        self._win._ready = False
        self._win._reconfig_sig.emit()

    def show_camera_frame(self, img_bytes: bytes) -> None:
        """Thread-safe: show a webcam frame in the floating preview overlay."""
        self._win._camera_sig.emit(img_bytes)

    def start_camera_stream(self) -> None:
        """Thread-safe: start live camera feed in the center stage."""
        self._win.start_camera_stream()

    def stop_camera_stream(self) -> None:
        """Thread-safe: stop the live camera feed."""
        self._win.stop_camera_stream()

    @property
    def assistant_name(self) -> str:
        return self._win._assistant_name

    def start_speaking(self) -> None:
        self.set_state("SPEAKING")

    def stop_speaking(self) -> None:
        if not self.muted:
            self.set_state("LISTENING")

    def set_theme(self, theme_name: str, persist: bool = True) -> bool:
        """Switch the active HUD theme preset ('neuron', 'holo-amber', 'arc-cyan')."""
        return self._win.set_theme(theme_name, persist=persist)

    def set_audio_level(self, rms: float) -> None:
        """Thread-safe audio RMS update (0.0..1.0) for the reactor and waveform bar."""
        self._win.set_audio_level(rms)

    def trigger_ptt_press(self) -> None:
        """Thread-safe: begin Push-to-Talk (e.g., from global minimized hotkey)."""
        self._win._ptt_sig.emit(True)

    def trigger_ptt_release(self) -> None:
        """Thread-safe: release Push-to-Talk with tail grace."""
        self._win._ptt_sig.emit(False)

    def set_global_ptt_hint(self, binding_display: str) -> None:
        """Display the active global PTT hotkey binding in the HUD tooltip."""
        self._win.set_global_ptt_hint(binding_display)

    def set_island_mode(self, mode: str) -> str:
        """Thread-safe switch of Dynamic Island size between 'small', 'medium', and 'large'."""
        norm = (mode or "medium").strip().lower()
        if norm not in ("small", "medium", "large"):
            norm = "medium"
        from PyQt6.QtCore import QThread

        app = QApplication.instance()
        if app is None or QThread.currentThread() == app.thread():
            return self._win._apply_island_mode_slot(norm)
        self._win._island_mode_sig.emit(norm)
        return norm

    def show_island_toast(self, text: str) -> None:
        """Thread-safe status snippet update on the Dynamic Island."""
        if self._win._island is not None:
            self._win._island.show_toast_threadsafe(text)

    def refresh_task_history(self) -> None:
        """Thread-safe refresh of the TASKS panel with latest persisted Task History entries."""
        self._win._task_history_sig.emit()

    def set_ambient_player(self, player_obj) -> None:
        """Attach the AmbientAudioPlayer so HUD/Island toggles control it."""
        self._win._ambient_player = player_obj

    def open_work_modes(self) -> None:
        """Thread-safe open of the Work Modes & Routines editor dialog."""
        from PyQt6.QtCore import QThread

        app = QApplication.instance()
        if app is None or QThread.currentThread() == app.thread():
            self._win._open_work_modes()
        else:
            self._win._work_modes_open_sig.emit()
