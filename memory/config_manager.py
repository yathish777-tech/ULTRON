import json
import os
import sys
from pathlib import Path

def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent

BASE_DIR    = get_base_dir()
CONFIG_DIR  = BASE_DIR / "config"
CONFIG_FILE = CONFIG_DIR / "api_keys.json"

def ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

def config_exists() -> bool:
    return CONFIG_FILE.exists()

def save_api_keys(gemini_api_key: str) -> None:
    ensure_config_dir()

    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    data["gemini_api_key"] = gemini_api_key.strip()

    CONFIG_FILE.write_text(
        json.dumps(data, indent=2),
        encoding="utf-8"
    )

def load_api_keys() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"âŒ Failed to load api_keys.json: {e}")
        return {}

def get_gemini_key() -> str | None:
    """Return Gemini API key from GEMINI_API_KEY env var or local gitignored config/api_keys.json."""
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key and env_key != "YOUR_GEMINI_API_KEY_HERE":
        return env_key
    raw = str(load_api_keys().get("gemini_api_key", "") or "").strip()
    if raw and raw != "YOUR_GEMINI_API_KEY_HERE":
        return raw
    return None

def is_configured() -> bool:
    key = get_gemini_key()
    return bool(key and len(key) > 15)


def needs_first_time_setup() -> bool:
    """Return True only when no valid Gemini API key is configured anywhere."""
    return not is_configured()


def get_assistant_name() -> str:
    """Return the configured assistant name, or 'VISION' if not set."""
    return (load_api_keys().get("assistant_name") or "VISION").strip() or "VISION"


def get_user_name() -> str:
    """Return the configured user name for addressing (raw, may be empty)."""
    return str(load_api_keys().get("user_name", "") or "").strip()


def get_owner_name(default: str = "User") -> str:
    """
    Single source of truth for the owner/user display and speech name.
    Reads VISION_OWNER_NAME env var or `user_name` saved by CUSTOMISE ASSISTANT /
    first-time setup, defaulting to `default` ('User') only when unset.
    """
    env_name = os.environ.get("VISION_OWNER_NAME", "").strip()
    if env_name:
        return env_name
    saved = get_user_name()
    return saved if saved else default


def save_assistant_config(assistant_name: str, user_name: str) -> None:
    """Persist assistant name and user name to config."""
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["assistant_name"] = assistant_name.strip() or "VISION"
    data["user_name"] = user_name.strip()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_brief_enabled() -> bool:
    return load_api_keys().get("morning_brief_enabled", True)


def save_brief_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["morning_brief_enabled"] = enabled
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_wake_enabled() -> bool:
    """Return persisted wake-word preference (safe default: False)."""
    return bool(load_api_keys().get("wake_word_enabled", False))


def save_wake_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["wake_word_enabled"] = bool(enabled)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_dynamic_island_enabled() -> bool:
    """Return persisted Dynamic Island visibility preference (default: False)."""
    return bool(load_api_keys().get("dynamic_island_enabled", False))


def save_dynamic_island_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["dynamic_island_enabled"] = bool(enabled)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_dynamic_island_pos() -> dict[str, int] | None:
    """Return persisted {'x': int, 'y': int} Dynamic Island position, or None."""
    raw = load_api_keys().get("dynamic_island_pos")
    if isinstance(raw, dict) and "x" in raw and "y" in raw:
        try:
            return {"x": int(raw["x"]), "y": int(raw["y"])}
        except Exception:
            return None
    return None


def save_dynamic_island_pos(x: int, y: int) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["dynamic_island_pos"] = {"x": int(x), "y": int(y)}
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_allowed_languages() -> list[str]:
    """Return allowed assistant language codes, defaulting safely to ['en', 'ta']."""
    raw = load_api_keys().get("allowed_languages")
    if isinstance(raw, list):
        cleaned = [str(x).strip().lower() for x in raw if str(x).strip().lower() in ("en", "ta")]
        if cleaned:
            return cleaned
    return ["en", "ta"]


def get_ui_theme() -> str:
    """Return persisted HUD theme preset name (default: 'neuron')."""
    raw = load_api_keys().get("ui_theme")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().lower().replace("_", "-")
    return "neuron"


def save_ui_theme(theme_name: str) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["ui_theme"] = (theme_name or "neuron").strip().lower().replace("_", "-")
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_ptt_global_hotkey() -> str:
    """Return configured global PTT hotkey (default: 'f8')."""
    raw = load_api_keys().get("ptt_global_hotkey")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().lower()
    return "f8"


def save_ptt_global_hotkey(hotkey: str) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["ptt_global_hotkey"] = (hotkey or "f8").strip().lower()
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_dynamic_island_mode() -> str:
    """Return persisted Dynamic Island size mode ('small' | 'medium' | 'large')."""
    raw = str(load_api_keys().get("dynamic_island_mode", "medium")).strip().lower()
    return raw if raw in ("small", "medium", "large") else "medium"


def save_dynamic_island_mode(mode: str) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    norm = (mode or "medium").strip().lower()
    data["dynamic_island_mode"] = norm if norm in ("small", "medium", "large") else "medium"
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_water_reminder_enabled() -> bool:
    """Return persisted 30-minute water reminder toggle (default: True)."""
    return bool(load_api_keys().get("water_reminder_enabled", True))


def save_water_reminder_enabled(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["water_reminder_enabled"] = bool(enabled)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_reduced_motion() -> bool:
    """Return persisted reduced-motion UI preference (default: False)."""
    return bool(load_api_keys().get("reduced_motion", False))


def save_reduced_motion(enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["reduced_motion"] = bool(enabled)
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")


def get_plugin_enabled(plugin_name: str) -> bool:
    """Plugins are enabled by default the moment they're discovered (opt-out model)."""
    return load_api_keys().get("plugins_enabled", {}).get(plugin_name, True)


def save_plugin_enabled(plugin_name: str, enabled: bool) -> None:
    ensure_config_dir()
    data: dict = {}
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    plugins_cfg = data.get("plugins_enabled")
    if not isinstance(plugins_cfg, dict):
        plugins_cfg = {}
    plugins_cfg[plugin_name] = enabled
    data["plugins_enabled"] = plugins_cfg
    CONFIG_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")