import ctypes
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import time
from typing import Any, Optional

from memory.task_history import record_task

try:
    import psutil

    _PSUTIL = True
except ImportError:
    _PSUTIL = False

_SYSTEM = platform.system()

_APP_ALIASES: dict[str, dict[str, str]] = {
    "chrome":             {"Windows": "chrome",            "Darwin": "Google Chrome",        "Linux": "google-chrome"},
    "google chrome":      {"Windows": "chrome",            "Darwin": "Google Chrome",        "Linux": "google-chrome"},
    "firefox":            {"Windows": "firefox",           "Darwin": "Firefox",              "Linux": "firefox"},
    "edge":               {"Windows": "msedge",            "Darwin": "Microsoft Edge",       "Linux": "microsoft-edge"},
    "brave":              {"Windows": "brave",             "Darwin": "Brave Browser",        "Linux": "brave-browser"},
    "safari":             {"Windows": "msedge",            "Darwin": "Safari",               "Linux": "firefox"},
    "opera":              {"Windows": "opera",             "Darwin": "Opera",                "Linux": "opera"},
    "whatsapp":           {"Windows": "WhatsApp",          "Darwin": "WhatsApp",             "Linux": "whatsapp"},
    "telegram":           {"Windows": "Telegram",          "Darwin": "Telegram",             "Linux": "telegram"},
    "discord":            {"Windows": "Discord",           "Darwin": "Discord",              "Linux": "discord"},
    "slack":              {"Windows": "Slack",             "Darwin": "Slack",                "Linux": "slack"},
    "zoom":               {"Windows": "Zoom",              "Darwin": "zoom.us",              "Linux": "zoom"},
    "teams":              {"Windows": "msteams",           "Darwin": "Microsoft Teams",      "Linux": "teams"},
    "skype":              {"Windows": "skype",             "Darwin": "Skype",                "Linux": "skype"},
    "signal":             {"Windows": "signal",            "Darwin": "Signal",               "Linux": "signal"},
    "spotify":            {"Windows": "Spotify",           "Darwin": "Spotify",              "Linux": "spotify"},
    "vlc":                {"Windows": "vlc",               "Darwin": "VLC",                  "Linux": "vlc"},
    "netflix":            {"Windows": "Netflix",           "Darwin": "Netflix",              "Linux": "firefox"},
    "vscode":             {"Windows": "code",              "Darwin": "Visual Studio Code",   "Linux": "code"},
    "vs code":            {"Windows": "code",              "Darwin": "Visual Studio Code",   "Linux": "code"},
    "visual studio code": {"Windows": "code",              "Darwin": "Visual Studio Code",   "Linux": "code"},
    "code":               {"Windows": "code",              "Darwin": "Visual Studio Code",   "Linux": "code"},
    "terminal":           {"Windows": "wt",                "Darwin": "Terminal",             "Linux": "x-terminal-emulator"},
    "cmd":                {"Windows": "cmd.exe",           "Darwin": "Terminal",             "Linux": "bash"},
    "powershell":         {"Windows": "powershell.exe",    "Darwin": "Terminal",             "Linux": "bash"},
    "postman":            {"Windows": "Postman",           "Darwin": "Postman",              "Linux": "postman"},
    "git":                {"Windows": "git-bash",          "Darwin": "Terminal",             "Linux": "bash"},
    "figma":              {"Windows": "Figma",             "Darwin": "Figma",                "Linux": "figma"},
    "blender":            {"Windows": "blender",           "Darwin": "Blender",              "Linux": "blender"},
    "word":               {"Windows": "winword",           "Darwin": "Microsoft Word",       "Linux": "libreoffice --writer"},
    "excel":              {"Windows": "excel",             "Darwin": "Microsoft Excel",      "Linux": "libreoffice --calc"},
    "powerpoint":         {"Windows": "powerpnt",          "Darwin": "Microsoft PowerPoint", "Linux": "libreoffice --impress"},
    "libreoffice":        {"Windows": "soffice",           "Darwin": "LibreOffice",          "Linux": "libreoffice"},
    "notepad":            {"Windows": "notepad.exe",       "Darwin": "TextEdit",             "Linux": "gedit"},
    "textedit":           {"Windows": "notepad.exe",       "Darwin": "TextEdit",             "Linux": "gedit"},
    "explorer":           {"Windows": "explorer.exe",      "Darwin": "Finder",               "Linux": "nautilus"},
    "file explorer":      {"Windows": "explorer.exe",      "Darwin": "Finder",               "Linux": "nautilus"},
    "finder":             {"Windows": "explorer.exe",      "Darwin": "Finder",               "Linux": "nautilus"},
    "task manager":       {"Windows": "taskmgr.exe",       "Darwin": "Activity Monitor",     "Linux": "gnome-system-monitor"},
    "settings":           {"Windows": "ms-settings:",      "Darwin": "System Preferences",   "Linux": "gnome-control-center"},
    "calculator":         {"Windows": "calc.exe",          "Darwin": "Calculator",           "Linux": "gnome-calculator"},
    "paint":              {"Windows": "mspaint.exe",       "Darwin": "Preview",              "Linux": "gimp"},
    "instagram":          {"Windows": "Instagram",         "Darwin": "Instagram",            "Linux": "firefox"},
    "gemini":             {"Windows": "Gemini",            "Darwin": "Gemini",               "Linux": "firefox"},
    "tiktok":             {"Windows": "TikTok",            "Darwin": "TikTok",               "Linux": "firefox"},
    "notion":             {"Windows": "Notion",            "Darwin": "Notion",               "Linux": "notion"},
    "obsidian":           {"Windows": "Obsidian",          "Darwin": "Obsidian",             "Linux": "obsidian"},
    "capcut":             {"Windows": "CapCut",            "Darwin": "CapCut",               "Linux": "capcut"},
    "steam":              {"Windows": "steam",             "Darwin": "Steam",                "Linux": "steam"},
    "epic":               {"Windows": "EpicGamesLauncher", "Darwin": "Epic Games Launcher",  "Linux": "legendary"},
    "epic games":         {"Windows": "EpicGamesLauncher", "Darwin": "Epic Games Launcher",  "Linux": "legendary"},
}

