"""
Simulated satellites: GGA, GSA and GSV must agree with each other.
"""

import math
import os
import socket
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig, NmeaSentenceConfig, UdpEndpointConfig
from core import gnss_sim
from core.nmea_parser import parse_sentence
from core.nmea_sentences import SENTENCE_LOOKUP

NOW = datetime(2026, 12, 2, 18, 0, 0, tzinfo=timezone.utc)


def _defaults(sid):
    return {f.name: f.default for f in SENTENCE_LOOKUP[sid].fields}


# ---------------------------------------------------------------------------
# Pure model
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("used", [0, 3, 4, 8, 12, 14])
def test_constellation_counts(used):
    sats = gnss_sim.constellation(used, NOW)
    assert sum(s.used for s in sats) == used
    assert len(sats) == min(used + gnss_sim.EXTRA_IN_VIEW, gnss_sim.MAX_IN_VIEW)
    assert len({s.prn for s in sats}) == len(sats)
    assert all(1 <= s.prn <= 32 and 0 < s.elevation < 90 and 0 <= s.azimuth < 360 for s in sats)
    # Used satellites are higher and stronger than the extra ones
    for s in sats:
        if not s.used:
            assert s.elevation <= 15 and (s.snr is None or s.snr < 30)


def test_gsa_fields_match_and_mode():
    for used, mode in ((8, "3"), (4, "3"), (3, "2"), (2, "1")):
        f = gnss_sim.gsa_fields(gnss_sim.constellation(used, NOW), 1.3)
        prns = [f[f"sv{i:02d}"] for i in range(1, 13) if f[f"sv{i:02d}"]]
        assert len(prns) == used and f["mode2"] == mode
        p, h, v = float(f["pdop"]), float(f["hdop"]), float(f["vdop"])
        assert h == 1.3 and v > h and p == pytest.approx(math.hypot(h, v), abs=0.06)
    big = gnss_sim.gsa_fields(gnss_sim.constellation(14, NOW), 1.0)
    assert sum(1 for i in range(1, 13) if big[f"sv{i:02d}"]) == 12   # 12 slots max


def test_gsv_messages_split_four_per_sentence():
    sats = gnss_sim.constellation(9, NOW)
    msgs = gnss_sim.gsv_messages(sats)
    assert len(msgs) == math.ceil(len(sats) / 4)
    for i, f in enumerate(msgs, start=1):
        assert f[0] == str(len(msgs)) and f[1] == str(i) and int(f[2]) == len(sats)
        assert len(f) == 3 + 4 * min(4, len(sats) - 4 * (i - 1))


def test_deterministic_and_drifts_slowly():
    a = gnss_sim.constellation(8, NOW)
    assert a == gnss_sim.constellation(8, NOW)
    later = gnss_sim.constellation(8, NOW + timedelta(minutes=10))
    assert [s.prn for s in later] == [s.prn for s in a]
    moves = [abs((x.azimuth - y.azimuth + 180) % 360 - 180) for x, y in zip(a, later)]
    assert 0 < max(moves) <= 4


def test_gga_params_parsing():
    assert gnss_sim.parse_gga_params({"num_satellites": "09", "hdop": "1.4"}) == (9, 1.4)
    assert gnss_sim.parse_gga_params({"num_satellites": "", "hdop": "x"}) == (8, 1.0)
    assert gnss_sim.parse_gga_params({"num_satellites": "40", "hdop": "0.1"}) == (24, 0.5)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def _engine(sentences):
    from core.engine import NmeaEngine
    return NmeaEngine(AppConfig(sentences=sentences))


def _gga(num, hdop, enabled=True):
    f = _defaults("GGA")
    f.update(num_satellites=num, hdop=hdop)
    return NmeaSentenceConfig(sentence_id="GGA", fields=f, enabled=enabled)


