"""
core/ais.py
AIS message encoding (ITU-R M.1371) into !AIVDM sentences (IEC 61162-1).

Supported messages
------------------
    1   Class A position report
    5   Class A static and voyage data (two sentences)
    18  Class B position report (CS)
    24  Class B static data, part A (name) and part B (type, call sign, size)

Encrypted contacts use USCG EAIS message 26 instead (core/eais.py).

Pure Python, no dependencies. Encoding steps:
    fields -> bit string -> 6-bit "armored" ASCII payload -> sentence(s)
"""

from __future__ import annotations

import math
from typing import List, Tuple

from core.nmea_parser import calculate_checksum

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

NAV_UNDER_WAY = 0
NAV_AT_ANCHOR = 1
NAV_MOORED = 5
NAV_NOT_DEFINED = 15

ROT_NOT_AVAILABLE = -128
SOG_NOT_AVAILABLE = 1023
COG_NOT_AVAILABLE = 3600
HEADING_NOT_AVAILABLE = 511
LON_NOT_AVAILABLE = 181.0
LAT_NOT_AVAILABLE = 91.0

EPFD_GPS = 1

# Maximum payload characters per sentence so the sentence fits in 82 chars:
# "!AIVDM,2,1,9,B," (15) + payload + ",2*hh\r\n" (7)
MAX_PAYLOAD_PER_SENTENCE = 60

# AIS 6-bit text alphabet (value 0..63)
SIXBIT_TEXT = "@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_ !\"#$%&'()*+,-./0123456789:;<=>?"

# Class B CS radio status (fixed value when the CS unit flag is set)
CLASS_B_CS_RADIO = 0b11000000000000000110


# ---------------------------------------------------------------------------
# Bit packing
# ---------------------------------------------------------------------------

class BitWriter:
    def __init__(self) -> None:
        self._bits: List[str] = []

    def uint(self, value: int, width: int) -> "BitWriter":
        value = int(value)
        if value < 0 or value >= (1 << width):
            raise ValueError(f"{value} does not fit in {width} unsigned bits")
        self._bits.append(format(value, f"0{width}b"))
        return self

    def sint(self, value: int, width: int) -> "BitWriter":
        value = int(value)
        lo, hi = -(1 << (width - 1)), (1 << (width - 1)) - 1
        if not lo <= value <= hi:
            raise ValueError(f"{value} does not fit in {width} signed bits")
        return self.uint(value & ((1 << width) - 1), width)

    def text(self, s: str, chars: int) -> "BitWriter":
        s = sixbit_clean(s)[:chars].ljust(chars, "@")
        for ch in s:
            self.uint(SIXBIT_TEXT.index(ch), 6)
        return self

    def bits(self) -> str:
        return "".join(self._bits)


def sixbit_clean(s: str) -> str:
    """Upper-case and replace characters AIS text can't carry with spaces."""
    s = (s or "").upper()
    return "".join(ch if ch in SIXBIT_TEXT else " " for ch in s)


def armor(bits: str) -> Tuple[str, int]:
    """Bit string -> (6-bit armored payload, fill bits)."""
    fill = (-len(bits)) % 6
    bits += "0" * fill
    out = []
    for i in range(0, len(bits), 6):
        v = int(bits[i:i + 6], 2)
        out.append(chr(v + 48 if v < 40 else v + 56))
    return "".join(out), fill


def to_sentences(payload: str, fill: int, channel: str = "A",
                 seq_id: int | None = None, talker: str = "AIVDM",
                 max_payload: int | None = MAX_PAYLOAD_PER_SENTENCE) -> List[str]:
    """
    Armored payload -> !AIVDM sentence(s) (with CRLF).

    max_payload: payload characters per sentence (60 keeps each sentence
    within the NMEA 0183 82-character limit). None = one sentence of any
    length, never split.
    """
    if max_payload is None:
        parts = [payload]
    else:
        parts = [payload[i:i + max_payload]
                 for i in range(0, len(payload), max_payload)] or [""]
    total = len(parts)
    seq = "" if total == 1 else str((seq_id or 0) % 10)
    out = []
    for n, part in enumerate(parts, start=1):
        f = fill if n == total else 0
        body = f"{talker},{total},{n},{seq},{channel},{part},{f}"
        out.append(f"!{body}*{calculate_checksum(body)}\r\n")
    return out


# ---------------------------------------------------------------------------
# Field scaling helpers
# ---------------------------------------------------------------------------

def _lon(lon: float) -> int:
    return int(round(lon * 600000))       # 1/10000 minute


def _lat(lat: float) -> int:
    return int(round(lat * 600000))


def _sog(knots: float | None) -> int:
    if knots is None:
        return SOG_NOT_AVAILABLE
    return max(0, min(1022, int(round(knots * 10))))


def _cog(deg: float | None) -> int:
    if deg is None:
        return COG_NOT_AVAILABLE
    return int(round((deg % 360.0) * 10)) % 3600


def _heading(deg: float | None) -> int:
    if deg is None:
        return HEADING_NOT_AVAILABLE
    return int(round(deg % 360.0)) % 360


