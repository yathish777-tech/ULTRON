# computer_settings.py
from __future__ import annotations

from contextlib import contextmanager
import json
import math
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
from typing import Any, Optional

try:
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

try:
    import pyperclip

    _PYPERCLIP = True
except ImportError:
    _PYPERCLIP = False

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

if _OS == "Windows":
    _WIN_HIDE: dict[str, Any] = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE = {}


def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def _get_api_key() -> str:
    path = _get_base_dir() / "config" / "api_keys.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _clamp_pct(value: float | int) -> int:
    """Clamp percentage strictly to integer 0..100."""
    return max(0, min(100, int(round(float(value)))))


@contextmanager
def _com_context():
    """Ensure COM is initialized on worker threads before pycaw/WMI calls."""
    initialized = False
    if _OS == "Windows":
        try:
            import comtypes

            comtypes.CoInitialize()
            initialized = True
        except Exception:
            pass
    try:
        yield
    finally:
        if initialized:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass


def _get_windows_volume_endpoint():
    """Return pycaw IAudioEndpointVolume interface for default speakers, or None."""
    if _OS != "Windows":
        return None
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    dev = AudioUtilities.GetSpeakers()
    if dev is None:
        return None
    if hasattr(dev, "EndpointVolume") and dev.EndpointVolume is not None:
        return dev.EndpointVolume
    interface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