# Safe (title_substrings, process_names) patterns for focus-first matching on Windows.
_FOCUS_PATTERNS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "vscode":             (("visual studio code",), ("code.exe",)),
    "vs code":            (("visual studio code",), ("code.exe",)),
    "visual studio code": (("visual studio code",), ("code.exe",)),
    "code":               (("visual studio code",), ("code.exe",)),
    "notepad":            (("notepad",), ("notepad.exe",)),
    "gemini":             (("gemini", "google gemini"), ()),
    "instagram":          (("instagram",), ("instagram.exe",)),
    "chrome":             (("google chrome",), ("chrome.exe",)),
    "google chrome":      (("google chrome",), ("chrome.exe",)),
    "edge":               (("microsoft edge",), ("msedge.exe",)),
    "firefox":            (("mozilla firefox",), ("firefox.exe",)),
    "whatsapp":           (("whatsapp",), ("whatsapp.exe", "whatsapp.root.exe")),
    "telegram":           (("telegram",), ("telegram.exe",)),
    "discord":            (("discord",), ("discord.exe",)),
    "spotify":            (("spotify",), ("spotify.exe",)),
    "terminal":           (("windows terminal",), ("windowsterminal.exe",)),
    "cmd":                (("command prompt",), ("cmd.exe",)),
    "powershell":         (("powershell",), ("powershell.exe", "pwsh.exe")),
    "explorer":           (("file explorer",), ()),
    "file explorer":      (("file explorer",), ()),
}

_IGNORED_SHELL_TITLES = {
    "program manager",
    "windows input experience",
    "microsoft text input application",
    "default ime",
    "msctfime ui",
}

_NEW_WINDOW_RE = re.compile(
    r"\b(?:new\s+window|new\s+instance|relaunch|open\s+another)\b|புதிய\s*விண்டோ|புதிய\s*சாளரம்",
    re.IGNORECASE,
)


def _normalize(raw: str) -> str:
    key = raw.lower().strip()
    if key in _APP_ALIASES:
        return _APP_ALIASES[key].get(_SYSTEM, raw)
    for alias_key, os_map in _APP_ALIASES.items():
        if alias_key in key or key in alias_key:
            return os_map.get(_SYSTEM, raw)
    return raw


