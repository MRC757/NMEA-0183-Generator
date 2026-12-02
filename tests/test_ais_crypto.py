"""
Tests for USCG Encrypted AIS (EAIS IDD v5.4): AES-128-ECB, the RFC 1662
CRC-16, message 26 FID 38/39 layouts, report rates, keys and config.

The known-answer tests use published vectors (FIPS-197 for AES, the
CRC-16/X-25 check value) and a bit-by-bit CRC written independently of
core.ais_crypto.
"""

import json
import random

import pytest

pytest.importorskip("cryptography")

from config.app_config import AisConfig, AisKeyConfig, AisTargetConfig, AppConfig
from core import ais, eais
from core.ais_crypto import (
    TEST_KEY_HEX, ascii_to_hex, bits_to_bytes, bytes_to_bits, clean_hex,
    decrypt_bits, eais_crc, encrypt_bits, fcs16, hex_to_ascii, key_error,
    random_key_hex,
)
from core.ais_sim import (
    AisTraffic, STATUS_MOORED, STATUS_UNDERWAY, eais_interval,
)

OTHER_KEY = "2A" * 16


# ---------------------------------------------------------------------------
# Keys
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


# ---------------------------------------------------------------------------
# Known answers
# ---------------------------------------------------------------------------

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


def _crc_bitwise(data: bytes) -> int:
    """CRC-16/X-25 the slow way: reflected poly 0x1021, seed/xorout 0xFFFF."""
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def test_crc_rfc1662():
    assert fcs16(b"123456789") == 0x906E                  # published check value
    rng = random.Random(3)
    for _ in range(20):
        data = bytes(rng.randrange(256) for _ in range(18))
        assert fcs16(data) == _crc_bitwise(data)
        c = _crc_bitwise(data)
        assert eais_crc(bytes_to_bits(data)) == ((c & 0xFF) << 8) | (c >> 8)   # bytes swapped


# ---------------------------------------------------------------------------
# Message layouts
# ---------------------------------------------------------------------------

def _u(bits, start, width):
    return int(bits[start:start + width], 2)


def test_sitrep_layout_and_round_trip():
    bits = eais.sitrep_bits(366123456, TEST_KEY_HEX, lat=37.25, lon=-76.5, sog=12.3,
                            cog=271.4, minute=42, second=37, op_status=2)
    assert len(bits) == eais.MESSAGE_BITS == 224
    assert _u(bits, 0, 6) == 26 and _u(bits, 6, 2) == 0 and _u(bits, 8, 30) == 366123456
    assert bits[38] == "0" and bits[39] == "1"            # broadcast, structured
    assert _u(bits, 40, 10) == 366 and _u(bits, 50, 6) == 38
    assert int(bits[184:200], 2) == eais_crc(bits[40:184])   # CRC over DAC..ciphertext
    assert bits[200:224] == "0" * 24                      # spare + SOTDMA state

    # Decrypting by hand gives the plaintext fields at the IDD positions
    p = decrypt_bits(bits[56:184], TEST_KEY_HEX)
    assert p == eais.sitrep_payload(37.25, -76.5, 12.3, 271.4, 42, 37, 2)
    assert _u(p, 0, 3) == 0 and _u(p, 3, 6) == 42 and _u(p, 9, 3) == 3   # 37 s -> "30 s"
    assert p[12] == "0" and _u(p, 68, 12) == 0                         # vessel, altitude 0
    assert _u(p, 80, 12) == 2714 and _u(p, 92, 10) == 123 and _u(p, 102, 4) == 2
    assert p[106:] == "0" * 22

    d = eais.decode_bits(bits, [OTHER_KEY, TEST_KEY_HEX])
    assert d["mmsi"] == 366123456 and d["fid"] == 38 and d["crc_ok"]
    assert d["key_hex"] == TEST_KEY_HEX
    assert d["lat"] == pytest.approx(37.25) and d["lon"] == pytest.approx(-76.5)
    assert d["sog"] == pytest.approx(12.3) and d["cog"] == pytest.approx(271.4)
    assert (d["minute"], d["second"], d["op_status"]) == (42, 30, 2)


