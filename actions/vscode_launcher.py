"""
100% voice-only VS Code folder launcher for VISION.

Maps spoken root hints (English & Tamil, e.g. 'desktop', 'documents', 'downloads',
'd drive', 'c drive') to real Windows directories and falls back to searching common
roots case-insensitively (direct child first, then 1-level nested, skipping heavy dirs).
Never asks the user to type a path.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Optional

from memory.task_history import record_task

_WIN_ABS_PATH_RE = re.compile(r"^[A-Za-z]:[\\/]")


def _strip_quotes(val: Optional[str]) -> str:
    txt = str(val or "").strip()
    while len(txt) >= 2 and ((txt[0] == '"' and txt[-1] == '"') or (txt[0] == "'" and txt[-1] == "'")):
        txt = txt[1:-1].strip()
    return txt

_SKIP_DIRS = {
    "node_modules",
    ".venv",
    "venv",
    ".git",
    "__pycache__",
    "appdata",
    "$recycle.bin",
    "system volume information",
    ".cache",
    "dist",
    "build",
}

_WIN_HIDE: dict[str, Any] = {}
if sys.platform == "win32":
    _WIN_HIDE = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}


def _user_home() -> Path:
    return Path(os.path.expanduser("~"))


def _resolve_root_map() -> dict[str, Path]:
    home = _user_home()
    roots: dict[str, Path] = {
        "desktop": home / "Desktop",
        "documents": home / "Documents",
        "downloads": home / "Downloads",
        "home": home,
        "user": home,
        "d": Path("D:\\"),
        "c": Path("C:\\"),
    }
    # Prefer OneDrive redirected Desktop / Documents if present and populated
    onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    if onedrive:
        od = Path(onedrive)
        if (od / "Desktop").is_dir():
            roots["desktop"] = od / "Desktop"
        if (od / "Documents").is_dir():
            roots["documents"] = od / "Documents"
    return roots


def _normalize_root_hint(root_hint: Optional[str]) -> Optional[Path]:
    raw = _strip_quotes(root_hint)
    if not raw:
        return None
    # Direct path passed programmatically (e.g. from Work Modes or tests)
    cand = Path(raw)
    if cand.is_dir() and ("\\" in raw or "/" in raw or cand.is_absolute()):
        return cand
    low = raw.lower()
    rmap = _resolve_root_map()
    if any(k in low for k in ("desktop", "டெஸ்க்டாப்", "desk top")):
        return rmap["desktop"]
    if any(k in low for k in ("document", "docs", "ஆவணம்", "டாக்குமெண்ட்")):
        return rmap["documents"]
    if any(k in low for k in ("download", "டவுன்லோட்")):
        return rmap["downloads"]
    if any(k in low for k in ("d drive", "d:", "d\\", "d/", "d டிரைவ்", "டி டிரைவ்")) or low == "d":
        return rmap["d"]
    if any(k in low for k in ("c drive", "c:", "c\\", "c/", "c டிரைவ்", "சி டிரைவ்")) or low == "c":
        return rmap["c"]
    if cand.is_dir():
        return cand
    return None


def _default_search_roots() -> list[Path]:
    rmap = _resolve_root_map()
    candidates = [
        rmap["desktop"],
        rmap["documents"],
        rmap["downloads"],
        Path("D:\\"),
        _user_home(),
    ]
    # Include OneDrive Desktop/Documents as well if different
    onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    if onedrive:
        od = Path(onedrive)
        candidates.extend([od / "Desktop", od / "Documents"])

    seen: set[str] = set()
    out: list[Path] = []
    for c in candidates:
        key = str(c).lower()
        if key not in seen and c.is_dir():
            seen.add(key)
            out.append(c)
    return out


def _clean_folder_query(folder_name: str) -> str:
    txt = _strip_quotes(folder_name)
    if _WIN_ABS_PATH_RE.match(txt):
        return txt
    for noise in (" folder", " project", " directory", " repo", " ஃபோல்டர்", "-a", " la"):
        if txt.lower().endswith(noise):
            txt = txt[: -len(noise)].strip()
    return txt


def _search_root_for_folder(root: Path, target_low: str) -> list[Path]:
    """Search direct children first, then 1-level nested subdirectories."""
    if not root.is_dir():
        return []
    direct: list[Path] = []
    nested_roots: list[Path] = []
    try:
        for entry in root.iterdir():
            try:
                if not entry.is_dir():
                    continue
                name_low = entry.name.lower()
                if name_low in _SKIP_DIRS:
                    continue
                if name_low == target_low:
                    direct.append(entry)
                else:
                    nested_roots.append(entry)
            except OSError:
                continue
    except OSError:
        return []

    if direct:
        return direct

    nested: list[Path] = []
    for sub in nested_roots:
        try:
            for entry in sub.iterdir():
                try:
                    if not entry.is_dir():
                        continue
                    name_low = entry.name.lower()
                    if name_low in _SKIP_DIRS:
                        continue
                    if name_low == target_low:
                        nested.append(entry)
                except OSError:
                    continue
        except OSError:
            continue
    return nested


def resolve_vscode_folder(
    folder_name: str,
    root_hint: Optional[str] = None,
    extra_roots: Optional[list[Path]] = None,
) -> dict[str, Any]:
    """Resolve a spoken folder name to a local directory path."""
    query = _clean_folder_query(folder_name)
    if not query:
        return {"path": None, "matches": [], "searched": [], "query": ""}

    # If the caller passed an absolute directory directly, accept it without searching
    if os.path.isdir(query):
        direct_path = Path(query)
        return {"path": direct_path, "matches": [direct_path], "searched": [str(direct_path.parent)], "query": query}
    direct_path = Path(query)
    if direct_path.is_absolute() and direct_path.is_dir():
        return {"path": direct_path, "matches": [direct_path], "searched": [str(direct_path.parent)], "query": query}

    target_low = query.lower()
    searched: list[str] = []
    all_matches: list[Path] = []
    seen_paths: set[str] = set()

    roots_to_check: list[Path] = []
    if extra_roots:
        roots_to_check.extend(Path(r) for r in extra_roots if Path(r).is_dir())
    hinted = _normalize_root_hint(root_hint)
    if hinted is not None and hinted.is_dir():
        roots_to_check.append(hinted)
    for r in _default_search_roots():
        if r not in roots_to_check:
            roots_to_check.append(r)

    # First check hinted/extra roots strictly; return immediately if matched uniquely
    priority_count = (len(extra_roots) if extra_roots else 0) + (1 if hinted is not None else 0)
    for idx, root in enumerate(roots_to_check):
        searched.append(str(root))
        found = _search_root_for_folder(root, target_low)
        for m in found:
            k = str(m.resolve()).lower()
            if k not in seen_paths:
                seen_paths.add(k)
                all_matches.append(m)
        if idx < priority_count and all_matches:
            return {
                "path": all_matches[0] if len(all_matches) == 1 else all_matches[0],
                "matches": all_matches,
                "searched": searched,
                "query": query,
            }

    return {
        "path": all_matches[0] if all_matches else None,
        "matches": all_matches,
        "searched": searched,
        "query": query,
    }


def _find_vscode_executable() -> Optional[str]:
    code_cli = shutil.which("code") or shutil.which("code.cmd")
    if code_cli:
        return code_cli
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code" / "Code.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Microsoft VS Code" / "Code.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft VS Code" / "Code.exe",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def _log(player: Any, msg: str) -> None:
    print(msg)
    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: {msg}")
        except Exception:
            pass


def open_folder_in_vscode(
    folder_name: str,
    root_hint: Optional[str] = None,
    player: Any = None,
    extra_roots: Optional[list[Path]] = None,
    dry_run: bool = False,
) -> str:
    """
    Resolve a spoken folder name (English or Tamil) and open it in VS Code.
    """
    resolved = resolve_vscode_folder(folder_name, root_hint=root_hint, extra_roots=extra_roots)
    query = resolved["query"]
    matches: list[Path] = resolved["matches"]

    if not query:
        msg = "Please tell me the folder name to open in VS Code."
        record_task("open_vscode_folder", "Not Complete", detail="empty folder name")
        return msg

    if not matches:
        hint_txt = f" in {root_hint}" if root_hint else ""
        msg = f"I couldn't find a folder named '{query}'{hint_txt}. I checked Desktop, Documents, Downloads, and D drive."
        _log(player, f"[VSCODE] Folder not found: '{query}' (hint={root_hint!r})")
        record_task("open_vscode_folder", "Not Complete", detail=f"not found: {query}")
        return msg

    if len(matches) > 1:
        preview = ", ".join(str(m) for m in matches[:3])
        msg = f"I found {len(matches)} folders named '{query}': {preview}. Please say which location to open."
        _log(player, f"[VSCODE] Multiple matches for '{query}': {preview}")
        record_task("open_vscode_folder", "Not Complete", detail=f"multiple matches: {query}")
        return msg

    target = matches[0]
    if dry_run:
        return f"Would open {target} in VS Code."

    exe = _find_vscode_executable()
    if not exe:
        msg = f"Found '{target}', but VS Code executable was not found on this system."
        _log(player, f"[VSCODE] Executable not found for {target}")
        record_task("open_vscode_folder", "Not Complete", detail="VS Code missing")
        return msg

    try:
        subprocess.Popen([exe, str(target)], **_WIN_HIDE)
        msg = f"Opened '{target.name}' from {target.parent} in VS Code."
        _log(player, f"[VSCODE] Opened {target}")
        record_task("open_vscode_folder", "Complete", detail=str(target))
        return msg
    except Exception as exc:
        msg = f"Failed to open '{target}' in VS Code: {exc}"
        _log(player, f"[VSCODE] Launch failed: {exc}")
        record_task("open_vscode_folder", "Not Complete", detail=str(exc))
        return msg
