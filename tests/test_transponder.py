"""
Tests for the emulated EAIS transponder: replies to an ECDIS's queries
($--AIQ,ACA / SSD / VSD, $PUCG,STEDS,Q), settings it sends (SSD, VSD,
$PUCG,STEDS,S), config, and the engine answering over UDP.
"""

import json
import os
import socket
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig, TransponderConfig, UdpEndpointConfig
from core import transponder as tp
from core.nmea_parser import calculate_checksum

# The queries the user's ECDIS sends, exactly as captured
ECDIS_QUERIES = ["$ECAIQ,ACA*30", "$ECAIQ,SSD*37", "$ECAIQ,VSD*32",
                 "$PUCG,STEDS,Q,0,1,0,0,0000*28"]


def _fields(sentence):
    body, _, check = sentence.strip()[1:].partition("*")
    assert check == calculate_checksum(body)          # every reply has a valid checksum
    assert len(sentence.strip()) <= 82
    return body.split(",")


def _cfg(**kw):
    c = TransponderConfig(name="CG25231", callsign="SHARK", to_bow=7, to_stern=3,
                          to_port=1, to_starboard=2, draught_m=1.2, persons=4,
                          destination="VICKSBURG", eta_month=12, eta_day=3, eta_hour=14,
                          eta_minute=30, steds_asset_type=58)
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def test_replies_to_the_ecdis_queries():
    c = _cfg()
    replies = [tp.handle(q, c) for q in ECDIS_QUERIES]
    assert all(r[0] and not r[1] and not r[2] and not r[3] for r in replies)
    aca, ssd, vsd, steds = (_fields(r[0][0]) for r in replies)
    assert aca[0] == "AIACA" and len(aca) == 20         # address + 19 fields
    assert (aca[11], aca[13], aca[18]) == ("2087", "2088", "1")
    assert ssd == ["AISSD", "SHARK", "CG25231", "7", "3", "1", "2", "0", "AI"]
    assert vsd == ["AIVSD", "55", "1.2", "4", "VICKSBURG", "143000.00", "03", "12", "0", "0"]
    assert steds == ["PUCG", "STEDS", "R", "0", "1", "0", "0", "0058"]


def test_not_available_values():
    c = TransponderConfig(name="", callsign="")
    ssd = _fields(tp.ssd(c))
    assert ssd[1] == "@@@@@@@" and ssd[2] == "@" * 20
    vsd = _fields(tp.vsd(c))
    assert (vsd[5], vsd[6], vsd[7]) == ("246000.00", "00", "00")


def test_message_selection_is_always_6_8():
    c = _cfg()
    replies, changed, note, _info = tp.handle("$PUCG,STEDS,S,2,0,1,1,0100", c)
    assert changed and "6/8" in note
    assert _fields(replies[0])[3:] == ["2", "1", "1", "1", "0100"]
    assert (c.steds_transmit_mode, c.steds_nv_persist, c.steds_unit_type,
            c.steds_asset_type) == (2, 1, 1, 100)


def test_steds_set_with_empty_fields_keeps_values():
    c = _cfg(steds_transmit_mode=1)
    replies, changed, note, _info = tp.handle("$PUCG,STEDS,S,,1,,,", c)
    assert changed and not note and c.steds_transmit_mode == 1 and c.steds_asset_type == 58


def test_settings_sent_by_the_ecdis_are_stored():
    c = _cfg()
    body = "ECSSD,NEWCALL,NEW NAME,10,20,3,4,0,AI"
    assert tp.handle(f"${body}*{calculate_checksum(body)}", c) == ([], True, "", {})
    assert (c.callsign, c.name, c.to_bow, c.to_stern, c.to_port, c.to_starboard) == \
        ("NEWCALL", "NEW NAME", 10, 20, 3, 4)
    body = "ECVSD,35,4.5,12,NORFOLK,083000.00,05,01,5,0"
    assert tp.handle(f"${body}*{calculate_checksum(body)}", c)[1]
    assert (c.ship_type, c.draught_m, c.persons, c.destination, c.eta_hour,
            c.eta_minute, c.eta_day, c.eta_month, c.nav_status) == \
        (35, 4.5, 12, "NORFOLK", 8, 30, 5, 1, 5)
    tp.handle("$ECVSD,,,,,,,,,", c)                        # empty fields: no change
    assert c.destination == "NORFOLK" and c.ship_type == 35


@pytest.mark.parametrize("line", [
    "$ECAIQ,ACA*31",            # bad checksum
    "$ECGPQ,GGA",               # query for another listener
    "$ECAIQ,XYZ",               # unknown sentence
    "$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,",
    "!AIVDM,1,1,,A,15M67FC000G?ufbE`FepT@3n00Sa,0*5C",
    "$AISSD,X,Y,1,2,3,4,0,AI",  # our own talker: not a setting
    "", "garbage",
])
def test_ignored(line):
    assert tp.handle(line, _cfg()) == ([], False, "", {})