def _get_volume_state() -> tuple[Optional[int], Optional[bool]]:
    """Return `(volume_percent_0_100, is_muted)` or `(None, None)` if unavailable."""
    if _OS == "Windows":
        try:
            with _com_context():
                vol = _get_windows_volume_endpoint()
                if vol is not None:
                    pct = _clamp_pct(vol.GetMasterVolumeLevelScalar() * 100.0)
                    muted = bool(vol.GetMute())
                    return pct, muted
        except Exception:
            pass
        return None, None

    if _OS == "Darwin":
        try:
            res = subprocess.run(
                ["osascript", "-e", "get volume settings"],
                capture_output=True,
                text=True,
                timeout=4,
            )
            if res.returncode == 0:
                m_v = re.search(r"output volume:(\d+)", res.stdout)
                m_m = re.search(r"output muted:(true|false)", res.stdout, re.I)
                pct = _clamp_pct(int(m_v.group(1))) if m_v else None
                muted = (m_m.group(1).lower() == "true") if m_m else None
                return pct, muted
        except Exception:
            pass
        return None, None

    try:
        v_res = subprocess.run(
            ["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        m_res = subprocess.run(
            ["pactl", "get-sink-mute", "@DEFAULT_SINK@"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        m_v = re.search(r"(\d+)%", v_res.stdout) if v_res.returncode == 0 else None
        pct = _clamp_pct(int(m_v.group(1))) if m_v else None
        muted = ("yes" in m_res.stdout.lower()) if m_res.returncode == 0 else None
        return pct, muted
    except Exception:
        return None, None


def set_volume(level: int | float) -> dict[str, Any]:
    """Set master system volume strictly clamped to 0-100%."""
    target = _clamp_pct(level)

    if _OS == "Windows":
        try:
            with _com_context():
                vol = _get_windows_volume_endpoint()
                if vol is not None:
                    vol.SetMasterVolumeLevelScalar(target / 100.0, None)
                    muted = bool(vol.GetMute())
                    msg = f"Volume set to {target}%."
                    print(f"[AUDIO] set_volume level={target}% muted={muted} backend=pycaw")
                    return {"ok": True, "level": target, "muted": muted, "backend": "pycaw", "message": msg}
        except Exception as exc:
            print(f"[AUDIO] pycaw set_volume failed: {exc}")

        if _PYAUTOGUI:
            try:
                # Coarse keypress fallback when pycaw is unavailable.
                for _ in range(50):
                    pyautogui.press("volumedown")
                for _ in range(target // 2):
                    pyautogui.press("volumeup")
                msg = f"Volume adjusted toward {target}% (keypress fallback)."
                print(f"[AUDIO] set_volume level={target}% backend=pyautogui")
                return {"ok": True, "level": target, "muted": None, "backend": "pyautogui", "message": msg}
            except Exception as exc:
                msg = f"Could not set volume: {exc}"
                print(f"[AUDIO] ERROR {msg}")
                return {"ok": False, "level": target, "muted": None, "backend": "none", "message": msg}

        msg = "Audio control backend unavailable."
        print(f"[AUDIO] ERROR {msg}")
        return {"ok": False, "level": target, "muted": None, "backend": "none", "message": msg}

    if _OS == "Darwin":
        try:
            res = subprocess.run(
                ["osascript", "-e", f"set volume output volume {target}"],
                capture_output=True,
                text=True,
                timeout=4,
            )
            ok = res.returncode == 0
            msg = f"Volume set to {target}%." if ok else f"Could not set volume: {res.stderr.strip()}"
            print(f"[AUDIO] set_volume level={target}% backend=osascript ok={ok}")
            return {"ok": ok, "level": target, "muted": None, "backend": "osascript", "message": msg}
        except Exception as exc:
            return {"ok": False, "level": target, "muted": None, "backend": "osascript", "message": str(exc)}

    try:
        res = subprocess.run(
            ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{target}%"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        ok = res.returncode == 0
        msg = f"Volume set to {target}%." if ok else f"Could not set volume: {res.stderr.strip()}"
        print(f"[AUDIO] set_volume level={target}% backend=pactl ok={ok}")
        return {"ok": ok, "level": target, "muted": None, "backend": "pactl", "message": msg}
    except Exception as exc:
        return {"ok": False, "level": target, "muted": None, "backend": "pactl", "message": str(exc)}


def adjust_volume(delta: int | float) -> dict[str, Any]:
    """Adjust master system volume by `delta` (-100..+100), clamped to 0-100%."""
    step = int(round(float(delta)))
    cur, _ = _get_volume_state()
    if cur is not None:
        return set_volume(_clamp_pct(cur + step))

    if _OS == "Windows" and _PYAUTOGUI:
        try:
            key = "volumeup" if step >= 0 else "volumedown"
            presses = max(1, min(50, abs(step) // 2 or 1))
            for _ in range(presses):
                pyautogui.press(key)
            msg = f"Volume {'increased' if step >= 0 else 'decreased'}."
            print(f"[AUDIO] adjust_volume delta={step} backend=pyautogui")
            return {"ok": True, "level": None, "muted": None, "backend": "pyautogui", "message": msg}
        except Exception as exc:
            return {"ok": False, "level": None, "muted": None, "backend": "none", "message": str(exc)}

    if _OS == "Darwin":
        sign = "+" if step >= 0 else "-"
        res = subprocess.run(
            ["osascript", "-e", f"set volume output volume (output volume of (get volume settings) {sign} {abs(step)})"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        ok = res.returncode == 0
        return {"ok": ok, "level": None, "muted": None, "backend": "osascript", "message": "Volume adjusted." if ok else res.stderr.strip()}

    if _OS == "Linux":
        sign = "+" if step >= 0 else "-"
        res = subprocess.run(
            ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{sign}{abs(step)}%"],
            capture_output=True,
            text=True,
            timeout=4,
        )
        ok = res.returncode == 0
        return {"ok": ok, "level": None, "muted": None, "backend": "pactl", "message": "Volume adjusted." if ok else res.stderr.strip()}

    return {"ok": False, "level": None, "muted": None, "backend": "none", "message": "Audio adjustment unavailable."}


def mute_volume(muted: bool = True) -> dict[str, Any]:
    """Explicitly mute (`muted=True`) or unmute (`muted=False`) system output audio."""
    want_mute = bool(muted)

    if _OS == "Windows":
        try:
            with _com_context():
                vol = _get_windows_volume_endpoint()
                if vol is not None:
                    vol.SetMute(1 if want_mute else 0, None)
                    msg = "System audio muted." if want_mute else "System audio unmuted."
                    print(f"[AUDIO] mute_volume muted={want_mute} backend=pycaw")
                    return {"ok": True, "muted": want_mute, "backend": "pycaw", "message": msg}
        except Exception as exc:
            print(f"[AUDIO] pycaw mute_volume failed: {exc}")

        if _PYAUTOGUI:
            try:
                pyautogui.press("volumemute")
                msg = "Toggled system mute."
                print(f"[AUDIO] mute_volume muted={want_mute} backend=pyautogui")
                return {"ok": True, "muted": want_mute, "backend": "pyautogui", "message": msg}
            except Exception as exc:
                return {"ok": False, "muted": want_mute, "backend": "none", "message": str(exc)}

        return {"ok": False, "muted": want_mute, "backend": "none", "message": "Audio mute backend unavailable."}

    if _OS == "Darwin":
        expr = "set volume with output muted" if want_mute else "set volume without output muted"
        res = subprocess.run(["osascript", "-e", expr], capture_output=True, text=True, timeout=4)
        ok = res.returncode == 0
        return {"ok": ok, "muted": want_mute, "backend": "osascript", "message": "System audio muted." if want_mute else "System audio unmuted."}

    flag = "1" if want_mute else "0"
    res = subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", flag], capture_output=True, text=True, timeout=4)
    ok = res.returncode == 0
    return {"ok": ok, "muted": want_mute, "backend": "pactl", "message": "System audio muted." if want_mute else "System audio unmuted."}


def _get_brightness_percent() -> Optional[int]:
    """Return current primary display brightness (0-100) or None if unavailable."""
    if _OS == "Windows":
        try:
            import screen_brightness_control as sbc  # type: ignore

            vals = sbc.get_brightness()
            if isinstance(vals, list) and vals:
                return _clamp_pct(vals[0])
            if isinstance(vals, (int, float)):
                return _clamp_pct(vals)
        except Exception:
            pass

        try:
            import wmi  # type: ignore

            with _com_context():
                w = wmi.WMI(namespace="root/wmi")
                items = w.WmiMonitorBrightness()
                if items:
                    return _clamp_pct(items[0].CurrentBrightness)
        except Exception:
            pass

        try:
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness",
                ],
                capture_output=True,
                text=True,
                timeout=5,
                **_WIN_HIDE,
            )
            out = res.stdout.strip()
            if res.returncode == 0 and out.isdigit():
                return _clamp_pct(int(out))
        except Exception:
            pass
        return None

    if _OS == "Linux":
        try:
            res = subprocess.run(["brightnessctl", "-m"], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                m = re.search(r"(\d+)%", res.stdout)
                if m:
                    return _clamp_pct(int(m.group(1)))
        except Exception:
            pass
        return None

    return None


def set_brightness(level: int | float) -> dict[str, Any]:
    """Set display brightness strictly clamped to 0-100% with safe fallbacks."""
    target = _clamp_pct(level)

    if _OS == "Windows":
        try:
            import screen_brightness_control as sbc  # type: ignore

            sbc.set_brightness(target)
            msg = f"Brightness set to {target}%."
            print(f"[BRIGHTNESS] set_brightness level={target}% backend=sbc")
            return {"ok": True, "level": target, "backend": "sbc", "message": msg}
        except Exception:
            pass

        try:
            import wmi  # type: ignore

            with _com_context():
                w = wmi.WMI(namespace="root/wmi")
                methods = w.WmiMonitorBrightnessMethods()
                if methods:
                    methods[0].WmiSetBrightness(target, 0)
                    msg = f"Brightness set to {target}%."
                    print(f"[BRIGHTNESS] set_brightness level={target}% backend=wmi")
                    return {"ok": True, "level": target, "backend": "wmi", "message": msg}
        except Exception:
            pass

        try:
            ps_cmd = (
                "$m = Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods -ErrorAction SilentlyContinue; "
                "if (-not $m) { exit 2 }; "
                f"foreach ($d in $m) {{ Invoke-CimMethod -InputObject $d -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={target}}} | Out-Null }}"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=6,
                **_WIN_HIDE,
            )
            if res.returncode == 0:
                msg = f"Brightness set to {target}%."
                print(f"[BRIGHTNESS] set_brightness level={target}% backend=powershell_cim")
                return {"ok": True, "level": target, "backend": "powershell_cim", "message": msg}
        except Exception as exc:
            print(f"[BRIGHTNESS] PowerShell CIM set_brightness failed: {exc}")

        msg = "Brightness control is unavailable on this display."
        print(f"[BRIGHTNESS] WARN {msg}")
        return {"ok": False, "level": target, "backend": "none", "message": msg}

    if _OS == "Darwin":
        try:
            key_code = 144 if target >= 50 else 145
            res = subprocess.run(
                ["osascript", "-e", f'tell application "System Events" to key code {key_code}'],
                capture_output=True,
                text=True,
                timeout=4,
            )
            ok = res.returncode == 0
            return {"ok": ok, "level": target, "backend": "osascript", "message": f"Brightness adjusted toward {target}%." if ok else res.stderr.strip()}
        except Exception as exc:
            return {"ok": False, "level": target, "backend": "osascript", "message": str(exc)}

    try:
        res = subprocess.run(["brightnessctl", "set", f"{target}%"], capture_output=True, text=True, timeout=4)
        if res.returncode == 0:
            return {"ok": True, "level": target, "backend": "brightnessctl", "message": f"Brightness set to {target}%."}
    except Exception:
        pass
    return {"ok": False, "level": target, "backend": "none", "message": "Brightness control is unavailable on this display."}


def adjust_brightness(delta: int | float) -> dict[str, Any]:
    """Adjust display brightness by `delta` (-100..+100), clamped to 0-100%."""
    step = int(round(float(delta)))
    cur = _get_brightness_percent()
    if cur is not None:
        return set_brightness(_clamp_pct(cur + step))

    if _OS == "Darwin":
        key_code = 144 if step >= 0 else 145
        res = subprocess.run(
            ["osascript", "-e", f'tell application "System Events" to key code {key_code}'],
            capture_output=True,
            text=True,
            timeout=4,
        )
        ok = res.returncode == 0
        return {"ok": ok, "level": None, "backend": "osascript", "message": "Brightness adjusted." if ok else res.stderr.strip()}

    if _OS == "Linux":
        arg = f"+{abs(step)}%" if step >= 0 else f"{abs(step)}%-"
        try:
            res = subprocess.run(["brightnessctl", "set", arg], capture_output=True, text=True, timeout=4)
            if res.returncode == 0:
                return {"ok": True, "level": None, "backend": "brightnessctl", "message": "Brightness adjusted."}
        except Exception:
            pass

    msg = "Brightness control is unavailable on this display."
    print(f"[BRIGHTNESS] WARN {msg}")
    return {"ok": False, "level": None, "backend": "none", "message": msg}


def get_system_audio_brightness_status() -> dict[str, Any]:
    """Return current volume %, mute state, and brightness % cleanly."""
    vol_pct, vol_muted = _get_volume_state()
    bri_pct = _get_brightness_percent()
    return {
        "volume_percent":     vol_pct,
        "volume_muted":       vol_muted,
        "brightness_percent": bri_pct,
        "os":                 _OS,
    }


def _get_macos_wifi_interface() -> str:
    try:
        result = subprocess.run(
            ["networksetup", "-listallhardwareports"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        lines = result.stdout.splitlines()
        for i, line in enumerate(lines):
            if "Wi-Fi" in line or "AirPort" in line:
                for j in range(i, min(i + 4, len(lines))):
                    if lines[j].startswith("Device:"):
                        return lines[j].split(":", 1)[1].strip()
    except Exception:
        pass
    return "en0"


def volume_up():
    return adjust_volume(+10)["message"]


def volume_down():
    return adjust_volume(-10)["message"]


def volume_mute():
    _, cur_muted = _get_volume_state()
    target = True if cur_muted is None else (not cur_muted)
    return mute_volume(target)["message"]


def volume_set(value: int):
    return set_volume(value)["message"]


def brightness_up():
    return adjust_brightness(+10)["message"]


def brightness_down():
    return adjust_brightness(-10)["message"]


def close_notepad():
    try:
        from actions.open_app import focus_existing_app_window

        focus_existing_app_window("notepad")
        time.sleep(0.15)
    except Exception:
        pass
    close_window()


def close_app():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "q")
    else:
        pyautogui.hotkey("alt", "f4")


def close_window():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "w")
    else:
        pyautogui.hotkey("ctrl", "w")


def full_screen():
    if _OS == "Darwin":
        pyautogui.hotkey("ctrl", "command", "f")
    else:
        pyautogui.press("f11")


def minimize_window():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "m")
    else:
        pyautogui.hotkey("win", "down")


def maximize_window():
    if _OS == "Darwin":
        subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to keystroke "f" using {control down, command down}',
            ],
            capture_output=True,
        )
    elif _OS == "Windows":
        pyautogui.hotkey("win", "up")
    else:
        try:
            subprocess.run(
                ["wmctrl", "-r", ":ACTIVE:", "-b", "add,maximized_vert,maximized_horz"],
                capture_output=True,
            )
        except Exception:
            pyautogui.hotkey("super", "up")


def snap_left():
    if _OS == "Windows":
        pyautogui.hotkey("win", "left")
    elif _OS == "Darwin":
        try:
            subprocess.run(["open", "-a", "Rectangle"], capture_output=True, timeout=1)
        except Exception:
            pass
        pyautogui.hotkey("ctrl", "option", "left")
    else:
        try:
            subprocess.run(["wmctrl", "-r", ":ACTIVE:", "-e", "0,0,0,960,1080"], capture_output=True)
        except Exception:
            pass


def snap_right():
    if _OS == "Windows":
        pyautogui.hotkey("win", "right")
    elif _OS == "Darwin":
        try:
            subprocess.run(["open", "-a", "Rectangle"], capture_output=True, timeout=1)
        except Exception:
            pass
        pyautogui.hotkey("ctrl", "option", "right")
    else:
        try:
            subprocess.run(["wmctrl", "-r", ":ACTIVE:", "-e", "0,960,0,960,1080"], capture_output=True)
        except Exception:
            pass


def switch_window():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "tab")
    else:
        pyautogui.hotkey("alt", "tab")


def show_desktop():
    if _OS == "Darwin":
        pyautogui.hotkey("fn", "f11")
    elif _OS == "Windows":
        pyautogui.hotkey("win", "d")
    else:
        pyautogui.hotkey("super", "d")


def open_task_manager():
    if _OS == "Windows":
        pyautogui.hotkey("ctrl", "shift", "esc")
    elif _OS == "Darwin":
        subprocess.Popen(["open", "-a", "Activity Monitor"])
    else:
        for cmd in [["gnome-system-monitor"], ["xfce4-taskmanager"], ["htop"]]:
            if subprocess.run(["which", cmd[0]], capture_output=True).returncode == 0:
                subprocess.Popen(cmd)
                break


def focus_search():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "l")
    else:
        pyautogui.hotkey("ctrl", "l")


VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_MEDIA_PLAY_PAUSE = 0xB3
_KEYEVENTF_KEYUP = 0x0002


def _send_media_vk(vk_code: int) -> bool:
    """Tier 1: Send a Windows Media Virtual Key (same session shown in Win + A)."""
    if _OS != "Windows":
        return False
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.keybd_event(int(vk_code), 0, 0, 0)
        time.sleep(0.02)
        user32.keybd_event(int(vk_code), 0, _KEYEVENTF_KEYUP, 0)
        return True
    except Exception as exc:
        print(f"[Media] keybd_event failed (vk=0x{vk_code:02X}): {exc}")
        return False


def _winsdk_media_control(command: str) -> tuple[bool, str]:
    """Tier 2: Toggle/skip active media session via WinRT GSMTC (if winsdk is installed)."""
    try:
        import asyncio
        from winsdk.windows.media.control import (  # type: ignore
            GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        )
    except Exception:
        return False, "winsdk unavailable"

    async def _run():
        mgr = await MediaManager.request_async()
        session = mgr.get_current_session()
        if session is None:
            return False, "no active media session"
        title = ""
        try:
            props = await session.try_get_media_properties_async()
            title = (getattr(props, "title", "") or "").strip()
        except Exception:
            pass

        if command == "play_pause":
            ok = bool(await session.try_toggle_play_pause_async())
            verb = "Toggled playback"
        elif command == "next":
            ok = bool(await session.try_skip_next_async())
            verb = "Skipped to next track"
        else:
            ok = bool(await session.try_skip_previous_async())
            verb = "Went to previous track"

        label = f"{verb} for '{title}'." if title else f"{verb}."
        return ok, label

    try:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_run())
        finally:
            loop.close()
    except Exception as exc:
        return False, f"GSMTC error: {exc}"


def _quick_settings_media_click(command: str) -> tuple[bool, str]:
    """Tier 3: Open Win + A Quick Settings, click the media card button via UIA, and close."""
    if _OS != "Windows":
        return False, "Windows only"
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return False, "uiautomation unavailable"

    target_words = {
        "play_pause": ("pause", "play"),
        "next": ("next",),
        "prev": ("previous", "prev"),
    }.get(command, ("pause", "play"))

    try:
        pyautogui.hotkey("win", "a")
        time.sleep(0.45)
        win = auto.GetForegroundControl()
        if win is None:
            pyautogui.press("escape")
            return False, "Quick Settings window not found"
        for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=14):
            if getattr(ctrl, "ControlTypeName", "") != "ButtonControl":
                continue
            name = (getattr(ctrl, "Name", "") or "").strip()
            nl = name.lower()
            if any(w == nl or w in nl for w in target_words):
                ctrl.Click(simulateMove=False)
                time.sleep(0.15)
                pyautogui.press("escape")
                return True, f"Clicked '{name}' in Win+A media card."
        pyautogui.press("escape")
        return False, "media control button not found in Win+A"
    except Exception as exc:
        try:
            pyautogui.press("escape")
        except Exception:
            pass
        return False, f"Win+A fallback error: {exc}"


def _dispatch_media(command: str, vk_code: int, ok_msg: str) -> str:
    # Tier 1: Instant hardware/global media virtual key (no UI flash)
    if _send_media_vk(vk_code):
        return ok_msg
    # Tier 2: WinRT GSMTC session manager
    ok2, detail2 = _winsdk_media_control(command)
    if ok2:
        return detail2
    # Tier 3: Win + A Quick Settings UIA fallback
    ok3, detail3 = _quick_settings_media_click(command)
    if ok3:
        return detail3
    return f"Could not control media ({detail2}; {detail3})."


def media_play_pause() -> str:
    """Pause or resume the active Windows media session (YouTube, Spotify, etc.)."""
    return _dispatch_media("play_pause", VK_MEDIA_PLAY_PAUSE, "Toggled media play/pause.")


def media_next() -> str:
    """Skip to the next track/video in the active Windows media session."""
    return _dispatch_media("next", VK_MEDIA_NEXT_TRACK, "Skipped to next track.")


def media_prev() -> str:
    """Go back to the previous track/video in the active Windows media session."""
    return _dispatch_media("prev", VK_MEDIA_PREV_TRACK, "Returned to previous track.")


def get_now_playing() -> dict[str, object]:
    """
    Read the active Windows media session title, artist, and playing state via WinRT SMTC.
    Returns `{"title": str, "artist": str, "playing": bool, "available": bool}`.
    """
    empty: dict[str, object] = {"title": "", "artist": "", "playing": False, "available": False}
    try:
        import asyncio
        from winsdk.windows.media.control import (  # type: ignore
            GlobalSystemMediaTransportControlsSessionManager as MediaManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
        )
    except Exception:
        return empty

    async def _query() -> dict[str, object]:
        mgr = await MediaManager.request_async()
        session = mgr.get_current_session()
        if session is None:
            return empty
        title = ""
        artist = ""
        try:
            props = await session.try_get_media_properties_async()
            title = (getattr(props, "title", "") or "").strip()
            artist = (getattr(props, "artist", "") or "").strip()
        except Exception:
            pass
        playing = False
        try:
            info = session.get_playback_info()
            playing = info.playback_status == PlaybackStatus.PLAYING
        except Exception:
            pass
        return {"title": title, "artist": artist, "playing": playing, "available": True}

    try:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_query())
        finally:
            loop.close()
    except Exception:
        return empty


