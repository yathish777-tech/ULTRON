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
import shutil
import subprocess
import sys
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
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .neuron_theme import (
    NEURON_THEME,
    build_gauge_palette,
    build_panel_stylesheet,
    build_scrollbar_stylesheet,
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


_WIN_DRIVE_TYPE_MAP = {
    2: "Removable",
    3: "Fixed",
    4: "Network",
    5: "Optical",
}
_DRIVE_TYPE_ORDER = {"Fixed": 0, "Removable": 1, "Network": 2, "Optical": 3}


def format_size_gb(gb: float) -> str:
    """Format a size given in GB cleanly, switching to TB at >= 1000 GB."""
    val = max(0.0, float(gb))
    if val >= 1000.0:
        return f"{val / 1024.0:.2f} TB"
    return f"{val:.1f} GB"


def _win_volume_info(mount: str) -> tuple[str, str]:
    """Return `(volume_label, fs_type)` on Windows using 64-bit safe ctypes."""
    if _OS != "Windows":
        return "", ""
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetVolumeInformationW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPWSTR,
            wintypes.DWORD,
        ]
        kernel32.GetVolumeInformationW.restype = wintypes.BOOL
        vol_buf = ctypes.create_unicode_buffer(261)
        fs_buf = ctypes.create_unicode_buffer(261)
        ok = kernel32.GetVolumeInformationW(
            mount, vol_buf, 261, None, None, None, fs_buf, 261
        )
        if ok:
            return (vol_buf.value or "").strip(), (fs_buf.value or "").strip()
    except Exception:
        pass
    return "", ""


def _win_drive_type(mount: str) -> str:
    if _OS != "Windows":
        return "Fixed"
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetDriveTypeW.restype = wintypes.UINT
        code = int(kernel32.GetDriveTypeW(mount))
        return _WIN_DRIVE_TYPE_MAP.get(code, "Fixed")
    except Exception:
        return "Fixed"


def _win_logical_mounts() -> list[str]:
    if _OS != "Windows":
        return ["/"]
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetLogicalDriveStringsW.argtypes = [wintypes.DWORD, wintypes.LPWSTR]
        kernel32.GetLogicalDriveStringsW.restype = wintypes.DWORD
        buf = ctypes.create_unicode_buffer(512)
        n = int(kernel32.GetLogicalDriveStringsW(512, buf))
        if n > 0:
            raw = buf[:n]
            return [s for s in raw.split("\x00") if s]
    except Exception:
        pass
    return []


def collect_storage_drives(include_network: bool = False) -> list[dict[str, Any]]:
    """
    Safely discover mounted drives and collect capacity/usage telemetry.
    Prefers `psutil.disk_partitions(all=False)` with Win32 `kernel32.dll` fallback,
    uses `shutil.disk_usage` / `psutil.disk_usage`, and skips unready drives cleanly.
    """
    candidates: list[tuple[str, str, str]] = []  # (mount, fs_hint, opts)
    seen: set[str] = set()

    try:
        for part in psutil.disk_partitions(all=False):
            mp = str(part.mountpoint or "").strip()
            if not mp:
                continue
            key = mp.upper()
            if key in seen:
                continue
            seen.add(key)
            candidates.append((mp, str(part.fstype or "").strip(), str(part.opts or "").lower()))
    except Exception:
        pass

    if not candidates and _OS == "Windows":
        for mp in _win_logical_mounts():
            key = mp.upper()
            if key not in seen:
                seen.add(key)
                candidates.append((mp, "", ""))

    drives: list[dict[str, Any]] = []
    for mount, fs_hint, opts in candidates:
        if "cdrom" in opts:
            continue
        if _OS == "Windows":
            drive_type = _win_drive_type(mount)
        elif "removable" in opts:
            drive_type = "Removable"
        elif "remote" in opts or "nfs" in fs_hint.lower() or "cifs" in fs_hint.lower():
            drive_type = "Network"
        else:
            drive_type = "Fixed"

        if drive_type == "Optical":
            continue
        if drive_type == "Network" and not include_network:
            continue

        try:
            usage = shutil.disk_usage(mount)
            total_b = int(usage.total)
            used_b = int(usage.used)
            free_b = int(usage.free)
        except (PermissionError, OSError):
            continue

        if total_b <= 0:
            continue

        vol_label, vol_fs = _win_volume_info(mount)
        label = vol_label or ("Removable" if drive_type == "Removable" else "Local Disk")
        fs_type = vol_fs or fs_hint or ""

        gb_div = 1024.0 ** 3
        total_gb = round(total_b / gb_div, 1)
        used_gb = round(used_b / gb_div, 1)
        free_gb = round(free_b / gb_div, 1)
        pct = round(max(0.0, min(100.0, (used_b / float(total_b)) * 100.0)), 1)

        if pct >= 90.0:
            status = "critical"
        elif pct >= 75.0:
            status = "warn"
        else:
            status = "ok"

        letter = mount[:2].upper() if len(mount) >= 2 and mount[1] == ":" else mount
        drives.append({
            "mount": mount,
            "letter": letter,
            "label": label,
            "drive_type": drive_type,
            "fs_type": fs_type,
            "total_bytes": total_b,
            "used_bytes": used_b,
            "free_bytes": free_b,
            "total_gb": total_gb,
            "used_gb": used_gb,
            "free_gb": free_gb,
            "percent": pct,
            "status": status,
        })

    drives.sort(key=lambda d: (_DRIVE_TYPE_ORDER.get(d["drive_type"], 9), d["letter"]))
    return drives


