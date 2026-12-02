"""
ui/main_window.py
Main application window with tabbed interface and system tray support.
"""

import os

from PySide6.QtWidgets import (
    QMainWindow, QTabWidget, QWidget, QVBoxLayout,
    QStatusBar, QMenuBar, QMenu, QMessageBox, QSystemTrayIcon,
    QFileDialog, QApplication
)
from PySide6.QtGui import QIcon, QAction, QCloseEvent, QKeySequence
from PySide6.QtCore import Qt, QTimer

from config.app_config import AppConfig, AppState, CONFIG_FILE
from core.engine import NmeaEngine
from ui.tabs.connections_tab import ConnectionsTab
from ui.tabs.sentences_tab import SentencesTab
from ui.tabs.fields_tab import FieldsTab
from ui.tabs.monitor_tab import MonitorTab
from ui.tabs.map_tab import MapTab


CONFIG_FILE_FILTER = "NMEA Tool configuration (*.json);;All files (*)"

# Window geometry is stored in the config but isn't a "change" worth prompting about
_GEOMETRY_KEYS = ("window_width", "window_height", "window_x", "window_y")
# Map pan/zoom is saved with the file but isn't a "change" either
_MAP_VIEW_KEYS = ("map_center_lat", "map_center_lon", "map_zoom")


