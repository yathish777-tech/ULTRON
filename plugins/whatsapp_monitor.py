"""
WhatsApp new message monitor plugin for VISION.

Runs a lightweight background check every 5 minutes (default 300s, configurable
via `interval_seconds`), reports new unread senders concisely to Yathish,
respects mute/active-PTT state, and stops cleanly via `stop_monitoring()`.
Auto-reply is opt-in (`auto_reply=True`).
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import threading

try:
    from google import genai

    _GENAI_AVAILABLE = True
except ImportError:
    _GENAI_AVAILABLE = False

sys.path.append(str(Path(__file__).resolve().parent.parent))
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

DEFAULT_INTERVAL_SECONDS = 300.0  # 5 minutes

PLUGIN = {
    "name": "whatsapp_monitor",
    "description": (
        "Turn on or off the WhatsApp new message monitor. "
        "Checks Windows notifications every 5 minutes (configurable), reports new "
        "senders concisely without interrupting active PTT speech, and optionally auto-replies."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "status": {
                "type": "STRING",
                "description": "'on' to start monitoring, 'off' to stop monitoring.",
            },
            "interval_seconds": {
                "type": "NUMBER",
                "description": "Optional polling interval in seconds (default 300 = 5 minutes).",
            },
            "auto_reply": {
                "type": "BOOLEAN",
                "description": "Optional: True to send smart AI replies automatically (default False).",
            },
        },
        "required": ["status"],
    },
}

_monitor_thread: threading.Thread | None = None
_stop_event = threading.Event()
_monitoring_active = False
_current_interval_s = DEFAULT_INTERVAL_SECONDS
_replied_notification_ids: set = set()


def _generate_dynamic_reply(sender: str, message: str) -> str:
    if not _GENAI_AVAILABLE:
        return "Hello, I am VISION, Yathish's AI assistant. He is currently busy. I will inform him that you messaged."

    try:
        config_path = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        api_key = cfg.get("gemini_api_key")
        if not api_key:
            raise ValueError("No Gemini API Key found.")

        client = genai.Client(api_key=api_key)
        prompt = (
            f"You are VISION, Yathish's personal AI assistant. Yathish is currently busy working. "
            f"You received a WhatsApp message from '{sender}' which says: '{message}'. "
            f"Write a short, natural, and polite reply on Yathish's behalf in English. "
            f"Keep it under 2 sentences. Reply directly as VISION."
        )
        response = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
        return (response.text or "").strip()
    except Exception as exc:
        print(f"[WhatsApp Monitor] AI generation failed: {exc}")
        return "Hello, I am VISION. Yathish is currently busy, but I will convey your message to him."


async def _get_whatsapp_notifications() -> list[dict]:
    if not _WINSDK_AVAILABLE:
        return []

    listener = UserNotificationListener.current
    access = await listener.request_access_async()
    if access != 1:
        print("[WhatsApp Monitor] Windows Notification access denied.")
        return []

    notifs = await listener.get_notifications_async(NotificationKinds.TOAST)
    results = []
    for n in notifs:
        try:
            app_name = n.app_info.display_info.display_name
            if "WhatsApp" in app_name:
                texts = [t.text for b in n.notification.visual.bindings for t in b.get_text_elements()]
                if texts:
                    results.append({
                        "id": n.id,
                        "sender": texts[0],
                        "message": texts[1] if len(texts) > 1 else "",
                    })
        except Exception:
            pass
    return results


def _is_busy_or_muted(player) -> bool:
    if player is None:
        return False
    if bool(getattr(player, "muted", False)):
        return True
    win = getattr(player, "_win", None)
    return bool(getattr(win, "_ptt_active", False))


def _whatsapp_monitor_loop(player, interval_s: float = DEFAULT_INTERVAL_SECONDS, auto_reply: bool = False) -> None:
    global _monitoring_active
    print(f"[WhatsApp Monitor] Started (interval={interval_s:.0f}s, auto_reply={auto_reply}).")
    if player and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: [WhatsApp Monitor] Active (every {int(interval_s // 60) or 1} min).")
        except Exception:
            pass

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        while _monitoring_active and not _stop_event.is_set():
            if _WINSDK_AVAILABLE and not _is_busy_or_muted(player):
                try:
                    notifications = loop.run_until_complete(_get_whatsapp_notifications())
                    for notif in notifications:
                        notif_id = notif["id"]
                        sender = notif["sender"]
                        message = notif["message"]
                        if notif_id in _replied_notification_ids:
                            continue
                        _replied_notification_ids.add(notif_id)
                        summary = f"New message from {sender} on WhatsApp"
                        print(f"[WhatsApp Monitor] {summary}: {message}")
                        if player and hasattr(player, "write_log"):
                            player.write_log(f"VISION: {summary}")
                        if player and hasattr(player, "show_island_toast"):
                            try:
                                player.show_island_toast(summary)
                            except Exception:
                                pass

                        if auto_reply and _send_whatsapp:
                            reply_text = _generate_dynamic_reply(sender, message)
                            _send_whatsapp(sender, reply_text)
                            if player and hasattr(player, "write_log"):
                                player.write_log(f"SYS: [WhatsApp Monitor] Replied to {sender}.")
                except Exception as exc:
                    print(f"[WhatsApp Monitor] Error checking notifications: {exc}")

            if _stop_event.wait(interval_s):
                break
    finally:
        loop.close()
        _monitoring_active = False
        print("[WhatsApp Monitor] Background thread stopped.")


def stop_monitoring() -> bool:
    """Cleanly stop the background WhatsApp monitor thread."""
    global _monitoring_active, _monitor_thread
    was_active = _monitoring_active
    _monitoring_active = False
    _stop_event.set()
    t = _monitor_thread
    _monitor_thread = None
    if t and t.is_alive() and t is not threading.current_thread():
        t.join(timeout=1.0)
    return was_active


def get_monitor_status() -> dict:
    return {
        "active": _monitoring_active,
        "interval_seconds": _current_interval_s,
        "winsdk_available": _WINSDK_AVAILABLE,
    }


def run(parameters: dict, player=None, session_memory=None) -> str:
    global _monitor_thread, _monitoring_active, _current_interval_s

    params = parameters or {}
    status = str(params.get("status", "off")).strip().lower()
    raw_interval = params.get("interval_seconds", DEFAULT_INTERVAL_SECONDS)
    auto_reply = bool(params.get("auto_reply", False))
    try:
        interval_s = max(15.0, float(raw_interval))
    except (TypeError, ValueError):
        interval_s = DEFAULT_INTERVAL_SECONDS

    if status == "on":
        if _monitoring_active:
            return f"WhatsApp monitor is already running (every {int(_current_interval_s)}s)."
        _current_interval_s = interval_s
        _stop_event.clear()
        _monitoring_active = True
        _monitor_thread = threading.Thread(
            target=_whatsapp_monitor_loop,
            args=(player, interval_s, auto_reply),
            name="vision-wa-monitor",
            daemon=True,
        )
        _monitor_thread.start()

        if not _WINSDK_AVAILABLE:
            return (
                f"WhatsApp monitor started (every {int(interval_s)}s), "
                "but 'winsdk' is not installed for Windows toast reading."
            )
        mode_lbl = "with auto-reply" if auto_reply else "in notify-only mode"
        return f"WhatsApp monitor enabled {mode_lbl} (checking every {int(interval_s // 60) or 1} min)."

    if status == "off":
        if not stop_monitoring():
            return "WhatsApp monitoring is already off."
        return "Stopped monitoring WhatsApp messages."

    return "Invalid status. Use 'on' or 'off'."
