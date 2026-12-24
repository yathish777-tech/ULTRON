#youtube_video.py
import json
import os
import re
import sys
import time
import subprocess
import shutil
from pathlib import Path
from datetime import datetime
from urllib.parse import quote_plus

from memory.task_history import record_task

try:
    import pyautogui
    _PYAUTOGUI = True
except ImportError:
    _PYAUTOGUI = False

try:
    import numpy as np
    _NUMPY = True
except ImportError:
    _NUMPY = False

try:
    import requests
    _REQUESTS_OK = True
except ImportError:
    _REQUESTS_OK = False

try:
    from youtube_transcript_api import YouTubeTranscriptApi
    _TRANSCRIPT_OK = True
except ImportError:
    _TRANSCRIPT_OK = False

from config import get_os, is_windows, is_mac, is_linux


def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = _get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_YT_VIDEO_FILTER = "EgIQAQ%3D%3D"


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


_YT_APP_CACHE: dict[str, object] | None = None
_WIN_HIDE: dict[str, object] = (
    {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    if sys.platform == "win32"
    else {}
)


def _find_pwa_browser_exe() -> str | None:
    """Locate Edge or Chrome executable for standalone `--app=<url>` YouTube playback."""
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return shutil.which("msedge") or shutil.which("chrome")


def detect_installed_youtube_app(refresh: bool = False) -> dict[str, object]:
    """
    Silently detect an installed YouTube desktop app (PWA / Start Menu shortcut)
    without pressing the Windows key or flashing the Start Menu.
    Returns {"found": bool, "kind": "lnk"|"start_app"|"none", "target": str, "name": str}.
    """
    global _YT_APP_CACHE
    if _YT_APP_CACHE is not None and not refresh:
        return dict(_YT_APP_CACHE)

    info: dict[str, object] = {"found": False, "kind": "none", "target": "", "name": ""}
    if not is_windows():
        _YT_APP_CACHE = info
        return dict(info)

    # 1. Check Start Menu\Programs (including Chrome Apps / Edge Apps subfolders)
    search_roots = []
    for env_key in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(env_key, "")
        if base:
            prog = Path(base) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            if prog.is_dir():
                search_roots.append(prog)
    for root in search_roots:
        for lnk in sorted(root.rglob("*YouTube*.lnk")):
            if lnk.is_file():
                info = {"found": True, "kind": "lnk", "target": str(lnk), "name": lnk.stem}
                _YT_APP_CACHE = info
                return dict(info)

    # 2. Hidden PowerShell Get-StartApps lookup for PWA / Microsoft Store AppID
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-StartApps | Where-Object { $_.Name -like '*YouTube*' } | Select-Object -First 1 Name,AppID | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            **_WIN_HIDE,
        )
        raw = (proc.stdout or "").strip()
        if raw:
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("AppID"):
                info = {
                    "found": True,
                    "kind": "start_app",
                    "target": str(data["AppID"]),
                    "name": str(data.get("Name") or "YouTube"),
                }
    except Exception as exc:
        print(f"[YouTube] StartApps check skipped: {exc}")

    _YT_APP_CACHE = info
    return dict(info)


def _open_url(url: str) -> None:
    try:
        if is_mac():
            subprocess.Popen(["open", url])
        elif is_linux():
            subprocess.Popen(["xdg-open", url])
        else:
            subprocess.Popen(["cmd", "/c", "start", "", url], shell=False, **_WIN_HIDE)
    except Exception as e:
        print(f"[YouTube] open_url failed: {e}")


def _get_process_name_by_pid(pid: int) -> str:
    """Return lowercase executable name for a PID without extra dependencies."""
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

        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_uint32(512)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        pass
    return ""


def _get_active_smtc_title() -> str:
    """Return normalized active SMTC media title (empty if unavailable or too short)."""
    try:
        from actions.computer_settings import get_now_playing

        info = get_now_playing()
        title = str(info.get("title") or "").strip().lower()
        return title if len(title) >= 4 else ""
    except Exception:
        return ""