def test_disabled_sends_nothing():
    assert tp.handle(ECDIS_QUERIES[0], _cfg(enabled=False)) == ([], False, "", {})


# The text "TEST 123" the user's ECDIS sent (with its key), exactly as captured
ECDIS_BBM = "!ECBBM,1,1,1,1,26,FqjFoDUQOm09fKm>>e:epUqM4pT,2*3D"
ECDIS_KEY = "7A4689F9C3D56149B0E19DB567CE058F"


def test_bbm_from_ecdis_is_acknowledged_and_decoded():
    replies, changed, note, info = tp.handle(ECDIS_BBM, _cfg(), [ECDIS_KEY])
    assert _fields(replies[0]) == ["AIABK", "", "A", "26", "1", "3"]   # broadcast done
    assert not changed and not note
    assert info == {"message": 26, "to": "broadcast", "fid": 28, "text": "TEST 123",
                    "ack": True, "crc_ok": True}
    _r, _c, _n, info = tp.handle(ECDIS_BBM, _cfg(), ["2A" * 16])         # wrong key
    assert "text" not in info and info["fid"] == 28


def test_multipart_abm_acknowledged_after_last_part():
    from core import eais
    from core.ais_crypto import TEST_KEY_HEX
    bits = eais.text_bits(366000003, TEST_KEY_HEX, "HELLO FROM THE ECDIS " * 4,
                          dest_mmsi=366999002)[72:]          # binary part of message 6
    payload, fill = __import__("core.ais", fromlist=["armor"]).armor(bits)
    parts = [payload[i:i + 40] for i in range(0, len(payload), 40)]
    lines = []
    for n, part in enumerate(parts, 1):
        body = f"ECABM,{len(parts)},{n},5,366999002,2,6,{part},{fill if n == len(parts) else 0}"
        lines.append(f"!{body}*{calculate_checksum(body)}")
    results = [tp.handle(l, _cfg(), [TEST_KEY_HEX]) for l in lines]
    assert all(r[0] == [] for r in results[:-1])
    replies, _c, _n, info = results[-1]
    assert _fields(replies[0]) == ["AIABK", "366999002", "B", "6", "5", "0"]
    assert info["fid"] == 55 and info["text"] == "HELLO FROM THE ECDIS " * 4


def test_text_fields_drop_nmea_reserved_characters():
    c = _cfg(name="A,B*C$D!E", destination="X^Y~Z")
    assert _fields(tp.ssd(c))[2] == "A B C D E"
    assert _fields(tp.vsd(c))[4] == "X Y Z"


def test_config_round_trip_and_old_files():
    cfg = AppConfig()
    assert cfg.transponder.enabled and cfg.transponder.steds_transmit_mode == 0
    cfg.transponder.name = "CG25231"
    cfg.transponder.steds_asset_type = 58
    back = AppConfig._from_dict(json.loads(json.dumps(cfg._to_dict())))
    assert back.transponder.name == "CG25231" and back.transponder.steds_asset_type == 58
    old = AppConfig._from_dict({"theme": "dark"})
    assert old.transponder == TransponderConfig()


# ---------------------------------------------------------------------------
# Engine: answers over UDP through the endpoint the query came from
# ---------------------------------------------------------------------------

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


def _run_engine(app, send=True):
    from PySide6.QtWidgets import QApplication
    from core.engine import NmeaEngine
    ecdis = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ecdis.bind(("127.0.0.1", 0))
    ecdis.settimeout(0.05)
    ecdis_port, gen_port = ecdis.getsockname()[1], _free_port()
    cfg = AppConfig()
    cfg.transponder.name = "CG25231"
    cfg.ais.keys[0].key_hex = ECDIS_KEY
    cfg.udp_endpoints = [UdpEndpointConfig(host="127.0.0.1", port=ecdis_port,
                                           enabled=True, send=send, receive=True,
                                           listen_port=gen_port)]
    engine = NmeaEngine(cfg)
    errors, parsed = [], []
    engine.error_occurred.connect(lambda src, msg: errors.append(msg))
    engine.sentence_parsed.connect(lambda src, sid, d: parsed.append((sid, d)))
    engine.start()
    got = []
    try:
        for q in ECDIS_QUERIES + [ECDIS_BBM]:
            ecdis.sendto((q + "\r\n").encode(), ("127.0.0.1", gen_port))
        end = time.time() + 2
        while time.time() < end and len(got) < 5:
            QApplication.processEvents()
            try:
                got.append(ecdis.recvfrom(4096)[0].decode().strip())
            except socket.timeout:
                pass
        if not send:
            for _ in range(20):
                QApplication.processEvents()
                time.sleep(0.01)
    finally:
        engine.stop()
        ecdis.close()
    _run_engine.parsed = parsed
    return got, errors


