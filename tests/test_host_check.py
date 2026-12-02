"""
UDP host checking: invalid addresses are caught while typing, on Apply, and
in the UDP layer (red status instead of a green row that silently fails).
"""

import os
import sys
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig, UdpEndpointConfig
from core.udp_manager import UdpManager, host_error, resolve_host


@pytest.mark.parametrize("host", ["192.168.0.61", "127.0.0.1", "10.0.0.1", "localhost",
                                  "perle-01", "ecdis.ship.local"])
def test_valid_hosts(host):
    assert host_error(host) == ""


@pytest.mark.parametrize("host,fragment", [
    ("192.168..61", "not a valid IPv4"),
    ("192.168.0", "not a valid IPv4"),
    ("256.1.1.1", "not a valid IPv4"),
    ("1.2.3.4.5", "not a valid IPv4"),
    ("bad_host!", "not a valid IP address or host name"),
    ("-leading", "not a valid IP address or host name"),
    ("::1", "IPv6"),
    ("", "empty"),
    ("   ", "empty"),
])
def test_invalid_hosts(host, fragment):
    assert fragment in host_error(host)


def test_resolve():
    assert resolve_host("127.0.0.1") == ("127.0.0.1", "")
    assert resolve_host("localhost")[0] == "127.0.0.1"
    addr, err = resolve_host("192.168..61")
    assert addr is None and "IPv4" in err
    addr, err = resolve_host("no-such-host-for-nmea-tests.invalid")
    assert addr is None and "could not be found" in err


def test_udp_manager_marks_bad_host_inactive():
    statuses, errors = [], []
    mgr = UdpManager(lambda *a: None, lambda e, m: errors.append(m),
                     lambda e, s: statuses.append((e, s.active, s.error)))
    eid = mgr.open_send("192.168..61", 6141)
    assert statuses == [(eid, False, "'192.168..61' is not a valid IPv4 address (e.g. 192.168.0.61).")]
    assert errors and "Not sending to 192.168..61:6141" in errors[0]
    assert mgr.send(eid, "$GPHDT,1.0,T*00\r\n") is False
    ok = mgr.open_send("localhost", 6141)                # name resolved once to an address
    assert mgr._send_targets[ok] == ("127.0.0.1", 6141)
    mgr.close_all()


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def tab(app):
    from core.engine import NmeaEngine
    from ui.tabs.connections_tab import ConnectionsTab
    cfg = AppConfig()
    cfg.udp_endpoints = [UdpEndpointConfig(host="192.168..61", port=6141, enabled=True),
                         UdpEndpointConfig(host="also bad", port=6142, enabled=False)]
    engine = NmeaEngine(cfg)
    t = ConnectionsTab(cfg, engine)
    yield t
    engine.stop()
    t.close()


def test_invalid_host_field_is_red_and_apply_blocked(tab):
    from PySide6.QtWidgets import QLineEdit, QMessageBox
    from ui.tabs.connections_tab import UDP_HOST
    host = tab._udp_table.cellWidget(0, UDP_HOST)
    assert isinstance(host, QLineEdit)
    assert "fdecea" in host.styleSheet() and "IPv4" in host.toolTip()
    restarted = []
    tab._engine.start = lambda: restarted.append(True)
    with mock.patch.object(QMessageBox, "warning") as warn:
        tab._apply_changes()
    assert warn.called and "Row 1" in warn.call_args[0][2]
    assert "Row 2" not in warn.call_args[0][2]           # disabled rows don't block
    assert not restarted                                  # nothing applied
    host.setText("192.168.0.61")                          # fix it
    assert host.styleSheet() == ""
    with mock.patch.object(QMessageBox, "warning") as warn:
        tab._apply_changes()
    assert not warn.called and restarted
    assert tab._config.udp_endpoints[0].host == "192.168.0.61"