def pause_video() -> str:
    return media_play_pause()


def refresh_page():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "r")
    else:
        pyautogui.press("f5")


def close_tab():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "w")
    else:
        pyautogui.hotkey("ctrl", "w")


def new_tab():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "t")
    else:
        pyautogui.hotkey("ctrl", "t")


def next_tab():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "shift", "bracketright")
    else:
        pyautogui.hotkey("ctrl", "tab")


def prev_tab():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "shift", "bracketleft")
    else:
        pyautogui.hotkey("ctrl", "shift", "tab")


def go_back():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "left")
    else:
        pyautogui.hotkey("alt", "left")


def go_forward():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "right")
    else:
        pyautogui.hotkey("alt", "right")


def zoom_in():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "equal")
    else:
        pyautogui.hotkey("ctrl", "equal")


def zoom_out():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "minus")
    else:
        pyautogui.hotkey("ctrl", "minus")


def zoom_reset():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "0")
    else:
        pyautogui.hotkey("ctrl", "0")


def find_on_page():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "f")
    else:
        pyautogui.hotkey("ctrl", "f")


def reload_page_n(n: int):
    for _ in range(max(1, n)):
        refresh_page()
        time.sleep(0.8)


def scroll_up(amount: int = 500):
    pyautogui.scroll(amount)