def _has_browser_tab_strip(hwnd: int) -> bool:
    """
    Detect whether a Chromium/Edge window has a regular multi-tab browser strip.
    Edge/Chrome PWA (`--app=` / `--app-id=`) windows omit the tab strip.
    """
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return False
    try:
        win = auto.ControlFromHandle(hwnd)
        if win is None or not isinstance(getattr(win, "ControlTypeName", None), str):
            return False
        for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=6):
            ctype = getattr(ctrl, "ControlTypeName", "")
            cname = (getattr(ctrl, "Name", "") or "").lower()
            if ctype == "TabControl":
                return True
            if ctype == "ButtonControl" and cname in ("new tab", "search tabs"):
                return True
    except Exception:
        pass
    return False


def _find_existing_youtube_windows(smtc_title: str | None = None) -> list[dict[str, object]]:
    """
    Find ALL already-open standalone YouTube app windows (Edge/Chrome PWA `--app-id`
    or `--app=`, `msedge_proxy.exe`, `chrome_proxy.exe`, or `youtube.exe`).

    Matches windows containing 'YouTube' (even when Edge appends ' - Microsoft Edge')
    as long as they do NOT expose a regular browser tab strip, OR windows whose title
    matches the currently playing SMTC title. Regular tabbed browser windows (and
    unrelated apps like Gemini) are left untouched.
    """
    if not is_windows():
        return []
    active_title = _get_active_smtc_title() if smtc_title is None else (smtc_title or "").strip().lower()
    if len(active_title) < 4:
        active_title = ""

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

        candidates: list[dict[str, object]] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = (buf.value or "").strip()
            norm_title = title.replace("\u200b", "").lower()

            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc = _get_process_name_by_pid(int(pid.value))
            is_yt_host = (
                proc in ("msedge.exe", "chrome.exe", "msedge_proxy.exe", "chrome_proxy.exe", "youtube.exe")
                or "youtube" in proc
            )
            if not is_yt_host:
                return True

            has_yt = "youtube" in norm_title
            matches_smtc = bool(active_title and active_title in norm_title)
            if not has_yt and not matches_smtc:
                return True

            # Edge/Chrome PWA windows often include ' - Microsoft Edge' / ' - Google Chrome'
            # in their title, so distinguish them by checking for a regular browser tab strip.
            has_browser_suffix = ("microsoft edge" in norm_title or "google chrome" in norm_title)
            if has_browser_suffix and _has_browser_tab_strip(int(hwnd)):
                return True

            candidates.append({
                "hwnd": int(hwnd),
                "title": title,
                "proc": proc,
                "is_standalone": True,
                "matched_by": "smtc" if (matches_smtc and not has_yt) else "title",
            })
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        return candidates
    except Exception as exc:
        print(f"[YouTube] Window enum error: {exc}")
        return []


def _find_existing_youtube_window() -> dict[str, object] | None:
    """Backward-compatible single-window helper."""
    matches = _find_existing_youtube_windows()
    return matches[0] if matches else None


