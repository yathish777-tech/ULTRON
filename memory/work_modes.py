"""
Persistent Custom Work Setups / Modes & Built-In Workflow Routines for VISION.

Stores user-defined Work Modes in `memory/work_modes.json` and seeds 3 editable
default routines only when the file does not yet exist:
- Coding Mode
- Night Mode
- Wrap Up
"""
from __future__ import annotations

import difflib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from typing import Any, Optional

from memory.task_history import record_task

_LOCK = threading.RLock()
_WIN_ABS_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")
_STT_MODE_ALIASES: dict[str, str] = {
    "city": "ct",
    "see tee": "ct",
    "c t": "ct",
    "vizion": "vision",
    "vishun": "vision",
    "vition": "vision",
}


def strip_path_quotes(val: Any) -> str:
    """Strip surrounding whitespace and single/double quotes from a path string."""
    txt = str(val or "").strip()
    while len(txt) >= 2 and ((txt[0] == '"' and txt[-1] == '"') or (txt[0] == "'" and txt[-1] == "'")):
        txt = txt[1:-1].strip()
    return txt


def is_windows_abs_path(val: str) -> bool:
    """Return True if val starts with a Windows drive prefix like C:\\ or D:/."""
    return bool(_WIN_ABS_PATH_RE.match(strip_path_quotes(val)))


def parse_folder_entry(token: str) -> Optional[dict[str, str]]:
    """
    Parse a VS Code folder entry without splitting Windows drive paths on ':'.
    - `D:\\VISION\\VISION` -> {"root_hint": "", "folder": "D:\\VISION\\VISION"}
    - `"C:\\Users\\YATHISH\\OneDrive\\Desktop\\3MAN\\Thrisus"` -> {"root_hint": "", "folder": "C:\\Users\\..."}
    - `desktop:3MAN` -> {"root_hint": "desktop", "folder": "3MAN"}
    - `3MAN` -> {"root_hint": "", "folder": "3MAN"}
    """
    clean = strip_path_quotes(token)
    if not clean:
        return None
    if is_windows_abs_path(clean):
        return {"root_hint": "", "folder": clean}
    if ":" in clean:
        prefix, rest = clean.split(":", 1)
        p_clean = prefix.strip().strip('"').strip("'").strip()
        r_clean = rest.strip().strip('"').strip("'").strip()
        # Never treat a single drive letter (e.g. C or D) as a spoken root_hint
        if len(p_clean) == 1 and p_clean.isalpha() and r_clean.startswith(("\\", "/")):
            return {"root_hint": "", "folder": f"{p_clean.upper()}:{r_clean}"}
        if p_clean and r_clean:
            return {"root_hint": p_clean, "folder": r_clean}
    return {"root_hint": "", "folder": clean}


def _normalize_mode_query(text: str) -> str:
    low = strip_path_quotes(text).lower()
    low = re.sub(r"[^a-z0-9\s]", " ", low)
    low = re.sub(r"\s+", " ", low).strip()
    # Strip common spoken wrappers (English + Tamil transliteration)
    for phrase in (
        "turn on", "switch to", "open up", "on pannu", "open pannu",
        "start", "launch", "enable", "open", "run", "please",
        "work mode", "mode", "work", "the", "my",
    ):
        low = re.sub(rf"\b{re.escape(phrase)}\b", " ", low)
    low = re.sub(r"\s+", " ", low).strip()
    return _STT_MODE_ALIASES.get(low, low)


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def get_work_modes_path() -> Path:
    return _base_dir() / "memory" / "work_modes.json"


DEFAULT_MODES: list[dict[str, Any]] = [
    {
        "name": "Coding Mode",
        "apps": ["VS Code"],
        "vscode_folders": [],
        "files": [],
        "brightness": 75,
        "pause_media": True,
        "ambient_sound": "off",
        "island_mode": "medium",
        "close_notepad": False,
        "clear_unpinned_clipboard": False,
        "toast_summary": True,
    },
    {
        "name": "Night Mode",
        "apps": [],
        "vscode_folders": [],
        "files": [],
        "brightness": 30,
        "pause_media": False,
        "ambient_sound": "off",
        "island_mode": "small",
        "close_notepad": False,
        "clear_unpinned_clipboard": False,
        "toast_summary": True,
    },
    {
        "name": "Wrap Up",
        "apps": [],
        "vscode_folders": [],
        "files": [],
        "brightness": None,
        "pause_media": False,
        "ambient_sound": "off",
        "island_mode": "",
        "close_notepad": True,
        "clear_unpinned_clipboard": True,
        "toast_summary": True,
    },
]


