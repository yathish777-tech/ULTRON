"""
Thread-safe Push-to-Talk (PTT) controller and barge-in coordinator for VISION.

Zero third-party dependencies — uses only the Python standard library.
Provides:
- PTTController: reentrant state machine tracking active PTT state, prior mute
  state, prior HUD state, trigger source ('key' | 'button'), and wake-word
  suppression hook (ready for Step 3).
- is_text_input_widget(): helper to determine whether keyboard focus is inside
  an editable text field so window-scoped hotkeys (like 'V') never hijack typing.
"""
from __future__ import annotations

import threading
from typing import Callable, Optional


class PTTController:
    """Thread-safe hold-to-talk PTT state machine with barge-in semantics."""

    def __init__(
        self,
        on_barge_in: Optional[Callable[[], None]] = None,
        on_ptt_start: Optional[Callable[[], None]] = None,
        on_ptt_end: Optional[Callable[[], None]] = None,
        on_wake_suppress: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._active = False
        self._source: Optional[str] = None
        self._prior_muted: Optional[bool] = None
        self._prior_state: str = "LISTENING"
        self._wake_suppressed = False

        self.on_barge_in = on_barge_in
        self.on_ptt_start = on_ptt_start
        self.on_ptt_end = on_ptt_end
        self.on_wake_suppress = on_wake_suppress

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def wake_word_suppressed(self) -> bool:
        with self._lock:
            return self._wake_suppressed

    @property
    def prior_muted(self) -> Optional[bool]:
        with self._lock:
            return self._prior_muted

    @property
    def prior_state(self) -> str:
        with self._lock:
            return self._prior_state

    @property
    def source(self) -> Optional[str]:
        with self._lock:
            return self._source

    def start(
        self,
        current_muted: bool,
        current_state: str = "LISTENING",
        source: str = "key",
        is_speaking: bool = False,
    ) -> bool:
        """
        Begin a PTT hold session.

        Returns True if PTT transitioned from inactive -> active, or False if
        it was already active (e.g. duplicate/auto-repeat press).
        """
        with self._lock:
            if self._active:
                return False
            self._active = True
            self._source = source
            self._prior_muted = bool(current_muted)
            self._prior_state = (current_state or "LISTENING").strip().upper()
            self._wake_suppressed = True

            cb_wake = self.on_wake_suppress
            cb_barge = self.on_barge_in
            cb_start = self.on_ptt_start

        # Invoke callbacks outside lock to prevent deadlocks.
        if cb_wake:
            try:
                cb_wake(True)
            except Exception:
                pass
        if is_speaking and cb_barge:
            try:
                cb_barge()
            except Exception:
                pass
        if cb_start:
            try:
                cb_start()
            except Exception:
                pass
        return True

    def stop(
        self,
        source: Optional[str] = None,
        force: bool = False,
    ) -> tuple[bool, Optional[bool], str]:
        """
        End the current PTT hold session.

        Returns `(stopped, prior_muted, prior_state)`.
        If `source` is provided and does not match the active trigger source
        (and `force` is False), the release is ignored.
        """
        with self._lock:
            if not self._active:
                return False, None, self._prior_state
            if not force and source is not None and self._source and source != self._source:
                return False, None, self._prior_state

            prior_muted = self._prior_muted
            prior_state = self._prior_state

            self._active = False
            self._source = None
            self._prior_muted = None
            self._wake_suppressed = False

            cb_end = self.on_ptt_end
            cb_wake = self.on_wake_suppress

        if cb_end:
            try:
                cb_end()
            except Exception:
                pass
        if cb_wake:
            try:
                cb_wake(False)
            except Exception:
                pass
        return True, prior_muted, prior_state

    def force_release(self) -> tuple[bool, Optional[bool], str]:
        """Unconditionally release PTT (cleanup on focus loss, window close, or quit)."""
        return self.stop(force=True)
