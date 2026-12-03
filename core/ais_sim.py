"""
core/ais_sim.py
Simulated AIS traffic: contacts that are moored, at anchor, or under way on
a constant course and speed, plus randomly generated traffic around the
own ship. Produces !AIVDM sentences on realistic ITU-R M.1371 schedules.
Encrypted contacts send only USCG EAIS messages, as a transponder in
Restricted mode would: EAIS IDD v1.0 (2014) message 8 FID 56 position and
FID 57 static data reports.

Runs on the Qt main thread (stepped with the ship simulator's clock and
polled by the engine's AIS timer), so it needs no locking. Pure Python.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from config.app_config import AisKeyConfig, AisTargetConfig
from core import ais, eais
from core.ais_crypto import HAS_CRYPTO, key_error
from core.map_data import project, unproject
from core.ship_sim import rhumb_distance_nm

STATUS_UNDERWAY = "underway"
STATUS_ANCHORED = "anchored"
STATUS_MOORED = "moored"
STATUSES = (STATUS_UNDERWAY, STATUS_ANCHORED, STATUS_MOORED)

NAV_STATUS = {
    STATUS_UNDERWAY: ais.NAV_UNDER_WAY,
    STATUS_ANCHORED: ais.NAV_AT_ANCHOR,
    STATUS_MOORED: ais.NAV_MOORED,
}

STATIC_INTERVAL_S = 360.0       # name / static data every 6 minutes
EAIS_FAST_S = 15.0              # EAIS SITREP at 3 kn or more
EAIS_SLOW_S = 30.0              # ... below 3 kn for more than 3 minutes
EAIS_SLOW_AFTER_S = 180.0
FIRST_REPORT_SPREAD_S = 3.0    # stagger first transmissions of new contacts
MIN_RANDOM_RANGE_NM = 0.5       # keep random contacts off the own ship

# Common ITU ship type codes, shown in the contact dialog
SHIP_TYPES: List[Tuple[int, str]] = [
    (70, "Cargo"), (80, "Tanker"), (60, "Passenger"), (52, "Tug"),
    (31, "Towing"), (30, "Fishing"), (35, "Military"), (50, "Pilot vessel"),
    (51, "Search and rescue"), (55, "Law enforcement"), (36, "Sailing"),
    (37, "Pleasure craft"), (90, "Other"), (0, "Not available"),
]


def report_interval(ais_class: str, status: str, sog: float) -> float:
    """Position report interval in seconds (ITU-R M.1371 autonomous mode)."""
    if ais_class == "B":
        return 30.0 if sog > 2.0 else 180.0
    if status in (STATUS_ANCHORED, STATUS_MOORED) and sog <= 3.0:
        return 180.0
    if sog > 23.0:
        return 2.0
    if sog > 14.0:
        return 6.0
    return 10.0


def eais_interval(sog: float, slow_for_s: float) -> float:
    """EAIS FID 56 position report interval (IDD v1.0 4.3.3.1): 30 s once SOG
    has been below 3 kn for more than 3 minutes, else 15 s."""
    return EAIS_SLOW_S if sog < 3.0 and slow_for_s > EAIS_SLOW_AFTER_S else EAIS_FAST_S


def rhumb_destination(lat: float, lon: float, bearing: float, dist_nm: float) -> Tuple[float, float]:
    """Point dist_nm along a rhumb line from (lat, lon) on a true bearing."""
    x, y = project(lat, lon)
    k = 1.0 / (60.0 * max(math.cos(math.radians(lat)), 1e-6))   # plane units per NM
    # Step in pieces so the latitude-dependent scale stays accurate on long legs
    steps = max(1, int(dist_nm / 5.0) + 1)
    d = dist_nm / steps
    b = math.radians(bearing)
    for _ in range(steps):
        cur_lat, _ = unproject(x, y)
        k = 1.0 / (60.0 * max(math.cos(math.radians(cur_lat)), 1e-6))
        x += d * k * math.sin(b)
        y += d * k * math.cos(b)
    return unproject(x, y)


@dataclass
class AisContact:
    """Live state of one contact (start values live in the config object)."""
    cfg: AisTargetConfig      # start values and identity (from the config)
    lat: float
    lon: float
    next_pos: Optional[float] = None
    next_static: Optional[float] = None
    slow_since: Optional[float] = None    # when SOG dropped below 3 kn (EAIS rate)

    @property
    def mmsi(self) -> int:
        return int(self.cfg.mmsi)

    @property
    def moving(self) -> bool:
        return self.cfg.status == STATUS_UNDERWAY and self.cfg.sog > 0


# ---------------------------------------------------------------------------
# Random contact generation
# ---------------------------------------------------------------------------

_ADJ = ["ATLANTIC", "PACIFIC", "NORTHERN", "GOLDEN", "SILVER", "OCEAN", "BLUE",
        "CAPE", "BAY", "GULF", "EASTERN", "WESTERN", "COASTAL", "STAR", "ROYAL",
        "LIBERTY", "HARBOR", "ISLAND", "POLAR", "SOUTHERN", "GRAND", "SWIFT"]
_NOUN = ["STAR", "SPIRIT", "TRADER", "VOYAGER", "PIONEER", "EXPRESS", "GLORY",
         "PRIDE", "HORIZON", "MERIDIAN", "NAVIGATOR", "CARRIER", "QUEEN",
         "ENDEAVOR", "LEGACY", "VENTURE", "DAWN", "HARMONY", "EAGLE", "BREEZE"]
_SMALL = ["SEA BREEZE", "MISS ANNIE", "REEL TIME", "WIND DANCER", "SALTY DOG",
          "BLUE HERON", "OSPREY", "LADY JANE", "KNOT WORKING", "SEA SPRITE",
          "SUNDOWNER", "FREE SPIRIT", "MARLIN", "GYPSY", "TRADEWIND", "SEAGULL"]

# (type code, weight, length range m, beam ratio, speed range kn)
_CLASS_A_TYPES = [
    (70, 35, (90, 300), 0.15, (8, 20)),
    (80, 20, (100, 330), 0.17, (8, 16)),
    (60, 10, (40, 300), 0.15, (10, 22)),
    (52, 12, (20, 40), 0.33, (4, 12)),
    (30, 13, (18, 60), 0.28, (2, 11)),
    (90, 10, (30, 120), 0.20, (4, 14)),
]
_CLASS_B_TYPES = [
    (37, 50, (6, 20), 0.33, (3, 12)),
    (36, 35, (8, 18), 0.30, (2, 8)),
    (30, 15, (8, 16), 0.33, (3, 10)),
]


def _weighted(rng: random.Random, items):
    total = sum(it[1] for it in items)
    pick = rng.uniform(0, total)
    for it in items:
        pick -= it[1]
        if pick <= 0:
            return it
    return items[-1]


def random_callsign(rng: random.Random) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return "W" + "".join(rng.choice(letters) for _ in range(2)) + \
        "".join(rng.choice("0123456789") for _ in range(4))


# ---------------------------------------------------------------------------
# Traffic simulator
# ---------------------------------------------------------------------------

class AisTraffic:

    def __init__(self, settings, water: Optional[Callable[[float, float], bool]] = None,
                 rng: Optional[random.Random] = None,
                 water_factory: Optional[Callable[[], Optional[Callable]]] = None):
        """
        settings: AisConfig. water(lat, lon) -> bool says whether a point is
        on water; water_factory builds it lazily (it takes a moment).
        """
        self.settings = settings
        self._water = water
        self._water_factory = water_factory
        self._rng = rng or random.Random()
        self._contacts: Dict[int, AisContact] = {}
        self._channel = "A"
        self._seq = 0
        # Why encrypted contacts couldn't be sent ('' when all is well)
        self.encryption_problem = ""
        self.sync()

    # --- contacts -------------------------------------------------------------

    @property
    def contacts(self) -> List[AisContact]:
        return [self._contacts[t.mmsi] for t in self.settings.targets
                if t.mmsi in self._contacts]

    def contact(self, mmsi: int) -> Optional[AisContact]:
        return self._contacts.get(mmsi)

    def sync(self) -> None:
        """Match live contacts to settings.targets (after adds/edits/deletes)."""
        live: Dict[int, AisContact] = {}
        for t in self.settings.targets:
            c = self._contacts.get(t.mmsi)
            if c is None or c.cfg is not t:
                c = AisContact(cfg=t, lat=t.lat, lon=t.lon)
            live[t.mmsi] = c
        self._contacts = live

    def contact_changed(self, mmsi: int, reposition: bool = True) -> None:
        """Call after editing a contact: restart it and resend its static data."""
        c = self._contacts.get(mmsi)
        if c is None:
            self.sync()
            return
        if reposition:
            c.lat, c.lon = c.cfg.lat, c.cfg.lon
        c.next_pos = None
        c.next_static = None
        c.slow_since = None

    def reset(self) -> None:
        """Return every contact to its start position."""
        for c in self._contacts.values():
            c.lat, c.lon = c.cfg.lat, c.cfg.lon

    def next_mmsi(self) -> int:
        used = {t.mmsi for t in self.settings.targets}
        m = int(self.settings.mmsi_base)
        while m in used:
            m += 1
        return m

    # --- motion -----------------------------------------------------------------

    def step(self, dt: float, own: Optional[Tuple[float, float]] = None) -> List[int]:
        """
        Advance moving contacts by dt seconds. If the own ship position is
        known, random contacts beyond the range are replaced by new ones
        inside it. Returns MMSIs of contacts that were replaced (old ones).
        """
        if dt <= 0:
            return []
        for c in self._contacts.values():
            if c.moving:
                c.lat, c.lon = rhumb_destination(c.lat, c.lon, c.cfg.cog,
                                                 c.cfg.sog * dt / 3600.0)
        replaced: List[int] = []
        if own is not None:
            rng_nm = float(self.settings.random_range_nm)
            for t in list(self.settings.targets):
                c = self._contacts.get(t.mmsi)
                if t.random and c and rhumb_distance_nm(own[0], own[1], c.lat, c.lon) > rng_nm:
                    new = self._make_random(own)
                    if new is not None:
                        idx = self.settings.targets.index(t)
                        self.settings.targets[idx] = new
                        replaced.append(t.mmsi)
            if replaced:
                self.sync()
        return replaced

    # --- random traffic ---------------------------------------------------------

    def _is_water(self, lat: float, lon: float) -> bool:
        if self._water is None and self._water_factory is not None:
            self._water = self._water_factory() or (lambda _a, _b: True)
            self._water_factory = None
        return True if self._water is None else self._water(lat, lon)

    def add_random(self, count: int, center: Tuple[float, float]) -> int:
        """Add up to `count` random contacts on water around center. Returns how many."""
        added = 0
        for _ in range(max(0, int(count))):
            t = self._make_random(center)
            if t is None:
                continue
            self.settings.targets.append(t)
            added += 1
        self.sync()
        return added

    def remove_random(self) -> int:
        before = len(self.settings.targets)
        self.settings.targets[:] = [t for t in self.settings.targets if not t.random]
        self.sync()
        return before - len(self.settings.targets)

    def _random_position(self, center: Tuple[float, float]) -> Optional[Tuple[float, float]]:
        r_max = float(self.settings.random_range_nm)
        r_min = min(MIN_RANDOM_RANGE_NM, r_max / 2)
        for _ in range(300):
            # Uniform over the ring area between r_min and r_max
            r = math.sqrt(self._rng.uniform((r_min / r_max) ** 2, 1.0)) * r_max
            lat, lon = rhumb_destination(center[0], center[1],
                                         self._rng.uniform(0, 360), r)
            if self._is_water(lat, lon):
                return lat, lon
        return None

    def _random_course(self, lat: float, lon: float) -> float:
        """A course that doesn't run straight onto land within ~3 NM, if possible."""
        best = self._rng.uniform(0, 360)
        for _ in range(16):
            c = self._rng.uniform(0, 360)
            if all(self._is_water(*rhumb_destination(lat, lon, c, d)) for d in (0.5, 1.5, 3.0)):
                return c
        return best

    def _make_random(self, center: Tuple[float, float]) -> Optional[AisTargetConfig]:
        pos = self._random_position(center)
        if pos is None:
            return None
        rng = self._rng
        cls = "A" if rng.random() < 0.75 else "B"
        code, _w, (lmin, lmax), beam_ratio, (smin, smax) = _weighted(
            rng, _CLASS_A_TYPES if cls == "A" else _CLASS_B_TYPES)
        length = round(rng.uniform(lmin, lmax))
        r = rng.random()
        status = STATUS_UNDERWAY if r < 2 / 3 else (STATUS_ANCHORED if r < 5 / 6 else STATUS_MOORED)
        if status == STATUS_UNDERWAY:
            cog = round(self._random_course(*pos), 1)
            sog = round(rng.uniform(smin, smax), 1)
        else:
            cog = round(rng.uniform(0, 360), 1)
            sog = 0.0
        used_names = {t.name for t in self.settings.targets}
        name = ""
        for _ in range(20):
            name = (rng.choice(_SMALL) if cls == "B"
                    else f"{rng.choice(_ADJ)} {rng.choice(_NOUN)}")
            if name not in used_names:
                break
        return AisTargetConfig(
            mmsi=self.next_mmsi(), name=name, callsign=random_callsign(rng),
            ais_class=cls, ship_type=code, length_m=float(length),
            beam_m=float(max(2, round(length * beam_ratio))), status=status,
            lat=round(pos[0], 6), lon=round(pos[1], 6), cog=cog, sog=sog,
            random=True,
            encrypted=rng.random() * 100.0 < float(self.settings.random_encrypted_pct),
        )

    # --- transmission -----------------------------------------------------------

    def _next_channel(self) -> str:
        ch = self._channel
        self._channel = "B" if ch == "A" else "A"
        return ch

    def key_for(self, t: AisTargetConfig) -> Optional[AisKeyConfig]:
        """The key an encrypted contact uses: its named key if enabled and
        valid, else the first enabled valid key; None if there is none."""
        usable = [k for k in self.settings.keys if k.enabled and not key_error(k.key_hex)]
        if t.key_name:
            named = next((k for k in usable if k.name == t.key_name), None)
            if named is not None:
                return named
        return usable[0] if usable else None

    def _sentences(self, bits: str) -> List[str]:
        out = ais.encode(bits, self._next_channel(), self._seq)
        if len(out) > 1:
            self._seq = (self._seq + 1) % 10
        return out

    def _eais_key(self, t: AisTargetConfig) -> Optional[str]:
        """Key hex for an encrypted contact, or None (and record why)."""
        if not HAS_CRYPTO:
            self.encryption_problem = ("Encrypted contacts aren't sent: the "
                                       "'cryptography' library is missing.")
            return None
        key = self.key_for(t)
        if key is None:
            self.encryption_problem = ("Encrypted contacts aren't sent: add or "
                                       "enable a valid AES-128 key (Keys...).")
            return None
        self.encryption_problem = ""           # updated whenever one is attempted
        return key.key_hex

    def position_sentences(self, c: AisContact, second: int, running: bool = True,
                           minute: Optional[int] = None) -> List[str]:
        t = c.cfg
        # While the simulation is paused, contacts hold position and report 0 kn
        sog = t.sog if (running and t.status == STATUS_UNDERWAY) else 0.0
        if t.encrypted:
            key = self._eais_key(t)
            if key is None:
                return []
            return self._sentences(eais.position_bits(
                t.mmsi, key, c.lat, c.lon, sog, t.cog, heading=t.cog,
                nav_status=NAV_STATUS.get(t.status, ais.NAV_NOT_DEFINED),
                rot=0.0 if t.status == STATUS_UNDERWAY else None, second=second))
        if t.ais_class == "B":
            bits = ais.msg18_bits(t.mmsi, c.lat, c.lon, sog, t.cog, t.cog, second=second)
        else:
            rot = 0.0 if t.status == STATUS_UNDERWAY else None
            bits = ais.msg1_bits(t.mmsi, c.lat, c.lon, sog, t.cog, t.cog,
                                 NAV_STATUS.get(t.status, ais.NAV_NOT_DEFINED),
                                 rot=rot, second=second)
        return self._sentences(bits)

    def text_sentences(self, from_mmsi: int, text: str,
                       dest_mmsi: Optional[int] = None) -> Tuple[List[str], str]:
        """
        FID 55 encrypted text message from an encrypted contact: message 8
        (broadcast) or message 6 (to dest_mmsi). Returns (sentences, problem);
        problem is '' when it was built.
        """
        t = next((t for t in self.settings.targets if t.mmsi == from_mmsi), None)
        if t is None or not t.encrypted:
            return [], "Choose an encrypted contact to send from."
        if not eais.clean_text(text).strip():
            return [], "Type a message to send."
        key = self._eais_key(t)
        if key is None:
            return [], self.encryption_problem
        bits = eais.text_bits(t.mmsi, key, text, dest_mmsi)
        return self._sentences(bits), ""

    def static_sentences(self, c: AisContact) -> List[str]:
        t = c.cfg
        if t.encrypted:
            key = self._eais_key(t)
            if key is None:
                return []
            return self._sentences(eais.static_bits(
                t.mmsi, key, t.name, callsign=t.callsign, imo=t.imo,
                ship_type=t.ship_type, dims=ais.dimensions(t.length_m, t.beam_m),
                draught=max(1.0, round(t.length_m / 20.0, 1)),
                destination=t.destination))
        dims = ais.dimensions(t.length_m, t.beam_m)
        if t.ais_class == "B":
            return (self._sentences(ais.msg24a_bits(t.mmsi, t.name))
                    + self._sentences(ais.msg24b_bits(t.mmsi, t.ship_type, t.callsign, *dims)))
        draught = max(1.0, round(t.length_m / 20.0, 1))
        return self._sentences(ais.msg5_bits(t.mmsi, t.name, t.callsign, t.ship_type,
                                             *dims, imo=t.imo, draught=draught,
                                             destination=t.destination))

    def _interval(self, c: AisContact, now: float, running: bool) -> float:
        """Position report interval for a contact right now."""
        t = c.cfg
        if not t.encrypted:
            return report_interval(t.ais_class, t.status, t.sog if running else 0.0)
        sog = t.sog if (running and t.status == STATUS_UNDERWAY) else 0.0
        if sog >= 3.0:
            c.slow_since = None
        elif c.slow_since is None:
            c.slow_since = now
        return eais_interval(sog, 0.0 if c.slow_since is None else now - c.slow_since)

    def due_sentences(self, now: float, second: int, running: bool = True,
                      minute: Optional[int] = None) -> List[str]:
        """All sentences due at monotonic time `now` (seconds). second and
        minute are the current UTC time (EAIS SITREPs carry both)."""
        out: List[str] = []
        for c in self.contacts:
            interval = self._interval(c, now, running)
            if c.next_static is None:
                c.next_static = now + self._rng.uniform(0, FIRST_REPORT_SPREAD_S)
            if c.next_pos is None:
                c.next_pos = now + self._rng.uniform(0, FIRST_REPORT_SPREAD_S)
            if now >= c.next_static:
                out += self.static_sentences(c)
                c.next_static = now + STATIC_INTERVAL_S
            if now >= c.next_pos:
                out += self.position_sentences(c, second, running, minute)
                c.next_pos = now + interval
            elif c.next_pos - now > interval:
                c.next_pos = now + interval     # speed went up: report sooner
        return out