def test_static_layout_and_round_trip():
    bits = eais.static_bits(366000777, TEST_KEY_HEX, "Cutter Long Name Here", 20)
    assert len(bits) == 224 and _u(bits, 50, 6) == 39
    p = decrypt_bits(bits[56:184], TEST_KEY_HEX)
    assert _u(p, 93, 10) == 20 and p[103] == "1" and p[104:] == "0" * 24
    d = eais.decode_bits(bits, [TEST_KEY_HEX])
    assert d["name"] == "CUTTER LONG NAM"                 # 15 characters
    assert d["asset_type"] == 20 and d["crc_ok"]


def test_not_available_values():
    p = eais.sitrep_payload(37.0, -76.0, None, None)
    assert _u(p, 3, 6) == 60 and _u(p, 9, 3) == 6          # minute / seconds unknown
    assert _u(p, 80, 12) == 3600 and _u(p, 92, 10) == 1002


def test_wrong_key_not_decoded_and_tamper_breaks_crc():
    bits = eais.sitrep_bits(366000001, TEST_KEY_HEX, 37.0, -76.0, 5.0, 90.0, 1, 2)
    assert eais.decode_bits(bits, [OTHER_KEY]) is None
    flipped = bits[:100] + ("1" if bits[100] == "0" else "0") + bits[101:]
    d = eais.decode_bits(flipped, [TEST_KEY_HEX])
    assert d is None or not d["crc_ok"]


def test_one_standard_sentence():
    bits = eais.sitrep_bits(366000001, TEST_KEY_HEX, 37.0, -76.0, 5.0, 90.0, 1, 2)
    lines = ais.encode(bits, "B")
    assert len(lines) == 1 and lines[0].startswith("!AIVDM,1,1,,B,")
    assert len(lines[0]) <= 82 + 2
    f = lines[0].split(",")
    assert len(f[5]) == 38 and f[6].startswith("4")       # 224 bits -> 38 chars, 4 fill bits
    assert eais.decode_sentence(lines[0], [TEST_KEY_HEX])["fid"] == 38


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
        lines += [l.strip() for l in traffic.due_sentences(start + tenth / 10, 25, minute=7)]
    return lines


def _type(line):
    f = line.split(",")
    return _u(eais.dearmor(f[5], int(f[6][0])), 0, 6)


def test_encrypted_contact_sends_only_eais():
    secret = AisTargetConfig(mmsi=555000001, name="GHOST RIDER", lat=37.0, lon=-76.3,
                             status=STATUS_UNDERWAY, cog=135, sog=16, encrypted=True,
                             asset_type=60, op_status=2)
    plain = AisTargetConfig(mmsi=999000001, name="PLAIN", lat=37.1, lon=-76.2,
                            status=STATUS_UNDERWAY, cog=0, sog=10)
    _cfg, traffic = _traffic([secret, plain])
    lines = [l for l in _collect(traffic) if l.split(",")[2] == "1"]   # first parts
    eais_msgs = [eais.decode_sentence(l, [TEST_KEY_HEX]) for l in lines if _type(l) == 26]
    assert {d["fid"] for d in eais_msgs} == {38, 39}
    assert all(d["mmsi"] == 555000001 and d["crc_ok"] for d in eais_msgs)
    sitrep = next(d for d in eais_msgs if d["fid"] == 38)
    assert sitrep["sog"] == pytest.approx(16) and sitrep["cog"] == pytest.approx(135)
    assert (sitrep["minute"], sitrep["second"], sitrep["op_status"]) == (7, 20, 2)
    static = next(d for d in eais_msgs if d["fid"] == 39)
    assert static["name"] == "GHOST RIDER" and static["asset_type"] == 60
    plain_types = {_type(l) for l in lines if _type(l) != 26}
    assert plain_types == {1, 5}                          # only the plain contact
    assert all(_u(eais.dearmor(l.split(",")[5]), 8, 30) == 999000001
               for l in lines if _type(l) != 26)
    assert traffic.encryption_problem == ""


