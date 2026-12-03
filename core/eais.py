"""
core/eais.py
USCG Encrypted AIS (EAIS), DAC 366, in the EAIS IDD v1.0 (4 June 2014)
"Blue Force Tracking" format: AIS messages 6/8 (an ECDIS whose $PUCG,STEDS
message selection is 1, "use VDL messages 6/8 for encrypted transmissions").

    FID 56  Position Report     (message 8, 312 bits)
    FID 57  Static Data Report  (message 8, 568 bits, two !AIVDM sentences)
    FID 55  Text Message        (message 8 broadcast, message 6 addressed)

Message 8:
    type 8 | repeat | MMSI | spare 2                              (40, clear)
    DAC 366 | FID                                                (16, clear)
    fields | XOR checksum 8 | stuffed bits, AES-128-ECB          (128 x k)
Message 6 (addressed) has a 72-bit header: type 6 | repeat | MMSI |
sequence 2 | destination MMSI | retransmit 1 | spare 1.

FID 56 fields are message 1 without message ID and repeat indicator (160
bits, comm state included); FID 57 fields are message 5 without them (416
bits). FID 55 fields: source MMSI 30 | ACK flag 1 | segment number 11 (both
"reserved for future use", sent as 0) | text length 8 | text 6 x n (up to 137
characters). The 8-bit XOR checksum covers DAC .. last field; a final
partial byte is right-aligned before XOR-ing (IDD v1 5.4.4). The IDD gives
no cipher mode and no IV field: ECB.

Source: EAIS IDD v1.0, 04 June 2014, Annex 1 (3.4, 3.6, 5.4.4).
"""

from __future__ import annotations

from typing import Iterable, List, Optional

from core import ais
from core.ais_crypto import decrypt_bits, encrypt_bits, key_error

DAC_USCG = 366
FID_TEXT = 55
FID_POSITION = 56
FID_STATIC = 57

BLOCK_BITS = 128
POSITION_FIELD_BITS = 160         # message 1 without type and repeat
STATIC_FIELD_BITS = 416           # message 5 without type and repeat
POSITION_BITS = 312               # message 8 total
STATIC_BITS = 568
TEXT_MAX = 137


# ---------------------------------------------------------------------------
# Building messages
# ---------------------------------------------------------------------------

def clean_text(text: str) -> str:
    """Upper-case, AIS 6-bit characters only, cut to 137 characters."""
    return ais.sixbit_clean(text)[:TEXT_MAX]


def xor8(bits: str) -> int:
    """IDD v1 8-bit XOR checksum: whole bytes, then a right-aligned remainder."""
    out = 0
    for i in range(0, len(bits), 8):
        out ^= int(bits[i:i + 8], 2)
    return out


def _binary(fid: int, fields: str, key_hex: str) -> str:
    """DAC | FID (clear) + AES(fields | XOR checksum | stuffed bits)."""
    clear = ais.BitWriter().uint(DAC_USCG, 10).uint(fid, 6).bits()
    body = fields + format(xor8(clear + fields), "08b")
    body += "0" * ((-len(body)) % BLOCK_BITS)
    return clear + encrypt_bits(body, key_hex)


def msg8_bits(mmsi: int, fid: int, fields: str, key_hex: str) -> str:
    head = ais.BitWriter().uint(8, 6).uint(0, 2).uint(mmsi, 30).uint(0, 2).bits()
    return head + _binary(fid, fields, key_hex)


def position_bits(mmsi: int, key_hex: str, lat: float, lon: float, sog: Optional[float],
                  cog: Optional[float], heading: Optional[float] = None,
                  nav_status: int = ais.NAV_UNDER_WAY, rot: Optional[float] = None,
                  second: Optional[int] = None) -> str:
    """FID 56 position report (message 8, 312 bits)."""
    fields = ais.msg1_bits(mmsi, lat, lon, sog, cog, heading, nav_status, rot, second)[8:]
    return msg8_bits(mmsi, FID_POSITION, fields, key_hex)


def static_bits(mmsi: int, key_hex: str, name: str, callsign: str = "",
                ship_type: int = 0, dims=(0, 0, 0, 0), draught: float = 0.0,
                destination: str = "", imo: int = 0) -> str:
    """FID 57 static data report (message 8, 568 bits)."""
    fields = ais.msg5_bits(mmsi, name, callsign, ship_type, *dims, imo=imo,
                           draught=draught, destination=destination)[8:]
    return msg8_bits(mmsi, FID_STATIC, fields, key_hex)


