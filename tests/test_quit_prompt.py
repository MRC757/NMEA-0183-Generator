"""
Quitting asks before saving: no silent writes to the configuration file.
"""

import os
import sys
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig, AppState


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def window(app, tmp_path):
    from ui.main_window import MainWindow
    path = tmp_path / "scenario.json"
    AppConfig().save(str(path))
    with mock.patch.object(AppState, "save"):          # never touch the real profile
        w = MainWindow(AppConfig.load_file(str(path)), str(path), AppState())
        setattr(w, "_test_path", path)
        yield w
        w._engine.stop()


def _quit(w, answer=None):
    from PySide6.QtWidgets import QApplication, QMessageBox
    with mock.patch.object(QApplication, "quit") as quit_, \
         mock.patch.object(QMessageBox, "question", return_value=answer) as ask, \
         mock.patch.object(AppState, "save") as state_save:
        result = w._quit_app()
    return result, quit_.called, ask.called, state_save.called


def test_unchanged_quits_without_asking_or_writing(window):
    before = window._test_path.stat().st_mtime_ns
    window.resize(900, 700)
    result, quit_called, asked, state_saved = _quit(window)
    assert result and quit_called and not asked
    assert window._test_path.stat().st_mtime_ns == before      # file untouched
    assert state_saved and window._state.window_width == 900   # geometry kept elsewhere


def test_changes_cancel_keeps_running(window):
    from PySide6.QtWidgets import QMessageBox
    window._config.theme = "dark"
    result, quit_called, asked, _ = _quit(window, QMessageBox.StandardButton.Cancel)
    assert asked and not result and not quit_called


def test_changes_discard_quits_without_writing(window):
    from PySide6.QtWidgets import QMessageBox
    before = window._test_path.read_text()
    window._config.theme = "dark"
    result, quit_called, asked, _ = _quit(window, QMessageBox.StandardButton.Discard)
    assert asked and result and quit_called
    assert window._test_path.read_text() == before


def test_changes_save_writes_then_quits(window):
    from PySide6.QtWidgets import QMessageBox
    window._config.theme = "dark"
    result, quit_called, asked, _ = _quit(window, QMessageBox.StandardButton.Save)
    assert asked and result and quit_called
    assert AppConfig.load_file(str(window._test_path)).theme == "dark"


def test_close_button_respects_cancel(window):
    from PySide6.QtGui import QCloseEvent
    window._state.close_to_tray = False
    with mock.patch.object(window, "_quit_app", return_value=False):
        ev = QCloseEvent()
        window.closeEvent(ev)
        assert not ev.isAccepted()
    with mock.patch.object(window, "_quit_app", return_value=True):
        ev = QCloseEvent()
        window.closeEvent(ev)
        assert ev.isAccepted()


def test_window_geometry_restored_from_app_state(app, tmp_path):
    from ui.main_window import MainWindow
    st = AppState(window_x=40, window_y=50, window_width=1111, window_height=777)
    with mock.patch.object(AppState, "save"):
        w = MainWindow(AppConfig(), str(tmp_path / "x.json"), st)
        try:
            assert (w.width(), w.height()) == (1111, 777)
        finally:
            w._engine.stop()
