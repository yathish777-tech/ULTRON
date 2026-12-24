import json
import re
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
            from actions.open_app import open_app as _silent_open_app

            res = _silent_open_app(parameters={"app_name": app_name})
            return not res.lower().startswith(("could not", "failed", "unsupported"))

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

def _get_identity() -> tuple[str, str]:
    try:
        from memory.config_manager import get_assistant_name, get_owner_name

        return get_assistant_name() or "VISION", get_owner_name() or "User"
    except Exception:
        return "VISION", "User"


def _extract_busy_timeframe(text_low: str) -> str:
    """Return compact timeframe token (e.g. '1hr', '2hrs', '30 mins') or '' if unspecified."""
    if re.search(r"\b(?:1\s*h(?:r|rs|our|ours)?|one\s+hour|oru\s+mani\s+neram)\b", text_low):
        return "1hr"
    m_hr = re.search(r"\b(\d+)\s*(?:hr|hrs|hour|hours)\b", text_low)
    if m_hr:
        n = m_hr.group(1)
        return "1hr" if n == "1" else f"{n}hrs"
    m_min = re.search(r"\b(\d+)\s*(?:min|mins|minute|minutes)\b", text_low)
    if m_min:
        n = m_min.group(1)
        return "1 min" if n == "1" else f"{n} mins"
    if re.search(r"\b(?:half\s+an?\s+hour|arai\s+mani)\b", text_low):
        return "30 mins"
    return ""


def compose_whatsapp_message(receiver: str, raw_message: str) -> str:
    """
    Strip leaked English/Tamil/Tanglish command wrappers and enforce the exact
    third-person assistant format for busy / contact-later messages.
    Normal direct messages ('Hi', 'Reached home', 'Call me', 'Ok') pass through untouched.
    """
    msg = re.sub(r"\s+", " ", str(raw_message or "")).strip()
    if not msg:
        return ""

    assistant_name, owner_name = _get_identity()
    low = msg.lower()

    # Strip leaked command wrappers first
    rec_esc = re.escape((receiver or "").strip())
    wrapper_patterns = [
        rf",?\s*\b{rec_esc}\s+(?:kita|kitta)\s+(?:solla|sola|sollu)\s*(?:sonna|sonnen|solunga|sollunga)?\.?$" if rec_esc else r"",
        r",?\s*\b(?:avan|ava|avanga)\s+(?:kita|kitta)\s+(?:solla|sola|sollu)\s*(?:sonna|sonnen)?\.?$",
        rf",?\s*\b{rec_esc}\s+ku\s+(?:message|msg|sollu|send)\s*(?:pannu|panu|anuppu)?\.?$" if rec_esc else r"",
        rf"^(?:tell|ask|message|text)\s+{rec_esc}\s+(?:that|saying)\s+" if rec_esc else r"",
        rf"^send\s+(?:a\s+message\s+)?to\s+{rec_esc}\s+saying\s+" if rec_esc else r"",
    ]
    cleaned = msg
    for pat in wrapper_patterns:
        if pat:
            cleaned = re.sub(pat, "", cleaned, flags=re.IGNORECASE).strip(" ,.-")
    cleaned = cleaned or msg
    low_clean = cleaned.lower()

    # Detect busy / contact-later intent (English, Tanglish, Tamil, or legacy template)
    is_legacy_tpl = "your vision personal assistant" in low or (
        "i'm busy right now" in low and "assistant" in low
    )
    busy_markers = (
        "busy", "busy ya iruken", "busya iruken", "busy ah iruken",
        "பிஸி", "வேலையில இருக்கேன்",
    )
    later_markers = (
        "aprm message", "arpm message", "appuram message", "apram message",
        "aprm pesuren", "arpm pesuren", "oru mani neram",
        "message in ", "contact later", "call later", "text later", "message later",
        "அப்புறம்",
    )
    if is_legacy_tpl or any(k in low_clean for k in busy_markers) or any(k in low_clean for k in later_markers):
        tf = _extract_busy_timeframe(low)
        if tf:
            return (
                f"I am {assistant_name}, {owner_name}'s personal AI Assistant, "
                f"he is busy right now, he will contact you after {tf}."
            )
        return (
            f"I am {assistant_name}, {owner_name}'s personal AI Assistant, "
            f"he is busy right now, he will contact you later."
        )

    return cleaned