def _normalize_mode(raw: dict[str, Any]) -> dict[str, Any]:
    name = str(raw.get("name", "") or "").strip()
    apps_in = raw.get("apps", [])
    apps = [str(a).strip() for a in apps_in if str(a).strip()] if isinstance(apps_in, list) else []

    folders_in = raw.get("vscode_folders", [])
    folders: list[dict[str, str]] = []
    if isinstance(folders_in, list):
        for item in folders_in:
            if isinstance(item, dict):
                fld = strip_path_quotes(item.get("folder", ""))
                rh = strip_path_quotes(item.get("root_hint", ""))
                # Auto-heal legacy entries split on Windows drive-letter colon
                if len(rh) == 1 and rh.isalpha() and fld.startswith(("\\", "/")):
                    folders.append({"root_hint": "", "folder": f"{rh.upper()}:{fld}"})
                elif fld and is_windows_abs_path(fld):
                    folders.append({"root_hint": "", "folder": fld})
                elif fld:
                    folders.append({"root_hint": rh, "folder": fld})
            elif isinstance(item, str):
                parsed = parse_folder_entry(item)
                if parsed:
                    folders.append(parsed)

    files_in = raw.get("files", [])
    files: list[str] = []
    if isinstance(files_in, list):
        for fp in files_in:
            clean_fp = strip_path_quotes(fp)
            if clean_fp:
                files.append(clean_fp)

    bri_raw = raw.get("brightness", None)
    brightness: Optional[int] = None
    if bri_raw is not None and str(bri_raw).strip() != "":
        try:
            brightness = max(0, min(100, int(round(float(bri_raw)))))
        except (TypeError, ValueError):
            brightness = None

    island_raw = str(raw.get("island_mode", "") or "").strip().lower()
    island_mode = island_raw if island_raw in ("", "small", "medium", "large") else "medium"

    amb_raw = str(raw.get("ambient_sound", "off") or "off").strip().lower()
    ambient_sound = amb_raw if amb_raw in ("off", "rain", "brown_noise", "lofi_hum") else "off"

    return {
        "name": name,
        "apps": apps,
        "vscode_folders": folders,
        "files": files,
        "brightness": brightness,
        "pause_media": bool(raw.get("pause_media", False)),
        "ambient_sound": ambient_sound,
        "island_mode": island_mode,
        "close_notepad": bool(raw.get("close_notepad", False)),
        "clear_unpinned_clipboard": bool(raw.get("clear_unpinned_clipboard", False)),
        "toast_summary": bool(raw.get("toast_summary", True)),
    }


def _load_unlocked(path: Optional[Path] = None) -> list[dict[str, Any]]:
    target = path or get_work_modes_path()
    if not target.is_file():
        seeded = [_normalize_mode(m) for m in DEFAULT_MODES]
        _save_unlocked(seeded, target)
        return seeded
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [_normalize_mode(x) for x in data if isinstance(x, dict) and str(x.get("name", "")).strip()]
    except Exception:
        pass
    return []


def _save_unlocked(modes: list[dict[str, Any]], path: Optional[Path] = None) -> None:
    target = path or get_work_modes_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(modes, indent=2), encoding="utf-8")


def list_modes(path: Optional[Path] = None) -> list[dict[str, Any]]:
    with _LOCK:
        return [dict(m) for m in _load_unlocked(path)]


def get_mode(name: str, path: Optional[Path] = None) -> Optional[dict[str, Any]]:
    key = (name or "").strip().lower()
    if not key:
        return None
    with _LOCK:
        modes = _load_unlocked(path)
    # 1. Exact case-insensitive match
    for m in modes:
        if m["name"].lower() == key:
            return dict(m)
    # 2. Normalized spoken-phrase match (strips "open", "work", "mode", "on pannu", STT aliases)
    q_norm = _normalize_mode_query(name)
    if q_norm:
        for m in modes:
            if _normalize_mode_query(m["name"]) == q_norm:
                return dict(m)
        # 3. Substring match on normalized core name
        for m in modes:
            m_norm = _normalize_mode_query(m["name"])
            if q_norm and m_norm and (q_norm in m_norm or m_norm in q_norm):
                return dict(m)
        # 4. Close fuzzy match (handles minor STT typos)
        norm_map = {_normalize_mode_query(m["name"]): m for m in modes if _normalize_mode_query(m["name"])}
        close = difflib.get_close_matches(q_norm, list(norm_map.keys()), n=1, cutoff=0.65)
        if close:
            return dict(norm_map[close[0]])
    # 5. Raw substring fallback
    for m in modes:
        if key in m["name"].lower() or m["name"].lower().replace(" mode", "") == key:
            return dict(m)
    return None


def save_mode(mode_dict: dict[str, Any], path: Optional[Path] = None) -> dict[str, Any]:
    norm = _normalize_mode(mode_dict)
    if not norm["name"]:
        raise ValueError("Work mode name cannot be empty.")
    with _LOCK:
        modes = _load_unlocked(path)
        replaced = False
        for i, m in enumerate(modes):
            if m["name"].lower() == norm["name"].lower():
                modes[i] = norm
                replaced = True
                break
        if not replaced:
            modes.append(norm)
        _save_unlocked(modes, path)
    return norm


