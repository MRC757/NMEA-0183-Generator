"""
Tests for Record to file (core/session_log.py, the engine and the Monitor
tab) and for position sentences following the running ship simulation.
"""

import os
import re
import socket
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig, NmeaSentenceConfig, UdpEndpointConfig
from core import session_log
from core.session_log import SessionLog

LINE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z  (TX|RX|PARSED|ERROR) +\S+  .+$")


def _lines(path):
    with open(path, encoding="utf-8") as f:
        return [l.rstrip("\n") for l in f if not l.startswith("#")]


def test_writes_timestamped_lines(tmp_path):
    log = SessionLog()
    assert log.start(str(tmp_path / "logs")) == ""
    log.write("TX", "UDP:192.168.0.61:6142", "!AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C\r\n")
    log.write("RX", "COM3", "$ECAIQ,ACA*30")
    path = log.path
    log.stop()
    assert os.path.basename(path).startswith("NMEA_Log_") and path.endswith(".txt")
    lines = _lines(path)
    assert len(lines) == 2 and all(LINE.match(l) for l in lines), lines
    assert lines[0].endswith("  !AIVDM,1,1,,B,15M67FC000G?ufbE`FepT@3n00Sa,0*5C")
    assert " RX     COM3  $ECAIQ,ACA*30" in lines[1]
    log.write("TX", "X", "after stop")                     # ignored
    assert len(_lines(path)) == 2


def test_each_recording_is_a_new_file(tmp_path):
    log = SessionLog()
    log.start(str(tmp_path))
    first = log.path
    log.start(str(tmp_path))
    assert log.path != first and os.path.exists(first)
    log.stop()


def test_rolls_over_to_a_new_file(tmp_path, monkeypatch):
    monkeypatch.setattr(session_log, "MAX_FILE_BYTES", 500)
    log = SessionLog()
    log.start(str(tmp_path))
    for i in range(40):
        log.write("TX", "COM1", f"$GPHDT,{i}.0,T*00")
    log.stop()
    files = sorted(os.listdir(tmp_path))
    assert len(files) >= 2
    total = sum(len(_lines(tmp_path / f)) for f in files)
    assert total == 40                                      # nothing lost


def test_bad_folder_reports_an_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    log = SessionLog()
    assert "Can't record" in log.start(str(blocker / "logs"))
    assert not log.active


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_engine_records_sent_received_and_errors(app, tmp_path):
    from PySide6.QtWidgets import QApplication
    from core.engine import NmeaEngine
    ecdis = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ecdis.bind(("127.0.0.1", 0))
    port, listen = ecdis.getsockname()[1], _free_port()
    cfg = AppConfig()
    cfg.udp_endpoints = [UdpEndpointConfig(host="127.0.0.1", port=port, enabled=True,
                                           send=True, receive=True, listen_port=listen)]
    engine = NmeaEngine(cfg)
    engine.start()
    try:
        assert engine.start_recording(str(tmp_path)) == ""
        engine.send_now(NmeaSentenceConfig(sentence_id="HDT", outputs=[f"UDP:127.0.0.1:{port}"]))
        ecdis.sendto(b"$ECAIQ,ACA*30\r\n", ("127.0.0.1", listen))
        engine.error_occurred.emit("Test", "something went wrong")
        end = time.time() + 2
        while time.time() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        path = engine.recorder.path
        engine.stop_recording()
    finally:
        engine.stop()
        ecdis.close()
    lines = _lines(path)
    kinds = [l.split()[1] for l in lines]
    assert "TX" in kinds and "RX" in kinds and "ERROR" in kinds
    assert any("$ECAIQ,ACA*30" in l for l in lines)
    assert any("$AIACA" in l for l in lines)                # the transponder's reply
    assert any("something went wrong" in l for l in lines)


def test_monitor_tab_record_checkbox(app, tmp_path):
    from core.engine import NmeaEngine
    from ui.tabs.monitor_tab import MonitorTab
    cfg = AppConfig()
    cfg.monitor.record_folder = str(tmp_path)
    engine = NmeaEngine(cfg)
    tab = MonitorTab(cfg, engine)
    try:
        assert not engine.recorder.active and "Not recording" in tab._rec_status.text()
        tab._cb_record.setChecked(True)
        assert engine.recorder.active and cfg.monitor.record_to_file
        assert engine.recorder.path.startswith(str(tmp_path))
        assert "Recording to" in tab._rec_status.text()
        tab._cb_record.setChecked(False)
        assert not engine.recorder.active and not cfg.monitor.record_to_file
    finally:
        engine.recorder.stop()
        engine.stop()
        tab.close()


def test_recording_left_on_starts_with_the_program(app, tmp_path):
    from core.engine import NmeaEngine
    from ui.tabs.monitor_tab import MonitorTab
    cfg = AppConfig()
    cfg.monitor.record_folder, cfg.monitor.record_to_file = str(tmp_path), True
    engine = NmeaEngine(cfg)
    tab = MonitorTab(cfg, engine)
    try:
        assert engine.recorder.active and tab._cb_record.isChecked()
    finally:
        engine.recorder.stop()
        engine.stop()
        tab.close()


# ---------------------------------------------------------------------------
# Position sentences follow the running simulation
# ---------------------------------------------------------------------------

def test_position_sentences_follow_running_simulation(app):
    from core.engine import NmeaEngine
    cfg = AppConfig()
    cfg.ship_sim.waypoints = [{"lat": 33.05, "lon": -91.16}, {"lat": 33.20, "lon": -91.10}]
    engine = NmeaEngine(cfg)
    fixed = {"latitude": "3656.661", "lat_dir": "N", "longitude": "07620.103",
             "lon_dir": "W"}
    gll = NmeaSentenceConfig(sentence_id="GLL", use_ship_sim=False, fields=dict(fixed))
    hdt = NmeaSentenceConfig(sentence_id="HDT", use_ship_sim=False,
                             fields={"heading": "123.4", "true": "T"})
    try:
        assert "3656.661" in engine.build_raw(gll)            # not running: typed values
        assert engine.ship_start()
        raw = engine.build_raw(gll)
        assert "3656.661" not in raw and ",3303.0" in raw and ",W," in raw
        assert "123.4" in engine.build_raw(hdt)              # not a position sentence
        engine.ship_pause()
        assert "3656.661" in engine.build_raw(gll)
    finally:
        engine.stop()
