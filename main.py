"""
NMEA Tool - Main Entry Point
Launches the PySide6 GUI application.
"""

import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from ui.main_window import MainWindow
from config.app_config import AppConfig, AppState
from utils.theme import apply_theme


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("NMEA Tool")
    app.setApplicationVersion("1.0.0")
    app.setOrganizationName("YourOrg")

    # Reopen the configuration file used last time (or the default one)
    state = AppState.load()
    config_path = state.startup_config_path()
    config = AppConfig.load(config_path)
    state.set_current(config_path)
    state.save()

    # Apply saved theme (light or dark)
    apply_theme(app, config.theme)

    # Launch main window
    window = MainWindow(config, config_path, state)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
