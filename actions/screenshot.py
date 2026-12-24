"""
Timestamped PNG screenshot capture for VISION (fullscreen, monitor, or region).

Default save location: %USERPROFILE%\\OneDrive\\Pictures\\Screenshots (auto-created, fallback to ~/Pictures/Screenshots).
Configurable via `VISION_SCREENSHOT_DIR` env var or `screenshot_dir` in
`config/api_keys.json`, with safe fallbacks to ~/Pictures/Screenshots and
`<repo>/screenshots` if OneDrive is unavailable.
"""
from __future__ import annotations

from datetime import datetime
import io
import json
import os
from pathlib import Path
import platform
import re
import sys
from typing import Any, Optional

_OS = platform.system()
DEFAULT_ONEDRIVE_SCREENSHOTS = Path.home() / "OneDrive" / "Pictures" / "Screenshots"


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def _load_config_screenshot_dir() -> Optional[str]:
    try:
        cfg_path = _base_dir() / "config" / "api_keys.json"
        if cfg_path.is_file():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            val = (data.get("screenshot_dir") or "").strip()
            return val or None
    except Exception:
        pass
    return None


def resolve_screenshot_dir(override_dir: Optional[str | Path] = None) -> Path:
    """
    Resolve and create the target screenshot directory cleanly.

    Priority:
      1. Explicit `override_dir` argument
      2. `VISION_SCREENSHOT_DIR` environment variable
      3. `screenshot_dir` in `config/api_keys.json`
      4. `~/OneDrive/Pictures/Screenshots` (on Windows)
      5. `~/OneDrive/Pictures/Screenshots` -> `~/Pictures/Screenshots` -> `<repo>/screenshots`
    """
    candidates: list[Path] = []
    if override_dir:
        candidates.append(Path(os.path.expandvars(str(override_dir))).expanduser())

    env_dir = (os.environ.get("VISION_SCREENSHOT_DIR") or "").strip()
    if env_dir:
        candidates.append(Path(os.path.expandvars(env_dir)).expanduser())

    cfg_dir = _load_config_screenshot_dir()
    if cfg_dir:
        candidates.append(Path(os.path.expandvars(cfg_dir)).expanduser())

    if _OS == "Windows":
        candidates.append(DEFAULT_ONEDRIVE_SCREENSHOTS)
        candidates.append(Path.home() / "OneDrive" / "Pictures" / "Screenshots")

    candidates.append(Path.home() / "Pictures" / "Screenshots")
    candidates.append(_base_dir() / "screenshots")

    for cand in candidates:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            if cand.is_dir():
                return cand
        except Exception:
            continue

    fallback = _base_dir() / "screenshots"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _sanitize_filename(name: Optional[str]) -> str:
    if name:
        clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).name).strip(" .")
        if clean:
            if not clean.lower().endswith(".png"):
                clean += ".png"
            return clean
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    return f"VISION_Screenshot_{ts}.png"


def _unique_target(directory: Path, filename: str) -> Path:
    dest = directory / filename
    if not dest.exists():
        return dest
    stem, suffix = dest.stem, dest.suffix
    idx = 1
    while dest.exists():
        dest = directory / f"{stem}_{idx}{suffix}"
        idx += 1
    return dest