def scroll_down(amount: int = 500):
    pyautogui.scroll(-amount)


def scroll_top():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "up")
    else:
        pyautogui.hotkey("ctrl", "home")


def scroll_bottom():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "down")
    else:
        pyautogui.hotkey("ctrl", "end")


def page_up():
    pyautogui.press("pageup")


def page_down():
    pyautogui.press("pagedown")


def copy():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "c")
    else:
        pyautogui.hotkey("ctrl", "c")


def paste():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "v")
    else:
        pyautogui.hotkey("ctrl", "v")


def cut():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "x")
    else:
        pyautogui.hotkey("ctrl", "x")


def undo():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "z")
    else:
        pyautogui.hotkey("ctrl", "z")


def redo():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "shift", "z")
    else:
        pyautogui.hotkey("ctrl", "y")


def select_all():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "a")
    else:
        pyautogui.hotkey("ctrl", "a")


def save_file():
    if _OS == "Darwin":
        pyautogui.hotkey("command", "s")
    else:
        pyautogui.hotkey("ctrl", "s")


def press_enter():
    pyautogui.press("enter")


def press_escape():
    pyautogui.press("escape")


def press_key(key: str):
    pyautogui.press(key)


def type_text(text: str, press_enter_after: bool = False):
    if not text:
        return
    if _PYPERCLIP:
        pyperclip.copy(str(text))
        time.sleep(0.15)
        paste()
    else:
        pyautogui.write(str(text), interval=0.03)
    if press_enter_after:
        time.sleep(0.1)
        pyautogui.press("enter")