def _focus_hwnd_reliable(hwnd: int) -> None:
    if not is_windows() or not hwnd:
        return
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        fg = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(fg_tid, cur_tid, True)
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(fg_tid, cur_tid, False)
        else:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _try_navigate_youtube_in_place(hwnd: int, url: str) -> bool:
    """
    If the existing YouTube window exposes a real address bar (`EditControl`
    via UIA), navigate in-place while preserving the user's previous clipboard.
    Returns False for chromeless `--app=` PWA windows so caller can replace cleanly.
    """
    try:
        import uiautomation as auto  # type: ignore
    except Exception:
        return False

    try:
        win = auto.ControlFromHandle(hwnd)
        if win is None or not isinstance(getattr(win, "ControlTypeName", None), str):
            return False
        addr = None
        for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=6):
            if getattr(ctrl, "ControlTypeName", "") != "EditControl":
                continue
            name_low = (getattr(ctrl, "Name", "") or "").lower()
            if "address" in name_low or "search" in name_low or "url" in name_low:
                addr = ctrl
                break
        if addr is None:
            return False

        _focus_hwnd_reliable(hwnd)
        time.sleep(0.1)
        prev_clip = None
        try:
            import pyperclip

            prev_clip = pyperclip.paste()
            pyperclip.copy(url)
        except Exception:
            return False
        try:
            addr.Click(simulateMove=False)
            time.sleep(0.08)
            if _PYAUTOGUI:
                pyautogui.hotkey("ctrl", "a")
                pyautogui.hotkey("ctrl", "v")
                pyautogui.press("enter")
                return True
        finally:
            try:
                if prev_clip is not None:
                    pyperclip.copy(prev_clip)
            except Exception:
                pass
    except Exception as exc:
        print(f"[YouTube] In-place navigate skipped: {exc}")
    return False


def _close_window_cleanly(hwnd: int, wait_s: float = 1.2) -> bool:
    """Send WM_CLOSE to an existing standalone YouTube app window and wait briefly."""
    if not is_windows() or not hwnd:
        return False
    try:
        import ctypes

        WM_CLOSE = 0x0010
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        deadline = time.monotonic() + max(0.2, float(wait_s))
        while time.monotonic() < deadline:
            if not user32.IsWindow(hwnd):
                return True
            time.sleep(0.08)
        return not bool(user32.IsWindow(hwnd))
    except Exception as exc:
        print(f"[YouTube] WM_CLOSE failed: {exc}")
        return False


def _log_yt(player, msg: str) -> None:
    print(msg)
    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: {msg}")
        except Exception:
            pass


def _open_in_youtube_app(url: str, player=None) -> tuple[bool, str]:
    """
    Open the song URL silently in the installed YouTube desktop app (PWA standalone
    window) while ensuring only ONE YouTube app window stays open:
    1. Detect ALL matching standalone YouTube app windows (including Edge PWA
       windows whose title appends 'Microsoft Edge' or matches the active SMTC title).
    2. Try navigating the first match in-place via UIA address bar; otherwise send
       WM_CLOSE to ALL matched YouTube windows and wait for them to close before
       launching the new `--app=<url>` window.
    3. Never press the Windows key or flash the Start Menu.
    4. Fall back to default browser only if no installed YouTube app is found.
    """
    if not is_windows():
        _open_url(url)
        return True, "default browser"

    replaced_existing = False
    existing_list = _find_existing_youtube_windows()
    if existing_list:
        for w in existing_list:
            _log_yt(player, f"[YOUTUBE] Found existing window hwnd={w['hwnd']} title='{w['title']}'")
        primary = existing_list[0]
        primary_hwnd = int(primary["hwnd"])
        if _try_navigate_youtube_in_place(primary_hwnd, url):
            # Close any extra duplicate YouTube windows if more than one was open
            for extra in existing_list[1:]:
                _close_window_cleanly(int(extra["hwnd"]))
            return True, "existing YouTube app window (in-place)"
        for w in existing_list:
            hwnd = int(w["hwnd"])
            _close_window_cleanly(hwnd)
            _log_yt(player, f"[YOUTUBE] Closed previous YouTube window hwnd={hwnd} title='{w['title']}'")
        replaced_existing = True
    else:
        _log_yt(player, "[YOUTUBE] No existing YouTube window found")

    yt_app = detect_installed_youtube_app()
    if yt_app.get("found"):
        browser_exe = _find_pwa_browser_exe()
        if browser_exe:
            try:
                subprocess.Popen(
                    [browser_exe, f"--app={url}"],
                    shell=False,
                    **_WIN_HIDE,
                )
                label = f"YouTube app window ({yt_app.get('name') or 'YouTube'})"
                if replaced_existing:
                    label += " [replaced previous]"
                return True, label
            except Exception as exc:
                print(f"[YouTube] PWA --app launch failed ({exc}); trying fallback.")
        target = str(yt_app.get("target") or "")
        kind = str(yt_app.get("kind") or "")
        try:
            if kind == "lnk" and target:
                os.startfile(target)
                return True, f"YouTube shortcut ({yt_app.get('name')})"
            if kind == "start_app" and target:
                subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{target}"], **_WIN_HIDE)
                return True, f"YouTube StartApp ({yt_app.get('name')})"
        except Exception as exc:
            print(f"[YouTube] Installed app fallback failed ({exc}).")

    _open_url(url)
    return False, "default browser (YouTube app not found)"

