import json
import subprocess
import sys
import time
from pathlib import Path

try:
    import pyautogui
    pyautogui.FAILSAFE = True
    pyautogui.PAUSE    = 0.06
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

try:
    import pyperclip
    _PYPERCLIP = True
except ImportError:
    _PYPERCLIP = False

def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

def _get_os() -> str:
    try:
        cfg = json.loads(
            (_base_dir() / "config" / "api_keys.json").read_text(encoding="utf-8")
        )
        return cfg.get("os_system", "windows").lower()
    except Exception:
        return "windows"


def _require_pyautogui():
    if not _PYAUTOGUI:
        raise RuntimeError("PyAutoGUI not installed. Run: pip install pyautogui")


def _paste_text(text: str) -> None:
    _require_pyautogui()

    os_name = _get_os()
    paste_hotkey = ("command", "v") if os_name == "mac" else ("ctrl", "v")

    if _PYPERCLIP:
        pyperclip.copy(text)
        time.sleep(0.15)
        pyautogui.hotkey(*paste_hotkey)
        time.sleep(0.1)
    else:
        pyautogui.write(text, interval=0.03)


def _clear_and_paste(text: str) -> None:
    _require_pyautogui()
    os_name = _get_os()
    select_all = ("command", "a") if os_name == "mac" else ("ctrl", "a")
    pyautogui.hotkey(*select_all)
    time.sleep(0.1)
    pyautogui.press("delete")
    time.sleep(0.1)
    _paste_text(text)

