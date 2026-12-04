"""
Tests for USCG Encrypted AIS in the EAIS IDD v1.0 (2014) Blue Force Tracking
format: AES-128-ECB, the 8-bit XOR checksum, message 8 FID 56/57 and the
FID 55 text message (message 8 / 6), report rates, keys and config.

The known-answer tests use the FIPS-197 AES vector and an XOR checksum
written independently of core.eais.
"""

import json
import random

import pytest

pytest.importorskip("cryptography")

from config.app_config import AisConfig, AisKeyConfig, AisTargetConfig, AppConfig
from core import ais, eais
from core.ais_crypto import (
    TEST_KEY_HEX, ascii_to_hex, bits_to_bytes, bytes_to_bits, clean_hex,
    decrypt_bits, encrypt_bits, hex_to_ascii, key_error, random_key_hex,
)
from core.ais_sim import AisTraffic, STATUS_MOORED, STATUS_UNDERWAY, eais_interval

OTHER_KEY = "2A" * 16


def _u(bits, start, width):
    return int(bits[start:start + width], 2)


def _xor_ref(bits):
    """Independent IDD v1 5.4.4 checksum: bytes, last partial byte right-aligned."""
    out, i = 0, 0
    while i + 8 <= len(bits):
        out ^= int(bits[i:i + 8], 2)
        i += 8
    if i < len(bits):
        out ^= int(bits[i:], 2)                          # right shifted into low bits
    return out


# ---------------------------------------------------------------------------
# Keys and AES
# ---------------------------------------------------------------------------

def test_key_helpers():
    assert key_error(TEST_KEY_HEX) == ""
    assert key_error(" 0123 4567 89ab cdef 0123 4567 89ab cdef ") == ""
    assert "AES-128 only" in key_error("00" * 32)               # old AES-256 key
    assert "32" in key_error("00" * 8)
    assert "hex" in key_error("G" * 32)
    assert key_error("") == "Key is empty."
    assert len(random_key_hex()) == 32 and key_error(random_key_hex()) == ""
    assert clean_hex("ab cd") == "ABCD"
    assert hex_to_ascii(ascii_to_hex("SixteenCharKey!!")) == "SixteenCharKey!!"
    assert key_error(ascii_to_hex("SixteenCharKey!!")) == ""


def test_aes_128_ecb_fips197_vector():
    key = "000102030405060708090A0B0C0D0E0F"
    plain = bytes_to_bits(bytes.fromhex("00112233445566778899aabbccddeeff"))
    cipher = encrypt_bits(plain, key)
    assert bits_to_bytes(cipher).hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"
    assert decrypt_bits(cipher, key) == plain


def test_ecb_has_no_iv_and_needs_whole_blocks():
    block = "01" * 64
    assert encrypt_bits(block, TEST_KEY_HEX) == encrypt_bits(block, TEST_KEY_HEX)
    assert len(encrypt_bits(block * 2, TEST_KEY_HEX)) == 256
    with pytest.raises(ValueError):
        encrypt_bits("1" * 100, TEST_KEY_HEX)


def test_xor8_matches_idd_rule():
    assert eais.xor8("1" * 8 + "101") == _xor_ref("1" * 8 + "101") == 0xFF ^ 0b101
    rng = random.Random(3)
    for n in (141, 176, 432, 67):
        b = "".join(rng.choice("01") for _ in range(n))
        assert eais.xor8(b) == _xor_ref(b)


# ---------------------------------------------------------------------------
# Message layouts
# ---------------------------------------------------------------------------