def take_screenshot(player=None) -> str:
    """Capture a timestamped PNG screenshot via `actions.screenshot`."""
    try:
        from actions.screenshot import capture_screenshot

        res = capture_screenshot(mode="fullscreen", player=player)
        return res["message"]
    except Exception:
        if _PYAUTOGUI:
            if _OS == "Windows":
                pyautogui.hotkey("win", "shift", "s")
            elif _OS == "Darwin":
                pyautogui.hotkey("command", "shift", "3")
            else:
                pyautogui.hotkey("ctrl", "print_screen")
            return "Screenshot triggered."
        return "Screenshot unavailable."


def lock_screen():
    if _OS == "Windows":
        pyautogui.hotkey("win", "l")
    elif _OS == "Darwin":
        subprocess.run(["pmset", "displaysleepnow"], capture_output=True)
    else:
        for cmd in [
            ["gnome-screensaver-command", "-l"],
            ["xdg-screensaver", "lock"],
            ["loginctl", "lock-session"],
        ]:
            if subprocess.run(["which", cmd[0]], capture_output=True).returncode == 0:
                subprocess.run(cmd, capture_output=True)
                return


def open_system_settings():
    if _OS == "Windows":
        pyautogui.hotkey("win", "i")
    elif _OS == "Darwin":
        subprocess.Popen(["open", "-a", "System Preferences"])
    else:
        for cmd in [["gnome-control-center"], ["xfce4-settings-manager"], ["kcmshell5"]]:
            if subprocess.run(["which", cmd[0]], capture_output=True).returncode == 0:
                subprocess.Popen(cmd)
                return


def open_file_explorer():
    if _OS == "Windows":
        pyautogui.hotkey("win", "e")
    elif _OS == "Darwin":
        subprocess.Popen(["open", str(Path.home())])
    else:
        for cmd in [["nautilus"], ["thunar"], ["dolphin"], ["nemo"]]:
            if subprocess.run(["which", cmd[0]], capture_output=True).returncode == 0:
                subprocess.Popen(cmd)
                return
        subprocess.Popen(["xdg-open", str(Path.home())])


def sleep_display():
    if _OS == "Windows":
        try:
            import ctypes

            ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)
        except Exception as e:
            print(f"[Settings] sleep_display failed: {e}")
    elif _OS == "Darwin":
        subprocess.run(["pmset", "displaysleepnow"], capture_output=True)
    else:
        subprocess.run(["xset", "dpms", "force", "off"], capture_output=True)


def open_run():
    if _OS == "Windows":
        pyautogui.hotkey("win", "r")


def dark_mode():
    if _OS == "Darwin":
        subprocess.run(
            [
                "osascript",
                "-e",
                'tell app "System Events" to tell appearance preferences '
                "to set dark mode to not dark mode",
            ],
            capture_output=True,
        )
    elif _OS == "Windows":
        try:
            import winreg

            key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
            current, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, 1 - current)
            winreg.SetValueEx(key, "SystemUsesLightTheme", 0, winreg.REG_DWORD, 1 - current)
            winreg.CloseKey(key)
        except Exception as e:
            print(f"[Settings] dark_mode registry failed: {e}")
    else:
        try:
            result = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True,
                text=True,
            )
            current = result.stdout.strip()
            new_scheme = "'default'" if "dark" in current else "'prefer-dark'"
            subprocess.run(
                ["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", new_scheme],
                capture_output=True,
            )
        except Exception as e:
            print(f"[Settings] dark_mode Linux failed: {e}")


def _record_radio_task(task: str, ok: bool, detail: str) -> None:
    try:
        from memory.task_history import record_task

        record_task(task, "Complete" if ok else "Not Complete", detail=detail[:100])
    except Exception:
        pass


def _winsdk_radio_control(kind_name: str, turn_on: Optional[bool] = None) -> tuple[bool, str]:
    """Query or toggle Wi-Fi / Bluetooth via WinRT Windows.Devices.Radios.Radio."""
    if _OS != "Windows":
        return False, "WinRT radios are only available on Windows."
    try:
        import asyncio
        from winsdk.windows.devices.radios import (  # type: ignore
            Radio,
            RadioAccessStatus,
            RadioKind,
            RadioState,
        )
    except Exception as exc:
        return False, f"winsdk radio API unavailable ({exc})"

    target_kind = RadioKind.WIFI if kind_name == "wifi" else RadioKind.BLUETOOTH

    async def _run() -> tuple[bool, str]:
        if turn_on is not None:
            access = await Radio.request_access_async()
            if access != RadioAccessStatus.ALLOWED:
                return False, f"Windows denied {kind_name} radio access ({access})."
        radios = await Radio.get_radios_async()
        matched = [r for r in radios if r.kind == target_kind]
        if not matched:
            return False, f"No {kind_name} radio adapter found."
        if turn_on is None:
            states = [str(r.state).split(".")[-1].upper() for r in matched]
            is_on = any(r.state == RadioState.ON for r in matched)
            return True, f"{kind_name.capitalize()} is {'ON' if is_on else 'OFF'} ({', '.join(states)})."
        desired = RadioState.ON if turn_on else RadioState.OFF
        results = []
        for r in matched:
            res = await r.set_state_async(desired)
            results.append(res)
        if any(res == RadioAccessStatus.ALLOWED for res in results):
            return True, f"{kind_name.capitalize()} turned {'ON' if turn_on else 'OFF'}."
        return False, f"Windows denied toggling {kind_name} ({results[0]})."

    try:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(_run())
        finally:
            loop.close()
    except Exception as exc:
        return False, f"WinRT {kind_name} error: {exc}"


