"""
VISION Neuron Systems GUI package.

Provides theme tokens, state badges, custom QPainter reactor/waveform widgets,
and telemetry rail panels for the PyQt6 HUD.
"""

from .neuron_theme import (
    ARC_CYAN_THEME,
    DEFAULT_THEME_NAME,
    HOLO_AMBER_THEME,
    NEURON_THEME,
    STATE_BADGES,
    THEMES,
    build_badge_stylesheet,
    build_button_stylesheet,
    build_dialog_stylesheet,
    build_gauge_palette,
    build_input_stylesheet,
    build_panel_stylesheet,
    build_scrollbar_stylesheet,
    build_window_stylesheet,
    get_state_badge,
    get_theme,
    mono_font,
    qcol,
    resolve_hud_state,
    shift_theme_accent,
    ui_font,
)
from .neuron_reactor import NeuronReactorWidget, WaveformBarWidget
from .dynamic_island import DynamicIslandWidget
from .telemetry_panels import (
    CircularGaugeWidget,
    NetworkSparklineWidget,
    NeuronPanelCard,
    SystemMetricsCollector,
    TasksPanelWidget,
    WindowsPanelWidget,
)

__all__ = [
    "ARC_CYAN_THEME",
    "CircularGaugeWidget",
    "DEFAULT_THEME_NAME",
    "DynamicIslandWidget",
    "HOLO_AMBER_THEME",
    "NEURON_THEME",
    "NetworkSparklineWidget",
    "NeuronPanelCard",
    "NeuronReactorWidget",
    "STATE_BADGES",
    "SystemMetricsCollector",
    "THEMES",
    "TasksPanelWidget",
    "WaveformBarWidget",
    "WindowsPanelWidget",
    "build_badge_stylesheet",
    "build_button_stylesheet",
    "build_dialog_stylesheet",
    "build_gauge_palette",
    "build_input_stylesheet",
    "build_panel_stylesheet",
    "build_scrollbar_stylesheet",
    "build_window_stylesheet",
    "get_state_badge",
    "get_theme",
    "mono_font",
    "qcol",
    "resolve_hud_state",
    "shift_theme_accent",
    "ui_font",
]
