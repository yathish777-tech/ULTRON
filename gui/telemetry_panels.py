"""
Telemetry panels and background system metrics collector for the VISION Neuron HUD.

Provides:
- SystemMetricsCollector: thread-safe daemon polling CPU, Memory, Disk, GPU, Temp,
  Network throughput + rolling sparkline history, uptime, process count, and open windows.
- NeuronPanelCard: translucent card container with 1px hairline border.
- CircularGaugeWidget: QPainter circular telemetry gauge (CPU, MEM, GPU, DISK).
- WindowsPanelWidget: compact open-windows list with graceful fallback.
- NetworkSparklineWidget: live network throughput sparkline + RX/TX readouts.
- TasksPanelWidget: background tasks / routines panel with clean idle state.
"""
from __future__ import annotations

from collections import deque
import ctypes
from pathlib import Path
import platform
import threading
import time
from typing import Any

import psutil
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .neuron_theme import (
    NEURON_THEME,
    build_gauge_palette,
    build_panel_stylesheet,
    mono_font,
    qcol,
    ui_font,
)

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

# Windows GPU via NVML DLL (zero subprocess, zero console window)
_nvml_lib: Any = None
_nvml_ok: bool | None = None  # None=untested, True=works, False=unavailable

_IGNORED_WINDOW_TITLES = {
    "Program Manager",
    "Windows Input Experience",
    "Microsoft Text Input Application",
    "Default IME",
    "MSCTFIME UI",
    "NVIDIA GeForce Overlay",
}


def _nvml_gpu_windows() -> float:
    """Return NVIDIA GPU utilization % via nvml.dll without spawning subprocesses."""
    global _nvml_lib, _nvml_ok
    if _nvml_ok is False:
        return -1.0
    try:
        class _Util(ctypes.Structure):
            _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

        if _nvml_lib is None:
            for dll_name in ("nvml", r"C:\Windows\System32\nvml.dll"):
                try:
                    lib = ctypes.WinDLL(dll_name)
                    lib.nvmlInit_v2()
                    _nvml_lib = lib
                    break
                except Exception:
                    continue

        if _nvml_lib is None:
            import pynvml  # type: ignore

            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            _nvml_ok = True
            return float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)

        dev = ctypes.c_void_p()
        _nvml_lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
        util = _Util()
        _nvml_lib.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(util))
        _nvml_ok = True
        return float(util.gpu)
    except Exception:
        _nvml_ok = False
        return -1.0


def _probe_open_windows(max_items: int = 12) -> list[str] | None:
    """
    Collect visible non-empty window titles cleanly.
    Returns None if window enumeration is unavailable in this environment.
    """
    try:
        import pygetwindow as gw  # type: ignore

        seen: set[str] = set()
        titles: list[str] = []
        for win in gw.getAllWindows():
            title = (getattr(win, "title", "") or "").strip()
            if not title or title in _IGNORED_WINDOW_TITLES:
                continue
            visible = getattr(win, "visible", True)
            width = getattr(win, "width", 100)
            height = getattr(win, "height", 100)
            if not visible or width <= 40 or height <= 40:
                continue
            if title not in seen:
                seen.add(title)
                titles.append(title)
                if len(titles) >= max_items:
                    break
        return titles
    except Exception:
        pass

    if _OS == "Windows":
        try:
            user32 = ctypes.windll.user32
            titles_w: list[str] = []
            seen_w: set[str] = set()
            enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

            def _cb(hwnd, _lparam):
                if user32.IsWindowVisible(hwnd):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buf, length + 1)
                        title = buf.value.strip()
                        if title and title not in _IGNORED_WINDOW_TITLES and title not in seen_w:
                            seen_w.add(title)
                            titles_w.append(title)
                return len(titles_w) < max_items

            user32.EnumWindows(enum_proc_type(_cb), 0)
            return titles_w
        except Exception:
            return None

    return None