def wifi_status() -> str:
    """Return current Wi-Fi state, connected SSID, and signal strength."""
    if _OS == "Windows":
        try:
            proc = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                timeout=8,
                **_WIN_HIDE,
            )
            out = (proc.stdout or "").strip()
            state = ""
            ssid = ""
            signal = ""
            for line in out.splitlines():
                if ":" not in line:
                    continue
                k, v = line.split(":", 1)
                kl = k.strip().lower()
                val = v.strip()
                if kl == "state" and not state:
                    state = val
                elif kl == "ssid" and not ssid:
                    ssid = val
                elif kl == "signal" and not signal:
                    signal = val
            if ssid:
                msg = f"Wi-Fi is connected to '{ssid}'" + (f" ({signal} signal)." if signal else ".")
                _record_radio_task("wifi_status", True, msg)
                return msg
            if state:
                msg = f"Wi-Fi state: {state}."
                _record_radio_task("wifi_status", True, msg)
                return msg
        except Exception as exc:
            _record_radio_task("wifi_status", False, str(exc))
            return f"Could not check Wi-Fi status: {exc}"
        ok, detail = _winsdk_radio_control("wifi", None)
        _record_radio_task("wifi_status", ok, detail)
        return detail
    if _OS == "Darwin":
        iface = _get_macos_wifi_interface()
        r = subprocess.run(["networksetup", "-getairportpower", iface], capture_output=True, text=True)
        return r.stdout.strip() or "Unknown Wi-Fi status."
    r = subprocess.run(["nmcli", "radio", "wifi"], capture_output=True, text=True)
    return f"Wi-Fi radio: {r.stdout.strip() or 'unknown'}."


def wifi_on() -> str:
    if _OS == "Windows":
        ok, detail = _winsdk_radio_control("wifi", True)
        if ok:
            _record_radio_task("wifi_on", True, detail)
            return detail
        try:
            proc = subprocess.run(
                ["netsh", "interface", "set", "interface", "name=Wi-Fi", "admin=enable"],
                capture_output=True,
                text=True,
                timeout=8,
                **_WIN_HIDE,
            )
            if proc.returncode == 0:
                msg = "Wi-Fi turned ON."
                _record_radio_task("wifi_on", True, msg)
                return msg
            err = (proc.stderr or proc.stdout or detail).strip()
            msg = f"Could not turn on Wi-Fi (may need administrator permission): {err}"
            _record_radio_task("wifi_on", False, msg)
            return msg
        except Exception as exc:
            msg = f"Could not turn on Wi-Fi: {exc}"
            _record_radio_task("wifi_on", False, msg)
            return msg
    toggle_wifi()
    return "Toggled Wi-Fi."


def wifi_off() -> str:
    if _OS == "Windows":
        ok, detail = _winsdk_radio_control("wifi", False)
        if ok:
            _record_radio_task("wifi_off", True, detail)
            return detail
        try:
            proc = subprocess.run(
                ["netsh", "interface", "set", "interface", "name=Wi-Fi", "admin=disable"],
                capture_output=True,
                text=True,
                timeout=8,
                **_WIN_HIDE,
            )
            if proc.returncode == 0:
                msg = "Wi-Fi turned OFF."
                _record_radio_task("wifi_off", True, msg)
                return msg
            err = (proc.stderr or proc.stdout or detail).strip()
            msg = f"Could not turn off Wi-Fi (may need administrator permission): {err}"
            _record_radio_task("wifi_off", False, msg)
            return msg
        except Exception as exc:
            msg = f"Could not turn off Wi-Fi: {exc}"
            _record_radio_task("wifi_off", False, msg)
            return msg
    toggle_wifi()
    return "Toggled Wi-Fi."


def bluetooth_status() -> str:
    if _OS == "Windows":
        ok, detail = _winsdk_radio_control("bluetooth", None)
        if ok:
            _record_radio_task("bluetooth_status", True, detail)
            return detail
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-PnpDevice -Class Bluetooth | Select-Object -First 3 -ExpandProperty Status",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                **_WIN_HIDE,
            )
            out = (proc.stdout or "").strip().replace("\n", ", ")
            msg = f"Bluetooth adapter status: {out}" if out else f"Bluetooth status unavailable ({detail})."
            _record_radio_task("bluetooth_status", bool(out), msg)
            return msg
        except Exception as exc:
            msg = f"Could not check Bluetooth status: {exc}"
            _record_radio_task("bluetooth_status", False, msg)
            return msg
    return "Bluetooth status check is only supported on Windows."


def bluetooth_on() -> str:
    if _OS == "Windows":
        ok, detail = _winsdk_radio_control("bluetooth", True)
        if ok:
            _record_radio_task("bluetooth_on", True, detail)
            return detail
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-PnpDevice -Class Bluetooth -FriendlyName '*Radio*' | Enable-PnpDevice -Confirm:$false",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                **_WIN_HIDE,
            )
            if proc.returncode == 0:
                msg = "Bluetooth turned ON."
                _record_radio_task("bluetooth_on", True, msg)
                return msg
            err = (proc.stderr or proc.stdout or detail).strip()
            msg = f"Could not turn on Bluetooth (Windows denied radio/admin access): {err}"
            _record_radio_task("bluetooth_on", False, msg)
            return msg
        except Exception as exc:
            msg = f"Could not turn on Bluetooth: {exc}"
            _record_radio_task("bluetooth_on", False, msg)
            return msg
    return "Bluetooth toggle is only supported on Windows."


def bluetooth_off() -> str:
    if _OS == "Windows":
        ok, detail = _winsdk_radio_control("bluetooth", False)
        if ok:
            _record_radio_task("bluetooth_off", True, detail)
            return detail
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-PnpDevice -Class Bluetooth -FriendlyName '*Radio*' | Disable-PnpDevice -Confirm:$false",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                **_WIN_HIDE,
            )
            if proc.returncode == 0:
                msg = "Bluetooth turned OFF."
                _record_radio_task("bluetooth_off", True, msg)
                return msg
            err = (proc.stderr or proc.stdout or detail).strip()
            msg = f"Could not turn off Bluetooth (Windows denied radio/admin access): {err}"
            _record_radio_task("bluetooth_off", False, msg)
            return msg
        except Exception as exc:
            msg = f"Could not turn off Bluetooth: {exc}"
            _record_radio_task("bluetooth_off", False, msg)
            return msg
    return "Bluetooth toggle is only supported on Windows."