def _scrape_first_video_url(query: str) -> str | None:

    if not _REQUESTS_OK:
        return None

    search_url = (
        f"https://www.youtube.com/results"
        f"?search_query={quote_plus(query)}"
        f"&sp={_YT_VIDEO_FILTER}"
    )

    try:
        r    = requests.get(search_url, headers=HEADERS, timeout=10)
        html = r.text

        video_ids = re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', html)

        seen = set()
        for vid in video_ids:
            if vid in seen:
                continue
            seen.add(vid)

            if f'/shorts/{vid}' in html:
                continue
            return f"https://www.youtube.com/watch?v={vid}"

    except Exception as e:
        print(f"[YouTube] âš ï¸ scrape_first_video_url failed: {e}")

    return None

def _extract_video_id(url: str) -> str | None:
    match = re.search(
        r"(?:v=|\/v\/|youtu\.be\/|\/embed\/|\/shorts\/)([A-Za-z0-9_-]{11})", url
    )
    return match.group(1) if match else None


def _is_valid_youtube_url(url: str) -> bool:
    return bool(re.search(r"(youtube\.com|youtu\.be)", url or ""))


def _ask_for_url(prompt_text: str = "YouTube video URL:") -> str | None:
    try:
        import tkinter as tk
        from tkinter import simpledialog

        root = tk._default_root
        if root is None:
            root = tk.Tk()
            root.withdraw()

        url = simpledialog.askstring("VISION", prompt_text, parent=root)
        return url.strip() if url else None
    except Exception as e:
        print(f"[YouTube] âš ï¸ URL dialog failed: {e}")
        return None


def _get_transcript(video_id: str) -> str | None:
    if not _TRANSCRIPT_OK:
        return None
    try:
        transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
        transcript      = None

        lang_priority = ["en", "tr", "de", "fr", "es", "it", "pt", "ru", "ja", "ko", "ar", "zh"]

        try:
            transcript = transcript_list.find_manually_created_transcript(lang_priority)
        except Exception:
            pass

        if transcript is None:
            try:
                transcript = transcript_list.find_generated_transcript(lang_priority)
            except Exception:
                for t in transcript_list:
                    transcript = t
                    break

        if transcript is None:
            return None

        fetched = transcript.fetch()
        return " ".join(entry["text"] for entry in fetched)

    except Exception as e:
        print(f"[YouTube] âš ï¸ Transcript fetch failed: {e}")
        return None


def _summarize_with_gemini(transcript: str, video_url: str) -> str:
    from google import genai as _genai
    from google.genai import types

    _client = _genai.Client(api_key=_get_api_key())
    max_chars = 80000
    truncated = transcript[:max_chars] + ("..." if len(transcript) > max_chars else "")
    response  = _client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=f"Please summarize this YouTube video transcript:\n\n{truncated}",
        config=types.GenerateContentConfig(
            system_instruction=(
                "You are VISION, an AI assistant. "
                "Summarize YouTube video transcripts clearly and concisely. "
                "Structure: 1-sentence overview, then 3-5 key points. "
                "Be direct. Address the user as 'sir'. "
                "Match the language of the transcript."
            )
        )
    )
    return response.text.strip()