def format_storage_summary(
    drive: str | None = None,
    drives: list[dict[str, Any]] | None = None,
) -> str:
    """Return a concise voice-ready storage summary for all drives or one letter."""
    items = collect_storage_drives() if drives is None else list(drives)
    if not items:
        return "No readable storage drives were detected."

    if drive:
        req = str(drive).strip().upper().rstrip("\\/")
        if len(req) == 1 and req.isalpha():
            req = f"{req}:"
        matched = [
            d for d in items
            if d["letter"].upper() == req
            or d["mount"].upper().rstrip("\\/") == req
            or (len(req) >= 2 and req in d["label"].upper())
        ]
        if not matched:
            avail = ", ".join(d["letter"] for d in items)
            return f"Drive {req} was not found. Available drives: {avail}."
        d = matched[0]
        warn = " Warning: running low on space." if d["percent"] >= 85.0 else ""
        return (
            f"Drive {d['letter']} ({d['label']}) is {d['percent']:.0f}% full — "
            f"{format_size_gb(d['free_gb'])} free out of {format_size_gb(d['total_gb'])}.{warn}"
        )

    parts: list[str] = []
    low_letters: list[str] = []
    for d in items:
        parts.append(
            f"{d['letter']} {d['label']} is {d['percent']:.0f}% used "
            f"({format_size_gb(d['free_gb'])} free of {format_size_gb(d['total_gb'])})"
        )
        if d["percent"] >= 85.0:
            low_letters.append(d["letter"])
    summary = "Storage status: " + "; ".join(parts) + "."
    if low_letters:
        summary += f" Low space alert on {', '.join(low_letters)}."
    return summary


class SystemMetricsCollector:
    """Thread-safe daemon collecting CPU, memory, disk, drives, GPU, temp, network, and windows."""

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
        self.drives: list[dict[str, Any]] = []

        self._disk_path = disk_path or (Path.home().anchor or "/")
        self._net_history: deque[float] = deque([0.0] * history_len, maxlen=history_len)
        self._net_rx_history: deque[float] = deque([0.0] * 40, maxlen=40)
        self._net_tx_history: deque[float] = deque([0.0] * 40, maxlen=40)
        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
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
        while self._running and not self._stop_evt.is_set():
            try:
                self._update()
            except Exception:
                pass
            if self._stop_evt.wait(1.5):
                break

    def stop(self) -> None:
        self._running = False
        self._stop_evt.set()

    def get_storage_drives(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(d) for d in self.drives]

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

        # Refresh mounted storage drives on a slower cadence (~13.5s) to avoid
        # hammering slow/removable drives every 1.5s.
        drives_val = self.drives
        if self._tick == 1 or self._tick % 9 == 0:
            drives_val = collect_storage_drives()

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
            self.drives = drives_val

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
                "drives":      [dict(d) for d in self.drives],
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
        drives = snap.get("drives") or []
        if drives:
            tip = " · ".join(
                f"{d['letter']} {d['percent']:.0f}% ({format_size_gb(d['free_gb'])} free)"
                for d in drives
            )
            self.gauge_disk.setToolTip(f"DISK: {tip}")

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