def _resolve_focus_targets(app_name: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return `(title_substrings, process_names)` for `app_name`."""
    key = (app_name or "").strip().lower()
    if key in _FOCUS_PATTERNS:
        return _FOCUS_PATTERNS[key]
    norm = _normalize(app_name).strip().lower()
    if norm in _FOCUS_PATTERNS:
        return _FOCUS_PATTERNS[norm]
    titles = tuple({t for t in (key, norm) if len(t) >= 3})
    procs = (f"{norm}.exe",) if norm and "." not in norm and ":" not in norm else ((norm,) if norm.endswith(".exe") else ())
    return titles, procs


def _wants_new_window(app_name: str, parameters: Optional[dict[str, Any]]) -> tuple[bool, str]:
    params = parameters or {}
    force_flag = str(params.get("force_new", params.get("new_window", False))).strip().lower() in (
        "true",
        "1",
        "yes",
    )
    extra = " ".join(str(params.get(k, "") or "") for k in ("intent", "description"))
    has_phrase = bool(_NEW_WINDOW_RE.search(app_name) or _NEW_WINDOW_RE.search(extra))
    cleaned = _NEW_WINDOW_RE.sub("", app_name).strip(" ,.-")
    return (force_flag or has_phrase), (cleaned or app_name.strip())


def find_existing_app_hwnd(app_name: str) -> Optional[int]:
    """
    Find a visible existing Windows window matching `app_name` (by alias title or
    process name) and return its HWND, or None if not found.
    """
    if _SYSTEM != "Windows":
        return None

    title_needles, proc_needles = _resolve_focus_targets(app_name)
    if not title_needles and not proc_needles:
        return None

    try:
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

        matched_hwnd: Optional[int] = None
        matched_info = ""
        candidates: list[str] = []
        pid_cache: dict[int, str] = {}
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _proc_name(pid: int) -> str:
            if pid in pid_cache:
                return pid_cache[pid]
            name = ""
            if _PSUTIL and pid > 0:
                try:
                    name = psutil.Process(pid).name().lower()
                except Exception:
                    name = ""
            pid_cache[pid] = name
            return name

        def _cb(hwnd, _lparam):
            nonlocal matched_hwnd, matched_info
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            title_lc = title.lower()
            if not title_lc or title_lc in _IGNORED_SHELL_TITLES:
                return True

            pid_val = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
            pname = _proc_name(int(pid_val.value))
            if len(candidates) < 20:
                candidates.append(f"{title[:40]} ({pname or '?'})")

            title_hit = any(n in title_lc for n in title_needles)
            proc_hit = bool(pname and pname in proc_needles)
            if title_hit or proc_hit:
                matched_hwnd = int(hwnd)
                matched_info = f"title='{title[:50]}' proc='{pname or '?'}'"
                return False
            return True

        user32.EnumWindows(enum_proc(_cb), 0)
        if matched_hwnd:
            print(f"[open_app] Matched '{app_name}' -> hwnd={matched_hwnd} {matched_info}")
            return matched_hwnd
        print(f"[open_app] No window matched '{app_name}' (candidates={candidates[:10]})")
    except Exception as exc:
        print(f"[open_app] find_existing_app_hwnd failed: {exc}")
    return None


def focus_existing_app_window(app_name: str) -> bool:
    """
    Find a visible existing Windows window matching `app_name` and reliably force
    it to the foreground using AttachThreadInput + BringWindowToTop + SetForegroundWindow.
    Returns True if a matching window was found and brought forward.
    """
    if _SYSTEM != "Windows":
        return False

    hwnd = find_existing_app_hwnd(app_name)
    if not hwnd:
        return False

    try:
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.AttachThreadInput.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)

        cur_tid = kernel32.GetCurrentThreadId()
        fg_hwnd = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)

        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

        is_fg = bool(user32.GetForegroundWindow() == hwnd)
        if not is_fg:
            print(f"[open_app] Warning: SetForegroundWindow did not verify fg for hwnd={hwnd}")
        return True
    except Exception as exc:
        print(f"[open_app] focus_existing_app_window failed: {exc}")
    return False


_WIN_HIDE: dict[str, Any] = (
    {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    if _SYSTEM == "Windows"
    else {}
)
_LNK_CACHE: list[tuple[str, Path]] | None = None
_START_APPS_CACHE: list[tuple[str, str]] | None = None


def _toast(player: Any, text: str) -> None:
    if player is not None and hasattr(player, "show_island_toast"):
        try:
            player.show_island_toast(text[:56])
        except Exception:
            pass


def _lookup_registry_app_path(app_name: str) -> Optional[str]:
    """Check Windows Registry App Paths (HKCU / HKLM) silently."""
    if _SYSTEM != "Windows":
        return None
    try:
        import winreg

        base = app_name.strip()
        names = [base] if base.lower().endswith(".exe") else [f"{base}.exe", base]
        sub_prefix = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for nm in names:
                try:
                    with winreg.OpenKey(hive, f"{sub_prefix}\\{nm}") as key:
                        val, _ = winreg.QueryValueEx(key, "")
                        cleaned = str(val or "").strip().strip('"')
                        if cleaned and Path(cleaned).is_file():
                            return cleaned
                except OSError:
                    continue
    except Exception:
        pass
    return None


def _get_start_menu_lnks(refresh: bool = False) -> list[tuple[str, Path]]:
    """Scan Start Menu .lnk shortcuts silently on disk (never opens Start Menu UI)."""
    global _LNK_CACHE
    if _LNK_CACHE is not None and not refresh:
        return _LNK_CACHE
    entries: list[tuple[str, Path]] = []
    if _SYSTEM == "Windows":
        for env_key in ("APPDATA", "PROGRAMDATA"):
            base = os.environ.get(env_key, "")
            if not base:
                continue
            root = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            if not root.is_dir():
                continue
            try:
                for lnk in root.rglob("*.lnk"):
                    if lnk.is_file():
                        entries.append((lnk.stem.lower(), lnk))
            except OSError:
                continue
    _LNK_CACHE = entries
    return entries


def _get_start_apps(refresh: bool = False) -> list[tuple[str, str]]:
    """Cached hidden PowerShell Get-StartApps list (CREATE_NO_WINDOW)."""
    global _START_APPS_CACHE
    if _START_APPS_CACHE is not None and not refresh:
        return _START_APPS_CACHE
    entries: list[tuple[str, str]] = []
    if _SYSTEM == "Windows":
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                **_WIN_HIDE,
            )
            raw = (proc.stdout or "").strip()
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    data = [data]
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict) and item.get("Name") and item.get("AppID"):
                            entries.append((str(item["Name"]).strip(), str(item["AppID"]).strip()))
        except Exception as exc:
            print(f"[open_app] Get-StartApps skipped: {exc}")
    _START_APPS_CACHE = entries
    return entries


def resolve_windows_app_silent(app_name: str) -> dict[str, Any]:
    """
    Silently resolve a Windows app target without pressing the Win key or
    flashing the Start Menu UI.
    """
    raw = (app_name or "").strip().strip('"').strip("'")
    if not raw:
        return {"found": False, "kind": "none", "target": ""}
    low = raw.lower()

    p = Path(raw)
    if p.is_file():
        return {"found": True, "kind": "path", "target": str(p)}

    if ":" in raw and not re.match(r"^[A-Za-z]:[\\/]", raw):
        return {"found": True, "kind": "uri", "target": raw}

    found_exe = shutil.which(raw) or shutil.which(raw.split(".")[0])
    if found_exe:
        return {"found": True, "kind": "which", "target": found_exe}

    reg_exe = _lookup_registry_app_path(raw)
    if reg_exe:
        return {"found": True, "kind": "registry", "target": reg_exe}

    lnks = _get_start_menu_lnks()
    for stem, lnk_path in lnks:
        if stem == low:
            return {"found": True, "kind": "lnk", "target": str(lnk_path)}
    for stem, lnk_path in lnks:
        if low in stem:
            return {"found": True, "kind": "lnk", "target": str(lnk_path)}

    start_apps = _get_start_apps()
    for name, app_id in start_apps:
        if name.lower() == low:
            return {"found": True, "kind": "start_app", "target": app_id}
    for name, app_id in start_apps:
        if low in name.lower():
            return {"found": True, "kind": "start_app", "target": app_id}

    return {"found": False, "kind": "none", "target": ""}


def _launch_windows(app_name: str) -> bool:
    """Launch a Windows app 100% silently (zero Start Menu / Win key flash)."""
    resolved = resolve_windows_app_silent(app_name)
    if not resolved.get("found"):
        alt = _normalize(app_name)
        if alt.lower() != app_name.lower():
            resolved = resolve_windows_app_silent(alt)
    if not resolved.get("found"):
        print(f"[open_app] Silent resolver found no target for '{app_name}'")
        return False

    kind = str(resolved["kind"])
    target = str(resolved["target"])
    try:
        if kind in ("path", "which", "registry"):
            subprocess.Popen(
                [target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_WIN_HIDE,
            )
            time.sleep(0.8)
            return True
        if kind in ("uri", "lnk"):
            os.startfile(target)
            time.sleep(0.8)
            return True
        if kind == "start_app":
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{target}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_WIN_HIDE,
            )
            time.sleep(1.0)
            return True
    except Exception as exc:
        print(f"[open_app] Silent launch failed ({kind}: {target}): {exc}")
    return False


def _launch_macos(app_name: str) -> bool:
    try:
        result = subprocess.run(["open", "-a", app_name], capture_output=True, timeout=8)
        if result.returncode == 0:
            time.sleep(1.0)
            return True
    except Exception:
        pass

    try:
        result = subprocess.run(["open", "-a", f"{app_name}.app"], capture_output=True, timeout=8)
        if result.returncode == 0:
            time.sleep(1.0)
            return True
    except Exception:
        pass

    binary = shutil.which(app_name) or shutil.which(app_name.lower())
    if binary:
        try:
            subprocess.Popen([binary], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.0)
            return True
        except Exception:
            pass

    try:
        import pyautogui

        pyautogui.hotkey("command", "space")
        time.sleep(0.6)
        pyautogui.write(app_name, interval=0.05)
        time.sleep(0.8)
        pyautogui.press("enter")
        time.sleep(1.5)
        return True
    except Exception as e:
        print(f"[open_app] Spotlight failed: {e}")

    return False


_LINUX_TERMINAL_FALLBACKS = [
    "x-terminal-emulator",
    "gnome-terminal",
    "konsole",
    "xfce4-terminal",
    "xterm",
    "lxterminal",
    "mate-terminal",
    "tilix",
    "alacritty",
    "kitty",
]


def _launch_linux(app_name: str) -> bool:
    if app_name in ("x-terminal-emulator", "gnome-terminal", "terminal"):
        for term in _LINUX_TERMINAL_FALLBACKS:
            if shutil.which(term):
                try:
                    subprocess.Popen([term], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    time.sleep(1.0)
                    return True
                except Exception:
                    continue

    binary = (
        shutil.which(app_name)
        or shutil.which(app_name.lower())
        or shutil.which(app_name.lower().replace(" ", "-"))
        or shutil.which(app_name.lower().replace(" ", "_"))
    )
    if binary:
        try:
            subprocess.Popen([binary], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.0)
            return True
        except Exception:
            pass

    try:
        subprocess.run(["xdg-open", app_name], capture_output=True, timeout=5)
        return True
    except Exception:
        pass

    for desktop_name in [
        app_name.lower(),
        app_name.lower().replace(" ", "-"),
        app_name.lower().replace(" ", ""),
    ]:
        try:
            result = subprocess.run(["gtk-launch", desktop_name], capture_output=True, timeout=5)
            if result.returncode == 0:
                return True
        except Exception:
            pass

    return False


_OS_LAUNCHERS = {
    "Windows": _launch_windows,
    "Darwin":  _launch_macos,
    "Linux":   _launch_linux,
}


def open_app(
    parameters=None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    raw_name = (parameters or {}).get("app_name", "").strip()
    if not raw_name:
        return "No application name provided."

    force_new, app_name = _wants_new_window(raw_name, parameters)

    # Focus-first: bring existing running window to front unless new window requested.
    if not force_new and focus_existing_app_window(app_name):
        msg = f"Focused existing {app_name} window."
        print(f"[open_app] {msg}")
        if player:
            try:
                player.write_log(f"SYS: [open_app] {msg}")
            except Exception:
                pass
        _toast(player, f"Focused {app_name}")
        record_task("open_app", "Complete", detail=msg)
        return msg

    launcher = _OS_LAUNCHERS.get(_SYSTEM)
    if launcher is None:
        return f"Unsupported operating system: {_SYSTEM}"

    normalized = _normalize(app_name)
    print(f"[open_app] Launching silently: '{app_name}' -> '{normalized}' ({_SYSTEM})")

    if player:
        try:
            player.write_log(f"SYS: [open_app] Launching {app_name}...")
        except Exception:
            pass

    try:
        if launcher(normalized) or (normalized.lower() != app_name.lower() and launcher(app_name)):
            msg = f"Opened {app_name}."
            _toast(player, msg)
            record_task("open_app", "Complete", detail=msg)
            return msg
        msg = (
            f"Could not open {app_name} — no matching executable, shortcut, or Start App was found."
        )
        _toast(player, f"Could not open {app_name}")
        record_task("open_app", "Not Complete", detail=f"not found: {app_name}")
        return msg
    except Exception as e:
        print(f"[open_app] Error: {e}")
        _toast(player, f"Failed: {app_name}")
        record_task("open_app", "Not Complete", detail=str(e)[:100])
        return f"Failed to open {app_name}: {e}"