def delete_mode(name: str, path: Optional[Path] = None) -> bool:
    key = (name or "").strip().lower()
    if not key:
        return False
    with _LOCK:
        modes = _load_unlocked(path)
        kept = [m for m in modes if m["name"].lower() != key]
        if len(kept) == len(modes):
            return False
        _save_unlocked(kept, path)
    return True


def run_mode(
    name: str,
    ui: Any = None,
    path: Optional[Path] = None,
    ambient_player: Any = None,
) -> str:
    """Execute a saved Work Mode or Routine sequentially and log each step."""
    mode = get_mode(name, path=path)
    if mode is None:
        msg = f"Work mode '{name}' was not found."
        record_task(f"mode:{name}", "Not Complete", detail="mode not found")
        return msg

    label = mode["name"]
    results: list[str] = []
    ok_count = 0
    fail_count = 0

    def _step(step_name: str, fn) -> None:
        nonlocal ok_count, fail_count
        try:
            detail = fn()
            ok_count += 1
            results.append(f"[OK] {step_name}")
            record_task(f"{label}:{step_name}", "Complete", detail=str(detail or "done")[:100])
        except Exception as exc:
            fail_count += 1
            results.append(f"[NOT] {step_name} ({exc})")
            record_task(f"{label}:{step_name}", "Not Complete", detail=str(exc)[:100])

    # 1. Open apps (focus-first)
    for app_name in mode.get("apps", []):
        def _open(a=app_name):
            from actions.open_app import open_app
            return open_app({"app_name": a}, player=ui)
        _step(f"open {app_name}", _open)

    # 2. Open VS Code folders
    for fobj in mode.get("vscode_folders", []):
        fld = strip_path_quotes(fobj.get("folder", ""))
        rh = strip_path_quotes(fobj.get("root_hint", "")) or None
        def _open_vs(f=fld, r=rh):
            from actions.vscode_launcher import open_folder_in_vscode
            res = open_folder_in_vscode(f, root_hint=r, player=ui)
            if "couldn't find" in res.lower() or "failed" in res.lower() or "multiple" in res.lower():
                raise RuntimeError(res)
            return res
        _step(f"vscode {Path(fld).name if is_windows_abs_path(fld) else fld}", _open_vs)

    # 2b. Open Files / PDFs with default viewer
    for raw_file in mode.get("files", []):
        fp = strip_path_quotes(raw_file)
        if not fp:
            continue
        fname = Path(fp).name or fp
        def _open_file(target_path=fp, disp=fname):
            if not Path(target_path).is_file():
                raise FileNotFoundError(f"File not found: {target_path}")
            if sys.platform == "win32":
                os.startfile(target_path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target_path])
            else:
                subprocess.Popen(["xdg-open", target_path])
            return f"opened {disp}"
        _step(f"open file {fname}", _open_file)

    # 3. Brightness
    if mode.get("brightness") is not None:
        lvl = int(mode["brightness"])
        def _bri(l=lvl):
            from actions.computer_settings import set_brightness
            return set_brightness(l)["message"]
        _step(f"brightness {lvl}%", _bri)

    # 4. Pause media
    if mode.get("pause_media"):
        def _pause():
            from actions.computer_settings import media_play_pause
            return media_play_pause()
        _step("pause media", _pause)

    # 5. Close Notepad (Wrap Up)
    if mode.get("close_notepad"):
        def _close_np():
            from actions.computer_settings import close_notepad
            return close_notepad()
        _step("close notepad", _close_np)

    # 6. Clear non-pinned clipboard (Wrap Up)
    if mode.get("clear_unpinned_clipboard"):
        def _clr_clip():
            from memory.clipboard_history import clear_clipboard_history
            removed = clear_clipboard_history(keep_pinned=True)
            return f"cleared {removed} item(s)"
        _step("clear clipboard", _clr_clip)

    # 7. Ambient sound
    amb = mode.get("ambient_sound", "off")
    if amb and ambient_player is not None:
        def _amb(s=amb):
            if s == "off":
                ambient_player.stop()
                return "ambient stopped"
            return ambient_player.play(s)
        _step(f"ambient {amb}", _amb)

    # 8. Dynamic Island size
    imode = mode.get("island_mode", "")
    if imode and ui is not None and hasattr(ui, "set_island_mode"):
        def _isl(m=imode):
            return ui.set_island_mode(m)
        _step(f"island {imode}", _isl)

    summary = f"{label}: {ok_count} OK, {fail_count} failed"
    if results:
        summary += " (" + "; ".join(results) + ")"

    if ui is not None:
        if mode.get("toast_summary", True) and hasattr(ui, "show_island_toast"):
            try:
                ui.show_island_toast(f"{label} · {ok_count} OK")
            except Exception:
                pass
        if hasattr(ui, "write_log"):
            try:
                ui.write_log(f"SYS: [MODE] {summary}")
            except Exception:
                pass
        if hasattr(ui, "refresh_task_history"):
            try:
                ui.refresh_task_history()
            except Exception:
                pass

    return summary