def test_fid56_position_layout_and_round_trip():
    bits = eais.position_bits(366000056, TEST_KEY_HEX, 37.25, -76.5, 12.3, 271.4,
                              heading=270, nav_status=0, rot=0.0, second=37)
    assert len(bits) == eais.POSITION_BITS == 312        # 56 clear + 256 encrypted
    assert _u(bits, 0, 6) == 8 and _u(bits, 8, 30) == 366000056 and bits[38:40] == "00"
    assert _u(bits, 40, 10) == 366 and _u(bits, 50, 6) == 56
    p = decrypt_bits(bits[56:], TEST_KEY_HEX)
    # fields are message 1 without message ID and repeat indicator
    msg1 = ais.msg1_bits(366000056, 37.25, -76.5, 12.3, 271.4, 270, 0, 0.0, 37)
    assert p[:160] == msg1[8:]
    assert _u(p, 160, 8) == _xor_ref(bits[40:56] + p[:160])
    assert p[168:] == "0" * 88                           # stuffed bits
    d = eais.decode_bits(bits, [OTHER_KEY, TEST_KEY_HEX])
    assert d["fid"] == 56 and d["mmsi"] == d["user_id"] == 366000056
    assert d["lat"] == pytest.approx(37.25, abs=1e-5) and d["lon"] == pytest.approx(-76.5, abs=1e-5)
    assert (d["sog"], d["cog"], d["heading"], d["second"], d["nav_status"]) == \
        (12.3, 271.4, 270, 37, 0)
    assert eais.decode_bits(bits, [OTHER_KEY]) is None


def test_fid57_static_layout_and_round_trip():
    bits = eais.static_bits(366000057, TEST_KEY_HEX, "CGC STATIC TEST", "NCGS",
                            ship_type=55, dims=(30, 20, 5, 5), draught=4.2,
                            destination="NORFOLK", imo=9074729)
    assert len(bits) == eais.STATIC_BITS == 568          # 56 clear + 512 encrypted
    assert _u(bits, 0, 6) == 8 and _u(bits, 50, 6) == 57
    p = decrypt_bits(bits[56:], TEST_KEY_HEX)
    msg5 = ais.msg5_bits(366000057, "CGC STATIC TEST", "NCGS", 55, 30, 20, 5, 5,
                         imo=9074729, draught=4.2, destination="NORFOLK")
    assert p[:416] == msg5[8:]
    assert _u(p, 416, 8) == _xor_ref(bits[40:56] + p[:416]) and p[424:] == "0" * 88
    d = eais.decode_bits(bits, [TEST_KEY_HEX])
    assert (d["name"], d["callsign"], d["ship_type"], d["destination"]) == \
        ("CGC STATIC TEST", "NCGS", 55, "NORFOLK")
    assert d["imo"] == 9074729


def test_static_is_two_standard_sentences():
    bits = eais.static_bits(1, TEST_KEY_HEX, "X")
    lines = ais.encode(bits, "A", 3)
    assert len(lines) == 2 and all(len(l.strip()) <= 82 for l in lines)
    assert eais.decode_sentences(lines, [TEST_KEY_HEX])[0]["fid"] == 57


@pytest.mark.parametrize("n, enc", [(0, 128), (11, 128), (12, 256), (137, 896)])
def test_fid55_text_broadcast(n, enc):
    text = ("ABC 123 " * 20)[:n]
    bits = eais.text_bits(366000055, TEST_KEY_HEX, text)
    assert len(bits) == 56 + enc and _u(bits, 0, 6) == 8 and _u(bits, 50, 6) == 55
    p = decrypt_bits(bits[56:], TEST_KEY_HEX)
    assert _u(p, 0, 30) == 366000055 and p[30] == "0" and _u(p, 31, 11) == 0  # reserved
    assert _u(p, 42, 8) == n
    k = 50 + 6 * n                                       # 66 + 6n bits incl. DAC/FID
    assert _u(p, k, 8) == _xor_ref(bits[40:56] + p[:k])
    d = eais.decode_bits(bits, [TEST_KEY_HEX])
    assert d["text"] == text and d["fid"] == 55 and d["dest_mmsi"] is None


def test_fid55_text_addressed_message6_and_limit():
    bits = eais.text_bits(366000055, TEST_KEY_HEX, "y" * 200, dest_mmsi=366999002)
    assert _u(bits, 0, 6) == 6 and _u(bits, 40, 30) == 366999002
    assert _u(bits, 72, 10) == 366 and _u(bits, 82, 6) == 55
    assert len(bits) == 88 + 896                         # cut to 137 characters
    d = eais.decode_bits(bits, [TEST_KEY_HEX])
    assert d["text"] == "Y" * 137 and d["dest_mmsi"] == 366999002 and d["msg_type"] == 6
    assert eais.clean_text("a" * 200) == "A" * 137