class _DriveRowWidget(QWidget):
    """Compact QPainter storage drive row with hairline usage bar and click-to-open."""

    def __init__(self, drive: dict[str, Any], theme: dict[str, str], parent: QWidget | None = None):
        super().__init__(parent)
        self._drive = dict(drive)
        self._theme = dict(theme)
        self._hovered = False
        self.setFixedHeight(44)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self._update_tooltip()

    def set_drive(self, drive: dict[str, Any]) -> None:
        self._drive = dict(drive)
        self._update_tooltip()
        self.update()

    def apply_theme(self, theme: dict[str, str]) -> None:
        self._theme = dict(theme)
        self.update()

    def _update_tooltip(self) -> None:
        d = self._drive
        fs = d.get("fs_type") or "N/A"
        self.setToolTip(
            f"{d.get('mount', '')}  {d.get('label', 'Local Disk')}\n"
            f"Type: {d.get('drive_type', 'Fixed')} · FS: {fs}\n"
            f"Used: {format_size_gb(d.get('used_gb', 0.0))} / {format_size_gb(d.get('total_gb', 0.0))} "
            f"({d.get('percent', 0.0):.1f}%)\n"
            f"Free: {format_size_gb(d.get('free_gb', 0.0))}\n"
            f"Click to open in File Explorer"
        )

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            mount = str(self._drive.get("mount", "") or "")
            if mount:
                def _open() -> None:
                    try:
                        if _OS == "Windows":
                            subprocess.Popen(
                                ["explorer.exe", mount],
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                            )
                        elif _OS == "Darwin":
                            subprocess.Popen(["open", mount])
                        else:
                            subprocess.Popen(["xdg-open", mount])
                    except Exception:
                        pass
                threading.Thread(target=_open, daemon=True).start()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self._theme
        d = self._drive
        w, h = float(self.width()), float(self.height())

        status = str(d.get("status", "ok"))
        pct = max(0.0, min(100.0, float(d.get("percent", 0.0))))
        if status == "critical":
            bar_col = t["RED"]
        elif status == "warn":
            bar_col = t["ACC"]
        else:
            bar_col = t["PRI"]

        # Subtle hover/glass backing
        bg_alpha = 230 if self._hovered else 165
        border_col = t["BORDER_B"] if self._hovered else t["BORDER"]
        p.setBrush(QBrush(qcol(t["PANEL2"], bg_alpha)))
        p.setPen(QPen(qcol(border_col, 190 if self._hovered else 140), 1.0))
        p.drawRoundedRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0), 6.0, 6.0)

        # Top line: "C: Windows" + type tag + right-aligned "81%"
        letter = str(d.get("letter", ""))
        label = str(d.get("label", "Local Disk"))
        short_lbl = label if len(label) <= 13 else label[:11] + "…"
        type_tag = "USB" if d.get("drive_type") == "Removable" else str(d.get("drive_type", "FIXED")).upper()

        p.setFont(mono_font(7, bold=True))
        p.setPen(QPen(qcol(t["WHITE"]), 1))
        p.drawText(QRectF(7.0, 4.0, w - 82.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{letter} {short_lbl}")

        p.setFont(mono_font(6, bold=True))
        p.setPen(QPen(qcol(t["TEXT_DIM"]), 1))
        p.drawText(QRectF(w - 86.0, 4.0, 42.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, type_tag)

        p.setFont(mono_font(7, bold=True))
        p.setPen(QPen(qcol(bar_col), 1))
        p.drawText(QRectF(w - 42.0, 4.0, 35.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pct:.0f}%")

        # Middle hairline progress bar
        bx, by, bw, bh = 7.0, 21.0, max(20.0, w - 14.0), 5.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(t["BAR_BG"], 240)))
        p.drawRoundedRect(QRectF(bx, by, bw, bh), 2.5, 2.5)
        if pct > 0.5:
            fw = max(4.0, bw * (pct / 100.0))
            p.setBrush(QBrush(qcol(bar_col, 235)))
            p.drawRoundedRect(QRectF(bx, by, fw, bh), 2.5, 2.5)

        # Bottom micro detail line: "192.4 / 237.5 GB · 45.1 GB free" + FS tag
        used_txt = format_size_gb(d.get("used_gb", 0.0)).replace(" GB", "").replace(" TB", "T")
        tot_txt = format_size_gb(d.get("total_gb", 0.0))
        free_txt = format_size_gb(d.get("free_gb", 0.0))
        fs_txt = str(d.get("fs_type", "") or "").upper()
        p.setFont(mono_font(6))
        p.setPen(QPen(qcol(t["TEXT_MED"]), 1))
        p.drawText(
            QRectF(7.0, 28.0, w - 46.0, 13.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"{used_txt}/{tot_txt} · {free_txt} free",
        )
        if fs_txt:
            p.setPen(QPen(qcol(t["TEXT_DIM"]), 1))
            p.drawText(
                QRectF(w - 42.0, 28.0, 35.0, 13.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                fs_txt[:5],
            )


class StoragePanelWidget(NeuronPanelCard):
    """STORAGE panel displaying mounted system drives with live usage bars."""

    def __init__(self, theme: dict[str, str] | None = None, parent: QWidget | None = None):
        super().__init__("STORAGE", meta="SCANNING", theme=theme, parent=parent)
        self._drive_widgets: dict[str, _DriveRowWidget] = {}

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setMaximumHeight(152)

        self._list_container = QWidget()
        self._list_container.setStyleSheet("background: transparent;")
        self._list_lay = QVBoxLayout(self._list_container)
        self._list_lay.setContentsMargins(0, 0, 2, 0)
        self._list_lay.setSpacing(5)
        self._scroll.setWidget(self._list_container)
        self.body_layout.addWidget(self._scroll)

        self._empty_lbl = QLabel("Scanning storage drives…")
        self._empty_lbl.setFont(mono_font(7))
        self.body_layout.addWidget(self._empty_lbl)

        self.apply_theme(self._theme)

    def update_drives(self, drives: list[dict[str, Any]] | None) -> None:
        items = list(drives or [])
        if not items:
            self._scroll.hide()
            self._empty_lbl.setText("No readable drives detected")
            self._empty_lbl.show()
            self.set_meta("0 DRIVES", self._theme["TEXT_DIM"])
            return

        self._empty_lbl.hide()
        self._scroll.show()

        current_keys = [str(d.get("mount", "")) for d in items]
        existing_keys = list(self._drive_widgets.keys())
        if existing_keys != current_keys:
            for k in existing_keys:
                w = self._drive_widgets.pop(k)
                self._list_lay.removeWidget(w)
                w.deleteLater()
            for d in items:
                k = str(d.get("mount", ""))
                row = _DriveRowWidget(d, theme=self._theme)
                self._drive_widgets[k] = row
                self._list_lay.addWidget(row)
        else:
            for d in items:
                k = str(d.get("mount", ""))
                if k in self._drive_widgets:
                    self._drive_widgets[k].set_drive(d)

        # Keep panel height snug for 1-3 drives, scrollable beyond 3
        row_h = min(len(items), 3) * 49
        self._scroll.setFixedHeight(max(48, row_h))

        low_cnt = sum(1 for d in items if d.get("status") in ("warn", "critical"))
        crit_cnt = sum(1 for d in items if d.get("status") == "critical")
        plural = "DRIVE" if len(items) == 1 else "DRIVES"
        if low_cnt > 0:
            col = self._theme["RED"] if crit_cnt > 0 else self._theme["ACC"]
            self.set_meta(f"{len(items)} {plural} · {low_cnt} LOW", col)
        else:
            self.set_meta(f"{len(items)} {plural}", self._theme["PRI"])

    def apply_theme(self, theme: dict[str, str]) -> None:
        super().apply_theme(theme)
        if hasattr(self, "_scroll"):
            self._scroll.setStyleSheet(
                f"QScrollArea {{ background: transparent; border: none; }} "
                f"{build_scrollbar_stylesheet(theme, width=4)}"
            )
            self._empty_lbl.setStyleSheet(f"color: {theme['TEXT_DIM']}; background: transparent; border: none;")
            for row in self._drive_widgets.values():
                row.apply_theme(theme)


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
