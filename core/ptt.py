"""
Thread-safe Push-to-Talk (PTT) controller and barge-in coordinator for VISION.

Zero third-party dependencies — uses only the Python standard library.
Provides:
- PTTController: reentrant state machine tracking active PTT state, release
  tail grace period (`release_tail_ms`), prior mute/HUD state, trigger source
  ('key' | 'button' | 'signal'), wake-word suppression hook (ready for Step 3),
  turn finalization callback (`on_ptt_finalize`), and diagnostic counters
  exposed via `snapshot()`.
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional


class PTTController:
    """Thread-safe hold-to-talk PTT state machine with tail grace and diagnostics."""

    def __init__(
        self,
        release_tail_ms: int = 300,
        on_barge_in: Optional[Callable[[], None]] = None,
        on_ptt_start: Optional[Callable[[], None]] = None,
        on_ptt_tail: Optional[Callable[[dict[str, Any]], None]] = None,
        on_ptt_finalize: Optional[Callable[[dict[str, Any]], None]] = None,
        on_ptt_end: Optional[Callable[[], None]] = None,
        on_ptt_complete: Optional[Callable[[Optional[bool], str], None]] = None,
        on_wake_suppress: Optional[Callable[[bool], None]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._release_tail_ms = max(0, int(release_tail_ms))
        self._phase: str = "IDLE"  # "IDLE" | "ACTIVE" | "TAIL"
        self._source: Optional[str] = None
        self._prior_muted: Optional[bool] = None
        self._prior_state: str = "LISTENING"
        self._wake_suppressed = False
        self._tail_timer: Optional[threading.Timer] = None
        self._tail_gen = 0

        # Diagnostic counters
        self._frames_captured = 0
        self._bytes_queued = 0
        self._last_source: Optional[str] = None
        self._last_error: Optional[str] = None
        self._last_transition: str = "INIT"

        self.on_barge_in = on_barge_in
        self.on_ptt_start = on_ptt_start
        self.on_ptt_tail = on_ptt_tail
        self.on_ptt_finalize = on_ptt_finalize
        self.on_ptt_end = on_ptt_end
        self.on_ptt_complete = on_ptt_complete
        self.on_wake_suppress = on_wake_suppress

    @property
    def active(self) -> bool:
        """True while holding PTT or draining the release tail window."""
        with self._lock:
            return self._phase in ("ACTIVE", "TAIL")

    @property
    def tailing(self) -> bool:
        """True only during the post-release tail grace window."""
        with self._lock:
            return self._phase == "TAIL"

    @property
    def phase(self) -> str:
        with self._lock:
            return self._phase

    @property
    def release_tail_ms(self) -> int:
        with self._lock:
            return self._release_tail_ms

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

    def record_frame(self, byte_count: int) -> None:
        """Increment captured frame and queued byte counters."""
        with self._lock:
            self._frames_captured += 1
            self._bytes_queued += max(0, int(byte_count))

    def record_error(self, error: str) -> None:
        """Record the last diagnostic error message."""
        with self._lock:
            self._last_error = str(error)

    def _snapshot_locked(self) -> dict[str, Any]:
        return {
            "active":               self._phase in ("ACTIVE", "TAIL"),
            "tailing":              self._phase == "TAIL",
            "phase":                self._phase,
            "release_tail_ms":      self._release_tail_ms,
            "prior_muted":          self._prior_muted,
            "prior_state":          self._prior_state,
            "wake_word_suppressed": self._wake_suppressed,
            "frames_captured":      self._frames_captured,
            "bytes_queued":         self._bytes_queued,
            "last_source":          self._last_source,
            "last_error":           self._last_error,
            "last_transition":      self._last_transition,
        }

    def snapshot(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of PTT state and diagnostic counters."""
        with self._lock:
            return self._snapshot_locked()

    def _cancel_timer_locked(self) -> None:
        self._tail_gen += 1
        timer = self._tail_timer
        self._tail_timer = None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass

    def _safe_call(self, cb: Optional[Callable], *args) -> None:
        if not cb:
            return
        try:
            cb(*args)
        except Exception as exc:
            self.record_error(str(exc))

    def start(
        self,
        current_muted: bool,
        current_state: str = "LISTENING",
        source: str = "key",
        is_speaking: bool = False,
    ) -> bool:
        """
        Begin a PTT hold session (or resume seamlessly if currently in TAIL).

        Returns True if PTT transitioned into ACTIVE, or False if it was already
        ACTIVE (e.g. duplicate / auto-repeat press).
        """
        with self._lock:
            if self._phase == "ACTIVE":
                return False

            resuming_from_tail = self._phase == "TAIL"
            if resuming_from_tail:
                self._cancel_timer_locked()
                self._phase = "ACTIVE"
                self._source = source
                self._last_source = source
                self._last_transition = "PTT_RESUME"
                cb_wake = None
                cb_barge = None
                cb_start = self.on_ptt_start
            else:
                self._phase = "ACTIVE"
                self._source = source
                self._last_source = source
                self._prior_muted = bool(current_muted)
                self._prior_state = (current_state or "LISTENING").strip().upper()
                self._wake_suppressed = True
                self._frames_captured = 0
                self._bytes_queued = 0
                self._last_error = None
                self._last_transition = "PTT_START"
                cb_wake = self.on_wake_suppress
                cb_barge = self.on_barge_in
                cb_start = self.on_ptt_start

        if cb_wake:
            self._safe_call(cb_wake, True)
        if is_speaking and cb_barge:
            self._safe_call(cb_barge)
        if cb_start:
            self._safe_call(cb_start)
        return True

    def stop(
        self,
        source: Optional[str] = None,
        force: bool = False,
    ) -> tuple[bool, Optional[bool], str]:
        """
        End the current PTT hold session.

        When `release_tail_ms > 0` and `force` is False, enters a brief `TAIL`
        draining phase before finalizing and restoring `prior_muted`.
        Returns `(transitioned, prior_muted, prior_state)`.
        During `TAIL`, `prior_muted` is `None` because restoration is deferred
        until `on_ptt_complete` fires at the end of the tail window.
        """
        with self._lock:
            if self._phase == "IDLE":
                return False, None, self._prior_state
            if not force and source is not None and self._source and source != self._source:
                return False, None, self._prior_state

            if not force and self._release_tail_ms > 0:
                if self._phase == "TAIL":
                    return False, None, self._prior_state
                self._phase = "TAIL"
                self._last_transition = "PTT_TAIL"
                self._tail_gen += 1
                gen = self._tail_gen
                delay_s = self._release_tail_ms / 1000.0
                timer = threading.Timer(delay_s, self._finish_tail, args=(gen,))
                timer.daemon = True
                self._tail_timer = timer
                snap = self._snapshot_locked()
                cb_tail = self.on_ptt_tail
                prior_state = self._prior_state
                timer.start()
                out_transition = "tail"
            else:
                self._cancel_timer_locked()
                prior_muted = self._prior_muted
                prior_state = self._prior_state
                self._phase = "IDLE"
                self._source = None
                self._prior_muted = None
                self._wake_suppressed = False
                self._last_transition = "PTT_END"
                snap = self._snapshot_locked()
                cb_finalize = self.on_ptt_finalize
                cb_end = self.on_ptt_end
                cb_wake = self.on_wake_suppress
                cb_complete = self.on_ptt_complete
                out_transition = "end"

        if out_transition == "tail":
            self._safe_call(cb_tail, snap)
            return True, None, prior_state

        self._safe_call(cb_finalize, snap)
        self._safe_call(cb_end)
        self._safe_call(cb_wake, False)
        self._safe_call(cb_complete, prior_muted, prior_state)
        return True, prior_muted, prior_state

    def _finish_tail(self, tail_gen: int) -> None:
        with self._lock:
            if tail_gen != self._tail_gen or self._phase != "TAIL":
                return
            self._tail_timer = None
            prior_muted = self._prior_muted
            prior_state = self._prior_state
            self._phase = "IDLE"
            self._source = None
            self._prior_muted = None
            self._wake_suppressed = False
            self._last_transition = "PTT_END"
            snap = self._snapshot_locked()
            cb_finalize = self.on_ptt_finalize
            cb_end = self.on_ptt_end
            cb_wake = self.on_wake_suppress
            cb_complete = self.on_ptt_complete

        self._safe_call(cb_finalize, snap)
        self._safe_call(cb_end)
        self._safe_call(cb_wake, False)
        self._safe_call(cb_complete, prior_muted, prior_state)

    def force_release(self) -> tuple[bool, Optional[bool], str]:
        """Cancel any pending tail timer and unconditionally release PTT."""
        return self.stop(force=True)
