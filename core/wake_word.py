"""
Wake-word detection, transcript matcher, and suppression/cooldown controller
for VISION ("Hey VISION" / "Hi VISION").

Zero new third-party dependencies:
- Uses pure-Python transcript normalization & regex matching for "Hey VISION" /
  "Hi VISION" (plus common STT phonetic misrecognitions) and extracts trailing
  commands cleanly.
- Optionally uses an already-cached local Vosk model (from `vosk`, already in
  requirements.txt) when present on disk; falls back gracefully without
  blocking startup or raising errors when no local model is cached.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Optional

# Common STT phonetic misrecognitions for "vision" paired with hey/hi.
_VISION_VARIANTS = (
    "vision",
    "visions",
    "vizion",
    "vition",
    "vishun",
    "vijion",
    "vison",
    "vizhun",
    "vission",
    "vishan",
    "vesion",
    "mission",  # only matched when directly preceded by hey/hi
)

_WAKE_RE = re.compile(
    r"(?:^|\b)(?:hey|hi)\s+(?:" + "|".join(_VISION_VARIANTS) + r")\b",
    re.IGNORECASE,
)

# Normalized punctuation stripper for matching while preserving word boundaries.
_CLEAN_RE = re.compile(r"[^\w\s]", re.UNICODE)
_SPACE_RE = re.compile(r"\s+")


def normalize_wake_text(text: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace for wake matching."""
    cleaned = _CLEAN_RE.sub(" ", (text or "").lower())
    return _SPACE_RE.sub(" ", cleaned).strip()


def match_wake_phrase(text: str) -> tuple[bool, str]:
    """
    Detect 'Hey VISION' / 'Hi VISION' (with safe phonetic tolerance).

    Returns `(matched, trailing_command)` where `trailing_command` preserves
    the user's remaining words from the original utterance after the wake phrase.
    False positives like 'television', 'nice vision', or 'hello there' do not match.
    """
    raw = (text or "").strip()
    if not raw:
        return False, ""

    # First try matching on punctuation-normalized tokens while tracking spans,
    # or match directly with a regex allowing optional punctuation between hey/hi and vision.
    direct_re = re.compile(
        r"(?:^|\b)(?:hey|hi)[\s,.:;!?-]+(?:" + "|".join(_VISION_VARIANTS) + r")\b[\s,.:;!?-]*",
        re.IGNORECASE,
    )
    m = direct_re.search(raw)
    if m:
        trailing = raw[m.end() :].strip()
        return True, trailing

    norm = normalize_wake_text(raw)
    m_norm = _WAKE_RE.search(norm)
    if m_norm:
        trailing = norm[m_norm.end() :].strip()
        return True, trailing

    return False, ""


def find_local_vosk_model() -> Optional[Path]:
    """
    Look for an already-cached local Vosk model directory on disk without
    triggering a blocking network download.
    """
    candidates: list[Path] = []
    base = Path(__file__).resolve().parent.parent
    for sub in ("models", "config/models"):
        d = base / sub
        if d.is_dir():
            for child in sorted(d.iterdir()):
                if child.is_dir() and "vosk" in child.name.lower():
                    candidates.append(child)

    vosk_cache = Path.home() / ".cache" / "vosk"
    if vosk_cache.is_dir():
        for child in sorted(vosk_cache.iterdir()):
            if child.is_dir() and "vosk" in child.name.lower():
                candidates.append(child)

    for cand in candidates:
        if (cand / "conf").is_dir() or (cand / "am").is_dir():
            return cand
    return None