def _save_summary(content: str, video_url: str) -> str:
    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"youtube_summary_{ts}.txt"
    desktop  = Path.home() / "Desktop"
    desktop.mkdir(parents=True, exist_ok=True)
    filepath = desktop / filename

    header = (
        f"VISION â€” YouTube Summary\n"
        f"{'â”€' * 50}\n"
        f"URL    : {video_url}\n"
        f"Date   : {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"{'â”€' * 50}\n\n"
    )
    filepath.write_text(header + content, encoding="utf-8")

    try:
        if is_windows():
            subprocess.Popen(["notepad.exe", str(filepath)])
        elif is_mac():
            subprocess.Popen(["open", "-t", str(filepath)])
        else:
            subprocess.Popen(["xdg-open", str(filepath)])
    except Exception as e:
        print(f"[YouTube] âš ï¸ Could not open text editor: {e}")

    return str(filepath)


def _scrape_video_info(video_id: str) -> dict:
    if not _REQUESTS_OK:
        return {}
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        r    = requests.get(url, headers=HEADERS, timeout=12)
        html = r.text
        info = {}

        for key, pattern in [
            ("title",    r'"title":\{"runs":\[\{"text":"([^"]+)"'),
            ("channel",  r'"ownerChannelName":"([^"]+)"'),
            ("views",    r'"viewCount":"(\d+)"'),
            ("duration", r'"lengthSeconds":"(\d+)"'),
            ("likes",    r'"label":"([0-9,]+ likes)"'),
        ]:
            match = re.search(pattern, html)
            if match:
                raw = match.group(1)
                if key == "views":
                    info[key] = f"{int(raw):,}"
                elif key == "duration":
                    secs = int(raw)
                    info[key] = f"{secs // 60}:{secs % 60:02d}"
                else:
                    info[key] = raw

        return info
    except Exception as e:
        print(f"[YouTube] âš ï¸ Info scrape failed: {e}")
        return {}


def _scrape_trending(region: str = "TR", max_results: int = 8) -> list[dict]:
    if not _REQUESTS_OK:
        return []
    url = f"https://www.youtube.com/feed/trending?gl={region.upper()}"
    try:
        r    = requests.get(url, headers=HEADERS, timeout=12)
        html = r.text

        titles   = re.findall(r'"title":\{"runs":\[\{"text":"([^"]+)"\}\]', html)
        channels = re.findall(r'"ownerText":\{"runs":\[\{"text":"([^"]+)"', html)

        results, seen = [], set()
        for i, title in enumerate(titles):
            if title in seen or len(title) < 5:
                continue
            seen.add(title)
            channel = channels[i] if i < len(channels) else "Unknown"
            results.append({"rank": len(results) + 1, "title": title, "channel": channel})
            if len(results) >= max_results:
                break

        return results
    except Exception as e:
        print(f"[YouTube] âš ï¸ Trending scrape failed: {e}")
        return []

def _handle_play(parameters: dict, player) -> str:
    query = parameters.get("query", "").strip()
    if not query:
        return "Please tell me what you'd like to watch, sir."

    if player:
        player.write_log(f"[YouTube] Searching: {query}")

    print(f"[YouTube] ðŸ” Scraping first non-Shorts video for: {query}")

    video_url = _scrape_first_video_url(query)

    if video_url:
        print(f"[YouTube] Opening: {video_url}")
        used_app, via = _open_in_youtube_app(video_url, player=player)
        record_task("youtube_play", "Complete", detail=f"{query[:50]} via {via}")
        if player:
            player.write_log(f"[YouTube] Playing '{query}' via {via}")
        return f"Playing '{query}' in {via}."

    print("[YouTube] Scrape failed, opening filtered search page")
    fallback_url = (
        f"https://www.youtube.com/results"
        f"?search_query={quote_plus(query)}"
        f"&sp={_YT_VIDEO_FILTER}"
    )
    _used_app, via = _open_in_youtube_app(fallback_url, player=player)
    record_task("youtube_play", "Not Complete", detail=f"search fallback: {query[:50]}")
    return f"Opened YouTube search for: {query} via {via} (manual selection required)"