def text_bits(mmsi: int, key_hex: str, text: str, dest_mmsi: Optional[int] = None) -> str:
    """
    FID 55 text: message 8 (broadcast) or message 6 (addressed to dest_mmsi).
    The text is cleaned and cut to 137 characters.
    """
    text = clean_text(text)
    w = ais.BitWriter().uint(mmsi, 30).uint(0, 1).uint(0, 11).uint(len(text), 8)
    fields = w.text(text, len(text)).bits()
    if dest_mmsi is None:
        return msg8_bits(mmsi, FID_TEXT, fields, key_hex)
    head = ais.BitWriter().uint(6, 6).uint(0, 2).uint(mmsi, 30).uint(0, 2)
    head.uint(dest_mmsi, 30).uint(0, 1).uint(0, 1)        # seq, dest, retransmit, spare
    return head.bits() + _binary(FID_TEXT, fields, key_hex)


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


def _decrypt(bits: str, off: int, keys: List[str]):
    """(fid, plaintext fields, key) for the binary part at `off`, or None."""
    clear, enc = bits[off:off + 16], bits[off + 16:]
    if len(clear) < 16 or not enc or len(enc) % BLOCK_BITS:
        return None
    fid = int(clear[10:], 2)
    n_fields = {FID_POSITION: POSITION_FIELD_BITS, FID_STATIC: STATIC_FIELD_BITS}.get(fid)
    for key in keys:
        if key_error(key):
            continue
        p = decrypt_bits(enc, key)
        n = n_fields
        if fid == FID_TEXT:
            chars = int(p[42:50], 2)
            if chars > TEXT_MAX:
                continue                                  # wrong key
            n = 50 + 6 * chars
        if n is None:
            return None
        if n + 8 > len(p):
            continue                                      # wrong key (bad length)
        if int(p[n:n + 8], 2) == xor8(clear + p[:n]) and not p[n + 8:].strip("0"):
            return fid, p[:n], key
    return None


def decode_bits(bits: str, keys: Iterable[str]) -> Optional[dict]:
    """
    EAIS message bits -> dict of fields (with 'mmsi', 'msg_type', 'fid' and
    'key_hex'), or None if it isn't an EAIS v1.0 message or no key fits.
    """
    if len(bits) < 56:
        return None
    msg_type = int(bits[0:6], 2)
    if msg_type not in (6, 8):
        return None
    off = 40 if msg_type == 8 else 72
    if len(bits) < off + 16 or int(bits[off:off + 10], 2) != DAC_USCG:
        return None
    if int(bits[off + 10:off + 16], 2) not in (FID_POSITION, FID_STATIC, FID_TEXT):
        return None
    got = _decrypt(bits, off, list(keys))
    if got is None:
        return None
    fid, p, key = got
    out = {"msg_type": msg_type, "fid": fid, "key_hex": key, "mmsi": int(bits[8:38], 2),
           "user_id": int(p[0:30], 2), "checksum_ok": True}
    if fid == FID_POSITION:
        sog = int(p[42:52], 2)
        out.update(nav_status=int(p[30:34], 2), sog=None if sog == 1023 else sog / 10.0,
                   lon=_sint(p[53:81]) / 600000.0, lat=_sint(p[81:108]) / 600000.0,
                   cog=int(p[108:120], 2) / 10.0, heading=int(p[120:129], 2),
                   second=int(p[129:135], 2))
    elif fid == FID_STATIC:
        out.update(imo=int(p[32:62], 2), callsign=_text(p[62:104]), name=_text(p[104:224]),
                   ship_type=int(p[224:232], 2), destination=_text(p[294:414]))
    else:
        n = int(p[42:50], 2)
        out.update(text="".join(ais.SIXBIT_TEXT[int(p[50 + 6 * i:56 + 6 * i], 2)]
                                for i in range(n)),
                   dest_mmsi=int(bits[40:70], 2) if msg_type == 6 else None)
    return out


def decode_sentence(line: str, keys: Iterable[str]) -> Optional[dict]:
    """One single-part !AIVDM sentence -> decode_bits() result."""
    body = line.strip().lstrip("!").split("*")[0].split(",")
    if len(body) < 7 or body[1] != "1":
        return None
    return decode_bits(dearmor(body[5], int(body[6] or 0)), list(keys))


def decode_sentences(lines: Iterable[str], keys: Iterable[str]) -> List[dict]:
    """
    !AIVDM sentences (single or multi-part, in order) -> decode_bits() results
    for every complete message that decodes. Parts are joined by sequence ID.
    """
    keys = list(keys)
    out, pending = [], {}
    for line in lines:
        body = line.strip().lstrip("!").split("*")[0].split(",")
        if len(body) < 7 or not body[1].isdigit() or not body[2].isdigit():
            continue
        total, num, seq = int(body[1]), int(body[2]), body[3]
        parts = pending.setdefault(seq, []) if total > 1 else []
        if num == 1:
            parts.clear()
        parts.append(body[5])
        if num == total:
            pending.pop(seq, None)
            if len(parts) == total:
                d = decode_bits(dearmor("".join(parts), int(body[6] or 0)), keys)
                if d is not None:
                    out.append(d)
    return out
