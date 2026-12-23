"""
Global Push-to-Talk (PTT) hotkey listener for VISION.

Zero required third-party dependencies — uses Win32 GetAsyncKeyState polling
on Windows so press-and-hold PTT works globally even when VISION is minimized
or unfocused.

Note on laptop `Fn` keys:
Most laptop keyboards handle `Fn` in firmware and do not emit a Windows
virtual-key code. If `fn` is requested, this module falls back safely to `f8`
(configurable via `ptt_global_hotkey` in `config/api_keys.json`).
"""
from __future__ import annotations

import platform
import threading
import time
from typing import Any, Callable, Optional

_OS = platform.system()

DEFAULT_GLOBAL_PTT_HOTKEY = "right alt"

# Windows Virtual-Key codes for supported hotkey tokens
_VK_MAP: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "right ctrl": 0xA3,
    "right_ctrl": 0xA3,
    "shift": 0x10,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "alt": 0x12,
    "lalt": 0xA4,
    "ralt": 0xA5,
    "right alt": 0xA5,
    "right_alt": 0xA5,
    "space": 0x20,
    "capslock": 0x14,
    "pause": 0x13,
    "scrolllock": 0x91,
    "insert": 0x2D,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}
for _ch in "abcdefghijklmnopqrstuvwxyz0123456789":
    _VK_MAP[_ch] = ord(_ch.upper())


def parse_hotkey(spec: str | None) -> dict[str, Any]:
    """
    Parse a hotkey string (e.g. 'f8', 'ctrl+space', 'right alt', 'vk:0xFF') into VK codes.

    If 'fn' is requested without a direct VK code ('vk:0xXX'), falls back to
    DEFAULT_GLOBAL_PTT_HOTKEY ('f8') with a concise one-line diagnostic note.
    """
    raw = (spec or DEFAULT_GLOBAL_PTT_HOTKEY).strip().lower()
    note = ""
    if raw in ("", "fn"):
        if raw == "fn":
            note = (
                "Hardware Fn key is swallowed by most laptop firmware; falling back to "
                f"{DEFAULT_GLOBAL_PTT_HOTKEY.upper()} (run scripts/probe_fn_key.py or set "
                "'right alt' / 'ctrl+space' / 'vk:0xXX' in config/api_keys.json)."
            )
        raw = DEFAULT_GLOBAL_PTT_HOTKEY

    # Direct virtual-key binding support (e.g., from scripts/probe_fn_key.py output)
    if raw.startswith("vk:"):
        try:
            vk_val = int(raw[3:].strip(), 0)
            if 1 <= vk_val <= 255:
                return {
                    "spec": raw,
                    "display": f"VK:0x{vk_val:02X}",
                    "vks": [vk_val],
                    "note": "",
                }
        except ValueError:
            pass

    # Support multi-word single keys like "right alt" / "right ctrl"
    if raw in _VK_MAP:
        return {
            "spec": raw,
            "display": raw.upper(),
            "vks": [_VK_MAP[raw]],
            "note": note,
        }

    parts = [p.strip() for p in raw.replace("-", "+").split("+") if p.strip()]
    vks: list[int] = []
    normalized: list[str] = []
    for p in parts:
        vk = _VK_MAP.get(p)
        if vk is not None:
            vks.append(vk)
            normalized.append(p.upper())

    if not vks:
        note = (
            f"Unsupported hotkey '{spec}'; falling back to "
            f"{DEFAULT_GLOBAL_PTT_HOTKEY.upper()}."
        )
        vks = [_VK_MAP[DEFAULT_GLOBAL_PTT_HOTKEY]]
        normalized = [DEFAULT_GLOBAL_PTT_HOTKEY.upper()]

    return {
        "spec": raw,
        "display": "+".join(normalized),
        "vks": vks,
        "note": note,
    }


class GlobalPTTHotkey:
    """
    Thread-safe global hold-to-talk hotkey monitor using Win32 GetAsyncKeyState.

    Fires `on_press()` on key-down edge and `on_release()` on key-up edge,
    working even when the VISION window is minimized or unfocused.
    """

    def __init__(
        self,
        hotkey: str = DEFAULT_GLOBAL_PTT_HOTKEY,
        on_press: Optional[Callable[[], None]] = None,
        on_release: Optional[Callable[[], None]] = None,
        poll_interval_s: float = 0.03,
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._parsed = parse_hotkey(hotkey)
        self._on_press = on_press
        self._on_release = on_release
        self._poll_s = max(0.015, float(poll_interval_s))
        self._logger = logger
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pressed = False
        self._available = _OS == "Windows"
        self._user32 = None
        if self._available:
            try:
                import ctypes

                self._user32 = ctypes.windll.user32
            except Exception:
                self._available = False

    def _log(self, msg: str) -> None:
        if self._logger:
            try:
                self._logger(msg)
            except Exception:
                pass
        else:
            print(msg)

    @property
    def available(self) -> bool:
        return bool(self._available and self._user32 is not None)

    @property
    def display(self) -> str:
        with self._lock:
            return str(self._parsed["display"])

    @property
    def is_pressed(self) -> bool:
        with self._lock:
            return self._pressed

    def set_binding(self, hotkey: str) -> str:
        parsed = parse_hotkey(hotkey)
        with self._lock:
            self._parsed = parsed
            self._pressed = False
        if parsed["note"]:
            self._log(f"[HOTKEY] {parsed['note']}")
        return str(parsed["display"])

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "available": self.available,
                "display": self._parsed["display"],
                "spec": self._parsed["spec"],
                "running": bool(self._thread and self._thread.is_alive()),
                "pressed": self._pressed,
            }

    def _is_combo_down(self, vks: list[int]) -> bool:
        if not self._user32:
            return False
        for vk in vks:
            state = self._user32.GetAsyncKeyState(vk)
            if not (state & 0x8000):
                return False
        return True

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            with self._lock:
                vks = list(self._parsed["vks"])
            down = False
            try:
                down = self._is_combo_down(vks)
            except Exception:
                down = False

            cb_press = None
            cb_release = None
            with self._lock:
                if down and not self._pressed:
                    self._pressed = True
                    cb_press = self._on_press
                elif not down and self._pressed:
                    self._pressed = False
                    cb_release = self._on_release

            if cb_press is not None:
                try:
                    cb_press()
                except Exception as exc:
                    self._log(f"[HOTKEY] on_press error: {exc}")
            elif cb_release is not None:
                try:
                    cb_release()
                except Exception as exc:
                    self._log(f"[HOTKEY] on_release error: {exc}")

            self._stop_evt.wait(self._poll_s)

    def start(self) -> bool:
        if self._parsed["note"]:
            self._log(f"[HOTKEY] {self._parsed['note']}")
        if not self.available:
            self._log("[HOTKEY] Global PTT unavailable on this platform/backend.")
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="vision-global-ptt",
            daemon=True,
        )
        self._thread.start()
        self._log(f"[HOTKEY] Global PTT active: [{self.display}] (works when minimized)")
        return True

    def stop(self) -> None:
        self._stop_evt.set()
        t = self._thread
        self._thread = None
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.5)
        with self._lock:
            was_pressed = self._pressed
            self._pressed = False
        if was_pressed and self._on_release is not None:
            try:
                self._on_release()
            except Exception:
                pass
