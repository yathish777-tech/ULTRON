"""
Persistent Reminder Scheduler for VISION.

Reuses the clean `threading.Event().wait()` daemon pattern from
`core/water_reminder.py`, persists reminders to `memory/reminders.json` so they
survive restarts, and fires due reminders via callback (Dynamic Island toast +
proactive speech).
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Optional
import uuid


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def get_reminders_path() -> Path:
    return _base_dir() / "memory" / "reminders.json"


class ReminderScheduler:
    """Thread-safe persistent reminder scheduler."""

    def __init__(
        self,
        path: Optional[Path] = None,
        on_remind: Optional[Callable[[dict[str, Any]], None]] = None,
        logger: Optional[Callable[[str], None]] = None,
        poll_interval_s: float = 0.5,
    ) -> None:
        self._lock = threading.RLock()
        self._path = Path(path) if path is not None else get_reminders_path()
        self._on_remind = on_remind
        self._logger = logger
        self._poll_interval_s = max(0.05, float(poll_interval_s))
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _log(self, msg: str) -> None:
        if self._logger:
            try:
                self._logger(msg)
            except Exception:
                pass
        else:
            print(msg)

    def _load_unlocked(self) -> list[dict[str, Any]]:
        if not self._path.is_file():
            return []
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [x for x in data if isinstance(x, dict)]
        except Exception:
            pass
        return []

    def _save_unlocked(self, items: list[dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(items, indent=2), encoding="utf-8")

    def add_reminder(
        self,
        text: str,
        delay_seconds: Optional[float] = None,
        due_iso: Optional[str] = None,
    ) -> dict[str, Any]:
        """Schedule a persistent reminder by delay (seconds) or ISO datetime string."""
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("Reminder text cannot be empty.")

        now_ts = time.time()
        if delay_seconds is not None:
            due_ts = now_ts + max(0.05, float(delay_seconds))
        elif due_iso:
            parsed = datetime.fromisoformat(str(due_iso).strip().replace("Z", "+00:00"))
            due_ts = parsed.timestamp()
        else:
            raise ValueError("Provide either delay_seconds or due_iso.")

        due_dt = datetime.fromtimestamp(due_ts)
        entry = {
            "id": uuid.uuid4().hex[:8],
            "text": clean_text,
            "due_ts": due_ts,
            "due_iso": due_dt.isoformat(timespec="seconds"),
            "created_iso": datetime.fromtimestamp(now_ts).isoformat(timespec="seconds"),
            "completed": False,
        }
        with self._lock:
            items = self._load_unlocked()
            items.append(entry)
            self._save_unlocked(items)
        self._wake_evt.set()
        self._log(f"[REMINDER] Added '{clean_text}' due at {entry['due_iso']} (id={entry['id']})")
        return dict(entry)

    def list_reminders(self, include_completed: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            items = self._load_unlocked()
        if not include_completed:
            items = [x for x in items if not x.get("completed")]
        items.sort(key=lambda x: float(x.get("due_ts", 0.0)))
        return [dict(x) for x in items]

    def delete_reminder(self, reminder_id: str) -> bool:
        rid = (reminder_id or "").strip().lower()
        if not rid:
            return False
        with self._lock:
            items = self._load_unlocked()
            kept = [x for x in items if str(x.get("id", "")).lower() != rid]
            if len(kept) == len(items):
                return False
            self._save_unlocked(kept)
        self._wake_evt.set()
        return True

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            items = self._load_unlocked()
        pending = sum(1 for x in items if not x.get("completed"))
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "pending": pending,
            "total": len(items),
            "path": str(self._path),
        }

    def _check_due(self) -> list[dict[str, Any]]:
        now_ts = time.time()
        fired: list[dict[str, Any]] = []
        with self._lock:
            items = self._load_unlocked()
            changed = False
            for item in items:
                if item.get("completed"):
                    continue
                if float(item.get("due_ts", 0.0)) <= now_ts:
                    item["completed"] = True
                    item["fired_iso"] = datetime.fromtimestamp(now_ts).isoformat(timespec="seconds")
                    fired.append(dict(item))
                    changed = True
            if changed:
                self._save_unlocked(items)
        return fired

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            due = self._check_due()
            for item in due:
                self._log(f"[REMINDER] Due: {item.get('text', '')}")
                if self._on_remind:
                    try:
                        self._on_remind(item)
                    except Exception as exc:
                        self._log(f"[REMINDER] on_remind error: {exc}")
            # Wait briefly or until stopped / woken by new reminder
            self._wake_evt.clear()
            if self._stop_evt.is_set():
                break
            self._wake_evt.wait(timeout=self._poll_interval_s)

    def start(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return True
            self._stop_evt.clear()
            self._wake_evt.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="vision-reminder-scheduler",
                daemon=True,
            )
            self._thread.start()
        self._log(f"[REMINDER] Scheduler started (path={self._path.name})")
        return True

    def stop(self) -> None:
        self._stop_evt.set()
        self._wake_evt.set()
        t = self._thread
        self._thread = None
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.5)
