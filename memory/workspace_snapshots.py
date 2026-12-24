"""
End-of-Day "Brain Dump" & Context Restore for VISION.

Saves persistent workspace snapshots in `memory/workspace_snapshots.json`
containing currently open visible top-level windows (title + process),
the latest 3 clipboard history entries, an optional spoken note, and an ISO
timestamp. Restoring runs off the UI thread on a background daemon thread.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys
import threading
from typing import Any, Callable, Optional

from memory.clipboard_history import list_clipboard_items
from memory.task_history import record_task

_LOCK = threading.RLock()
_SKIP_PROCS = {
    "explorer.exe",
    "textinputhost.exe",
    "applicationframehost.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "lockapp.exe",
}
_PROC_TO_APP = {
    "code.exe": "VS Code",
    "notepad.exe": "Notepad",
    "msedge.exe": "Edge",
    "chrome.exe": "Chrome",
    "whatsapp.root.exe": "WhatsApp",
    "whatsapp.exe": "WhatsApp",
    "gemini.exe": "Gemini",
    "chatgpt.exe": "ChatGPT",
    "claude.exe": "Claude",
    "spotify.exe": "Spotify",
    "windowsterminal.exe": "Terminal",
}


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def get_snapshots_path() -> Path:
    return _base_dir() / "memory" / "workspace_snapshots.json"


def _get_process_name_by_pid(pid: int) -> str:
    if pid <= 0 or sys.platform != "win32":
        return ""
    try:
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_bool
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            sz = ctypes.c_uint32(512)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                return Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        pass
    return ""


def _capture_open_windows() -> list[dict[str, str]]:
    if sys.platform != "win32":
        return []
    wins: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            ln = user32.GetWindowTextLengthW(hwnd)
            if ln <= 0:
                return True
            buf = ctypes.create_unicode_buffer(ln + 1)
            user32.GetWindowTextW(hwnd, buf, ln + 1)
            title = (buf.value or "").strip()
            if not title or "vision — neuron systems" in title.lower():
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc = _get_process_name_by_pid(int(pid.value))
            if proc in _SKIP_PROCS:
                return True
            key = (proc, title[:80])
            if key not in seen:
                seen.add(key)
                wins.append({"title": title[:120], "proc": proc})
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return wins[:20]


def _load_unlocked(path: Optional[Path] = None) -> list[dict[str, Any]]:
    target = path or get_snapshots_path()
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict) and str(x.get("name", "")).strip()]
    except Exception:
        pass
    return []


def _save_unlocked(items: list[dict[str, Any]], path: Optional[Path] = None) -> None:
    target = path or get_snapshots_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(items, indent=2), encoding="utf-8")


def save_snapshot(
    name: str,
    note: str = "",
    path: Optional[Path] = None,
    clipboard_path: Optional[Path] = None,
    windows_override: Optional[list[dict[str, str]]] = None,
    player: Any = None,
) -> dict[str, Any]:
    """Capture open windows, last 3 clipboard items, note, and timestamp."""
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Snapshot name cannot be empty.")

    windows = windows_override if windows_override is not None else _capture_open_windows()
    clips = [
        str(it.get("text", ""))[:160]
        for it in list_clipboard_items(3, path=clipboard_path)
    ]
    entry: dict[str, Any] = {
        "name": clean_name,
        "note": (note or "").strip()[:400],
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "windows": windows,
        "clipboard": clips,
    }
    with _LOCK:
        items = _load_unlocked(path)
        replaced = False
        for i, it in enumerate(items):
            if str(it.get("name", "")).lower() == clean_name.lower():
                items[i] = entry
                replaced = True
                break
        if not replaced:
            items.append(entry)
        _save_unlocked(items, path)

    record_task("workspace_snapshot", "Complete", detail=f"saved '{clean_name}' ({len(windows)} win)")
    if player is not None and hasattr(player, "show_island_toast"):
        try:
            player.show_island_toast(f"Snapshot saved: {clean_name}")
        except Exception:
            pass
    return dict(entry)


def list_snapshots(path: Optional[Path] = None) -> list[dict[str, Any]]:
    with _LOCK:
        items = _load_unlocked(path)
    return [dict(x) for x in reversed(items)]


def get_snapshot(name: str, path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    key = (name or "").strip().lower()
    if not key:
        return None
    with _LOCK:
        items = _load_unlocked(path)
    for it in items:
        if str(it.get("name", "")).lower() == key:
            return dict(it)
    for it in items:
        if key in str(it.get("name", "")).lower():
            return dict(it)
    return None


def delete_snapshot(name: str, path: Optional[Path] = None) -> bool:
    key = (name or "").strip().lower()
    if not key:
        return False
    with _LOCK:
        items = _load_unlocked(path)
        kept = [it for it in items if str(it.get("name", "")).lower() != key]
        if len(kept) == len(items):
            return False
        _save_unlocked(kept, path)
    record_task("workspace_snapshot", "Complete", detail=f"deleted '{name}'")
    return True


def _resolve_apps_from_windows(windows: list[dict[str, str]]) -> list[str]:
    apps: list[str] = []
    seen: set[str] = set()
    for w in windows:
        proc = str(w.get("proc", "")).lower()
        app_name = _PROC_TO_APP.get(proc)
        if app_name and app_name.lower() not in seen:
            seen.add(app_name.lower())
            apps.append(app_name)
    return apps


def restore_snapshot(
    name: str,
    path: Optional[Path] = None,
    player: Any = None,
    open_app_fn: Optional[Callable[[str], Any]] = None,
    async_restore: bool = True,
) -> str:
    """
    Restore saved workspace apps/context on a background daemon thread (never
    blocking Qt!) and return a spoken recap of where you left off.
    """
    snap = get_snapshot(name, path=path)
    if snap is None:
        msg = f"Workspace snapshot '{name}' was not found."
        record_task("workspace_snapshot", "Not Complete", detail=f"missing '{name}'")
        return msg

    apps = _resolve_apps_from_windows(snap.get("windows", []))
    note = str(snap.get("note") or "").strip()
    clips = snap.get("clipboard", [])

    def _do_restore() -> None:
        opened: list[str] = []
        for app in apps:
            try:
                if open_app_fn is not None:
                    open_app_fn(app)
                else:
                    from actions.open_app import open_app

                    open_app({"app_name": app}, player=player)
                opened.append(app)
            except Exception:
                pass
        toast = f"Restored '{snap['name']}': {len(opened)} app(s)"
        if player is not None and hasattr(player, "show_island_toast"):
            try:
                player.show_island_toast(toast)
            except Exception:
                pass
        if player is not None and hasattr(player, "write_log"):
            try:
                player.write_log(f"SYS: [SNAPSHOT] {toast}")
            except Exception:
                pass
        record_task("workspace_snapshot", "Complete", detail=toast)

    if async_restore:
        threading.Thread(
            target=_do_restore,
            name=f"vision-restore-{snap['name'][:16]}",
            daemon=True,
        ).start()
    else:
        _do_restore()

    parts = [f"Restoring snapshot '{snap['name']}' from {snap.get('timestamp', 'earlier')}."]
    if apps:
        parts.append(f"Re-opening: {', '.join(apps[:6])}.")
    if note:
        parts.append(f"Your note: {note}")
    if clips:
        parts.append(f"Recent clipboard: {str(clips[0])[:60]}")
    return " ".join(parts)
