import platform as _platform
import subprocess as _subprocess
import sys as _sys

# â”€â”€ Make stdout/stderr UTF-8 tolerant â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# On non-UTF-8 Windows consoles (cp1254/cp1252/cp936...) any print() containing
# an emoji raises UnicodeEncodeError.  Several of those prints sit inside except
# handlers, so the handler itself would blow up and skip the recovery code that
# follows it â€” turning a recoverable error into a silent hang.  errors="replace"
# makes every print safe.
for _stream in (_sys.stdout, _sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass   # frozen builds may have no real stream attached

# â”€â”€ Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows â”€â”€â”€â”€â”€â”€â”€
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, args, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | _subprocess.CREATE_NO_WINDOW
            kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            super().__init__(args, **                       kw)

    _subprocess.Popen = _Popen

# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

import argparse
import asyncio
import os
import re
import threading
import time
import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

import sounddevice as sd
from google import genai
from google.genai import types
from ui import VISIONUI
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
)

from actions.file_processor import file_processor
from actions.flight_finder     import flight_finder
from actions.open_app          import open_app
from actions.ai_chat_opener    import open_ai_chat
from actions.weather_report    import weather_action
from actions.send_message      import (
    open_whatsapp_chat,
    send_message,
    share_whatsapp_link,
    share_whatsapp_photo,
)
from actions.reminder          import reminder
from actions.computer_settings import computer_settings
from actions.screen_processor  import _capture_camera, _capture_screen
from actions.screenshot        import screenshot_action
from actions.vscode_launcher   import open_folder_in_vscode
from actions.clipboard_transform import transform_clipboard
from actions.screen_doctor     import analyze_active_screen
from actions.git_copilot       import git_repo_status
from actions.app_volume        import list_audio_apps, mute_app, set_app_volume
from actions.doc_reader        import read_document
from actions.dev_relay         import relay_to_vscode
from actions.sign_off          import run_sign_off
from gui.telemetry_panels      import format_storage_summary
from actions.youtube_video     import youtube_video
from actions.desktop           import desktop_control
from actions.browser_control   import browser_control
from actions.file_controller   import file_controller
from actions.code_helper       import code_helper
from actions.dev_agent         import dev_agent
from actions.web_search        import web_search as web_search_action
from actions.computer_control  import computer_control
from actions.game_updater      import game_updater
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    add_monitor, remove_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.web_search        import _news as _fetch_news_sync
from memory.config_manager     import (
    get_allowed_languages,
    get_assistant_name,
    get_brief_enabled,
    get_gemini_key,
    get_owner_name,
    get_ptt_global_hotkey,
    get_wake_enabled,
    get_water_reminder_enabled,
    save_water_reminder_enabled,
)
from memory.task_history       import record_task
from memory.clipboard_history  import (
    ClipboardWatcher,
    clear_clipboard_history,
    get_clipboard_item,
    list_clipboard_items,
    pin_clipboard_item,
)
from core.plugin_loader        import discover_plugins
from core.hotkeys              import GlobalPTTHotkey
from core.wake_word            import LocalWakeEngine, WakeWordController
from core.water_reminder       import DEFAULT_WATER_INTERVAL_S, WaterReminderScheduler
from core.reminder_scheduler   import ReminderScheduler
from core.ambient_audio        import AmbientAudioPlayer
from core.task_watcher         import TaskWatcher
from memory.work_modes         import list_modes, run_mode
from memory.workspace_snapshots import (
    delete_snapshot,
    get_snapshot,
    list_snapshots,
    restore_snapshot,
    save_snapshot,
)
from core.autostart            import SingleInstanceLock, focus_existing_window

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
LIVE_MODEL          = "models/gemini-2.5-flash-native-audio-preview-12-2025"
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

def _get_api_key() -> str:
    key = get_gemini_key()
    if key:
        return key
    raise RuntimeError("Gemini API key is not configured.")


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are VISION, Tony Stark's AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results â€” always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

def _normalize_allowed_language(lang: str) -> str:
    """Restrict assistant output/memory language strictly to English or Tamil."""
    val = (lang or "").strip().lower()
    if val in ("ta", "tam", "tamil"):
        return "Tamil"
    return "English"


_NON_EN_TA_SCRIPT_RE = re.compile(
    r"[\u0900-\u097F\u0980-\u09FF\u0A00-\u0A7F\u0A80-\u0AFF\u0B00-\u0B7F"
    r"\u0C00-\u0C7F\u0C80-\u0CFF\u0D00-\u0D7F\u0600-\u06FF\u0400-\u04FF"
    r"\u0E00-\u0E7F\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]"
)


def _has_disallowed_script(text: str) -> bool:
    """Return True if text contains Hindi/Devanagari or other non-EN/TA scripts."""
    return bool(_NON_EN_TA_SCRIPT_RE.search(text or ""))


def _build_language_policy_block(allowed_codes: list[str] | None = None) -> str:
    """Build a high-priority system instruction enforcing English and Tamil only."""
    codes = [c.lower() for c in (allowed_codes or ["en", "ta"]) if c.lower() in ("en", "ta")]
    if not codes:
        codes = ["en", "ta"]
    tamil_allowed = "ta" in codes
    if tamil_allowed:
        return (
            "[LANGUAGE POLICY - STRICT]\n"
            "- Default language: English.\n"
            "- Supported secondary language: Tamil (use Tamil ONLY when the user speaks Tamil or explicitly asks for Tamil).\n"
            "- STRICTLY FORBIDDEN: Never respond in Indonesian, Malay, Spanish, Hindi, Turkish, or any other language, "
            "even if greetings, background noise, or partial transcripts look ambiguous.\n"
            "- If an input transcript appears in Hindi (Devanagari) or another disallowed language due to noise, "
            "NEVER mirror it; respond briefly in English (or Tamil only if the prior turn was Tamil).\n"
            "- If audio or a greeting is unclear, respond briefly in English (or Tamil only if the user's prior turn was Tamil).\n\n"
        )
    return (
        "[LANGUAGE POLICY - STRICT]\n"
        "- Respond ONLY in English.\n"
        "- STRICTLY FORBIDDEN: Never respond in Indonesian, Malay, Spanish, Hindi, Turkish, or any other language.\n\n"
    )


def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()

