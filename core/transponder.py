"""
core/transponder.py
Emulates a configured USCG EAIS transponder towards a connected ECDIS (the
"presentation interface"), so the ECDIS sees the generator as its AIS:

    $--AIQ,ACA        -> $AIACA  channel assignment (AIS 1 / AIS 2, in use)
    $--AIQ,SSD        -> $AISSD  own-ship static data
    $--AIQ,VSD        -> $AIVSD  voyage static data
    $PUCG,STEDS,Q,... -> $PUCG,STEDS,R,...  EAIS settings (IDD v1.0 Annex 3)
    $PUCG,STEDS,S,... -> settings stored, then $PUCG,STEDS,R,...
    $--SSD / $--VSD   -> own-ship / voyage data stored (no reply)
    !--BBM / !--ABM   -> $AIABK acknowledgement once the last part arrives
                         (broadcast completed / addressed message received),
                         and the message is decoded with the AIS keys for the
                         Monitor

What the ECDIS hands its transponder in BBM/ABM is the binary part of the
AIS message (no header). The user's ECDIS sends its text messages as
message 26, DAC 366, FID 28, laid out like EAIS v5.4 FID 17: AES-128-ECB
(version, linkage ID, ACK, length, text, zero padding, CRC-16 over that
plaintext), then a CRC-16 over DAC .. ciphertext. Both CRCs are X.25 with
the bytes swapped (the EAIS v5 / v5.4 CRC).

The STEDS message selection is always reported as 1 ("use VDL messages 6/8
for encrypted transmissions"): that is the only EAIS format the generator
sends. Pure Python; the engine calls handle() for each received sentence.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from core import ais, eais
from core.ais_crypto import bits_to_bytes, decrypt_bits, key_error
from core.nmea_parser import calculate_checksum

TALKER = "AI"
MESSAGE_SELECTION = 1                     # 6/8, fixed
_RESERVED = set("$*,!\\^~\r\n")


def _sentence(body: str) -> str:
    return f"${body}*{calculate_checksum(body)}\r\n"


def _text(value: str, chars: int) -> str:
    """AIS 6-bit text without NMEA reserved characters, cut to `chars`."""
    s = ais.sixbit_clean(value)[:chars]
    return "".join(" " if c in _RESERVED else c for c in s).rstrip()


def _int(value: str, lo: int, hi: int, default: int) -> int:
    try:
        return max(lo, min(hi, int(float(value))))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Own-ship reports (!AIVDO): what a transponder outputs about its own vessel.
# The ECDIS fills its AIS "Own Ship" page from these.
# ---------------------------------------------------------------------------

VDO_POSITION_S = 1.0          # message 1, once a second (IEC 61993-2)
VDO_STATIC_S = 360.0          # message 5, every 6 minutes and after changes


def _vdo(bits: str, seq_id: int = 0) -> List[str]:
    payload, fill = ais.armor(bits)
    return ais.to_sentences(payload, fill, "A", seq_id, talker="AIVDO")


def vdo_position(cfg, lat: float, lon: float, sog: float, cog: Optional[float],
                 heading: Optional[float], rot: Optional[float], second: int) -> List[str]:
    """Own-ship message 1 as !AIVDO."""
    return _vdo(ais.msg1_bits(int(cfg.mmsi), lat, lon, sog, cog, heading,
                              nav_status=int(cfg.nav_status), rot=rot, second=second))


def vdo_static(cfg, seq_id: int = 0) -> List[str]:
    """Own-ship message 5 (static and voyage data) as !AIVDO."""
    return _vdo(ais.msg5_bits(
        int(cfg.mmsi), cfg.name, cfg.callsign, int(cfg.ship_type),
        int(cfg.to_bow), int(cfg.to_stern), int(cfg.to_port), int(cfg.to_starboard),
        imo=int(cfg.imo), draught=float(cfg.draught_m), destination=cfg.destination,
        eta=(int(cfg.eta_month), int(cfg.eta_day), int(cfg.eta_hour),
             int(cfg.eta_minute))), seq_id)


def static_signature(cfg) -> tuple:
    """Everything message 5 carries: resend it when this changes."""
    return (cfg.mmsi, cfg.imo, cfg.name, cfg.callsign, cfg.ship_type, cfg.to_bow,
            cfg.to_stern, cfg.to_port, cfg.to_starboard, cfg.draught_m,
            cfg.destination, cfg.eta_month, cfg.eta_day, cfg.eta_hour, cfg.eta_minute)


# ---------------------------------------------------------------------------
# Replies
# ---------------------------------------------------------------------------

def aca(cfg) -> str:
    """Channel assignment: no regional area, channels in use, high power."""
    fields = ["0"] + [""] * 8 + ["", str(cfg.channel_a), "0", str(cfg.channel_b), "0",
                                 "0", "0", "M", "1", ""]
    return _sentence(f"{TALKER}ACA," + ",".join(fields))


def ssd(cfg) -> str:
    fields = [_text(cfg.callsign, 7) or "@@@@@@@", _text(cfg.name, 20) or "@@@@@@@@@@@@@@@@@@@@",
              str(max(0, min(511, int(cfg.to_bow)))), str(max(0, min(511, int(cfg.to_stern)))),
              str(max(0, min(63, int(cfg.to_port)))), str(max(0, min(63, int(cfg.to_starboard)))),
              "0", TALKER]
    return _sentence(f"{TALKER}SSD," + ",".join(fields))


def vsd(cfg) -> str:
    hour = max(0, min(24, int(cfg.eta_hour)))
    minute = max(0, min(60, int(cfg.eta_minute)))
    fields = [str(max(0, min(255, int(cfg.ship_type)))),
              f"{max(0.0, min(25.5, float(cfg.draught_m))):.1f}",
              str(max(0, min(8191, int(cfg.persons)))),
              _text(cfg.destination, 20),
              f"{hour:02d}{minute:02d}00.00",
              f"{max(0, min(31, int(cfg.eta_day))):02d}",
              f"{max(0, min(12, int(cfg.eta_month))):02d}",
              str(max(0, min(15, int(cfg.nav_status)))),
              "0"]
    return _sentence(f"{TALKER}VSD," + ",".join(fields))


def steds(cfg) -> str:
    return _sentence(f"PUCG,STEDS,R,{int(cfg.steds_transmit_mode)},{MESSAGE_SELECTION},"
                     f"{int(cfg.steds_nv_persist)},{int(cfg.steds_unit_type)},"
                     f"{int(cfg.steds_asset_type):04d}")


QUERIES = {"ACA": aca, "SSD": ssd, "VSD": vsd}


def abk(dest_mmsi: Optional[int], channel: str, msg_id: int, seq: int, ack_type: int) -> str:
    """Acknowledgement of an ABM/BBM (ack 0 = addressed message received,
    3 = broadcast completed)."""
    mmsi = "" if dest_mmsi is None else str(dest_mmsi)
    return _sentence(f"{TALKER}ABK,{mmsi},{channel},{msg_id},{seq},{ack_type}")


# ---------------------------------------------------------------------------
# Decoding what the ECDIS sends (BBM / ABM binary data)
# ---------------------------------------------------------------------------

def _crc_x25_swapped(bits: str) -> int:
    crc = 0xFFFF
    for b in bits_to_bytes(bits):
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    crc ^= 0xFFFF
    return ((crc & 0xFF) << 8) | (crc >> 8)


def decode_binary(msg_id: int, bits: str, keys) -> Dict[str, object]:
    """
    Binary data from a BBM/ABM -> {'fid': .., 'text': ..} when it decodes, or
    {'fid': .., 'note': ..} when it doesn't. {} if it isn't DAC 366.
    """
    if len(bits) < 16 or int(bits[0:10], 2) != eais.DAC_USCG:
        return {}
    fid = int(bits[10:16], 2)
    keys = [k for k in keys if not key_error(k)]
    if msg_id in (6, 8):                                  # EAIS v1.0 (6/8) format
        head = "0" * 40 if msg_id == 8 else "0" * 72
        head = format(msg_id, "06b") + head[6:]
        d = eais.decode_bits(head + bits, keys)
        if d:
            return {k: v for k, v in d.items() if k not in ("key_hex", "mmsi", "msg_type")}
    enc = bits[16:len(bits) - 16]
    if enc and len(enc) % 128 == 0:                       # message 26 with CRC-16
        crc_ok = int(bits[-16:], 2) == _crc_x25_swapped(bits[:-16])
        for key in keys:
            p = decrypt_bits(enc, key)
            # The plaintext ends with its own CRC-16 (X.25, swapped) over the rest
            if int(p[-16:], 2) != _crc_x25_swapped(p[:-16]):
                continue                                  # wrong key
            n = int(p[14:22], 2)
            if 22 + 6 * n <= len(p) - 16:
                text = "".join(ais.SIXBIT_TEXT[int(p[22 + 6 * i:28 + 6 * i], 2)]
                               for i in range(n))
                return {"fid": fid, "text": text, "ack": p[13] == "1", "crc_ok": crc_ok}
        return {"fid": fid, "crc_ok": crc_ok, "note": "encrypted; no key decodes it"}
    return {"fid": fid, "note": "not decoded"}


# ---------------------------------------------------------------------------
# Handling received sentences
# ---------------------------------------------------------------------------

def _split(line: str):
    """'$ECAIQ,ACA*30' -> ['ECAIQ', 'ACA'], or None if the checksum is wrong."""
    line = line.strip()
    if not line.startswith(("$", "!")):
        return None
    body, _, check = line[1:].partition("*")
    if check and check[:2].upper() != calculate_checksum(body):
        return None
    return body.split(",")


def _set_ssd(cfg, f: List[str]) -> None:
    if len(f) > 1 and f[1]:
        cfg.callsign = _text(f[1].replace("@", ""), 7)
    if len(f) > 2 and f[2]:
        cfg.name = _text(f[2].replace("@", ""), 20)
    for i, attr, hi in ((3, "to_bow", 511), (4, "to_stern", 511), (5, "to_port", 63),
                        (6, "to_starboard", 63)):
        if len(f) > i and f[i]:
            setattr(cfg, attr, _int(f[i], 0, hi, getattr(cfg, attr)))


def _set_vsd(cfg, f: List[str]) -> None:
    if len(f) > 1 and f[1]:
        cfg.ship_type = _int(f[1], 0, 255, cfg.ship_type)
    if len(f) > 2 and f[2]:
        try:
            cfg.draught_m = max(0.0, min(25.5, float(f[2])))
        except ValueError:
            pass
    if len(f) > 3 and f[3]:
        cfg.persons = _int(f[3], 0, 8191, cfg.persons)
    if len(f) > 4 and f[4]:
        cfg.destination = _text(f[4].replace("@", ""), 20)
    if len(f) > 5 and len(f[5]) >= 4 and f[5][:4].isdigit():
        cfg.eta_hour = _int(f[5][:2], 0, 24, cfg.eta_hour)
        cfg.eta_minute = _int(f[5][2:4], 0, 60, cfg.eta_minute)
    if len(f) > 6 and f[6]:
        cfg.eta_day = _int(f[6], 0, 31, cfg.eta_day)
    if len(f) > 7 and f[7]:
        cfg.eta_month = _int(f[7], 0, 12, cfg.eta_month)
    if len(f) > 8 and f[8]:
        cfg.nav_status = _int(f[8], 0, 15, cfg.nav_status)


def _set_steds(cfg, f: List[str]) -> str:
    """Apply $PUCG,STEDS,S fields; returns a note if something wasn't applied."""
    note = ""
    if len(f) > 3 and f[3]:
        cfg.steds_transmit_mode = _int(f[3], 0, 2, cfg.steds_transmit_mode)
    if len(f) > 4 and f[4] and _int(f[4], 0, 1, MESSAGE_SELECTION) != MESSAGE_SELECTION:
        note = ("STEDS message selection 0 (messages 25/26) requested; the generator "
                "only sends 6/8, so it stays 1.")
    if len(f) > 5 and f[5]:
        cfg.steds_nv_persist = _int(f[5], 0, 1, cfg.steds_nv_persist)
    if len(f) > 6 and f[6]:
        cfg.steds_unit_type = _int(f[6], 0, 1, cfg.steds_unit_type)
    if len(f) > 7 and f[7]:
        cfg.steds_asset_type = _int(f[7], 0, 1023, cfg.steds_asset_type)
    return note


