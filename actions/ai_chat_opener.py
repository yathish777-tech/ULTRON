"""
Open a specific chat or Notebook in Gemini, ChatGPT, or Claude.

Reuses focus-first window activation from `actions.open_app` so duplicate
windows are not launched, and falls back gracefully if PyAutoGUI / pyperclip
are unavailable. Supports English and Tamil intents.

Note for Gemini:
`Ctrl+Shift+O` opens a NEW chat in Gemini and focuses the prompt box, so we
never use it for Gemini. Instead, Gemini uses optional UI Automation lookup
(matching both Chats and Notebooks in the left sidebar) with a safe `Ctrl+F`
find-in-page highlight + `Escape` fallback so `chat_name` is never typed into
the message prompt box.
"""
from __future__ import annotations

import time
import webbrowser
from typing import Any, Optional

from actions.open_app import find_existing_app_hwnd, focus_existing_app_window, open_app

try:
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.06
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

try:
    import pyperclip

    _PYPERCLIP = True
except ImportError:
    _PYPERCLIP = False


_AI_APPS: dict[str, dict[str, Any]] = {
    "gemini": {
        "display": "Gemini",
        "open_name": "gemini",
        "url": "https://gemini.google.com/app",
        "strategy": "sidebar_find",
        "search_hotkey": ("ctrl", "f"),
    },
    "chatgpt": {
        "display": "ChatGPT",
        "open_name": "chatgpt",
        "url": "https://chatgpt.com/",
        "strategy": "command_palette",
        "search_hotkey": ("ctrl", "k"),
    },
    "claude": {
        "display": "Claude",
        "open_name": "claude",
        "url": "https://claude.ai/new",
        "strategy": "command_palette",
        "search_hotkey": ("ctrl", "k"),
    },
}

_ALIASES: dict[str, str] = {
    "gemini": "gemini",
    "google gemini": "gemini",
    "bard": "gemini",
    "ஜெமினி": "gemini",
    "chatgpt": "chatgpt",
    "chat gpt": "chatgpt",
    "gpt": "chatgpt",
    "openai": "chatgpt",
    "சாட்ஜிபிடி": "chatgpt",
    "claude": "claude",
    "anthropic": "claude",
    "கிளாட்": "claude",
}


def resolve_ai_app(app_name: str) -> Optional[str]:
    """Normalize an AI assistant name or alias to 'gemini' | 'chatgpt' | 'claude'."""
    key = (app_name or "").strip().lower()
    if not key:
        return None
    if key in _ALIASES:
        return _ALIASES[key]
    for alias, canonical in _ALIASES.items():
        if alias in key:
            return canonical
    return None


_CHAT_FILLER_WORDS = {
    "chat",
    "notebook",
    "conversation",
    "thread",
    "the",
    "my",
    "சாட்",
    "நோட்புக்",
}


_CHAT_ALIASES: dict[str, str] = {
    "canal": "KNL",
    "k nl": "KNL",
    "k n l": "KNL",
    "vision": "VISION",
}


def _normalize_chat_name(chat_name: str) -> str:
    """Strip leading/trailing filler words and normalize common STT drift (e.g. 'canal' -> 'KNL')."""
    raw = (chat_name or "").strip()
    if not raw:
        return ""
    tokens = raw.split()
    while tokens and tokens[0].strip(" ,.:;-'\"!?").lower() in _CHAT_FILLER_WORDS:
        tokens.pop(0)
    while tokens and tokens[-1].strip(" ,.:;-'\"!?").lower() in _CHAT_FILLER_WORDS:
        tokens.pop()
    cleaned = " ".join(tokens).strip() or raw
    alias_hit = _CHAT_ALIASES.get(cleaned.lower())
    return alias_hit if alias_hit else cleaned


def _log(msg: str, player=None) -> None:
    print(msg)
    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: {msg}")
        except Exception:
            pass


def _paste_query(text: str) -> bool:
    if not _PYAUTOGUI:
        return False
    if _PYPERCLIP:
        pyperclip.copy(text)
        time.sleep(0.12)
        pyautogui.hotkey("ctrl", "v")
    else:
        pyautogui.write(text, interval=0.02)
    return True


def _resolve_uia_root(auto, hwnd: Optional[int] = None):
    """Return UIA control for explicit `hwnd` (never failing if backgrounded), else foreground."""
    if hwnd:
        try:
            ctrl = auto.ControlFromHandle(hwnd)
            if ctrl is not None:
                return ctrl
        except Exception:
            pass
    return auto.GetForegroundControl()


