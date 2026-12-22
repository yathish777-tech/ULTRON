"""
Login auto-start registration and single-instance guard for VISION.

Zero third-party dependencies — uses Python standard library + Windows Win32
APIs via ctypes (`CreateMutexW`) with stale-lockfile fallback.

Registration strategy on Windows (user-level, no UAC/admin prompt):
1. Scheduled Task (`schtasks /Create /SC ONLOGON /RL LIMITED`) targeting
   `.venv\\Scripts\\pythonw.exe main.py --autostart` (with `python.exe` fallback).
2. Automatic fallback to a Startup-folder `.vbs` launcher if `schtasks` fails.
3. Clean removal also clears any legacy HKCU `Run\\VISION_AI` registry entry.
"""
from __future__ import annotations

import atexit
import ctypes
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from typing import Any, Optional

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"

TASK_NAME = "VISION_Assistant"
STARTUP_VBS_NAME = "VISION_Autostart.vbs"
LEGACY_REG_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LEGACY_REG_VALUE = "VISION_AI"
DEFAULT_MUTEX_NAME = "VISION_Neuron_SingleInstance"

if _OS == "Windows":
    _WIN_HIDE: dict[str, Any] = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE = {}


def get_repo_root() -> Path:
    """Resolve the repository/application root directory."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_main_script() -> Path:
    return get_repo_root() / "main.py"


def get_python_executable(prefer_windowless: bool = True) -> Path:
    """
    Resolve the preferred Python executable (preferring `.venv\\Scripts\\pythonw.exe`
    on Windows, falling back to `.venv\\Scripts\\python.exe` or `sys.executable`).
    """
    root = get_repo_root()
    if _OS == "Windows":
        candidates: list[Path] = []
        venv_scripts = root / ".venv" / "Scripts"
        if prefer_windowless:
            candidates.append(venv_scripts / "pythonw.exe")
            candidates.append(Path(sys.executable).resolve().parent / "pythonw.exe")
        candidates.append(venv_scripts / "python.exe")
        candidates.append(Path(sys.executable).resolve())
        for cand in candidates:
            if cand.is_file():
                return cand
    return Path(sys.executable).resolve()


def _windows_startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _startup_vbs_path(startup_dir: Optional[Path] = None) -> Path:
    return (startup_dir or _windows_startup_dir()) / STARTUP_VBS_NAME


def _legacy_run_exists() -> bool:
    if _OS != "Windows":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, LEGACY_REG_SUBKEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, LEGACY_REG_VALUE)
            return True
    except Exception:
        return False


def _remove_legacy_run() -> bool:
    if _OS != "Windows":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, LEGACY_REG_SUBKEY, 0, winreg.KEY_ALL_ACCESS) as key:
            try:
                winreg.DeleteValue(key, LEGACY_REG_VALUE)
                return True
            except FileNotFoundError:
                return False
    except Exception:
        return False


def _schtask_exists(task_name: str = TASK_NAME) -> bool:
    if _OS != "Windows":
        return False
    try:
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", task_name],
            capture_output=True,
            text=True,
            timeout=6,
            **_WIN_HIDE,
        )
        return res.returncode == 0
    except Exception:
        return False


def _darwin_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / "com.VISION.assistant.plist"


def _linux_desktop_path() -> Path:
    return Path.home() / ".config" / "autostart" / "VISION.desktop"


def get_autostart_status(
    task_name: str = TASK_NAME,
    startup_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Return a diagnostic status dictionary for current login auto-start registration."""
    py_exe = get_python_executable(prefer_windowless=True)
    script = get_main_script()
    vbs_path = _startup_vbs_path(startup_dir)

    mode = "disabled"
    enabled = False
    msg = "[AUTOSTART] Auto-start is disabled"

    if _OS == "Windows":
        if _schtask_exists(task_name):
            enabled = True
            mode = "scheduled_task"
            msg = f"[AUTOSTART] Enabled via Scheduled Task '{task_name}'"
        elif vbs_path.is_file():
            enabled = True
            mode = "startup_vbs"
            msg = f"[AUTOSTART] Enabled via Startup launcher '{vbs_path.name}'"
        elif _legacy_run_exists():
            enabled = True
            mode = "registry"
            msg = f"[AUTOSTART] Enabled via legacy registry '{LEGACY_REG_VALUE}'"
    elif _OS == "Darwin":
        if _darwin_plist_path().is_file():
            enabled = True
            mode = "launchagent"
            msg = f"[AUTOSTART] Enabled via LaunchAgent '{_darwin_plist_path().name}'"
    else:
        if _linux_desktop_path().is_file():
            enabled = True
            mode = "xdg_desktop"
            msg = f"[AUTOSTART] Enabled via XDG autostart '{_linux_desktop_path().name}'"

    return {
        "enabled":      enabled,
        "mode":         mode,
        "os":           _OS,
        "python":       str(py_exe),
        "script":       str(script),
        "task_name":    task_name,
        "startup_file": str(vbs_path),
        "message":      msg,
    }


