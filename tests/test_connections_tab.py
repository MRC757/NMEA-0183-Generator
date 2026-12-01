"""
Tests for the Connections tab: clicking into a field must keep keyboard
focus there (regression: selecting the row moved focus to the Enabled
checkbox, so a new UDP endpoint's IP address couldn't be typed), and
Remove must delete the row the user clicked into.
"""

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLineEdit, QComboBox
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from config.app_config import AppConfig, ComPortConfig, UdpEndpointConfig
from core.engine import NmeaEngine
from ui.tabs.connections_tab import ConnectionsTab, UDP_HOST, COM_PORT, COM_LABEL


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def tab(app):
    cfg = AppConfig()
    cfg.com_ports = [ComPortConfig(port="COM11", label="A"),
                     ComPortConfig(port="COM12", label="B")]
    cfg.udp_endpoints = [UdpEndpointConfig(host="10.0.0.5", port=10110)]
    engine = NmeaEngine(cfg)
    t = ConnectionsTab(cfg, engine)
    t.show()
    app.processEvents()
    yield t
    engine.stop()
    t.close()


def _click_and_type(app, widget, text):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    app.processEvents()
    focused = app.focusWidget()
    if isinstance(focused, QLineEdit):
        focused.selectAll()
    QTest.keyClicks(focused, text)   # keys go where a real user's would
    app.processEvents()
    return focused


def test_new_udp_endpoint_host_is_editable(app, tab):
    tab._add_udp_endpoint()
    app.processEvents()
    row = tab._udp_table.rowCount() - 1
    host = tab._udp_table.cellWidget(row, UDP_HOST)
    assert isinstance(host, QLineEdit)
    focused = _click_and_type(app, host, "192.168.1.50")
    assert focused is host
    assert host.text() == "192.168.1.50"


def test_existing_udp_host_is_editable(app, tab):
    host = tab._udp_table.cellWidget(0, UDP_HOST)
    assert isinstance(host, QLineEdit)
    assert _click_and_type(app, host, "172.16.0.9") is host
    assert host.text() == "172.16.0.9"


def test_com_port_combo_keeps_focus(app, tab):
    combo = tab._com_table.cellWidget(1, COM_PORT)
    assert isinstance(combo, QComboBox)
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    app.processEvents()
    # Close any popup the click opened, then confirm focus stayed on the combo
    combo.hidePopup()
    assert app.focusWidget() in (combo, combo.lineEdit())


def test_clicking_field_selects_row_for_remove(app, tab):
    label_b = tab._com_table.cellWidget(1, COM_LABEL)
    assert isinstance(label_b, QLineEdit)
    QTest.mouseClick(label_b, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert tab._selected_rows(tab._com_table) == [1]
    tab._remove_com_port()
    remaining = tab._com_table.cellWidget(0, COM_LABEL)
    assert tab._com_table.rowCount() == 1
    assert isinstance(remaining, QLineEdit) and remaining.text() == "A"


def test_apply_writes_edited_udp_host_to_config(app, tab):
    tab._add_udp_endpoint()
    app.processEvents()
    row = tab._udp_table.rowCount() - 1
    host = tab._udp_table.cellWidget(row, UDP_HOST)
    assert isinstance(host, QLineEdit)
    _click_and_type(app, host, "192.168.1.77")
    tab.sync_to_config()
    assert [u.host for u in tab._config.udp_endpoints] == ["10.0.0.5", "192.168.1.77"]
