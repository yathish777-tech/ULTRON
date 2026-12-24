"""
Graceful sign-off routine for VISION.

Sequence when triggered (``dry_run=False``):
1. Record task history and show a Dynamic Island toast while HUD/network are live.
2. Wait ``delay_before_network_off_s`` seconds so spoken feedback/toast can surface.
3. Close all non-host user windows gracefully using ``WM_CLOSE`` (never force-kill).
4. Turn off Bluetooth (reusing ``actions.computer_settings.bluetooth_off``).
5. Turn off Wi-Fi (reusing ``actions.computer_settings.wifi_off``).
6. Open the native Windows "Shut Down Windows" dialog via Shell COM so the user
   manually presses Enter or clicks OK.
7. Close any deferred host terminal / editor window gracefully, then invoke
   ``quit_callback`` to exit VISION cleanly on the Qt main thread.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
import time
from typing import Any, Callable, Optional

from memory.config_manager import get_assistant_name, get_owner_name

WM_CLOSE = 0x0010
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14

EXCLUDED_SHELL_CLASSES: frozenset[str] = frozenset(
    {
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "Progman",
        "WorkerW",
        "Windows.UI.Core.CoreWindow",
        "DV2ControlHost",
        "TopLevelWindowForOverflowXamlIsland",
        "ForegroundStaging",
        "NotifyIconOverflowWindow",
    }
)

_IS_WINDOWS = sys.platform == "win32"


def _get_ancestor_pids() -> set[int]:
    """Return ancestor PIDs of the current process so host windows are deferred."""
    pids: set[int] = set()
    try:
        import psutil

        proc = psutil.Process(os.getpid())
        for parent in proc.parents():
            try:
                pids.add(int(parent.pid))
            except Exception:
                continue
    except Exception:
        pass
    return pids


def _get_process_name(pid: int) -> str:
    try:
        import psutil

        return psutil.Process(int(pid)).name()
    except Exception:
        return ""


def _build_win32_apis():
    """Return 64-bit safe ctypes bindings for user32 and dwmapi."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL

    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL

    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL

    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int

    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int

    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int

    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG

    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = wintypes.BOOL

    dwmapi = None
    try:
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    except Exception:
        dwmapi = None

    return user32, dwmapi, enum_proc


def list_closable_windows(
    exclude_pids: Optional[set[int]] = None,
    exclude_hwnds: Optional[set[int]] = None,
) -> list[dict[str, Any]]:
    """Enumerate visible top-level user windows safe to close gracefully.

    Excludes this process, explicit PIDs/HWNDs, Windows shell chrome classes,
    hidden/empty-title/cloaked windows, and tool windows. Marks ancestor/host
    windows (e.g. the terminal or editor launching VISION) with ``is_host=True``.
    """
    if not _IS_WINDOWS:
        return []

    own_pid = os.getpid()
    skip_pids: set[int] = {own_pid}
    if exclude_pids:
        skip_pids.update(int(p) for p in exclude_pids)
    skip_hwnds: set[int] = {int(h) for h in exclude_hwnds} if exclude_hwnds else set()
    ancestor_pids = _get_ancestor_pids()

    user32, dwmapi, enum_proc = _build_win32_apis()
    results: list[dict[str, Any]] = []

    def _callback(hwnd, _lparam) -> bool:
        try:
            hwnd_int = int(hwnd)
            if hwnd_int in skip_hwnds:
                return True
            if not user32.IsWindowVisible(hwnd):
                return True

            ex_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            if ex_style & WS_EX_TOOLWINDOW:
                return True

            title_len = int(user32.GetWindowTextLengthW(hwnd))
            if title_len <= 0:
                return True

            class_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buf, 256)
            class_name = class_buf.value.strip()
            if class_name in EXCLUDED_SHELL_CLASSES:
                return True

            if dwmapi is not None:
                try:
                    cloaked = wintypes.DWORD(0)
                    hr = dwmapi.DwmGetWindowAttribute(
                        hwnd,
                        DWMWA_CLOAKED,
                        ctypes.byref(cloaked),
                        ctypes.sizeof(cloaked),
                    )
                    if hr == 0 and cloaked.value != 0:
                        return True
                except Exception:
                    pass

            pid_val = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_val))
            pid_int = int(pid_val.value)
            if pid_int <= 0 or pid_int in skip_pids:
                return True

            title_buf = ctypes.create_unicode_buffer(title_len + 1)
            user32.GetWindowTextW(hwnd, title_buf, title_len + 1)
            title = title_buf.value.strip()
            if not title:
                return True

            results.append(
                {
                    "hwnd": hwnd_int,
                    "pid": pid_int,
                    "title": title,
                    "class_name": class_name,
                    "process_name": _get_process_name(pid_int),
                    "is_host": pid_int in ancestor_pids,
                }
            )
        except Exception:
            pass
        return True

    cb = enum_proc(_callback)
    user32.EnumWindows(cb, 0)
    return results


