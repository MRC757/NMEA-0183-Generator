"""
utils/theme.py
Light and dark theme support for PySide6.
No external theming libraries required.
"""

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPalette, QColor
from PySide6.QtCore import Qt, QCoreApplication

Role = QPalette.ColorRole
Group = QPalette.ColorGroup


def apply_theme(app: QCoreApplication | None, theme: str) -> None:
    """Apply 'light' or 'dark' theme to the application.

    Accepts QApplication.instance() directly; does nothing if there is no
    widget application (e.g. in non-GUI tests).
    """
    if not isinstance(app, QApplication):
        return
    if theme == "dark":
        _apply_dark(app)
    else:
        _apply_light(app)


def _apply_dark(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()

    dark_bg      = QColor(30, 30, 30)
    mid_bg       = QColor(45, 45, 45)
    light_bg     = QColor(60, 60, 60)
    text_color   = QColor(220, 220, 220)
    accent       = QColor(0, 120, 215)      # Windows blue
    disabled     = QColor(120, 120, 120)
    border       = QColor(80, 80, 80)

    palette.setColor(Role.Window,          dark_bg)
    palette.setColor(Role.WindowText,      text_color)
    palette.setColor(Role.Base,            mid_bg)
    palette.setColor(Role.AlternateBase,   light_bg)
    palette.setColor(Role.ToolTipBase,     mid_bg)
    palette.setColor(Role.ToolTipText,     text_color)
    palette.setColor(Role.Text,            text_color)
    palette.setColor(Role.Button,          mid_bg)
    palette.setColor(Role.ButtonText,      text_color)
    palette.setColor(Role.BrightText,      Qt.GlobalColor.red)
    palette.setColor(Role.Link,            accent)
    palette.setColor(Role.Highlight,       accent)
    palette.setColor(Role.HighlightedText, QColor(255, 255, 255))
    palette.setColor(Group.Disabled, Role.Text,       disabled)
    palette.setColor(Group.Disabled, Role.ButtonText, disabled)
    palette.setColor(Group.Disabled, Role.WindowText, disabled)
    palette.setColor(Role.Mid,             border)

    app.setPalette(palette)


def _apply_light(app: QApplication) -> None:
    """Restore system default light palette."""
    app.setStyle("Fusion")
    app.setPalette(app.style().standardPalette())
