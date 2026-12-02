"""
Tests for sending to an ECDIS on the same PC over the network loopback.

A plain UDP socket bound on 127.0.0.1 stands in for the ECDIS.
"""

import json
import os
import socket
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig, UdpEndpointConfig, NmeaSentenceConfig
from core.udp_manager import UdpManager, is_local_host, udp_port_in_use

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
# Port check and local host detection
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("addr", ["127.0.0.1", "0.0.0.0"])
@pytest.mark.parametrize("mode", ["plain", "reuse", "exclusive"])
def test_port_in_use_detects_every_kind_of_listener(addr, mode):
    ecdis = _fake_ecdis(addr, mode)
    port = ecdis.getsockname()[1]
    try:
        assert udp_port_in_use(port)
    finally:
        ecdis.close()
    assert not udp_port_in_use(port)


@pytest.mark.parametrize("host,local", [
    ("127.0.0.1", True), ("127.10.0.1", True), ("localhost", True),
    ("LOCALHOST", True), ("::1", True), (socket.gethostname(), True),
    ("8.8.8.8", False), ("192.0.2.10", False), ("", False),
])
def test_is_local_host(host, local):
    assert is_local_host(host) is local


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


# ---------------------------------------------------------------------------
# Engine: never claims the ECDIS's port
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def test_engine_never_binds_the_local_ecdis_port(app):
    from core.engine import NmeaEngine
    ecdis = _fake_ecdis()                         # ECDIS listening on 127.0.0.1
    port = ecdis.getsockname()[1]
    cfg = AppConfig()
    # A risky legacy endpoint: Receive on, Local Port = the ECDIS's port
    cfg.udp_endpoints = [UdpEndpointConfig(host="127.0.0.1", port=port, local_port=port,
                                           enabled=True, send=True, receive=True)]
    engine = NmeaEngine(cfg)
    errors = []
    engine.error_occurred.connect(lambda eid, msg: errors.append(msg))
    engine.start()
    try:
        assert port not in engine.bound_udp_ports()
        assert any("Local port" in e for e in errors)
        assert any("Receive skipped" in e for e in errors)
        hdt = NmeaSentenceConfig(sentence_id="HDT", fields={"heading": "123.4", "indicator": "T"},
                                 outputs=[f"UDP:127.0.0.1:{port}"])
        engine.send_now(hdt)
        got = _recv_all(ecdis, 0.5)
        assert got and got[0].startswith("$GPHDT,123.4,T*")
    finally:
        engine.stop()
        ecdis.close()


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


def test_local_endpoint_locks_receive_until_listen_port_set(tab):
    from PySide6.QtWidgets import QCheckBox, QLineEdit, QSpinBox
    from ui.tabs.connections_tab import UDP_HOST, UDP_PORT, UDP_RECV, UDP_LISTEN, UDP_LOCAL
    tab._add_udp_endpoint()
    t = tab._udp_table
    host = t.cellWidget(0, UDP_HOST)
    recv = t.cellWidget(0, UDP_RECV)
    listen = t.cellWidget(0, UDP_LISTEN)
    assert isinstance(host, QLineEdit) and isinstance(recv, QCheckBox) and isinstance(listen, QSpinBox)
    assert host.text() == "127.0.0.1"
    assert not recv.isEnabled() and not recv.isChecked()
    listen.setValue(29999)
    assert recv.isEnabled()
    host.setText("192.0.2.10")                    # a remote device: no restriction
    listen.setValue(0)
    assert recv.isEnabled()
    host.setText("localhost")
    assert not recv.isEnabled()
    port = t.cellWidget(0, UDP_PORT)
    local = t.cellWidget(0, UDP_LOCAL)
    assert isinstance(port, QSpinBox) and isinstance(local, QSpinBox)
    local.setValue(port.value())
    assert tab._udp_warning.isVisibleTo(tab) and "Local Port" in tab._udp_warning.text()


def test_ecdis_setup_creates_endpoints_and_routes(tab):
    cfg = tab._config
    cfg.sentences = [NmeaSentenceConfig(sentence_id="GGA", outputs=["COM7"]),
                     NmeaSentenceConfig(sentence_id="HDT", outputs=[])]
    nmea_port, ais_port = _free_port(), _free_port()
    tab.apply_ecdis_setup(nmea_port, ais_port)
    eps = [(u.host, u.port, u.send, u.receive, u.enabled) for u in cfg.udp_endpoints]
    assert eps == [("127.0.0.1", nmea_port, True, False, True),
                   ("127.0.0.1", ais_port, True, False, True)]
    nmea_id, ais_id = f"UDP:127.0.0.1:{nmea_port}", f"UDP:127.0.0.1:{ais_port}"
    assert cfg.sentences[0].outputs == ["COM7", nmea_id]       # existing routes kept
    assert cfg.sentences[1].outputs == [nmea_id]
    assert cfg.ais.outputs == [ais_id]
    assert nmea_port not in tab._engine.bound_udp_ports()
    # Running it again doesn't duplicate anything; sharing one port works too
    tab.apply_ecdis_setup(nmea_port, None)
    assert len(cfg.udp_endpoints) == 2
    assert cfg.ais.outputs == [nmea_id]
    assert cfg.sentences[1].outputs == [nmea_id]


def test_dialog_port_status(app):
    from ui.dialogs.ecdis_setup_dialog import EcdisSetupDialog
    ecdis = _fake_ecdis()
    busy = ecdis.getsockname()[1]
    free = _free_port()
    dlg = EcdisSetupDialog(None, busy, None, own_ports={free + 1 if free < 65535 else free - 1})
    try:
        assert dlg.port_status(busy)[0] is True
        assert dlg.port_status(free)[0] is False
        own = next(iter(dlg._own_ports))
        assert "this program" in dlg.port_status(own)[1]
        assert dlg.result_ports() == (busy, None)
    finally:
        dlg.close()
        ecdis.close()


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
