"""
Thread-safe clipboard history ("All Paste") ring buffer for VISION.

Zero third-party dependencies — Python standard library only.
Provides deduplication, whitespace guards, secret/token detection heuristics,
`items()`, `clear()`, and bounded capacity (default 25 entries).
"""
from __future__ import annotations

from collections import deque
from datetime import datetime
import re
import threading
from typing import Any, Optional

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9\-_]{16,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z0-9 ]+ PRIVATE KEY-----"),
    re.compile(r"(?i)(?:api[_-]?key|secret|password|access[_-]?token)\s*[:=]\s*['\"]?\S{8,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-_\.=]{20,}"),
)


def looks_like_secret(text: str) -> bool:
    """Best-effort heuristic to flag copied API keys, tokens, or passwords."""
    if not text or len(text) < 12:
        return False
    return any(pat.search(text) for pat in _SECRET_PATTERNS)


def _make_preview(text: str, is_secret: bool, max_len: int = 72) -> str:
    if is_secret:
        return "[REDACTED — possible secret]"
    single = re.sub(r"\s+", " ", text).strip()
    if len(single) <= max_len:
        return single
    return single[: max_len - 1] + "…"


class ClipboardHistory:
    """Thread-safe newest-first clipboard ring buffer with deduplication."""

    def __init__(self, max_items: int = 25, skip_secrets: bool = False) -> None:
        self._lock = threading.RLock()
        self._max_items = max(1, int(max_items))
        self._skip_secrets = bool(skip_secrets)
        self._entries: deque[dict[str, Any]] = deque(maxlen=self._max_items)

    @property
    def max_items(self) -> int:
        return self._max_items

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def add(self, text: str, source: str = "system") -> bool:
        """
        Add copied text to history.

        Returns True when stored or promoted, False when ignored (empty,
        whitespace-only, secret when `skip_secrets=True`, or already newest).
        """
        if not isinstance(text, str):
            return False
        stripped = text.strip()
        if not stripped:
            return False

        is_secret = looks_like_secret(stripped)
        if is_secret and self._skip_secrets:
            return False

        now_ts = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            if self._entries and self._entries[0]["text"] == text:
                return False

            # Deduplicate: remove any older copy and promote to newest.
            existing = [e for e in self._entries if e["text"] != text]
            self._entries.clear()
            self._entries.append({
                "text":      text,
                "preview":   _make_preview(text, is_secret=is_secret),
                "ts":        now_ts,
                "is_secret": is_secret,
                "source":    source,
            })
            for e in existing[: self._max_items - 1]:
                self._entries.append(e)
            return True

    def items(self, limit: Optional[int] = None) -> list[dict[str, Any]]:
        """Return newest-first copy of history entries."""
        with self._lock:
            out = [dict(e) for e in self._entries]
        if limit is not None and limit >= 0:
            return out[:limit]
        return out

    def remove(self, index: int) -> bool:
        """Remove entry at newest-first `index`. Returns True if removed."""
        with self._lock:
            if index < 0 or index >= len(self._entries):
                return False
            entries = list(self._entries)
            del entries[index]
            self._entries.clear()
            self._entries.extend(entries)
            return True

    def clear(self) -> None:
        """Remove all stored clipboard entries."""
        with self._lock:
            self._entries.clear()
