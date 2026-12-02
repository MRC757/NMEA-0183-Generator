"""
Monitor tab: lines are written in batches (heavy-traffic performance),
with pause/resume, the line limit and counters still behaving correctly.
"""

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture
def monitor(app):
    from core.engine import NmeaEngine
    from ui.tabs.monitor_tab import MonitorTab
    cfg = AppConfig()
    cfg.monitor.max_lines = 100
    engine = NmeaEngine(cfg)
    tab = MonitorTab(cfg, engine)
    yield tab
    engine.stop()
    tab.close()


def _lines(tab):
    return [l for l in tab._log.toPlainText().splitlines() if l]


def test_lines_are_batched_then_written(monitor):
    for i in range(5):
        monitor.on_sentence_sent("UDP:1", f"$GPHDT,{i}.0,T*00")
    assert _lines(monitor) == []                  # nothing written per line
    monitor._flush()
    lines = _lines(monitor)
    assert len(lines) == 5 and lines[0].endswith("$GPHDT,0.0,T*00")
    assert monitor._stats_sent.text() == "Sent: 5"


def test_counters_and_errors(monitor):
    monitor.on_sentence_received("COM3", "$GPGGA,1*00")
    monitor.on_error("COM3", "boom")
    monitor._flush()
    assert monitor._stats_recv.text() == "Received: 1"
    assert monitor._stats_err.text() == "Errors: 1"
    assert any("[ERROR] [COM3]  boom" in l for l in _lines(monitor))


def test_line_limit_holds_under_bursts(monitor):
    for i in range(1000):
        monitor.on_sentence_sent("UDP:1", f"$GPHDT,{i}.0,T*00")
    monitor._flush()
    lines = _lines(monitor)
    assert len(lines) <= 100
    assert lines[-1].endswith("$GPHDT,999.0,T*00")   # newest kept


def test_pause_holds_and_resume_releases_in_order(monitor):
    monitor._pause_btn.setChecked(True)
    for i in range(3):
        monitor.on_sentence_sent("UDP:1", f"$GPHDT,{i}.0,T*00")
    monitor._flush()
    assert _lines(monitor) == []
    monitor._pause_btn.setChecked(False)
    lines = _lines(monitor)
    assert [l.split()[-1] for l in lines] == [f"$GPHDT,{i}.0,T*00" for i in range(3)]


def test_filter_and_clear(monitor):
    monitor._filter_edit.setText("GGA")
    monitor.on_sentence_sent("UDP:1", "$GPHDT,1.0,T*00")
    monitor.on_sentence_sent("UDP:1", "$GPGGA,1*00")
    monitor._flush()
    assert len(_lines(monitor)) == 1 and "GGA" in _lines(monitor)[0]
    monitor.on_sentence_sent("UDP:1", "$GPGGA,2*00")
    monitor._clear()
    monitor._flush()
    assert _lines(monitor) == [] and monitor._stats_sent.text() == "Sent: 0"