def _try_uia_click_sidebar_item(chat_name: str, hwnd: Optional[int] = None) -> tuple[bool, str]:
    """
    Locate and click a Chat or Notebook matching `chat_name` in the left half
    of the Gemini window via optional Windows UI Automation.
    Tries exact case-insensitive match first, then substring match, invoking
    via `.Invoke()` or `.Click()`.
    """
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return False, "uiautomation package not installed"

    needle = chat_name.strip().lower()
    if not needle:
        return False, "empty chat name"

    try:
        win = _resolve_uia_root(auto, hwnd)
        if win is None:
            return False, "no target window"
        wrect = getattr(win, "BoundingRectangle", None)
        win_mid_x = (wrect.left + wrect.right) / 2.0 if (wrect is not None and wrect.right > wrect.left) else None

        exact_hits = []
        sub_hits = []
        valid_types = ("ListItemControl", "HyperlinkControl", "ButtonControl", "TextControl", "GroupControl")
        for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=18):
            ctype = getattr(ctrl, "ControlTypeName", "")
            if ctype not in valid_types:
                continue
            name = (getattr(ctrl, "Name", "") or "").strip()
            if not name:
                continue
            rect = getattr(ctrl, "BoundingRectangle", None)
            if rect is None or rect.width() <= 0 or rect.height() <= 0:
                continue
            if win_mid_x is not None and rect.left >= win_mid_x:
                continue
            name_lc = name.lower()
            if name_lc == needle:
                exact_hits.append((ctrl, name))
            elif needle in name_lc:
                sub_hits.append((ctrl, name))

        candidates = exact_hits or sub_hits
        if not candidates:
            return False, f"no sidebar item matching '{chat_name}' in left half"

        target, matched_name = candidates[0]
        try:
            inv = target.GetInvokePattern()
            if inv is not None:
                inv.Invoke()
                return True, f"invoked '{matched_name}'"
        except Exception:
            pass
        target.Click(simulateMove=False)
        return True, f"clicked '{matched_name}'"
    except Exception as exc:
        return False, f"UIA error: {exc}"


def _try_uia_gemini_sidebar_search(chat_name: str, hwnd: Optional[int] = None) -> tuple[bool, str]:
    """Click Gemini's sidebar Search magnifying glass icon via UIA and type `chat_name`."""
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return False, "uiautomation package not installed"

    try:
        win = _resolve_uia_root(auto, hwnd)
        if win is None:
            return False, "no target window"
        wrect = getattr(win, "BoundingRectangle", None)
        win_mid_x = (wrect.left + wrect.right) / 2.0 if (wrect is not None and wrect.right > wrect.left) else None
        left_buttons: list[str] = []

        for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=18):
            ctype = getattr(ctrl, "ControlTypeName", "")
            if ctype not in ("ButtonControl", "EditControl"):
                continue
            name = (getattr(ctrl, "Name", "") or "").strip()
            name_lc = name.lower()
            rect = getattr(ctrl, "BoundingRectangle", None)
            if rect is None or rect.width() <= 0 or rect.height() <= 0:
                continue
            if win_mid_x is not None and rect.left >= win_mid_x:
                continue
            if name and len(left_buttons) < 12:
                left_buttons.append(name)
            if "search" not in name_lc:
                continue
            ctrl.Click(simulateMove=False)
            time.sleep(0.25)
            _paste_query(chat_name)
            time.sleep(0.5)
            if _PYAUTOGUI:
                pyautogui.press("down")
                time.sleep(0.15)
                pyautogui.press("enter")
            return True, f"opened sidebar search '{name_lc}', typed '{chat_name}', pressed Down+Enter"
        return False, f"sidebar Search icon not found (left buttons={left_buttons[:10]})"
    except Exception as exc:
        return False, f"UIA search error: {exc}"


def _get_window_rect(hwnd: Optional[int] = None) -> Optional[tuple[int, int, int, int]]:
    """Return `(left, top, right, bottom)` for `hwnd` (or current foreground window)."""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowRect.restype = wintypes.BOOL

        target = hwnd or user32.GetForegroundWindow()
        if not target:
            return None
        rect = wintypes.RECT()
        if user32.GetWindowRect(target, ctypes.byref(rect)):
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        pass
    return None


