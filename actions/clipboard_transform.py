"""
Instant Bilingual Clipboard Translator & Rewrite Bar for VISION.

Transforms the current Windows clipboard text (or an optional 1-based `#index`
from `memory/clipboard_history.py`) using Gemini text generation, writes the
result back to the Windows clipboard, records it in clipboard history, emits a
Dynamic Island toast, and logs status to `memory/task_history.py`.

Supported modes:
- to_tamil
- to_english
- rewrite_polite
- rewrite_short
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Callable, Optional

from memory.clipboard_history import (
    _read_clipboard_text_safe,
    get_clipboard_item,
    record_clipboard_item,
)
from memory.task_history import record_task

VALID_MODES: tuple[str, ...] = (
    "to_tamil",
    "to_english",
    "rewrite_polite",
    "rewrite_short",
)

_MODE_PROMPTS: dict[str, str] = {
    "to_tamil": (
        "Translate the following text into natural, clear Tamil. "
        "Return ONLY the translated Tamil text with no preamble or quotes."
    ),
    "to_english": (
        "Translate the following text into natural, clear English. "
        "Return ONLY the translated English text with no preamble or quotes."
    ),
    "rewrite_polite": (
        "Rewrite the following message to be polite, warm, and clear (suitable for WhatsApp). "
        "Keep the same language as the input (English or Tamil). Return ONLY the rewritten text."
    ),
    "rewrite_short": (
        "Rewrite the following text to be concise and short while keeping the key meaning. "
        "Keep the same language as the input (English or Tamil). Return ONLY the rewritten text."
    ),
}


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def _get_api_key() -> str:
    cfg = _base_dir() / "config" / "api_keys.json"
    if cfg.is_file():
        try:
            return str(json.loads(cfg.read_text(encoding="utf-8")).get("gemini_api_key", "") or "")
        except Exception:
            pass
    return ""


def _write_clipboard_text(text: str) -> bool:
    """Write Unicode text back to the Windows clipboard safely."""
    try:
        import ctypes

        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_bool
        user32.EmptyClipboard.argtypes = []
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.argtypes = []

        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]

        data = (text + "\0").encode("utf-16-le")
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(hmem)

        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            user32.SetClipboardData(CF_UNICODETEXT, hmem)
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        pass

    try:
        import pyperclip

        pyperclip.copy(text)
        return True
    except Exception:
        return False


def _generate_with_gemini(prompt: str, text: str) -> str:
    api_key = _get_api_key()
    if not api_key:
        raise RuntimeError("Missing gemini_api_key in config/api_keys.json")
    from google import genai

    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"{prompt}\n\n---\n{text}",
    )
    out = (getattr(resp, "text", "") or "").strip()
    if not out:
        raise RuntimeError("Empty response from Gemini.")
    return out


def transform_clipboard(
    mode: str,
    index: Optional[int] = None,
    player: Any = None,
    text_override: Optional[str] = None,
    generator: Optional[Callable[[str, str], str]] = None,
    history_path: Optional[Path] = None,
) -> str:
    """
    Transform clipboard text (or `#index` from clipboard history) and write the
    result back to the Windows clipboard.
    """
    norm_mode = (mode or "").strip().lower().replace("-", "_").replace(" ", "_")
    if norm_mode not in VALID_MODES:
        msg = f"Unsupported clipboard transform mode '{mode}'. Use one of: {', '.join(VALID_MODES)}."
        record_task("clipboard_transform", "Not Complete", detail=f"bad mode: {mode}")
        return msg

    if text_override is not None:
        source_text = str(text_override).strip()
    elif index is not None:
        item = get_clipboard_item(int(index), path=history_path)
        if item is None:
            msg = f"Clipboard history item #{index} was not found."
            record_task("clipboard_transform", "Not Complete", detail=f"missing #{index}")
            return msg
        source_text = str(item.get("text", "")).strip()
    else:
        source_text = (_read_clipboard_text_safe() or "").strip()

    if not source_text:
        msg = "Your clipboard is empty. Copy some text first, then try again."
        record_task("clipboard_transform", "Not Complete", detail="empty clipboard")
        return msg

    prompt = _MODE_PROMPTS[norm_mode]
    gen = generator or _generate_with_gemini
    try:
        transformed = gen(prompt, source_text).strip()
    except Exception as exc:
        msg = f"Clipboard transform failed: {exc}"
        record_task("clipboard_transform", "Not Complete", detail=str(exc)[:100])
        return msg

    if not transformed:
        msg = "Clipboard transform returned empty text."
        record_task("clipboard_transform", "Not Complete", detail="empty result")
        return msg

    copied = _write_clipboard_text(transformed) if text_override is None or generator is None else True
    if not copied:
        msg = f"Transformed text is ready, but writing to clipboard failed: {transformed[:80]}"
        record_task("clipboard_transform", "Not Complete", detail="clipboard write failed")
        return msg

    record_clipboard_item(transformed, kind="text", path=history_path)
    if player is not None:
        if hasattr(player, "show_island_toast"):
            try:
                player.show_island_toast("Clipboard ready to paste")
            except Exception:
                pass
        if hasattr(player, "write_log"):
            try:
                player.write_log(f"SYS: [CLIP] {norm_mode} -> Clipboard ready to paste")
            except Exception:
                pass

    record_task("clipboard_transform", "Complete", detail=f"{norm_mode}: {transformed[:80]}")
    preview = transformed if len(transformed) <= 100 else transformed[:97] + "..."
    return f"Clipboard ready to paste ({norm_mode}): {preview}"