def test_class_b_encrypted_uses_named_key():
    keys = [AisKeyConfig(), AisKeyConfig(name="Fleet", key_hex=OTHER_KEY)]
    t = AisTargetConfig(mmsi=555000002, name="SHADOW", ais_class="B", lat=36.9, lon=-76.2,
                        status=STATUS_UNDERWAY, sog=8, cog=10, encrypted=True, key_name="Fleet")
    _cfg, traffic = _traffic([t], keys)
    lines = _collect(traffic)
    assert lines and all(_type(l) == 26 for l in lines)
    for l in lines:
        assert eais.decode_sentence(l, [TEST_KEY_HEX]) is None
        assert eais.decode_sentence(l, [OTHER_KEY]) is not None


def test_eais_rates():
    assert eais_interval(16, 0) == 15.0
    assert eais_interval(1, 60) == 15.0                   # not slow for 3 minutes yet
    assert eais_interval(1, 181) == 30.0
    moored = AisTargetConfig(mmsi=555000005, status=STATUS_MOORED, encrypted=True)
    fast = AisTargetConfig(mmsi=555000006, status=STATUS_UNDERWAY, sog=12, encrypted=True)
    _cfg, traffic = _traffic([moored, fast])
    times = {38: {555000005: [], 555000006: []}}
    for tenth in range(0, 6000):                          # 10 minutes
        now = tenth / 10
        for l in traffic.due_sentences(now, 0, minute=0):
            d = eais.decode_sentence(l, [TEST_KEY_HEX])
            if d["fid"] == 38:
                times[38][d["mmsi"]].append(now)
    gaps = lambda ts: [round(b - a, 1) for a, b in zip(ts, ts[1:])]
    assert set(gaps(times[38][555000006])) == {15.0}
    slow = gaps(times[38][555000005])
    assert slow[0] == 15.0 and slow[-1] == 30.0           # 15 s, then 30 s after 3 min


def test_static_every_six_minutes():
    t = AisTargetConfig(mmsi=555000007, status=STATUS_UNDERWAY, sog=5, encrypted=True)
    _cfg, traffic = _traffic([t])
    statics = []
    for tenth in range(0, 7300):
        for l in traffic.due_sentences(tenth / 10, 0, minute=0):
            if eais.decode_sentence(l, [TEST_KEY_HEX])["fid"] == 39:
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


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def test_config_defaults_and_round_trip():
    cfg = AppConfig()
    assert [(k.name, k.key_hex, k.enabled) for k in cfg.ais.keys] == \
        [("Test Key", TEST_KEY_HEX, True)]
    cfg.ais.targets.append(AisTargetConfig(mmsi=1, encrypted=True, key_name="Test Key",
                                           asset_type=108, op_status=4))
    cfg.ais.random_encrypted_pct = 25
    back = AppConfig._from_dict(json.loads(json.dumps(cfg._to_dict())))
    t = back.ais.targets[0]
    assert t.encrypted and t.key_name == "Test Key" and (t.asset_type, t.op_status) == (108, 4)
    assert back.ais.random_encrypted_pct == 25 and back.ais.keys[0].key_hex == TEST_KEY_HEX


def test_old_config_with_cbc_settings_still_loads():
    old = AppConfig._from_dict({"ais": {
        "encrypted_framing": "single",
        "keys": [{"name": "Big", "key_hex": "00" * 32, "cipher": "AES-256-CBC",
                  "enabled": True, "key_id": "02"}],
        "targets": [{"mmsi": 5, "encrypted": True}],
    }})
    assert old.ais.keys[0].name == "Big" and key_error(old.ais.keys[0].key_hex)
    t = old.ais.targets[0]
    assert t.encrypted and t.asset_type == 0 and t.op_status == 1
    assert not hasattr(old.ais, "encrypted_framing")


# ---------------------------------------------------------------------------
# EAIS IDD v5 (2016): message 25 FID 11 / 12, message 8 FID 10
# ---------------------------------------------------------------------------