def _handle_summarize(parameters: dict, player, speak) -> str:
    if not _TRANSCRIPT_OK:
        return "youtube-transcript-api is not installed. Run: pip install youtube-transcript-api"

    url = _ask_for_url("Please paste the YouTube video URL:")
    if not url:
        return "No URL provided, sir. Summary cancelled."
    if not _is_valid_youtube_url(url):
        return "That doesn't appear to be a valid YouTube URL, sir."

    video_id = _extract_video_id(url)
    if not video_id:
        return "Could not extract video ID from that URL, sir."

    if player:
        player.write_log(f"[YouTube] Summarizing: {url}")
    if speak:
        speak("Fetching the transcript now, sir. One moment.")

    transcript = _get_transcript(video_id)
    if not transcript:
        return "I couldn't retrieve a transcript for that video, sir."

    if speak:
        speak("Transcript retrieved. Generating summary now.")

    try:
        summary = _summarize_with_gemini(transcript, url)
    except Exception as e:
        return f"Summary generation failed, sir: {e}"

    if speak:
        speak(summary)

    if parameters.get("save", False):
        saved_path = _save_summary(summary, url)
        return f"Summary complete and saved to Desktop: {saved_path}"

    return summary


def _handle_get_info(parameters: dict, player, speak) -> str:
    url = parameters.get("url", "").strip()
    if not url:
        url = _ask_for_url("Please paste the YouTube video URL:")
    if not url or not _is_valid_youtube_url(url):
        return "Please provide a valid YouTube URL, sir."

    video_id = _extract_video_id(url)
    if not video_id:
        return "Could not extract video ID, sir."

    if player:
        player.write_log(f"[YouTube] Getting info: {url}")

    info = _scrape_video_info(video_id)
    if not info:
        return "Could not retrieve video information, sir."

    lines = [
        f"{key.capitalize()}: {info[key]}"
        for key in ("title", "channel", "views", "duration", "likes")
        if key in info
    ]
    result = "\n".join(lines)

    if speak:
        speak(f"Here's the video info, sir. {result.replace(chr(10), '. ')}")

    return result


def _handle_trending(parameters: dict, player, speak) -> str:
    region = parameters.get("region", "TR").upper()

    if player:
        player.write_log(f"[YouTube] Trending: {region}")

    trending = _scrape_trending(region=region, max_results=8)
    if not trending:
        return f"Could not fetch trending videos for region {region}, sir."

    lines  = [f"Top trending videos in {region}:"]
    lines += [f"{v['rank']}. {v['title']} â€” {v['channel']}" for v in trending]
    result = "\n".join(lines)

    if speak:
        top3   = trending[:3]
        spoken = "Here are the top trending videos, sir. " + ". ".join(
            f"Number {v['rank']}: {v['title']} by {v['channel']}" for v in top3
        )
        speak(spoken)

    return result

_ACTION_MAP = {
    "play":      _handle_play,
    "summarize": _handle_summarize,
    "get_info":  _handle_get_info,
    "trending":  _handle_trending,
}


def youtube_video(
    parameters:     dict,
    response=None,
    player=None,
    session_memory=None,
    speak=None,
) -> str:
    params = parameters or {}
    action = params.get("action", "play").lower().strip()

    if player:
        player.write_log(f"[YouTube] Action: {action}")
    print(f"[YouTube] â–¶ï¸  Action: {action}  Params: {params}")

    handler = _ACTION_MAP.get(action)
    if handler is None:
        return (
            f"Unknown YouTube action: '{action}'. "
            "Available: play, summarize, get_info, trending."
        )

    try:
        if action == "play":
            return handler(params, player) or "Done."
        return handler(params, player, speak) or "Done."
    except Exception as e:
        print(f"[YouTube] âŒ Error in {action}: {e}")
        return f"YouTube {action} failed, sir: {e}"