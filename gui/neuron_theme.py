"""
Neuron Systems HUD theme tokens, state badge definitions, and Qt stylesheet builders.

Zero third-party dependencies beyond PyQt6 (and Python standard library).
"""
from __future__ import annotations

import colorsys
import platform
from typing import Any

from PyQt6.QtGui import QColor, QFont

_OS = platform.system()

DEFAULT_THEME_NAME = "neuron"

# Clean sans-serif for headers/buttons and monospace for telemetry/clock/logs.
FONT_UI_FAMILY = {
    "Windows": "Segoe UI",
    "Darwin": "Helvetica Neue",
}.get(_OS, "Sans Serif")

FONT_MONO_FAMILY = {
    "Windows": "Consolas",
    "Darwin": "Menlo",
}.get(_OS, "Monospace")


def ui_font(size: int = 9, bold: bool = False) -> QFont:
    """Return a clean sans-serif font for headers, buttons, and labels."""
    weight = QFont.Weight.Bold if bold else QFont.Weight.Normal
    return QFont(FONT_UI_FAMILY, size, weight)


def mono_font(size: int = 9, bold: bool = False) -> QFont:
    """Return a crisp monospace font for telemetry, clock, readouts, and logs."""
    weight = QFont.Weight.Bold if bold else QFont.Weight.Normal
    return QFont(FONT_MONO_FAMILY, size, weight)


# Default "neuron" HUD palette: deep slate/navy canvas, translucent card surfaces,
# 1px hairline borders, primary cyan telemetry accent, and amber/gold active accent.
NEURON_THEME: dict[str, str] = {
    "NAME":           "neuron",
    "BG":             "#050a12",
    "DARK":           "#070f1b",
    "PANEL":          "#0b1524",
    "PANEL2":         "#101f35",
    "PANEL_SURFACE":  "rgba(11, 21, 36, 218)",
    "PANEL2_SURFACE": "rgba(16, 31, 53, 224)",
    "BAR_BG":         "#0d1b2e",
    "BORDER":         "#16314c",
    "BORDER_A":       "#1c4063",
    "BORDER_B":       "#265985",
    "PRI":            "#22d3ee",
    "PRI_DIM":        "#0891b2",
    "PRI_GHO":        "#0a2c40",
    "SYNAPSE":        "#1a5075",
    "GRID":           "#0d2236",
    "ACC":            "#f59e0b",
    "ACC2":           "#fbbf24",
    "GREEN":          "#10b981",
    "GREEN_D":        "#059669",
    "RED":            "#ef4444",
    "MUTED_C":        "#f43f5e",
    "TEXT":           "#cbd5e1",
    "TEXT_MED":       "#94a3b8",
    "TEXT_DIM":       "#64748b",
    "WHITE":          "#f1f5f9",
    "FONT_UI":        FONT_UI_FAMILY,
    "FONT_MONO":      FONT_MONO_FAMILY,
}

# Classic deep-black / pure-cyan fallback palette.
ARC_CYAN_THEME: dict[str, str] = {
    "NAME":           "arc-cyan",
    "BG":             "#00060a",
    "DARK":           "#000d14",
    "PANEL":          "#010d14",
    "PANEL2":         "#01121c",
    "PANEL_SURFACE":  "rgba(1, 13, 20, 224)",
    "PANEL2_SURFACE": "rgba(1, 18, 28, 230)",
    "BAR_BG":         "#011824",
    "BORDER":         "#0d3347",
    "BORDER_A":       "#0f4060",
    "BORDER_B":       "#1a5c7a",
    "PRI":            "#00d4ff",
    "PRI_DIM":        "#007a99",
    "PRI_GHO":        "#001f2e",
    "SYNAPSE":        "#0c4a66",
    "GRID":           "#041a26",
    "ACC":            "#ff6b00",
    "ACC2":           "#ffcc00",
    "GREEN":          "#00ff88",
    "GREEN_D":        "#00aa55",
    "RED":            "#ff3355",
    "MUTED_C":        "#ff3366",
    "TEXT":           "#8ffcff",
    "TEXT_MED":       "#5ab8cc",
    "TEXT_DIM":       "#3a8a9a",
    "WHITE":          "#d8f8ff",
    "FONT_UI":        FONT_UI_FAMILY,
    "FONT_MONO":      FONT_MONO_FAMILY,
}

