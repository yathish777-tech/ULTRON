# VISION — Neuron Systems Personal AI

**VISION** is a Windows-first, voice-driven AI desktop command center built with **PyQt6** and **Google Gemini Live API**. It combines low-latency real-time voice interaction, bilingual English/Tamil support, a movable **iOS Liquid Glass Dynamic Island**, system automation, WhatsApp monitoring, developer co-pilot tools, and a customizable neural HUD — all designed to be cleanly shareable with zero hardcoded personal names or API keys.

---

## Features

### Voice, Language & HUD
- **Real-Time Voice + Global Push-to-Talk (`Right Alt`):** Hold `Right Alt` (or `V` / the HUD `V · PTT` button) from any window — even when minimized — with automatic barge-in/interrupt and configurable hotkey in `config/api_keys.json` (`ptt_global_hotkey`).
- **Wake Word (`"Hey VISION"` / `"Hi VISION"`):** Local wake gating with echo suppression and PTT pause hook.
- **Strict Bilingual Support (English & Tamil):** Defaults to English and responds in Tamil whenever you speak or request Tamil — prevents language drift on noisy transcripts.
- **Neuron Systems 3-Column HUD:** Switchable **Neuron**, **Holo Amber (Dark Blue + Yellow)**, and **Arc Cyan** themes, live system gauges (CPU/MEM/GPU/DISK), network area graph, communications log, reduced-motion mode, and system tray icon.
- **Movable Dynamic Island (`Small` / `Medium` / `Large`):** Frameless, always-on-top Liquid Glass pill with edge snapping, quick Mute/PTT/Screenshot controls, live status toasts, ambient sound toggle, and a **Now-Playing** strip (Prev / Play-Pause / Next via WinRT SMTC) in `Large` mode.

### Productivity & Automation
- **Custom Work Modes & Routines:** GUI editor (`Work Modes`) + voice runner (`"turn on Coding Mode"`, `"Night Mode"`, `"Wrap Up"`, or your own custom setups) supporting focus-first apps, VS Code folders (full Windows paths supported), a separate **Files / PDFs** slot, brightness, media pause, ambient sound, and Dynamic Island size — executed non-blocking on a background thread.
- **100% Voice-Only VS Code Folder Launcher:** Say `"Open the 3MAN folder from Desktop in VS Code"` (English or Tamil) without typing paths.
- **Real-Time WhatsApp Monitor:** Polls every `1.0s` via Windows Toast Notification Listener (`winsdk`, with UIA unread fallback), sanitizes emoji/bold Unicode sender names for speech, suppresses unchanged unread toasts, and announces new messages aloud **even when the microphone is muted** (queuing only during active PTT).
- **WhatsApp Open / Share / Call:** Open chats, share links/latest screenshots (proper clipboard ordering with `CF_DIB`), and initiate voice/video calls.
- **YouTube Standalone PWA Reuse:** Plays songs silently in the installed YouTube app window without flashing Start Menu or pressing the `Win` key; detects existing Edge/Chrome PWA windows (including SMTC match) and reuses/replaces them so duplicate windows never pile up.
- **Smart Clipboard History & Bilingual Transform:** Persistent 15-item ring buffer (`#1`, `#2`, pinning, Gemini-targeted paste) plus instant `to_tamil`, `to_english`, `rewrite_polite`, and `rewrite_short` transforms written right back to your clipboard.
- **Persistent Reminders & 30-Min Water Reminder:** Restart-safe reminder scheduler (`memory/reminders.json`) and periodic hydration reminders addressed to your configured name.
- **Ambient Focus Soundscapes:** Procedural zero-asset looping audio (`rain`, `brown_noise`, `lofi_hum`) with automatic volume ducking while VISION speaks.

### Developer & System Co-Pilot
- **Screen Doctor:** Captures the active foreground window (or full screen), diagnoses visible errors/code/stack traces with Gemini, speaks a concise summary, and copies any suggested fix straight to your clipboard.
- **Git Co-Pilot:** Read-only `status`, `diff_stat`, `recent_commits`, and `branch` voice summaries (defaults to active workspace or repo root) with `CREATE_NO_WINDOW`.
- **App-Specific Volume Mixer:** Adjust or mute individual apps (`chrome`, `edge`, `youtube`, `whatsapp`, `spotify`, `vscode`, etc.) via `pycaw` without touching master system volume.
- **Workspace Snapshots ("Brain Dump"):** Save open window titles/processes, latest 3 clipboard items, and a voice note; restore asynchronously later with a spoken recap of where you left off.
- **Doc Reader (TL;DR & Ask):** Summarizes or answers questions about `.pdf`, `.txt`, and `.md` files (auto-picks your most recent download when no path is given).
- **Task Watcher:** Background folder-stability (`Downloads`) and process-exit watcher that toasts and announces completion proactively — even while the mic is muted.
- **System Controls & Autostart:** Volume/brightness (`0–100%`), 3-tier `Win + A` / SMTC media controls, Wi-Fi & Bluetooth status/toggles, timestamped screenshots, focus-first `open_app`, AI chat opener (Gemini / ChatGPT / Claude), Windows login autostart, and single-instance mutex guard.

---

## Prerequisites

- **Windows 11** (Windows 10 supported for core features)
- **Python 3.10+** (3.12 recommended)
- A free **Google AI Studio Gemini API Key** from <https://aistudio.google.com/apikey>
- Microphone & speakers/headphones (optional: Edge/Chrome YouTube PWA for standalone playback)

---

## Clone & Setup

1. **Clone the repository**
   ```powershell
   git clone <your-repo-url>
   cd VISION
   ```

2. **Create and activate a virtual environment**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. **Install dependencies**
   ```powershell
   pip install -r requirements.txt
   ```

4. **Launch VISION**
   ```powershell
   python main.py
   ```

5. **First-Time Setup (Shown Once Only)**
   On a fresh clone with no API key configured, VISION displays a clean **First-Time Setup** screen asking for:
   - **Your Name** (`OWNER / USER NAME`, e.g., `Alex`) — VISION uses this everywhere (voice greetings, WhatsApp alerts, water reminders, and the HUD footer).
   - **Google AI Studio Gemini API Key** — masked password input saved locally to `config/api_keys.json` (gitignored).
   - **Operating System** — auto-detected.

   On every subsequent launch, VISION detects your saved key (or `GEMINI_API_KEY` environment variable) and boots straight into the HUD with **zero prompts**.

---

## Customizing Name, Theme & Hotkey Later

Open **Settings → Customise Assistant** inside the HUD to update:
- **Assistant Name** (default: `VISION`)
- **Owner / User Name** — immediately persists to `config/api_keys.json`, updates the HUD footer, updates WhatsApp/water reminders, and sends a live identity update to the active Gemini session (no restart required).
- **HUD Theme / Accent Color** — choose **NEURON**, **HOLO**, **CYAN**, or a custom hex color on the hue wheel.

Optional environment variables (see `.env.example`):
- `GEMINI_API_KEY` — overrides the API key stored in `config/api_keys.json`
- `VISION_OWNER_NAME` — overrides `user_name` stored in `config/api_keys.json`

Template config: `config/api_keys.json.example` (contains placeholder values only).

---

## Privacy & Git Safety

Your personal data and secrets stay strictly local and are excluded from Git by `.gitignore`:
- `config/api_keys.json` (API key, personal name, preferences)
- `.env`
- `memory/*.json` (task history, clipboard history, work modes, reminders, workspace snapshots)
- `screenshots/` and `*.log`

Always run `git status` before pushing to confirm no personal files are staged.