class SystemMetricsCollector:
    """Thread-safe daemon collecting CPU, memory, disk, GPU, temp, network, and windows."""

    def __init__(self, disk_path: str | None = None, history_len: int = 36):
        self.cpu = 0.0
        self.mem = 0.0
        self.disk = 0.0
        self.net = 0.0         # combined MB/s
        self.net_rx_kbps = 0.0
        self.net_tx_kbps = 0.0
        self.gpu = -1.0
        self.tmp = -1.0
        self.uptime_hm = (0, 0)
        self.proc_count = 0
        self.windows: list[str] | None = []

        self._disk_path = disk_path or (Path.home().anchor or "/")
        self._net_history: deque[float] = deque([0.0] * history_len, maxlen=history_len)
        self._net_rx_history: deque[float] = deque([0.0] * 40, maxlen=40)
        self._net_tx_history: deque[float] = deque([0.0] * 40, maxlen=40)
        self._lock = threading.Lock()
        self._last_net = self._safe_net_io()
        self._last_net_t = time.monotonic()
        self._tick = 0
        self._running = True

        # Prime non-blocking CPU percent once.
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

        t = threading.Thread(target=self._loop, daemon=True, name="neuron-metrics")
        t.start()

    @staticmethod
    def _safe_net_io():
        try:
            return psutil.net_io_counters()
        except Exception:
            return None

    def _loop(self) -> None:
        while self._running:
            try:
                self._update()
            except Exception:
                pass
            time.sleep(1.5)

    def _update(self) -> None:
        self._tick += 1
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory().percent

        try:
            disk = psutil.disk_usage(self._disk_path).percent
        except Exception:
            disk = 0.0

        nc = self._safe_net_io()
        now = time.monotonic()
        dt = now - self._last_net_t
        if nc is not None and self._last_net is not None and dt > 0:
            tx_bps = max(0.0, (nc.bytes_sent - self._last_net.bytes_sent) / dt)
            rx_bps = max(0.0, (nc.bytes_recv - self._last_net.bytes_recv) / dt)
            net_mbps = (tx_bps + rx_bps) / (1024.0 * 1024.0)
            rx_kbps = rx_bps / 1024.0
            tx_kbps = tx_bps / 1024.0
        else:
            net_mbps = 0.0
            rx_kbps = 0.0
            tx_kbps = 0.0
        self._last_net = nc
        self._last_net_t = now

        gpu = self._get_gpu()
        tmp = self._get_temp()

        try:
            elapsed = max(0.0, time.time() - psutil.boot_time())
            up_h = int(elapsed // 3600)
            up_m = int((elapsed % 3600) // 60)
        except Exception:
            up_h, up_m = 0, 0

        try:
            proc_count = len(psutil.pids())
        except Exception:
            proc_count = 0

        # Refresh window list every second cycle (~3s) to keep polling ultra-light.
        windows_val = self.windows
        if self._tick == 1 or self._tick % 2 == 0:
            windows_val = _probe_open_windows()

        with self._lock:
            self.cpu = float(cpu)
            self.mem = float(mem)
            self.disk = float(disk)
            self.net = float(net_mbps)
            self.net_rx_kbps = float(rx_kbps)
            self.net_tx_kbps = float(tx_kbps)
            self._net_history.append(float(rx_kbps + tx_kbps))
            self._net_rx_history.append(float(rx_kbps))
            self._net_tx_history.append(float(tx_kbps))
            self.gpu = float(gpu)
            self.tmp = float(tmp)
            self.uptime_hm = (up_h, up_m)
            self.proc_count = proc_count
            self.windows = windows_val

    def _get_gpu(self) -> float:
        try:
            import pynvml  # type: ignore

            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            return float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)
        except Exception:
            pass

        if _OS == "Windows":
            return _nvml_gpu_windows()

        try:
            lib_name = "libnvidia-ml.so.1" if _OS == "Linux" else "libnvidia-ml.dylib"

            class _Util(ctypes.Structure):
                _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

            nv = ctypes.CDLL(lib_name)
            nv.nvmlInit_v2()
            dev = ctypes.c_void_p()
            nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
            u = _Util()
            nv.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(u))
            return float(u.gpu)
        except Exception:
            pass

        return -1.0

    def _get_temp(self) -> float:
        try:
            temps = psutil.sensors_temperatures()
            for name in (
                "coretemp",
                "k10temp",
                "cpu_thermal",
                "acpitz",
                "cpu-thermal",
                "zenpower",
                "it8688",
            ):
                if name in temps and temps[name]:
                    return float(temps[name][0].current)
            for entries in temps.values():
                if entries:
                    return float(entries[0].current)
        except Exception:
            pass

        if _OS == "Windows":
            try:
                import wmi  # type: ignore

                w = wmi.WMI(namespace="root/wmi")
                tz = w.MSAcpi_ThermalZoneTemperature()
                if tz:
                    return float((tz[0].CurrentTemperature / 10.0) - 273.15)
            except Exception:
                pass

        return -1.0

    def snapshot(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of all latest system telemetry."""
        with self._lock:
            return {
                "cpu":         self.cpu,
                "mem":         self.mem,
                "disk":        self.disk,
                "net":         self.net,
                "net_rx_kbps": self.net_rx_kbps,
                "net_tx_kbps": self.net_tx_kbps,
                "net_history": list(self._net_history),
                "net_rx_history": list(self._net_rx_history),
                "net_tx_history": list(self._net_tx_history),
                "gpu":         self.gpu,
                "tmp":         self.tmp,
                "uptime_hm":   self.uptime_hm,
                "proc_count":  self.proc_count,
                "windows":     list(self.windows) if self.windows is not None else None,
            }


class NeuronPanelCard(QFrame):
    """Translucent HUD card container with 1px hairline border and section header."""

    def __init__(
        self,
        title: str,
        meta: str = "",
        theme: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._theme = dict(theme or NEURON_THEME)
        self._card_obj = f"NeuronCard_{title.replace(' ', '_')}"
        self.setObjectName(self._card_obj)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        hdr_row = QHBoxLayout()
        hdr_row.setContentsMargins(0, 0, 0, 0)
        hdr_row.setSpacing(6)

        self._dot_lbl = QLabel("◈")
        self._dot_lbl.setFont(mono_font(8, bold=True))
        hdr_row.addWidget(self._dot_lbl)

        self._title_lbl = QLabel(title.upper())
        self._title_lbl.setFont(ui_font(8, bold=True))
        hdr_row.addWidget(self._title_lbl)
        hdr_row.addStretch()

        self._meta_lbl = QLabel(meta)
        self._meta_lbl.setFont(mono_font(7, bold=True))
        self._meta_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hdr_row.addWidget(self._meta_lbl)

        root.addLayout(hdr_row)

        self._sep = QFrame()
        self._sep.setFrameShape(QFrame.Shape.HLine)
        self._sep.setFixedHeight(1)
        root.addWidget(self._sep)

        self.body_layout = QVBoxLayout()
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(4)
        root.addLayout(self.body_layout)

        self.apply_theme(self._theme)

    def set_meta(self, text: str, color: str | None = None) -> None:
        self._meta_lbl.setText(text)
        col = color or self._theme["PRI_DIM"]
        self._meta_lbl.setStyleSheet(f"color: {col}; background: transparent; border: none;")

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.setStyleSheet(
            f"QFrame#{self._card_obj}, QWidget#{self._card_obj} {{"
            f"  background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 {theme['PANEL2_SURFACE']}, stop:1 {theme['PANEL_SURFACE']});"
            f"  border: 1px solid {theme['BORDER']};"
            f"  border-radius: 12px;"
            f"}}"
        )
        self._dot_lbl.setStyleSheet(f"color: {theme['PRI']}; background: transparent; border: none;")
        self._title_lbl.setStyleSheet(
            f"color: {theme['TEXT_MED']}; background: transparent; border: none; letter-spacing: 1px;"
        )
        self._meta_lbl.setStyleSheet(
            f"color: {theme['PRI']}; background: transparent; border: none;"
        )
        self._sep.setStyleSheet(f"background: {theme['BORDER']}; border: none;")


class CircularGaugeWidget(QWidget):
    """QPainter larger glass circular telemetry gauge with smooth gradient strokes."""

    def __init__(
        self,
        label: str,
        accent_key: str = "PRI",
        theme: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._label = label.upper()
        self._accent_key = accent_key
        self._theme = dict(theme or NEURON_THEME)
        self._value = 0.0
        self._text = "0%"
        self._available = True
        self.setMinimumSize(88, 90)
        self.setFixedHeight(92)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.update()

    def set_value(self, pct: float, text: str | None = None, available: bool = True) -> None:
        self._available = available
        self._value = max(0.0, min(100.0, float(pct))) if available else 0.0
        self._text = text if text is not None else (f"{self._value:.0f}%" if available else "N/A")
        self.setToolTip(f"{self._label}: {self._text}")
        self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        t = self._theme
        accent_override = t.get(self._accent_key, t["PRI"])
        pal = build_gauge_palette(
            t,
            self._value if self._available else -1.0,
            accent_override=accent_override,
        )

        # Glass inner card (10px radius)
        card_g = QLinearGradient(0, 0, 0, h)
        card_g.setColorAt(0.0, qcol(t["PANEL2"], 215))
        card_g.setColorAt(1.0, qcol(t["PANEL"], 228))
        p.setBrush(QBrush(card_g))
        p.setPen(QPen(qcol(pal["border"], 190), 1))
        p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 10, 10)

        dia = min(w - 20, h - 20)
        cx = w / 2.0
        cy = (h / 2.0) - 3.0
        r = dia / 2.0
        arc_rect = QRectF(cx - r, cy - r, dia, dia)

        start_deg = 225 * 16
        full_span = -270 * 16

        track_pen = QPen(qcol(pal["track"]), 6.0)
        track_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(track_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(arc_rect, start_deg, full_span)

        if self._available and self._value > 0.5:
            span = int(full_span * (self._value / 100.0))
            glow_pen = QPen(qcol(pal["arc"], 48), 10.0)
            glow_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(glow_pen)
            p.drawArc(arc_rect, start_deg, span)

            arc_grad = QLinearGradient(cx - r, cy + r, cx + r, cy - r)
            arc_grad.setColorAt(0.0, qcol(t.get("SYNAPSE", "#2563eb")))
            arc_grad.setColorAt(1.0, qcol(pal["arc"]))
            val_pen = QPen(QBrush(arc_grad), 5.6)
            val_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(val_pen)
            p.drawArc(arc_rect, start_deg, span)

        p.setFont(mono_font(10, bold=True))
        p.setPen(QPen(qcol(pal["value"] if self._available else pal["label"]), 1))
        p.drawText(
            QRectF(cx - r, cy - 11, dia, 22),
            Qt.AlignmentFlag.AlignCenter,
            self._text,
        )

        p.setFont(ui_font(8, bold=True))
        p.setPen(QPen(qcol(t["TEXT_MED"] if self._available else pal["label"]), 1))
        p.drawText(
            QRectF(0, h - 20, w, 16),
            Qt.AlignmentFlag.AlignCenter,
            self._label,
        )


class SystemsPanelWidget(NeuronPanelCard):
    """SYSTEMS panel hosting circular CPU, MEM, GPU, DISK gauges and host summary."""

    def __init__(self, theme: dict[str, str] | None = None, parent: QWidget | None = None):
        super().__init__("SYSTEMS", meta="ONLINE", theme=theme, parent=parent)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)

        self.gauge_cpu = CircularGaugeWidget("CPU", "PRI", theme=self._theme)
        self.gauge_mem = CircularGaugeWidget("MEM", "ACC2", theme=self._theme)
        self.gauge_gpu = CircularGaugeWidget("GPU", "ACC", theme=self._theme)
        self.gauge_disk = CircularGaugeWidget("DISK", "GREEN", theme=self._theme)

        grid.addWidget(self.gauge_cpu, 0, 0)
        grid.addWidget(self.gauge_mem, 0, 1)
        grid.addWidget(self.gauge_gpu, 1, 0)
        grid.addWidget(self.gauge_disk, 1, 1)
        self.body_layout.addLayout(grid)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(2, 2, 2, 0)
        meta_row.setSpacing(6)

        self._uptime_lbl = QLabel("UP --:--")
        self._uptime_lbl.setFont(mono_font(7, bold=True))
        self._proc_lbl = QLabel("PROC --")
        self._proc_lbl.setFont(mono_font(7))
        self._tmp_lbl = QLabel("TMP N/A")
        self._tmp_lbl.setFont(mono_font(7))

        meta_row.addWidget(self._uptime_lbl)
        meta_row.addStretch()
        meta_row.addWidget(self._proc_lbl)
        meta_row.addStretch()
        meta_row.addWidget(self._tmp_lbl)
        self.body_layout.addLayout(meta_row)

        self.apply_theme(self._theme)

    def update_metrics(self, snap: dict[str, Any]) -> None:
        cpu = float(snap.get("cpu", 0.0))
        mem = float(snap.get("mem", 0.0))
        gpu = float(snap.get("gpu", -1.0))
        disk = float(snap.get("disk", 0.0))
        tmp = float(snap.get("tmp", -1.0))
        up_h, up_m = snap.get("uptime_hm", (0, 0))
        procs = int(snap.get("proc_count", 0))

        self.gauge_cpu.set_value(cpu, f"{cpu:.0f}%", available=True)
        self.gauge_mem.set_value(mem, f"{mem:.0f}%", available=True)
        if gpu >= 0:
            self.gauge_gpu.set_value(gpu, f"{gpu:.0f}%", available=True)
        else:
            self.gauge_gpu.set_value(0.0, "N/A", available=False)
        self.gauge_disk.set_value(disk, f"{disk:.0f}%", available=True)

        self._uptime_lbl.setText(f"UP {up_h:02d}:{up_m:02d}")
        self._proc_lbl.setText(f"PROC {procs}" if procs > 0 else "PROC --")
        self._tmp_lbl.setText(f"TMP {tmp:.0f}°C" if tmp >= 0 else "TMP N/A")

    def apply_theme(self, theme: dict[str, str]) -> None:
        super().apply_theme(theme)
        self.set_meta("ONLINE", theme["GREEN"])
        if hasattr(self, "gauge_cpu"):
            for g in (self.gauge_cpu, self.gauge_mem, self.gauge_gpu, self.gauge_disk):
                g.apply_theme(theme)
            self._uptime_lbl.setStyleSheet(f"color: {theme['GREEN']}; background: transparent; border: none;")
            self._proc_lbl.setStyleSheet(f"color: {theme['TEXT_MED']}; background: transparent; border: none;")
            self._tmp_lbl.setStyleSheet(f"color: {theme['TEXT_DIM']}; background: transparent; border: none;")


class WindowsPanelWidget(NeuronPanelCard):
    """WINDOWS panel showing a compact list of currently open application windows."""

    _MAX_ROWS = 5

    def __init__(self, theme: dict[str, str] | None = None, parent: QWidget | None = None):
        super().__init__("WINDOWS", meta="0", theme=theme, parent=parent)
        self._rows: list[QLabel] = []
        for _ in range(self._MAX_ROWS):
            lbl = QLabel("")
            lbl.setFont(mono_font(7))
            lbl.setWordWrap(False)
            lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            lbl.hide()
            self.body_layout.addWidget(lbl)
            self._rows.append(lbl)

        self._fallback_lbl = QLabel("Scanning active windows…")
        self._fallback_lbl.setFont(mono_font(7))
        self._fallback_lbl.setWordWrap(True)
        self.body_layout.addWidget(self._fallback_lbl)
        self._more_lbl = QLabel("")
        self._more_lbl.setFont(mono_font(7))
        self._more_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._more_lbl.hide()
        self.body_layout.addWidget(self._more_lbl)

        self.apply_theme(self._theme)

    def update_windows(self, titles: list[str] | None) -> None:
        if titles is None:
            for r in self._rows:
                r.hide()
            self._more_lbl.hide()
            self._fallback_lbl.setText("Window telemetry unavailable")
            self._fallback_lbl.show()
            self.set_meta("N/A", self._theme["TEXT_DIM"])
            return

        if not titles:
            for r in self._rows:
                r.hide()
            self._more_lbl.hide()
            self._fallback_lbl.setText("No active windows detected")
            self._fallback_lbl.show()
            self.set_meta("0 OPEN", self._theme["TEXT_DIM"])
            return

        self._fallback_lbl.hide()
        shown = titles[: self._MAX_ROWS]
        for idx, lbl in enumerate(self._rows):
            if idx < len(shown):
                raw = shown[idx]
                clipped = raw if len(raw) <= 25 else raw[:22] + "…"
                lbl.setText(f"▸ {clipped}")
                lbl.setToolTip(raw)
                lbl.show()
            else:
                lbl.hide()

        extra = len(titles) - len(shown)
        if extra > 0:
            self._more_lbl.setText(f"+{extra} more window{'s' if extra != 1 else ''}")
            self._more_lbl.show()
        else:
            self._more_lbl.hide()

        self.set_meta(f"{len(titles)} OPEN", self._theme["PRI"])

    def apply_theme(self, theme: dict[str, str]) -> None:
        super().apply_theme(theme)
        if hasattr(self, "_rows"):
            for r in self._rows:
                r.setStyleSheet(f"color: {theme['TEXT']}; background: transparent; border: none;")
            self._fallback_lbl.setStyleSheet(f"color: {theme['TEXT_DIM']}; background: transparent; border: none;")
            self._more_lbl.setStyleSheet(f"color: {theme['TEXT_DIM']}; background: transparent; border: none;")


class _SparklineCanvas(QWidget):
    """QPainter dual smooth area graph for download (cyan) & upload (amber) 60s history."""

    def __init__(self, theme: dict[str, str], parent: QWidget | None = None):
        super().__init__(parent)
        self._theme = dict(theme)
        self._rx_samples: list[float] = [0.0] * 40
        self._tx_samples: list[float] = [0.0] * 40
        self.setFixedHeight(52)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_samples(self, samples: list[float]) -> None:
        self._rx_samples = list(samples) if samples else [0.0] * 40
        self._tx_samples = [0.0] * len(self._rx_samples)
        self.update()

    def set_dual_samples(self, rx: list[float], tx: list[float]) -> None:
        self._rx_samples = list(rx) if rx else [0.0] * 40
        self._tx_samples = list(tx) if tx else [0.0] * len(self._rx_samples)
        self.update()

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.update()

    def _draw_series(
        self,
        p: QPainter,
        data: list[float],
        peak: float,
        color_hex: str,
        pad_x: float,
        pad_y: float,
        w: float,
        h: float,
        fill_alpha: int,
    ) -> None:
        if len(data) < 2:
            return
        usable_w = max(1.0, w - pad_x * 2)
        usable_h = max(1.0, h - pad_y * 2)
        n = len(data)
        pts = [
            QPointF(
                pad_x + (i / (n - 1)) * usable_w,
                (h - pad_y) - min(1.0, max(0.0, val / peak)) * usable_h,
            )
            for i, val in enumerate(data)
        ]
        line_path = QPainterPath(pts[0])
        for i in range(1, n):
            prev, cur = pts[i - 1], pts[i]
            mx = (prev.x() + cur.x()) * 0.5
            line_path.quadTo(prev, QPointF(mx, (prev.y() + cur.y()) * 0.5))
        line_path.lineTo(pts[-1])

        fill_path = QPainterPath(line_path)
        fill_path.lineTo(QPointF(pts[-1].x(), h - 2))
        fill_path.lineTo(QPointF(pts[0].x(), h - 2))
        fill_path.closeSubpath()

        grad = QLinearGradient(0, pad_y, 0, h)
        grad.setColorAt(0.0, qcol(color_hex, fill_alpha))
        grad.setColorAt(1.0, qcol(color_hex, 6))
        p.fillPath(fill_path, QBrush(grad))
        p.setPen(QPen(qcol(color_hex), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line_path)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        t = self._theme

        p.setBrush(QBrush(qcol(t["PANEL2"], 185)))
        p.setPen(QPen(qcol(t["BORDER"]), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 4, 4)

        p.setPen(QPen(qcol(t["GRID"], 170), 1))
        for frac in (0.33, 0.66):
            y = h * frac
            p.drawLine(QPointF(2, y), QPointF(w - 2, y))

        raw_peak = max(
            max(self._rx_samples) if self._rx_samples else 0.0,
            max(self._tx_samples) if self._tx_samples else 0.0,
        )
        peak = max(raw_peak, 16.0)
        # Upload (yellow) behind download (blue) in holo-amber, else cyan/amber
        rx_col = "#3b82f6" if t.get("NAME") == "holo-amber" else "#22d3ee"
        tx_col = "#facc15" if t.get("NAME") == "holo-amber" else "#f59e0b"
        self._draw_series(p, self._tx_samples, peak, tx_col, 4.0, 6.0, w, h, 64)
        self._draw_series(p, self._rx_samples, peak, rx_col, 4.0, 6.0, w, h, 86)

        pk_lbl = f"PK {raw_peak / 1024.0:.1f}M" if raw_peak >= 1024.0 else f"PK {raw_peak:.0f}K"
        p.setFont(mono_font(7))
        p.setPen(QPen(qcol(t["TEXT_DIM"], 210), 1))
        p.drawText(QRectF(w - 64, 2, 60, 12), Qt.AlignmentFlag.AlignRight, pk_lbl)


class NetworkSparklineWidget(NeuronPanelCard):
    """NETWORK panel displaying live psutil throughput sparkline and RX/TX speeds."""

    def __init__(self, theme: dict[str, str] | None = None, parent: QWidget | None = None):
        super().__init__("NETWORK", meta="0 KB/s", theme=theme, parent=parent)
        self._canvas = _SparklineCanvas(self._theme)
        self.body_layout.addWidget(self._canvas)

        row = QHBoxLayout()
        row.setContentsMargins(2, 0, 2, 0)
        self._rx_lbl = QLabel("↓ 0 KB/s")
        self._rx_lbl.setFont(mono_font(7))
        self._tx_lbl = QLabel("↑ 0 KB/s")
        self._tx_lbl.setFont(mono_font(7))
        row.addWidget(self._rx_lbl)
        row.addStretch()
        row.addWidget(self._tx_lbl)
        self.body_layout.addLayout(row)

        self.apply_theme(self._theme)

    @staticmethod
    def _fmt_rate_kbps(kbps: float) -> str:
        if kbps >= 1024.0:
            return f"{kbps / 1024.0:.1f} MB/s"
        return f"{kbps:.0f} KB/s"

    def update_network(self, snap: dict[str, Any]) -> None:
        net_mb = float(snap.get("net", 0.0))
        rx = float(snap.get("net_rx_kbps", 0.0))
        tx = float(snap.get("net_tx_kbps", 0.0))
        history = snap.get("net_history") or []

        rx_hist = snap.get("net_rx_history") or history
        tx_hist = snap.get("net_tx_history") or []

        total_str = f"{net_mb * 1024.0:.0f} KB/s" if net_mb < 1.0 else f"{net_mb:.1f} MB/s"
        self.set_meta(total_str, self._theme["PRI"])
        self._rx_lbl.setText(f"↓ {self._fmt_rate_kbps(rx)}")
        self._tx_lbl.setText(f"↑ {self._fmt_rate_kbps(tx)}")
        self._canvas.set_dual_samples(rx_hist, tx_hist)

    def apply_theme(self, theme: dict[str, str]) -> None:
        super().apply_theme(theme)
        if hasattr(self, "_canvas"):
            self._canvas.apply_theme(theme)
            rx_col = "#3b82f6" if theme.get("NAME") == "holo-amber" else "#22d3ee"
            tx_col = "#facc15" if theme.get("NAME") == "holo-amber" else "#f59e0b"
            self._rx_lbl.setStyleSheet(f"color: {rx_col}; background: transparent; border: none;")
            self._tx_lbl.setStyleSheet(f"color: {tx_col}; background: transparent; border: none;")


class TasksPanelWidget(NeuronPanelCard):
    """TASKS / ROUTINES panel showing active background routines or clean idle status."""

    _MAX_ROWS = 4

    def __init__(self, theme: dict[str, str] | None = None, parent: QWidget | None = None):
        super().__init__("TASKS", meta="IDLE", theme=theme, parent=parent)
        self._rows: list[QLabel] = []
        for _ in range(self._MAX_ROWS):
            lbl = QLabel("")
            lbl.setFont(mono_font(7))
            lbl.setWordWrap(False)
            lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            lbl.hide()
            self.body_layout.addWidget(lbl)
            self._rows.append(lbl)

        self._idle_lbl = QLabel("All systems nominal · Idle")
        self._idle_lbl.setFont(mono_font(7))
        self._idle_lbl.setWordWrap(True)
        self.body_layout.addWidget(self._idle_lbl)

        self.apply_theme(self._theme)

    def update_tasks(self, tasks: list[tuple[str, str]] | list[str]) -> None:
        """
        Update visible background routines.
        Each item may be a `(label, status_tag)` tuple or plain string.
        """
        norm: list[tuple[str, str]] = []
        for item in tasks:
            if isinstance(item, tuple):
                norm.append((str(item[0]), str(item[1])))
            else:
                norm.append((str(item), "ACTIVE"))

        if not norm:
            for r in self._rows:
                r.hide()
            self._idle_lbl.show()
            self.set_meta("IDLE", self._theme["TEXT_DIM"])
            return

        self._idle_lbl.hide()
        for idx, lbl in enumerate(self._rows):
            if idx < len(norm):
                label, tag = norm[idx]
                clipped = label if len(label) <= 20 else label[:18] + "…"
                lbl.setText(f"● {clipped} [{tag}]")
                lbl.setToolTip(f"{label} ({tag})")
                lbl.show()
            else:
                lbl.hide()

        self.set_meta(f"{len(norm)} ACTIVE", self._theme["GREEN"])

    def update_history(self, entries: list[dict]) -> None:
        """Render recent Task History entries with Complete / Not status badges."""
        if not entries:
            self.update_tasks([])
            return

        self._idle_lbl.hide()
        complete_count = 0
        for idx, lbl in enumerate(self._rows):
            if idx < len(entries):
                item = entries[idx]
                task = str(item.get("task", "task"))
                status = str(item.get("status", "Complete"))
                ts = str(item.get("timestamp", ""))
                is_ok = status.lower() == "complete"
                if is_ok:
                    complete_count += 1
                badge = "●"
                clipped = task if len(task) <= 18 else task[:16] + "…"
                lbl.setText(f"{badge}  {clipped}  ·  {ts[:5]}")
                lbl.setToolTip(f"{ts} · {task} — {status}\n{item.get('detail', '')}".strip())
                lbl.setStyleSheet(
                    f"color: {self._theme['GREEN'] if is_ok else self._theme['RED']}; "
                    f"background: transparent; border: none;"
                )
                lbl.show()
            else:
                lbl.hide()

        self.set_meta(f"{complete_count}/{min(len(entries), self._MAX_ROWS)} OK", self._theme["PRI"])

    def apply_theme(self, theme: dict[str, str]) -> None:
        super().apply_theme(theme)
        if hasattr(self, "_rows"):
            for r in self._rows:
                r.setStyleSheet(f"color: {theme['GREEN']}; background: transparent; border: none;")
            self._idle_lbl.setStyleSheet(f"color: {theme['TEXT_DIM']}; background: transparent; border: none;")