# Holographic Amber Sphere HUD palette: deep obsidian framing, crisp warm amber/bronze borders,
# high-contrast cream-gold typography, and luminous golden orbital accents.
HOLO_AMBER_THEME: dict[str, str] = {
    "NAME":           "holo-amber",
    "BG":             "#060609",
    "DARK":           "#0a080d",
    "PANEL":          "#110e13",
    "PANEL2":         "#18131a",
    "PANEL_SURFACE":  "rgba(17, 14, 19, 232)",
    "PANEL2_SURFACE": "rgba(24, 19, 26, 238)",
    "BAR_BG":         "#1f170d",
    "BORDER":         "#4d371a",
    "BORDER_A":       "#6e4d23",
    "BORDER_B":       "#a87630",
    "PRI":            "#ffc040",
    "PRI_DIM":        "#e07b10",
    "PRI_GHO":        "#30200a",
    "SYNAPSE":        "#a66d20",
    "GRID":           "#21170a",
    "ACC":            "#ff7a00",
    "ACC2":           "#ffe8a8",
    "GREEN":          "#10b981",
    "GREEN_D":        "#059669",
    "RED":            "#ef4444",
    "MUTED_C":        "#f43f5e",
    "TEXT":           "#faebd0",
    "TEXT_MED":       "#dfc296",
    "TEXT_DIM":       "#b09164",
    "WHITE":          "#fff2cc",
    "FONT_UI":        FONT_UI_FAMILY,
    "FONT_MONO":      FONT_MONO_FAMILY,
}

THEMES: dict[str, dict[str, str]] = {
    "neuron":     NEURON_THEME,
    "arc-cyan":   ARC_CYAN_THEME,
    "holo-amber": HOLO_AMBER_THEME,
}

HUE_LINKED_KEYS: tuple[str, ...] = (
    "BG", "DARK", "PANEL", "PANEL2", "BAR_BG",
    "BORDER", "BORDER_A", "BORDER_B",
    "PRI", "PRI_DIM", "PRI_GHO", "SYNAPSE", "GRID",
    "TEXT", "TEXT_MED", "TEXT_DIM", "WHITE",
)


