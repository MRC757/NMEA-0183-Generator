"""
Tests for UDP endpoints: sending, exclusive binding, Listen Port, and
endpoints on this computer (e.g. an ECDIS on the Windows Loopback Adapter),
which get no special treatment.

A plain UDP socket bound on 127.0.0.1 stands in for the other program.
"""

import json
import os
import socket
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig, UdpEndpointConfig, NmeaSentenceConfig
from core.udp_manager import UdpManager

EXCLUSIVE = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)


def _fake_ecdis(addr="127.0.0.1", mode="plain", port=0):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if mode == "reuse":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    elif mode == "exclusive" and EXCLUSIVE is not None:
        s.setsockopt(socket.SOL_SOCKET, EXCLUSIVE, 1)
    s.bind((addr, port))
    s.settimeout(0.5)
    return s


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _recv_all(sock, wait=1.0):
    out, end = [], time.time() + wait
    while time.time() < end:
        try:
            data, _ = sock.recvfrom(4096)
            out.append(data.decode())
        except socket.timeout:
            pass
    return out


# ---------------------------------------------------------------------------
# UDP manager
# ---------------------------------------------------------------------------

def test_send_to_listener_on_this_pc():
    ecdis = _fake_ecdis()
    port = ecdis.getsockname()[1]
    mgr = UdpManager(lambda *a: None, lambda *a: None, lambda *a: None)
    eid = mgr.open_send("127.0.0.1", port)
    lines = [f"$GPHDT,{i}.0,T*00\r\n" for i in range(20)]
    for line in lines:
        assert mgr.send(eid, line)
    got = _recv_all(ecdis, 0.6)
    mgr.close_all()
    ecdis.close()
    assert got == lines


def test_receive_binds_exclusively_and_reports_conflict():
    ecdis = _fake_ecdis("0.0.0.0", "reuse")      # an ECDIS that allows sharing
    port = ecdis.getsockname()[1]
    errors = []
    mgr = UdpManager(lambda *a: None, lambda eid, msg: errors.append(msg), lambda *a: None)
    mgr.open_receive("127.0.0.1", port)          # legacy: listen on the remote port
    assert port not in mgr.bound_local_ports(), "shared the ECDIS's port"
    assert errors and "another program" in errors[0]
    mgr.close_all()
    ecdis.close()


def test_separate_listen_port_receives():
    received = []
    mgr = UdpManager(lambda eid, raw: received.append((eid, raw)),
                     lambda *a: None, lambda *a: None)
    remote, listen = _free_port(), _free_port()
    eid = mgr.open_receive("127.0.0.1", remote, listen_port=listen)
    assert listen in mgr.bound_local_ports() and remote not in mgr.bound_local_ports()
    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.sendto(b"$GPRTE,1,1,c,R1,WP1*00\r\n", ("127.0.0.1", listen))
    end = time.time() + 2
    while not received and time.time() < end:
        time.sleep(0.02)
    tx.close()
    mgr.close_all()
    assert received == [(eid, "$GPRTE,1,1,c,R1,WP1*00")]


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def test_engine_receives_from_endpoint_on_this_pc(app):
    """No same-PC rules: an endpoint on this computer can receive on its
    Remote Port and use any Local Port."""
    from PySide6.QtWidgets import QApplication
    from core.engine import NmeaEngine
    port, local = _free_port(), _free_port()
    cfg = AppConfig()
    cfg.udp_endpoints = [UdpEndpointConfig(host="127.0.0.1", port=port, local_port=local,
                                           enabled=True, send=True, receive=True)]
    engine = NmeaEngine(cfg)
    received, errors = [], []
    engine.sentence_received.connect(lambda src, raw: received.append(raw))
    engine.error_occurred.connect(lambda src, msg: errors.append(msg))
    engine.start()
    try:
        assert port in engine.bound_udp_ports() and local in engine.bound_udp_ports()
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Not a query, so the emulated transponder doesn't reply to it
        tx.sendto(b"$GPHDT,123.4,T*31\r\n", ("127.0.0.1", port))
        tx.close()
        end = time.time() + 2
        while not received and time.time() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        assert not errors, errors
        assert received == ["$GPHDT,123.4,T*31"]
    finally:
        engine.stop()


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def test_new_endpoints_default_to_send_only():
    u = UdpEndpointConfig()
    assert u.send and not u.receive and u.listen_port == 0


