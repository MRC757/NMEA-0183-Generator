"""
Tests for AIS encoding (core/ais.py) and simulated AIS traffic (core/ais_sim.py).

Reference sentences below were cross-checked with the independent pyais
decoder (v3.3.1); a small decoder here re-reads fields from the bits.
"""

import math
import random
from typing import Any, Dict

import pytest

from config.app_config import AisConfig, AisTargetConfig
from core import ais
from core.ais_sim import (
    AisTraffic, STATUS_ANCHORED, STATUS_MOORED, STATUS_UNDERWAY,
    report_interval, rhumb_destination,
)
from core.nmea_parser import calculate_checksum, parse_sentence
from core.ship_sim import rhumb_distance_nm, rhumb_bearing


# ---------------------------------------------------------------------------
# Minimal independent decoder
# ---------------------------------------------------------------------------

def dearmor(sentences):
    payload, fill = "", 0
    for s in sentences:
        f = s.strip().split("*")[0].split(",")
        payload += f[5]
        fill = int(f[6])
    bits = "".join(format((ord(ch) - 48) - (8 if ord(ch) - 48 > 40 else 0), "06b")
                   for ch in payload)
    return bits[:len(bits) - fill] if fill else bits


def u(bits, start, width):
    return int(bits[start:start + width], 2)


def s(bits, start, width):
    v = u(bits, start, width)
    return v - (1 << width) if v >= 1 << (width - 1) else v


def text(bits, start, chars):
    return "".join(ais.SIXBIT_TEXT[u(bits, start + 6 * i, 6)] for i in range(chars)).rstrip("@ ")


# ---------------------------------------------------------------------------
# Encoder
# ---------------------------------------------------------------------------

def test_reference_sentences():
    assert ais.encode(ais.msg1_bits(999000001, 36.944435, -76.33505, 12.3, 224.0, 215,
                                    ais.NAV_UNDER_WAY, rot=-30.0, second=33), "A") == \
        ["!AIVDM,1,1,,A,1>pf7h@qQsJRT=lE8tQHh6g20000,0*75\r\n"]
    assert ais.encode(ais.msg18_bits(999000004, 37.0, -76.1, 6.4, 45.0, 44, second=12), "B") == \
        ["!AIVDM,1,1,,B,B>pf7i00@6`rA@5Bgd0L8F65k006,0*5C\r\n"]
    assert ais.encode(ais.msg5_bits(999000003, "ATLANTIC STAR", "WDX1234", 70,
                                    *ais.dimensions(180, 28), draught=9.5,
                                    destination="NORFOLK"), "A", seq_id=3) == [
        "!AIVDM,2,1,3,A,5>pf7hh00001LAS7;?@5@h4q@T>1=@5800000016?hn>>40HtGkSlQSk2h00,0*35\r\n",
        "!AIVDM,2,2,3,A,00000000000,2*27\r\n",
    ]


def test_message_lengths_and_checksums():
    msgs = [
        ais.msg1_bits(1, 0, 0, 0, 0, 0), ais.msg18_bits(1, 0, 0, 0, 0, 0),
        ais.msg24a_bits(1, "X"), ais.msg24b_bits(1), ais.msg5_bits(1, "X"),
    ]
    assert [len(b) for b in msgs] == [168, 168, 168, 168, 424]
    for bits in msgs:
        for sentence in ais.encode(bits, "A", 7):
            line = sentence.rstrip("\r\n")
            assert len(line) <= 82
            body, cs = line[1:].split("*")
            assert calculate_checksum(body) == cs
            parsed = parse_sentence(line)
            assert parsed is not None and parsed["checksum_valid"]


def test_type1_fields_decode():
    bits = dearmor(ais.encode(ais.msg1_bits(
        366123456, -12.5, 145.25, 18.7, 359.95, 359, ais.NAV_MOORED, rot=720, second=59)))
    assert u(bits, 0, 6) == 1 and u(bits, 8, 30) == 366123456
    assert u(bits, 38, 4) == ais.NAV_MOORED
    assert s(bits, 42, 8) == 126                     # ROT clamps
    assert u(bits, 50, 10) == 187
    assert s(bits, 61, 28) == round(145.25 * 600000)
    assert s(bits, 89, 27) == round(-12.5 * 600000)
    assert u(bits, 116, 12) == 0                     # 359.95 rounds to 360.0 -> 0
    assert u(bits, 128, 9) == 359 and u(bits, 137, 6) == 59


def test_not_available_values():
    bits = dearmor(ais.encode(ais.msg1_bits(1, 0, 0, None, None, None)))
    assert s(bits, 42, 8) == -128 and u(bits, 50, 10) == 1023
    assert u(bits, 116, 12) == 3600 and u(bits, 128, 9) == 511 and u(bits, 137, 6) == 60