def encode_rot(rot_deg_per_min: float | None) -> int:
    """ROT in degrees/minute -> AIS ROT indicator (-127..127, -128 = n/a)."""
    if rot_deg_per_min is None:
        return ROT_NOT_AVAILABLE
    v = 4.733 * math.sqrt(abs(rot_deg_per_min))
    v = min(126, int(round(v)))
    return v if rot_deg_per_min >= 0 else -v


def _timestamp(second: int | None) -> int:
    return 60 if second is None else max(0, min(59, int(second)))


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

def msg1_bits(mmsi: int, lat: float, lon: float, sog: float | None,
              cog: float | None, heading: float | None, nav_status: int = NAV_UNDER_WAY,
              rot: float | None = None, second: int | None = None,
              accuracy: bool = False) -> str:
    w = BitWriter()
    w.uint(1, 6).uint(0, 2).uint(mmsi, 30).uint(nav_status, 4)
    w.sint(encode_rot(rot), 8).uint(_sog(sog), 10).uint(int(accuracy), 1)
    w.sint(_lon(lon), 28).sint(_lat(lat), 27)
    w.uint(_cog(cog), 12).uint(_heading(heading), 9).uint(_timestamp(second), 6)
    w.uint(0, 2).uint(0, 3).uint(0, 1).uint(0, 19)     # maneuver, spare, RAIM, radio
    return w.bits()


def msg5_bits(mmsi: int, name: str, callsign: str = "", ship_type: int = 0,
              to_bow: int = 0, to_stern: int = 0, to_port: int = 0, to_starboard: int = 0,
              imo: int = 0, draught: float = 0.0, destination: str = "",
              eta: Tuple[int, int, int, int] = (0, 0, 24, 60)) -> str:
    month, day, hour, minute = eta
    w = BitWriter()
    w.uint(5, 6).uint(0, 2).uint(mmsi, 30).uint(0, 2).uint(imo, 30)
    w.text(callsign, 7).text(name, 20).uint(ship_type, 8)
    w.uint(min(to_bow, 511), 9).uint(min(to_stern, 511), 9)
    w.uint(min(to_port, 63), 6).uint(min(to_starboard, 63), 6)
    w.uint(EPFD_GPS, 4).uint(month, 4).uint(day, 5).uint(hour, 5).uint(minute, 6)
    w.uint(max(0, min(255, int(round(draught * 10)))), 8)
    w.text(destination, 20).uint(0, 1).uint(0, 1)        # DTE ready, spare
    return w.bits()


def msg18_bits(mmsi: int, lat: float, lon: float, sog: float | None,
               cog: float | None, heading: float | None,
               second: int | None = None, accuracy: bool = False) -> str:
    w = BitWriter()
    w.uint(18, 6).uint(0, 2).uint(mmsi, 30).uint(0, 8)
    w.uint(_sog(sog), 10).uint(int(accuracy), 1)
    w.sint(_lon(lon), 28).sint(_lat(lat), 27)
    w.uint(_cog(cog), 12).uint(_heading(heading), 9).uint(_timestamp(second), 6)
    w.uint(0, 2)                                         # regional reserved
    w.uint(1, 1).uint(0, 1).uint(1, 1).uint(1, 1)        # CS unit, display, DSC, band
    w.uint(1, 1).uint(0, 1).uint(0, 1)                   # msg22, assigned, RAIM
    w.uint(CLASS_B_CS_RADIO, 20)
    return w.bits()


def msg24a_bits(mmsi: int, name: str) -> str:
    w = BitWriter()
    w.uint(24, 6).uint(0, 2).uint(mmsi, 30).uint(0, 2).text(name, 20).uint(0, 8)
    return w.bits()


def msg24b_bits(mmsi: int, ship_type: int = 0, callsign: str = "",
                to_bow: int = 0, to_stern: int = 0, to_port: int = 0,
                to_starboard: int = 0, vendor: str = "SIM") -> str:
    w = BitWriter()
    w.uint(24, 6).uint(0, 2).uint(mmsi, 30).uint(1, 2).uint(ship_type, 8)
    w.text(vendor, 3).uint(0, 4).uint(0, 20)             # vendor id, model, serial
    w.text(callsign, 7)
    w.uint(min(to_bow, 511), 9).uint(min(to_stern, 511), 9)
    w.uint(min(to_port, 63), 6).uint(min(to_starboard, 63), 6)
    w.uint(0, 6)
    return w.bits()


def encode(bits: str, channel: str = "A", seq_id: int | None = None) -> List[str]:
    """Bit string -> list of !AIVDM sentences (multi-part when needed)."""
    payload, fill = armor(bits)
    return to_sentences(payload, fill, channel, seq_id)


def dimensions(length_m: float, beam_m: float) -> Tuple[int, int, int, int]:
    """Length/beam -> (to_bow, to_stern, to_port, to_starboard), antenna amidships-aft."""
    length = max(0, int(round(length_m)))
    beam = max(0, int(round(beam_m)))
    to_bow = int(round(length * 0.7))
    to_port = beam // 2
    return to_bow, length - to_bow, to_port, beam - to_port