STATE_BADGES: dict[str, dict[str, Any]] = {
    "STANDBY": {
        "key":             "STANDBY",
        "label":           "STANDBY",
        "bracketed":       "[ STANDBY ]",
        "subtitle":        "NEURON CORE · READY",
        "color":           "#38bdf8",
        "bg":              "rgba(11, 34, 56, 200)",
        "border":          "#1e5b86",
        "glow":            "#22d3ee",
        "core_accent":     "#22d3ee",
        "secondary":       "#0891b2",
        "pulse_speed":     0.6,
    },
    "LISTENING": {
        "key":             "LISTENING",
        "label":           "LISTENING",
        "bracketed":       "[ LISTENING ]",
        "subtitle":        "VOICE LINK · ACTIVE",
        "color":           "#22d3ee",
        "bg":              "rgba(8, 51, 68, 215)",
        "border":          "#22d3ee",
        "glow":            "#22d3ee",
        "core_accent":     "#22d3ee",
        "secondary":       "#10b981",
        "pulse_speed":     1.1,
    },
    "PTT": {
        "key":             "PTT",
        "label":           "PTT",
        "bracketed":       "[ PTT ]",
        "subtitle":        "PUSH-TO-TALK · ARMED",
        "color":           "#38bdf8",
        "bg":              "rgba(14, 48, 86, 225)",
        "border":          "#38bdf8",
        "glow":            "#7dd3fc",
        "core_accent":     "#38bdf8",
        "secondary":       "#fbbf24",
        "pulse_speed":     1.4,
    },
    "WAKE": {
        "key":             "WAKE",
        "label":           "WAKE",
        "bracketed":       "[ WAKE ]",
        "subtitle":        "WAKE WORD · DETECTED",
        "color":           "#10b981",
        "bg":              "rgba(6, 54, 42, 220)",
        "border":          "#10b981",
        "glow":            "#34d399",
        "core_accent":     "#10b981",
        "secondary":       "#22d3ee",
        "pulse_speed":     1.5,
    },
    "SPEAKING": {
        "key":             "SPEAKING",
        "label":           "SPEAKING",
        "bracketed":       "[ SPEAKING ]",
        "subtitle":        "AUDIO OUTPUT · TRANSMITTING",
        "color":           "#fbbf24",
        "bg":              "rgba(66, 38, 10, 215)",
        "border":          "#f59e0b",
        "glow":            "#fbbf24",
        "core_accent":     "#f59e0b",
        "secondary":       "#22d3ee",
        "pulse_speed":     1.8,
    },
    "THINKING": {
        "key":             "THINKING",
        "label":           "THINKING",
        "bracketed":       "[ THINKING ]",
        "subtitle":        "SYNAPSE ENGINE · COMPUTING",
        "color":           "#fbbf24",
        "bg":              "rgba(52, 34, 12, 210)",
        "border":          "#d97706",
        "glow":            "#f59e0b",
        "core_accent":     "#fbbf24",
        "secondary":       "#22d3ee",
        "pulse_speed":     1.3,
    },
    "PROCESSING": {
        "key":             "PROCESSING",
        "label":           "PROCESSING",
        "bracketed":       "[ PROCESSING ]",
        "subtitle":        "TASK PIPELINE · RUNNING",
        "color":           "#38bdf8",
        "bg":              "rgba(12, 42, 68, 210)",
        "border":          "#0284c7",
        "glow":            "#38bdf8",
        "core_accent":     "#38bdf8",
        "secondary":       "#f59e0b",
        "pulse_speed":     1.35,
    },
    "MUTED": {
        "key":             "MUTED",
        "label":           "MUTED",
        "bracketed":       "[ MUTED ]",
        "subtitle":        "MICROPHONE · SILENCED",
        "color":           "#f43f5e",
        "bg":              "rgba(63, 15, 30, 210)",
        "border":          "#e11d48",
        "glow":            "#f43f5e",
        "core_accent":     "#f43f5e",
        "secondary":       "#64748b",
        "pulse_speed":     0.35,
    },
    "ERROR": {
        "key":             "ERROR",
        "label":           "ERROR",
        "bracketed":       "[ ERROR ]",
        "subtitle":        "SYSTEM FAULT · CHECK LOG",
        "color":           "#ef4444",
        "bg":              "rgba(69, 10, 14, 220)",
        "border":          "#dc2626",
        "glow":            "#ef4444",
        "core_accent":     "#ef4444",
        "secondary":       "#f59e0b",
        "pulse_speed":     1.6,
    },
}


def qcol(hex_color: str, alpha: int | None = None) -> QColor:
    """Create a QColor from a hex string, optionally overriding alpha (0-255)."""
    c = QColor(hex_color)
    if alpha is not None:
        c.setAlpha(max(0, min(255, int(alpha))))
    return c


def get_theme(name: str = DEFAULT_THEME_NAME) -> dict[str, str]:
    """Return a copy of the requested theme dictionary, falling back to 'arc-cyan' or 'neuron'."""
    key = (name or DEFAULT_THEME_NAME).strip().lower().replace("_", "-")
    base = THEMES.get(key) or THEMES.get("arc-cyan") or NEURON_THEME
    return dict(base)


def _hex_to_rgba_css(hex_color: str, alpha_255: int) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha_255})"