class WakeWordController:
    """
    Thread-safe wake-word state machine with PTT suppression, speech-echo
    cooldown, trigger debounce, and active command-window timer.
    """

    def __init__(
        self,
        enabled: bool = False,
        post_speech_cooldown_s: float = 1.5,
        trigger_cooldown_s: float = 2.0,
        command_window_s: float = 7.0,
        on_wake_detected: Optional[Callable[[str, str], None]] = None,
        on_window_timeout: Optional[Callable[[], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._enabled = bool(enabled)
        self._suppressed = False
        self._is_speaking = False
        self._phone_active = False
        self._post_speech_cooldown_s = max(0.0, float(post_speech_cooldown_s))
        self._trigger_cooldown_s = max(0.0, float(trigger_cooldown_s))
        self._command_window_s = max(1.0, float(command_window_s))

        self._last_speech_end = 0.0
        self._last_trigger_at = 0.0
        self._window_active = False
        self._window_gen = 0
        self._window_timer: Optional[threading.Timer] = None
        self._last_event = "INIT"

        self.on_wake_detected = on_wake_detected
        self.on_window_timeout = on_window_timeout
        self.on_log = on_log

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    @property
    def suppressed(self) -> bool:
        with self._lock:
            return self._suppressed

    @property
    def in_command_window(self) -> bool:
        with self._lock:
            return self._window_active

    def _emit_log(self, msg: str) -> None:
        cb = self.on_log
        if cb:
            try:
                cb(msg)
            except Exception:
                pass

    def _cancel_timer_locked(self) -> None:
        self._window_gen += 1
        t = self._window_timer
        self._window_timer = None
        if t is not None:
            try:
                t.cancel()
            except Exception:
                pass

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            desired = bool(enabled)
            if desired == self._enabled:
                return
            self._enabled = desired
            if not desired:
                self._cancel_timer_locked()
                self._window_active = False
            self._last_event = f"WAKE_ENABLED={desired}"
        self._emit_log(f"[WAKE] WAKE_ENABLED={desired}")

    def set_suppressed(self, suppressed: bool) -> None:
        """Hook wired to Step 2's `on_wake_suppress(bool)` (PTT active/draining)."""
        with self._lock:
            desired = bool(suppressed)
            if desired == self._suppressed:
                return
            self._suppressed = desired
            if desired and self._window_active:
                self._cancel_timer_locked()
                self._window_active = False
            self._last_event = f"WAKE_SUPPRESSED={desired}"
        self._emit_log(f"[WAKE] WAKE_SUPPRESSED={desired}")

    def set_speaking(self, speaking: bool) -> None:
        with self._lock:
            now = time.monotonic()
            was = self._is_speaking
            self._is_speaking = bool(speaking)
            if was and not self._is_speaking:
                self._last_speech_end = now

    def set_phone_active(self, active: bool) -> None:
        with self._lock:
            self._phone_active = bool(active)

    def note_user_activity(self) -> None:
        """Extend the active listening window while the user is speaking a command."""
        with self._lock:
            if not self._enabled or not self._window_active:
                return
            self._schedule_window_locked()

    def _schedule_window_locked(self) -> None:
        self._cancel_timer_locked()
        self._window_active = True
        gen = self._window_gen
        t = threading.Timer(self._command_window_s, self._on_timeout, args=(gen,))
        t.daemon = True
        self._window_timer = t
        t.start()

    def _on_timeout(self, gen: int) -> None:
        with self._lock:
            if gen != self._window_gen or not self._window_active:
                return
            self._window_timer = None
            self._window_active = False
            self._last_event = "WAKE_WINDOW_TIMEOUT"
            cb = self.on_window_timeout
        self._emit_log("[WAKE] WAKE_WINDOW_TIMEOUT")
        if cb:
            try:
                cb()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._cancel_timer_locked()
            self._window_active = False

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled":        self._enabled,
                "suppressed":     self._suppressed,
                "is_speaking":    self._is_speaking,
                "phone_active":   self._phone_active,
                "window_active":  self._window_active,
                "last_event":     self._last_event,
            }

    def process_transcript(
        self,
        text: str,
        source: str = "live",
    ) -> tuple[bool, str]:
        """
        Inspect candidate transcript text for 'Hey VISION' / 'Hi VISION'.

        Returns `(triggered, trailing_command)`.
        Respects enabled state, PTT suppression, speaking/echo cooldown,
        phone-call active state, and trigger debounce.
        """
        with self._lock:
            if not self._enabled:
                return False, ""

        matched, trailing = match_wake_phrase(text)
        if not matched:
            return False, ""

        now = time.monotonic()
        with self._lock:
            if not self._enabled:
                return False, ""
            if self._suppressed:
                self._last_event = "WAKE_COOLDOWN_SKIP:suppressed"
                skip_msg = "[WAKE] WAKE_COOLDOWN_SKIP reason=suppressed"
                log_skip = True
            elif self._is_speaking:
                self._last_event = "WAKE_COOLDOWN_SKIP:speaking"
                skip_msg = "[WAKE] WAKE_COOLDOWN_SKIP reason=speaking"
                log_skip = True
            elif self._phone_active:
                self._last_event = "WAKE_COOLDOWN_SKIP:phone_active"
                skip_msg = "[WAKE] WAKE_COOLDOWN_SKIP reason=phone_active"
                log_skip = True
            elif self._last_speech_end > 0 and (now - self._last_speech_end) < self._post_speech_cooldown_s:
                self._last_event = "WAKE_COOLDOWN_SKIP:post_speech"
                skip_msg = "[WAKE] WAKE_COOLDOWN_SKIP reason=post_speech"
                log_skip = True
            elif self._last_trigger_at > 0 and (now - self._last_trigger_at) < self._trigger_cooldown_s:
                self._last_event = "WAKE_COOLDOWN_SKIP:debounce"
                skip_msg = "[WAKE] WAKE_COOLDOWN_SKIP reason=debounce"
                log_skip = True
            else:
                log_skip = False
                skip_msg = ""
                self._last_trigger_at = now
                self._last_event = f"WAKE_MATCH:{source}"
                self._schedule_window_locked()
                cb = self.on_wake_detected

        if log_skip:
            self._emit_log(skip_msg)
            return False, ""

        self._emit_log(f"[WAKE] WAKE_MATCH source={source} trailing={trailing!r}")
        if cb:
            try:
                cb(trailing, source)
            except Exception:
                pass
        return True, trailing


class LocalWakeEngine:
    """
    Optional local streaming wake-word listener backed by a cached Vosk model.
    Never blocks startup to download models; degrades cleanly when unavailable.
    """

    def __init__(self, controller: WakeWordController) -> None:
        self._controller = controller
        self._rec = None
        self._available = False
        self._status = "uninitialized"
        self._lock = threading.Lock()
        self._init_engine()

    @property
    def available(self) -> bool:
        return self._available

    @property
    def status(self) -> str:
        return self._status

    def _init_engine(self) -> None:
        model_dir = find_local_vosk_model()
        if model_dir is None:
            self._status = "no cached local Vosk model; using Live transcript wake gating"
            self._controller._emit_log(f"[WAKE] {self._status}")
            return

        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel

            SetLogLevel(-1)
            model = Model(str(model_dir))
            grammar = json.dumps(["hey vision", "hi vision", "[unk]"])
            self._rec = KaldiRecognizer(model, 16000, grammar)
            self._available = True
            self._status = f"local Vosk grammar ready ({model_dir.name})"
            self._controller._emit_log(f"[WAKE] {self._status}")
        except Exception as exc:
            self._rec = None
            self._available = False
            self._status = f"local wake engine unavailable ({exc}); using fallback"
            self._controller._emit_log(f"[WAKE] WARNING {self._status}")

    def feed_audio(self, pcm_bytes: bytes) -> tuple[bool, str]:
        """Feed raw 16kHz mono int16 PCM bytes into the local recognizer."""
        if not self._available or self._rec is None or not pcm_bytes:
            return False, ""
        with self._lock:
            try:
                if self._rec.AcceptWaveform(pcm_bytes):
                    txt = json.loads(self._rec.Result()).get("text", "")
                else:
                    txt = json.loads(self._rec.PartialResult()).get("partial", "")
            except Exception:
                return False, ""

        if not txt or txt == "[unk]":
            return False, ""
        triggered, trailing = self._controller.process_transcript(txt, source="local")
        if triggered:
            with self._lock:
                try:
                    self._rec.Reset()
                except Exception:
                    pass
        return triggered, trailing