class MainWindow(QMainWindow):

    def __init__(
        self,
        config: AppConfig,
        config_path: str = CONFIG_FILE,
        state: AppState | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._config = config
        self._config_path = os.path.abspath(config_path)
        self._state = state or AppState()
        self._tray_icon: QSystemTrayIcon | None = None

        self._setup_window()
        self._setup_menu()
        self._setup_status_bar()
        self._setup_tray()
        self._build_session(config)
        self._mark_saved()

    # -----------------------------------------------------------------------
    # Setup
    # -----------------------------------------------------------------------

    def _setup_window(self) -> None:
        self._update_title()
        st = self._state
        if st.window_width > 0 and st.window_height > 0:
            self.resize(st.window_width, st.window_height)
            self.move(st.window_x, st.window_y)
        else:
            self.resize(self._config.window_width, self._config.window_height)
            self.move(self._config.window_x, self._config.window_y)

    def _setup_menu(self) -> None:
        menu_bar = self.menuBar()

        # File menu
        file_menu = menu_bar.addMenu("&File")

        open_action = QAction("&Open Configuration...", self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._open_config_dialog)
        file_menu.addAction(open_action)

        self._recent_menu = file_menu.addMenu("Open &Recent")
        self._rebuild_recent_menu()

        file_menu.addSeparator()

        save_action = QAction("&Save Configuration", self)
        save_action.setShortcut(QKeySequence.StandardKey.Save)
        save_action.triggered.connect(self._save_config)
        file_menu.addAction(save_action)

        save_as_action = QAction("Save Configuration &As...", self)
        save_as_action.setShortcut("Ctrl+Shift+S")
        save_as_action.triggered.connect(self._save_config_as)
        file_menu.addAction(save_as_action)

        file_menu.addSeparator()

        exit_action = QAction("E&xit", self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self._quit_app)
        file_menu.addAction(exit_action)

        # Engine menu
        engine_menu = menu_bar.addMenu("&Engine")

        self._start_action = QAction("&Start", self)
        self._start_action.triggered.connect(self._start_engine)
        engine_menu.addAction(self._start_action)

        self._stop_action = QAction("S&top", self)
        self._stop_action.triggered.connect(self._stop_engine)
        engine_menu.addAction(self._stop_action)

        # View menu
        view_menu = menu_bar.addMenu("&View")

        dark_action = QAction("&Dark Mode", self, checkable=True)
        dark_action.setChecked(self._config.theme == "dark")
        dark_action.triggered.connect(self._toggle_theme)
        view_menu.addAction(dark_action)
        self._dark_action = dark_action

        tray_action = QAction("&Minimize to Tray on Close", self, checkable=True)
        tray_action.setChecked(self._state.close_to_tray)
        tray_action.setToolTip(
            "Checked: the window close button keeps NMEA Tool running in the\n"
            "system tray. Unchecked: closing the window quits the program."
        )
        tray_action.toggled.connect(self._toggle_close_to_tray)
        view_menu.addAction(tray_action)
        self._tray_action = tray_action

        # Help menu
        help_menu = menu_bar.addMenu("&Help")

        quick_start_action = QAction("&Quick Start Guide", self)
        quick_start_action.setShortcut("F1")
        quick_start_action.triggered.connect(self._show_quick_start)
        help_menu.addAction(quick_start_action)

        help_menu.addSeparator()

        about_action = QAction("&About", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)

    def _build_session(self, config: AppConfig) -> None:
        """
        Create the engine and tabs for a config. Called at startup and again
        whenever a different configuration file is opened.
        """
        old_engine: NmeaEngine | None = getattr(self, "_engine", None)
        old_tabs = getattr(self, "_tabs", None)
        current_index = old_tabs.currentIndex() if old_tabs else 0

        if old_engine:
            old_engine.stop()
            old_engine.deleteLater()

        self._config = config
        self._engine = NmeaEngine(config)
        self._setup_tabs()
        self._connect_engine_signals()
        self._tabs.setCurrentIndex(current_index)

        if old_tabs:
            old_tabs.deleteLater()

        # Auto-start engine if any connections are enabled
        if any(c.enabled for c in config.com_ports) or \
           any(u.enabled for u in config.udp_endpoints):
            self._engine.start()

    def _setup_tabs(self) -> None:
        self._tabs = QTabWidget()
        self._tabs.setTabPosition(QTabWidget.TabPosition.North)

        self._connections_tab = ConnectionsTab(self._config, self._engine)
        self._sentences_tab = SentencesTab(self._config, self._engine)
        self._fields_tab = FieldsTab(self._config, self._engine)
        self._monitor_tab = MonitorTab(self._config, self._engine)
        self._map_tab = MapTab(self._config, self._engine)
        self._map_tab.apply_theme(self._config.theme)

        self._tabs.addTab(self._connections_tab, "🔌  Connections")
        self._tabs.addTab(self._sentences_tab,   "📋  Sentences")
        self._tabs.addTab(self._fields_tab,       "✏️   Fields")
        self._tabs.addTab(self._map_tab,          "🗺  Map")
        self._tabs.addTab(self._monitor_tab,      "📡  Monitor")

        self.setCentralWidget(self._tabs)

    def _setup_status_bar(self) -> None:
        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)
        self._status_bar.showMessage("Ready")

    def _setup_tray(self) -> None:
        """Set up system tray icon and menu."""
        # Use a default system icon — replace with custom icon path as needed
        icon = self.style().standardIcon(
            self.style().StandardPixmap.SP_ComputerIcon
        )

        self._tray_icon = QSystemTrayIcon(icon, self)
        self._tray_icon.setToolTip(self.windowTitle())

        tray_menu = QMenu()

        show_action = QAction("Show", self)
        show_action.triggered.connect(self._show_from_tray)
        tray_menu.addAction(show_action)

        tray_menu.addSeparator()

        start_action = QAction("Start Engine", self)
        start_action.triggered.connect(self._start_engine)
        tray_menu.addAction(start_action)

        stop_action = QAction("Stop Engine", self)
        stop_action.triggered.connect(self._stop_engine)
        tray_menu.addAction(stop_action)

        tray_menu.addSeparator()

        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self._quit_app)
        tray_menu.addAction(quit_action)

        self._tray_icon.setContextMenu(tray_menu)
        self._tray_icon.activated.connect(self._on_tray_activated)
        self._tray_icon.show()

    def _connect_engine_signals(self) -> None:
        self._engine.sentence_sent.connect(self._monitor_tab.on_sentence_sent)
        self._engine.sentence_received.connect(self._monitor_tab.on_sentence_received)
        self._engine.sentence_parsed.connect(self._monitor_tab.on_sentence_parsed)
        self._engine.error_occurred.connect(self._monitor_tab.on_error)
        self._engine.error_occurred.connect(self._on_engine_error)
        self._engine.com_status_changed.connect(self._connections_tab.on_com_status_changed)
        self._engine.udp_status_changed.connect(self._connections_tab.on_udp_status_changed)
        self._sentences_tab.sentences_changed.connect(self._fields_tab.refresh)
        self._connections_tab.connections_changed.connect(self._sentences_tab._refresh_output_list)
        self._map_tab.ship_preset_requested.connect(self._apply_ship_preset)
        self._connections_tab.connections_changed.connect(self._map_tab.refresh_ais_outputs)
        self._connections_tab.routing_changed.connect(self._sentences_tab._load_config_sentences)

    # -----------------------------------------------------------------------
    # Actions
    # -----------------------------------------------------------------------

    def _save_config(self) -> bool:
        """Save to the current configuration file. Returns True on success."""
        return self._write_config(self._config_path)

    def _save_config_as(self) -> bool:
        """Choose a file location and save the configuration there."""
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Configuration As", self._config_path, CONFIG_FILE_FILTER
        )
        if not path:
            return False
        if not os.path.splitext(path)[1]:
            path += ".json"
        return self._write_config(path)

    def _write_config(self, path: str) -> bool:
        # Save what the Connections tab shows, even if Apply wasn't pressed
        self._connections_tab.sync_to_config()
        self._config.window_width = self.width()
        self._config.window_height = self.height()
        self._config.window_x = self.x()
        self._config.window_y = self.y()
        try:
            self._config.save(path)
        except OSError as e:
            QMessageBox.critical(
                self, "Save Failed",
                f"Could not save configuration to:\n{path}\n\n{e}"
            )
            return False
        self._set_current_path(path)
        self._mark_saved()
        self._status_bar.showMessage(f"Configuration saved to {path}", 4000)
        return True

    def _open_config_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Configuration",
            os.path.dirname(self._config_path), CONFIG_FILE_FILTER
        )
        if path:
            self._open_config(path)

    def _open_config(self, path: str) -> None:
        """Load a configuration file and rebuild the UI around it."""
        if not self._confirm_discard_changes():
            return
        try:
            config = AppConfig.load_file(path)
        except FileNotFoundError:
            QMessageBox.warning(self, "Open Failed", f"File not found:\n{path}")
            self._state.remove_recent(path)
            self._state.save()
            self._rebuild_recent_menu()
            return
        except Exception as e:
            QMessageBox.critical(
                self, "Open Failed",
                f"Could not open configuration:\n{path}\n\n{e}"
            )
            return

        self._build_session(config)
        self._set_current_path(path)
        self._mark_saved()

        from utils.theme import apply_theme
        apply_theme(QApplication.instance(), config.theme)
        self._map_tab.apply_theme(config.theme)
        self._dark_action.setChecked(config.theme == "dark")

        self._status_bar.showMessage(f"Opened {path}", 4000)

    def _confirm_discard_changes(self, action: str = "opening another configuration") -> bool:
        """If there are unsaved changes, offer to save. False = cancel."""
        self._connections_tab.sync_to_config()
        if not self._is_modified():
            return True
        reply = QMessageBox.question(
            self, "Unsaved Changes",
            f"Save changes to {os.path.basename(self._config_path)} "
            f"before {action}?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if reply == QMessageBox.StandardButton.Save:
            return self._save_config()
        return reply == QMessageBox.StandardButton.Discard

    # --- current file / modified tracking ---------------------------------

    def _config_snapshot(self) -> dict:
        data = self._config._to_dict()
        for k in _GEOMETRY_KEYS:
            data.pop(k, None)
        for k in _MAP_VIEW_KEYS:
            data.get("ship_sim", {}).pop(k, None)
        return data

    def _mark_saved(self) -> None:
        self._saved_snapshot = self._config_snapshot()

    def _is_modified(self) -> bool:
        return self._config_snapshot() != self._saved_snapshot

    def _set_current_path(self, path: str) -> None:
        self._config_path = os.path.abspath(path)
        self._state.set_current(self._config_path)
        self._state.save()
        self._rebuild_recent_menu()
        self._update_title()

    def _update_title(self) -> None:
        name = os.path.basename(self._config_path)
        self.setWindowTitle(f"NMEA Tool \u2014 {name}")
        if self._tray_icon:
            self._tray_icon.setToolTip(f"NMEA Tool \u2014 {name}")

    def _rebuild_recent_menu(self) -> None:
        self._recent_menu.clear()
        for i, path in enumerate(self._state.recent_files, start=1):
            action = QAction(f"&{i}  {path}", self._recent_menu)
            action.triggered.connect(lambda _=False, p=path: self._open_config(p))
            self._recent_menu.addAction(action)
        if self._state.recent_files:
            self._recent_menu.addSeparator()
            clear_action = QAction("Clear Recent List", self._recent_menu)
            clear_action.triggered.connect(self._clear_recent)
            self._recent_menu.addAction(clear_action)
        self._recent_menu.setEnabled(bool(self._state.recent_files))

    def _clear_recent(self) -> None:
        self._state.recent_files.clear()
        self._state.save()
        self._rebuild_recent_menu()

    def _start_engine(self) -> None:
        self._engine.start()
        self._status_bar.showMessage("Engine started.", 3000)

    def _stop_engine(self) -> None:
        self._engine.stop()
        self._status_bar.showMessage("Engine stopped.", 3000)

    def _toggle_theme(self, checked: bool) -> None:
        from utils.theme import apply_theme
        self._config.theme = "dark" if checked else "light"
        apply_theme(QApplication.instance(), self._config.theme)
        self._map_tab.apply_theme(self._config.theme)

    def _apply_ship_preset(self) -> None:
        summary = self._sentences_tab.apply_ship_preset()
        QMessageBox.information(self, "Send Ship Data", summary)
        self._status_bar.showMessage("Ship simulator sentences enabled.", 4000)

    def _toggle_close_to_tray(self, checked: bool) -> None:
        self._state.close_to_tray = checked
        self._state.save()

    def _show_quick_start(self) -> None:
        from ui.dialogs.quick_start_dialog import QuickStartDialog
        dlg = QuickStartDialog(parent=self)
        dlg.show()

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "About NMEA Tool",
            "<h3>NMEA Tool</h3>"
            "<p>Bidirectional NMEA 0183 simulator and monitor.</p>"
            "<p>Supports COM ports (USB-serial) and UDP endpoints.</p>"
            "<p>Full standard sentence set + custom sentences.</p>"
        )

    def _on_engine_error(self, source: str, msg: str) -> None:
        self._status_bar.showMessage(f"Error [{source}]: {msg}", 5000)

    # -----------------------------------------------------------------------
    # Tray
    # -----------------------------------------------------------------------

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self._show_from_tray()

    def _show_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_app(self) -> bool:
        """Quit, asking first if there are unsaved changes. False = cancelled."""
        if self.isHidden() and self._is_modified():
            self._show_from_tray()          # so the question has its window
        if not self._confirm_discard_changes("quitting"):
            return False
        self._remember_geometry()
        self._engine.stop()
        if self._tray_icon:
            self._tray_icon.hide()
        QApplication.quit()
        return True

    def _remember_geometry(self) -> None:
        st = self._state
        st.window_x, st.window_y = self.x(), self.y()
        st.window_width, st.window_height = self.width(), self.height()
        st.save()

    # -----------------------------------------------------------------------
    # Window events
    # -----------------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        """Hide to the tray or quit, depending on View > Minimize to Tray on Close."""
        tray_ok = self._tray_icon is not None and QSystemTrayIcon.isSystemTrayAvailable()
        if self._state.close_to_tray and tray_ok and self._tray_icon:
            event.ignore()
            self.hide()
            self._tray_icon.showMessage(
                "NMEA Tool",
                "Still running in the system tray. Double-click the icon to "
                "restore, or turn this off under View > Minimize to Tray on Close.",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )
            return
        if self._quit_app():
            event.accept()
        else:
            event.ignore()