TOOL_DECLARATIONS = [
    {
        "name": "open_app",
        "description": (
            "Opens any application on the computer. "
            "Use this whenever the user asks to open, launch, or start any app, "
            "website, or program. Always call this tool — never just say you opened it. "
            "WAIT for the tool return value before saying 'Opened <app>'; briefly tell the user whether it focused an existing window, opened silently, or failed."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {
                    "type": "STRING",
                    "description": "Exact name of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify')"
                },
                "force_new": {
                    "type": "BOOLEAN",
                    "description": "Optional: set true only if user explicitly asks for a new window or relaunch"
                }
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "web_search",
        "description": (
            "Searches the web. Use for ANY question about current facts, events, prices, "
            "or topics â€” always prefer this over guessing. "
            "Modes: 'search' (default), 'news' (latest headlines on a topic), "
            "'research' (deep comprehensive answer), 'price' (product cost lookup), "
            "'compare' (side-by-side comparison of items)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query":  {"type": "STRING", "description": "Search query or topic"},
                "mode":   {"type": "STRING", "description": "search | news | research | price | compare"},
                "items":  {"type": "ARRAY",  "items": {"type": "STRING"}, "description": "Items to compare (compare mode)"},
                "aspect": {"type": "STRING", "description": "Comparison aspect: price | specs | reviews | features"},
            },
            "required": ["query"]
        }
    },
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "weather_report",
        "description": "Gives the weather report to user",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "city": {"type": "STRING", "description": "City name"}
            },
            "required": ["city"]
        }
    },
    {
        "name": "send_message",
        "description": (
            "Sends a text message via WhatsApp, Telegram, or other messaging platform. "
            "NEVER pass spoken command wrappers ('kita sola sonna', 'kitta solla sonna', 'ku message pannu', "
            "'ku sollu', 'tell X that', 'send to X saying') inside message_text. "
            "Clean/translate the message body into concise English unless explicitly asked to send in Tamil. "
            "For busy / contact-later messages, ALWAYS use third-person assistant format: "
            "\"I am {assistant_name}, {owner_name}'s personal AI Assistant, he is busy right now, he will contact you after 1hr.\" "
            "(or 'later.' if no timeframe is given) — NEVER first-person \"I'm busy right now... - Your Vision Personal Assistant\". "
            "WAIT for the tool return value before saying 'Message sent'; report the actual failure if it returned an error."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "receiver":     {"type": "STRING", "description": "Recipient contact name"},
                "message_text": {"type": "STRING", "description": "Clean composed message (no spoken command wrapper)"},
                "platform":     {"type": "STRING", "description": "Platform: WhatsApp, Telegram, etc."}
            },
            "required": ["receiver", "message_text", "platform"]
        }
    },
    {
        "name": "open_ai_chat",
        "description": (
            "Opens or focuses Gemini, ChatGPT, or Claude and optionally searches/jumps to a specific chat. "
            "Use for English or Tamil requests like 'Open my Python chat in ChatGPT', 'Open Gemini', "
            "or 'ஜெமினியில் என் சேட் ஓபன் பண்ணு'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name":        {"type": "STRING", "description": "AI app: gemini, chatgpt, or claude"},
                "chat_name":       {"type": "STRING", "description": "Optional conversation/chat/notebook title to search in the sidebar"},
                "paste_clipboard": {"type": "BOOLEAN", "description": "True to focus the prompt box and paste the current clipboard contents"},
                "paste_text":      {"type": "STRING", "description": "Optional text to paste into the prompt box"}
            },
            "required": ["app_name"]
        }
    },
    {
        "name": "whatsapp_open_chat",
        "description": (
            "Opens a WhatsApp chat with a contact or group WITHOUT typing or sending any message. "
            "Use for 'Open Rahul's chat on WhatsApp' or 'வாட்ஸ்அப்பில் ராகுல் சாட் ஓபன் பண்ணு'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "receiver": {"type": "STRING", "description": "Contact or group name to open"}
            },
            "required": ["receiver"]
        }
    },
    {
        "name": "whatsapp_share_link",
        "description": (
            "Shares a link/URL on WhatsApp. ALWAYS ask for user confirmation before setting confirm=true."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "url":      {"type": "STRING", "description": "Link/URL to share"},
                "receiver": {"type": "STRING", "description": "Optional contact or group name"},
                "confirm":  {"type": "BOOLEAN", "description": "True only after explicit user confirmation"}
            },
            "required": ["url"]
        }
    },
    {
        "name": "whatsapp_share_photo",
        "description": (
            "Shares a local image file or the latest screenshot on WhatsApp. "
            "ALWAYS ask for user confirmation before setting confirm=true."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "receiver":              {"type": "STRING", "description": "Optional contact or group name"},
                "image_path":            {"type": "STRING", "description": "Optional local path to image file"},
                "use_latest_screenshot": {"type": "BOOLEAN", "description": "True to share the most recent screenshot"},
                "confirm":               {"type": "BOOLEAN", "description": "True only after explicit user confirmation"}
            },
            "required": []
        }
    },
    {
        "name": "water_reminder",
        "description": (
            "Turn on, turn off, or check the 30-minute water reminder (default 1800s / 30 min). "
            "Use for 'turn on water reminder', 'turn off water reminder', or 'தண்ணீர் நினைவூட்டல்'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "status": {"type": "STRING", "description": "on | off | status"}
            },
            "required": ["status"]
        }
    },
    {
        "name": "set_island_size",
        "description": (
            "Switch the Dynamic Island HUD pill size between 'small', 'medium', and 'large'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "mode": {"type": "STRING", "description": "small | medium | large"}
            },
            "required": ["mode"]
        }
    },
    {
        "name": "clipboard_history",
        "description": (
            "Manage the persistent 15-item smart clipboard history. Use for English or Tamil requests like "
            "'show clipboard history', 'paste clipboard #2', 'paste clipboard #2 in Gemini', 'pin clipboard #1', "
            "'clear clipboard history', or 'க்ளிப்போர்டு ஹிஸ்டரி காட்டு'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "list | paste | pin | unpin | clear"},
                "index":  {"type": "INTEGER", "description": "1-based index (#1 = most recent, #2 = second most recent)"},
                "target": {"type": "STRING", "description": "Optional app target for paste (e.g. 'gemini')"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "open_vscode_folder",
        "description": (
            "Open a local folder in VS Code purely by spoken name (English or Tamil, zero typing). "
            "Examples: 'Open the 3MAN folder from Desktop in VS Code', 'Desktop la irukka 3MAN folder VS Code la open pannu', "
            "'D drive la irukka VISION folder open pannu', '3MAN folder-a VS Code la open pannu'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "folder_name": {"type": "STRING", "description": "Spoken folder name, e.g. '3MAN' or 'VISION'"},
                "root_hint":   {"type": "STRING", "description": "Optional root hint: desktop | documents | downloads | d drive | c drive"}
            },
            "required": ["folder_name"]
        }
    },
    {
        "name": "run_work_mode",
        "description": (
            "Run, list, or open UI for custom Work Modes and built-in routines. "
            "ALWAYS call this tool whenever the user says 'open <X> work mode', '<X> mode', "
            "'turn on <X> mode', 'start <X> mode', '<X> mode on pannu', or 'list work modes'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "run | list | open_ui (default: run)"},
                "name":   {"type": "STRING", "description": "Mode name (fuzzy matched), e.g. 'VISION Mode', 'CT Mode', 'Coding Mode', 'Night Mode', 'Wrap Up'"}
            },
            "required": []
        }
    },
    {
        "name": "reminder_tool",
        "description": (
            "Add, list, or delete persistent reminders stored across restarts. "
            "Examples: 'remind me in 20 minutes to push code', '6 PM ku Munish call remind pannu', 'list reminders'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":        {"type": "STRING", "description": "add | list | delete"},
                "text":          {"type": "STRING", "description": "Reminder message text"},
                "delay_seconds": {"type": "NUMBER", "description": "Seconds from now for relative reminders"},
                "due_iso":       {"type": "STRING", "description": "ISO datetime string (YYYY-MM-DDTHH:MM:SS) for absolute reminders"},
                "reminder_id":   {"type": "STRING", "description": "Reminder ID when deleting"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "clipboard_transform",
        "description": (
            "Translate or rewrite the current clipboard text (or optional #index from clipboard history) "
            "and write the result back to the Windows clipboard. Supports English & Tamil: "
            "'translate what I just copied to Tamil', 'copy pannatha Tamil-la translate pannu', "
            "'translate clipboard to English', 'rewrite my clipboard politely for WhatsApp'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "mode":  {"type": "STRING", "description": "to_tamil | to_english | rewrite_polite | rewrite_short"},
                "index": {"type": "INTEGER", "description": "Optional 1-based clipboard history index"}
            },
            "required": ["mode"]
        }
    },
    {
        "name": "ambient_sound",
        "description": (
            "Play, stop, or adjust volume of procedural ambient focus sounds ('rain', 'brown_noise', 'lofi_hum', 'off'). "
            "Auto-ducks while VISION speaks. Examples: 'play soft rain', 'stop background sound', 'ambient volume 40'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "sound":  {"type": "STRING", "description": "rain | brown_noise | lofi_hum | off"},
                "volume": {"type": "NUMBER", "description": "Optional volume from 0.0 to 1.0"}
            },
            "required": []
        }
    },
    {
        "name": "screen_doctor",
        "description": (
            "Capture the active foreground window (or full screen) and diagnose visible errors, code, "
            "stack traces, or browser/terminal content with Gemini. Optionally copies any suggested code "
            "fix/command straight to the clipboard. Triggers: 'what's on my screen', 'read this error', "
            "'explain this screen', 'screen-la enna error'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "question": {"type": "STRING",  "description": "Optional question in English or Tamil"},
                "copy_fix": {"type": "BOOLEAN", "description": "Force copying suggested fix/answer to clipboard (default false)"}
            },
            "required": []
        }
    },
    {
        "name": "git_copilot",
        "description": (
            "Inspect a local Git repository read-only (default D:\\VISION\\VISION or active VS Code/terminal workspace). "
            "Supports status, diff_stat, recent_commits, and branch."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "repo_path": {"type": "STRING", "description": "Optional repo path (default: active workspace or D:\\VISION\\VISION)"},
                "action":    {"type": "STRING", "description": "status | diff_stat | recent_commits | branch (default: status)"}
            },
            "required": []
        }
    },
    {
        "name": "app_volume",
        "description": (
            "Control individual Windows app audio volumes without changing master system volume. "
            "Matches partially: 'chrome', 'edge', 'youtube', 'whatsapp', 'spotify', 'vscode'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":        {"type": "STRING",  "description": "list | set | mute | unmute"},
                "app_name":      {"type": "STRING",  "description": "App name (e.g. 'chrome', 'youtube', 'whatsapp', 'spotify')"},
                "level_percent": {"type": "INTEGER", "description": "Volume 0-100 for action='set'"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "workspace_snapshot",
        "description": (
            "End-of-day brain dump & context restore: save open windows, last 3 clipboard items, and a voice note; "
            "list/get/delete snapshots; or restore a saved snapshot off the UI thread with a spoken recap."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "save | list | get | restore | delete"},
                "name":   {"type": "STRING", "description": "Snapshot name (e.g. 'evening', 'thrisus-qa')"},
                "note":   {"type": "STRING", "description": "Optional note describing where you left off"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "doc_reader",
        "description": (
            "Read and summarize (or answer questions about) a PDF, TXT, or MD document. "
            "If file_path is omitted, auto-picks the most recently downloaded PDF/TXT/MD file. "
            "Triggers: 'summarize the PDF I just downloaded', 'read this document', 'intha PDF explain pannu'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "file_path": {"type": "STRING", "description": "Optional full path to PDF/TXT/MD file"},
                "question":  {"type": "STRING", "description": "Optional question (default: 3-bullet TL;DR summary)"}
            },
            "required": []
        }
    },
    {
        "name": "task_watcher",
        "description": (
            "Watch a folder until it stops changing size (e.g. Downloads) or watch a process until it exits, "
            "then toast + announce completion proactively (even if mic is muted)."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":         {"type": "STRING", "description": "watch_folder | watch_process | list | cancel"},
                "target":         {"type": "STRING", "description": "Folder path, process name, or PID"},
                "label":          {"type": "STRING", "description": "Short label for announcement"},
                "stable_seconds": {"type": "NUMBER", "description": "Seconds unchanged before folder is considered done (default 10)"},
                "watch_id":       {"type": "STRING", "description": "Watch ID for action='cancel'"}
            },
            "required": ["action"]
        }
    },
    {
        "name": "storage_status",
        "description": (
            "Check live disk storage capacity and free space across all mounted drives or a specific drive letter. "
            "Triggers in English & Tamil: 'check my storage', 'how much space is left on C drive', "
            "'D drive-la evlo space irukku'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "drive": {"type": "STRING", "description": "Optional drive letter (e.g. 'C', 'D:') or volume label"}
            },
            "required": []
        }
    },
    {
        "name": "dev_relay",
        "description": (
            "Grab a prompt or terminal command from Gemini, Claude, ChatGPT, or clipboard history and paste it "
            "into VS Code Antigravity or Integrated Terminal. Triggers: "
            "'take the prompt from Gemini and paste in Antigravity', "
            "'copy the terminal command from Claude and paste in VS Code terminal', "
            "'paste clipboard #2 in terminal', "
            "'Gemini-la irukkura prompt-a eduthu Antigravity-la paste pannu', "
            "'Claude command-a VS Code terminal-la paste pannu', 'Antigravity-la paste panni send pannu'. "
            "WAIT for the tool return value before saying 'Pasted' — never claim submitted/run unless confirmed."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "source":          {"type": "STRING",  "description": "auto | gemini | claude | chatgpt | clipboard (default: auto)"},
                "target":          {"type": "STRING",  "description": "antigravity | terminal (default: antigravity)"},
                "kind":            {"type": "STRING",  "description": "auto | prompt | command (default: auto)"},
                "query":           {"type": "STRING",  "description": "Optional heading/phrase to scroll into view via Ctrl+F before copying (e.g. 'Silent App Launch')"},
                "clipboard_index": {"type": "INTEGER", "description": "Optional 1-based clipboard history index"},
                "auto_submit":     {"type": "BOOLEAN", "description": "True ONLY if user explicitly asks to send/submit the Antigravity prompt (default: false)"},
                "auto_run":        {"type": "BOOLEAN", "description": "True ONLY if user explicitly asks to execute/run the terminal command (default: false)"}
            },
            "required": []
        }
    },
    {
        "name": "sign_off",
        "description": (
            "Execute or preview the full sign-off routine: gracefully close open user apps and browser tabs, "
            "turn off Bluetooth, turn off Wi-Fi, open the native Windows 'Shut Down Windows' dialog for manual "
            "Enter/OK (NEVER auto-shuts down), and close VISION cleanly. "
            "Triggers in English & Tamil/Tanglish: '<owner> signing off', 'sign off now', 'shut down routine', "
            "'wrap up and sign off', 'naa sign off panren', 'sign off pannu'. "
            "Set dry_run=true for preview requests ('preview sign off', 'dry run sign off', 'what would sign off close'). "
            "Do NOT trigger on casual 'bye', 'good night', or 'see you'. "
            "NEVER claim the PC has already shut down — the Shut Down Windows dialog waits for manual Enter."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "dry_run": {
                    "type": "BOOLEAN",
                    "description": "True to preview windows and steps without closing anything or turning off radios (default: false)"
                }
            },
            "required": []
        }
    },
    {
        "name": "reminder",
        "description": "Sets a timed reminder using Task Scheduler.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "date":    {"type": "STRING", "description": "Date in YYYY-MM-DD format"},
                "time":    {"type": "STRING", "description": "Time in HH:MM format (24h)"},
                "message": {"type": "STRING", "description": "Reminder message text"}
            },
            "required": ["date", "time", "message"]
        }
    },
    {
        "name": "youtube_video",
        "description": (
            "Controls YouTube. Use for: playing videos, summarizing a video's content, "
            "getting video info, or showing trending videos."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "play | summarize | get_info | trending (default: play)"},
                "query":  {"type": "STRING", "description": "Search query for play action"},
                "save":   {"type": "BOOLEAN", "description": "Save summary to Notepad (summarize only)"},
                "region": {"type": "STRING", "description": "Country code for trending e.g. TR, US"},
                "url":    {"type": "STRING", "description": "Video URL for get_info action"},
            },
            "required": []
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the screen or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen, what you see, "
            "look at camera, analyze my screen, etc. "
            "You have NO visual ability without this tool. "
            "After the image is captured it is sent directly to you â€” describe what you see and answer the user's question. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when user says: close camera, stop camera, turn off camera, "
            "kamerayÄ± kapat, kapat, creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "computer_settings",
        "description": (
            "Controls the computer: exact/relative volume (set_volume 0-100, adjust_volume delta, "
            "mute, unmute), exact/relative screen brightness (set_brightness 0-100, adjust_brightness delta), "
            "media playback control (media_play_pause / pause_media / resume_media / pause_video / pause_song, "
            "media_next / next_song, media_prev / previous_song), "
            "system_audio_brightness_status, window management, keyboard shortcuts, typing text, "
            "closing apps, fullscreen, dark mode, WiFi status/toggle (wifi_status, wifi_on, wifi_off, toggle_wifi), "
            "Bluetooth status/toggle (bluetooth_status, bluetooth_on, bluetooth_off), restart, shutdown, scrolling, tabs, zoom, "
            "lock screen, refresh/reload page. Supports English ('pause the video', 'resume', 'next song', 'check my Wi-Fi name', 'turn off Bluetooth') "
            "and Tamil ('பாட்டை நிறுத்து', 'வீடியோவை pause பண்ணு', 'resume பண்ணு', 'Bluetooth on pannu') voice commands."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "Action name, e.g. wifi_status | wifi_on | wifi_off | bluetooth_status | bluetooth_on | bluetooth_off | media_play_pause | pause_media | resume_media | media_next | media_prev | set_volume | adjust_volume | mute | unmute | set_brightness | adjust_brightness | system_audio_brightness_status | screenshot | dark_mode | toggle_wifi"},
                "description": {"type": "STRING", "description": "Natural language description in English or Tamil"},
                "value":       {"type": "STRING", "description": "Optional value: volume/brightness level 0-100, signed delta like +15/-10, text to type, etc."}
            },
            "required": []
        }
    },
    {
        "name": "capture_screenshot",
        "description": (
            "Takes a timestamped PNG screenshot and saves it to the user's Screenshots folder "
            "(fullscreen, specific monitor, or pixel region). Use this when the user asks to "
            "take/save a screenshot rather than screen_process."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "mode":     {"type": "STRING",  "description": "fullscreen | monitor | region (default: fullscreen)"},
                "monitor":  {"type": "INTEGER", "description": "1-based monitor index for monitor mode (or 0 for all monitors combined)"},
                "x":        {"type": "INTEGER", "description": "Left X coordinate for region mode"},
                "y":        {"type": "INTEGER", "description": "Top Y coordinate for region mode"},
                "width":    {"type": "INTEGER", "description": "Width in pixels for region mode"},
                "height":   {"type": "INTEGER", "description": "Height in pixels for region mode"},
                "filename": {"type": "STRING",  "description": "Optional PNG filename"},
            },
            "required": []
        }
    },
    {
        "name": "browser_control",
        "description": (
            "Controls any web browser. Use for: opening websites, searching the web, "
            "clicking elements, filling forms, scrolling, screenshots, navigation, any web-based task. "
            "Simple open/search requests launch the user's own browser normally (their real profile "
            "and logged-in accounts); interactive actions (click, type, fill_form...) attach an "
            "automation browser. "
            "Always pass the 'browser' parameter when the user specifies a browser (e.g. 'open in Edge', "
            "'use Firefox', 'open Chrome'). Multiple browsers can run simultaneously."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "go_to | search | click | type | scroll | fill_form | smart_click | smart_type | get_text | get_url | press | new_tab | close_tab | screenshot | back | forward | reload | switch | list_browsers | close | close_all"},
                "browser":     {"type": "STRING", "description": "Target browser: chrome | edge | firefox | opera | operagx | brave | vivaldi | safari. Omit to use the currently active browser."},
                "url":         {"type": "STRING", "description": "URL for go_to / new_tab action"},
                "query":       {"type": "STRING", "description": "Search query for search action"},
                "engine":      {"type": "STRING", "description": "Search engine: google | bing | duckduckgo | yandex (default: google)"},
                "selector":    {"type": "STRING", "description": "CSS selector for click/type"},
                "text":        {"type": "STRING", "description": "Text to click or type"},
                "description": {"type": "STRING", "description": "Element description for smart_click/smart_type"},
                "direction":   {"type": "STRING", "description": "up | down for scroll"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount in pixels (default: 500)"},
                "key":         {"type": "STRING", "description": "Key name for press action (e.g. Enter, Escape, F5)"},
                "path":        {"type": "STRING", "description": "Save path for screenshot"},
                "incognito":   {"type": "BOOLEAN", "description": "Open in private/incognito mode"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "file_controller",
        "description": "Manages files and folders: list, create, delete, move, copy, rename, read, write, find, disk usage.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "list | open | open_folder | create_file | create_folder | delete | move | copy | rename | read | write | find | largest | disk_usage | organize_desktop | info"},
                "path":        {"type": "STRING", "description": "File/folder path or shortcut: desktop, downloads, documents, home"},
                "destination": {"type": "STRING", "description": "Destination path for move/copy"},
                "new_name":    {"type": "STRING", "description": "New name for rename"},
                "content":     {"type": "STRING", "description": "Content for create_file/write"},
                "name":        {"type": "STRING", "description": "File name to search for"},
                "extension":   {"type": "STRING", "description": "File extension to search (e.g. .pdf)"},
                "count":       {"type": "INTEGER", "description": "Number of results for largest"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "desktop_control",
        "description": "Controls the desktop: wallpaper, organize, clean, list, stats.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "wallpaper | wallpaper_url | organize | clean | list | stats | task"},
                "path":   {"type": "STRING", "description": "Image path for wallpaper"},
                "url":    {"type": "STRING", "description": "Image URL for wallpaper_url"},
                "mode":   {"type": "STRING", "description": "by_type or by_date for organize"},
                "task":   {"type": "STRING", "description": "Natural language desktop task"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "code_helper",
        "description": "Writes, edits, explains, runs, or builds code files.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "write | edit | explain | run | build | auto (default: auto)"},
                "description": {"type": "STRING", "description": "What the code should do or what change to make"},
                "language":    {"type": "STRING", "description": "Programming language (default: python)"},
                "output_path": {"type": "STRING", "description": "Where to save the file"},
                "file_path":   {"type": "STRING", "description": "Path to existing file for edit/explain/run/build"},
                "code":        {"type": "STRING", "description": "Raw code string for explain"},
                "args":        {"type": "STRING", "description": "CLI arguments for run/build"},
                "timeout":     {"type": "INTEGER", "description": "Execution timeout in seconds (default: 30)"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "dev_agent",
        "description": "Builds complete multi-file projects from scratch: plans, writes files, installs deps, opens VSCode, runs and fixes errors.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "description":  {"type": "STRING", "description": "What the project should do"},
                "language":     {"type": "STRING", "description": "Programming language (default: python)"},
                "project_name": {"type": "STRING", "description": "Optional project folder name"},
                "timeout":      {"type": "INTEGER", "description": "Run timeout in seconds (default: 30)"},
            },
            "required": ["description"]
        }
    },
    {
        "name": "computer_control",
        "description": "Direct computer control: type, click, hotkeys, scroll, move mouse, screenshots, find elements on screen.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "type | smart_type | click | double_click | right_click | hotkey | press | scroll | move | copy | paste | screenshot | wait | clear_field | focus_window | screen_find | screen_click | random_data | user_data"},
                "text":        {"type": "STRING", "description": "Text to type or paste"},
                "x":           {"type": "INTEGER", "description": "X coordinate"},
                "y":           {"type": "INTEGER", "description": "Y coordinate"},
                "keys":        {"type": "STRING", "description": "Key combination e.g. 'ctrl+c'"},
                "key":         {"type": "STRING", "description": "Single key e.g. 'enter'"},
                "direction":   {"type": "STRING", "description": "up | down | left | right"},
                "amount":      {"type": "INTEGER", "description": "Scroll amount (default: 3)"},
                "seconds":     {"type": "NUMBER",  "description": "Seconds to wait"},
                "title":       {"type": "STRING",  "description": "Window title for focus_window"},
                "description": {"type": "STRING",  "description": "Element description for screen_find/screen_click"},
                "type":        {"type": "STRING",  "description": "Data type for random_data"},
                "field":       {"type": "STRING",  "description": "Field for user_data: name|email|city"},
                "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
                "path":        {"type": "STRING",  "description": "Save path for screenshot"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "game_updater",
        "description": (
            "THE ONLY tool for ANY Steam or Epic Games request. "
            "Use for: installing, downloading, updating games, listing installed games, "
            "checking download status, scheduling updates. "
            "ALWAYS call directly for any Steam/Epic/game request. "
            "NEVER use browser_control or web_search for Steam/Epic."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":    {"type": "STRING",  "description": "update | install | list | download_status | schedule | cancel_schedule | schedule_status (default: update)"},
                "platform":  {"type": "STRING",  "description": "steam | epic | both (default: both)"},
                "game_name": {"type": "STRING",  "description": "Game name (partial match supported)"},
                "app_id":    {"type": "STRING",  "description": "Steam AppID for install (optional)"},
                "hour":      {"type": "INTEGER", "description": "Hour for scheduled update 0-23 (default: 3)"},
                "minute":    {"type": "INTEGER", "description": "Minute for scheduled update 0-59 (default: 0)"},
                "shutdown_when_done": {"type": "BOOLEAN", "description": "Shut down PC when download finishes"},
            },
            "required": []
        }
    },
    {
        "name": "flight_finder",
        "description": "Searches Google Flights and speaks the best options.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "origin":      {"type": "STRING",  "description": "Departure city or airport code"},
                "destination": {"type": "STRING",  "description": "Arrival city or airport code"},
                "date":        {"type": "STRING",  "description": "Departure date (any format)"},
                "return_date": {"type": "STRING",  "description": "Return date for round trips"},
                "passengers":  {"type": "INTEGER", "description": "Number of passengers (default: 1)"},
                "cabin":       {"type": "STRING",  "description": "economy | premium | business | first"},
                "save":        {"type": "BOOLEAN", "description": "Save results to Notepad"},
            },
            "required": ["origin", "destination", "date"]
        }
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "VISION checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_VISION",
        "description": (
            "Shuts down the assistant completely. "
            "Call this when the user expresses intent to end the conversation, "
            "close the assistant, say goodbye, or stop VISION. "
            "The user can say this in ANY language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
    "name": "file_processor",
    "description": (
        "Processes any file that the user has uploaded or dropped onto the interface. "
        "Use this when the user refers to an uploaded file and wants an action on it. "
        "Supports: images (describe/ocr/resize/compress/convert), "
        "PDFs (summarize/extract_text/to_word), "
        "Word docs & text files (summarize/fix/reformat/translate), "
        "CSV/Excel (analyze/stats/filter/sort/convert), "
        "JSON/XML (validate/format/analyze), "
        "code files (explain/review/fix/optimize/run/document/test), "
        "audio (transcribe/trim/convert/info), "
        "video (trim/extract_audio/extract_frame/compress/transcribe/info), "
        "archives (list/extract), "
        "presentations (summarize/extract_text). "
        "ALWAYS call this tool when a file has been uploaded and the user gives a command about it. "
        "If the user's command is ambiguous, pick the most logical action for that file type."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "file_path": {
                "type": "STRING",
                "description": "Full path to the uploaded file. Leave empty to use the currently uploaded file."
            },
            "action": {
                "type": "STRING",
                "description": (
                    "What to do with the file. Examples by type:\n"
                    "image: describe | ocr | resize | compress | convert | info\n"
                    "pdf: summarize | extract_text | to_word | info\n"
                    "docx/txt: summarize | fix | reformat | translate_hint | word_count | to_bullet\n"
                    "csv/excel: analyze | stats | filter | sort | convert | info\n"
                    "json: validate | format | analyze | to_csv\n"
                    "code: explain | review | fix | optimize | run | document | test\n"
                    "audio: transcribe | trim | convert | info\n"
                    "video: trim | extract_audio | extract_frame | compress | transcribe | info | convert\n"
                    "archive: list | extract\n"
                    "pptx: summarize | extract_text | analyze"
                )
            },
            "instruction": {
                "type": "STRING",
                "description": "Free-form instruction if action doesn't cover it. E.g. 'translate this to Turkish', 'find all email addresses'"
            },
            "format": {
                "type": "STRING",
                "description": "Target format for conversion. E.g. 'mp3', 'pdf', 'csv', 'png'"
            },
            "width":     {"type": "INTEGER", "description": "Target width for image resize"},
            "height":    {"type": "INTEGER", "description": "Target height for image resize"},
            "scale":     {"type": "NUMBER",  "description": "Scale factor for image resize (e.g. 0.5)"},
            "quality":   {"type": "INTEGER", "description": "Quality 1-100 for image/video compress"},
            "start":     {"type": "STRING",  "description": "Start time for trim: seconds or HH:MM:SS"},
            "end":       {"type": "STRING",  "description": "End time for trim: seconds or HH:MM:SS"},
            "timestamp": {"type": "STRING",  "description": "Timestamp for video frame extraction HH:MM:SS"},
            "column":    {"type": "STRING",  "description": "Column name for CSV filter/sort"},
            "value":     {"type": "STRING",  "description": "Filter value for CSV filter"},
            "condition": {"type": "STRING",  "description": "Filter condition: equals|contains|gt|lt"},
            "ascending": {"type": "BOOLEAN", "description": "Sort order for CSV sort (default: true)"},
            "save":      {"type": "BOOLEAN", "description": "Save result to file (default: true)"},
            "destination": {"type": "STRING", "description": "Output folder for archive extract"},
        },
        "required": []
    }
},
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving â€” just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity â€” name, age, birthday, city, job, language, nationality | "
                        "preferences â€” favorite food/color/music/film/game/sport, hobbies | "
                        "projects â€” active projects, goals, things being built | "
                        "relationships â€” friends, family, partner, colleagues | "
                        "wishes â€” future plans, things to buy, travel dreams | "
                        "notes â€” habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Fatih, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
]