def toggle_wifi():
    if _OS == "Darwin":
        iface = _get_macos_wifi_interface()
        result = subprocess.run(
            ["networksetup", "-getairportpower", iface],
            capture_output=True,
            text=True,
        )
        state = "off" if "On" in result.stdout else "on"
        subprocess.run(["networksetup", "-setairportpower", iface, state], capture_output=True)
    elif _OS == "Windows":
        try:
            subprocess.run(
                [
                    "powershell",
                    "-Command",
                    "$adapter = Get-NetAdapter | Where-Object {$_.PhysicalMediaType -eq 'Native 802.11'};"
                    "if ($adapter.Status -eq 'Up') { Disable-NetAdapter -Name $adapter.Name -Confirm:$false }"
                    "else { Enable-NetAdapter -Name $adapter.Name -Confirm:$false }",
                ],
                capture_output=True,
                timeout=10,
                **_WIN_HIDE,
            )
        except Exception as e:
            print(f"[Settings] toggle_wifi Windows failed: {e}")
    else:
        try:
            result = subprocess.run(["nmcli", "radio", "wifi"], capture_output=True, text=True)
            state = "off" if "enabled" in result.stdout else "on"
            subprocess.run(["nmcli", "radio", "wifi", state], capture_output=True)
        except Exception as e:
            print(f"[Settings] toggle_wifi Linux failed: {e}")


def restart_computer():
    if _OS == "Windows":
        subprocess.run(["shutdown", "/r", "/t", "10"], capture_output=True, **_WIN_HIDE)
    elif _OS == "Darwin":
        subprocess.run(["osascript", "-e", 'tell application "System Events" to restart'], capture_output=True)
    else:
        subprocess.run(["systemctl", "reboot"], capture_output=True)


def shutdown_computer():
    if _OS == "Windows":
        subprocess.run(["shutdown", "/s", "/t", "10"], capture_output=True, **_WIN_HIDE)
    elif _OS == "Darwin":
        subprocess.run(["osascript", "-e", 'tell application "System Events" to shut down'], capture_output=True)
    else:
        subprocess.run(["systemctl", "poweroff"], capture_output=True)


ACTION_MAP: dict[str, Any] = {
    "volume_up":                    volume_up,
    "volume_down":                  volume_down,
    "mute":                         lambda: mute_volume(True)["message"],
    "unmute":                       lambda: mute_volume(False)["message"],
    "toggle_mute":                  volume_mute,
    "brightness_up":                brightness_up,
    "brightness_down":              brightness_down,
    "sleep_display":                sleep_display,
    "screen_off":                   sleep_display,
    "media_play_pause":             media_play_pause,
    "pause_media":                  media_play_pause,
    "resume_media":                 media_play_pause,
    "pause_video":                  media_play_pause,
    "pause_song":                   media_play_pause,
    "play_pause":                   media_play_pause,
    "media_next":                   media_next,
    "next_track":                   media_next,
    "next_song":                    media_next,
    "media_prev":                   media_prev,
    "previous_track":               media_prev,
    "previous_song":                media_prev,
    "close":                        close_window,
    "close_notepad":                close_notepad,
    "close_app":                    close_app,
    "close_window":                 close_window,
    "full_screen":                  full_screen,
    "fullscreen":                   full_screen,
    "minimize":                     minimize_window,
    "maximize":                     maximize_window,
    "snap_left":                    snap_left,
    "snap_right":                   snap_right,
    "switch_window":                switch_window,
    "show_desktop":                 show_desktop,
    "task_manager":                 open_task_manager,
    "focus_search":                 focus_search,
    "refresh_page":                 refresh_page,
    "reload":                       refresh_page,
    "close_tab":                    close_tab,
    "new_tab":                      new_tab,
    "next_tab":                     next_tab,
    "prev_tab":                     prev_tab,
    "go_back":                      go_back,
    "go_forward":                   go_forward,
    "zoom_in":                      zoom_in,
    "zoom_out":                     zoom_out,
    "zoom_reset":                   zoom_reset,
    "find_on_page":                 find_on_page,
    "scroll_up":                    scroll_up,
    "scroll_down":                  scroll_down,
    "scroll_top":                   scroll_top,
    "scroll_bottom":                scroll_bottom,
    "page_up":                      page_up,
    "page_down":                    page_down,
    "copy":                         copy,
    "paste":                        paste,
    "cut":                          cut,
    "undo":                         undo,
    "redo":                         redo,
    "select_all":                   select_all,
    "save":                         save_file,
    "enter":                        press_enter,
    "escape":                       press_escape,
    "screenshot":                   take_screenshot,
    "lock_screen":                  lock_screen,
    "open_settings":                open_system_settings,
    "file_explorer":                open_file_explorer,
    "open_run":                     open_run,
    "dark_mode":                    dark_mode,
    "toggle_wifi":                  toggle_wifi,
    "wifi_status":                  wifi_status,
    "wifi_on":                      wifi_on,
    "wifi_off":                     wifi_off,
    "bluetooth_status":             bluetooth_status,
    "bluetooth_on":                 bluetooth_on,
    "bluetooth_off":                bluetooth_off,
    "restart":                      restart_computer,
    "shutdown":                     shutdown_computer,
}

_DANGEROUS_ACTIONS = {"restart", "shutdown"}


def _fast_intent_match(description: str) -> Optional[dict[str, Any]]:
    """
    Deterministic English & Tamil pre-parser for audio, brightness, and screenshot
    commands before falling back to LLM intent detection.
    """
    raw = (description or "").strip()
    if not raw:
        return None
    low = raw.lower()

    nums = re.findall(r"-?\d+", raw)
    num_val = int(nums[-1]) if nums else None

    is_vol = any(k in low for k in ("volume", "sound", "audio", "satham", "ஒலி", "சத்தம்"))
    is_bri = any(k in low for k in ("brightness", "bright", "dim", "velicham", "வெளிச்சம்", "ஒளி"))

    if any(k in low for k in ("unmute", "mute off", "ஒலியை இயக்கு", "சத்தம் ஆன்")):
        return {"action": "unmute", "value": None}
    if any(k in low for k in ("mute", "silence", "முடக்கு", "ஒலி நிறுத்து")):
        return {"action": "mute", "value": None}

    if is_vol:
        if any(k in low for k in ("increase", "raise", "higher", "up", "அதிகம்", "கூட்டு", "ஏற்று", "athigam", "kootu")):
            return {"action": "adjust_volume", "value": abs(num_val) if num_val is not None else 10}
        if any(k in low for k in ("decrease", "lower", "reduce", "down", "குறை", "kuraikka", "kurai")):
            return {"action": "adjust_volume", "value": -(abs(num_val) if num_val is not None else 10)}
        if num_val is not None:
            return {"action": "set_volume", "value": _clamp_pct(num_val)}
        if "status" in low or "level" in low or "எவ்வளவு" in low:
            return {"action": "system_audio_brightness_status", "value": None}

    if is_bri:
        if any(k in low for k in ("increase", "raise", "brighter", "up", "அதிகம்", "கூட்டு", "athigam", "kootu")):
            return {"action": "adjust_brightness", "value": abs(num_val) if num_val is not None else 10}
        if any(k in low for k in ("decrease", "lower", "dim", "reduce", "down", "குறை", "kurai", "kuraikka")):
            return {"action": "adjust_brightness", "value": -(abs(num_val) if num_val is not None else 10)}
        if num_val is not None:
            return {"action": "set_brightness", "value": _clamp_pct(num_val)}
        if "status" in low or "level" in low or "எவ்வளவு" in low:
            return {"action": "system_audio_brightness_status", "value": None}

    if any(k in low for k in ("screenshot", "screen shot", "ஸ்கிரீன்ஷாட்", "திரைப்படம்")):
        return {"action": "screenshot", "value": None}

    return None


