"""
Instant real-time WhatsApp message monitor plugin for VISION.

Dual detection strategy:
1. Primary (`toast_listener`): Windows WinRT UserNotificationListener via `winsdk`
   — detects incoming WhatsApp Desktop toasts even when minimized or unfocused.
2. Fallback (`uia_unread_fallback`): Scans the WhatsApp Desktop window via
   `find_existing_app_hwnd("whatsapp")` + `uiautomation.ControlFromHandle(hwnd)`
   for unread indicators without stealing foreground focus.

Defaults:
- Poll interval: 1.0s (lightweight, instant exit via threading.Event)
- Notify-only (`auto_reply=False`)
- Deduplicates `(sender, normalized_message)` within a 15s time window so reused
  `notif_id`s with new messages report immediately, and repeated short replies
  ("Ok", "Hi") report again after the cooldown window.
- Announces incoming messages aloud even when the microphone is muted; queues
  spoken alerts only during active PTT speech (or busy/failed dispatch) with
  retry/flush right after PTT ends.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import json
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Optional
import unicodedata

try:
    from google import genai

    _GENAI_AVAILABLE = True
except ImportError:
    _GENAI_AVAILABLE = False

sys.path.append(str(Path(__file__).resolve().parent.parent))
try:
    from actions.open_app import find_existing_app_hwnd
except ImportError:
    find_existing_app_hwnd = None  # type: ignore

try:
    from actions.send_message import _send_whatsapp
except ImportError:
    _send_whatsapp = None

try:
    from winsdk.windows.ui.notifications import NotificationKinds
    from winsdk.windows.ui.notifications.management import UserNotificationListener

    _WINSDK_AVAILABLE = True
except ImportError:
    _WINSDK_AVAILABLE = False

try:
    import uiautomation as auto  # type: ignore

    _UIA_AVAILABLE = True
except ImportError:
    auto = None  # type: ignore
    _UIA_AVAILABLE = False

DEFAULT_INTERVAL_SECONDS = 1.0
_DEDUPE_WINDOW_S = 15.0
_MAX_SEEN_KEYS = 200
_MAX_PENDING_ANNOUNCEMENTS = 20
_DIAG_THROTTLE_S = 30.0
_TOAST_RETRY_S = 60.0
_UNREAD_RE = re.compile(r"\b(\d+)\s+unread\s+message", re.IGNORECASE)

PLUGIN = {
    "name": "whatsapp_monitor",
    "description": (
        "Turn on or off instant real-time WhatsApp new message monitoring. "
        "Detects incoming WhatsApp messages via Windows Toast notifications (or UIA unread "
        "fallback), immediately displays a Dynamic Island toast, and announces who sent it "
        "without interrupting active PTT speech. Notify-only by default (auto_reply=False)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "status": {
                "type": "STRING",
                "description": "'on' to start monitoring, 'off' to stop monitoring, or 'status'.",
            },
            "interval_seconds": {
                "type": "NUMBER",
                "description": "Optional polling interval in seconds (default 1.0s).",
            },
            "auto_reply": {
                "type": "BOOLEAN",
                "description": "Optional: True to auto-reply with AI (default False).",
            },
        },
        "required": ["status"],
    },
}

_monitor_thread: Optional[threading.Thread] = None
_stop_event = threading.Event()
_monitoring_active = False
_active_mode = "inactive"
_current_interval_s = DEFAULT_INTERVAL_SECONDS
_state_lock = threading.Lock()
_seen_keys: OrderedDict[tuple[str, str], float] = OrderedDict()
_active_toast_by_id: dict[Any, tuple[str, str]] = {}
_pending_announcements: list[tuple[str, str]] = []
_last_diag_ts: dict[str, float] = {}


def _reset_dedupe_cache() -> None:
    with _state_lock:
        _seen_keys.clear()
        _active_toast_by_id.clear()
        _pending_announcements.clear()
        _last_diag_ts.clear()


def _clean_for_speech(text: str) -> str:
    """
    Sanitize text for spoken TTS / Gemini Live:
    - Converts Unicode Mathematical Bold/Italic letters (e.g. '𝐊𝐈𝐒𝐇𝐀𝐍𝐓𝐇') to plain ASCII ('KISHANTH') via NFKD.
    - Strips emojis, variation selectors, combining marks, and non-spoken symbol characters.
    - Collapses extra whitespace.
    """
    raw = unicodedata.normalize("NFKD", str(text or ""))
    out_chars: list[str] = []
    for ch in raw:
        cat = unicodedata.category(ch)
        if cat.startswith(("L", "N")) or ch.isspace() or ch in ".,!?'-:":
            out_chars.append(ch)
    cleaned = re.sub(r"\s+", " ", "".join(out_chars)).strip(" ,-:")
    return cleaned


def _diag_log(tag: str, msg: str, throttle_s: float = _DIAG_THROTTLE_S) -> None:
    now = time.monotonic()
    with _state_lock:
        prev = _last_diag_ts.get(tag, -1e9)
        if now - prev < throttle_s:
            return
        _last_diag_ts[tag] = now
    print(msg)


def _normalize_text(val: str, limit: int = 120) -> str:
    return re.sub(r"\s+", " ", (val or "")).strip().lower()[:limit]


def _parse_toast_texts(texts: list[str]) -> tuple[str, str]:
    """
    Parse all AdaptiveText elements from a WhatsApp toast notification cleanly.
    Handles 1-line, 2-line, multi-line, and group messages (e.g. 'Project: Faahhh').
    """
    cleaned = [re.sub(r"\s+", " ", str(t)).strip() for t in (texts or []) if str(t or "").strip()]
    if not cleaned:
        return "", ""
    # Skip generic leading app label when real sender + body follow
    if cleaned[0].lower() == "whatsapp" and len(cleaned) >= 2:
        cleaned = cleaned[1:]
    if len(cleaned) == 1:
        line = cleaned[0]
        if ":" in line:
            head, tail = line.split(":", 1)
            if head.strip() and tail.strip():
                return head.strip()[:64], tail.strip()[:200]
        return line[:64], ""
    sender = cleaned[0][:64]
    message = " - ".join(cleaned[1:])[:200]
    return sender, message


def sync_active_toast_ids(active_ids: set[Any]) -> None:
    """
    Prune `_active_toast_by_id` to only notification IDs currently sitting in
    Windows Notification Center so dismissed toasts clear naturally while
    persistent unread toasts are never re-reported every 15s.
    """
    with _state_lock:
        stale = [nid for nid in _active_toast_by_id if nid not in active_ids]
        for nid in stale:
            _active_toast_by_id.pop(nid, None)


def should_report_message(
    sender: str,
    message: str = "",
    notif_id: Any = None,
    window_s: float = _DEDUPE_WINDOW_S,
) -> bool:
    """
    Hybrid deduplication helper:
    1. If `notif_id` is currently tracked as an active toast in Notification Center
       and its `(sender, normalized_message)` has NOT changed, suppress forever
       until the toast is dismissed or its text updates.
    2. If the same `notif_id` updates with a NEW message body, report immediately.
    3. For new `notif_id`s (or UIA fallback where `notif_id is None`), deduplicate
       `(sender, normalized_message)` within `window_s` (default 15s).
    """
    s_norm = _normalize_text(sender, limit=64)
    m_norm = _normalize_text(message, limit=120)
    if not s_norm:
        return False
    now = time.monotonic()
    content_key = (s_norm, m_norm)
    with _state_lock:
        if notif_id is not None:
            prev_sig = _active_toast_by_id.get(notif_id)
            if prev_sig == content_key:
                return False
            # New notif_id or updated message body on the same notif_id
            _active_toast_by_id[notif_id] = content_key
            if prev_sig is not None:
                # Explicitly updated grouped toast -> bypass 15s window & report immediately
                _seen_keys[content_key] = now
                _seen_keys.move_to_end(content_key)
                return True

        # Prune expired entries so cache stays fresh and bounded
        expired = [k for k, ts in _seen_keys.items() if (now - ts) >= window_s]
        for k in expired:
            _seen_keys.pop(k, None)
        last_ts = _seen_keys.get(content_key)
        if last_ts is not None and (now - last_ts) < window_s:
            return False
        _seen_keys[content_key] = now
        _seen_keys.move_to_end(content_key)
        while len(_seen_keys) > _MAX_SEEN_KEYS:
            _seen_keys.popitem(last=False)
    return True


def _assistant_and_owner_names() -> tuple[str, str]:
    try:
        from memory.config_manager import get_assistant_name, get_owner_name

        return get_assistant_name() or "VISION", get_owner_name() or "User"
    except Exception:
        return "VISION", "User"


def _owner_name() -> str:
    return _assistant_and_owner_names()[1]


def _generate_dynamic_reply(sender: str, message: str) -> str:
    assistant_name, owner = _assistant_and_owner_names()
    fallback = (
        f"I am {assistant_name}, {owner}'s personal AI Assistant, "
        f"he is busy right now, he will contact you later."
    )
    if not _GENAI_AVAILABLE:
        return fallback

    try:
        config_path = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        api_key = cfg.get("gemini_api_key")
        if not api_key:
            raise ValueError("No Gemini API Key found.")

        client = genai.Client(api_key=api_key)
        prompt = (
            f"You are {assistant_name}, {owner}'s personal AI Assistant. {owner} is currently busy right now. "
            f"You received a WhatsApp message from '{sender}' which says: '{message}'. "
            f"Reply in concise third-person assistant format in English, starting with: "
            f"\"I am {assistant_name}, {owner}'s personal AI Assistant, he is busy right now, he will contact you later.\" "
            f"NEVER use first-person phrasing like \"I'm busy right now... - Your Vision Personal Assistant\". "
            f"Keep it to 1 sentence."
        )
        response = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
        text = (response.text or "").strip()
        if not text or "your vision personal assistant" in text.lower():
            return fallback
        return text
    except Exception as exc:
        print(f"[WhatsApp Monitor] AI generation failed: {exc}")
        return fallback


async def _check_toast_access() -> tuple[bool, str]:
    if not _WINSDK_AVAILABLE:
        return False, "winsdk not installed"
    try:
        listener = UserNotificationListener.current
        access = await listener.request_access_async()
        if access == 1:
            return True, "granted"
        return False, f"notification access denied (status={access})"
    except Exception as exc:
        return False, f"toast listener error: {exc}"


async def _get_whatsapp_toast_notifications() -> list[dict[str, Any]]:
    if not _WINSDK_AVAILABLE:
        return []
    listener = UserNotificationListener.current
    notifs = await listener.get_notifications_async(NotificationKinds.TOAST)
    results: list[dict[str, Any]] = []
    for n in notifs:
        try:
            app_name = n.app_info.display_info.display_name or ""
            app_id = getattr(n.app_info, "app_user_model_id", "") or ""
            if "whatsapp" not in app_name.lower() and "whatsapp" not in app_id.lower():
                continue
            texts = [t.text for b in n.notification.visual.bindings for t in b.get_text_elements()]
            sender, message = _parse_toast_texts(texts)
            if sender:
                results.append({
                    "id": n.id,
                    "sender": sender,
                    "message": message,
                })
            else:
                _diag_log("toast_empty_text", f"[WA_MONITOR] Skipped WhatsApp toast id={n.id} with empty text elements.")
        except Exception as exc:
            _diag_log("toast_parse_err", f"[WA_MONITOR] Toast parse warning: {exc}")
    return results


def _scan_uia_unread_senders() -> list[dict[str, Any]]:
    """
    Secondary fallback: scan WhatsApp Desktop window via UIA for unread badges
    without stealing foreground focus.
    """
    if not _UIA_AVAILABLE or find_existing_app_hwnd is None:
        return []
    hwnd = find_existing_app_hwnd("whatsapp")
    if not hwnd:
        return []
    results: list[dict[str, Any]] = []
    try:
        win = auto.ControlFromHandle(hwnd)
        if win is None:
            return []
        for ctrl, _depth in auto.WalkControl(win, includeTop=False, maxDepth=14):
            ctype = getattr(ctrl, "ControlTypeName", "")
            if ctype not in ("ListItemControl", "TextControl", "GroupControl"):
                continue
            name = (getattr(ctrl, "Name", "") or "").strip()
            if not name:
                continue
            if "unread" in name.lower() and _UNREAD_RE.search(name):
                # Extract sender label before the unread count phrase
                sender = _UNREAD_RE.split(name)[0].strip(" ,.-:")
                if sender:
                    results.append({"id": None, "sender": sender[:48], "message": name[:80]})
    except Exception as exc:
        print(f"[WhatsApp Monitor] UIA unread scan error: {exc}")
    return results


def _is_ptt_active(player) -> bool:
    if player is None:
        return False
    win = getattr(player, "_win", None)
    return bool(getattr(win, "_ptt_active", False))


def _is_muted(player) -> bool:
    return bool(getattr(player, "muted", False)) if player is not None else False


def _queue_announcement(sender: str, spoken: str) -> None:
    with _state_lock:
        if _pending_announcements and _pending_announcements[-1] == (sender, spoken):
            return
        _pending_announcements.append((sender, spoken))
        if len(_pending_announcements) > _MAX_PENDING_ANNOUNCEMENTS:
            del _pending_announcements[: len(_pending_announcements) - _MAX_PENDING_ANNOUNCEMENTS]


def _deliver_report(player, sender: str, message: str, auto_reply: bool = False) -> None:
    short_preview = (message[:60] + "...") if len(message) > 60 else message
    toast_text = f"New WhatsApp message from {sender}"
    log_text = f"{toast_text}: {short_preview}" if short_preview else toast_text

    print(f"[WA_MONITOR] Reported new message from {sender}")
    print(f"[WhatsApp Monitor] {log_text}")
    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"VISION: {log_text}")
            player.write_log(f"SYS: [WA_MONITOR] Reported new message from {sender}")
        except Exception:
            pass
    # Dynamic Island toast ALWAYS fires immediately (regardless of mute or PTT)
    if player is not None and hasattr(player, "show_island_toast"):
        try:
            player.show_island_toast(toast_text)
        except Exception:
            pass

    speech_sender = _clean_for_speech(sender) or "someone"
    owner = _owner_name()
    spoken = f"New message from {speech_sender} on WhatsApp, {owner}."
    if _is_ptt_active(player):
        _queue_announcement(speech_sender, spoken)
        _diag_log(
            "queued_spoken",
            f"[WA_MONITOR] Queued spoken alert for {speech_sender} (ptt_active=True).",
            throttle_s=3.0,
        )
    elif not _speak_announcement(player, spoken):
        _queue_announcement(speech_sender, spoken)

    if auto_reply and _send_whatsapp:
        reply_text = _generate_dynamic_reply(sender, message)
        _send_whatsapp(sender, reply_text)
        if player is not None and hasattr(player, "write_log"):
            try:
                player.write_log(f"SYS: [WhatsApp Monitor] Auto-replied to {sender}.")
            except Exception:
                pass


def _speak_announcement(player, text: str) -> bool:
    clean_text = _clean_for_speech(text) or text
    mic_muted = _is_muted(player)
    msg = f"[WA_MONITOR] Speaking announcement (mic_muted={mic_muted}): {clean_text}"
    print(msg)
    if player is None:
        return True
    if hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: {msg}")
        except Exception:
            pass
    say_fn = getattr(player, "request_say", None)
    if not callable(say_fn):
        print("[WA_MONITOR] ERROR: player.request_say is not available.")
        return False
    try:
        prompt = f"Say aloud briefly right now in English (do not call any tool): {clean_text}"
        res = say_fn(prompt)
        if res is False:
            print("[WA_MONITOR] request_say returned False (busy/offline); queued for retry.")
            return False
        return True
    except Exception as exc:
        print(f"[WA_MONITOR] ERROR spoken announcement failed: {exc}")
        return False


def _flush_pending_announcements(player) -> None:
    if _is_ptt_active(player):
        return
    with _state_lock:
        if not _pending_announcements:
            return
        queued = list(_pending_announcements)
        _pending_announcements.clear()
    remaining: list[tuple[str, str]] = []
    for idx, (sender, spoken) in enumerate(queued):
        if _is_ptt_active(player):
            remaining.extend(queued[idx:])
            break
        if not _speak_announcement(player, spoken):
            remaining.extend(queued[idx:])
            break
    if remaining:
        with _state_lock:
            _pending_announcements[:0] = remaining
            if len(_pending_announcements) > _MAX_PENDING_ANNOUNCEMENTS:
                del _pending_announcements[:-_MAX_PENDING_ANNOUNCEMENTS]


def _whatsapp_monitor_loop(
    player,
    interval_s: float = DEFAULT_INTERVAL_SECONDS,
    auto_reply: bool = False,
) -> None:
    global _monitoring_active, _active_mode

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        use_toast = False
        toast_ok, toast_detail = loop.run_until_complete(_check_toast_access())
        print(f"[WA_MONITOR] Toast listener access={toast_detail}")
        if player is not None and hasattr(player, "write_log"):
            try:
                player.write_log(f"SYS: [WA_MONITOR] Toast listener access={toast_detail}")
            except Exception:
                pass

        if toast_ok:
            use_toast = True
            _active_mode = "toast_listener"
        elif _UIA_AVAILABLE and find_existing_app_hwnd is not None:
            _active_mode = "uia_unread_fallback"
            print(f"[WhatsApp Monitor] Toast listener unavailable ({toast_detail}); using uia_unread_fallback.")
        else:
            _active_mode = "unavailable"
            print(f"[WhatsApp Monitor] Unavailable — toast: {toast_detail}; UIA: {_UIA_AVAILABLE}.")

        print(f"[WA_MONITOR] Always-on monitoring started (mode={_active_mode}, interval={interval_s:.1f}s)")
        if player is not None and hasattr(player, "write_log"):
            try:
                player.write_log(
                    f"SYS: [WA_MONITOR] Always-on monitoring started (mode={_active_mode}, interval={interval_s:.1f}s)"
                )
            except Exception:
                pass

        last_toast_retry = time.monotonic()
        while _monitoring_active and not _stop_event.is_set():
            _flush_pending_announcements(player)
            try:
                # Periodically re-check toast listener if we fell back to UIA
                if not use_toast and _WINSDK_AVAILABLE and (time.monotonic() - last_toast_retry) >= _TOAST_RETRY_S:
                    last_toast_retry = time.monotonic()
                    retry_ok, retry_detail = loop.run_until_complete(_check_toast_access())
                    if retry_ok:
                        use_toast = True
                        _active_mode = "toast_listener"
                        print(f"[WA_MONITOR] Toast listener restored (access={retry_detail}); switched back to toast_listener.")

                items: list[dict[str, Any]] = []
                if use_toast:
                    items = loop.run_until_complete(_get_whatsapp_toast_notifications())
                    sync_active_toast_ids({n.get("id") for n in items if n.get("id") is not None})
                elif _active_mode == "uia_unread_fallback":
                    items = _scan_uia_unread_senders()

                if not items:
                    _diag_log("empty_poll", f"[WA_MONITOR] Poll active (mode={_active_mode}, 0 WhatsApp items).")

                for notif in items:
                    sender = str(notif.get("sender", "")).strip()
                    msg = str(notif.get("message", "")).strip()
                    if should_report_message(sender, msg, notif_id=notif.get("id")):
                        _deliver_report(player, sender, msg, auto_reply=auto_reply)
            except Exception as exc:
                _diag_log("poll_err", f"[WA_MONITOR] Check error ({_active_mode}): {exc}", throttle_s=10.0)
                if use_toast and _UIA_AVAILABLE and find_existing_app_hwnd is not None:
                    use_toast = False
                    _active_mode = "uia_unread_fallback"
                    last_toast_retry = time.monotonic()
                    print(f"[WA_MONITOR] Switching to uia_unread_fallback after toast error: {exc}")

            if _stop_event.wait(interval_s):
                break
    finally:
        loop.close()
        _monitoring_active = False
        _active_mode = "inactive"
        print("[WhatsApp Monitor] Stopped cleanly.")


def start_monitoring(
    player=None,
    interval_s: float = DEFAULT_INTERVAL_SECONDS,
    auto_reply: bool = False,
) -> bool:
    """Start the real-time WhatsApp message monitor background thread."""
    global _monitor_thread, _monitoring_active, _current_interval_s
    if _monitoring_active:
        return False
    interval_clamped = max(1.0, float(interval_s))
    _current_interval_s = interval_clamped
    _stop_event.clear()
    _monitoring_active = True
    _monitor_thread = threading.Thread(
        target=_whatsapp_monitor_loop,
        args=(player, interval_clamped, bool(auto_reply)),
        name="vision-wa-monitor",
        daemon=True,
    )
    _monitor_thread.start()
    return True


def stop_monitoring() -> bool:
    """Stop the background WhatsApp monitor thread cleanly and wait briefly."""
    global _monitoring_active, _monitor_thread, _active_mode
    was_active = _monitoring_active
    _monitoring_active = False
    _stop_event.set()
    t = _monitor_thread
    _monitor_thread = None
    if t and t.is_alive() and t is not threading.current_thread():
        t.join(timeout=1.5)
    _active_mode = "inactive"
    return was_active


def get_monitor_status() -> dict[str, Any]:
    return {
        "active": _monitoring_active,
        "mode": _active_mode,
        "interval_seconds": _current_interval_s,
        "winsdk_available": _WINSDK_AVAILABLE,
        "uia_available": _UIA_AVAILABLE,
    }


def run(parameters: dict, player=None, session_memory=None) -> str:
    params = parameters or {}
    status = str(params.get("status", "off")).strip().lower()
    raw_interval = params.get("interval_seconds", DEFAULT_INTERVAL_SECONDS)
    auto_reply = bool(params.get("auto_reply", False))
    try:
        interval_s = max(1.0, float(raw_interval))
    except (TypeError, ValueError):
        interval_s = DEFAULT_INTERVAL_SECONDS

    if status == "status":
        st = get_monitor_status()
        return (
            f"WhatsApp monitor is {'ON' if st['active'] else 'OFF'} "
            f"(mode={st['mode']}, interval={st['interval_seconds']:.1f}s)."
        )

    if status == "on":
        if not start_monitoring(player=player, interval_s=interval_s, auto_reply=auto_reply):
            return f"WhatsApp monitor is already running (every {_current_interval_s:.1f}s)."
        mode_lbl = "with auto-reply" if auto_reply else "in notify-only mode"
        return f"Instant WhatsApp monitor enabled {mode_lbl} (checking every {interval_s:.1f}s)."

    if status == "off":
        if not stop_monitoring():
            return "WhatsApp monitoring is already off."
        return "Stopped monitoring WhatsApp messages."

    return "Invalid status. Use 'on', 'off', or 'status'."
