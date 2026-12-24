"""
Dev Relay for VISION — Copy prompts or commands from Claude, Gemini, or ChatGPT
(or clipboard history) and paste safely into VS Code Antigravity or Integrated
Terminal.

Design principles:
- Zero bare Windows-key / Start Menu presses (100% silent window lookup/focus).
- Safe defaults: `auto_submit=False` for Antigravity, `auto_run=False` for Terminal.
- Hard destructive-command guard: NEVER presses Enter on dangerous commands even
  when `auto_run=True`.
- Safe terminal focusing via Command Palette (`Terminal: Focus Terminal`) instead
  of blindly toggling `Ctrl+``.
- Preserves prior clipboard if a UIA/Vision copy click fails.
- Zero new third-party dependencies (reuses stdlib, `pyautogui`, `uiautomation`,
  `PIL`/`mss`, and `google-genai` already installed in `.venv`).
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable, Optional

from actions.clipboard_transform import _write_clipboard_text
from actions.open_app import find_existing_app_hwnd, focus_existing_app_window
from actions.screen_doctor import _capture_region_png
from memory.clipboard_history import _read_clipboard_text_safe, get_clipboard_item
from memory.config_manager import get_gemini_key
from memory.task_history import record_task

_FENCE_BLOCK_RE = re.compile(r"^\s*```([A-Za-z0-9_+-]*)\s*\n(.*?)\n?```\s*$", re.DOTALL)
_PS_PROMPT_RE = re.compile(r"^PS\s+(?:[A-Za-z]:\\[^>]*|>)\s*>\s*", re.IGNORECASE)
_PS_SHORT_PROMPT_RE = re.compile(r"^PS>\s*", re.IGNORECASE)
_SH_PROMPT_RE = re.compile(r"^\$\s+")

_COMMAND_LABELS = {"powershell", "pwsh", "bash", "sh", "cmd", "shell", "terminal", "bat", "zsh"}
_PROMPT_LABELS = {"plaintext", "text", "markdown", "md", "prompt"}

_DESTRUCTIVE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\brm\s+-rf\b",
        r"\brm\s+-fr\b",
        r"\bremove-item\s+.*-recurse\b",
        r"\bdel\s+/s\b",
        r"\brmdir\s+/s\b",
        r"\brd\s+/s\b",
        r"\bformat\s+",
        r"\bdiskpart\b",
        r"\bgit\s+push\s+--force\b",
        r"\bgit\s+push\s+-f\b",
        r"\bgit\s+reset\s+--hard\b",
        r"\bgit\s+clean\s+-fd\b",
        r"\bshutdown\b",
        r"\brestart-computer\b",
        r"\bdrop\s+table\b",
        r"\bdrop\s+database\b",
    )
)

_AI_SOURCES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "gemini": (("gemini", "google gemini"), ("gemini.exe",)),
    "claude": (("claude",), ("claude.exe",)),
    "chatgpt": (("chatgpt",), ("chatgpt.exe",)),
}
_CAPTION_NOISE = {"minimize", "maximize", "restore", "close"}
VISION_MODEL = "gemini-3.5-flash-lite"
_CLIPBOARD_POLL_TIMEOUT_S = 1.2


def _toast(player: Any, text: str) -> None:
    if player is not None and hasattr(player, "show_island_toast"):
        try:
            player.show_island_toast(text[:56])
        except Exception:
            pass


def _log(player: Any, msg: str) -> None:
    print(msg)
    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: {msg}")
        except Exception:
            pass


def clean_relay_text(text: str, target: str = "antigravity") -> str:
    """
    Normalize relay payload for VS Code Antigravity or Integrated Terminal.
    - Normalizes CRLF -> LF and trims outer blank lines.
    - Unwraps a single outer markdown code fence when the whole payload is fenced.
    - In `terminal` mode, strips leading shell prompt prefixes (`PS ...> `, `$ `)
      without corrupting PowerShell variables like `$env:FOO='bar'`.
    """
    norm = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not norm.strip():
        return ""

    m = _FENCE_BLOCK_RE.match(norm)
    if m:
        norm = m.group(2).strip("\n")

    tgt = (target or "antigravity").strip().lower()
    if tgt == "terminal":
        cleaned_lines: list[str] = []
        for raw_ln in norm.splitlines():
            ln = raw_ln.rstrip()
            if not ln.strip():
                continue
            ln = _PS_PROMPT_RE.sub("", ln)
            ln = _PS_SHORT_PROMPT_RE.sub("", ln)
            # Only strip POSIX `$ ` prompt prefix when `$` is followed by whitespace
            ln = _SH_PROMPT_RE.sub("", ln)
            cleaned_lines.append(ln.strip())
        return "\n".join(cleaned_lines).strip()

    return norm.strip()


def is_destructive_command(text: str) -> bool:
    """Return True if a command matches any destructive/dangerous pattern."""
    raw = str(text or "")
    if not raw.strip():
        return False
    return any(pat.search(raw) for pat in _DESTRUCTIVE_PATTERNS)


def classify_snippet_kind(text: str, label: str = "") -> str:
    """Classify a copied snippet as `'command'` or `'prompt'`."""
    lbl = (label or "").strip().lower()
    if lbl in _COMMAND_LABELS:
        return "command"
    if lbl in _PROMPT_LABELS:
        return "prompt"

    cleaned = clean_relay_text(text, target="antigravity")
    if not cleaned:
        return "prompt"
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    if len(lines) == 1:
        one = lines[0].lower()
        cmd_starts = (
            "git ", "pip ", "python ", "python3 ", "pytest ", "npm ", "npx ",
            "pnpm ", "yarn ", "cd ", "ls ", "dir ", "echo ", "cat ", "type ",
            "get-", "set-", "new-", "remove-", "select-", "docker ", "cargo ",
            "go ", "curl ", "wget ", "mkdir ", "rmdir ", "del ", "copy ", "move ",
            "code ", "$env:",
        )
        if any(one.startswith(p) for p in cmd_starts):
            return "command"
    if len(cleaned) > 180 or any(h in cleaned for h in ("### ", "Goal:", "You are working", "Requirements:")):
        return "prompt"
    return "command" if len(lines) <= 3 and all(not ln.endswith(".") for ln in lines) and "`" not in cleaned else "prompt"


def _get_window_rect(hwnd: int) -> Optional[tuple[int, int, int, int]]:
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL
        r = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(r)) and r.right > r.left and r.bottom > r.top:
            return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        pass
    return None


def _get_foreground_hwnd() -> int:
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _get_process_name_by_pid(pid: int) -> str:
    if pid <= 0 or sys.platform != "win32":
        return ""
    try:
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_bool
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            sz = ctypes.c_uint32(512)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
                return Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        pass
    return ""


def _find_ai_window(source: str = "auto") -> Optional[dict[str, Any]]:
    """
    Silently locate a visible Gemini, Claude, or ChatGPT window (standalone app
    or Chrome/Edge window/PWA), excluding VS Code (`Code.exe`).
    """
    src = (source or "auto").strip().lower()
    if src != "auto" and src not in _AI_SOURCES:
        return None
    if sys.platform != "win32":
        return None

    if src != "auto":
        hwnd = find_existing_app_hwnd(src)
        if hwnd:
            return {"source": src, "hwnd": int(hwnd)}

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        targets = [src] if src != "auto" else ["gemini", "claude", "chatgpt"]
        found: list[dict[str, Any]] = []

        def _cb(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            ln = user32.GetWindowTextLengthW(hwnd)
            if ln <= 0:
                return True
            buf = ctypes.create_unicode_buffer(ln + 1)
            user32.GetWindowTextW(hwnd, buf, ln + 1)
            title = (buf.value or "").strip()
            t_lc = title.lower()
            if "visual studio code" in t_lc:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc = _get_process_name_by_pid(int(pid.value))
            if proc == "code.exe":
                return True
            for key in targets:
                title_needles, proc_needles = _AI_SOURCES[key]
                if proc in proc_needles or any(n in t_lc for n in title_needles):
                    found.append({"source": key, "hwnd": int(hwnd), "title": title, "proc": proc})
                    if src != "auto":
                        return False
                    break
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        return found[0] if found else None
    except Exception:
        return None


def _poll_clipboard_change(prev_text: str, timeout_s: float = 0.8) -> Optional[str]:
    deadline = time.monotonic() + max(0.1, timeout_s)
    while time.monotonic() < deadline:
        cur = _read_clipboard_text_safe()
        if cur and cur.strip() and cur != prev_text:
            return cur
        time.sleep(0.08)
    return None


def _try_uia_copy_from_ai_window(hwnd: int, kind: str = "auto") -> Optional[str]:
    """
    Tier 1: Click a UIA 'Copy' / 'Copy code' / 'Copy text' / 'Copy command' button
    near the bottom of the AI window content pane and poll clipboard up to 0.8s.
    """
    try:
        import uiautomation as auto  # type: ignore

        win = auto.ControlFromHandle(hwnd)
        if win is None or not isinstance(getattr(win, "ControlTypeName", None), str):
            return None
        rect = win.BoundingRectangle
        if not rect or rect.bottom <= rect.top:
            return None

        title_bottom = rect.top + 38
        copy_btns: list[tuple[int, str, Any]] = []
        for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=16):
            if getattr(ctrl, "ControlTypeName", "") != "ButtonControl":
                continue
            r = getattr(ctrl, "BoundingRectangle", None)
            if not r or r.top < title_bottom:
                continue
            nm = (getattr(ctrl, "Name", "") or "").strip()
            nl = nm.lower()
            if not nm or nl in _CAPTION_NOISE:
                continue
            if "copy" not in nl:
                continue
            if "copy link" in nl or "copy image" in nl or "copy address" in nl:
                continue
            copy_btns.append((int(r.top), nm, ctrl))

        if not copy_btns:
            print(f"[DEV_RELAY] Tier 1 UIA copy candidates=0 (hwnd={hwnd})")
            return None
        print(f"[DEV_RELAY] Tier 1 UIA copy candidates={len(copy_btns)} (hwnd={hwnd})")
        copy_btns.sort(key=lambda x: x[0], reverse=True)
        candidates = copy_btns[:3]
        if kind == "command":
            candidates.sort(key=lambda x: (0 if "code" in x[1].lower() or "command" in x[1].lower() else 1, -x[0]))
        elif kind == "prompt":
            candidates.sort(key=lambda x: (0 if "text" in x[1].lower() or "prompt" in x[1].lower() or "code" in x[1].lower() else 1, -x[0]))

        prev_clip = _read_clipboard_text_safe() or ""
        for _top, _nm, btn in candidates:
            try:
                btn.Click(simulateMove=False)
            except Exception:
                try:
                    btn.GetInvokePattern().Invoke()
                except Exception:
                    continue
            updated = _poll_clipboard_change(prev_clip, timeout_s=_CLIPBOARD_POLL_TIMEOUT_S)
            print(f"[DEV_RELAY] Tier 1 click '{_nm[:32]}' clipboard_changed={bool(updated)}")
            if updated:
                if kind in ("prompt", "command"):
                    if classify_snippet_kind(updated) == kind or len(candidates) == 1:
                        return updated
                else:
                    return updated
        if prev_clip:
            _write_clipboard_text(prev_clip)
    except Exception:
        pass
    return None


def _ask_gemini_vision_coords(image_bytes: bytes, instruction: str) -> Optional[tuple[int, int]]:
    """Ask Gemini Vision for normalized (x, y) coordinates in 0..1000 range."""
    api_key = get_gemini_key()
    if not api_key:
        print("[DEV_RELAY] Tier 2 skipped: missing Gemini API key")
        return None
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        prompt = (
            f"{instruction}\n"
            "Return ONLY a JSON object with normalized coordinates in the 0..1000 range: "
            '{"x": <int>, "y": <int>}. If not visible, return {"x": -1, "y": -1}.'
        )
        print(f"[DEV_RELAY] Tier 2 model={VISION_MODEL} bytes={len(image_bytes)}")
        resp = client.models.generate_content(
            model=VISION_MODEL,
            contents=[types.Part.from_bytes(data=image_bytes, mime_type="image/png"), prompt],
        )
        raw_text = (getattr(resp, "text", "") or "").strip()
        print(f"[DEV_RELAY] Tier 2 raw_response={raw_text[:200]!r}")
        raw = re.sub(r"```(?:json)?", "", raw_text).strip().rstrip("`").strip()
        data = json.loads(raw)
        x = int(data.get("x", -1))
        y = int(data.get("y", -1))
        if 0 <= x <= 1000 and 0 <= y <= 1000:
            return (x, y)
    except Exception as exc:
        print(f"[DEV_RELAY] Tier 2 Vision coord lookup failed: {exc}")
    return None


def _extract_visible_code_via_vision(image_bytes: bytes, kind: str) -> str:
    api_key = get_gemini_key()
    if not api_key:
        return ""
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        want = "terminal command" if kind == "command" else ("prompt/instruction block" if kind == "prompt" else "most recent code/prompt block")
        prompt = (
            f"Extract the exact verbatim text inside the bottom-most visible {want} on this screen. "
            "Return ONLY the raw text inside the block, with no commentary."
        )
        print(f"[DEV_RELAY] Tier 2 fallback extract model={VISION_MODEL} bytes={len(image_bytes)}")
        resp = client.models.generate_content(
            model=VISION_MODEL,
            contents=[types.Part.from_bytes(data=image_bytes, mime_type="image/png"), prompt],
        )
        return (getattr(resp, "text", "") or "").strip()
    except Exception as exc:
        print(f"[DEV_RELAY] Tier 2 Vision text extract failed: {exc}")
        return ""


def _scroll_to_query(
    query: str,
    prev_clip: str,
    hotkey_fn: Callable[..., Any],
    clipboard_write_fn: Callable[[str], bool],
    press_fn: Callable[[str], None],
) -> None:
    """
    Scroll the focused AI window to a heading/phrase via Ctrl+F -> paste -> Escape,
    then restore the prior clipboard cleanly before Tier 1 / Tier 2 copy detection.
    """
    q = (query or "").strip()
    if not q:
        return
    print(f"[DEV_RELAY] Scrolling to query={q!r} via Ctrl+F")
    hotkey_fn("ctrl", "f")
    time.sleep(0.15)
    clipboard_write_fn(q)
    time.sleep(0.08)
    hotkey_fn("ctrl", "v")
    time.sleep(0.25)
    press_fn("escape")
    if prev_clip:
        clipboard_write_fn(prev_clip)
    else:
        clipboard_write_fn("")
    time.sleep(0.2)


def _get_screen_resolution() -> tuple[int, int]:
    if sys.platform != "win32":
        return (0, 0)
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        return (int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1)))
    except Exception:
        return (0, 0)


def _get_cursor_pos() -> tuple[int, int]:
    if sys.platform != "win32":
        return (0, 0)
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
    except Exception:
        pass
    return (0, 0)


def _win32_hover_and_click(sx: int, sy: int, hover_s: float = 0.15) -> tuple[int, int]:
    """
    Move pointer via Win32 SetCursorPos (same DPI space as GetWindowRect and
    GetSystemMetrics), hover briefly so React/Electron copy icons activate,
    and send a left click via mouse_event. Returns `cursor_pos_after_move`.
    """
    x, y = int(sx), int(sy)
    if sys.platform != "win32":
        import pyautogui

        pyautogui.moveTo(x, y)
        time.sleep(max(0.0, hover_s))
        pyautogui.click(x, y)
        return (x, y)

    import ctypes

    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = ctypes.c_bool
    user32.mouse_event.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_size_t,
    ]
    user32.SetCursorPos(x, y)
    time.sleep(max(0.0, hover_s))
    actual = _get_cursor_pos()
    res = _get_screen_resolution()
    print(f"[DEV_RELAY] Win32 move target=({x}, {y}) cursor_pos_after_move={actual} screen_res={res}")
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.03)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    return actual


def _norm_to_screen(rect: tuple[int, int, int, int], nx: int, ny: int) -> tuple[int, int]:
    """Map normalized (0..1000) coordinates onto a Win32 window rect."""
    sx = int(round(rect[0] + (rect[2] - rect[0]) * (nx / 1000.0)))
    sy = int(round(rect[1] + (rect[3] - rect[1]) * (ny / 1000.0)))
    return (sx, sy)


def _refine_copy_icon_in_crop(
    image_bytes: bytes,
    nx: int,
    ny: int,
    coords_fn: Callable[[bytes, str], Optional[tuple[int, int]]],
) -> Optional[tuple[int, int]]:
    """
    Crop a local region around the initial (nx, ny) estimate and ask Gemini Vision
    for the exact center of the Copy icon inside that crop, returning refined
    full-window normalized (0..1000) coordinates.
    """
    try:
        import io
        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes))
        iw, ih = img.size
        cx = int(iw * (nx / 1000.0))
        cy = int(ih * (ny / 1000.0))
        half_w = max(80, int(iw * 0.14))
        half_h = max(60, int(ih * 0.14))
        left = max(0, cx - half_w)
        top = max(0, cy - half_h)
        right = min(iw, cx + half_w)
        bottom = min(ih, cy + half_h)
        crop = img.crop((left, top, right, bottom))
        buf = io.BytesIO()
        crop.save(buf, format="PNG")
        sub = coords_fn(
            buf.getvalue(),
            "Locate the EXACT center pixel of the Copy icon button (two overlapping squares) in this zoomed crop.",
        )
        if sub is None:
            return None
        fx = left + (right - left) * (sub[0] / 1000.0)
        fy = top + (bottom - top) * (sub[1] / 1000.0)
        return (int(round((fx / float(iw)) * 1000.0)), int(round((fy / float(ih)) * 1000.0)))
    except Exception:
        return None


def _try_vision_copy_from_ai_window(
    hwnd: int,
    source_name: str,
    kind: str = "auto",
    _focus_fn: Optional[Callable[[str], bool]] = None,
    _rect_fn: Optional[Callable[[int], Optional[tuple[int, int, int, int]]]] = None,
    _capture_fn: Optional[Callable[[Optional[tuple[int, int, int, int]]], tuple[bytes, str]]] = None,
    _coords_fn: Optional[Callable[[bytes, str], Optional[tuple[int, int]]]] = None,
    _click_fn: Optional[Callable[[int, int, float], tuple[int, int]]] = None,
) -> tuple[Optional[str], bool]:
    """
    Tier 2: Focus window strictly BEFORE capture, re-read win_rect BOTH before
    and after capture (handles DPI-awareness flip e.g. 125% logical -> physical),
    locate Copy icon via Gemini Vision (0..1000), hover 0.15s + Win32 click, and
    poll clipboard up to 1.2s. Retries once (plus cropped refinement) if unchanged.
    """
    do_focus = _focus_fn or focus_existing_app_window
    get_rect = _rect_fn or _get_window_rect
    do_cap = _capture_fn or _capture_region_png
    get_coords = _coords_fn or _ask_gemini_vision_coords
    do_click = _click_fn or _win32_hover_and_click

    do_focus(source_name)
    time.sleep(0.3)
    rect_before = get_rect(hwnd)
    if not rect_before:
        print(f"[DEV_RELAY] Tier 2 aborted: empty win_rect for hwnd={hwnd}")
        return None, False
    try:
        img_bytes, _scope = do_cap(rect_before)
    except Exception as exc:
        print(f"[DEV_RELAY] Tier 2 capture failed: {exc}")
        return None, False

    # Re-read rect immediately AFTER capture: ImageGrab/mss may change process
    # DPI awareness mid-run (e.g. (-7,-7,1543,871) -> (-9,-9,1929,1089)).
    # Pick the rect whose coordinate space matches GetSystemMetrics(0, 1) so
    # Win32 SetCursorPos(sx, sy) never overshoots or gets clamped off-screen.
    rect_after = get_rect(hwnd) or rect_before
    s_res = _get_screen_resolution()
    rect = rect_after
    if rect_after != rect_before:
        w_b = rect_before[2] - rect_before[0]
        w_a = rect_after[2] - rect_after[0]
        if s_res[0] > 0 and abs(w_b - s_res[0]) < abs(w_a - s_res[0]):
            rect = rect_before
            print(
                f"[DEV_RELAY] DPI/rect shift detected: {rect_before} -> {rect_after}; "
                f"keeping logical rect matching screen_res={s_res}"
            )
        else:
            print(
                f"[DEV_RELAY] DPI/rect shift detected: {rect_before} -> {rect_after}; "
                f"using post-capture rect matching screen_res={s_res}"
            )

    print(f"[DEV_RELAY] Tier 2 captured win_rect={rect} screen_res={s_res} bytes={len(img_bytes)}")
    want = "terminal command block" if kind == "command" else ("prompt/markdown block" if kind == "prompt" else "bottom-most code/prompt block")
    coords = get_coords(
        img_bytes,
        f"Locate the small Copy icon (two overlapping squares) at the top-right corner of the {want} in this {source_name} window.",
    )
    if coords is not None:
        nx, ny = coords
        sx, sy = _norm_to_screen(rect, nx, ny)
        print(f"[DEV_RELAY] Tier 2 copy-icon click win_rect={rect} norm=({nx}, {ny}) -> ({sx}, {sy})")
        prev_clip = _read_clipboard_text_safe() or ""
        try:
            do_click(sx, sy, 0.15)
            updated = _poll_clipboard_change(prev_clip, timeout_s=_CLIPBOARD_POLL_TIMEOUT_S)
            print(f"[DEV_RELAY] Tier 2 attempt=1 clipboard_changed={bool(updated)}")
            if updated:
                return updated, False

            # Retry 1: wait briefly and click once more (handles hover-activated React copy buttons)
            time.sleep(0.15)
            do_click(sx, sy, 0.15)
            updated = _poll_clipboard_change(prev_clip, timeout_s=_CLIPBOARD_POLL_TIMEOUT_S)
            print(f"[DEV_RELAY] Tier 2 attempt=2 clipboard_changed={bool(updated)}")
            if updated:
                return updated, False

            # Retry 2: verify exact icon center on a cropped top-right region
            refined = _refine_copy_icon_in_crop(img_bytes, nx, ny, get_coords)
            if refined is not None:
                rx, ry = _norm_to_screen(rect, refined[0], refined[1])
                print(f"[DEV_RELAY] Tier 2 refined crop click norm={refined} -> ({rx}, {ry})")
                do_click(rx, ry, 0.15)
                updated = _poll_clipboard_change(prev_clip, timeout_s=_CLIPBOARD_POLL_TIMEOUT_S)
                print(f"[DEV_RELAY] Tier 2 attempt=3(crop) clipboard_changed={bool(updated)}")
                if updated:
                    return updated, False
        except Exception as exc:
            print(f"[DEV_RELAY] Tier 2 click error: {exc}")
        if prev_clip:
            _write_clipboard_text(prev_clip)

    extracted = _extract_visible_code_via_vision(img_bytes, kind)
    if extracted:
        return extracted, True
    return None, False


def _focus_antigravity_input(vscode_hwnd: int, player: Any = None) -> bool:
    """Focus the VS Code Antigravity chat input box safely (never typing into editor)."""
    try:
        import uiautomation as auto  # type: ignore

        win = auto.ControlFromHandle(vscode_hwnd)
        if win is not None and isinstance(getattr(win, "ControlTypeName", None), str):
            def _find_input():
                for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=16):
                    ctype = getattr(ctrl, "ControlTypeName", "")
                    if ctype not in ("EditControl", "DocumentControl"):
                        continue
                    nm = (getattr(ctrl, "Name", "") or "").lower()
                    if any(k in nm for k in ("ask anything", "mention", "antigravity", "chat")):
                        return ctrl
                return None

            inp = _find_input()
            if inp is not None:
                inp.Click(simulateMove=False)
                time.sleep(0.15)
                return True

            for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=14):
                if getattr(ctrl, "ControlTypeName", "") == "ButtonControl":
                    nm = (getattr(ctrl, "Name", "") or "").strip().lower()
                    if nm == "antigravity" or "antigravity" in nm:
                        ctrl.Click(simulateMove=False)
                        time.sleep(0.4)
                        inp = _find_input()
                        if inp is not None:
                            inp.Click(simulateMove=False)
                            time.sleep(0.15)
                            return True
                        break
    except Exception:
        pass

    # Ensure VS Code is focused strictly BEFORE reading rect & capturing screenshot
    focus_existing_app_window("vscode")
    time.sleep(0.3)
    rect = _get_window_rect(vscode_hwnd)
    if not rect:
        return False
    try:
        img_bytes, _ = _capture_region_png(rect)
        print(f"[DEV_RELAY] Antigravity Vision capture win_rect={rect} bytes={len(img_bytes)}")
        coords = _ask_gemini_vision_coords(
            img_bytes,
            "Locate the center of the Antigravity chat input box labeled 'Ask anything, @ to mention, / for actions' inside this VS Code window.",
        )
        if coords is not None:
            sx, sy = _norm_to_screen(rect, coords[0], coords[1])
            _log(player, f"[DEV_RELAY] Vision Antigravity input click win_rect={rect} -> ({sx}, {sy})")
            _win32_hover_and_click(sx, sy, hover_s=0.12)
            time.sleep(0.2)
            return True
    except Exception as exc:
        print(f"[DEV_RELAY] Antigravity Vision fallback error: {exc}")
    return False


def _focus_vscode_terminal(hotkey_fn: Callable[..., Any], paste_fn: Callable[[str], None], enter_fn: Callable[[], None]) -> None:
    """
    Safely focus/open VS Code's integrated terminal via Command Palette
    (`Terminal: Focus Terminal`) — never toggles `Ctrl+``.
    """
    hotkey_fn("ctrl", "shift", "p")
    time.sleep(0.2)
    paste_fn("Terminal: Focus Terminal")
    time.sleep(0.15)
    enter_fn()
    time.sleep(0.3)


def relay_to_vscode(
    source: str = "auto",
    target: str = "antigravity",
    kind: str = "auto",
    query: str = "",
    clipboard_index: Optional[int] = None,
    auto_submit: bool = False,
    auto_run: bool = False,
    player: Any = None,
    _source_grabber: Optional[Callable[[], tuple[str, str, bool]]] = None,
    _vscode_hwnd_fn: Optional[Callable[[], Optional[int]]] = None,
    _focus_vscode_fn: Optional[Callable[[], bool]] = None,
    _fg_hwnd_fn: Optional[Callable[[], int]] = None,
    _clipboard_write_fn: Optional[Callable[[str], bool]] = None,
    _hotkey_fn: Optional[Callable[..., Any]] = None,
    _enter_fn: Optional[Callable[[], None]] = None,
    _antigravity_focus_fn: Optional[Callable[[int], bool]] = None,
    _terminal_focus_fn: Optional[Callable[[], None]] = None,
) -> str:
    """
    Grab a prompt or terminal command from Gemini, Claude, ChatGPT, or clipboard
    history, clean it, and paste it safely into VS Code Antigravity or Terminal.
    """
    src = (source or "auto").strip().lower()
    tgt = (target or "antigravity").strip().lower()
    if tgt not in ("antigravity", "terminal"):
        msg = f"Unsupported target '{target}'. Use 'antigravity' or 'terminal'."
        record_task("dev_relay", "Not Complete", detail=msg)
        return msg

    # Ensure VS Code is open FIRST so we abort with zero clipboard/hotkey side effects
    get_vs_hwnd = _vscode_hwnd_fn or (lambda: find_existing_app_hwnd("vscode"))
    vs_hwnd = get_vs_hwnd()
    if not vs_hwnd:
        msg = "VS Code is not open — nothing was pasted."
        _toast(player, "VS Code is not open")
        record_task("dev_relay", "Not Complete", detail=msg)
        return msg

    via_ocr = False
    used_source = src
    raw_text = ""

    if _source_grabber is not None:
        raw_text, used_source, via_ocr = _source_grabber()
    elif src == "clipboard" or clipboard_index is not None:
        idx = int(clipboard_index) if clipboard_index is not None else 1
        item = get_clipboard_item(idx)
        if item is not None:
            raw_text = str(item.get("text", "") or "")
            used_source = f"clipboard #{idx}"
        elif clipboard_index is None:
            raw_text = _read_clipboard_text_safe() or ""
            used_source = "clipboard"
        else:
            msg = f"Clipboard item #{idx} was not found — nothing was pasted."
            record_task("dev_relay", "Not Complete", detail=msg)
            return msg
    else:
        ai_win = _find_ai_window(src)
        if not ai_win:
            label = src.title() if src != "auto" else "Gemini, Claude, or ChatGPT"
            msg = f"Could not find an open {label} window — nothing was pasted."
            _toast(player, f"No {label} window found")
            record_task("dev_relay", "Not Complete", detail=msg)
            return msg
        used_source = str(ai_win["source"])
        ai_hwnd = int(ai_win["hwnd"])
        prev_clip = _read_clipboard_text_safe() or ""
        focus_existing_app_window(used_source)
        time.sleep(0.3)
        ai_rect = _get_window_rect(ai_hwnd)
        print(
            f"[DEV_RELAY] Matched AI window source={used_source} hwnd={ai_hwnd} "
            f"title={ai_win.get('title', '')!r} win_rect={ai_rect}"
        )

        if (query or "").strip():
            try:
                import pyautogui

                _scroll_to_query(
                    query,
                    prev_clip=prev_clip,
                    hotkey_fn=_hotkey_fn or pyautogui.hotkey,
                    clipboard_write_fn=_clipboard_write_fn or _write_clipboard_text,
                    press_fn=pyautogui.press,
                )
            except Exception as exc:
                print(f"[DEV_RELAY] Scroll-to-query skipped: {exc}")

        grabbed = _try_uia_copy_from_ai_window(ai_hwnd, kind=kind)
        if grabbed:
            raw_text = grabbed
        else:
            v_text, via_ocr = _try_vision_copy_from_ai_window(ai_hwnd, used_source, kind=kind)
            raw_text = v_text or ""

        if not raw_text.strip():
            if prev_clip:
                _write_clipboard_text(prev_clip)
            tgt_lbl = "antigravity" if tgt == "antigravity" else "terminal"
            msg = (
                f"Could not copy from {used_source.title()} — click Copy on the block "
                f"and try again, or say 'paste clipboard in {tgt_lbl}'. Nothing was pasted."
            )
            _toast(player, f"Could not copy from {used_source.title()}")
            record_task("dev_relay", "Not Complete", detail=msg[:100])
            return msg

    cleaned = clean_relay_text(raw_text, target=tgt)
    if not cleaned:
        msg = "Copied content was empty after cleaning — nothing was pasted."
        record_task("dev_relay", "Not Complete", detail=msg)
        return msg

    destructive = (tgt == "terminal") and is_destructive_command(cleaned)
    line_count = len(cleaned.splitlines())
    char_count = len(cleaned)

    focus_vs = _focus_vscode_fn or (lambda: focus_existing_app_window("vscode"))
    if not focus_vs():
        msg = "Could not focus VS Code — nothing was pasted."
        record_task("dev_relay", "Not Complete", detail=msg)
        return msg
    time.sleep(0.25)
    fg_fn = _fg_hwnd_fn or _get_foreground_hwnd
    if fg_fn() != int(vs_hwnd):
        time.sleep(0.15)
        focus_vs()
        time.sleep(0.2)

    write_cb = _clipboard_write_fn or _write_clipboard_text
    if _hotkey_fn is not None:
        hk = _hotkey_fn
    else:
        import pyautogui

        hk = pyautogui.hotkey
    if _enter_fn is not None:
        press_enter = _enter_fn
    else:
        import pyautogui

        press_enter = lambda: pyautogui.press("enter")

    did_submit = False
    did_run = False

    if tgt == "antigravity":
        focus_ag = _antigravity_focus_fn or (lambda h: _focus_antigravity_input(h, player=player))
        if not focus_ag(int(vs_hwnd)):
            msg = (
                "Focused VS Code, but could not locate the Antigravity input box "
                "(avoided pasting into the code editor). Open Antigravity panel and try again."
            )
            _toast(player, "Antigravity box not found")
            record_task("dev_relay", "Not Complete", detail=msg[:100])
            return msg
        write_cb(cleaned)
        time.sleep(0.1)
        hk("ctrl", "v")
        time.sleep(0.12)
        if auto_submit:
            press_enter()
            did_submit = True
    else:
        if _terminal_focus_fn is not None:
            _terminal_focus_fn()
        else:
            def _paste_cmd_name(s: str) -> None:
                write_cb(s)
                time.sleep(0.08)
                hk("ctrl", "v")

            _focus_vscode_terminal(hk, _paste_cmd_name, press_enter)

        write_cb(cleaned)
        time.sleep(0.1)
        hk("ctrl", "v")
        time.sleep(0.12)
        if auto_run and not destructive:
            press_enter()
            did_run = True

    src_lbl = used_source.title()
    tgt_lbl = "Antigravity" if tgt == "antigravity" else "VS Code Terminal"
    if tgt == "antigravity":
        state_txt = "and submitted" if did_submit else "(ready to review — not submitted)"
        toast_txt = f"Pasted from {src_lbl} → Antigravity"
    elif destructive:
        state_txt = "(DESTRUCTIVE command detected — NOT auto-run; please review!)"
        toast_txt = "Pasted to Terminal (BLOCKED auto-run)"
    elif did_run:
        state_txt = "and executed"
        toast_txt = f"Ran command from {src_lbl} → Terminal"
    else:
        state_txt = "(ready to review — not executed)"
        toast_txt = f"Pasted command → VS Code Terminal"

    ocr_note = " [extracted via screen read — review before running]" if via_ocr else ""
    summary = (
        f"Pasted {line_count} line(s) ({char_count} chars) from {src_lbl} into {tgt_lbl} "
        f"{state_txt}.{ocr_note}"
    )
    _toast(player, toast_txt)
    _log(player, f"[DEV_RELAY] {summary}")
    record_task("dev_relay", "Complete", detail=f"{src_lbl} -> {tgt_lbl} ({char_count}c)")
    return summary
