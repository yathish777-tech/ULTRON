"""
Instagram Messenger plugin for VISION.

Supports:
- `status`: report whether optional Instagram API/webhook credentials exist (no secret leaks)
- `draft`:  preview recipient and message without sending
- `send`:   requires explicit `confirm=True`; uses optional Graph API / webhook config
            when available, otherwise returns a safe dry-run with an Instagram DM deep link.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Optional

PLUGIN = {
    "name": "instagram_messenger",
    "description": (
        "Draft or send Instagram direct messages safely. "
        "Use action='draft' first to preview recipient and message. "
        "Sending (action='send') requires explicit confirm=true; when API/webhook "
        "credentials are not configured, returns a safe dry-run with an Instagram DM deep link."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "status | draft | send",
            },
            "recipient": {
                "type": "STRING",
                "description": "Instagram username handle (with or without leading '@')",
            },
            "message": {
                "type": "STRING",
                "description": "Message text to draft or send",
            },
            "confirm": {
                "type": "BOOLEAN",
                "description": "Must be true to execute action='send'",
            },
        },
        "required": ["action"],
    },
}


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def _load_instagram_config() -> dict[str, Optional[str]]:
    cfg: dict[str, Any] = {}
    try:
        cfg_file = _base_dir() / "config" / "api_keys.json"
        if cfg_file.is_file():
            cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    except Exception:
        cfg = {}

    token = (os.environ.get("VISION_INSTAGRAM_TOKEN") or cfg.get("instagram_access_token") or "").strip() or None
    ig_user_id = (os.environ.get("VISION_INSTAGRAM_USER_ID") or cfg.get("instagram_ig_user_id") or "").strip() or None
    webhook_url = (os.environ.get("VISION_INSTAGRAM_WEBHOOK_URL") or cfg.get("instagram_webhook_url") or "").strip() or None
    return {
        "token":       token,
        "ig_user_id":  ig_user_id,
        "webhook_url": webhook_url,
    }


def _normalize_handle(raw: str) -> str:
    handle = (raw or "").strip().lstrip("@")
    return re.sub(r"[^A-Za-z0-9._]", "", handle)


def _deep_link_for(handle: str) -> str:
    if handle:
        return f"https://ig.me/m/{handle}"
    return "https://www.instagram.com/direct/inbox/"


def _log(player: Any, text: str) -> None:
    if player:
        try:
            player.write_log(text)
        except Exception:
            pass


def run(parameters: dict, player=None, session_memory=None) -> str:
    """
    Plugin entrypoint. Never raises; always returns a concise English status string.
    """
    try:
        params = parameters or {}
        action = str(params.get("action", "") or "").strip().lower()
        recipient = _normalize_handle(str(params.get("recipient", "") or ""))
        message = str(params.get("message", "") or "").strip()
        confirm = str(params.get("confirm", False)).strip().lower() in ("true", "1", "yes")

        creds = _load_instagram_config()
        has_api = bool(creds["token"] and creds["ig_user_id"])
        has_webhook = bool(creds["webhook_url"])

        if action == "status":
            mode = "api" if has_api else ("webhook" if has_webhook else "dry-run / deep-link only")
            msg = f"Instagram plugin ready (mode: {mode})."
            _log(player, f"VISION: {msg}")
            return msg

        if not recipient:
            return "Please specify an Instagram recipient handle."
        if not message:
            return f"Please provide the message text for @{recipient}."

        if action == "draft":
            preview = f"Instagram draft ready for @{recipient}: \"{message[:240]}\". Say confirm to send."
            _log(player, f"VISION: [Instagram Draft] @{recipient}: {message[:80]}")
            return preview

        if action == "send":
            if not confirm:
                msg = (
                    f"Confirmation required before sending Instagram DM to @{recipient}. "
                    f"Preview: \"{message[:160]}\". Call again with confirm=true to proceed."
                )
                _log(player, f"VISION: [Instagram] Send held pending confirmation for @{recipient}.")
                return msg

            if has_api:
                import requests

                url = f"https://graph.instagram.com/v21.0/{creds['ig_user_id']}/messages"
                resp = requests.post(
                    url,
                    headers={"Authorization": f"Bearer {creds['token']}"},
                    json={"recipient": {"username": recipient}, "message": {"text": message}},
                    timeout=10,
                )
                if 200 <= resp.status_code < 300:
                    msg = f"Instagram message sent to @{recipient}."
                    _log(player, f"VISION: {msg}")
                    return msg
                msg = f"Instagram API returned HTTP {resp.status_code} for @{recipient}."
                _log(player, f"ERR: {msg}")
                return msg

            if has_webhook:
                import requests

                resp = requests.post(
                    creds["webhook_url"],
                    json={"platform": "instagram", "recipient": recipient, "message": message},
                    timeout=10,
                )
                if 200 <= resp.status_code < 300:
                    msg = f"Instagram message dispatched via webhook for @{recipient}."
                    _log(player, f"VISION: {msg}")
                    return msg
                msg = f"Instagram webhook returned HTTP {resp.status_code}."
                _log(player, f"ERR: {msg}")
                return msg

            link = _deep_link_for(recipient)
            msg = (
                f"Instagram credentials are not configured, so no DM was sent automatically. "
                f"Dry-run ready for @{recipient}: \"{message[:140]}\". Open {link} to send manually."
            )
            _log(player, f"VISION: [Instagram Dry-Run] @{recipient} -> {link}")
            return msg

        return f"Unknown Instagram action '{action}'. Use status, draft, or send."
    except Exception as exc:
        err_msg = f"Instagram plugin error: {type(exc).__name__}"
        _log(player, f"ERR: {err_msg}")
        return err_msg