def test_old_config_files_keep_receive_and_listen_on_remote_port(tmp_path):
    path = tmp_path / "v110.json"
    path.write_text(json.dumps({"udp_endpoints": [
        {"host": "192.168.1.50", "port": 4001, "local_port": 4001,
         "enabled": True, "send": True, "receive": True, "label": "Perle"}]}))
    u = AppConfig.load_file(str(path)).udp_endpoints[0]
    assert u.receive and u.listen_port == 0       # 0 = listen on the remote port


# ---------------------------------------------------------------------------
# Connections tab
# ---------------------------------------------------------------------------

@pytest.fixture
def tab(app):
    from core.engine import NmeaEngine
    from ui.tabs.connections_tab import ConnectionsTab
    cfg = AppConfig()
    engine = NmeaEngine(cfg)
    t = ConnectionsTab(cfg, engine)
    yield t
    engine.stop()
    t.close()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "192.168.0.61"])
def test_receive_not_locked_for_any_host(tab, host):
    from PySide6.QtWidgets import QCheckBox, QLineEdit, QSpinBox
    from ui.tabs.connections_tab import UDP_HOST, UDP_PORT, UDP_RECV, UDP_LISTEN
    tab._add_udp_endpoint()
    t = tab._udp_table
    host_edit, recv = t.cellWidget(0, UDP_HOST), t.cellWidget(0, UDP_RECV)
    assert isinstance(host_edit, QLineEdit) and isinstance(recv, QCheckBox)
    host_edit.setText(host)
    t.cellWidget(0, UDP_LISTEN).setValue(0)
    assert recv.isEnabled()
    recv.setChecked(True)
    tab.sync_to_config()
    assert tab._config.udp_endpoints[-1].receive


def test_invalid_host_is_highlighted(tab):
    from ui.tabs.connections_tab import UDP_HOST
    tab._add_udp_endpoint()
    host_edit = tab._udp_table.cellWidget(0, UDP_HOST)
    host_edit.setText("192.168.0.999")
    assert "valid" in host_edit.toolTip()
    host_edit.setText("192.168.0.61")
    assert host_edit.toolTip() == ""


def test_quick_start_loopback_test_works(app):
    """The Quick Start guide's two-endpoint loopback test: A sends, B receives
    on A's port through its Listen Port (allowed: B's Listen != Remote Port)."""
    from PySide6.QtWidgets import QApplication
    from core.engine import NmeaEngine
    a_port, b_port = _free_port(), _free_port()
    cfg = AppConfig()
    cfg.udp_endpoints = [
        UdpEndpointConfig(host="127.0.0.1", port=a_port, enabled=True, send=True, receive=False),
        UdpEndpointConfig(host="127.0.0.1", port=b_port, enabled=True, send=False,
                          receive=True, listen_port=a_port),
    ]
    engine = NmeaEngine(cfg)
    received, errors = [], []
    engine.sentence_received.connect(lambda src, raw: received.append((src, raw)))
    engine.error_occurred.connect(lambda src, msg: errors.append(msg))
    engine.start()
    try:
        gga = NmeaSentenceConfig(sentence_id="GGA", use_system_time=False,
                                 outputs=[f"UDP:127.0.0.1:{a_port}"])
        engine.send_now(gga)
        end = time.time() + 2
        while not received and time.time() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        assert not errors, errors
        assert received and received[0][0] == f"UDP:127.0.0.1:{b_port}"
        assert received[0][1].startswith("$GPGGA,")
    finally:
        engine.stop()
