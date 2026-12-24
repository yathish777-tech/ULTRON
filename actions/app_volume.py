"""
App-Specific Windows Volume Mixer for VISION.

Controls individual application audio sessions via `pycaw` (already installed
in `.venv`) without touching master system volume. Properly initializes COM per
worker thread and handles missing/inactive audio sessions honestly.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from memory.task_history import record_task

_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "edge": ("msedge.exe", "edge"),
    "youtube": ("msedge.exe", "chrome.exe", "youtube"),
    "chrome": ("chrome.exe", "chrome"),
    "whatsapp": ("whatsapp.root.exe", "whatsapp.exe", "whatsapp"),
    "spotify": ("spotify.exe", "spotify"),
    "vscode": ("code.exe", "code"),
    "vs code": ("code.exe", "code"),
    "discord": ("discord.exe", "discord"),
    "vlc": ("vlc.exe", "vlc"),
}


@contextmanager
def _com_context() -> Iterator[None]:
    """Initialize COM on worker threads safely when using pycaw."""
    comtypes = None
    inited = False
    try:
        import comtypes as _comtypes

        comtypes = _comtypes
        comtypes.CoInitialize()
        inited = True
    except Exception:
        pass
    try:
        yield
    finally:
        if inited and comtypes is not None:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


def _clamp_pct(level: float | int) -> int:
    try:
        val = int(round(float(level)))
    except (TypeError, ValueError):
        val = 50
    return max(0, min(100, val))


def _session_label(session: Any) -> str:
    proc = getattr(session, "Process", None)
    pname = ""
    if proc is not None:
        try:
            pname = str(proc.name() or "").strip()
        except Exception:
            pname = ""
    dname = ""
    try:
        dname = str(getattr(session, "DisplayName", "") or "").strip()
    except Exception:
        dname = ""
    if dname.startswith("@%"):
        dname = ""
    return pname or dname or "System Sounds"


def _matches_app(session_name: str, query: str) -> bool:
    s_low = (session_name or "").strip().lower()
    q_low = (query or "").strip().lower()
    if not s_low or not q_low:
        return False
    if q_low in s_low:
        return True
    for alias in _APP_ALIASES.get(q_low, ()):
        if alias in s_low:
            return True
    return False


def list_audio_apps() -> list[dict[str, Any]]:
    """Return active Windows audio sessions with volume percent and mute state."""
    try:
        from pycaw.pycaw import AudioUtilities
    except Exception:
        return []

    apps: list[dict[str, Any]] = []
    with _com_context():
        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception:
            return []
        for s in sessions:
            try:
                vol_iface = getattr(s, "SimpleAudioVolume", None)
                if vol_iface is None:
                    continue
                name = _session_label(s)
                level = int(round(float(vol_iface.GetMasterVolume()) * 100.0))
                muted = bool(vol_iface.GetMute())
                pid = int(getattr(s, "ProcessId", 0) or 0)
                apps.append({
                    "name": name,
                    "pid": pid,
                    "volume_percent": max(0, min(100, level)),
                    "muted": muted,
                })
            except Exception:
                continue
    return apps


def set_app_volume(app_name: str, level_percent: int | float, player: Any = None) -> str:
    """Set the volume (0-100%) of all active audio sessions matching `app_name`."""
    query = (app_name or "").strip()
    if not query:
        return "Please tell me which app volume to adjust."
    target = _clamp_pct(level_percent)

    try:
        from pycaw.pycaw import AudioUtilities
    except Exception:
        msg = "App-specific volume control requires pycaw, which is unavailable."
        record_task("app_volume", "Not Complete", detail="pycaw unavailable")
        return msg

    matched: list[str] = []
    with _com_context():
        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception as exc:
            msg = f"Could not query Windows audio sessions: {exc}"
            record_task("app_volume", "Not Complete", detail=str(exc)[:100])
            return msg

        for s in sessions:
            try:
                label = _session_label(s)
                if not _matches_app(label, query):
                    continue
                vol_iface = getattr(s, "SimpleAudioVolume", None)
                if vol_iface is None:
                    continue
                vol_iface.SetMasterVolume(target / 100.0, None)
                if target > 0 and vol_iface.GetMute():
                    vol_iface.SetMute(0, None)
                matched.append(label)
            except Exception:
                continue

    if not matched:
        msg = f"No active audio session found for '{query}'. Make sure it is open and playing audio."
        record_task("app_volume", "Not Complete", detail=f"no session: {query}")
        return msg

    unique = ", ".join(dict.fromkeys(matched))
    msg = f"Set {unique} volume to {target}%."
    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: [APP_VOL] {msg}")
        except Exception:
            pass
    record_task("app_volume", "Complete", detail=f"{unique} -> {target}%")
    return msg


def mute_app(app_name: str, mute: bool = True, player: Any = None) -> str:
    """Mute or unmute all active audio sessions matching `app_name`."""
    query = (app_name or "").strip()
    if not query:
        return "Please tell me which app to mute or unmute."

    try:
        from pycaw.pycaw import AudioUtilities
    except Exception:
        msg = "App-specific mute requires pycaw, which is unavailable."
        record_task("app_volume", "Not Complete", detail="pycaw unavailable")
        return msg

    matched: list[str] = []
    with _com_context():
        try:
            sessions = AudioUtilities.GetAllSessions()
        except Exception as exc:
            msg = f"Could not query Windows audio sessions: {exc}"
            record_task("app_volume", "Not Complete", detail=str(exc)[:100])
            return msg

        for s in sessions:
            try:
                label = _session_label(s)
                if not _matches_app(label, query):
                    continue
                vol_iface = getattr(s, "SimpleAudioVolume", None)
                if vol_iface is None:
                    continue
                vol_iface.SetMute(1 if mute else 0, None)
                matched.append(label)
            except Exception:
                continue

    if not matched:
        msg = f"No active audio session found for '{query}'."
        record_task("app_volume", "Not Complete", detail=f"no session: {query}")
        return msg

    unique = ", ".join(dict.fromkeys(matched))
    verb = "Muted" if mute else "Unmuted"
    msg = f"{verb} {unique}."
    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: [APP_VOL] {msg}")
        except Exception:
            pass
    record_task("app_volume", "Complete", detail=msg)
    return msg