def _try_coord_gemini_sidebar_search(
    chat_name: str,
    hwnd: Optional[int] = None,
    player=None,
) -> tuple[bool, str]:
    """
    Relative window-coordinate fallback for Chromium/Electron Gemini windows where
    UIA exposes an empty tree (`left buttons=[]`): click top-of-sidebar Search icon,
    paste `chat_name`, and press Down + Enter.
    """
    if not _PYAUTOGUI:
        return False, "PyAutoGUI unavailable"

    focus_existing_app_window("gemini")
    rect = _get_window_rect(hwnd)
    if rect is None:
        return False, "could not read Gemini window rect"

    left, top, right, bottom = rect
    w = max(1, right - left)
    # Gemini sidebar Search magnifying glass sits near x = left + 215..225, y = top + 76..82
    # (scales softly if the window is narrow/tiled).
    search_x = left + (218 if w >= 900 else max(140, int(w * 0.21)))
    search_y = top + 78
    _log(f"[ai_chat] Gemini win_rect={rect}; coord sidebar Search=({search_x}, {search_y})", player)

    pyautogui.click(search_x, search_y)
    time.sleep(0.4)
    _paste_query(chat_name)
    time.sleep(0.5)
    pyautogui.press("down")
    time.sleep(0.15)
    pyautogui.press("enter")
    return True, f"clicked ({search_x}, {search_y}), pasted '{chat_name}', pressed Down+Enter"


def focus_gemini_input(
    hwnd: Optional[int] = None,
    player=None,
) -> Optional[tuple[int, int, int, int]]:
    """
    Focus the Gemini window, click the center-lower 'Ask Gemini' prompt box
    relative to GetWindowRect(hwnd), wait 0.15s, and return the window rect.
    """
    if not _PYAUTOGUI:
        return None

    target_hwnd = hwnd or find_existing_app_hwnd("gemini")
    if target_hwnd:
        focus_existing_app_window("gemini")
        time.sleep(0.2)
    else:
        open_app(parameters={"app_name": "gemini"}, player=player)
        time.sleep(2.3)
        target_hwnd = find_existing_app_hwnd("gemini")

    rect = _get_window_rect(target_hwnd)
    if rect is None:
        return None

    left, top, right, bottom = rect
    cx = (left + right) // 2
    cy = int(top + (bottom - top) * 0.52)
    _log(f"[ai_chat] Gemini focus_gemini_input win_rect={rect}; click=({cx}, {cy})", player)

    pyautogui.click(cx, cy)
    time.sleep(0.15)
    return rect


def paste_into_gemini(
    text: str = "",
    hwnd: Optional[int] = None,
    player=None,
) -> str:
    """
    Focus Gemini via `focus_gemini_input(hwnd)` and paste `text` (or existing
    clipboard contents if `text` is empty) with Ctrl+V.
    """
    if not _PYAUTOGUI:
        return "PyAutoGUI is unavailable — cannot paste into Gemini."

    rect = focus_gemini_input(hwnd=hwnd, player=player)
    if rect is None:
        return "Could not locate Gemini window bounds to click the prompt input."

    if text:
        _paste_query(text)
    else:
        pyautogui.hotkey("ctrl", "v")
    return "Focused Gemini prompt box and pasted clipboard."


def _navigate_gemini_sidebar(chat_name: str, player=None, hwnd: Optional[int] = None) -> str:
    """
    Navigate Gemini's left sidebar (Chats & Notebooks) safely without ever
    triggering `Ctrl+Shift+O` (New Chat) or typing into the prompt box.
    """
    # 1. Prefer direct Windows UI Automation exact/substring click in the left half
    ok, detail = _try_uia_click_sidebar_item(chat_name, hwnd=hwnd)
    if ok:
        _log(f"[ai_chat] Gemini UIA sidebar match: {detail}.", player)
        return f"Opened Gemini chat/notebook '{chat_name}'."

    _log(f"[ai_chat] Gemini UIA direct match missed ({detail}); trying sidebar Search icon...", player)

    # 2. Fallback: click Gemini's own sidebar Search magnifying glass icon via UIA
    if _PYAUTOGUI:
        s_ok, s_detail = _try_uia_gemini_sidebar_search(chat_name, hwnd=hwnd)
        if s_ok:
            _log(f"[ai_chat] Gemini sidebar search: {s_detail}.", player)
            return (
                f"Opened Gemini and searched '{chat_name}' in the sidebar. "
                "Please select the matching Chat or Notebook."
            )
        _log(f"[ai_chat] Gemini sidebar search fallback missed ({s_detail}).", player)

        # 3. Relative window-coordinate fallback when Chromium/Electron hides UIA children
        if "left buttons=[]" in s_detail or "not installed" in s_detail:
            c_ok, c_detail = _try_coord_gemini_sidebar_search(chat_name, hwnd=hwnd, player=player)
            if c_ok:
                _log(f"[ai_chat] Gemini coord search fallback: {c_detail}.", player)
                return f"Opened Gemini and searched sidebar for '{chat_name}'."
            _log(f"[ai_chat] Gemini coord search fallback missed ({c_detail}).", player)

    return (
        f"Opened Gemini, but could not automatically click '{chat_name}' in the sidebar ({detail}). "
        "Please click it manually from Chats or Notebooks."
    )


