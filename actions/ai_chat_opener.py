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


def _normalize_chat_name(chat_name: str) -> str:
    """Strip leading/trailing filler words (e.g. 'Vision chat' -> 'Vision', 'KNL chat' -> 'KNL')."""
    raw = (chat_name or "").strip()
    if not raw:
        return ""
    tokens = raw.split()
    while tokens and tokens[0].strip(" ,.:;-'\"!?").lower() in _CHAT_FILLER_WORDS:
        tokens.pop(0)
    while tokens and tokens[-1].strip(" ,.:;-'\"!?").lower() in _CHAT_FILLER_WORDS:
        tokens.pop()
    cleaned = " ".join(tokens).strip()
    return cleaned or raw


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


def _try_uia_click_sidebar_item(chat_name: str) -> bool:
    """
    Attempt to locate and click a Chat or Notebook matching `chat_name` via
    optional Windows UI Automation (`uiautomation` package).
    """
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return False

    needle = chat_name.strip().lower()
    if not needle:
        return False

    try:
        win = auto.GetForegroundControl()
        if win is None:
            return False
        for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=12):
            ctype = getattr(ctrl, "ControlTypeName", "")
            if ctype not in ("ListItemControl", "HyperlinkControl", "ButtonControl", "TextControl"):
                continue
            name = (getattr(ctrl, "Name", "") or "").strip()
            if name and needle in name.lower():
                rect = getattr(ctrl, "BoundingRectangle", None)
                if rect is not None and rect.width() > 0 and rect.height() > 0:
                    ctrl.Click(simulateMove=False)
                    return True
    except Exception:
        return False
    return False


def _navigate_gemini_sidebar(chat_name: str, player=None) -> str:
    """
    Navigate Gemini's left sidebar (Chats & Notebooks) safely without ever
    triggering `Ctrl+Shift+O` (New Chat) or typing into the prompt box.
    """
    # 1. Try direct UI Automation click first (cleanest for both Chats & Notebooks)
    if _try_uia_click_sidebar_item(chat_name):
        _log(f"[ai_chat] Clicked Gemini sidebar item '{chat_name}' via UI Automation.", player)
        return f"Opened Gemini chat/notebook '{chat_name}'."

    if not _PYAUTOGUI:
        _log(f"[ai_chat] PyAutoGUI unavailable; manual selection needed for '{chat_name}'.", player)
        return (
            f"Opened Gemini, but desktop automation is unavailable. "
            f"Please click '{chat_name}' in the Chats or Notebooks sidebar."
        )

    # 2. Safe Ctrl+F Find-in-page flow: highlights the sidebar entry, dismisses Find
    #    with Escape so focus stays on the matched link, and presses Enter to open it.
    pyautogui.hotkey("ctrl", "f")
    time.sleep(0.25)
    _paste_query(chat_name)
    time.sleep(0.35)
    pyautogui.press("enter")
    time.sleep(0.20)
    pyautogui.press("escape")
    time.sleep(0.15)
    pyautogui.press("enter")
    time.sleep(0.20)
    _log(
        f"[ai_chat] Highlighted and opened '{chat_name}' in Gemini via Ctrl+F -> Escape -> Enter (no Ctrl+Shift+O).",
        player,
    )
    return (
        f"Opened Gemini and jumped to '{chat_name}' in the sidebar/Notebooks using Find."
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
            time.sleep(2.3 if canonical == "gemini" else 1.5)
        except Exception:
            try:
                webbrowser.open(spec["url"])
                _log(f"[ai_chat] Opened {display} URL fallback: {spec['url']}", player)
                time.sleep(2.5)
            except Exception as exc:
                return f"Could not open {display}: {exc}"

    if not raw_chat:
        return f"Opened {display}."

    # Step 2: App-specific safe chat navigation.
    if spec.get("strategy") == "sidebar_find":
        try:
            return _navigate_gemini_sidebar(raw_chat, player=player)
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
