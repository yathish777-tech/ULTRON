"""
Open a specific chat or sidebar search in Gemini, ChatGPT, or Claude.

Reuses focus-first window activation from `actions.open_app` so duplicate
windows are not launched, and falls back gracefully if PyAutoGUI / pyperclip
are unavailable. Supports English and Tamil intents.
"""
from __future__ import annotations

import time
import webbrowser
from typing import Any, Optional

from actions.open_app import focus_existing_app_window, open_app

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
        "search_hotkey": ("ctrl", "shift", "o"),
        "alt_search_hotkey": ("ctrl", "f"),
    },
    "chatgpt": {
        "display": "ChatGPT",
        "open_name": "chatgpt",
        "url": "https://chatgpt.com/",
        "search_hotkey": ("ctrl", "k"),
        "alt_search_hotkey": ("ctrl", "shift", "o"),
    },
    "claude": {
        "display": "Claude",
        "open_name": "claude",
        "url": "https://claude.ai/new",
        "search_hotkey": ("ctrl", "k"),
        "alt_search_hotkey": ("ctrl", "f"),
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
    raw_chat = (chat_name or params.get("chat_name") or params.get("chat") or "").strip()

    canonical = resolve_ai_app(raw_app)
    if canonical is None:
        return (
            f"Unsupported AI app '{raw_app}'. "
            "Supported apps: Gemini, ChatGPT, and Claude."
        )

    spec = _AI_APPS[canonical]
    display = spec["display"]

    # Step 1: Focus existing window first, otherwise launch app or web URL.
    focused = False
    try:
        focused = bool(focus_existing_app_window(spec["open_name"]))
    except Exception:
        focused = False

    if focused:
        _log(f"[ai_chat] Focused existing {display} window.", player)
    else:
        try:
            res = open_app(parameters={"app_name": spec["open_name"]}, player=player)
            _log(f"[ai_chat] Launch result for {display}: {res}", player)
            time.sleep(1.5)
        except Exception:
            try:
                webbrowser.open(spec["url"])
                _log(f"[ai_chat] Opened {display} URL fallback: {spec['url']}", player)
                time.sleep(2.5)
            except Exception as exc:
                return f"Could not open {display}: {exc}"

    if not raw_chat:
        return f"Opened {display}."

    # Step 2: Search for the requested chat in the sidebar/command palette.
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