def open_ai_chat(
    app_name: str = "",
    chat_name: str = "",
    parameters: Optional[dict[str, Any]] = None,
    player=None,
) -> str:
    """
    Focus (or launch) Gemini, ChatGPT, or Claude and optionally jump to `chat_name`.

    Always attempts focus-first activation before launching a new window/tab.
    """
    params = parameters or {}
    raw_app = (app_name or params.get("app_name") or params.get("app") or "").strip()
    raw_chat = _normalize_chat_name(chat_name or params.get("chat_name") or params.get("chat") or "")
    paste_clipboard = bool(params.get("paste_clipboard", False))
    paste_text = str(params.get("paste_text", "") or "")

    canonical = resolve_ai_app(raw_app)
    if canonical is None:
        return (
            f"Unsupported AI app '{raw_app}'. "
            "Supported apps: Gemini, ChatGPT, and Claude."
        )

    spec = _AI_APPS[canonical]
    display = spec["display"]

    # Step 1: Focus existing window first, otherwise launch app or web URL.
    target_hwnd: Optional[int] = None
    focused = False
    try:
        target_hwnd = find_existing_app_hwnd(spec["open_name"])
        focused = bool(focus_existing_app_window(spec["open_name"]))
    except Exception:
        focused = False

    if focused:
        _log(f"[ai_chat] Focused existing {display} window.", player)
    else:
        try:
            res = open_app(parameters={"app_name": spec["open_name"]}, player=player)
            _log(f"[ai_chat] Launch result for {display}: {res}", player)
            time.sleep(2.3 if canonical == "gemini" else 1.5)
            target_hwnd = find_existing_app_hwnd(spec["open_name"])
        except Exception:
            try:
                webbrowser.open(spec["url"])
                _log(f"[ai_chat] Opened {display} URL fallback: {spec['url']}", player)
                time.sleep(2.5)
            except Exception as exc:
                return f"Could not open {display}: {exc}"

    if paste_clipboard or paste_text:
        if canonical == "gemini":
            return paste_into_gemini(text=paste_text, hwnd=target_hwnd, player=player)
        if _PYAUTOGUI:
            if paste_text:
                _paste_query(paste_text)
            else:
                pyautogui.hotkey("ctrl", "v")
            return f"Focused {display} and pasted clipboard."

    if not raw_chat:
        return f"Opened {display}."

    # Step 2: App-specific safe chat navigation.
    if spec.get("strategy") == "sidebar_find":
        try:
            return _navigate_gemini_sidebar(raw_chat, player=player, hwnd=target_hwnd)
        except Exception as exc:
            _log(f"[ai_chat] Gemini sidebar navigation failed: {exc}", player)
            return (
                f"Opened Gemini, but could not jump to '{raw_chat}' ({exc}). "
                "Please select it manually from the Chats or Notebooks sidebar."
            )

    if not _PYAUTOGUI:
        _log(f"[ai_chat] PyAutoGUI unavailable; manual chat selection needed for '{raw_chat}'.", player)
        return (
            f"Opened {display}, but desktop automation is unavailable. "
            f"Please select the chat '{raw_chat}' manually."
        )

    try:
        hotkey = spec["search_hotkey"]
        pyautogui.hotkey(*hotkey)
        time.sleep(0.35)
        _paste_query(raw_chat)
        time.sleep(0.45)
        _log(
            f"[ai_chat] Triggered {'+'.join(k.upper() for k in hotkey)} and searched '{raw_chat}' in {display}.",
            player,
        )
        return (
            f"Opened {display} and searched for chat '{raw_chat}'. "
            "Please press Enter or select the matching conversation if needed."
        )
    except Exception as exc:
        _log(f"[ai_chat] Chat search failed in {display}: {exc}", player)
        return (
            f"Opened {display}, but could not automatically search for '{raw_chat}' ({exc}). "
            "Please select it manually."
        )
