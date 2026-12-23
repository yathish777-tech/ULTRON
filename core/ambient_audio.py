"""
Procedural Ambient Soundscapes / Focus Audio Mixer for VISION.

Zero external MP3 assets or third-party dependencies — synthesizes compact
looping 16-bit PCM WAV files (`rain`, `brown_noise`, `lofi_hum`) using Python's
stdlib (`wave`, `struct`, `math`, `random`) and plays them asynchronously via
`winsound` on Windows (with graceful no-op fallback if unavailable).

Supports auto-ducking (`set_ducked(True/False)`) so volume lowers gently while
VISION is speaking and restores afterward.
"""
from __future__ import annotations

import math
from pathlib import Path
import random
import struct
import sys
import tempfile
import threading
from typing import Any, Callable, Optional
import wave

AVAILABLE_SOUNDS: tuple[str, ...] = ("rain", "brown_noise", "lofi_hum", "off")
_SAMPLE_RATE = 22050
_DURATION_S = 3.0
_DUCK_FACTOR = 0.25


def _synthesize_samples(sound_name: str, num_samples: int) -> list[float]:
    """Generate deterministic normalized mono samples in [-1.0, 1.0]."""
    rng = random.Random(42 if sound_name == "rain" else 77)
    out: list[float] = []

    if sound_name == "brown_noise":
        last = 0.0
        for _ in range(num_samples):
            last = (last + 0.04 * rng.uniform(-1.0, 1.0)) / 1.04
            out.append(max(-1.0, min(1.0, last * 4.5)))
    elif sound_name == "rain":
        # Soft pink-ish filtered noise with occasional tiny droplet taps
        b0 = b1 = b2 = 0.0
        for i in range(num_samples):
            w = rng.uniform(-1.0, 1.0)
            b0 = 0.997 * b0 + w * 0.029
            b1 = 0.985 * b1 + w * 0.032
            b2 = 0.950 * b2 + w * 0.048
            s = (b0 + b1 + b2 + w * 0.08) * 1.4
            if rng.random() < 0.0007:
                s += 0.25 * math.sin(i * 0.6)
            out.append(max(-1.0, min(1.0, s)))
    elif sound_name == "lofi_hum":
        # Warm subtle lo-fi drone (C major7-ish low sine harmonics + faint vinyl warmth)
        freqs = (110.0, 164.81, 220.0, 246.94)
        for i in range(num_samples):
            t = i / _SAMPLE_RATE
            lfo = 0.85 + 0.15 * math.sin(2.0 * math.pi * (t / _DURATION_S))
            val = sum(math.sin(2.0 * math.pi * f * t) for f in freqs) / len(freqs)
            val = val * 0.48 * lfo + rng.uniform(-0.015, 0.015)
            out.append(max(-1.0, min(1.0, val)))
    else:
        return [0.0] * num_samples

    # Crossfade edges gently so loop point is seamless
    fade = min(1024, num_samples // 10)
    for i in range(fade):
        w = i / float(fade)
        out[i] *= w
        out[num_samples - 1 - i] *= w
    return out


class AmbientAudioPlayer:
    """Thread-safe procedural ambient soundscape player with auto-ducking."""

    def __init__(
        self,
        initial_volume: float = 0.35,
        cache_dir: Optional[Path] = None,
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._sound = "off"
        self._volume = max(0.0, min(1.0, float(initial_volume)))
        self._ducked = False
        self._cache_dir = Path(cache_dir) if cache_dir else Path(tempfile.gettempdir()) / "vision_ambient"
        self._base_samples: dict[str, list[float]] = {}
        self._logger = logger
        self._active_wav: Optional[Path] = None

    def _log(self, msg: str) -> None:
        if self._logger:
            try:
                self._logger(msg)
            except Exception:
                pass
        else:
            print(msg)

    @property
    def current_sound(self) -> str:
        with self._lock:
            return self._sound

    @property
    def volume(self) -> float:
        with self._lock:
            return self._volume

    @property
    def ducked(self) -> bool:
        with self._lock:
            return self._ducked

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            eff = self._volume * (_DUCK_FACTOR if self._ducked else 1.0)
            return {
                "sound": self._sound,
                "volume": round(self._volume, 2),
                "ducked": self._ducked,
                "effective_volume": round(eff, 2),
            }

    def _write_scaled_wav(self, sound_name: str, gain: float) -> Path:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        if sound_name not in self._base_samples:
            self._base_samples[sound_name] = _synthesize_samples(
                sound_name, int(_SAMPLE_RATE * _DURATION_S)
            )
        samples = self._base_samples[sound_name]
        pct = int(round(max(0.0, min(1.0, gain)) * 100))
        wav_path = self._cache_dir / f"{sound_name}_{pct}.wav"
        if not wav_path.is_file():
            pcm = bytearray()
            scale = 32767.0 * max(0.0, min(1.0, gain))
            for s in samples:
                iv = int(max(-32767, min(32767, s * scale)))
                pcm.extend(struct.pack("<h", iv))
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(_SAMPLE_RATE)
                wf.writeframes(bytes(pcm))
        return wav_path

    def _start_backend(self, wav_path: Path) -> bool:
        if sys.platform != "win32":
            return False
        try:
            import winsound

            flags = (
                winsound.SND_FILENAME
                | winsound.SND_ASYNC
                | winsound.SND_LOOP
                | winsound.SND_NODEFAULT
            )
            winsound.PlaySound(str(wav_path), flags)
            return True
        except Exception as exc:
            self._log(f"[AMBIENT] Audio backend unavailable: {exc}")
            return False

    def _stop_backend(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import winsound

            winsound.PlaySound(None, 0)
        except Exception:
            pass

    def play(self, sound_name: str) -> str:
        norm = (sound_name or "off").strip().lower().replace(" ", "_").replace("-", "_")
        if norm in ("none", "stop", "silence", "mute", "off"):
            return self.stop()
        # Friendly aliases
        if "rain" in norm:
            norm = "rain"
        elif "brown" in norm or "noise" in norm:
            norm = "brown_noise"
        elif "lofi" in norm or "lo_fi" in norm or "hum" in norm or "focus" in norm:
            norm = "lofi_hum"

        if norm not in AVAILABLE_SOUNDS:
            return f"Unknown ambient sound '{sound_name}'. Choose: {', '.join(AVAILABLE_SOUNDS)}."

        with self._lock:
            self._sound = norm
            eff = self._volume * (_DUCK_FACTOR if self._ducked else 1.0)
        wav_path = self._write_scaled_wav(norm, eff)
        self._active_wav = wav_path
        ok = self._start_backend(wav_path)
        label = norm.replace("_", " ")
        if ok:
            self._log(f"[AMBIENT] Playing {label} (vol={int(round(eff * 100))}%)")
            return f"Playing ambient sound: {label}."
        self._log(f"[AMBIENT] Prepared {label} (audio playback backend unavailable)")
        return f"Ambient sound set to {label} (backend unavailable on this system)."

    def stop(self) -> str:
        with self._lock:
            was = self._sound
            self._sound = "off"
        if was != "off":
            self._stop_backend()
            self._log("[AMBIENT] Stopped.")
        return "Ambient background sound stopped."

    def set_volume(self, volume: float) -> float:
        clamped = max(0.0, min(1.0, float(volume)))
        with self._lock:
            self._volume = clamped
            sound = self._sound
            eff = self._volume * (_DUCK_FACTOR if self._ducked else 1.0)
        if sound != "off":
            wav_path = self._write_scaled_wav(sound, eff)
            self._active_wav = wav_path
            self._start_backend(wav_path)
        return clamped

    def set_ducked(self, ducked: bool) -> None:
        """Lower volume gently while VISION is speaking, restore afterward."""
        flag = bool(ducked)
        with self._lock:
            if self._ducked == flag:
                return
            self._ducked = flag
            sound = self._sound
            eff = self._volume * (_DUCK_FACTOR if self._ducked else 1.0)
        if sound != "off":
            wav_path = self._write_scaled_wav(sound, eff)
            self._active_wav = wav_path
            self._start_backend(wav_path)