def test_gga_gsa_gsv_agree(app):
    gsa = NmeaSentenceConfig(sentence_id="GSA", fields=_defaults("GSA"))
    gsv = NmeaSentenceConfig(sentence_id="GSV", fields=_defaults("GSV"))
    engine = _engine([_gga("10", "1.1"), gsa, gsv])
    try:
        gsa_p = parse_sentence(engine.build_raw(gsa))
        assert gsa_p is not None and gsa_p["checksum_valid"]
        used = [x for x in gsa_p["fields"][2:14] if x]
        assert len(used) == 10 and gsa_p["fields"][15] == "1.1"
        lines = [l for l in engine.build_raw(gsv).split("\r\n") if l]
        in_view = set()
        for i, line in enumerate(lines, start=1):
            p = parse_sentence(line)
            assert p is not None and p["checksum_valid"] and len(line) <= 82
            assert p["fields"][:2] == [str(len(lines)), str(i)]
            in_view.update(p["fields"][3::4])
        assert set(used) <= in_view                       # every used SV is in view
        first = parse_sentence(lines[0])
        assert first is not None and int(first["fields"][2]) == len(in_view) == 13
    finally:
        engine.stop()


def test_follows_gga_edits_and_gns_fallback(app):
    gsa = NmeaSentenceConfig(sentence_id="GSA", fields=_defaults("GSA"))
    gga = _gga("06", "2.0")
    engine = _engine([gga, gsa])
    try:
        assert engine.gnss_params() == (6, 2.0)
        gga.fields = {**gga.fields, "num_satellites": "11"}
        assert engine.gnss_params() == (11, 2.0)
    finally:
        engine.stop()
    gns = NmeaSentenceConfig(sentence_id="GNS", fields={**_defaults("GNS"), "num_satellites": "07", "hdop": "1.5"})
    engine = _engine([gns, gsa])
    try:
        assert engine.gnss_params() == (7, 1.5)
    finally:
        engine.stop()
    engine = _engine([gsa])
    try:
        assert engine.gnss_params() == (8, 1.0)
    finally:
        engine.stop()


def test_typed_values_when_switched_off(app):
    f = _defaults("GSV")
    f.update(num_svs="01", sv1_prn="07", sv1_elev="45", sv1_az="120", sv1_snr="40")
    gsv = NmeaSentenceConfig(sentence_id="GSV", fields=f, use_sat_sim=False)
    engine = _engine([_gga("08", "1.0"), gsv])
    try:
        assert engine.build_raw(gsv).startswith("$GPGSV,1,1,01,07,45,120,40*")
    finally:
        engine.stop()


def test_multi_sentence_gsv_sent_as_separate_datagrams(app):
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(0.5)
    port = rx.getsockname()[1]
    gsv = NmeaSentenceConfig(sentence_id="GSV", fields=_defaults("GSV"),
                             outputs=[f"UDP:127.0.0.1:{port}"])
    from core.engine import NmeaEngine
    cfg = AppConfig(sentences=[_gga("09", "1.0"), gsv])
    cfg.udp_endpoints = [UdpEndpointConfig(host="127.0.0.1", port=port, enabled=True)]
    engine = NmeaEngine(cfg)
    sent = []
    engine.sentence_sent.connect(lambda oid, raw: sent.append(raw))
    engine.start()
    try:
        engine.send_now(gsv)
        datagrams = []
        end = time.time() + 1
        while time.time() < end and len(datagrams) < 3:
            try:
                datagrams.append(rx.recvfrom(4096)[0].decode())
            except socket.timeout:
                break
        from PySide6.QtWidgets import QApplication
        QApplication.processEvents()
        assert len(datagrams) == 3                        # 12 in view -> 3 sentences
        assert all(d.count("$") == 1 and d.endswith("\r\n") for d in datagrams)
        assert len(sent) == 3                             # Monitor shows each one
    finally:
        engine.stop()
        rx.close()


def test_config_default_and_old_files():
    assert NmeaSentenceConfig().use_sat_sim is True
    old = AppConfig._from_dict({"sentences": [{"sentence_id": "GSA"}]})
    assert old.sentences[0].use_sat_sim is True
