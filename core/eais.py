"""
core/eais.py
USCG Encrypted AIS (EAIS / STEDS) messages, DAC 366.

Two published formats are supported (choose the one the receiver implements):

EAIS IDD v5.4 (8 May 2017) - AIS message 26, 224 bits (2 slots)
    FID 38  Situation Report (SITREP)    FID 39  Static Data Report

    type 26 | repeat | MMSI | dest. indicator 0 | binary flag 1   (40, clear)
    DAC 366 | FID                                                (16, clear)
    payload (version .. zero padding), AES-128-ECB               (128)
    CRC-16 over DAC .. ciphertext, computed after encryption     (16)
    spare (4) | comm-state selector (1) | comm state (19)

    The IDD lists the destination indicator as "set to 1 (addressed)" but
    gives the destination ID 0 bits; the 224-bit total only works without
    one, so a broadcast (0) is sent.

EAIS IDD v5 (25 July 2016) - AIS message 25, 168 bits (1 slot)
    FID 11  Situation Report (SITREP)    FID 12  Static Data Report

    type 25 | repeat | MMSI | dest. indicator 0 | binary flag 0   (40, clear)
    FID .. data .. CRC-16, all AES-128-ECB                       (128)
    The CRC covers FID .. the field before the CRC (112 bits) and is
    computed on the plaintext, before encryption.

    (v5's usage note "the FID 11 static data report ... matched to the
    FID 10 message" has the numbers wrong: static data is FID 12 and the
    SITREP FID 11. FID 10 is the unencrypted message acknowledgement.)

    FID 10  Unencrypted Message Acknowledgement - AIS message 8, 132 bits,
            sent in reply to an addressed STEDS message.
"""

from __future__ import annotations

from typing import Iterable, List, Optional

from core import ais
from core.ais_crypto import crc_ok, decrypt_bits, eais_crc, encrypt_bits, key_error
from core.eais_assets import ASSET_NOT_SPECIFIED, OP_STATUS_DEFAULT

DAC_USCG = 366

FORMAT_V54 = "v5.4"               # message 26, FID 38/39 (2017)
FORMAT_V5 = "v5"                  # message 25, FID 11/12 (2016)
FORMATS = (FORMAT_V54, FORMAT_V5)

FID_SITREP = 38                   # v5.4
FID_STATIC = 39
FID_SITREP_V5 = 11                # v5 (2016)
FID_STATIC_V5 = 12
FID_ACK_PLAIN = 10                # v5 unencrypted message acknowledgement (message 8)

MSG_TYPE = 26
MESSAGE_BITS = 224                # message 26 (v5.4)
MSG25_BITS = 168                  # message 25 (v5)
ACK_BITS = 132                    # message 8, FID 10
PAYLOAD_BITS = 128
VERSION = 0                       # 0 = test message = default (the IDD says set to zero)
DEST_INDICATOR = 0                # broadcast (see module notes)

CRC_BITS = 16
SITREP_FIELD_BITS = 106           # version .. operational status
STATIC_FIELD_BITS = 104           # version .. DTE
SITREP_PAD_BITS = 22              # v5.4 encryption bit padding
STATIC_PAD_BITS = 24
STATIC_SPARE_V5 = 2
ASSET_NAME_CHARS = 15

SOG_NOT_AVAILABLE = 1002
ALTITUDE_VESSEL = 0
MINUTE_NOT_AVAILABLE = 60
SECONDS_UNKNOWN = 6
HOUR_NOT_AVAILABLE = 24
SECOND_NOT_AVAILABLE = 60


# ---------------------------------------------------------------------------
# Shared field groups
# ---------------------------------------------------------------------------

def _sog(knots: Optional[float]) -> int:
    if knots is None:
        return SOG_NOT_AVAILABLE
    return max(0, min(1001, int(round(knots * 10))))


def _clamp(v: Optional[int], hi: int, na: int) -> int:
    return na if v is None else max(0, min(hi, int(v)))


