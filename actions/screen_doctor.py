"""
Screen Context & Instant Error Doctor for VISION.

Captures the active foreground window (falling back to full screen) using
already-installed `PIL.ImageGrab` / `mss`, sends the PNG image + optional
question to Gemini, returns a concise spoken-friendly English or Tamil summary,
and optionally copies any suggested code fix / command straight to the Windows
clipboard (showing the Dynamic Island toast "Fix copied to clipboard").
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable, Optional

from actions.clipboard_transform import _get_api_key, _write_clipboard_text
from memory.task_history import record_task


def _get_foreground_window_info() -> dict[str, Any]:
    """Return {"hwnd": int, "title": str, "rect": tuple[int,int,int,int]|None}."""
    info: dict[str, Any] = {"hwnd": 0, "title": "", "rect": None}
    if sys.platform != "win32":
        return info
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL

        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            return info
        info["hwnd"] = hwnd
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            info["title"] = (buf.value or "").strip()
        rect = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w >= 60 and h >= 60:
                info["rect"] = (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        pass
    return info


def _capture_region_png(rect: Optional[tuple[int, int, int, int]] = None) -> tuple[bytes, str]:
    """Capture foreground window bounds (or full screen) as PNG bytes."""
    # 1. Try PIL.ImageGrab first
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(bbox=rect, all_screens=True) if rect else ImageGrab.grab(all_screens=True)
        # Keep image reasonably sized for fast Gemini response
        if img.width > 1600:
            ratio = 1600.0 / float(img.width)
            img = img.resize((1600, max(1, int(img.height * ratio))))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), "window" if rect else "fullscreen"
    except Exception:
        pass

    # 2. Try mss fallback
    try:
        import mss
        import mss.tools

        with mss.mss() as sct:
            if rect:
                l, t, r, b = rect
                mon = {"left": l, "top": t, "width": max(1, r - l), "height": max(1, b - t)}
            else:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            raw = sct.grab(mon)
            return mss.tools.to_png(raw.rgb, raw.size), "window" if rect else "fullscreen"
    except Exception as exc:
        raise RuntimeError(f"Screen capture failed: {exc}") from exc


def _extract_code_fix(text: str) -> str:
    """Pull the first fenced code block or command from Gemini's response, if any."""
    m = re.search(r"```(?:\w+)?\s*\n(.*?)```", text or "", re.DOTALL)
    if m:
        return m.group(1).strip()
    return ""


def _analyze_with_gemini(image_bytes: bytes, prompt: str, title: str = "") -> str:
    api_key = _get_api_key()
    if not api_key:
        raise RuntimeError("Missing gemini_api_key in config/api_keys.json")
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    ctx_line = f"Active window title: '{title}'.\n" if title else ""
    full_prompt = (
        f"{ctx_line}{prompt}\n"
        "Respond concisely (2-4 spoken-friendly sentences) in English, or in Tamil if the question is in Tamil. "
        "Do NOT use Indonesian, Malay, Hindi, or any other language. "
        "If there is a direct code fix or terminal command to apply, include it in ONE short fenced code block."
    )
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
            full_prompt,
        ],
    )
    out = (getattr(resp, "text", "") or "").strip()
    if not out:
        raise RuntimeError("Empty response from Gemini.")
    return out


def analyze_active_screen(
    question: Optional[str] = None,
    copy_fix: bool = False,
    player: Any = None,
    analyzer: Optional[Callable[[bytes, str, str], str]] = None,
    capture_fn: Optional[Callable[[Optional[tuple[int, int, int, int]]], tuple[bytes, str]]] = None,
    clipboard_fn: Optional[Callable[[str], bool]] = None,
) -> str:
    """
    Capture and diagnose the active window (or full screen) with Gemini.
    Copies any suggested fix/command to clipboard when present or when `copy_fix=True`.
    """
    win_info = _get_foreground_window_info()
    title = str(win_info.get("title") or "")
    rect = win_info.get("rect")

    prompt = (question or "").strip() or (
        "Explain what is currently visible on this screen. If there is an error, stack trace, "
        "warning, or code issue in VS Code, terminal, or browser, diagnose the root cause and suggest the fix."
    )

    cap = capture_fn or _capture_region_png
    try:
        img_bytes, scope = cap(rect)
    except Exception as exc:
        # Retry full screen if window bbox failed
        if rect is not None and capture_fn is None:
            try:
                img_bytes, scope = cap(None)
            except Exception as exc2:
                msg = f"Could not capture screen: {exc2}"
                record_task("screen_doctor", "Not Complete", detail=str(exc2)[:100])
                return msg
        else:
            msg = f"Could not capture screen: {exc}"
            record_task("screen_doctor", "Not Complete", detail=str(exc)[:100])
            return msg

    analyze = analyzer or _analyze_with_gemini
    try:
        raw_reply = analyze(img_bytes, prompt, title).strip()
    except Exception as exc:
        msg = f"Screen analysis failed: {exc}"
        record_task("screen_doctor", "Not Complete", detail=str(exc)[:100])
        return msg

    fix = _extract_code_fix(raw_reply)
    copied_msg = ""
    if fix or copy_fix:
        to_copy = fix if fix else raw_reply
        write_cb = clipboard_fn or _write_clipboard_text
        try:
            if write_cb(to_copy):
                copied_msg = " (Fix copied to clipboard.)"
                if player is not None and hasattr(player, "show_island_toast"):
                    try:
                        player.show_island_toast("Fix copied to clipboard")
                    except Exception:
                        pass
        except Exception:
            pass

    # Strip fenced code blocks from the spoken summary so TTS stays concise
    spoken = re.sub(r"```(?:\w+)?\s*\n.*?```", "", raw_reply, flags=re.DOTALL).strip()
    spoken = re.sub(r"\s+", " ", spoken).strip()
    if not spoken:
        spoken = "I analyzed the screen and placed the suggested fix on your clipboard." if copied_msg else raw_reply[:300]

    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: [SCREEN_DOCTOR] scope={scope} title='{title[:40]}'{copied_msg}")
        except Exception:
            pass

    record_task("screen_doctor", "Complete", detail=f"{scope}: {title[:60]}")
    return f"{spoken}{copied_msg}"