def _parse_region(
    region: Optional[tuple[int, int, int, int] | list[int] | dict[str, int]] = None,
    x: Optional[int] = None,
    y: Optional[int] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> Optional[dict[str, int]]:
    if isinstance(region, dict):
        left = int(region.get("left", region.get("x", 0)))
        top = int(region.get("top", region.get("y", 0)))
        w = int(region.get("width", region.get("w", 0)))
        h = int(region.get("height", region.get("h", 0)))
        if w > 0 and h > 0:
            return {"left": left, "top": top, "width": w, "height": h}
    elif isinstance(region, (tuple, list)) and len(region) == 4:
        left, top, w, h = (int(v) for v in region)
        if w > 0 and h > 0:
            return {"left": left, "top": top, "width": w, "height": h}

    if x is not None and y is not None and width is not None and height is not None:
        w, h = int(width), int(height)
        if w > 0 and h > 0:
            return {"left": int(x), "top": int(y), "width": w, "height": h}
    return None


def _capture_with_mss(
    mode: str,
    monitor: int,
    reg_box: Optional[dict[str, int]],
    out_path: Path,
) -> tuple[int, int, bytes]:
    import mss
    import mss.tools

    with mss.mss() as sct:
        monitors = sct.monitors
        if mode == "region":
            if not reg_box:
                raise ValueError("Region mode requires positive (x, y, width, height).")
            target = reg_box
        elif mode == "monitor":
            idx = max(0, int(monitor))
            if idx >= len(monitors):
                idx = 1 if len(monitors) > 1 else 0
            target = monitors[idx]
        else:  # fullscreen: primary display by default, or combined if monitor == 0
            if int(monitor) == 0:
                target = monitors[0]
            else:
                target = monitors[1] if len(monitors) > 1 else monitors[0]

        shot = sct.grab(target)
        png_bytes = mss.tools.to_png(shot.rgb, shot.size)
        out_path.write_bytes(png_bytes)
        return int(shot.width), int(shot.height), png_bytes


def _capture_with_fallback(
    mode: str,
    reg_box: Optional[dict[str, int]],
    out_path: Path,
) -> tuple[int, int, bytes]:
    bbox = None
    if mode == "region" and reg_box:
        bbox = (
            reg_box["left"],
            reg_box["top"],
            reg_box["left"] + reg_box["width"],
            reg_box["top"] + reg_box["height"],
        )

    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(bbox=bbox, all_screens=(mode == "fullscreen"))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        data = buf.getvalue()
        out_path.write_bytes(data)
        return img.width, img.height, data
    except Exception:
        import pyautogui

        if reg_box and mode == "region":
            img = pyautogui.screenshot(
                region=(reg_box["left"], reg_box["top"], reg_box["width"], reg_box["height"])
            )
        else:
            img = pyautogui.screenshot()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        data = buf.getvalue()
        out_path.write_bytes(data)
        return img.width, img.height, data


def _notify_ui_preview(player: Any, png_bytes: bytes) -> None:
    if not player or not png_bytes:
        return
    if hasattr(player, "show_camera_frame"):
        try:
            from PIL import Image

            img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
            img.thumbnail((640, 360), Image.BILINEAR)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            player.show_camera_frame(buf.getvalue())
            return
        except Exception:
            pass
        try:
            player.show_camera_frame(png_bytes)
        except Exception:
            pass


def capture_screenshot(
    mode: str = "fullscreen",
    monitor: int = 1,
    region: Optional[tuple[int, int, int, int] | list[int] | dict[str, int]] = None,
    x: Optional[int] = None,
    y: Optional[int] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
    save_dir: Optional[str | Path] = None,
    filename: Optional[str] = None,
    player: Any = None,
    show_preview: bool = True,
) -> dict[str, Any]:
    """
    Capture a timestamped PNG screenshot in 'fullscreen', 'monitor', or 'region' mode.

    Returns dict with keys: `ok`, `path`, `mode`, `width`, `height`, `message`.
    Never raises an unhandled exception.
    """
    norm_mode = (mode or "fullscreen").strip().lower()
    if norm_mode in ("full", "full_screen", "screen"):
        norm_mode = "fullscreen"
    elif norm_mode not in ("fullscreen", "monitor", "region"):
        norm_mode = "fullscreen"

    reg_box = _parse_region(region=region, x=x, y=y, width=width, height=height)
    if norm_mode == "region" and reg_box is None:
        msg = "Region screenshot requires valid x, y, width, and height (> 0)."
        print(f"[SCREENSHOT] ERROR {msg}")
        if player:
            try:
                player.write_log(f"ERR: {msg}")
            except Exception:
                pass
        return {"ok": False, "path": "", "mode": norm_mode, "width": 0, "height": 0, "message": msg}

    try:
        out_dir = resolve_screenshot_dir(save_dir)
        out_path = _unique_target(out_dir, _sanitize_filename(filename))

        try:
            w, h, raw_png = _capture_with_mss(norm_mode, monitor, reg_box, out_path)
        except Exception:
            w, h, raw_png = _capture_with_fallback(norm_mode, reg_box, out_path)

        msg = f"Screenshot saved ({w}x{h}): {out_path}"
        print(f"[SCREENSHOT] {msg}")
        if player:
            try:
                player.write_log(f"[Screenshot] Saved: {out_path.name} -> {out_path.parent}")
            except Exception:
                pass
            if show_preview:
                _notify_ui_preview(player, raw_png)

        return {
            "ok":      True,
            "path":    str(out_path),
            "mode":    norm_mode,
            "width":   w,
            "height":  h,
            "message": msg,
        }
    except Exception as exc:
        msg = f"Screenshot capture failed: {exc}"
        print(f"[SCREENSHOT] ERROR {msg}")
        if player:
            try:
                player.write_log(f"ERR: {msg}")
            except Exception:
                pass
        return {"ok": False, "path": "", "mode": norm_mode, "width": 0, "height": 0, "message": msg}


def screenshot_action(
    parameters: Optional[dict[str, Any]] = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """Tool entrypoint for `capture_screenshot`."""
    params = parameters or {}
    res = capture_screenshot(
        mode=str(params.get("mode", "fullscreen")),
        monitor=int(params.get("monitor", 1) or 1),
        region=params.get("region"),
        x=params.get("x"),
        y=params.get("y"),
        width=params.get("width"),
        height=params.get("height"),
        save_dir=params.get("save_dir"),
        filename=params.get("filename"),
        player=player,
        show_preview=bool(params.get("show_preview", True)),
    )
    return res["message"]