def test_other_messages_are_not_decoded():
    assert eais.decode_bits(ais.msg1_bits(1, 0, 0, 0, 0, 0), [TEST_KEY_HEX]) is None
    assert eais.decode_bits(ais.msg5_bits(1, "X"), [TEST_KEY_HEX]) is None


# ---------------------------------------------------------------------------
# Simulated traffic
# ---------------------------------------------------------------------------

def _traffic(targets, keys=None, **kw):
    cfg = AisConfig(targets=targets, **kw)
    if keys is not None:
        cfg.keys = keys
    return cfg, AisTraffic(cfg, rng=random.Random(7))


def _collect(traffic, seconds=4.0, start=0.0):
    lines = []
    for tenth in range(int(seconds * 10)):
        lines += [l.strip() for l in traffic.due_sentences(start + tenth / 10, 25)]
    return lines


def _type(line):
    f = line.split(",")
    return _u(eais.dearmor(f[5], int(f[6][0])), 0, 6)


def test_encrypted_contact_sends_only_eais():
    secret = AisTargetConfig(mmsi=555000001, name="GHOST RIDER", lat=37.0, lon=-76.3,
                             status=STATUS_UNDERWAY, cog=135, sog=16, encrypted=True,
                             callsign="NCG1", destination="NORFOLK", imo=9074729)
    plain = AisTargetConfig(mmsi=999000001, name="PLAIN", lat=37.1, lon=-76.2,
                            status=STATUS_UNDERWAY, cog=0, sog=10, imo=9123456)
    _cfg, traffic = _traffic([secret, plain])
    lines = _collect(traffic)
    assert all(l.startswith("!AIVDM") and len(l) <= 82 for l in lines)
    decoded = eais.decode_sentences(lines, [TEST_KEY_HEX])
    assert {d["fid"] for d in decoded} == {56, 57}
    assert all(d["mmsi"] == 555000001 and d["msg_type"] == 8 for d in decoded)
    pos = next(d for d in decoded if d["fid"] == 56)
    assert pos["sog"] == pytest.approx(16) and pos["cog"] == pytest.approx(135)
    assert pos["heading"] == 135 and pos["second"] == 25
    st = next(d for d in decoded if d["fid"] == 57)
    assert (st["name"], st["callsign"], st["destination"]) == ("GHOST RIDER", "NCG1", "NORFOLK")
    assert st["imo"] == 9074729
    plain5 = [l for l in lines if l.split(",")[1] == "2" and l.split(",")[2] == "1"
              and _type(l) == 5]
    assert _u(eais.dearmor(plain5[0].split(",")[5]), 40, 30) == 9123456   # plain msg 5
    first_parts = [l for l in lines if l.split(",")[2] == "1"]
    plain_types = {_type(l) for l in first_parts if _type(l) != 8}
    assert plain_types == {1, 5}                          # only the plain contact
    assert all(_u(eais.dearmor(l.split(",")[5]), 8, 30) == 999000001
               for l in first_parts if _type(l) != 8)
    assert traffic.encryption_problem == ""


def test_class_b_encrypted_uses_named_key():
    keys = [AisKeyConfig(), AisKeyConfig(name="Fleet", key_hex=OTHER_KEY)]
    t = AisTargetConfig(mmsi=555000002, name="SHADOW", ais_class="B", lat=36.9, lon=-76.2,
                        status=STATUS_UNDERWAY, sog=8, cog=10, encrypted=True, key_name="Fleet")
    _cfg, traffic = _traffic([t], keys)
    lines = _collect(traffic)
    assert lines and all(_type(l) == 8 for l in lines if l.split(",")[2] == "1")
    assert eais.decode_sentences(lines, [TEST_KEY_HEX]) == []
    assert {d["fid"] for d in eais.decode_sentences(lines, [OTHER_KEY])} == {56, 57}