_pending: Dict[tuple, List[str]] = {}                 # multi-part BBM / ABM payloads


def _binary_message(addr: str, f: List[str], keys) -> Tuple[List[str], dict]:
    """BBM / ABM part -> ([ABK] when complete, decoded info)."""
    addressed = addr.endswith("ABM")
    need = 9 if addressed else 8
    if len(f) < need or not (f[1].isdigit() and f[2].isdigit()):
        return [], {}
    total, num, seq = int(f[1]), int(f[2]), _int(f[3], 0, 9, 0)
    dest = _int(f[4], 0, 999_999_999, 0) if addressed else None
    channel = f[5 if addressed else 4]
    msg_id = _int(f[6 if addressed else 5], 0, 63, 0)
    data, fill = f[7 if addressed else 6], _int(f[8 if addressed else 7], 0, 5, 0)
    key = (addr, seq)
    parts = _pending.setdefault(key, [])
    if num == 1:
        parts.clear()
    parts.append(data)
    if num < total:
        return [], {}
    _pending.pop(key, None)
    if len(parts) != total:
        return [], {}
    ch = "B" if channel == "2" else "A"
    reply = abk(dest, ch, msg_id, seq, 0 if addressed else 3)
    info = {"message": msg_id, "to": dest if addressed else "broadcast"}
    info.update(decode_binary(msg_id, eais.dearmor("".join(parts), fill), keys))
    return [reply], info


