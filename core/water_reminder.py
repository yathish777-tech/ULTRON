"""
Low-overhead 30-minute water reminder scheduler for VISION.

Zero third-party dependencies — uses a daemon thread and threading.Event.wait()
so shutdown is instantaneous and non-blocking.
Default interval: 1800 seconds (30 minutes).
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

DEFAULT_WATER_INTERVAL_S = 1800.0


class WaterReminderScheduler:
    """Thread-safe periodic hydration reminder scheduler."""

    def __init__(
        self,
        interval_s: float = DEFAULT_WATER_INTERVAL_S,
        enabled: bool = True,
        on_remind: Optional[Callable[[str], None]] = None,
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._interval_s = max(0.05, float(interval_s))
        self._enabled = bool(enabled)
        self._on_remind = on_remind
        self._logger = logger
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._reminder_count = 0

    def _log(self, msg: str) -> None:
        if self._logger:
            try:
                self._logger(msg)
            except Exception:
                pass
        else:
            print(msg)

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    @property
    def interval_s(self) -> float:
        with self._lock:
            return self._interval_s

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._enabled,
                "interval_s": self._interval_s,
                "running": bool(self._thread and self._thread.is_alive()),
                "reminder_count": self._reminder_count,
            }

    def _emit_reminder(self) -> None:
        with self._lock:
            self._reminder_count += 1
        try:
            from memory.config_manager import get_owner_name

            owner = get_owner_name()
        except Exception:
            owner = "User"
        msg = f"Time to drink some water, {owner}!"
        self._log("[WATER] Triggered water reminder")
        if self._on_remind:
            try:
                self._on_remind(msg)
            except Exception as exc:
                self._log(f"[WATER] on_remind error: {exc}")

    def trigger_now(self) -> None:
        self._emit_reminder()

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            with self._lock:
                wait_s = self._interval_s
            if self._stop_evt.wait(wait_s):
                break
            if self.enabled:
                self._emit_reminder()

    def start(self) -> bool:
        with self._lock:
            if not self._enabled:
                return False
            if self._thread and self._thread.is_alive():
                return True
            self._stop_evt.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="vision-water-reminder",
                daemon=True,
            )
            self._thread.start()
        mins = max(1, int(round(self._interval_s / 60.0)))
        self._log(f"[WATER] Scheduler started (enabled=True, interval={int(self._interval_s)}s / {mins} min)")
        return True

    def stop(self) -> None:
        self._stop_evt.set()
        t = self._thread
        self._thread = None
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.5)

    def set_enabled(self, enabled: bool) -> bool:
        with self._lock:
            self._enabled = bool(enabled)
        if enabled:
            return self.start()
        self.stop()
        self._log("[WATER] Reminder disabled.")
        return False