def _send_whatsapp(receiver: str, message: str) -> str:
    composed = compose_whatsapp_message(receiver, message)
    return _desktop_send("WhatsApp", receiver, composed)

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

    ok_sent = "sent" in result.lower() and "could not" not in result.lower()
    print(f"[SendMessage] {'✅' if ok_sent else '❌'} {result}")
    if player:
        player.write_log(f"[msg] {result}")
        if hasattr(player, "show_island_toast"):
            try:
                plat_lbl = platform.strip().title() if platform else "Message"
                toast_msg = (
                    f"{plat_lbl} sent to {receiver}"
                    if ok_sent
                    else f"{plat_lbl} send failed: {result[:36]}"
                )
                player.show_island_toast(toast_msg[:56])
            except Exception:
                pass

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
        shot_dir = Path.home() / "OneDrive" / "Pictures" / "Screenshots"

    if not shot_dir.is_dir():
        return None
    exts = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
    images = [p for p in shot_dir.iterdir() if p.is_file() and p.suffix.lower() in exts]
    if not images:
        return None
    return max(images, key=lambda p: p.stat().st_mtime)


def _copy_image_to_clipboard(image_path: Path) -> tuple[bool, str]:
    """
    Copy a local image file to the Windows clipboard.

    Primary: Pure Python PIL -> Win32 CF_DIB via ctypes (fast, no STA issue).
    Fallback: PowerShell with explicit `-STA` flag and stderr diagnostics.
    Returns (success, detail_message).
    """
    if _get_os() != "windows":
        return False, "Clipboard image copy is only supported on Windows."

    # 1. Fast native CF_DIB path via Pillow + ctypes
    try:
        import ctypes
        import io
        from PIL import Image

        img = Image.open(image_path).convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="BMP")
        dib_data = buf.getvalue()[14:]  # strip 14-byte BITMAPFILEHEADER

        CF_DIB = 8
        GMEM_MOVEABLE = 0x0002
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p

        if not user32.OpenClipboard(None):
            raise RuntimeError("OpenClipboard returned False")
        try:
            user32.EmptyClipboard()
            h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(dib_data))
            if not h_mem:
                raise RuntimeError("GlobalAlloc failed")
            ptr = kernel32.GlobalLock(h_mem)
            if not ptr:
                raise RuntimeError("GlobalLock failed")
            try:
                ctypes.memmove(ptr, dib_data, len(dib_data))
            finally:
                kernel32.GlobalUnlock(h_mem)
            if not user32.SetClipboardData(CF_DIB, h_mem):
                raise RuntimeError("SetClipboardData(CF_DIB) failed")
        finally:
            user32.CloseClipboard()
        return True, "Copied via Win32 CF_DIB."
    except Exception as dib_exc:
        print(f"[WhatsApp] CF_DIB clipboard copy failed ({dib_exc}); trying PowerShell -STA...")

    # 2. Explicit -STA PowerShell fallback (required for WinForms Clipboard::SetImage)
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
            ["powershell", "-STA", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=12,
        )
        if res.returncode == 0:
            return True, "Copied via PowerShell -STA."
        err = (res.stderr or res.stdout or f"exit code {res.returncode}").strip()
        return False, f"PowerShell -STA clipboard copy failed: {err[:180]}"
    except Exception as exc:
        return False, f"Clipboard copy failed: {exc}"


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

    # 1. Open/focus the target WhatsApp chat FIRST so searching by clipboard
    #    does not overwrite the image placed on the clipboard below.
    if target:
        open_res = open_whatsapp_chat(target, player=player)
        if not open_res.startswith("Opened WhatsApp chat"):
            return f"Failed to open chat '{target}': {open_res}"
    elif not _focus_or_open_whatsapp(player=player):
        return "Could not focus or open WhatsApp Desktop."

    # 2. THEN copy the image to the clipboard (never overwritten by chat search).
    copied, copy_detail = _copy_image_to_clipboard(chosen)
    if not copied:
        msg = f"Failed at clipboard step for '{chosen.name}': {copy_detail}"
        print(f"[WhatsApp] {msg}")
        if player:
            player.write_log(f"ERR: [WhatsApp] {msg}")
        return msg
    print(f"[WhatsApp] Clipboard ready for '{chosen.name}': {copy_detail}")
    if player:
        player.write_log(f"SYS: [WhatsApp] Clipboard ready: {copy_detail}")

    # 3. Paste into the focused message box and wait for preview modal.
    try:
        # Ensure WhatsApp Desktop settles focus inside the message box before pasting
        time.sleep(0.6)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(1.5)  # wait for WhatsApp image preview modal to render
        if confirm:
            pyautogui.press("enter")
    except Exception as exc:
        msg = f"Copied '{chosen.name}' ({copy_detail}), but paste/send failed: {exc}"
        if player:
            player.write_log(f"ERR: [WhatsApp] {msg}")
        return msg

    msg = (
        f"Shared photo '{chosen.name}'"
        + (f" with {target}" if target else "")
        + f" on WhatsApp ({copy_detail})."
    )
    if player:
        player.write_log(f"SYS: [WhatsApp] {msg}")
    return msg