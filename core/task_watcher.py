"""
Multi-Step "Watch Until Done" Notifier for VISION.

Lightweight background watcher using `threading.Event().wait()` (near-zero CPU,
instant clean shutdown):
- `watch_folder_stable(folder_path, label, stable_seconds=10)`
- `watch_process_exit(process_name_or_pid, label)`
- `list_watches()` / `cancel_watch(watch_id)`

On completion, ALWAYS emits a Dynamic Island toast immediately AND triggers a
proactive voice announcement (speaking even when mic is muted, queuing only
while active PTT is held).
"""
from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import Any, Callable, Optional
import uuid


def _folder_signature(folder: Path) -> tuple[int, int]:
    """Return `(file_count, total_bytes)` for a folder snapshot."""
    count = 0
    total = 0
    if not folder.is_dir():
        return (0, 0)
    try:
        for entry in folder.rglob("*"):
            try:
                if entry.is_file():
                    count += 1
                    total += entry.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return (count, total)


def _is_process_running(target: str | int) -> bool:
    try:
        import psutil
    except Exception:
        return False

    if isinstance(target, int) or (isinstance(target, str) and target.strip().isdigit()):
        pid = int(target)
        return psutil.pid_exists(pid)

    needle = str(target).strip().lower()
    if not needle:
        return False
    for proc in psutil.process_iter(["name"]):
        try:
            pname = str(proc.info.get("name") or "").lower()
            if needle in pname:
                return True
        except Exception:
            continue
    return False


class TaskWatcher:
    """Thread-safe background watcher for folders and processes."""

    def __init__(
        self,
        on_complete: Optional[Callable[[str, str], None]] = None,
        logger: Optional[Callable[[str], None]] = None,
        poll_interval_s: float = 1.0,
    ) -> None:
        self._lock = threading.RLock()
        self._on_complete = on_complete
        self._logger = logger
        self._poll_interval_s = max(0.05, float(poll_interval_s))
        self._stop_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._watches: dict[str, dict[str, Any]] = {}

    def _log(self, msg: str) -> None:
        if self._logger:
            try:
                self._logger(msg)
            except Exception:
                pass
        else:
            print(msg)

    def watch_folder_stable(
        self,
        folder_path: str,
        label: str = "",
        stable_seconds: float = 10.0,
    ) -> dict[str, Any]:
        target = Path(str(folder_path).strip().strip('"').strip("'"))
        wid = uuid.uuid4().hex[:8]
        lbl = (label or f"folder {target.name}").strip()
        sig = _folder_signature(target)
        now = time.monotonic()
        entry: dict[str, Any] = {
            "id": wid,
            "kind": "folder_stable",
            "target": str(target),
            "label": lbl,
            "stable_seconds": max(0.1, float(stable_seconds)),
            "last_sig": sig,
            "stable_since": now,
            "created_ts": time.time(),
        }
        with self._lock:
            self._watches[wid] = entry
        self.start()
        self._log(f"[WATCHER] Watching folder '{lbl}' (stable={entry['stable_seconds']}s, id={wid})")
        return {"id": wid, "kind": "folder_stable", "label": lbl, "target": str(target)}

    def watch_process_exit(
        self,
        process_name_or_pid: str | int,
        label: str = "",
    ) -> dict[str, Any]:
        wid = uuid.uuid4().hex[:8]
        lbl = (label or f"process {process_name_or_pid}").strip()
        entry: dict[str, Any] = {
            "id": wid,
            "kind": "process_exit",
            "target": process_name_or_pid,
            "label": lbl,
            "created_ts": time.time(),
        }
        with self._lock:
            self._watches[wid] = entry
        self.start()
        self._log(f"[WATCHER] Watching process '{lbl}' (id={wid})")
        return {"id": wid, "kind": "process_exit", "label": lbl, "target": str(process_name_or_pid)}

    def list_watches(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "id": w["id"],
                    "kind": w["kind"],
                    "label": w["label"],
                    "target": str(w["target"]),
                }
                for w in self._watches.values()
            ]

    def cancel_watch(self, watch_id: str) -> bool:
        key = (watch_id or "").strip().lower()
        with self._lock:
            for wid in list(self._watches.keys()):
                if wid.lower() == key:
                    self._watches.pop(wid, None)
                    self._log(f"[WATCHER] Cancelled watch id={wid}")
                    return True
        return False

    def _poll_once(self) -> list[tuple[str, str]]:
        now = time.monotonic()
        done: list[tuple[str, str]] = []
        with self._lock:
            for wid, w in list(self._watches.items()):
                if w["kind"] == "folder_stable":
                    sig = _folder_signature(Path(w["target"]))
                    if sig != w["last_sig"]:
                        w["last_sig"] = sig
                        w["stable_since"] = now
                    elif (now - w["stable_since"]) >= w["stable_seconds"]:
                        done.append((w["label"], f"{w['label']} is done — folder has stabilized."))
                        self._watches.pop(wid, None)
                elif w["kind"] == "process_exit":
                    if not _is_process_running(w["target"]):
                        done.append((w["label"], f"{w['label']} has finished."))
                        self._watches.pop(wid, None)
        return done

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            finished = self._poll_once()
            for lbl, msg in finished:
                self._log(f"[WATCHER] Complete: {msg}")
                if self._on_complete:
                    try:
                        self._on_complete(lbl, msg)
                    except Exception as exc:
                        self._log(f"[WATCHER] on_complete error: {exc}")
            if self._stop_evt.wait(self._poll_interval_s):
                break

    def start(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return True
            self._stop_evt.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="vision-task-watcher",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_evt.set()
        t = self._thread
        self._thread = None
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=0.5)
