"""
Diagnostic probe for checking whether this laptop's physical `Fn` key emits a
Windows virtual-key (vkCode) or scan code (scanCode) via WH_KEYBOARD_LL.

Usage:
    .venv\\Scripts\\python.exe scripts\\probe_fn_key.py [seconds]

Press and hold/release your physical `Fn` key (and optionally an adjacent key
like Right Alt or F8) during the probe window.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import platform
import sys
import time

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


def main() -> int:
    if platform.system() != "Windows":
        print("[PROBE] This probe requires Windows.")
        return 1

    duration_s = 8.0
    if len(sys.argv) > 1:
        try:
            duration_s = max(2.0, float(sys.argv[1]))
        except ValueError:
            pass

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    events: list[tuple[str, int, int, int]] = []

    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    # 64-bit safe Win32 prototypes
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK
    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL

    def _callback(nCode: int, wParam: int, lParam: int) -> int:
        if nCode >= 0:
            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            kind = {
                WM_KEYDOWN: "DOWN",
                WM_SYSKEYDOWN: "SYSDOWN",
                WM_KEYUP: "UP",
                WM_SYSKEYUP: "SYSUP",
            }.get(int(wParam), hex(int(wParam)))
            events.append((kind, int(kb.vkCode), int(kb.scanCode), int(kb.flags)))
            print(f"[PROBE] {kind:7s} vk=0x{kb.vkCode:02X} ({kb.vkCode}) scan=0x{kb.scanCode:02X} flags=0x{kb.flags:02X}")
        return int(user32.CallNextHookEx(None, nCode, wParam, lParam))

    hook_fn = HOOKPROC(_callback)
    hmod = kernel32.GetModuleHandleW(None)
    hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, hook_fn, hmod, 0)
    if not hook:
        err = ctypes.get_last_error()
        print(f"[PROBE] Failed to install WH_KEYBOARD_LL hook (winerror={err}).")
        return 1

    print(f"[PROBE] Listening for {duration_s:.0f}s — press and release your physical Fn key now...")
    end_t = time.monotonic() + duration_s
    msg = wintypes.MSG()
    try:
        while time.monotonic() < end_t:
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.01)
    finally:
        user32.UnhookWindowsHookEx(hook)

    if not events:
        print(
            "[PROBE] No keyboard events received. Hardware Fn is swallowed by firmware; "
            "use 'right alt', 'ctrl+space', or 'f8' in config/api_keys.json ('ptt_global_hotkey')."
        )
    else:
        print(f"[PROBE] Captured {len(events)} event(s). If Fn produced a vk=0xXX, set ptt_global_hotkey to 'vk:0xXX'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