def test_rot_indicator():
    assert ais.encode_rot(0) == 0
    assert ais.encode_rot(30) == round(4.733 * math.sqrt(30))
    assert ais.encode_rot(-30) == -round(4.733 * math.sqrt(30))
    assert ais.encode_rot(10000) == 126
    assert ais.encode_rot(None) == -128


def test_text_fields():
    bits = dearmor(ais.encode(ais.msg24a_bits(5, "sea breeze ~2")))
    assert text(bits, 40, 20) == "SEA BREEZE  2"      # upper-cased, '~' replaced
    bits = dearmor(ais.encode(ais.msg5_bits(5, "A" * 30, "TOOLONGCALL")))
    assert text(bits, 112, 20) == "A" * 20          # truncated to 20
    assert text(bits, 70, 7) == "TOOLONG"


def test_dimensions():
    assert ais.dimensions(180, 28) == (126, 54, 14, 14)
    assert sum(ais.dimensions(37, 9)[:2]) == 37 and sum(ais.dimensions(37, 9)[2:]) == 9


def test_multipart_sequence_and_split():
    out = ais.encode(ais.msg5_bits(1, "X"), "B", seq_id=12)
    assert [o.split(",")[:5] for o in out] == [
        ["!AIVDM", "2", "1", "2", "B"], ["!AIVDM", "2", "2", "2", "B"]]
    assert out[0].split(",")[6].startswith("0") and out[1].split(",")[6].startswith("2")


# ---------------------------------------------------------------------------
# Traffic
# ---------------------------------------------------------------------------

def _target(**kw):
    base: Dict[str, Any] = dict(mmsi=999000001, name="TEST", lat=36.9, lon=-76.0)
    base.update(kw)
    return AisTargetConfig(**base)


def test_report_intervals():
    assert report_interval("A", STATUS_UNDERWAY, 10) == 10
    assert report_interval("A", STATUS_UNDERWAY, 18) == 6
    assert report_interval("A", STATUS_UNDERWAY, 25) == 2
    assert report_interval("A", STATUS_MOORED, 0) == 180
    assert report_interval("A", STATUS_ANCHORED, 0) == 180
    assert report_interval("B", STATUS_UNDERWAY, 8) == 30
    assert report_interval("B", STATUS_MOORED, 0) == 180


def test_rhumb_destination_roundtrip():
    lat, lon = rhumb_destination(36.9, -76.0, 45.0, 20.0)
    assert rhumb_distance_nm(36.9, -76.0, lat, lon) == pytest.approx(20.0, rel=1e-3)
    assert rhumb_bearing(36.9, -76.0, lat, lon) == pytest.approx(45.0, abs=0.05)


def test_moving_contact_follows_course_and_speed():
    cfg = AisConfig(targets=[_target(status=STATUS_UNDERWAY, cog=90.0, sog=12.0)])
    traffic = AisTraffic(cfg)
    for _ in range(600):
        traffic.step(1.0)                         # 10 minutes
    c = traffic.contacts[0]
    assert rhumb_distance_nm(36.9, -76.0, c.lat, c.lon) == pytest.approx(2.0, rel=1e-3)
    assert rhumb_bearing(36.9, -76.0, c.lat, c.lon) == pytest.approx(90.0, abs=0.05)
    traffic.reset()
    assert (c.lat, c.lon) == (36.9, -76.0)


@pytest.mark.parametrize("status", [STATUS_MOORED, STATUS_ANCHORED])
def test_stationary_contacts_stay_put(status):
    cfg = AisConfig(targets=[_target(status=status, cog=200.0, sog=5.0)])
    traffic = AisTraffic(cfg)
    traffic.step(3600)
    c = traffic.contacts[0]
    assert (c.lat, c.lon) == (36.9, -76.0)
    bits = dearmor(traffic.position_sentences(c, 10))
    assert u(bits, 38, 4) == (ais.NAV_MOORED if status == STATUS_MOORED else ais.NAV_AT_ANCHOR)
    assert u(bits, 50, 10) == 0                   # reports 0 kn