def test_v5_sitrep_fid11_layout_and_round_trip():
    bits = eais.sitrep_v5_bits(366123456, TEST_KEY_HEX, 37.25, -76.5, 12.3, 271.4,
                               minute=42, second=37, op_status=2)
    assert len(bits) == eais.MSG25_BITS == 168                 # 1 slot
    assert _u(bits, 0, 6) == 25 and _u(bits, 8, 30) == 366123456
    assert bits[38:40] == "00"                                 # broadcast, unstructured
    p = decrypt_bits(bits[40:], TEST_KEY_HEX)                  # FID .. CRC all encrypted
    assert _u(p, 0, 6) == 11 and _u(p, 6, 3) == 0
    assert _u(p, 9, 6) == 42 and _u(p, 15, 3) == 3 and p[18] == "0"
    assert _u(p, 86, 12) == 2714 and _u(p, 98, 10) == 123 and _u(p, 108, 4) == 2
    assert _u(p, 112, 16) == eais_crc(p[:112])                 # CRC on plaintext FID..status
    d = eais.decode_bits(bits, [OTHER_KEY, TEST_KEY_HEX])
    assert d["format"] == "v5" and d["fid"] == 11 and d["mmsi"] == 366123456
    assert d["lat"] == pytest.approx(37.25) and d["lon"] == pytest.approx(-76.5)
    assert (d["minute"], d["second"], d["op_status"]) == (42, 30, 2)
    assert eais.decode_bits(bits, [OTHER_KEY]) is None


def test_v5_static_fid12_layout_and_round_trip():
    bits = eais.static_v5_bits(366000777, TEST_KEY_HEX, "CGC EXAMPLE", 20)
    assert len(bits) == 168
    p = decrypt_bits(bits[40:], TEST_KEY_HEX)
    assert _u(p, 0, 6) == 12 and _u(p, 99, 10) == 20 and p[109] == "1"
    assert p[110:112] == "00" and _u(p, 112, 16) == eais_crc(p[:112])
    d = eais.decode_bits(bits, [TEST_KEY_HEX])
    assert d["fid"] == 12 and d["name"] == "CGC EXAMPLE" and d["asset_type"] == 20
    line = ais.encode(bits)[0]
    assert line.startswith("!AIVDM,1,1,,A,") and len(line.split(",")[5]) == 28
    assert line.split(",")[6].startswith("0")


def test_fid10_unencrypted_ack():
    bits = eais.ack_bits(366000001, 366000002, 366, 17, 513, 13, 45, 9)
    assert len(bits) == eais.ACK_BITS == 132
    assert _u(bits, 0, 6) == 8 and _u(bits, 40, 10) == 366 and _u(bits, 50, 6) == 10
    d = eais.decode_bits(bits, [])
    assert (d["mmsi"], d["orig_mmsi"], d["orig_dac"], d["orig_fi"], d["orig_mlid"]) == \
        (366000001, 366000002, 366, 17, 513)
    assert (d["hour"], d["minute"], d["second"]) == (13, 45, 9)
    na = eais.decode_bits(eais.ack_bits(1, 2, 0, 9, 0), [])
    assert (na["hour"], na["minute"], na["second"]) == (24, 60, 60)


def test_traffic_v5_format_sends_fid11_and_fid12():
    t = AisTargetConfig(mmsi=555000011, name="OLD FORMAT", lat=37.0, lon=-76.3,
                        status=STATUS_UNDERWAY, cog=90, sog=10, encrypted=True, asset_type=60)
    _cfg, traffic = _traffic([t], eais_format="v5")
    lines = _collect(traffic)
    decoded = [eais.decode_sentence(l, [TEST_KEY_HEX]) for l in lines]
    assert all(d and d["msg_type"] == 25 for d in decoded)
    assert {d["fid"] for d in decoded} == {11, 12}
    assert next(d for d in decoded if d["fid"] == 12)["name"] == "OLD FORMAT"


def test_eais_format_saved_and_defaults():
    assert AisConfig().eais_format == "v5.4"
    cfg = AppConfig()
    cfg.ais.eais_format = "v5"
    back = AppConfig._from_dict(json.loads(json.dumps(cfg._to_dict())))
    assert back.ais.eais_format == "v5"
    _cfg, traffic = _traffic([], eais_format="bogus")
    assert traffic.eais_format == "v5.4"