def test_engine_answers_the_ecdis(app):
    got, errors = _run_engine(app)
    assert not errors, errors
    assert sorted(s.split(",")[0] for s in got) == ["$AIABK", "$AIACA", "$AISSD", "$AIVSD",
                                                    "$PUCG"]
    expected = ("ECDIS BBM", {"message": "26", "to": "broadcast", "fid": "28",
                              "text": "TEST 123", "ack": "True", "crc_ok": "True"})
    assert expected in _run_engine.parsed
    assert next(s for s in got if s.startswith("$AISSD")).split(",")[2] == "CG25231"


def test_engine_says_when_send_is_off(app):
    got, errors = _run_engine(app, send=False)
    assert got == []
    assert len([e for e in errors if "tick Send" in e]) == 1   # said once, not per query


# ---------------------------------------------------------------------------
# Own-ship reports (!AIVDO) for the ECDIS's AIS "Own Ship" page
# ---------------------------------------------------------------------------

def _vdo_bits(lines):
    from core import eais
    payload = "".join(_fields(l)[5] for l in lines)
    fill = int(_fields(lines[-1])[6])
    return eais.dearmor(payload, fill)


def test_vdo_position_is_own_ship_message_1():
    c = _cfg(mmsi=366999001, nav_status=0)
    lines = tp.vdo_position(c, 33.0455, -91.1645, 10.0, 190.0, 190.0, 0.0, second=12)
    assert len(lines) == 1 and lines[0].startswith("!AIVDO,1,1,,A,")
    b = _vdo_bits(lines)
    assert int(b[0:6], 2) == 1 and int(b[8:38], 2) == 366999001
    assert int(b[50:60], 2) == 100                                   # 10.0 kn
    lon = int(b[61:89], 2) - (1 << 28 if b[61] == "1" else 0)
    lat = int(b[89:116], 2) - (1 << 27 if b[89] == "1" else 0)
    assert abs(lon / 600000 + 91.1645) < 1e-5 and abs(lat / 600000 - 33.0455) < 1e-5


def test_vdo_static_is_own_ship_message_5():
    from core.ais import sixbit_clean
    c = _cfg(mmsi=366999001, imo=9074729)
    lines = tp.vdo_static(c, seq_id=3)
    assert len(lines) == 2 and all(l.startswith("!AIVDO,2,") for l in lines)
    b = _vdo_bits(lines)
    assert int(b[0:6], 2) == 5 and int(b[8:38], 2) == 366999001
    assert int(b[40:70], 2) == 9074729
    assert int(b[232:240], 2) == 55                                  # ship type


def test_static_signature_follows_settings():
    c = _cfg()
    before = tp.static_signature(c)
    c.destination = "MEMPHIS"
    assert tp.static_signature(c) != before


def test_engine_sends_own_ship_vdo(app):
    from PySide6.QtWidgets import QApplication
    from core.engine import NmeaEngine
    ecdis = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ecdis.bind(("127.0.0.1", 0))
    ecdis.settimeout(0.05)
    out = f"UDP:127.0.0.1:{ecdis.getsockname()[1]}"
    cfg = AppConfig()
    cfg.udp_endpoints = [UdpEndpointConfig(host="127.0.0.1", port=ecdis.getsockname()[1],
                                           enabled=True, send=True, receive=False)]
    cfg.ais.enabled, cfg.ais.outputs, cfg.ais.targets = True, [out], []
    from config.app_config import NmeaSentenceConfig
    cfg.sentences = [NmeaSentenceConfig(sentence_id="GGA", enabled=False, fields={
        "latitude": "3302.730", "lat_dir": "N", "longitude": "09109.870", "lon_dir": "W"})]
    engine = NmeaEngine(cfg)
    engine.start()
    got = []
    try:
        end = time.time() + 2.5
        while time.time() < end:
            QApplication.processEvents()
            try:
                got.append(ecdis.recvfrom(4096)[0].decode().strip())
            except socket.timeout:
                pass
    finally:
        engine.stop()
        ecdis.close()
    vdo = [g for g in got if g.startswith("!AIVDO")]
    assert sum(1 for g in vdo if g.startswith("!AIVDO,2,")) == 2       # message 5 once
    positions = [g for g in vdo if g.startswith("!AIVDO,1,1")]
    assert 2 <= len(positions) <= 3                                    # once a second
    b = _vdo_bits(positions[:1])
    assert int(b[8:38], 2) == 999000000