def shift_theme_accent(theme: dict[str, str], accent_hex: str) -> dict[str, str] | None:
    """
    Return a hue-shifted copy of `theme` matching `accent_hex`.
    Semantic accents (amber/gold ACC, GREEN, RED, MUTED_C) remain intact.
    """
    hx = (accent_hex or "").strip().lower()
    if not (hx.startswith("#") and len(hx) == 7):
        return None
    try:
        int(hx[1:], 16)
    except ValueError:
        return None

    def _hsv(h: str) -> tuple[float, float, float]:
        return colorsys.rgb_to_hsv(
            int(h[1:3], 16) / 255.0,
            int(h[3:5], 16) / 255.0,
            int(h[5:7], 16) / 255.0,
        )

    base_theme = get_theme(theme.get("NAME", DEFAULT_THEME_NAME))
    base_h = _hsv(base_theme["PRI"])[0]
    acc_h, acc_s, _ = _hsv(hx)
    dh = acc_h - base_h
    grey = acc_s < 0.08

    out = dict(theme)
    for key in HUE_LINKED_KEYS:
        src = base_theme.get(key)
        if not src or not src.startswith("#"):
            continue
        h, s, v = _hsv(src)
        if grey:
            s *= 0.15
        r, g, b = colorsys.hsv_to_rgb((h + dh) % 1.0, s, v)
        out[key] = "#{:02x}{:02x}{:02x}".format(
            int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5)
        )

    out["PANEL_SURFACE"] = _hex_to_rgba_css(out["PANEL"], 218)
    out["PANEL2_SURFACE"] = _hex_to_rgba_css(out["PANEL2"], 224)
    return out


def resolve_hud_state(state: str, muted: bool = False, speaking: bool = False) -> str:
    """Normalize raw runtime state strings to canonical Neuron HUD badge keys."""
    if muted:
        return "MUTED"
    if speaking:
        return "SPEAKING"

    norm = (state or "").strip().upper()
    if norm in ("", "IDLE", "SLEEPING", "INITIALISING", "INITIALIZING", "READY", "OFFLINE", "STANDBY"):
        return "STANDBY"
    if norm in ("LISTENING", "ACTIVE"):
        return "LISTENING"
    if norm in ("PTT", "PUSH_TO_TALK", "PUSH-TO-TALK"):
        return "PTT"
    if norm in ("WAKE", "WAKE_DETECTED"):
        return "WAKE"
    if norm in ("SPEAKING", "TALKING"):
        return "SPEAKING"
    if norm in ("THINKING",):
        return "THINKING"
    if norm in ("PROCESSING", "BUSY"):
        return "PROCESSING"
    if norm in ("MUTED",):
        return "MUTED"
    if norm in ("ERR", "ERROR", "FAULT", "FAILED"):
        return "ERROR"
    return "STANDBY"


