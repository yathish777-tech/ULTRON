"""
Lightweight persistent Task History store for VISION.

Stores recent executed commands/actions with timestamp, short task label,
status ('Complete' or 'Not Complete'), and optional short detail.
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys
import threading
from typing import Any, Optional

_MAX_ENTRIES = 50
_LOCK = threading.RLock()


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def get_history_path() -> Path:
    return _base_dir() / "memory" / "task_history.json"


def _load_unlocked(path: Optional[Path] = None) -> list[dict[str, Any]]:
    target = path or get_history_path()
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    except Exception:
        pass
    return []


def _save_unlocked(entries: list[dict[str, Any]], path: Optional[Path] = None) -> None:
    target = path or get_history_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(entries[-_MAX_ENTRIES:], indent=2), encoding="utf-8")


def record_task(
    task: str,
    status: str = "Complete",
    detail: str = "",
    path: Optional[Path] = None,
) -> dict[str, Any]:
    """Append a task execution record and return it."""
    norm_status = "Complete" if str(status).strip().lower() in ("complete", "completed", "ok", "done", "success", "true") else "Not Complete"
    now = datetime.now()
    entry = {
        "timestamp": now.strftime("%H:%M:%S"),
        "iso": now.isoformat(timespec="seconds"),
        "task": (task or "task").strip()[:48],
        "status": norm_status,
        "detail": (detail or "").strip()[:120],
    }
    with _LOCK:
        entries = _load_unlocked(path)
        entries.append(entry)
        _save_unlocked(entries, path)
    return entry


def list_tasks(limit: int = 20, path: Optional[Path] = None) -> list[dict[str, Any]]:
    """Return the most recent task records (newest first)."""
    with _LOCK:
        entries = _load_unlocked(path)
    return list(reversed(entries[-max(1, int(limit)):]))


def clear_tasks(path: Optional[Path] = None) -> None:
    with _LOCK:
        _save_unlocked([], path)