class VISIONLive:

    def __init__(self, ui: VISIONUI):
        self.ui             = ui
        self._asst_name     = "VISION"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision â†’ auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        self._interrupted          = False   # True while draining audio after user interrupt
        self._ptt_active           = False   # True while hold-to-talk PTT or tail drain is active
        self._wake_word_suppressed = False   # Step 3 hook: pause wake word during PTT
        self._ptt_frames           = 0
        self._ptt_bytes            = 0
        self._ptt_rms_sum          = 0.0
        self._ptt_rms_max          = 0.0
        self._ptt_last_log_t       = 0.0
        self._last_lang_drift_log  = 0.0
        self._lang_drift_cooldown_s = 10.0
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_ptt_start      = self._on_ptt_start
        self.ui.on_ptt_tail       = self._on_ptt_tail
        self.ui.on_ptt_finalize   = self._on_ptt_finalize
        self.ui.on_ptt_end        = self._on_ptt_end
        self.ui.on_wake_suppress  = self._on_wake_suppress
        self.ui.on_wake_toggle    = self._on_wake_toggle
        self.ui.on_identity_updated = self._on_identity_updated
        self._asst_name = get_assistant_name()
        self._owner_name = get_owner_name()
        self._wake = WakeWordController(
            enabled=get_wake_enabled(),
            post_speech_cooldown_s=1.5,
            trigger_cooldown_s=2.0,
            command_window_s=7.0,
            on_wake_detected=self._on_wake_detected,
            on_window_timeout=self._on_wake_window_timeout,
            on_log=self._on_wake_log,
        )
        self._local_wake = LocalWakeEngine(self._wake)
        self._global_ptt = GlobalPTTHotkey(
            hotkey=get_ptt_global_hotkey(),
            on_press=self.ui.trigger_ptt_press,
            on_release=self.ui.trigger_ptt_release,
            logger=lambda msg: (print(msg), self.ui.write_log(f"SYS: {msg}")),
        )
        if hasattr(self.ui, "set_global_ptt_hint"):
            self.ui.set_global_ptt_hint(self._global_ptt.display)
        self._global_ptt.start()
        def _on_water_remind(msg: str) -> None:
            self.ui.write_log(f"VISION: {msg}")
            if hasattr(self.ui, "show_island_toast"):
                self.ui.show_island_toast(msg)
            if not self.ui.muted and not self._ptt_active:
                say_fn = getattr(self.ui, "request_say", None)
                if callable(say_fn):
                    try:
                        say_fn(msg)
                    except Exception:
                        pass
        self._water_reminder = WaterReminderScheduler(
            interval_s=DEFAULT_WATER_INTERVAL_S,
            enabled=get_water_reminder_enabled(),
            on_remind=_on_water_remind,
            logger=lambda m: (print(m), self.ui.write_log(f"SYS: {m}")),
        )
        self._water_reminder.start()
        def _on_custom_remind(item: dict) -> None:
            rtxt = f"Reminder: {item.get('text', '')}"
            self.ui.write_log(f"VISION: {rtxt}")
            if hasattr(self.ui, "show_island_toast"):
                self.ui.show_island_toast(rtxt[:56])
            if not self.ui.muted and not self._ptt_active:
                say_fn = getattr(self.ui, "request_say", None)
                if callable(say_fn):
                    try:
                        say_fn(rtxt)
                    except Exception:
                        pass
        self._reminder_scheduler = ReminderScheduler(
            on_remind=_on_custom_remind,
            logger=lambda m: (print(m), self.ui.write_log(f"SYS: {m}")),
        )
        self._reminder_scheduler.start()
        self._ambient = AmbientAudioPlayer(
            logger=lambda m: (print(m), self.ui.write_log(f"SYS: {m}")),
        )
        if hasattr(self.ui, "set_ambient_player"):
            self.ui.set_ambient_player(self._ambient)
        self._clipboard_watcher = ClipboardWatcher(interval_s=1.5)
        self._clipboard_watcher.start()
        self._pending_watch_alerts: list[str] = []
        self._watch_alert_lock = threading.Lock()
        def _on_watch_complete(label: str, msg: str) -> None:
            self.ui.write_log(f"VISION: {msg}")
            if hasattr(self.ui, "show_island_toast"):
                self.ui.show_island_toast(msg[:56])
            # Speak even when mic is muted; queue only during active PTT
            if self._ptt_active:
                with self._watch_alert_lock:
                    self._pending_watch_alerts.append(msg)
            else:
                say_fn = getattr(self.ui, "request_say", None)
                if callable(say_fn):
                    try:
                        say_fn(f"Say aloud briefly right now in English (do not call any tool): {msg}")
                    except Exception:
                        pass
        self._task_watcher = TaskWatcher(
            on_complete=_on_watch_complete,
            logger=lambda m: (print(m), self.ui.write_log(f"SYS: {m}")),
        )
        self._task_watcher.start()
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._session_log: list[str] = []          # conversation turns for end-of-session summary

        self._enhanced_live = True  # affective dialog + proactive audio; auto-disabled if the server rejects them
        _core_names = {t["name"] for t in TOOL_DECLARATIONS}
        self._plugin_registry = discover_plugins(
            plugins_dir=Path(__file__).resolve().parent / "plugins",
            core_tool_names=_core_names,
            logger=lambda msg: (print(f"[Plugins] {msg}"), self.ui.write_log(f"SYS: {msg}")),
        )
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel
        # Always-on proactive WhatsApp real-time monitor (notify-only, no user query needed)
        try:
            import plugins.whatsapp_monitor as _wa_mon

            _wa_mon.start_monitoring(
                player=self.ui,
                interval_s=_wa_mon.DEFAULT_INTERVAL_SECONDS,
                auto_reply=False,
            )
        except Exception as _wa_exc:
            print(f"[WA_MONITOR] Failed to auto-start: {_wa_exc}")

    def _speak_sapi_fallback(self, text: str) -> bool:
        """Offline Windows SAPI TTS fallback when Gemini Live session is unavailable."""
        if sys.platform != "win32":
            return False
        clean = " ".join((text or "").replace("'", " ").replace('"', " ").split())
        if "do not call any tool):" in clean.lower():
            clean = clean.split(":", 1)[1].strip()
        if not clean:
            return False
        try:
            import subprocess as _sp

            ps_cmd = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"$s.Speak('{clean}')"
            )
            threading.Thread(
                target=lambda: _sp.run(
                    ["powershell", "-NoProfile", "-Command", ps_cmd],
                    capture_output=True,
                    timeout=15,
                    creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0x08000000),
                ),
                daemon=True,
                name="vision-sapi-fallback",
            ).start()
            print(f"[PluginSay] Dispatched via Windows SAPI fallback: {clean[:80]}")
            return True
        except Exception as exc:
            print(f"[PluginSay] SAPI fallback error: {exc}")
            return False

    def plugin_say(self, instruction: str) -> bool:
        """
        Thread-safe proactive speech channel for plugins & background monitors.
        Dispatches an audio turn to the active Gemini Live session (clearing any
        stale `_interrupted` flag so playback audio is never discarded), or falls
        back to Windows SAPI TTS when no Live session is connected.
        Returns True if dispatched, False otherwise.
        """
        text = (instruction or "").strip()
        if not text:
            return False

        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            print(f"[PluginSay] Live session unavailable; trying SAPI fallback for: {text[:80]}")
            return self._speak_sapi_fallback(text)

        # Ensure a prior user interrupt cannot silently swallow this proactive announcement
        self._interrupted = False

        async def _say():
            try:
                await self.session.send_client_content(
                    turns={"parts": [{"text": text}]},
                    turn_complete=True,
                )
                print(f"[PluginSay] Sent proactive Live audio turn: {text[:80]}")
            except Exception as e:
                print(f"[PluginSay] Live send failed ({e}); falling back to SAPI.")
                self._speak_sapi_fallback(text)

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
            return True
        except Exception as e:
            print(f"[PluginSay] Schedule error ({e}); falling back to SAPI.")
            return self._speak_sapi_fallback(text)

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        return url, key, f"{url}/auto-login?key={key}", manual

    def _on_text_command(self, text: str):
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            self._is_speaking = value
        if hasattr(self, "_wake"):
            self._wake.set_speaking(value)
        if hasattr(self, "_ambient"):
            self._ambient.set_ducked(value)
        if value:
            self.ui.set_state("SPEAKING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")

    def interrupt(self) -> None:
        """Stop VISION mid-speech: drain queued audio and open mic immediately."""
        self._interrupted = True
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[VISION] âœ‹ Interrupted â€” {drained} audio chunks discarded")
        self.set_speaking(False)
        if self._turn_done_event:
            self._turn_done_event.clear()
        self.ui.write_log("SYS: Interrupted — listening...")

    def _on_wake_suppress(self, suppressed: bool) -> None:
        """Step 3 hook: temporarily suppress wake-word re-triggers while PTT is active."""
        self._wake_word_suppressed = bool(suppressed)
        self._wake.set_suppressed(suppressed)

    def _on_wake_log(self, msg: str) -> None:
        print(msg)
        self.ui.write_log(f"SYS: {msg}")

    def _on_identity_updated(self, assistant_name: str, owner_name: str) -> None:
        """Apply live name updates from CUSTOMISE ASSISTANT / first-time setup."""
        self._asst_name = (assistant_name or "VISION").strip() or "VISION"
        self._owner_name = (owner_name or "User").strip() or "User"
        loop = getattr(self, "_loop", None)
        if loop and self.session:
            notice = (
                f"[IDENTITY UPDATE] Your assistant name is now '{self._asst_name}'. "
                f"From now on, always address the user as '{self._owner_name}'. "
                "Do not read this tag aloud."
            )
            try:
                asyncio.run_coroutine_threadsafe(
                    self.session.send_client_content(
                        turns={"parts": [{"text": notice}]},
                        turn_complete=False,
                    ),
                    loop,
                )
            except Exception:
                pass

    def _on_wake_toggle(self, enabled: bool) -> None:
        self._wake.set_enabled(enabled)
        if not self.ui.muted and not self._is_speaking and not self._ptt_active:
            self.ui.set_state("LISTENING")

    def _on_wake_detected(self, trailing_text: str, source: str) -> None:
        self.ui.trigger_wake_flash()
        if source == "local" and self._loop and self.session:
            prompt = (
                trailing_text
                if trailing_text
                else (
                    "The user just said the wake word 'Hey VISION'. "
                    "Acknowledge briefly in 1 short sentence in English "
                    "(or Tamil only if the prior turn was Tamil)."
                )
            )
            try:
                asyncio.run_coroutine_threadsafe(
                    self.session.send_client_content(
                        turns={"parts": [{"text": prompt}]},
                        turn_complete=True,
                    ),
                    self._loop,
                )
            except Exception as exc:
                print(f"[WAKE] ERROR failed to dispatch wake turn: {exc}")

    def _on_wake_window_timeout(self) -> None:
        if not self.ui.muted and not self._is_speaking and not self._ptt_active:
            if self._local_wake.available:
                self.ui.set_state("STANDBY")
            else:
                self.ui.set_state("LISTENING")

    def _on_ptt_start(self) -> None:
        """Called when V or the V · PTT button is pressed: barge-in and open PC mic."""
        self._ptt_active = True
        self._ptt_frames = 0
        self._ptt_bytes = 0
        self._ptt_rms_sum = 0.0
        self._ptt_rms_max = 0.0
        self._ptt_last_log_t = time.monotonic()
        print("[PTT] PTT_START")
        with self._speaking_lock:
            speaking = self._is_speaking
        has_queued = bool(self.audio_in_queue and not self.audio_in_queue.empty())
        if speaking or has_queued:
            self.interrupt()

    def _on_ptt_tail(self, snap: dict) -> None:
        """Called when PTT enters release tail window; keep capturing final syllables."""
        ms = snap.get("release_tail_ms", 0)
        frames = snap.get("frames_captured", self._ptt_frames)
        print(f"[PTT] PTT_TAIL draining={ms}ms frames={frames}")

    def _on_ptt_finalize(self, snap: dict) -> None:
        """Flush/commit buffered PTT audio turn and clear stale interrupt gating."""
        self._interrupted = False
        frames = int(self._ptt_frames or snap.get("frames_captured", 0))
        nbytes = int(self._ptt_bytes or snap.get("bytes_queued", 0))
        rms_avg = (self._ptt_rms_sum / frames) if frames > 0 else 0.0
        rms_max = self._ptt_rms_max
        src = snap.get("last_source") or "unknown"
        msg = f"[PTT] PTT_FINALIZE source={src} frames={frames} bytes={nbytes} rms_avg={rms_avg:.1f} rms_max={rms_max:.1f}"
        print(msg)
        self.ui.write_log(f"SYS: {msg}")
        if frames == 0:
            warn = "[PTT] WARNING frames_captured=0 (check mic device/stream)"
            print(warn)
            self.ui.write_log(f"SYS: {warn}")
            return

        loop = getattr(self, "_loop", None)
        q = self.out_queue
        if loop and self.session and q:
            try:
                loop.call_soon_threadsafe(self._enqueue_audio_stream_end, q)
            except Exception as exc:
                print(f"[PTT] ERROR audio_stream_end enqueue failed: {exc}")

    @staticmethod
    def _enqueue_audio_stream_end(q: asyncio.Queue) -> None:
        try:
            q.put_nowait({"__audio_stream_end__": True})
        except asyncio.QueueFull:
            pass

    def _on_ptt_end(self) -> None:
        """Called after tail drain completes: close PTT audio gate cleanly."""
        self._ptt_active = False
        print(f"[PTT] PTT_END muted={self.ui.muted}")
        if hasattr(self, "_pending_watch_alerts"):
            with self._watch_alert_lock:
                queued = list(self._pending_watch_alerts)
                self._pending_watch_alerts.clear()
            say_fn = getattr(self.ui, "request_say", None)
            if callable(say_fn):
                for alert_msg in queued:
                    try:
                        say_fn(f"Say aloud briefly right now in English (do not call any tool): {alert_msg}")
                    except Exception:
                        pass

    def speak(self, text: str):
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"Sir, {tool_name} encountered an error. {short}")

    def _build_tool_declarations(self) -> list[dict]:
        decls = []
        saved_names: list[str] = []
        try:
            saved_names = [m["name"] for m in list_modes() if m.get("name")]
        except Exception:
            pass
        for t in TOOL_DECLARATIONS:
            if t.get("name") == "run_work_mode" and saved_names:
                t_copy = dict(t)
                t_copy["description"] = (
                    f"{t['description']} Currently saved modes: {', '.join(saved_names)}."
                )
                decls.append(t_copy)
            else:
                decls.append(t)
        return decls + self._plugin_registry.get_tool_declarations()

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        # Load customization from single source of truth
        self._asst_name = get_assistant_name()
        self._owner_name = get_owner_name()
        _user_name = self._owner_name

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y â€” %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity & strict language policy injection
        _allowed = get_allowed_languages()
        lang_ctx = _build_language_policy_block(_allowed)
        _addr = (
            f"ADDRESS: Always call the user '{_user_name}'."
            if _user_name
            else 'ADDRESS: Call the user "sir" in English (or respond politely in Tamil only when the user speaks Tamil).'
        )
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n\n"
        )

        parts = [time_ctx, lang_ctx, identity_ctx]
        if mem_str:
            parts.append(mem_str)
        parts.append(sys_prompt)

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": self._build_tool_declarations()}],
            session_resumption=types.SessionResumptionConfig(),
            # Sliding-window compression: session never dies from a full context
            # window â€” VISION can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name="Charon"
                    )
                )
            ),
        )
        if self._enhanced_live:
            # Affective dialog: VISION hears tone/emotion and adapts its voice.
            # Proactive audio: VISION stays silent when speech isn't addressed
            # to it (background chatter, talking to someone else in the room).
            cfg["enable_affective_dialog"] = True
            cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)
        return types.LiveConnectConfig(**cfg)

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        print(f"[VISION] ðŸ”§ {name}  {args}")
        self.ui.set_state("THINKING")

        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if category == "identity" and key == "language":
                value = _normalize_allowed_language(value)
            if key and value:
                update_memory({category: {key: {"value": value}}})
                print(f"[Memory] ðŸ’¾ save_memory: {category}/{key} = {value}")
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "open_app":
                r = await loop.run_in_executor(None, lambda: open_app(parameters=args, response=None, player=self.ui))
                result = r or f"Opened {args.get('app_name')}."

            elif name == "weather_report":
                r = await loop.run_in_executor(None, lambda: weather_action(parameters=args, player=self.ui))
                result = r or "Weather delivered."

            elif name == "browser_control":
                r = await loop.run_in_executor(None, lambda: browser_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "file_controller":
                r = await loop.run_in_executor(None, lambda: file_controller(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "send_message":
                r = await loop.run_in_executor(None, lambda: send_message(parameters=args, response=None, player=self.ui, session_memory=None))
                result = r or f"Message sent to {args.get('receiver')}."

            elif name == "open_ai_chat":
                r = await loop.run_in_executor(
                    None,
                    lambda: open_ai_chat(
                        app_name=str(args.get("app_name", "")),
                        chat_name=str(args.get("chat_name", "")),
                        parameters=args,
                        player=self.ui,
                    ),
                )
                result = r or "Done."

            elif name == "whatsapp_open_chat":
                r = await loop.run_in_executor(
                    None,
                    lambda: open_whatsapp_chat(
                        receiver=str(args.get("receiver", "")),
                        player=self.ui,
                    ),
                )
                result = r or "Opened WhatsApp chat."

            elif name == "whatsapp_share_link":
                r = await loop.run_in_executor(
                    None,
                    lambda: share_whatsapp_link(
                        url=str(args.get("url", "")),
                        receiver=str(args.get("receiver", "")),
                        confirm=bool(args.get("confirm", False)),
                        player=self.ui,
                    ),
                )
                result = r or "Done."

            elif name == "whatsapp_share_photo":
                r = await loop.run_in_executor(
                    None,
                    lambda: share_whatsapp_photo(
                        receiver=str(args.get("receiver", "")),
                        image_path=str(args.get("image_path", "")),
                        use_latest_screenshot=bool(args.get("use_latest_screenshot", False)),
                        confirm=bool(args.get("confirm", False)),
                        player=self.ui,
                    ),
                )
                result = r or "Done."

            elif name == "reminder":
                r = await loop.run_in_executor(None, lambda: reminder(parameters=args, response=None, player=self.ui))
                result = r or "Reminder set."

            elif name == "youtube_video":
                r = await loop.run_in_executor(None, lambda: youtube_video(parameters=args, response=None, player=self.ui))
                result = r or "Done."

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                _cooldown = 4.0  # seconds â€” covers echo window after speaking ends
                if self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                    _wait = max(0, _cooldown - (_now - self._vision_last_time))
                    print(f"[Vision] â³ Cooldown active ({_wait:.1f}s remaining) â€” ignoring duplicate call")
                    result = "Vision is still processing the previous request. I will not call this again."
                else:
                    self._vision_busy      = True
                    self._vision_last_time = _now
                    angle     = args.get("angle", "screen").lower()
                    user_text = args.get("text", "What do you see?")
                    if angle == "camera":
                        img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                        self.ui.start_camera_stream()
                        self._vision_cam_active = True
                        print(f"[Vision] ðŸ“· Camera: {len(img_b):,} bytes")
                        _stall = "camera"
                    else:
                        img_b, mime_t = await loop.run_in_executor(None, _capture_screen)
                        print(f"[Vision] ðŸ–¥ï¸  Screen: {len(img_b):,} bytes")
                        _stall = "screen"
                    self._pending_vision = (img_b, mime_t, user_text, angle)
                    result = (
                        f"[VISION_ACTIVE] {_stall.capitalize()} captured. "
                        f"Immediately say ONE short natural sentence in the user's own language, "
                        f"telling them you are looking at their {_stall} right now. "
                        f"Do NOT describe or guess content â€” the actual image arrives in the NEXT message."
                    )

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "computer_settings":
                r = await loop.run_in_executor(None, lambda: computer_settings(parameters=args, response=None, player=self.ui))
                result = r or "Done."

            elif name == "capture_screenshot":
                r = await loop.run_in_executor(None, lambda: screenshot_action(parameters=args, response=None, player=self.ui))
                result = r or "Screenshot saved."

            elif name == "desktop_control":
                r = await loop.run_in_executor(None, lambda: desktop_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "code_helper":
                r = await loop.run_in_executor(None, lambda: code_helper(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "dev_agent":
                r = await loop.run_in_executor(None, lambda: dev_agent(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "web_search":
                r = await loop.run_in_executor(None, lambda: web_search_action(parameters=args, player=self.ui))
                result = r or "Done."
                # Mirror results to the on-screen content panel
                _mode = args.get("mode", "search")
                if r and not r.startswith("No results") and not r.startswith("Search failed"):
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                    self.ui.show_content(_label, r)
            elif name == "file_processor":
                if not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                r = await loop.run_in_executor(
                    None,
                    lambda: file_processor(parameters=args, player=self.ui, speak=self.speak)
                )
                result = r or "Done."

            elif name == "computer_control":
                r = await loop.run_in_executor(None, lambda: computer_control(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "game_updater":
                r = await loop.run_in_executor(None, lambda: game_updater(parameters=args, player=self.ui, speak=self.speak))
                result = r or "Done."

            elif name == "flight_finder":
                r = await loop.run_in_executor(None, lambda: flight_finder(parameters=args, player=self.ui))
                result = r or "Done."

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                result = str(r)

            elif name == "manage_monitor":
                action = args.get("action", "").lower().strip()
                topic  = args.get("topic", "").strip()
                if action == "add" and topic:
                    result = await asyncio.to_thread(add_monitor, topic)
                elif action == "remove" and topic:
                    result = await asyncio.to_thread(remove_monitor, topic)
                elif action == "list":
                    topics = await asyncio.to_thread(list_monitors)
                    result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
                else:
                    result = "Specify action (add/remove/list) and a topic."

            elif name == "water_reminder":
                st = str(args.get("status", "status")).strip().lower()
                if st in ("on", "enable", "enabled", "start"):
                    self._water_reminder.set_enabled(True)
                    save_water_reminder_enabled(True)
                    result = "Water reminder turned on (every 30 minutes)."
                elif st in ("off", "disable", "disabled", "stop"):
                    self._water_reminder.set_enabled(False)
                    save_water_reminder_enabled(False)
                    result = "Water reminder turned off."
                else:
                    snap = self._water_reminder.snapshot()
                    result = f"Water reminder is {'ON' if snap['enabled'] else 'OFF'} (interval {int(snap['interval_s'])}s / {int(snap['interval_s'] // 60)} min)."

            elif name == "set_island_size":
                mode = str(args.get("mode", "medium")).strip().lower()
                if hasattr(self.ui, "set_island_mode"):
                    resolved = self.ui.set_island_mode(mode)
                    result = f"Dynamic Island set to {resolved} mode."
                else:
                    result = "Dynamic Island controls are unavailable."

            elif name == "clipboard_history":
                act = str(args.get("action", "list")).strip().lower()
                idx_raw = args.get("index")
                idx = int(idx_raw) if idx_raw is not None and str(idx_raw).lstrip("-").isdigit() else 1
                target = str(args.get("target", "") or "").strip()
                if act in ("list", "show"):
                    items = list_clipboard_items(15)
                    if not items:
                        result = "Clipboard history is empty."
                    else:
                        lines = [
                            f"#{i + 1}{' [PIN]' if it.get('pinned') else ''}: {str(it.get('text', ''))[:60]}"
                            for i, it in enumerate(items)
                        ]
                        result = "Clipboard history:\n" + "\n".join(lines)
                        self.ui.show_content("CLIPBOARD HISTORY", "\n".join(lines))
                elif act == "paste":
                    item = get_clipboard_item(idx)
                    if item is None:
                        result = f"Clipboard item #{idx} not found."
                    else:
                        txt = str(item.get("text", ""))
                        if "gemini" in target.lower():
                            from actions.ai_chat_opener import paste_into_gemini

                            result = await loop.run_in_executor(None, lambda: paste_into_gemini(text=txt, player=self.ui))
                        else:
                            result = await loop.run_in_executor(
                                None,
                                lambda: computer_control(parameters={"action": "paste", "text": txt, "target": target}, player=self.ui),
                            )
                elif act == "pin":
                    ok = pin_clipboard_item(idx, pinned=True)
                    result = f"Pinned clipboard item #{idx}." if ok else f"Clipboard item #{idx} not found."
                elif act == "unpin":
                    ok = pin_clipboard_item(idx, pinned=False)
                    result = f"Unpinned clipboard item #{idx}." if ok else f"Clipboard item #{idx} not found."
                elif act == "clear":
                    removed = clear_clipboard_history(keep_pinned=True)
                    result = f"Cleared {removed} unpinned clipboard item(s)."
                else:
                    result = f"Unknown clipboard_history action: '{act}'."

            elif name == "open_vscode_folder":
                fld = str(args.get("folder_name", "") or "").strip()
                rh = args.get("root_hint")
                result = await loop.run_in_executor(
                    None,
                    lambda: open_folder_in_vscode(fld, root_hint=rh, player=self.ui),
                )

            elif name == "run_work_mode":
                act = str(args.get("action", "run") or "run").strip().lower()
                mname = str(args.get("name", "") or "").strip()
                if act == "list":
                    modes = list_modes()
                    result = "Work modes: " + ", ".join(m["name"] for m in modes) if modes else "No work modes configured."
                elif act == "open_ui":
                    if hasattr(self.ui, "open_work_modes"):
                        self.ui.open_work_modes()
                    result = "Opened Work Modes panel."
                elif mname:
                    result = await loop.run_in_executor(
                        None,
                        lambda: run_mode(mname, ui=self.ui, ambient_player=getattr(self, "_ambient", None)),
                    )
                else:
                    result = "Please specify which work mode to run."

            elif name == "reminder_tool":
                act = str(args.get("action", "list") or "list").strip().lower()
                if act == "add":
                    rtxt = str(args.get("text", "") or "").strip()
                    dsec = args.get("delay_seconds")
                    diso = args.get("due_iso")
                    try:
                        entry = self._reminder_scheduler.add_reminder(
                            rtxt,
                            delay_seconds=float(dsec) if dsec is not None else None,
                            due_iso=str(diso) if diso else None,
                        )
                        result = f"Reminder set for {entry['due_iso']}: {entry['text']} (id={entry['id']})."
                    except Exception as exc:
                        result = f"Could not set reminder: {exc}"
                elif act == "delete":
                    rid = str(args.get("reminder_id", "") or "").strip()
                    ok = self._reminder_scheduler.delete_reminder(rid)
                    result = f"Deleted reminder {rid}." if ok else f"Reminder '{rid}' not found."
                else:
                    items = self._reminder_scheduler.list_reminders()
                    if not items:
                        result = "No pending reminders."
                    else:
                        result = "Pending reminders: " + "; ".join(
                            f"{it['text']} at {it['due_iso']} (id={it['id']})" for it in items[:8]
                        )

            elif name == "clipboard_transform":
                mode = str(args.get("mode", "") or "").strip()
                idx_raw = args.get("index")
                idx_val = int(idx_raw) if idx_raw is not None and str(idx_raw).isdigit() else None
                result = await loop.run_in_executor(
                    None,
                    lambda: transform_clipboard(mode, index=idx_val, player=self.ui),
                )

            elif name == "ambient_sound":
                snd = args.get("sound")
                vol = args.get("volume")
                parts = []
                if vol is not None:
                    v = float(vol)
                    if v > 1.0:
                        v = v / 100.0
                    self._ambient.set_volume(v)
                    parts.append(f"volume={int(round(self._ambient.volume * 100))}%")
                if snd is not None and str(snd).strip():
                    parts.append(self._ambient.play(str(snd)))
                result = " ".join(parts) if parts else f"Ambient sound is '{self._ambient.current_sound}'."

            elif name == "screen_doctor":
                q = args.get("question")
                cf = bool(args.get("copy_fix", False))
                result = await loop.run_in_executor(
                    None,
                    lambda: analyze_active_screen(question=q, copy_fix=cf, player=self.ui),
                )

            elif name == "git_copilot":
                rp = args.get("repo_path")
                act = str(args.get("action", "status") or "status").strip()
                result = await loop.run_in_executor(
                    None,
                    lambda: git_repo_status(repo_path=rp, action=act, player=self.ui),
                )

            elif name == "app_volume":
                act = str(args.get("action", "list") or "list").strip().lower()
                aname = str(args.get("app_name", "") or "").strip()
                if act == "list":
                    apps = await loop.run_in_executor(None, list_audio_apps)
                    if not apps:
                        result = "No active application audio sessions found."
                    else:
                        result = "Active audio apps: " + ", ".join(
                            f"{a['name']} {a['volume_percent']}%{' (muted)' if a['muted'] else ''}" for a in apps[:10]
                        ) + "."
                elif act == "set":
                    lvl = args.get("level_percent", 50)
                    result = await loop.run_in_executor(
                        None,
                        lambda: set_app_volume(aname, lvl, player=self.ui),
                    )
                elif act == "mute":
                    result = await loop.run_in_executor(
                        None,
                        lambda: mute_app(aname, mute=True, player=self.ui),
                    )
                elif act == "unmute":
                    result = await loop.run_in_executor(
                        None,
                        lambda: mute_app(aname, mute=False, player=self.ui),
                    )
                else:
                    result = f"Unknown app_volume action: '{act}'."

            elif name == "workspace_snapshot":
                act = str(args.get("action", "list") or "list").strip().lower()
                sname = str(args.get("name", "") or "").strip()
                snote = str(args.get("note", "") or "").strip()
                if act == "save":
                    if not sname:
                        result = "Please provide a name for the workspace snapshot."
                    else:
                        snap = await loop.run_in_executor(
                            None,
                            lambda: save_snapshot(sname, note=snote, player=self.ui),
                        )
                        result = f"Saved snapshot '{snap['name']}' with {len(snap['windows'])} open window(s) and {len(snap['clipboard'])} clipboard item(s)."
                elif act == "list":
                    snaps = await loop.run_in_executor(None, list_snapshots)
                    result = (
                        "Saved snapshots: " + ", ".join(f"{s['name']} ({s['timestamp']})" for s in snaps[:8])
                        if snaps
                        else "No workspace snapshots saved yet."
                    )
                elif act == "get":
                    snap = await loop.run_in_executor(None, lambda: get_snapshot(sname))
                    result = (
                        f"Snapshot '{snap['name']}' ({snap['timestamp']}): {len(snap['windows'])} window(s), note='{snap.get('note', '')}'."
                        if snap
                        else f"Workspace snapshot '{sname}' not found."
                    )
                elif act == "restore":
                    result = await loop.run_in_executor(
                        None,
                        lambda: restore_snapshot(sname, player=self.ui, async_restore=True),
                    )
                elif act == "delete":
                    ok = await loop.run_in_executor(None, lambda: delete_snapshot(sname))
                    result = f"Deleted snapshot '{sname}'." if ok else f"Workspace snapshot '{sname}' not found."
                else:
                    result = f"Unknown workspace_snapshot action: '{act}'."

            elif name == "doc_reader":
                fp = args.get("file_path")
                q = args.get("question")
                result = await loop.run_in_executor(
                    None,
                    lambda: read_document(file_path=fp, question=q, player=self.ui),
                )

            elif name == "task_watcher":
                act = str(args.get("action", "list") or "list").strip().lower()
                tgt = str(args.get("target", "") or "").strip()
                lbl = str(args.get("label", "") or "").strip()
                if act == "watch_folder":
                    ss = float(args.get("stable_seconds", 10.0) or 10.0)
                    w = self._task_watcher.watch_folder_stable(tgt, label=lbl, stable_seconds=ss)
                    result = f"Watching folder '{w['label']}' until stable for {int(ss)}s (id={w['id']})."
                elif act == "watch_process":
                    w = self._task_watcher.watch_process_exit(tgt, label=lbl)
                    result = f"Watching process '{w['label']}' until exit (id={w['id']})."
                elif act == "cancel":
                    wid = str(args.get("watch_id", tgt) or "").strip()
                    ok = self._task_watcher.cancel_watch(wid)
                    result = f"Cancelled watch {wid}." if ok else f"Watch '{wid}' not found."
                else:
                    ws = self._task_watcher.list_watches()
                    result = (
                        "Active watches: " + "; ".join(f"{w['label']} ({w['kind']}, id={w['id']})" for w in ws)
                        if ws
                        else "No active watches."
                    )

            elif name == "storage_status":
                drv = args.get("drive")
                result = await loop.run_in_executor(
                    None,
                    lambda: format_storage_summary(drive=drv),
                )

            elif name == "dev_relay":
                src = str(args.get("source", "auto") or "auto")
                tgt = str(args.get("target", "antigravity") or "antigravity")
                knd = str(args.get("kind", "auto") or "auto")
                qry = str(args.get("query", "") or "")
                cidx_raw = args.get("clipboard_index")
                cidx = int(cidx_raw) if cidx_raw is not None and str(cidx_raw).isdigit() else None
                a_sub = bool(args.get("auto_submit", False))
                a_run = bool(args.get("auto_run", False))
                result = await loop.run_in_executor(
                    None,
                    lambda: relay_to_vscode(
                        source=src,
                        target=tgt,
                        kind=knd,
                        query=qry,
                        clipboard_index=cidx,
                        auto_submit=a_sub,
                        auto_run=a_run,
                        player=self.ui,
                    ),
                )

            elif name == "sign_off":
                dry_run = bool(args.get("dry_run", False))
                if dry_run:
                    result = await loop.run_in_executor(
                        None,
                        lambda: run_sign_off(dry_run=True, player=self.ui),
                    )
                else:
                    owner_name = get_owner_name()
                    assistant_name = get_assistant_name()

                    def _qt_clean_quit() -> None:
                        try:
                            from PyQt6.QtCore import QMetaObject, Qt, QThread
                            from PyQt6.QtWidgets import QApplication
                        except Exception:
                            return
                        app = getattr(self.ui, "_app", None) or QApplication.instance()
                        win = getattr(self.ui, "_win", None)
                        if app is None:
                            return
                        if QThread.currentThread() == app.thread():
                            if win is not None:
                                win.close()
                            app.quit()
                            return
                        if win is not None:
                            QMetaObject.invokeMethod(
                                win, "close", Qt.ConnectionType.QueuedConnection
                            )
                        QMetaObject.invokeMethod(
                            app, "quit", Qt.ConnectionType.QueuedConnection
                        )

                    threading.Thread(
                        target=run_sign_off,
                        kwargs={
                            "dry_run": False,
                            "quit_callback": _qt_clean_quit,
                            "player": self.ui,
                        },
                        daemon=True,
                        name="vision-sign-off",
                    ).start()
                    result = (
                        f"Signing off now, {owner_name} — closing open apps and tabs, "
                        f"turning off Bluetooth and Wi-Fi, opening the Shut Down Windows dialog "
                        f"for your manual Enter, and closing {assistant_name}."
                    )

            elif name == "shutdown_VISION":
                self.ui.write_log("SYS: Shutdown requested.")
                async def _do_shutdown():
                    await self._save_session_summary()
                    if self.session:
                        try:
                            await self.session.send_client_content(
                                turns={"parts": [{"text": "Say a brief natural goodbye to the user."}]},
                                turn_complete=True,
                            )
                        except Exception:
                            pass
                    await asyncio.sleep(1.5)
                    import os as _os
                    _os._exit(0)
                asyncio.create_task(_do_shutdown())

            else:
                if self._plugin_registry.has(name):
                    r = await loop.run_in_executor(
                        None,
                        lambda: self._plugin_registry.run(name, args, player=self.ui, session_memory=None)
                    )
                    result = r or "Done."
                else:
                    result = f"Unknown tool: {name}"

        except Exception as e:
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()
            self.speak_error(name, e)

        # Persist Task History status ('Complete' / 'Not Complete')
        try:
            res_lc = str(result).strip().lower()
            is_fail = (
                res_lc.startswith(("tool '", "unknown tool", "unknown action", "error:", "failed", "could not"))
                or "unavailable" in res_lc[:40]
            )
            record_task(name, "Not Complete" if is_fail else "Complete", detail=str(result)[:100])
            if hasattr(self.ui, "refresh_task_history"):
                self.ui.refresh_task_history()
        except Exception:
            pass

        if not self.ui.muted:
            self.ui.set_state("LISTENING")

        print(f"[VISION] ðŸ“¤ {name} â†’ {str(result)[:80]}")
        return types.FunctionResponse(
            id=fc.id, name=name,
            response={"result": result}
        )

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            if isinstance(msg, dict) and msg.get("__audio_stream_end__"):
                try:
                    await self.session.send_realtime_input(audio_stream_end=True)
                    print("[PTT] PTT_FINALIZE audio_stream_end=True sent")
                except Exception as exc:
                    print(f"[PTT] ERROR audio_stream_end failed: {exc}")
                continue
            await self.session.send_realtime_input(media=msg)

    async def _listen_audio(self):
        print("[MIC] Mic capture starting...")
        try:
            in_dev = sd.query_devices(kind="input")
            dev_idx = in_dev.get("index", "?")
            dev_name = in_dev.get("name", "unknown")
            print(f"[MIC] Input device #{dev_idx}: {dev_name} (rate={SEND_SAMPLE_RATE}, ch={CHANNELS})")
            if not dev_name or dev_name == "unknown":
                print("[MIC] WARNING Default input device name is empty/unknown")
        except Exception as exc:
            print(f"[MIC] WARNING Could not query default input device: {exc}")

        loop = asyncio.get_event_loop()
        ptt_ctrl = getattr(getattr(self.ui, "_win", None), "_ptt", None)

        def callback(indata, frames, time_info, status):
            if status:
                print(f"[MIC] status={status}")
            with self._speaking_lock:
                is_speaking = self._is_speaking
            if not is_speaking and not self._phone_active and (self._ptt_active or not self.ui.muted):
                data = indata.tobytes()
                if self._wake.enabled and self._local_wake.available and not self._wake.suppressed:
                    self._local_wake.feed_audio(data)
                if self._ptt_active:
                    try:
                        import numpy as _np
                        arr = _np.asarray(indata, dtype=_np.float32)
                        rms = float(_np.sqrt(_np.mean(arr * arr))) if arr.size else 0.0
                    except Exception:
                        rms = 0.0
                    self._ptt_frames += 1
                    self._ptt_bytes += len(data)
                    self._ptt_rms_sum += rms
                    if rms > self._ptt_rms_max:
                        self._ptt_rms_max = rms
                    if hasattr(self.ui, "set_audio_level"):
                        self.ui.set_audio_level(min(1.0, rms / 2800.0))
                    if ptt_ctrl is not None:
                        ptt_ctrl.record_frame(len(data))
                    now_t = time.monotonic()
                    if now_t - self._ptt_last_log_t >= 0.8:
                        self._ptt_last_log_t = now_t
                        print(f"[MIC] PTT frames={self._ptt_frames} bytes={self._ptt_bytes} rms={rms:.1f}")
                # When local Vosk wake-word engine is active and Wake: ON, gate
                # streaming audio to Gemini Live until PTT or an active wake window.
                allow_live_send = (
                    self._ptt_active
                    or not (self._wake.enabled and self._local_wake.available)
                    or self._wake.in_command_window
                )
                if allow_live_send:
                    try:
                        loop.call_soon_threadsafe(
                            self._enqueue_audio_chunk,
                            self.out_queue,
                            {"data": data, "mime_type": "audio/pcm"},
                        )
                    except Exception:
                        pass

        try:
            with sd.InputStream(
                samplerate=SEND_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                callback=callback,
            ):
                print("[MIC] Mic stream open")
                while True:
                    await asyncio.sleep(0.1)
        except Exception as e:
            print(f"[MIC] ERROR Mic stream failed: {e}")
            raise

    @staticmethod
    def _enqueue_audio_chunk(q: asyncio.Queue, chunk: dict) -> None:
        try:
            q.put_nowait(chunk)
        except asyncio.QueueFull:
            pass

    def _handle_disallowed_script_input(self, txt: str) -> bool:
        """
        Ignore Hindi/third-language transcripts and debounce [LANG] drift logs
        (at most once per `_lang_drift_cooldown_s` seconds).
        """
        if not _has_disallowed_script(txt):
            return False
        now = time.monotonic()
        if (now - self._last_lang_drift_log) >= self._lang_drift_cooldown_s:
            self._last_lang_drift_log = now
            print("[LANG] Disallowed script detected in input transcript; re-anchoring to English.")
            self.ui.write_log("SYS: [LANG] Ignored non-EN/TA script drift — staying in English/Tamil.")
            if self.session:
                try:
                    asyncio.create_task(
                        self.session.send_client_content(
                            turns={"parts": [{"text": "[LANGUAGE POLICY] The previous mic transcript looked like Hindi or another unsupported language due to noise. Do NOT reply in Hindi or any language other than English (default) or Tamil. Ask briefly in English to repeat if unclear."}]},
                            turn_complete=False,
                        )
                    )
                except Exception:
                    pass
        return True

    async def _receive_audio(self):
        print("[VISION] ðŸ‘‚ Recv started")
        out_buf, in_buf = [], []

        try:
            while True:
                async for response in self.session.receive():

                    if response.data:
                        if self._interrupted:
                            pass  # discard: interrupted
                        else:
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                            # (24000 Hz Ã— 2 bytes/sample Ã— 0.05 s = 2400 bytes per slice)
                            _audio_data = response.data
                            _SLICE = 2400
                            for _i in range(0, len(_audio_data), _SLICE):
                                self.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])

                    if response.server_content:
                        sc = response.server_content

                        if sc.output_transcription and sc.output_transcription.text:
                            txt = _clean_transcript(sc.output_transcription.text)
                            if txt and txt != (out_buf[-1] if out_buf else ""):
                                out_buf.append(txt)

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = _clean_transcript(sc.input_transcription.text)
                            if txt:
                                if not self._handle_disallowed_script_input(txt):
                                    in_buf.append(txt)
                                self._last_user_speech = time.monotonic()
                                if self._wake.enabled:
                                    if self._wake.in_command_window:
                                        self._wake.note_user_activity()
                                    elif not self._local_wake.available:
                                        self._wake.process_transcript(txt, source="live")

                        if sc.turn_complete:
                            if self._turn_done_event:
                                self._turn_done_event.set()

                            # If this turn_complete ends an interrupted response, clear the
                            # flag and skip all further processing for that turn.
                            if self._interrupted:
                                self._interrupted = False
                                in_buf  = []
                                out_buf = []
                                continue

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                self.ui.write_log(f"You: {full_in}")
                                self._session_log.append(f"User: {full_in}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            if full_out:
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "VISION",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            out_buf = []

                            # Vision injection: model finished tool-response turn â†’ now send the image
                            if self._pending_vision and self.session:
                                import base64 as _b64
                                img_b, mime_t, question, angle = self._pending_vision
                                self._pending_vision = None
                                b64 = _b64.b64encode(img_b).decode("ascii")
                                print(f"[Vision] ðŸ“¤ {len(img_b):,} bytes (angle={angle}) â†’ main session")
                                await self.session.send_client_content(
                                    turns={"parts": [
                                        {"inline_data": {"mime_type": mime_t, "data": b64}},
                                        {"text": question},
                                    ]},
                                    turn_complete=True,
                                )
                                # Mark next turn_complete behaviour depending on angle
                                if self._vision_cam_active:
                                    # Camera: keep busy until VISION finishes speaking the answer
                                    self._vision_cam_active    = False
                                    self._vision_close_pending = True
                                else:
                                    # Screen-only: no camera to close; release busy flag now
                                    self._vision_busy = False
                            elif self._vision_close_pending:
                                # This turn_complete IS the vision answer â€” close camera + release busy flag
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                asyncio.create_task(_cam_close())

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            print(f"[VISION] ðŸ“ž {fc.name}")
                            fr = await self._execute_tool(fc)
                            fn_responses.append(fr)
                        await self.session.send_tool_response(
                            function_responses=fn_responses
                        )
        except Exception as e:
            print(f"[VISION] âŒ Recv: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print("[VISION] ðŸ”Š Play started")

        stream = sd.RawOutputStream(
            samplerate=RECEIVE_SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            blocksize=CHUNK_SIZE,
        )
        stream.start()

        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.1
                    )
                except asyncio.TimeoutError:
                    if (
                        self._turn_done_event
                        and self._turn_done_event.is_set()
                        and self.audio_in_queue.empty()
                    ):
                        self.set_speaking(False)
                        self._turn_done_event.clear()
                    continue

                self.set_speaking(True)

                # Batch all immediately-available chunks into one write to reduce
                # thread-pool round-trips (was one asyncio.to_thread per 50ms slice).
                # Cap at ~200 ms so interrupt() still stops audio within ~200 ms.
                batch = bytearray(chunk)
                while len(batch) < 9600:   # 9600 bytes â‰ˆ 200 ms at 24 kHz / 16-bit mono
                    try:
                        batch.extend(self.audio_in_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

                try:
                    await asyncio.to_thread(stream.write, bytes(batch))
                except (RuntimeError, asyncio.CancelledError):
                    break   # executor shutting down â€” exit cleanly
        except Exception as e:
            print(f"[VISION] âŒ Play: {e}")
            raise
        finally:
            self.set_speaking(False)
            stream.stop()
            stream.close()

    # â”€â”€ Morning briefing â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _send_startup_briefing(self) -> None:
        """
        Two-phase briefing optimized for speed:
          Phase 1 â€” instant greeting (no tools) â†’ speech starts in <1s
          Phase 2 â€” news pre-fetched in a background thread while Phase 1 plays,
                    delivered as ready text (no Gemini tool-call round-trip) and
                    shown on the UI content panel. Waits for turn_complete event
                    instead of a fixed sleep so there is no unnecessary gap.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _normalize_allowed_language(_val("language"))
        name = _val("name")
        time_str = datetime.now().strftime("%H:%M")

        # Start fetching news immediately â€” runs in parallel while phase 1 plays
        loop = asyncio.get_event_loop()
        news_future = loop.run_in_executor(None, _fetch_news_sync, "top world news today")

        await asyncio.sleep(0.3)
        if not self.session:
            return

        # â”€â”€ Phase 1: instant greeting â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        lang_clause = f" Respond strictly in {lang} (English or Tamil only; never Indonesian, Malay, or any other language)."
        name_clause = f" Address the user as {name}." if name else ""

        # Inject last session context if available â€” pop removes it so it's never repeated
        last = await asyncio.to_thread(pop_last_session)
        session_clause = ""
        if last:
            try:
                _delta = (datetime.now() - datetime.strptime(last["date"], "%Y-%m-%d")).days
                _when  = "earlier today" if _delta == 0 else ("yesterday" if _delta == 1 else f"{_delta} days ago")
            except Exception:
                _when = "last time"
            session_clause = (
                f" Also briefly and naturally mention that {_when}: {last['summary']}"
            )

        p1 = (
            f"Greet the user warmly, mention it is {time_str}, and say you are fetching today's news now.{session_clause} "
            f"Keep it to 2 short sentences max. Do not call any tools.{lang_clause}{name_clause}"
        )

        # Clear the turn-done event so we can wait for Phase 1 to finish
        if self._turn_done_event:
            self._turn_done_event.clear()

        await self.session.send_client_content(
            turns={"parts": [{"text": p1}]},
            turn_complete=True,
        )
        self.ui.write_log("SYS: Briefing phase 1 (greeting) sent.")

        # â”€â”€ Phase 2: fire as soon as Phase 1 audio is done â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
        async def _deliver_news():
            try:
                lang_str = f" Respond strictly in {lang} (English or Tamil only; never Indonesian, Malay, or any other language)."

                # Wait for news fetch (already running) and Phase 1 turn-complete
                # in parallel â€” whichever takes longer determines the wait time
                news_done   = asyncio.wrap_future(news_future)
                turn_waited = False
                if self._turn_done_event:
                    try:
                        await asyncio.wait_for(self._turn_done_event.wait(), timeout=6.0)
                        turn_waited = True
                    except asyncio.TimeoutError:
                        pass

                # Extra buffer: turn_complete fires when Gemini finishes *generating*
                # Phase 1, but audio may still be playing.  Waiting a beat here
                # prevents Phase 2 audio from arriving while Phase 1 is mid-sentence
                # (which sounds like a "repeated first response" to the user).
                if turn_waited:
                    await asyncio.sleep(0.8)
                else:
                    await asyncio.sleep(1.0)

                try:
                    news_text = await asyncio.wait_for(news_done, timeout=8.0)
                except Exception as e:
                    self.ui.write_log(f"SYS: News fetch timed out/failed: {e!r}")
                    news_text = ""

                if not self.session:
                    return

                failed = (not news_text) or news_text.startswith(
                    ("No news found", "Search failed", "Please provide")
                )
                if not failed:
                    # Show on UI content panel immediately
                    self.ui.show_content("NEWS — top world news today", news_text)

                    p2 = (
                        f"[BRIEFING] Here are today's top news headlines:\n{news_text}\n\n"
                        "Pick ONE headline, summarise it in one sentence, then say the full list "
                        f"is displayed on screen. Do not call any tools.{lang_str}"
                    )
                else:
                    self.ui.write_log(
                        f"SYS: News unavailable — backend returned: {news_text[:120]!r}"
                    )
                    p2 = (
                        "News headlines could not be fetched right now. "
                        f"Let the user know briefly.{lang_str}"
                    )

                await self.session.send_client_content(
                    turns={"parts": [{"text": p2}]},
                    turn_complete=True,
                )
                self.ui.write_log("SYS: Briefing phase 2 (news) sent.")
            except Exception as e:
                print(f"[Briefing] Phase 2 error: {e}")
                self.ui.write_log(f"SYS: Briefing phase 2 failed: {e}")

        asyncio.create_task(_deliver_news())

    # â”€â”€ Session memory â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _save_session_summary(self) -> None:
        """Summarise the current session in 1-2 sentences and save to long_term.json."""
        log = self._session_log
        if len(log) < 3:          # need at least one exchange to be worth saving
            return
        self._session_log = []    # reset immediately so the next session starts clean

        memory = load_memory()
        lang_entry = memory.get("identity", {}).get("language", {})
        lang = _normalize_allowed_language(lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry))

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 1-2 sentences in {lang}. "
            "Focus on what the user accomplished or discussed. "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        try:
            from google import genai as _genai
            client = _genai.Client(api_key=_get_api_key())
            resp   = await asyncio.to_thread(
                client.models.generate_content,
                model="gemini-3.5-flash-lite",
                contents=prompt,
            )
            summary = (resp.text or "").strip()
            if summary:
                save_session_summary(summary, lang)
        except Exception as e:
            print(f"[Memory] âš ï¸ Session summary failed: {e}")

    # â”€â”€ System monitor â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            if not alert or not self.session:
                continue
            # Don't interrupt an active conversation
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or (time.monotonic() - self._last_user_speech) < 10:
                continue
            try:
                await self.session.send_client_content(
                    turns={"parts": [{"text": alert}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[Monitor] âš ï¸ Could not send alert: {e}")

    # â”€â”€ Background monitor â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session:
                # Don't interrupt if user spoke recently or VISION is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = _normalize_allowed_language(lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e))
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self.session.send_client_content(
                                turns={"parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            self.ui.write_log(f"SYS: Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] âš ï¸ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # â”€â”€ Proactive mode â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules â€” Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            if not self._proactive.should_trigger(self._last_user_speech):
                continue

            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                await self.session.send_client_content(
                    turns={"parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                self.ui.write_log("SYS: Proactive check-in.")
            except Exception as e:
                print(f"[Proactive] âš ï¸ {e}")

    # â”€â”€ Phone audio relay â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s â†’ phone mic inactive, give PC mic back
                self._phone_active = False
                self._wake.set_phone_active(False)
                continue
            self._phone_active = True   # phone is streaming â€” silence PC mic
            self._wake.set_phone_active(True)
            with self._speaking_lock:
                speaking = self._is_speaking
            if not speaking and not self.ui.muted:
                try:
                    self.out_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    pass

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    # â”€â”€ dashboard command relay â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def _process_dashboard_commands(self) -> None:
        while True:
            try:
                text = await asyncio.wait_for(
                    self._dashboard._command_queue.get(), timeout=0.5
                )
                if not text:
                    continue
                # Wait up to 8s for session to become ready after a wake
                for _ in range(80):
                    if self.session:
                        break
                    await asyncio.sleep(0.1)
                if self.session:
                    await self.session.send_client_content(
                        turns={"parts": [{"text": text}]},
                        turn_complete=True,
                    )
                    self.ui.write_log(f"[Web]: {text}")
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.TimeoutError:
                pass
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # â”€â”€ main loop â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    async def run(self):
        self._loop = asyncio.get_event_loop()

        # Start dashboard (optional â€” needs: pip install fastapi "uvicorn[standard]" cryptography)
        try:
            from dashboard.server import DashboardServer
            self._dashboard = DashboardServer()
            self._dashboard.set_connect_callback(self._on_phone_connected)
            asyncio.create_task(self._dashboard.serve())
            # Runs for the whole lifetime, not just inside an active session
            asyncio.create_task(self._process_dashboard_commands())
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        while True:
            try:
                print("[VISION] Connecting...")
                self.ui.set_state("THINKING")
                config = self._build_config()

                # Fresh client on every reconnect â€” avoids stale HTTP session state
                # v1alpha carries the enhanced audio features (affective dialog,
                # proactive audio); if they get rejected we fall back to v1beta.
                client = genai.Client(
                    api_key=_get_api_key(),
                    http_options={"api_version": "v1alpha" if self._enhanced_live else "v1beta"}
                )

                async with (
                    client.aio.live.connect(model=LIVE_MODEL, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=200)
                    self._turn_done_event = asyncio.Event()

                    # Reset transient state that must not carry over from a previous session
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False

                    print("[VISION] Connected.")
                    self.ui.set_state("LISTENING")
                    self.ui.write_log("SYS: VISION online.")

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "status", "state": "active"})

                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_system_monitor())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_proactive_mode())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Morning briefing â€” fires once per process launch (if enabled)
                    if not self._briefing_sent and get_brief_enabled():
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown â€” resulting in "executor after shutdown" errors).
                err_str = str(e)
                print(f"[VISION] Error ({type(e).__name__}): {e}")
                traceback.print_exc()

                # Enhanced audio features rejected by the server (preview API
                # drift) â€” drop them and reconnect with the plain config.
                if self._enhanced_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "affective" in err_str.lower()
                    or "proactiv" in err_str.lower()
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                ):
                    self._enhanced_live = False
                    self.ui.write_log(
                        "SYS: Advanced audio features unavailable â€” reconnecting without them."
                    )
                    continue

                # Invalid API key â€” stop hammering the API, prompt re-configuration
                if "API key not valid" in err_str or "1007" in err_str:
                    self.ui.write_log("ERR: API key invalid â€” please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    print("[VISION] New API key saved â€” reconnecting...")
                    _conn_backoff = 3
                    continue

                # Network / timeout errors â€” log clearly and back off
                is_net_err = any(k in err_str for k in (
                    "TimeoutError", "timed out", "getaddrinfo", "CancelledError",
                    "ConnectionRefusedError", "OSError", "Cannot connect",
                ))
                if is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    self.ui.write_log(
                        f"NET: BaÄŸlantÄ± kurulamadÄ± â€” {_conn_backoff}s sonra tekrar deneniyor. "
                        "(VPN gerekiyor olabilir)"
                    )
                else:
                    self._conn_backoff = 3
            finally:
                self.session = None
                # Only save if there was a real conversation (â‰¥3 turns)
                if len(self._session_log) >= 3:
                    asyncio.create_task(self._save_session_summary())

            self.set_speaking(False)
            self.ui.set_state("SLEEPING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "sleeping"})

            delay = getattr(self, "_conn_backoff", 3)
            print(f"[VISION] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--autostart", action="store_true", help="Launched automatically on login")
    args, _ = parser.parse_known_args(argv)

    try:
        if BASE_DIR.is_dir():
            os.chdir(BASE_DIR)
    except Exception:
        pass

    instance_lock = SingleInstanceLock()
    if not instance_lock.acquire():
        pid_info = f" (pid={instance_lock.existing_pid})" if instance_lock.existing_pid else ""
        print(f"[AUTOSTART] Another VISION instance is already running{pid_info}")
        focus_existing_window("VISION")
        return

    try:
        ui = VISIONUI("face.png")
        if args.autostart:
            print("[AUTOSTART] Launched via login auto-start")
            ui.write_log("SYS: [AUTOSTART] Launched via login auto-start.")

        def runner():
            ui.wait_for_api_key()
            VISION = VISIONLive(ui)
            try:
                asyncio.run(VISION.run())
            except KeyboardInterrupt:
                print("\n[VISION] Shutting down...")
            finally:
                VISION._global_ptt.stop()
                VISION._water_reminder.stop()
                VISION._reminder_scheduler.stop()
                VISION._ambient.stop()
                VISION._clipboard_watcher.stop()
                VISION._task_watcher.stop()
                try:
                    import plugins.whatsapp_monitor as _wm

                    _wm.stop_monitoring()
                except Exception:
                    pass

        threading.Thread(target=runner, daemon=True).start()
        ui.root.mainloop()
    finally:
        instance_lock.release()

if __name__ == "__main__":
    main()