"""Locate and load the same app icon in source and frozen Windows builds."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon


def app_icon_path() -> Path:
    """Return the bundled/source icon path without depending on the current directory."""
    # PyInstaller puts __file__ inside the bundle, so this works in both.
    return Path(__file__).resolve().parent.parent / "assets" / "app_icon.ico"


def load_app_icon() -> QIcon:
    """Load the app icon; QIcon remains null only if the packaged asset is missing."""
    return QIcon(str(app_icon_path()))