def get_state_badge(
    state: str,
    muted: bool = False,
    speaking: bool = False,
    theme: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return badge styling metadata for the current HUD state."""
    key = resolve_hud_state(state, muted=muted, speaking=speaking)
    badge = dict(STATE_BADGES.get(key, STATE_BADGES["STANDBY"]))
    if theme and theme.get("NAME") == "holo-amber" and key not in ("MUTED", "ERROR"):
        badge["core_accent"] = "#ffe8a8" if key == "SPEAKING" else theme["PRI"]
        badge["secondary"] = theme["PRI_DIM"]
        badge["color"] = "#fff0c2" if key in ("SPEAKING", "PTT", "WAKE") else theme["PRI"]
        badge["bg"] = "rgba(40, 26, 8, 228)"
        badge["border"] = theme["PRI"] if key != "STANDBY" else theme["BORDER_B"]
        badge["glow"] = theme["ACC2"]
        return badge
    if theme and key in ("STANDBY", "LISTENING"):
        # Respect live custom accent shifts on primary cyan states.
        badge["core_accent"] = theme["PRI"]
        if key == "LISTENING":
            badge["color"] = theme["PRI"]
            badge["border"] = theme["PRI"]
            badge["glow"] = theme["PRI"]
        else:
            badge["border"] = theme["BORDER_B"]
            badge["glow"] = theme["PRI"]
    return badge


def build_window_stylesheet(theme: dict[str, str]) -> str:
    """Top-level window and central surface styling."""
    return (
        f"QMainWindow, QWidget#NeuronCentral {{"
        f"  background: {theme['BG']};"
        f"  color: {theme['TEXT']};"
        f"}}"
    )


def build_panel_stylesheet(
    theme: dict[str, str],
    object_name: str | None = None,
    elevated: bool = False,
    radius: int = 8,
    padding: str | None = None,
) -> str:
    """Translucent card/panel stylesheet with 1px hairline border."""
    bg = theme["PANEL2_SURFACE"] if elevated else theme["PANEL_SURFACE"]
    border = theme["BORDER_A"] if elevated else theme["BORDER"]
    sel = f"QFrame#{object_name}, QWidget#{object_name}" if object_name else "QFrame, QWidget"
    pad_css = f"padding: {padding};" if padding else ""
    return (
        f"{sel} {{"
        f"  background: {bg};"
        f"  border: 1px solid {border};"
        f"  border-radius: {radius}px;"
        f"  {pad_css}"
        f"}}"
    )


def build_badge_stylesheet(badge: dict[str, Any], radius: int = 5) -> str:
    """Centered/inline bracketed state badge pill stylesheet."""
    return (
        f"QLabel {{"
        f"  color: {badge['color']};"
        f"  background: {badge['bg']};"
        f"  border: 1px solid {badge['border']};"
        f"  border-radius: {radius}px;"
        f"  padding: 3px 12px;"
        f"  letter-spacing: 2px;"
        f"}}"
    )


def build_gauge_palette(
    theme: dict[str, str],
    value_pct: float,
    accent_override: str | None = None,
) -> dict[str, str]:
    """Resolve arc, track, and text colors for circular telemetry gauges."""
    if value_pct >= 85.0:
        arc = theme["RED"]
    elif value_pct >= 70.0:
        arc = theme["ACC"]
    else:
        arc = accent_override or theme["PRI"]
    return {
        "arc":   arc,
        "track": theme["BAR_BG"],
        "label": theme["TEXT_DIM"],
        "value": arc if value_pct >= 0 else theme["TEXT_DIM"],
        "card":  theme["PANEL2"],
        "border": theme["BORDER"],
    }


def build_input_stylesheet(theme: dict[str, str], radius: int = 5) -> str:
    """Command input QLineEdit stylesheet."""
    return (
        f"QLineEdit {{"
        f"  background: {theme['PANEL2']};"
        f"  color: {theme['WHITE']};"
        f"  border: 1px solid {theme['BORDER_A']};"
        f"  border-radius: {radius}px;"
        f"  padding: 5px 10px;"
        f"  selection-background-color: {theme['PRI_GHO']};"
        f"}}"
        f"QLineEdit:focus {{"
        f"  border: 1px solid {theme['PRI']};"
        f"  background: {theme['PANEL']};"
        f"}}"
    )


def build_scrollbar_stylesheet(theme: dict[str, str], width: int = 6) -> str:
    """Minimalist dark scrollbar styling."""
    return (
        f"QScrollBar:vertical {{"
        f"  background: transparent;"
        f"  width: {width}px;"
        f"  margin: 2px 0;"
        f"  border: none;"
        f"}}"
        f"QScrollBar::handle:vertical {{"
        f"  background: {theme['BORDER_B']};"
        f"  border-radius: {max(2, width // 2)}px;"
        f"  min-height: 20px;"
        f"}}"
        f"QScrollBar::handle:vertical:hover {{"
        f"  background: {theme['PRI_DIM']};"
        f"}}"
        f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{"
        f"  height: 0; border: none;"
        f"}}"
        f"QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{"
        f"  background: transparent;"
        f"}}"
    )


def build_button_stylesheet(
    theme: dict[str, str],
    variant: str = "ghost",
    radius: int = 5,
    align: str = "center",
    padding: str = "0 10px",
) -> str:
    """
    Build reusable button stylesheets for primary, ghost, active/success,
    danger/interrupt, muted, ptt, and utility icon buttons.
    """
    v = variant.lower()
    if v == "primary":
        fg, bg, bd = theme["PRI"], theme["PRI_GHO"], theme["PRI_DIM"]
        h_fg, h_bg, h_bd = theme["WHITE"], theme["PRI_DIM"], theme["PRI"]
    elif v == "success":
        fg, bg, bd = theme["GREEN"], "rgba(16, 185, 129, 28)", theme["GREEN_D"]
        h_fg, h_bg, h_bd = theme["WHITE"], "rgba(16, 185, 129, 52)", theme["GREEN"]
    elif v == "danger":
        fg, bg, bd = theme["RED"], "rgba(239, 68, 68, 28)", theme["RED"]
        h_fg, h_bg, h_bd = theme["WHITE"], "rgba(239, 68, 68, 56)", "#f87171"
    elif v == "muted":
        fg, bg, bd = theme["MUTED_C"], "rgba(244, 63, 94, 28)", theme["MUTED_C"]
        h_fg, h_bg, h_bd = theme["WHITE"], "rgba(244, 63, 94, 52)", "#fb7185"
    elif v == "ptt":
        fg, bg, bd = "#38bdf8", "rgba(14, 48, 86, 175)", "#1e5b86"
        h_fg, h_bg, h_bd = theme["WHITE"], "rgba(20, 68, 120, 215)", "#38bdf8"
    elif v == "ptt_active":
        fg, bg, bd = theme["WHITE"], "rgba(14, 116, 144, 215)", "#38bdf8"
        h_fg, h_bg, h_bd = theme["WHITE"], "rgba(8, 145, 178, 235)", "#7dd3fc"
    elif v == "amber":
        fg, bg, bd = theme["ACC2"], "rgba(245, 158, 11, 28)", theme["ACC"]
        h_fg, h_bg, h_bd = theme["WHITE"], "rgba(245, 158, 11, 56)", theme["ACC2"]
    elif v == "utility":
        fg, bg, bd = theme["TEXT_MED"], theme["PANEL2"], theme["BORDER"]
        h_fg, h_bg, h_bd = theme["PRI"], theme["PRI_GHO"], theme["BORDER_B"]
    else:  # ghost
        fg, bg, bd = theme["TEXT_MED"], "transparent", theme["BORDER"]
        h_fg, h_bg, h_bd = theme["PRI"], theme["PRI_GHO"], theme["BORDER_B"]

    return (
        f"QPushButton {{"
        f"  background: {bg}; color: {fg};"
        f"  border: 1px solid {bd}; border-radius: {radius}px;"
        f"  text-align: {align}; padding: {padding};"
        f"}}"
        f"QPushButton:hover {{"
        f"  background: {h_bg}; color: {h_fg}; border: 1px solid {h_bd};"
        f"}}"
        f"QPushButton:checked {{"
        f"  background: {theme['PRI_GHO']}; color: {theme['PRI']};"
        f"  border: 1px solid {theme['PRI']};"
        f"}}"
        f"QPushButton:disabled {{"
        f"  background: rgba(10, 20, 34, 120);"
        f"  color: {theme['TEXT_DIM']};"
        f"  border: 1px solid {theme['BORDER']};"
        f"}}"
    )


def build_dialog_stylesheet(theme: dict[str, str], class_name: str, radius: int = 10) -> str:
    """Floating overlay / modal dialog styling."""
    return (
        f"{class_name} {{"
        f"  background: rgba(6, 13, 24, 245);"
        f"  border: 1px solid {theme['BORDER_B']};"
        f"  border-radius: {radius}px;"
        f"}}"
    )


# ── Phase 1: Centralized Design System Tokens & Unified State Machine ─────────

SPACING_GRID_PX = 8

DESIGN_TOKENS: dict[str, Any] = {
    "spacing": {
        "base": SPACING_GRID_PX,
        "xs": 4,
        "sm": 8,
        "md": 16,
        "lg": 24,
        "xl": 32,
    },
    "radius": {
        "chip": 4,
        "sm": 6,
        "md": 8,
        "lg": 12,
        "pill": 20,
    },
    "stroke": {
        "hairline": 1.0,
        "ring_thin": 1.2,
        "ring_mid": 1.8,
        "ring_bold": 2.6,
        "arc_telemetry": 3.2,
    },
    "glow": {
        "idle_alpha": 42,
        "active_alpha": 108,
        "speaking_alpha": 156,
        "muted_alpha": 18,
    },
    "motion": {
        "active_fps": 60,
        "idle_fps": 15,
        "active_interval_ms": 16,
        "idle_interval_ms": 66,
        "reduced_interval_ms": 120,
        "attack": 0.42,
        "release": 0.14,
    },
    "type_px": {
        "min": 12,
        "data": 12,
        "body": 13,
        "label": 12,
        "title": 16,
        "clock": 18,
    },
}

HUD_STATES: tuple[str, ...] = ("idle", "listening", "thinking", "speaking", "muted", "error")

SEMANTIC_COLORS: dict[str, str] = {
    "normal": "#22d3ee",   # cyan
    "warning": "#f59e0b",  # amber
    "muted": "#ef4444",    # red
    "error": "#ef4444",    # red
    "success": "#10b981",  # green
    "download": "#22d3ee", # cyan (network RX)
    "upload": "#f59e0b",   # amber (network TX)
}


def get_semantic_colors(theme: dict[str, str] | None = None) -> dict[str, str]:
    """Return theme-aware semantic color map (cyan=normal, amber=warning, red=muted/error, green=success)."""
    t = theme or NEURON_THEME
    return {
        "normal": t.get("PRI", SEMANTIC_COLORS["normal"]),
        "warning": t.get("ACC", SEMANTIC_COLORS["warning"]),
        "muted": t.get("MUTED_C", SEMANTIC_COLORS["muted"]),
        "error": t.get("RED", SEMANTIC_COLORS["error"]),
        "success": t.get("GREEN", SEMANTIC_COLORS["success"]),
        "download": SEMANTIC_COLORS["download"] if t.get("NAME") != "holo-amber" else "#22d3ee",
        "upload": SEMANTIC_COLORS["upload"] if t.get("NAME") != "holo-amber" else "#f59e0b",
    }


def normalize_core_state(state: str, muted: bool = False, speaking: bool = False) -> str:
    """
    Canonical 6-state machine driving all core, waveform, and network animations:
    'idle' | 'listening' | 'thinking' | 'speaking' | 'muted' | 'error'.
    """
    key = resolve_hud_state(state, muted=muted, speaking=speaking)
    return {
        "STANDBY": "idle",
        "LISTENING": "listening",
        "PTT": "listening",
        "WAKE": "listening",
        "THINKING": "thinking",
        "PROCESSING": "thinking",
        "SPEAKING": "speaking",
        "MUTED": "muted",
        "ERROR": "error",
    }.get(key, "idle")


def get_motion_interval_ms(
    state: str,
    muted: bool = False,
    speaking: bool = False,
    reduced_motion: bool = False,
) -> int:
    """Return adaptive QTimer interval: 60 FPS active, 15 FPS idle, slower when reduced_motion is on."""
    motion = DESIGN_TOKENS["motion"]
    if reduced_motion:
        return int(motion["reduced_interval_ms"])
    core = normalize_core_state(state, muted=muted, speaking=speaking)
    if core in ("listening", "thinking", "speaking", "error"):
        return int(motion["active_interval_ms"])
    return int(motion["idle_interval_ms"])


def get_type_px(role: str = "data") -> int:
    """Return pixel size enforcing the 12px minimum floor."""
    px_map = DESIGN_TOKENS["type_px"]
    return max(int(px_map["min"]), int(px_map.get(role, px_map["data"])))


def build_chip_stylesheet(badge: dict[str, Any], radius: int = 4) -> str:
    """Compact header status chip stylesheet (avoids duplicating a giant muted banner)."""
    return (
        f"QLabel {{"
        f"  color: {badge['color']};"
        f"  background: {badge['bg']};"
        f"  border: 1px solid {badge['border']};"
        f"  border-radius: {radius}px;"
        f"  padding: 2px 8px;"
        f"  letter-spacing: 1px;"
        f"}}"
    )
