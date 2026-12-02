"""
core/gnss_sim.py
Simulated GPS satellites so GGA, GSA and GSV agree with each other.

The number of satellites used and the HDOP come from the GGA sentence (or
GNS when there is no GGA). GSA lists exactly those satellites as used, with
that HDOP and consistent PDOP/VDOP; GSV lists them plus a few low satellites
that are in view but not used, split into as many GSV sentences as needed
(4 satellites each). Elevations and azimuths drift slowly with the PC clock.

Pure Python and deterministic for a given count and time.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional, Sequence, Tuple

GPS_PRNS = range(1, 33)
MAX_USED_IN_GSA = 12            # GSA has 12 PRN slots
EXTRA_IN_VIEW = 3               # low satellites in view but not used
MAX_IN_VIEW = 16                # 4 GSV messages
AZIMUTH_DRIFT_DEG_PER_MIN = 0.25
SEED = 0x5A7                    # same sky every run

GSA_FIELDS = frozenset(
    ["mode1", "mode2"] + [f"sv{i:02d}" for i in range(1, 13)] + ["pdop", "hdop", "vdop"])
GSV_FIELDS = frozenset(
    ["num_msgs", "msg_num", "num_svs"]
    + [f"sv{n}_{k}" for n in range(1, 5) for k in ("prn", "elev", "az", "snr")])

# Fields locked in the Fields tab when "Simulated satellites" is on
SAT_FIELDS: Dict[str, frozenset] = {"GSA": GSA_FIELDS, "GSV": GSV_FIELDS}


@dataclass(frozen=True)
class Satellite:
    prn: int
    elevation: int          # degrees above the horizon
    azimuth: int            # degrees true
    snr: Optional[int]      # dB-Hz (None = not tracked)
    used: bool


def parse_gga_params(fields: Dict[str, str]) -> Tuple[int, float]:
    """(satellites used, HDOP) from GGA/GNS fields, with safe defaults."""
    try:
        used = int(float(fields.get("num_satellites", "") or 8))
    except ValueError:
        used = 8
    try:
        hdop = float(fields.get("hdop", "") or 1.0)
    except ValueError:
        hdop = 1.0
    return max(0, min(used, 24)), max(0.5, min(hdop, 99.9))


def constellation(used: int, now: Optional[datetime] = None) -> List[Satellite]:
    """Satellites in view: `used` of them used in the fix, plus a few low ones."""
    now = now or datetime.now(timezone.utc)
    minutes = (now.hour * 60 + now.minute + now.second / 60.0)
    rng = random.Random(SEED)
    prns = rng.sample(list(GPS_PRNS), len(GPS_PRNS))   # fixed order per SEED
    used = max(0, min(used, MAX_IN_VIEW))
    n_view = min(used + EXTRA_IN_VIEW, MAX_IN_VIEW)
    sats = []
    for i in range(n_view):
        is_used = i < used
        base_az = rng.uniform(0, 360)
        elev = rng.uniform(18, 82) if is_used else rng.uniform(3, 12)
        drift = AZIMUTH_DRIFT_DEG_PER_MIN * minutes * (1 if i % 2 else -1)
        elev_now = elev + 3.0 * math.sin(math.radians(minutes * 0.5 + i * 37))
        az = (base_az + drift) % 360
        if is_used:
            snr = int(round(30 + 18 * min(elev_now, 85) / 85 + rng.uniform(-2, 2)))
        else:
            snr = int(round(rng.uniform(14, 24))) if i % 3 else None
        sats.append(Satellite(prn=prns[i], elevation=int(round(max(1, min(elev_now, 89)))),
                              azimuth=int(round(az)) % 360, snr=snr, used=is_used))
    sats.sort(key=lambda s: s.prn)
    return sats


def dops(hdop: float) -> Tuple[float, float, float]:
    """(PDOP, HDOP, VDOP) consistent with HDOP: VDOP ≈ 1.4 × HDOP, PDOP² = H² + V²."""
    h = round(hdop, 1)
    v = round(h * 1.4, 1)
    return round(math.hypot(h, v), 1), h, v


def gsa_fields(sats: Sequence[Satellite], hdop: float, mode1: str = "A") -> Dict[str, str]:
    used = [s.prn for s in sats if s.used][:MAX_USED_IN_GSA]
    mode2 = "3" if len(used) >= 4 else "2" if len(used) == 3 else "1"
    p, h, v = dops(hdop)
    out = {"mode1": mode1 or "A", "mode2": mode2}
    for i in range(12):
        out[f"sv{i + 1:02d}"] = f"{used[i]:02d}" if i < len(used) else ""
    out.update(pdop=f"{p:.1f}", hdop=f"{h:.1f}", vdop=f"{v:.1f}")
    return out


def gsv_messages(sats: Sequence[Satellite]) -> List[List[str]]:
    """Field lists for each GSV sentence (unused trailing blocks omitted)."""
    total = max(1, math.ceil(len(sats) / 4))
    msgs = []
    for m in range(total):
        fields = [str(total), str(m + 1), f"{len(sats):02d}"]
        for s in sats[m * 4:(m + 1) * 4]:
            fields += [f"{s.prn:02d}", f"{s.elevation:02d}", f"{s.azimuth:03d}",
                       "" if s.snr is None else f"{s.snr:02d}"]
        msgs.append(fields)
    return msgs