def is_autostart_enabled(
    task_name: str = TASK_NAME,
    startup_dir: Optional[Path] = None,
) -> bool:
    """Return True if VISION login auto-start is currently configured."""
    return bool(get_autostart_status(task_name=task_name, startup_dir=startup_dir)["enabled"])


def enable_autostart(
    assistant_name: str = "VISION",
    task_name: str = TASK_NAME,
    startup_dir: Optional[Path] = None,
) -> tuple[bool, str]:
    """
    Register VISION to start automatically at user login.

    On Windows: tries user-level `schtasks /Create /SC ONLOGON /RL LIMITED`
    first; if that fails, falls back cleanly to a Startup-folder `.vbs` launcher.
    """
    py_exe = get_python_executable(prefer_windowless=True)
    script = get_main_script()
    repo_root = get_repo_root()

    if _OS == "Windows":
        tr_cmd = f'"{py_exe}" "{script}" --autostart'
        sch_err = ""
        try:
            res = subprocess.run(
                [
                    "schtasks",
                    "/Create",
                    "/TN", task_name,
                    "/TR", tr_cmd,
                    "/SC", "ONLOGON",
                    "/RL", "LIMITED",
                    "/F",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                **_WIN_HIDE,
            )
            if res.returncode == 0:
                # Remove duplicate fallback launchers if upgrading cleanly.
                try:
                    _startup_vbs_path(startup_dir).unlink(missing_ok=True)
                except Exception:
                    pass
                _remove_legacy_run()
                return True, f"[AUTOSTART] Enabled Scheduled Task '{task_name}' ({py_exe.name} --autostart)"
            sch_err = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
        except Exception as exc:
            sch_err = str(exc)

        # Fallback: Startup folder .vbs launcher (zero console window, zero UAC).
        try:
            vbs_path = _startup_vbs_path(startup_dir)
            vbs_path.parent.mkdir(parents=True, exist_ok=True)
            cmd_line = f'""{py_exe}"" ""{script}"" --autostart'
            vbs_body = "\r\n".join([
                'Set sh = CreateObject("WScript.Shell")',
                f'sh.CurrentDirectory = "{repo_root}"',
                f'sh.Run "{cmd_line}", 0, False',
                "",
            ])
            vbs_path.write_text(vbs_body, encoding="utf-8")
            _remove_legacy_run()
            return (
                True,
                f"[AUTOSTART] Scheduled Task unavailable ({sch_err[:80]}); "
                f"enabled Startup fallback '{vbs_path.name}'",
            )
        except Exception as exc:
            return False, f"[AUTOSTART] Enable failed: {exc}"

    if _OS == "Darwin":
        try:
            plist = _darwin_plist_path()
            plist.parent.mkdir(parents=True, exist_ok=True)
            plist.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                '<plist version="1.0"><dict>\n'
                '  <key>Label</key><string>com.VISION.assistant</string>\n'
                '  <key>ProgramArguments</key><array>\n'
                f'    <string>{py_exe}</string>\n'
                f'    <string>{script}</string>\n'
                '    <string>--autostart</string>\n'
                '  </array>\n'
                '  <key>RunAtLoad</key><true/>\n'
                '</dict></plist>\n',
                encoding="utf-8",
            )
            return True, f"[AUTOSTART] Enabled LaunchAgent '{plist.name}'"
        except Exception as exc:
            return False, f"[AUTOSTART] macOS enable failed: {exc}"

    try:
        desk = _linux_desktop_path()
        desk.parent.mkdir(parents=True, exist_ok=True)
        desk.write_text(
            "[Desktop Entry]\n"
            f"Name={assistant_name or 'VISION'}\n"
            f"Exec=\"{py_exe}\" \"{script}\" --autostart\n"
            f"Path={repo_root}\n"
            "Type=Application\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n",
            encoding="utf-8",
        )
        return True, f"[AUTOSTART] Enabled XDG desktop entry '{desk.name}'"
    except Exception as exc:
        return False, f"[AUTOSTART] Linux enable failed: {exc}"


