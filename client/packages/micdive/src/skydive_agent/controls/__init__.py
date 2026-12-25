"""Control table: names, positions and current values of the current window's controls.

Read through the platform accessibility API (macOS AX, Windows UI Automation, Linux AT-SPI) and shown to
the model next to the screenshot. Everything here fails soft: with no readable controls the agent works
from the screenshot alone, as before.
"""
from .provider import ControlProvider, make_control_provider
from .table import Control, ControlTable, RawControl, RawWindow, TextLabel, format_changes, format_table, same_value

__all__ = [
    "Control",
    "ControlProvider",
    "ControlTable",
    "RawControl",
    "RawWindow",
    "TextLabel",
    "format_changes",
    "format_table",
    "make_control_provider",
    "same_value",
]