def handle(line: str, cfg, keys=()) -> Tuple[List[str], bool, str, dict]:
    """
    One received sentence -> (replies, settings_changed, note, info).
    replies are complete sentences (with CRLF) to send back to the sender;
    info describes a BBM/ABM the ECDIS asked to transmit ({} otherwise).
    keys are AES-128 key hex strings used to decode it.
    """
    if not getattr(cfg, "enabled", False):
        return [], False, "", {}
    f = _split(line)
    if not f or not f[0]:
        return [], False, "", {}
    addr = f[0].upper()
    if len(addr) == 5 and not addr.startswith(TALKER) and addr[2:] in ("BBM", "ABM"):
        replies, info = _binary_message(addr, f, keys)
        return replies, False, "", info
    if addr == "PUCG" and len(f) > 2 and f[1].upper() == "STEDS":
        kind = f[2].upper()
        if kind == "Q":
            return [steds(cfg)], False, "", {}
        if kind == "S":
            note = _set_steds(cfg, f)
            return [steds(cfg)], True, note, {}
        return [], False, "", {}
    if len(addr) == 5 and addr.endswith("Q") and addr[2:4] == TALKER:   # e.g. ECAIQ
        build = QUERIES.get(f[1].strip().upper()) if len(f) > 1 else None
        return ([build(cfg)] if build else []), False, "", {}
    if len(addr) == 5 and not addr.startswith(TALKER):
        if addr[2:] == "SSD":
            _set_ssd(cfg, f)
            return [], True, "", {}
        if addr[2:] == "VSD":
            _set_vsd(cfg, f)
            return [], True, "", {}
    return [], False, "", {}