def _open_app(app_name: str) -> bool:
    _require_pyautogui()
    os_name = _get_os()

    try:
        if os_name == "windows":
            pyautogui.press("win")
            time.sleep(0.5)
            _paste_text(app_name)
            time.sleep(0.6)
            pyautogui.press("enter")
            time.sleep(2.5)
            return True

        elif os_name == "mac":
            result = subprocess.run(
                ["open", "-a", app_name],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                result = subprocess.run(
                    ["open", "-a", f"{app_name}.app"],
                    capture_output=True, text=True, timeout=10,
                )
            time.sleep(2.5)
            return result.returncode == 0

        else: 
            launched = False
            for launcher in [
                ["gtk-launch", app_name.lower()],
                [app_name.lower()],
            ]:
                try:
                    subprocess.Popen(
                        launcher,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    launched = True
                    break
                except FileNotFoundError:
                    continue
            time.sleep(2.5)
            return launched

    except Exception as e:
        print(f"[SendMessage] ⚠️ Could not open {app_name}: {e}")
        return False


def _open_browser_url(url: str) -> bool:
    import webbrowser
    try:
        webbrowser.open(url)
        time.sleep(4.0) 
        return True
    except Exception as e:
        print(f"[SendMessage] ⚠️ Could not open browser: {e}")
        return False

def _search_in_app(query: str) -> None:
    _require_pyautogui()
    os_name = _get_os()
    search_hotkey = ("command", "f") if os_name == "mac" else ("ctrl", "f")

    pyautogui.hotkey(*search_hotkey)
    time.sleep(0.5)
    _clear_and_paste(query)
    time.sleep(1.0)

def _desktop_send(app_name: str, receiver: str, message: str) -> str:
    if not _open_app(app_name):
        return f"Could not open {app_name}."

    time.sleep(1.0)
    _search_in_app(receiver)
    pyautogui.press("enter")
    time.sleep(0.8)

    _paste_text(message)
    time.sleep(0.2)
    pyautogui.press("enter")
    time.sleep(0.3)
    return f"Message sent to {receiver} via {app_name}."

def _send_whatsapp(receiver: str, message: str) -> str:
    return _desktop_send("WhatsApp", receiver, message)

def _send_telegram(receiver: str, message: str) -> str:
    return _desktop_send("Telegram", receiver, message)

def _send_signal(receiver: str, message: str) -> str:
    return _desktop_send("Signal", receiver, message)


def _send_discord(receiver: str, message: str) -> str:
    return _desktop_send("Discord", receiver, message)


def _send_instagram(receiver: str, message: str) -> str:
    _require_pyautogui()

    if not _open_browser_url("https://www.instagram.com/direct/new/"):
        return "Could not open Instagram in browser."

    _paste_text(receiver)
    time.sleep(1.5)

    pyautogui.press("down")
    time.sleep(0.3)
    pyautogui.press("enter")   
    time.sleep(0.4)

    for _ in range(4):
        pyautogui.press("tab")
        time.sleep(0.15)
    pyautogui.press("enter")
    time.sleep(2.0)

    _paste_text(message)
    time.sleep(0.2)
    pyautogui.press("enter")
    time.sleep(0.3)

    return f"Message sent to {receiver} via Instagram."


def _send_messenger(receiver: str, message: str) -> str:
    _require_pyautogui()

    if not _open_browser_url("https://www.messenger.com/"):
        return "Could not open Messenger in browser."


    _search_in_app(receiver)
    time.sleep(0.5)
    pyautogui.press("down")
    time.sleep(0.3)
    pyautogui.press("enter")
    time.sleep(1.0)

    _paste_text(message)
    time.sleep(0.2)
    pyautogui.press("enter")
    time.sleep(0.3)

    return f"Message sent to {receiver} via Messenger."

_PLATFORM_MAP = [
    ({"whatsapp", "wp", "wapp"},              _send_whatsapp),
    ({"telegram", "tg"},                      _send_telegram),
    ({"instagram", "ig", "insta"},            _send_instagram),
    ({"signal"},                               _send_signal),
    ({"discord"},                              _send_discord),
    ({"messenger", "facebook", "fb"},         _send_messenger),
]


def _resolve_platform(platform_str: str):
    key = platform_str.lower().strip()
    for keywords, handler in _PLATFORM_MAP:
        if any(k in key for k in keywords):
            return handler
    return lambda r, m: _desktop_send(platform_str.strip().title(), r, m)


def send_message(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params       = parameters or {}
    receiver     = params.get("receiver", "").strip()
    message_text = params.get("message_text", "").strip()
    platform     = params.get("platform", "whatsapp").strip()

    if not receiver:
        return "Please specify a recipient."
    if not message_text:
        return "Please specify the message content."
    if not _PYAUTOGUI:
        return "PyAutoGUI is not installed — cannot control the desktop."

    preview = message_text[:50] + ("…" if len(message_text) > 50 else "")
    print(f"[SendMessage] 📨 {platform} → {receiver}: {preview}")
    if player:
        player.write_log(f"[msg] {platform} → {receiver}")

    try:
        handler = _resolve_platform(platform)
        result  = handler(receiver, message_text)
    except Exception as e:
        result = f"Could not send message: {e}"

    print(f"[SendMessage] {'✅' if 'sent' in result.lower() else '❌'} {result}")
    if player:
        player.write_log(f"[msg] {result}")

    return result


def _focus_or_open_whatsapp(player=None) -> bool:
    """Focus an already-open WhatsApp window first, otherwise launch WhatsApp Desktop."""
    try:
        from actions.open_app import focus_existing_app_window, open_app

        if focus_existing_app_window("whatsapp"):
            print("[WhatsApp] Focused existing WhatsApp window.")
            if player:
                player.write_log("SYS: [WhatsApp] Focused existing WhatsApp window.")
            time.sleep(0.35)
            return True
        open_app(parameters={"app_name": "WhatsApp"}, player=player)
        time.sleep(1.5)
        return True
    except Exception:
        return _open_app("WhatsApp")


def _get_latest_screenshot_path() -> Path | None:
    """Return the most recently modified image from the configured screenshot directory."""
    try:
        from actions.screenshot import resolve_screenshot_dir

        shot_dir = resolve_screenshot_dir()
    except Exception:
        shot_dir = Path(r"C:\Users\YATHISH\OneDrive\Pictures\Screenshots")

    if not shot_dir.is_dir():
        return None
    exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
    images = [p for p in shot_dir.iterdir() if p.is_file() and p.suffix.lower() in exts]
    if not images:
        return None
    return max(images, key=lambda p: p.stat().st_mtime)


def _copy_image_to_clipboard(image_path: Path) -> bool:
    """Copy a local image file to the Windows clipboard via PowerShell System.Windows.Forms."""
    if _get_os() != "windows":
        return False
    safe_path = str(image_path).replace("'", "''")
    ps_cmd = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        f"$img = [System.Drawing.Image]::FromFile('{safe_path}'); "
        "[System.Windows.Forms.Clipboard]::SetImage($img); "
        "$img.Dispose()"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return res.returncode == 0
    except Exception:
        return False


def open_whatsapp_chat(receiver: str, player=None) -> str:
    """
    Open a specific WhatsApp chat (contact or group) and STOP without typing or sending any message.
    """
    target = (receiver or "").strip()
    if not target:
        return "Please specify which WhatsApp chat to open."

    if not _PYAUTOGUI:
        return "PyAutoGUI is not installed — cannot open the WhatsApp chat automatically."

    if not _focus_or_open_whatsapp(player=player):
        return "Could not open WhatsApp."

    try:
        _search_in_app(target)
        time.sleep(0.6)
        pyautogui.press("down")
        time.sleep(0.2)
        pyautogui.press("enter")
        time.sleep(0.35)
        msg = f"Opened WhatsApp chat with {target}. No message was sent."
        print(f"[WhatsApp] {msg}")
        if player:
            player.write_log(f"SYS: [WhatsApp] {msg}")
        return msg
    except Exception as e:
        return f"Could not open WhatsApp chat with {target}: {e}"


def share_whatsapp_link(
    url: str,
    receiver: str = "",
    confirm: bool = False,
    player=None,
) -> str:
    """
    Share a link/URL on WhatsApp. Requires explicit `confirm=True` before sending.
    """
    import urllib.parse
    import webbrowser

    clean_url = (url or "").strip()
    target = (receiver or "").strip()
    if not clean_url:
        return "Please provide a link/URL to share on WhatsApp."

    if not confirm:
        dest = f" to {target}" if target else ""
        return (
            f"Confirmation required before sharing link{dest} on WhatsApp: {clean_url}. "
            "Please confirm if you want me to send it."
        )

    if target:
        if not _PYAUTOGUI:
            return "PyAutoGUI is not installed — cannot send the link directly."
        open_res = open_whatsapp_chat(target, player=player)
        if not open_res.startswith("Opened WhatsApp chat"):
            return open_res
        _paste_text(clean_url)
        time.sleep(0.25)
        pyautogui.press("enter")
        msg = f"Shared link with {target} on WhatsApp."
        if player:
            player.write_log(f"SYS: [WhatsApp] {msg}")
        return msg

    encoded = urllib.parse.quote(clean_url, safe="")
    deep_link = f"whatsapp://send?text={encoded}"
    try:
        webbrowser.open(deep_link)
        msg = f"Opened WhatsApp link draft for {clean_url}."
        if player:
            player.write_log(f"SYS: [WhatsApp] {msg}")
        return msg
    except Exception as e:
        return f"Could not open WhatsApp share link: {e}"


def share_whatsapp_photo(
    receiver: str = "",
    image_path: str = "",
    use_latest_screenshot: bool = False,
    confirm: bool = False,
    player=None,
) -> str:
    """
    Share a local photo or latest screenshot on WhatsApp. Requires `confirm=True` before sending.
    """
    target = (receiver or "").strip()
    chosen: Path | None = None

    if use_latest_screenshot or not (image_path or "").strip():
        chosen = _get_latest_screenshot_path()
    else:
        cand = Path(image_path.strip()).expanduser()
        if cand.is_file():
            chosen = cand

    if chosen is None or not chosen.is_file():
        return "No image file or screenshot found to share on WhatsApp."

    if not confirm:
        dest = f" to {target}" if target else ""
        return (
            f"Confirmation required before sending photo '{chosen.name}'{dest} on WhatsApp. "
            "Please confirm if you want me to send it."
        )

    if not _PYAUTOGUI:
        return "PyAutoGUI is not installed — cannot attach the photo on WhatsApp."

    if not _copy_image_to_clipboard(chosen):
        return f"Could not copy '{chosen.name}' to the clipboard."

    if target:
        open_res = open_whatsapp_chat(target, player=player)
        if not open_res.startswith("Opened WhatsApp chat"):
            return open_res
    elif not _focus_or_open_whatsapp(player=player):
        return "Could not open WhatsApp."

    time.sleep(0.35)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.9)
    pyautogui.press("enter")
    msg = f"Shared photo '{chosen.name}'" + (f" with {target}" if target else "") + " on WhatsApp."
    if player:
        player.write_log(f"SYS: [WhatsApp] {msg}")
    return msg