def _detect_action(description: str) -> dict[str, Any]:
    fast = _fast_intent_match(description)
    if fast is not None:
        return fast

    from google import genai as _genai

    _client = _genai.Client(api_key=_get_api_key())
    available = (
        ", ".join(sorted(ACTION_MAP.keys()))
        + ", set_volume, adjust_volume, set_brightness, adjust_brightness, "
        "system_audio_brightness_status, type_text, press_key, reload_n"
    )

    prompt = f"""You are an intent detector for a computer control assistant.

The user issued a command (English or Tamil): "{description}"

Available actions: {available}

Return ONLY a valid JSON object:
{{"action": "action_name", "value": null_or_value}}

Rules:
- Pick the single best matching action from the available list.
- For set_volume or set_brightness: value is an integer 0-100.
- For adjust_volume or adjust_brightness: value is a signed integer delta (e.g. 10 or -15).
- For type_text: value is the exact text to type.
- For press_key: value is the key name (e.g. "f5", "tab", "enter").
- For reload_n: value is an integer (number of times to reload).
- Return ONLY the JSON, no explanation, no markdown."""

    try:
        resp = _client.models.generate_content(model="gemini-flash-lite-latest", contents=prompt)
        text = re.sub(r"```(?:json)?", "", resp.text).strip().rstrip("`").strip()
        return json.loads(text)
    except Exception as e:
        print(f"[Settings] Intent detection failed: {e}")
        return {"action": description.lower().replace(" ", "_"), "value": None}


def _parse_int(val: Any, default: int) -> int:
    if val is None or val == "":
        return default
    if isinstance(val, (int, float)):
        return int(round(val))
    m = re.search(r"-?\d+", str(val))
    return int(m.group(0)) if m else default


def computer_settings(
    parameters: dict | None = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    raw_action = str(params.get("action", "") or "").strip()
    description = str(params.get("description", "") or "").strip()
    value = params.get("value", None)

    if not raw_action and description:
        detected = _detect_action(description)
        raw_action = str(detected.get("action", "") or "")
        if value is None:
            value = detected.get("value")

    action = raw_action.lower().strip().replace(" ", "_").replace("-", "_")
    if not action:
        return "No action could be determined."

    print(f"[Settings] Action: {action}  Value: {value}  OS: {_OS}")
    if player:
        try:
            player.write_log(f"[Settings] {action}")
        except Exception:
            pass

    if action in _DANGEROUS_ACTIONS:
        confirmed = str(params.get("confirmed", "")).lower()
        if confirmed not in ("yes", "true", "1", "confirm"):
            return (
                f"This will {action} the computer. "
                "Please confirm by calling again with confirmed=yes."
            )

    # ── Native audio / brightness / status / screenshot (no pyautogui required) ─
    if action in ("volume_set", "set_volume"):
        return set_volume(_parse_int(value, 50))["message"]

    if action == "adjust_volume":
        return adjust_volume(_parse_int(value, 10))["message"]

    if action == "volume_up":
        return adjust_volume(abs(_parse_int(value, 10)))["message"]

    if action == "volume_down":
        return adjust_volume(-abs(_parse_int(value, 10)))["message"]

    if action in ("mute", "mute_volume"):
        return mute_volume(True)["message"]

    if action == "unmute":
        return mute_volume(False)["message"]

    if action == "toggle_mute":
        return volume_mute()

    if action in ("brightness_set", "set_brightness"):
        return set_brightness(_parse_int(value, 50))["message"]

    if action == "adjust_brightness":
        return adjust_brightness(_parse_int(value, 10))["message"]

    if action == "brightness_up":
        return adjust_brightness(abs(_parse_int(value, 10)))["message"]

    if action == "brightness_down":
        return adjust_brightness(-abs(_parse_int(value, 10)))["message"]

    if action in ("system_audio_brightness_status", "audio_brightness_status", "get_status"):
        st = get_system_audio_brightness_status()
        vol_txt = f"{st['volume_percent']}%" if st["volume_percent"] is not None else "N/A"
        mute_txt = "muted" if st["volume_muted"] else ("unmuted" if st["volume_muted"] is False else "unknown")
        bri_txt = f"{st['brightness_percent']}%" if st["brightness_percent"] is not None else "N/A"
        return f"Volume: {vol_txt} ({mute_txt}), Brightness: {bri_txt}."

    if action == "screenshot":
        return take_screenshot(player=player)

    if not _PYAUTOGUI:
        return "pyautogui is not installed. Run: pip install pyautogui"

    if action in ("type_text", "write_on_screen", "type", "write"):
        text = str(value or params.get("text", "")).strip()
        if not text:
            return "No text provided to type."
        enter_after = str(params.get("press_enter", "false")).lower() in ("true", "1", "yes")
        type_text(text, press_enter_after=enter_after)
        return f"Typed: {text[:80]}"

    if action == "press_key":
        key = str(value or params.get("key", "")).strip()
        if not key:
            return "No key specified."
        press_key(key)
        return f"Pressed: {key}"

    if action in ("reload_n", "refresh_n", "reload_page_n"):
        try:
            reload_page_n(_parse_int(value, 1))
            return f"Reloaded {value or 1} time(s)."
        except Exception as e:
            return f"Reload failed: {e}"

    if action == "scroll_up":
        scroll_up(_parse_int(value, 500))
        return "Scrolled up."

    if action == "scroll_down":
        scroll_down(_parse_int(value, 500))
        return "Scrolled down."

    func = ACTION_MAP.get(action)
    if not func:
        return f"Unknown action: '{raw_action}'."

    try:
        res = func()
        return res if isinstance(res, str) and res else f"Done: {action}."
    except Exception as e:
        print(f"[Settings] Action failed ({action}): {e}")
        return f"Action failed ({action}): {e}"