def test_schedule_static_first_then_intervals():
    cfg = AisConfig(targets=[_target(status=STATUS_UNDERWAY, cog=10, sog=10)])
    traffic = AisTraffic(cfg, rng=random.Random(1))
    sent = {}
    for tenth in range(0, 10 * 400):              # 400 s at 0.1 s steps
        now = tenth / 10
        for line in traffic.due_sentences(now, int(now) % 60):
            msg_type = u(dearmor([line]), 0, 6) if line.split(",")[1] == "1" else 5
            if line.split(",")[2] == "1":
                sent.setdefault(msg_type, []).append(now)
    assert sent[5][0] <= 3.0 and sent[1][0] <= 3.0          # both within first 3 s
    assert len(sent[5]) == 2                                # again after 360 s
    gaps = [b - a for a, b in zip(sent[1], sent[1][1:])]
    assert all(g == pytest.approx(10.0, abs=0.11) for g in gaps)


def test_class_b_sends_18_and_24():
    cfg = AisConfig(targets=[_target(ais_class="B", ship_type=37, status=STATUS_UNDERWAY, sog=6, cog=0)])
    traffic = AisTraffic(cfg, rng=random.Random(2))
    types = []
    for tenth in range(0, 40):
        for line in traffic.due_sentences(tenth / 10, 0):
            bits = dearmor([line])
            types.append((u(bits, 0, 6), u(bits, 38, 2) if u(bits, 0, 6) == 24 else None))
    assert (18, None) in types and (24, 0) in types and (24, 1) in types


def test_channels_alternate():
    cfg = AisConfig(targets=[_target(mmsi=999000001 + i) for i in range(4)])
    traffic = AisTraffic(cfg, rng=random.Random(3))
    lines = []
    for tenth in range(40):
        lines += traffic.due_sentences(tenth / 10, 0)
    singles = [l.split(",")[4] for l in lines if l.split(",")[1] == "1"]
    assert "A" in singles and "B" in singles


def _water_east_of(lon_limit):
    """Fake coastline: water east of a meridian."""
    return lambda lat, lon: lon > lon_limit


def test_random_contacts_within_range_on_water_unique_mmsi():
    cfg = AisConfig(random_count=40)
    water = _water_east_of(-76.0)
    traffic = AisTraffic(cfg, water=water, rng=random.Random(4))
    own = (36.9, -76.05)
    assert traffic.add_random(40, own) == 40
    mmsis = [t.mmsi for t in cfg.targets]
    assert len(set(mmsis)) == 40 and min(mmsis) >= 999000001
    for t in cfg.targets:
        d = rhumb_distance_nm(own[0], own[1], t.lat, t.lon)
        assert 0.5 - 1e-6 <= d <= 20.0 + 1e-6
        assert water(t.lat, t.lon)
        assert t.random and t.ais_class in ("A", "B") and t.name
        assert (t.sog > 0) == (t.status == STATUS_UNDERWAY)
    statuses = {t.status for t in cfg.targets}
    assert statuses == {STATUS_UNDERWAY, STATUS_ANCHORED, STATUS_MOORED}
    assert {t.ais_class for t in cfg.targets} == {"A", "B"}
    assert traffic.remove_random() == 40 and cfg.targets == []


def test_random_contacts_respawn_inside_range():
    cfg = AisConfig()
    traffic = AisTraffic(cfg, rng=random.Random(5))
    own = (36.9, -75.0)
    traffic.add_random(10, own)
    manual = _target(mmsi=123456789, status=STATUS_UNDERWAY, cog=90, sog=30,
                     lat=own[0], lon=own[1] + 0.3)
    cfg.targets.append(manual)
    traffic.sync()
    replaced = []
    for _ in range(int(4 * 3600 / 10)):               # 4 hours
        replaced += traffic.step(10.0, own)
    assert replaced, "nothing reached the edge"
    assert sum(t.random for t in cfg.targets) == 10    # count stays constant
    for c in traffic.contacts:
        if c.cfg.random:
            assert rhumb_distance_nm(own[0], own[1], c.lat, c.lon) <= 20.0 + 1e-6
    # Operator-placed contacts are never replaced
    assert any(t.mmsi == 123456789 for t in cfg.targets)
    assert len({t.mmsi for t in cfg.targets}) == len(cfg.targets)


def test_random_generation_gives_up_on_all_land():
    cfg = AisConfig()
    traffic = AisTraffic(cfg, water=lambda lat, lon: False, rng=random.Random(6))
    assert traffic.add_random(3, (38.5, -98.0)) == 0


def test_paused_reports_zero_speed():
    cfg = AisConfig(targets=[_target(status=STATUS_UNDERWAY, cog=0, sog=12)])
    traffic = AisTraffic(cfg)
    bits = dearmor(traffic.position_sentences(traffic.contacts[0], 0, running=False))
    assert u(bits, 50, 10) == 0
    bits = dearmor(traffic.position_sentences(traffic.contacts[0], 0, running=True))
    assert u(bits, 50, 10) == 120