def close_windows_gracefully(
    windows: list[dict[str, Any]],
    wait_s: float = 1.2,
) -> dict[str, list[dict[str, Any]]]:
    """Post ``WM_CLOSE`` to each window and wait briefly for graceful closure."""
    if not windows:
        return {"closed": [], "remaining": []}
    if not _IS_WINDOWS:
        return {"closed": [], "remaining": list(windows)}

    user32, _dwmapi, _enum_proc = _build_win32_apis()
    posted: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []

    for win in windows:
        hwnd_int = int(win.get("hwnd", 0) or 0)
        if not hwnd_int:
            continue
        try:
            if not user32.IsWindow(wintypes.HWND(hwnd_int)):
                posted.append(win)
                continue
            ok = bool(user32.PostMessageW(wintypes.HWND(hwnd_int), WM_CLOSE, 0, 0))
            if ok:
                posted.append(win)
            else:
                remaining.append(win)
        except Exception:
            remaining.append(win)

    deadline = time.monotonic() + max(0.0, float(wait_s))
    pending = list(posted)
    closed: list[dict[str, Any]] = []

    while pending:
        still_open: list[dict[str, Any]] = []
        for win in pending:
            hwnd_int = int(win.get("hwnd", 0) or 0)
            try:
                if user32.IsWindow(wintypes.HWND(hwnd_int)):
                    still_open.append(win)
                else:
                    closed.append(win)
            except Exception:
                closed.append(win)
        pending = still_open
        if not pending or time.monotonic() >= deadline:
            break
        time.sleep(0.1)

    remaining.extend(pending)
    return {"closed": closed, "remaining": remaining}


def open_shutdown_dialog() -> bool:
    """Open the native Windows 'Shut Down Windows' modal dialog without auto-confirming."""
    if not _IS_WINDOWS:
        return False

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        "(New-Object -ComObject Shell.Application).ShutdownWindows()",
    ]
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        return True
    except Exception as exc:
        print(f"[SIGN_OFF] Failed to open Shut Down Windows dialog: {exc}")
        return False


def _default_bluetooth_off() -> str:
    from actions.computer_settings import bluetooth_off

    return str(bluetooth_off())


def _default_wifi_off() -> str:
    from actions.computer_settings import wifi_off

    return str(wifi_off())


def _default_record_task(task: str, status: str = "Complete", detail: str = "") -> Any:
    from memory.task_history import record_task

    return record_task(task, status=status, detail=detail)


def _format_window_line(win: dict[str, Any]) -> str:
    title = str(win.get("title", "") or "").strip() or "(untitled)"
    proc = str(win.get("process_name", "") or "").strip()
    tag = " [deferred host]" if win.get("is_host") else ""
    if proc:
        return f"  - {title} ({proc}){tag}"
    return f"  - {title}{tag}"