def disable_autostart(
    task_name: str = TASK_NAME,
    startup_dir: Optional[Path] = None,
) -> tuple[bool, str]:
    """Remove all VISION login auto-start registrations cleanly."""
    removed: list[str] = []
    errors: list[str] = []

    if _OS == "Windows":
        if _schtask_exists(task_name):
            try:
                res = subprocess.run(
                    ["schtasks", "/Delete", "/TN", task_name, "/F"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    **_WIN_HIDE,
                )
                if res.returncode == 0:
                    removed.append(f"Scheduled Task '{task_name}'")
                else:
                    errors.append((res.stderr or res.stdout or f"exit {res.returncode}").strip())
            except Exception as exc:
                errors.append(str(exc))

        vbs_path = _startup_vbs_path(startup_dir)
        if vbs_path.exists():
            try:
                vbs_path.unlink(missing_ok=True)
                removed.append(f"Startup '{vbs_path.name}'")
            except Exception as exc:
                errors.append(str(exc))

        if _remove_legacy_run():
            removed.append(f"Registry '{LEGACY_REG_VALUE}'")

        if errors:
            return False, f"[AUTOSTART] Disable incomplete: {'; '.join(errors)}"
        if removed:
            return True, f"[AUTOSTART] Disabled ({', '.join(removed)})"
        return True, "[AUTOSTART] Already disabled"

    if _OS == "Darwin":
        try:
            _darwin_plist_path().unlink(missing_ok=True)
            return True, "[AUTOSTART] Disabled macOS LaunchAgent"
        except Exception as exc:
            return False, f"[AUTOSTART] macOS disable failed: {exc}"

    try:
        _linux_desktop_path().unlink(missing_ok=True)
        return True, "[AUTOSTART] Disabled XDG desktop entry"
    except Exception as exc:
        return False, f"[AUTOSTART] Linux disable failed: {exc}"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if _OS == "Windows":
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return True
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class SingleInstanceLock:
    """
    Cross-platform single-instance lock.

    - On Windows: uses a named Win32 Mutex (`CreateMutexW`) plus a diagnostic PID
      lockfile in `lock_dir` (default temp dir).
    - Elsewhere / fallback: uses an atomic PID lockfile with stale-PID cleanup.
    """

    def __init__(
        self,
        name: str = DEFAULT_MUTEX_NAME,
        lock_dir: Optional[Path] = None,
    ) -> None:
        self.name = name
        self._lock_dir = Path(lock_dir) if lock_dir else Path(tempfile.gettempdir())
        self._lock_file = self._lock_dir / f"{self.name}.lock"
        self._mutex_handle: Any = None
        self._acquired = False
        self._existing_pid: Optional[int] = None
        self._atexit_registered = False

    @property
    def acquired(self) -> bool:
        return self._acquired

    @property
    def existing_pid(self) -> Optional[int]:
        return self._existing_pid

    def _read_lockfile_pid(self) -> Optional[int]:
        try:
            txt = self._lock_file.read_text(encoding="utf-8").strip()
            return int(txt) if txt else None
        except Exception:
            return None

    def acquire(self) -> bool:
        """Attempt to acquire the single-instance lock. Returns False if another instance holds it."""
        if self._acquired:
            return True

        # 1. Windows named mutex (authoritative kernel object)
        if _OS == "Windows":
            try:
                kernel32 = ctypes.windll.kernel32
                kernel32.SetLastError(0)
                handle = kernel32.CreateMutexW(None, False, f"Local\\{self.name}")
                err = kernel32.GetLastError()
                ERROR_ALREADY_EXISTS = 183
                if handle:
                    if err == ERROR_ALREADY_EXISTS:
                        kernel32.CloseHandle(handle)
                        self._existing_pid = self._read_lockfile_pid()
                        return False
                    self._mutex_handle = handle
                    self._acquired = True
                    try:
                        self._lock_dir.mkdir(parents=True, exist_ok=True)
                        self._lock_file.write_text(str(os.getpid()), encoding="utf-8")
                    except Exception:
                        pass
                    self._register_atexit()
                    return True
            except Exception:
                pass  # fall back to lockfile below

        # 2. Atomic PID lockfile fallback (with stale PID recovery)
        self._lock_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(
                    str(self._lock_file),
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                )
                try:
                    os.write(fd, str(os.getpid()).encode("ascii"))
                finally:
                    os.close(fd)
                self._acquired = True
                self._register_atexit()
                return True
            except FileExistsError:
                pid = self._read_lockfile_pid()
                if pid is not None and _pid_alive(pid):
                    self._existing_pid = pid
                    return False
                # Stale lockfile from crashed process — clean up and retry once.
                try:
                    self._lock_file.unlink(missing_ok=True)
                except Exception:
                    return False
            except Exception:
                return False
        return False

    def _register_atexit(self) -> None:
        if not self._atexit_registered:
            self._atexit_registered = True
            atexit.register(self.release)

    def release(self) -> None:
        """Release held mutex handle and clean up our PID lockfile."""
        if not self._acquired and self._mutex_handle is None:
            return
        self._acquired = False
        handle = self._mutex_handle
        self._mutex_handle = None
        if handle is not None and _OS == "Windows":
            try:
                ctypes.windll.kernel32.CloseHandle(handle)
            except Exception:
                pass
        try:
            if self._lock_file.exists():
                owner = self._read_lockfile_pid()
                if owner is None or owner == os.getpid():
                    self._lock_file.unlink(missing_ok=True)
        except Exception:
            pass

    def __enter__(self) -> "SingleInstanceLock":
        self.acquire()
        return self

    def __exit__(self, *_args) -> None:
        self.release()


def focus_existing_window(title_fragment: str = "VISION") -> bool:
    """Best-effort Windows helper to restore and foreground an existing VISION window."""
    if _OS != "Windows":
        return False
    try:
        user32 = ctypes.windll.user32
        target_hwnd = ctypes.c_void_p(0)
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        needle = title_fragment.lower()

        def _cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    if needle in buf.value.lower():
                        target_hwnd.value = hwnd
                        return False
            return True

        user32.EnumWindows(enum_proc(_cb), 0)
        if target_hwnd.value:
            SW_RESTORE = 9
            user32.ShowWindow(target_hwnd.value, SW_RESTORE)
            user32.SetForegroundWindow(target_hwnd.value)
            return True
    except Exception:
        pass
    return False