def test_eais_rates():
    assert eais_interval(16, 0) == 15.0
    assert eais_interval(1, 60) == 15.0                   # not slow for 3 minutes yet
    assert eais_interval(1, 181) == 30.0
    moored = AisTargetConfig(mmsi=555000005, status=STATUS_MOORED, encrypted=True)
    fast = AisTargetConfig(mmsi=555000006, status=STATUS_UNDERWAY, sog=12, encrypted=True)
    _cfg, traffic = _traffic([moored, fast])
    times = {555000005: [], 555000006: []}
    for tenth in range(0, 6000):                          # 10 minutes
        now = tenth / 10
        for l in traffic.due_sentences(now, 0):
            d = eais.decode_sentence(l, [TEST_KEY_HEX])
            if d and d["fid"] == 56:
                times[d["mmsi"]].append(now)
    gaps = lambda ts: [round(b - a, 1) for a, b in zip(ts, ts[1:])]
    assert set(gaps(times[555000006])) == {15.0}
    slow = gaps(times[555000005])
    assert slow[0] == 15.0 and slow[-1] == 30.0           # 15 s, then 30 s after 3 min


def test_static_every_six_minutes():
    t = AisTargetConfig(mmsi=555000007, status=STATUS_UNDERWAY, sog=5, encrypted=True)
    _cfg, traffic = _traffic([t])
    statics = []
    for tenth in range(0, 7300):
        lines = traffic.due_sentences(tenth / 10, 0)
        if any(d["fid"] == 57 for d in eais.decode_sentences(lines, [TEST_KEY_HEX])):
            statics.append(tenth / 10)
    assert len(statics) == 3 and round(statics[1] - statics[0], 1) == 360.0


def test_key_selection_falls_back_to_first_enabled():
    keys = [AisKeyConfig(name="Off", key_hex=OTHER_KEY, enabled=False),
            AisKeyConfig(name="Old256", key_hex="00" * 32),
            AisKeyConfig(name="Test Key")]
    t = AisTargetConfig(mmsi=555000003, encrypted=True, key_name="Off")
    _cfg, traffic = _traffic([t], keys)
    assert traffic.key_for(t).name == "Test Key"
    t.key_name = "Old256"                                 # invalid (AES-256) key skipped
    assert traffic.key_for(t).name == "Test Key"


def test_no_usable_key_sends_nothing_and_says_why():
    t = AisTargetConfig(mmsi=555000004, encrypted=True, status=STATUS_UNDERWAY, sog=5)
    _cfg, traffic = _traffic([t], keys=[AisKeyConfig(enabled=False)])
    assert _collect(traffic) == []
    assert "key" in traffic.encryption_problem


@pytest.mark.parametrize("pct,expect", [(0, 0), (100, 30)])
def test_random_encrypted_share(pct, expect):
    cfg, traffic = _traffic([], random_encrypted_pct=pct)
    traffic.add_random(30, (36.9, -75.0))
    assert sum(t.encrypted for t in cfg.targets) == expect


def test_text_from_contact_broadcast_and_addressed():
    t = AisTargetConfig(mmsi=366000003, name="CG25231", encrypted=True)
    _cfg, traffic = _traffic([t])
    msg = "UNIT CG25231 ON SCENE, COMMENCING SEARCH PATTERN ALPHA. REPORT ALL CONTACTS."
    lines, problem = traffic.text_sentences(366000003, msg)
    assert problem == "" and all(len(l.strip()) <= 82 for l in lines)
    d = eais.decode_sentences(lines, [TEST_KEY_HEX])
    assert len(d) == 1 and d[0]["text"] == msg and d[0]["msg_type"] == 8
    lines, problem = traffic.text_sentences(366000003, "HI", dest_mmsi=366999002)
    d = eais.decode_sentences(lines, [TEST_KEY_HEX])[0]
    assert d["msg_type"] == 6 and d["dest_mmsi"] == 366999002 and d["text"] == "HI"