def sitrep_fields(lat: float, lon: float, sog: Optional[float], cog: Optional[float],
                  minute: Optional[int] = None, second: Optional[int] = None,
                  op_status: int = OP_STATUS_DEFAULT) -> str:
    """SITREP fields, version .. operational status (106 bits, same in v5 and v5.4)."""
    w = ais.BitWriter()
    w.uint(VERSION, 3)
    w.uint(_clamp(minute, 59, MINUTE_NOT_AVAILABLE), 6)
    w.uint(SECONDS_UNKNOWN if second is None else max(0, min(59, int(second))) // 10, 3)
    w.uint(0, 1)                                          # craft flag: vessel
    w.sint(ais._lon(lon), 28).sint(ais._lat(lat), 27)
    w.uint(ALTITUDE_VESSEL, 12)
    w.uint(ais._cog(cog), 12).uint(_sog(sog), 10)
    w.uint(max(0, min(15, int(op_status))), 4)
    return w.bits()


def static_fields(name: str, asset_type: int = ASSET_NOT_SPECIFIED) -> str:
    """Static data fields, version .. DTE (104 bits, same in v5 and v5.4)."""
    w = ais.BitWriter()
    w.uint(VERSION, 3)
    w.text(name, ASSET_NAME_CHARS)
    w.uint(max(0, min(1023, int(asset_type))), 10)
    w.uint(1, 1)                                          # DTE: not available (default)
    return w.bits()


# ---------------------------------------------------------------------------
# v5.4: message 26, FID 38 / 39
# ---------------------------------------------------------------------------

def sitrep_payload(lat, lon, sog, cog, minute=None, second=None,
                   op_status: int = OP_STATUS_DEFAULT) -> str:
    """FID 38 encrypted-part plaintext (128 bits)."""
    return sitrep_fields(lat, lon, sog, cog, minute, second, op_status) + "0" * SITREP_PAD_BITS


def static_payload(name: str, asset_type: int = ASSET_NOT_SPECIFIED) -> str:
    """FID 39 encrypted-part plaintext (128 bits)."""
    return static_fields(name, asset_type) + "0" * STATIC_PAD_BITS


def message_bits(mmsi: int, fid: int, payload: str, key_hex: str) -> str:
    """Build the 224-bit message 26: encrypt the payload, then add the CRC."""
    if len(payload) != PAYLOAD_BITS:
        raise ValueError(f"EAIS payload must be {PAYLOAD_BITS} bits, got {len(payload)}")
    head = ais.BitWriter().uint(MSG_TYPE, 6).uint(0, 2).uint(mmsi, 30)
    head.uint(DEST_INDICATOR, 1).uint(1, 1)               # binary data flag: structured
    clear = ais.BitWriter().uint(DAC_USCG, 10).uint(fid, 6).bits()
    protected = clear + encrypt_bits(payload, key_hex)
    tail = ais.BitWriter().uint(eais_crc(protected), CRC_BITS)
    tail.uint(0, 4)                                       # spare (byte boundary)
    tail.uint(0, 1).uint(0, 19)                           # SOTDMA selector + state
    bits = head.bits() + protected + tail.bits()
    assert len(bits) == MESSAGE_BITS
    return bits


def sitrep_bits(mmsi: int, key_hex: str, lat: float, lon: float, sog: Optional[float],
                cog: Optional[float], minute: Optional[int] = None,
                second: Optional[int] = None, op_status: int = OP_STATUS_DEFAULT) -> str:
    return message_bits(mmsi, FID_SITREP,
                        sitrep_payload(lat, lon, sog, cog, minute, second, op_status), key_hex)


def static_bits(mmsi: int, key_hex: str, name: str,
                asset_type: int = ASSET_NOT_SPECIFIED) -> str:
    return message_bits(mmsi, FID_STATIC, static_payload(name, asset_type), key_hex)


# ---------------------------------------------------------------------------
# v5 (2016): message 25, FID 11 / 12
# ---------------------------------------------------------------------------

def _with_crc(fid: int, fields: str) -> str:
    """FID + fields (112 bits) + CRC over them: the 128-bit block to encrypt."""
    body = ais.BitWriter().uint(fid, 6).bits() + fields
    assert len(body) == PAYLOAD_BITS - CRC_BITS
    return body + format(eais_crc(body), "016b")


def sitrep_v5_plain(lat, lon, sog, cog, minute=None, second=None,
                    op_status: int = OP_STATUS_DEFAULT) -> str:
    """FID 11 plaintext block: FID .. operational status, CRC (128 bits)."""
    return _with_crc(FID_SITREP_V5, sitrep_fields(lat, lon, sog, cog, minute, second, op_status))


def static_v5_plain(name: str, asset_type: int = ASSET_NOT_SPECIFIED) -> str:
    """FID 12 plaintext block: FID .. DTE, 2 spare, CRC (128 bits)."""
    return _with_crc(FID_STATIC_V5, static_fields(name, asset_type) + "0" * STATIC_SPARE_V5)


def msg25_bits(mmsi: int, plain: str, key_hex: str) -> str:
    """Build the 168-bit message 25 (broadcast, unstructured) around an encrypted block."""
    head = ais.BitWriter().uint(25, 6).uint(0, 2).uint(mmsi, 30)
    head.uint(0, 1).uint(0, 1)                            # broadcast, unstructured
    bits = head.bits() + encrypt_bits(plain, key_hex)
    assert len(bits) == MSG25_BITS
    return bits


def sitrep_v5_bits(mmsi: int, key_hex: str, lat: float, lon: float, sog: Optional[float],
                   cog: Optional[float], minute: Optional[int] = None,
                   second: Optional[int] = None, op_status: int = OP_STATUS_DEFAULT) -> str:
    return msg25_bits(mmsi, sitrep_v5_plain(lat, lon, sog, cog, minute, second, op_status),
                      key_hex)


def static_v5_bits(mmsi: int, key_hex: str, name: str,
                   asset_type: int = ASSET_NOT_SPECIFIED) -> str:
    return msg25_bits(mmsi, static_v5_plain(name, asset_type), key_hex)


def ack_bits(mmsi: int, orig_mmsi: int, orig_dac: int, orig_fi: int, orig_mlid: int,
             hour: Optional[int] = None, minute: Optional[int] = None,
             second: Optional[int] = None) -> str:
    """FID 10 Unencrypted Message Acknowledgement (message 8, 132 bits, v5)."""
    w = ais.BitWriter()
    w.uint(8, 6).uint(0, 2).uint(mmsi, 30).uint(0, 2)     # header, spare
    w.uint(DAC_USCG, 10).uint(FID_ACK_PLAIN, 6)
    w.uint(VERSION, 3).uint(orig_mmsi, 30).uint(orig_dac, 10).uint(orig_fi, 6)
    w.uint(orig_mlid, 10)
    w.uint(_clamp(hour, 23, HOUR_NOT_AVAILABLE), 5)
    w.uint(_clamp(minute, 59, MINUTE_NOT_AVAILABLE), 6)
    w.uint(_clamp(second, 59, SECOND_NOT_AVAILABLE), 6)
    bits = w.bits()
    assert len(bits) == ACK_BITS
    return bits


# ---------------------------------------------------------------------------
# Choosing a format
# ---------------------------------------------------------------------------

def position_bits(fmt: str, mmsi: int, key_hex: str, lat, lon, sog, cog,
                  minute=None, second=None, op_status: int = OP_STATUS_DEFAULT) -> str:
    build = sitrep_v5_bits if fmt == FORMAT_V5 else sitrep_bits
    return build(mmsi, key_hex, lat, lon, sog, cog, minute, second, op_status)


def static_data_bits(fmt: str, mmsi: int, key_hex: str, name: str,
                     asset_type: int = ASSET_NOT_SPECIFIED) -> str:
    build = static_v5_bits if fmt == FORMAT_V5 else static_bits
    return build(mmsi, key_hex, name, asset_type)


# ---------------------------------------------------------------------------
# Decoding (used by tests and handy for checking captures)
# ---------------------------------------------------------------------------

def dearmor(payload: str, fill: int = 0) -> str:
    out = []
    for ch in payload:
        v = ord(ch) - 48
        if v > 40:
            v -= 8
        out.append(format(v, "06b"))
    bits = "".join(out)
    return bits[:len(bits) - fill] if fill else bits


def _sint(bits: str) -> int:
    v = int(bits, 2)
    return v - (1 << len(bits)) if bits[0] == "1" else v


def _text(bits: str) -> str:
    return "".join(ais.SIXBIT_TEXT[int(bits[i:i + 6], 2)]
                   for i in range(0, len(bits), 6)).rstrip("@").rstrip()


def _sitrep_dict(p: str) -> dict:
    """Fields from SITREP bits that start at the version field."""
    sec = int(p[9:12], 2)
    sog = int(p[92:102], 2)
    return {
        "version": int(p[0:3], 2),
        "minute": int(p[3:9], 2),
        "second": None if sec >= SECONDS_UNKNOWN else sec * 10,
        "craft": int(p[12], 2),
        "lon": _sint(p[13:41]) / 600000.0,
        "lat": _sint(p[41:68]) / 600000.0,
        "altitude": int(p[68:80], 2),
        "cog": int(p[80:92], 2) / 10.0,
        "sog": None if sog >= SOG_NOT_AVAILABLE else sog / 10.0,
        "op_status": int(p[102:106], 2),
    }


def _static_dict(p: str) -> dict:
    return {
        "version": int(p[0:3], 2),
        "name": _text(p[3:93]),
        "asset_type": int(p[93:103], 2),
        "dte": int(p[103], 2),
    }


def _decode_v54(bits: str, keys: List[str]) -> Optional[dict]:
    if len(bits) < MESSAGE_BITS or bits[39] != "1":
        return None
    dac, fid = int(bits[40:50], 2), int(bits[50:56], 2)
    if dac != DAC_USCG or fid not in (FID_SITREP, FID_STATIC):
        return None
    protected = bits[40:56 + PAYLOAD_BITS]
    crc = int(bits[184:200], 2)
    pad = SITREP_PAD_BITS if fid == FID_SITREP else STATIC_PAD_BITS
    for key in keys:
        if key_error(key):
            continue
        p = decrypt_bits(bits[56:184], key)
        if p[-pad:] != "0" * pad:
            continue                                      # wrong key
        fields = _sitrep_dict(p) if fid == FID_SITREP else _static_dict(p)
        fields.update(format=FORMAT_V54, msg_type=26, fid=fid, key_hex=key,
                      crc_ok=crc_ok(protected, crc), dest_indicator=int(bits[38], 2))
        return fields
    return None


def _decode_v5(bits: str, keys: List[str]) -> Optional[dict]:
    if len(bits) < MSG25_BITS or bits[38:40] != "00":
        return None
    for key in keys:
        if key_error(key):
            continue
        p = decrypt_bits(bits[40:168], key)
        fid = int(p[0:6], 2)
        if fid not in (FID_SITREP_V5, FID_STATIC_V5) or not crc_ok(p[:112], int(p[112:], 2)):
            continue                                      # wrong key (CRC is the check)
        fields = _sitrep_dict(p[6:]) if fid == FID_SITREP_V5 else _static_dict(p[6:])
        fields.update(format=FORMAT_V5, msg_type=25, fid=fid, key_hex=key, crc_ok=True)
        return fields
    return None


def _decode_ack(bits: str) -> Optional[dict]:
    if len(bits) < ACK_BITS or int(bits[40:50], 2) != DAC_USCG \
            or int(bits[50:56], 2) != FID_ACK_PLAIN:
        return None
    u = lambda a, n: int(bits[a:a + n], 2)
    return {"format": FORMAT_V5, "msg_type": 8, "fid": FID_ACK_PLAIN,
            "version": u(56, 3), "orig_mmsi": u(59, 30), "orig_dac": u(89, 10),
            "orig_fi": u(99, 6), "orig_mlid": u(105, 10), "hour": u(115, 5),
            "minute": u(120, 6), "second": u(126, 6)}


def decode_bits(bits: str, keys: Iterable[str]) -> Optional[dict]:
    """
    EAIS message bits -> dict of fields (with 'mmsi', 'fid', 'format' and,
    for encrypted ones, 'key_hex' and 'crc_ok'), or None if it isn't an EAIS
    message this module knows or no key fits.
    """
    if len(bits) < 40:
        return None
    msg_type = int(bits[0:6], 2)
    keys = list(keys)
    if msg_type == 26:
        out = _decode_v54(bits, keys)
    elif msg_type == 25:
        out = _decode_v5(bits, keys)
    elif msg_type == 8:
        out = _decode_ack(bits)
    else:
        out = None
    if out is not None:
        out["mmsi"] = int(bits[8:38], 2)
    return out


def decode_sentence(line: str, keys: Iterable[str]) -> Optional[dict]:
    """One single-part !AIVDM sentence -> decode_bits() result."""
    body = line.strip().lstrip("!").split("*")[0].split(",")
    if len(body) < 7 or body[1] != "1":
        return None
    return decode_bits(dearmor(body[5], int(body[6] or 0)), list(keys))
