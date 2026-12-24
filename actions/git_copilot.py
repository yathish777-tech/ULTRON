"""
Git & Project Co-Pilot for VISION.

Runs read-only `git` commands (`status`, `diff_stat`, `recent_commits`, `branch`)
silently with `CREATE_NO_WINDOW` and summarizes results cleanly for voice output.
Resolves `repo_path` in order: explicit arg -> active VS Code/terminal workspace
if detectable -> default `D:\\VISION\\VISION`.
"""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Optional

from memory.task_history import record_task

DEFAULT_REPO_PATH = Path(r"D:\VISION\VISION")
VALID_ACTIONS: tuple[str, ...] = ("status", "diff_stat", "recent_commits", "branch")
_WIN_HIDE: dict[str, Any] = (
    {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    if sys.platform == "win32"
    else {}
)


def _find_git_root(candidate: Path) -> Optional[Path]:
    try:
        cur = candidate.resolve()
    except Exception:
        cur = candidate
    for p in (cur, *cur.parents):
        if (p / ".git").exists():
            return p
    return None


def _detect_active_repo_from_window() -> Optional[Path]:
    """Best-effort detection of a git repo from the active window title."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int

        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return None
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = (buf.value or "").strip()

        # Look for an explicit Windows path embedded in terminal / editor titles
        m = re.search(r"([A-Za-z]:\\[^<>:\"|?*]+)", title)
        if m:
            p = Path(m.group(1).strip())
            if p.exists():
                root = _find_git_root(p if p.is_dir() else p.parent)
                if root:
                    return root

        # VS Code window titles end with " - <workspace> - Visual Studio Code"
        if "visual studio code" in title.lower():
            parts = [s.strip() for s in title.split(" - ")]
            if len(parts) >= 2:
                ws = parts[-2]
                if ws.lower() == "vision" and DEFAULT_REPO_PATH.is_dir():
                    return DEFAULT_REPO_PATH
    except Exception:
        pass
    return None


def resolve_repo_path(repo_path: Optional[str] = None) -> Optional[Path]:
    if repo_path:
        raw = str(repo_path).strip().strip('"').strip("'")
        if raw:
            p = Path(raw)
            if p.is_dir():
                return _find_git_root(p) or p
            return None
    detected = _detect_active_repo_from_window()
    if detected and detected.is_dir():
        return detected
    if DEFAULT_REPO_PATH.is_dir():
        return DEFAULT_REPO_PATH
    cwd_root = _find_git_root(Path.cwd())
    return cwd_root


def _run_git(repo: Path, args: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        **_WIN_HIDE,
    )
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def git_repo_status(
    repo_path: Optional[str] = None,
    action: str = "status",
    player: Any = None,
) -> str:
    """
    Inspect a Git repository read-only and return a concise voice-friendly summary.
    Supported actions: status, diff_stat, recent_commits, branch.
    """
    act = (action or "status").strip().lower().replace("-", "_").replace(" ", "_")
    if act not in VALID_ACTIONS:
        msg = f"Unsupported git_copilot action '{action}'. Use: {', '.join(VALID_ACTIONS)}."
        record_task("git_copilot", "Not Complete", detail=f"bad action: {action}")
        return msg

    repo = resolve_repo_path(repo_path)
    if repo is None:
        msg = f"Could not find a Git repository at '{repo_path or DEFAULT_REPO_PATH}'."
        record_task("git_copilot", "Not Complete", detail="repo not found")
        return msg

    try:
        rc_br, br_out, br_err = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
        if rc_br != 0:
            msg = f"'{repo}' is not a valid Git repository ({br_err or 'git error'})."
            record_task("git_copilot", "Not Complete", detail=msg[:100])
            return msg
        branch = br_out or "detached HEAD"

        if act == "branch":
            rc, out, _ = _run_git(repo, ["branch", "--no-color"])
            branches = [ln.strip().lstrip("* ").strip() for ln in out.splitlines() if ln.strip()]
            msg = f"You are on branch '{branch}' in {repo.name}. Branches: {', '.join(branches[:6])}."
        elif act == "diff_stat":
            rc, out, _ = _run_git(repo, ["diff", "--stat"])
            if not out:
                msg = f"Branch '{branch}' in {repo.name} has no unstaged diff changes."
            else:
                lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
                summary_line = lines[-1] if lines else ""
                file_names = [ln.split("|", 1)[0].strip() for ln in lines[:-1][:5]]
                files_txt = f" Files: {', '.join(file_names)}." if file_names else ""
                msg = f"Diff stat on '{branch}' ({repo.name}): {summary_line}.{files_txt}"
        elif act == "recent_commits":
            rc, out, _ = _run_git(repo, ["log", "-n", "5", "--pretty=format:%h %s"])
            commits = [ln.strip() for ln in out.splitlines() if ln.strip()]
            if not commits:
                msg = f"No commits found on branch '{branch}'."
            else:
                msg = f"Recent commits on '{branch}': " + "; ".join(commits[:5]) + "."
        else:
            # status
            rc_s, s_out, _ = _run_git(repo, ["status", "--short"])
            rc_l, l_out, _ = _run_git(repo, ["log", "-n", "1", "--pretty=format:%h %s"])
            entries = [ln for ln in s_out.splitlines() if ln.strip()]
            modified = [ln[2:].strip() for ln in entries if not ln.lstrip().startswith("??")]
            untracked = [ln[2:].strip() for ln in entries if ln.lstrip().startswith("??")]
            if not entries:
                msg = f"Branch '{branch}' in {repo.name} is clean."
            else:
                preview = (modified + untracked)[:5]
                msg = (
                    f"Branch '{branch}' in {repo.name} has {len(modified)} modified and "
                    f"{len(untracked)} untracked file(s): {', '.join(preview)}."
                )
            if l_out:
                msg += f" Latest commit: {l_out}."

        if player is not None and hasattr(player, "write_log"):
            try:
                player.write_log(f"SYS: [GIT] ({repo.name}/{act}) {msg}")
            except Exception:
                pass
        record_task("git_copilot", "Complete", detail=f"{repo.name}:{act} on {branch}")
        return msg
    except subprocess.TimeoutExpired:
        msg = f"Git command timed out in {repo}."
        record_task("git_copilot", "Not Complete", detail="git timeout")
        return msg
    except Exception as exc:
        msg = f"Git check failed: {exc}"
        record_task("git_copilot", "Not Complete", detail=str(exc)[:100])
        return msg