def run_sign_off(
    dry_run: bool = False,
    quit_callback: Optional[Callable[[], None]] = None,
    player=None,
    delay_before_network_off_s: float = 1.5,
    *,
    window_lister: Optional[Callable[..., list[dict[str, Any]]]] = None,
    window_closer: Optional[Callable[..., dict[str, list[dict[str, Any]]]]] = None,
    bluetooth_off_fn: Optional[Callable[[], str]] = None,
    wifi_off_fn: Optional[Callable[[], str]] = None,
    shutdown_dialog_fn: Optional[Callable[[], bool]] = None,
    task_recorder: Optional[Callable[..., Any]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
    host_dialog_wait_s: float = 0.5,
) -> str:
    """Execute or preview the graceful sign-off routine."""
    owner_name = get_owner_name() or "Owner"
    assistant_name = get_assistant_name() or "VISION"

    lister = window_lister or list_closable_windows
    closer = window_closer or close_windows_gracefully
    bt_fn = bluetooth_off_fn or _default_bluetooth_off
    wifi_fn = wifi_off_fn or _default_wifi_off
    dialog_fn = shutdown_dialog_fn or open_shutdown_dialog
    recorder = task_recorder or _default_record_task
    sleeper = sleep_fn or time.sleep

    windows = lister()
    non_host = [w for w in windows if not w.get("is_host")]
    host_windows = [w for w in windows if w.get("is_host")]

    if dry_run:
        lines = [
            f"[SIGN_OFF DRY RUN] Preview for {owner_name} (no changes made):",
            f"1. Close {len(non_host)} non-host window(s) gracefully via WM_CLOSE:",
        ]
        if non_host:
            lines.extend(_format_window_line(w) for w in non_host)
        else:
            lines.append("  - (none)")
        lines.append("2. Turn off Bluetooth.")
        lines.append("3. Turn off Wi-Fi.")
        lines.append(
            "4. Open native 'Shut Down Windows' dialog (manual Enter required — no auto-shutdown)."
        )
        lines.append(
            f"5. Defer {len(host_windows)} host window(s) until final step, then close {assistant_name} cleanly:"
        )
        if host_windows:
            lines.extend(_format_window_line(w) for w in host_windows)
        else:
            lines.append("  - (none)")
        return "\n".join(lines)

    print(
        f"[SIGN_OFF] Starting sign-off sequence for {owner_name} "
        f"(non_host={len(non_host)}, deferred_host={len(host_windows)})"
    )

    try:
        recorder(
            "sign_off",
            status="Complete",
            detail=(
                f"{owner_name} signing off "
                f"(apps={len(non_host)}, deferred_host={len(host_windows)})"
            ),
        )
    except Exception as exc:
        print(f"[SIGN_OFF] task_history record failed: {exc}")

    if player is not None:
        try:
            toast_fn = getattr(player, "show_island_toast", None)
            if callable(toast_fn):
                toast_fn(f"Signing off — closing apps, BT/Wi-Fi, {assistant_name}...")
        except Exception as exc:
            print(f"[SIGN_OFF] toast failed: {exc}")
        try:
            log_fn = getattr(player, "write_log", None)
            if callable(log_fn):
                log_fn(
                    f"SYS: [SIGN_OFF] Closing {len(non_host)} app(s), turning off BT/Wi-Fi, opening Shut Down Windows dialog."
                )
        except Exception:
            pass

    if delay_before_network_off_s and float(delay_before_network_off_s) > 0:
        sleeper(float(delay_before_network_off_s))

    close_result: dict[str, list[dict[str, Any]]] = {"closed": [], "remaining": []}
    try:
        close_result = closer(non_host)
        print(
            f"[SIGN_OFF] Closed {len(close_result.get('closed', []))} non-host window(s); "
            f"{len(close_result.get('remaining', []))} still open."
        )
    except Exception as exc:
        print(f"[SIGN_OFF] Window close step failed: {exc}")

    bt_status = "Bluetooth off skipped"
    try:
        bt_status = str(bt_fn())
        print(f"[SIGN_OFF] Bluetooth: {bt_status}")
    except Exception as exc:
        bt_status = f"Bluetooth off failed: {exc}"
        print(f"[SIGN_OFF] {bt_status}")

    wifi_status = "Wi-Fi off skipped"
    try:
        wifi_status = str(wifi_fn())
        print(f"[SIGN_OFF] Wi-Fi: {wifi_status}")
    except Exception as exc:
        wifi_status = f"Wi-Fi off failed: {exc}"
        print(f"[SIGN_OFF] {wifi_status}")

    dialog_ok = False
    try:
        dialog_ok = bool(dialog_fn())
        print(f"[SIGN_OFF] Shut Down Windows dialog opened={dialog_ok}")
    except Exception as exc:
        print(f"[SIGN_OFF] Shut Down Windows dialog error: {exc}")

    if host_dialog_wait_s and float(host_dialog_wait_s) > 0:
        sleeper(float(host_dialog_wait_s))

    if host_windows:
        try:
            host_res = closer(host_windows)
            print(
                f"[SIGN_OFF] Closed {len(host_res.get('closed', []))} deferred host window(s); "
                f"{len(host_res.get('remaining', []))} still open."
            )
        except Exception as exc:
            print(f"[SIGN_OFF] Deferred host window close failed: {exc}")

    if callable(quit_callback):
        try:
            quit_callback()
        except Exception as exc:
            print(f"[SIGN_OFF] quit_callback failed: {exc}")

    closed_count = len(close_result.get("closed", []))
    remaining_count = len(close_result.get("remaining", []))
    dialog_note = (
        "Shut Down Windows dialog is open and awaiting your manual Enter/OK."
        if dialog_ok
        else "Could not open the Shut Down Windows dialog automatically — please open it manually."
    )
    return (
        f"Sign-off sequence finished for {owner_name}: closed {closed_count} window(s) "
        f"({remaining_count} still open), Bluetooth: {bt_status}, Wi-Fi: {wifi_status}. "
        f"{dialog_note} {assistant_name} is closing cleanly."
    )