def test_text_problems():
    plain = AisTargetConfig(mmsi=111, encrypted=False)
    enc = AisTargetConfig(mmsi=222, encrypted=True)
    _cfg, traffic = _traffic([plain, enc])
    assert traffic.text_sentences(111, "HI")[1]                  # not encrypted
    assert traffic.text_sentences(999, "HI")[1]                  # unknown
    assert traffic.text_sentences(222, "   ")[1]                 # empty
    _cfg, nokey = _traffic([enc], keys=[])
    lines, problem = nokey.text_sentences(222, "HI")
    assert lines == [] and "key" in problem


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def test_config_defaults_and_round_trip():
    cfg = AppConfig()
    assert [(k.name, k.key_hex, k.enabled) for k in cfg.ais.keys] == \
        [("Test Key", TEST_KEY_HEX, True)]
    cfg.ais.targets.append(AisTargetConfig(mmsi=1, encrypted=True, key_name="Test Key",
                                           imo=9074729))
    cfg.ais.random_encrypted_pct = 25
    back = AppConfig._from_dict(json.loads(json.dumps(cfg._to_dict())))
    t = back.ais.targets[0]
    assert t.encrypted and t.key_name == "Test Key" and t.imo == 9074729
    assert back.ais.random_encrypted_pct == 25 and back.ais.keys[0].key_hex == TEST_KEY_HEX


def test_old_configs_still_load():
    """Settings from earlier versions (CBC framing, EAIS format, asset type and
    op status) are ignored."""
    old = AppConfig._from_dict({"ais": {
        "encrypted_framing": "single",
        "eais_format": "v5.4",
        "keys": [{"name": "Big", "key_hex": "00" * 32, "cipher": "AES-256-CBC",
                  "enabled": True, "key_id": "02"}],
        "targets": [{"mmsi": 5, "encrypted": True, "asset_type": 58, "op_status": 2}],
    }})
    assert old.ais.keys[0].name == "Big" and key_error(old.ais.keys[0].key_hex)
    t = old.ais.targets[0]
    assert t.mmsi == 5 and t.encrypted and t.imo == 0
    assert not hasattr(t, "asset_type") and not hasattr(old.ais, "eais_format")
    assert not hasattr(old.ais, "encrypted_framing")


# ---------------------------------------------------------------------------
# Known-answer sentences (test key): the encoder must keep producing these
# ---------------------------------------------------------------------------

KNOWN_SENTENCES = {
    "position": ["!AIVDM,1,1,,A,8>pf7hiKf2`gOSb9K;=8<phRbmjGEjoqVfDow67>8SNni<ackWIf,0*13"],
    "static": ["!AIVDM,2,1,1,B,8>pf7hiKfCFUa?va=RtR>JS1742=:P6iDcGDe@d5kd4M9`A4`S<9lC9Suaq4,0*4B",
               "!AIVDM,2,2,1,B,1SpMff;3vAjH=V:GeT@5:9rI3@0AqBomlrH,2*5B"],
    "text": ["!AIVDM,1,1,,A,8>pf7hiKesfPW:`kHe2vmTcIcIevl3t,2*67"],
    "text6": ["!AIVDM,1,1,,B,6>pf7hiGOuM`FsNs`9jb<n;@geI:nJnKOe0w,0*30"],
}


def test_known_answer_sentences():
    built = {
        "position": (eais.position_bits(999000003, TEST_KEY_HEX, 33.1, -91.15, 20.0, 190.0,
                                        heading=190, nav_status=0, rot=0.0, second=30), "A"),
        "static": (eais.static_bits(999000003, TEST_KEY_HEX, "CG25231", "SHARK", 55,
                                    ais.dimensions(10, 3), 1.0, "", imo=9074729), "B"),
        "text": (eais.text_bits(999000003, TEST_KEY_HEX, "TEST 123"), "A"),
        "text6": (eais.text_bits(999000003, TEST_KEY_HEX, "TEST 123", dest_mmsi=366999002), "B"),
    }
    for name, (bits, channel) in built.items():
        assert [l.strip() for l in ais.encode(bits, channel, 1)] == KNOWN_SENTENCES[name], name
    decoded = eais.decode_sentences(sum(KNOWN_SENTENCES.values(), []), [TEST_KEY_HEX])
    assert [d["fid"] for d in decoded] == [56, 57, 55, 55]
