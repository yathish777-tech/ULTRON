"""
Persistent Smart Clipboard History ring (last 15 copied items) for VISION.

Zero required third-party dependencies — stores JSON at `memory/clipboard_history.json`
and provides a lightweight 1.5s background text watcher using `threading.Event().wait()`
that never steals focus or touches image (`CF_DIB`) payloads.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys
import threading
from typing import Any, Optional

_MAX_ITEMS = 15
_LOCK = threading.RLock()


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def get_clipboard_history_path() -> Path:
    return _base_dir() / "memory" / "clipboard_history.json"


def _load_unlocked(path: Optional[Path] = None) -> list[dict[str, Any]]:
    target = path or get_clipboard_history_path()
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    except Exception:
        pass
    return []


def _save_unlocked(items: list[dict[str, Any]], path: Optional[Path] = None) -> None:
    target = path or get_clipboard_history_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # Keep all pinned items plus the newest unpinned items up to _MAX_ITEMS total
    pinned = [x for x in items if x.get("pinned")]
    unpinned = [x for x in items if not x.get("pinned")]
    keep_unpinned = max(0, _MAX_ITEMS - len(pinned))
    trimmed = (pinned + unpinned[:keep_unpinned])[:_MAX_ITEMS] if len(pinned) < _MAX_ITEMS else pinned[:_MAX_ITEMS]
    target.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")


def record_clipboard_item(
    text: str,
    kind: str = "text",
    pinned: bool = False,
    path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """
    Record a copied item at index #1 (most recent).
    Deduplicates consecutive identical text copies.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    with _LOCK:
        items = _load_unlocked(path)
        if items and items[0].get("text") == cleaned and items[0].get("kind") == kind:
            return items[0]
        entry = {
            "text": cleaned,
            "kind": (kind or "text").strip().lower(),
            "pinned": bool(pinned),
            "timestamp": datetime.now().strftime("%H:%M:%S"),
        }
        items.insert(0, entry)
        _save_unlocked(items, path)
    return entry


def list_clipboard_items(limit: int = _MAX_ITEMS, path: Optional[Path] = None) -> list[dict[str, Any]]:
    """Return copied items newest-first (#1 = index 0)."""
    lim = max(1, min(_MAX_ITEMS, int(limit)))
    with _LOCK:
        items = _load_unlocked(path)
    return items[:lim]


def get_clipboard_item(index: int, path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """1-based lookup: #1 = most recent, #2 = second most recent, etc."""
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return None
    if idx < 1:
        return None
    with _LOCK:
        items = _load_unlocked(path)
    if idx > len(items):
        return None
    return items[idx - 1]


def pin_clipboard_item(index: int, pinned: bool = True, path: Optional[Path] = None) -> bool:
    """Toggle the `pinned` flag on a 1-based clipboard entry."""
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return False
    if idx < 1:
        return False
    with _LOCK:
        items = _load_unlocked(path)
        if idx > len(items):
            return False
        items[idx - 1]["pinned"] = bool(pinned)
        _save_unlocked(items, path)
    return True


def clear_clipboard_history(keep_pinned: bool = True, path: Optional[Path] = None) -> int:
    """Clear clipboard history, optionally preserving pinned entries. Returns count removed."""
    with _LOCK:
        items = _load_unlocked(path)
        kept = [x for x in items if x.get("pinned")] if keep_pinned else []
        removed = len(items) - len(kept)
        _save_unlocked(kept, path)
    return removed


def _read_clipboard_text_safe() -> Optional[str]:
    """Read plain text from clipboard without touching image (CF_DIB) payloads."""
    try:
        import ctypes

        CF_UNICODETEXT = 13
        CF_DIB = 8
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
        user32.IsClipboardFormatAvailable.restype = ctypes.c_bool
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_bool
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.argtypes = []
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

        # Skip image payloads so we never disturb screenshots
        if user32.IsClipboardFormatAvailable(CF_DIB) and not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        if not user32.OpenClipboard(None):
            return None
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception:
        pass

    try:
        import pyperclip

        val = pyperclip.paste()
        return val if isinstance(val, str) else None
    except Exception:
        return None


class ClipboardWatcher:
    """Lightweight daemon thread polling clipboard text every 1.5s."""

    def __init__(self, interval_s: float = 1.5, path: Optional[Path] = None) -> None:
        self._interval_s = max(0.5, float(interval_s))
        self._path = path
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_text = ""

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        self._stop_evt.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="vision-clipboard-watcher",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_evt.set()
        t = self._thread
        self._thread = None
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.5)

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            txt = _read_clipboard_text_safe()
            if txt:
                cleaned = txt.strip()
                if cleaned and cleaned != self._last_text:
                    self._last_text = cleaned
                    record_clipboard_item(cleaned, kind="text", path=self._path)
            if self._stop_evt.wait(self._interval_s):
                break
