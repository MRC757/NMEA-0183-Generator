"""
core/ship_sim.py
Simulated own ship that sails a waypoint route.

Pure Python (no Qt) so it can be unit-tested and stepped from any thread.

Model
-----
- Legs are rhumb lines, computed in the same Mercator plane the map uses
  (rhumb lines are straight there and bearings are true).
- Steering: line-of-sight guidance toward a point a short distance ahead on
  the current leg, so the ship converges back onto the leg after a turn.
- Turning: rate of turn is limited (``turn_rate_dpm``) and changes smoothly,
  so turns look and report (ROT) like a real vessel's.
- Wheel-over: the next leg starts before the waypoint, at the distance a
  turn of that size needs at the current speed and turn rate.
- Speed: ramps toward the set speed instead of jumping.
- End of route: reverse (default), loop, or stop.
- Depth: the user's global depth setting, applied immediately.

Thread safety
-------------
``step()`` publishes a new immutable ``ShipState``; readers (the NMEA
scheduler thread) just read ``simulator.state``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Protocol, Tuple

from core.map_data import project, unproject

END_REVERSE = "reverse"
END_LOOP = "loop"
END_STOP = "stop"
END_ACTIONS = (END_REVERSE, END_LOOP, END_STOP)

MIN_ARRIVAL_NM = 0.02       # always switch legs within ~37 m of a waypoint
SPEED_ACCEL_KN_PER_S = 0.5  # how quickly speed follows the setting
STEER_TIME_S = 10.0         # heading-error correction time constant
ROT_LAG_S = 4.0             # how quickly rate of turn builds/settles
MAX_WHEEL_OVER_ANGLE = 120  # cap on turn angle used for wheel-over distance


class ShipSettings(Protocol):
    """What the simulator reads from config (ShipSimConfig satisfies this)."""
    waypoints: List[Dict[str, float]]
    speed_kn: float
    depth_m: float
    end_action: str
    turn_rate_dpm: float


@dataclass(frozen=True)
class ShipState:
    lat: float
    lon: float
    heading: float            # degrees true, 0-360
    sog: float                # knots
    rot: float                # degrees/minute, + = starboard
    depth_m: float
    prev_index: int           # waypoint the current leg starts from
    active_index: int         # waypoint being steered to (-1 = none)
    direction: int            # +1 forward through the list, -1 reversed
    running: bool
    finished: bool = False    # stopped at the end of the route

    @property
    def cog(self) -> float:
        """Course over ground (no current/leeway modelled) = heading."""
        return self.heading


# ---------------------------------------------------------------------------
# Geometry helpers (Mercator plane, units = degrees)
# ---------------------------------------------------------------------------

def _units_per_nm(lat: float) -> float:
    """Mercator plane units per nautical mile at a latitude (isotropic)."""
    return 1.0 / (60.0 * max(math.cos(math.radians(lat)), 1e-6))


def wrap360(a: float) -> float:
    return a % 360.0


def wrap180(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def bearing_xy(p: Tuple[float, float], q: Tuple[float, float]) -> float:
    """True bearing from p to q in the Mercator plane (rhumb bearing)."""
    return wrap360(math.degrees(math.atan2(q[0] - p[0], q[1] - p[1])))


def rhumb_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    return bearing_xy(project(lat1, lon1), project(lat2, lon2))


def rhumb_distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Rhumb-line distance in nautical miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dpsi = math.log(math.tan(math.pi / 4 + p2 / 2) / math.tan(math.pi / 4 + p1 / 2))
    q = dphi / dpsi if abs(dpsi) > 1e-12 else math.cos(p1)
    dlam = math.radians(wrap180(lon2 - lon1))
    return math.degrees(math.hypot(dphi, q * dlam)) * 60.0


def turning_radius_nm(sog_kn: float, turn_rate_dpm: float) -> float:
    if turn_rate_dpm <= 0:
        return float("inf")
    omega = math.radians(turn_rate_dpm) / 60.0          # rad/s
    return (sog_kn / 3600.0) / omega


# ---------------------------------------------------------------------------
# Simulator
# ---------------------------------------------------------------------------

class ShipSimulator:

    def __init__(self, settings: ShipSettings):
        self.settings = settings
        self._state: Optional[ShipState] = None
        self._fresh = True        # not started since the last reset
        self.reset()

    # --- public API ---------------------------------------------------------

    @property
    def state(self) -> Optional[ShipState]:
        """Latest published state (None when there are no waypoints)."""
        return self._state

    @property
    def running(self) -> bool:
        return bool(self._state and self._state.running)

    @property
    def fresh(self) -> bool:
        """True until the ship is started after a reset (still parked at WP 1)."""
        return self._fresh

    def reset(self) -> None:
        """Put the ship on the first waypoint, pointing down the first leg."""
        wps = self._waypoints()
        self._fresh = True
        if not wps:
            self._state = None
            return
        lat, lon = wps[0]
        heading = rhumb_bearing(lat, lon, *wps[1]) if len(wps) > 1 else 0.0
        self._state = ShipState(
            lat=lat, lon=lon, heading=heading, sog=0.0, rot=0.0,
            depth_m=self._depth(), prev_index=0,
            active_index=1 if len(wps) > 1 else -1, direction=1,
            running=False,
        )

    def start(self) -> bool:
        """Start or resume. Returns False if there is no route to sail."""
        if len(self._waypoints()) < 2:
            return False
        if self._state is None or self._state.finished:
            self.reset()
        assert self._state is not None
        self._fresh = False
        self._state = replace(self._state, running=True)
        return True

    def pause(self) -> None:
        if self._state:
            self._state = replace(self._state, running=False, sog=0.0, rot=0.0)

    def waypoints_changed(self) -> None:
        """Call after the route is edited."""
        wps = self._waypoints()
        if self._fresh or self._state is None or len(wps) < 2:
            # Not under way yet: keep the ship parked on waypoint 1
            running = self.running and len(wps) >= 2
            self.reset()
            if running:
                self.start()
            return
        s = self._state
        n = len(wps)
        active = min(max(s.active_index, 0), n - 1)
        prev = min(max(s.prev_index, 0), n - 1)
        if active == prev:
            prev = active - 1 if active > 0 else min(1, n - 1)
        self._state = replace(s, active_index=active, prev_index=prev)

    def settings_changed(self) -> None:
        """Call after depth etc. change so readers see it without waiting."""
        if self._state:
            self._state = replace(self._state, depth_m=self._depth())

    def step(self, dt: float) -> Optional[ShipState]:
        """Advance the simulation by dt seconds and publish the new state."""
        s = self._state
        if s is None:
            return None
        if not s.running or dt <= 0:
            if s.depth_m != self._depth():
                s = self._state = replace(s, depth_m=self._depth())
            return s
        dt = min(dt, 5.0)  # don't jump if the UI stalled
        wps = self._waypoints()
        if len(wps) < 2:
            self._state = replace(s, running=False, sog=0.0, rot=0.0)
            return self._state

        max_rot = max(float(self.settings.turn_rate_dpm), 1.0)

        # Speed ramps toward the set speed (or zero once the route is finished)
        target_speed = 0.0 if s.finished else max(float(self.settings.speed_kn), 0.0)
        dv = SPEED_ACCEL_KN_PER_S * dt
        sog = s.sog + max(-dv, min(dv, target_speed - s.sog))

        # Leg switching (wheel-over)
        prev_i, active_i, direction, finished = (
            s.prev_index, s.active_index, s.direction, s.finished)
        if not finished:
            prev_i, active_i, direction, finished = self._advance_leg(
                s, wps, sog, max_rot)

        # Steering toward a look-ahead point on the leg
        pos = project(s.lat, s.lon)
        if finished:
            desired = s.heading
        else:
            desired = self._desired_course(pos, s.lat, wps[prev_i], wps[active_i],
                                           sog, max_rot)
        err = wrap180(desired - s.heading)
        rot_cmd = max(-max_rot, min(max_rot, err * 60.0 / STEER_TIME_S))
        alpha = min(1.0, dt / ROT_LAG_S)
        rot = s.rot + (rot_cmd - s.rot) * alpha
        heading = wrap360(s.heading + rot / 60.0 * dt)

        # Move along the (average) heading
        h = math.radians(wrap360(s.heading + wrap180(heading - s.heading) / 2))
        dist_units = sog * dt / 3600.0 * _units_per_nm(s.lat)
        x = pos[0] + dist_units * math.sin(h)
        y = pos[1] + dist_units * math.cos(h)
        lat, lon = unproject(x, y)

        self._state = ShipState(
            lat=lat, lon=lon, heading=heading, sog=sog,
            rot=rot if sog > 0.01 or abs(rot) > 0.01 else 0.0,
            depth_m=self._depth(), prev_index=prev_i, active_index=active_i,
            direction=direction, running=True, finished=finished,
        )
        return self._state

    # --- internals ----------------------------------------------------------

    def _waypoints(self) -> List[Tuple[float, float]]:
        return [(float(w["lat"]), float(w["lon"])) for w in self.settings.waypoints]

    def _depth(self) -> float:
        return max(float(self.settings.depth_m), 0.0)

    def _next_after(self, active: int, direction: int, n: int):
        """(next_index, new_direction) after reaching `active`, or None to stop."""
        nxt = active + direction
        if 0 <= nxt < n:
            return nxt, direction
        action = self.settings.end_action
        if action == END_LOOP:
            return (0 if direction > 0 else n - 1), direction
        if action == END_STOP:
            return None
        return active - direction, -direction          # reverse (default)

    def _advance_leg(self, s: ShipState, wps, sog: float, max_rot: float):
        n = len(wps)
        prev_i, active_i, direction = s.prev_index, s.active_index, s.direction
        a, b = wps[prev_i], wps[active_i]
        dist_nm = rhumb_distance_nm(s.lat, s.lon, *b)

        nxt = self._next_after(active_i, direction, n)
        if nxt is None:
            switch_at = MIN_ARRIVAL_NM
        else:
            c = wps[nxt[0]]
            turn = abs(wrap180(rhumb_bearing(*b, *c) - rhumb_bearing(*a, *b)))
            turn = min(turn, MAX_WHEEL_OVER_ANGLE)
            advance = turning_radius_nm(sog, max_rot) * math.tan(math.radians(turn) / 2)
            switch_at = max(MIN_ARRIVAL_NM, advance)

        # Also switch if we've passed the waypoint (abeam of it along the leg)
        pa, pb, pp = project(*a), project(*b), project(s.lat, s.lon)
        lx, ly = pb[0] - pa[0], pb[1] - pa[1]
        passed = (lx or ly) and ((pp[0] - pa[0]) * lx + (pp[1] - pa[1]) * ly) >= lx * lx + ly * ly

        if dist_nm <= switch_at or passed:
            if nxt is None:
                return prev_i, active_i, direction, True
            return active_i, nxt[0], nxt[1], False
        return prev_i, active_i, direction, False

    def _desired_course(self, pos, lat, a, b, sog, max_rot) -> float:
        pa, pb = project(*a), project(*b)
        lx, ly = pb[0] - pa[0], pb[1] - pa[1]
        leg_len = math.hypot(lx, ly)
        if leg_len < 1e-12:
            return bearing_xy(pos, pb)
        ux, uy = lx / leg_len, ly / leg_len
        t = (pos[0] - pa[0]) * ux + (pos[1] - pa[1]) * uy
        t = max(0.0, min(leg_len, t))
        lookahead_nm = max(2.0 * turning_radius_nm(max(sog, 1.0), max_rot), 0.1)
        ahead = min(leg_len, t + lookahead_nm * _units_per_nm(lat))
        target = (pa[0] + ux * ahead, pa[1] + uy * ahead)
        if math.hypot(target[0] - pos[0], target[1] - pos[1]) < 1e-12:
            return bearing_xy(pa, pb)
        return bearing_xy(pos, target)


# ---------------------------------------------------------------------------
# NMEA field mapping
# ---------------------------------------------------------------------------

_POS = {"latitude", "lat_dir", "longitude", "lon_dir"}
_DEPTH3 = {"depth_ft", "depth_m", "depth_fm"}

# Fields filled from the ship when a sentence is "driven by ship simulator"
SIM_FIELDS: Dict[str, frozenset] = {
    "GGA": frozenset(_POS),
    "GLL": frozenset(_POS),
    "GNS": frozenset(_POS),
    "RMC": frozenset(_POS | {"speed_knots", "track_angle"}),
    "VTG": frozenset({"track_true", "speed_knots", "speed_kmh"}),
    "HDT": frozenset({"heading"}),
    "VHW": frozenset({"heading_true", "speed_knots", "speed_kmh"}),
    "ROT": frozenset({"rate"}),
    "DBT": frozenset(_DEPTH3),
    "DBS": frozenset(_DEPTH3),
    "DBK": frozenset(_DEPTH3),
    "DPT": frozenset({"depth"}),
}

# Sentences that carry own-ship position: these follow the simulation while
# it runs, whether or not their "use ship simulation" box is ticked
POSITION_SENTENCES = frozenset(k for k, v in SIM_FIELDS.items() if "latitude" in v)

FT_PER_M = 1 / 0.3048
FATHOMS_PER_M = 1 / 1.8288
KMH_PER_KN = 1.852


def format_lat(lat: float) -> Tuple[str, str]:
    """-> ('ddmm.mmmmm', 'N'|'S')"""
    return _format_dm(abs(lat), 2), ("N" if lat >= 0 else "S")


def format_lon(lon: float) -> Tuple[str, str]:
    """-> ('dddmm.mmmmm', 'E'|'W')"""
    return _format_dm(abs(lon), 3), ("E" if lon >= 0 else "W")


def _format_dm(value: float, deg_width: int) -> str:
    deg = int(value)
    minutes = round((value - deg) * 60.0, 5)
    if minutes >= 60.0:                 # rounding carried into the next degree
        deg += 1
        minutes = 0.0
    return f"{deg:0{deg_width}d}{minutes:08.5f}"


def format_angle(a: float) -> str:
    s = f"{wrap360(a):.1f}"
    return "0.0" if s == "360.0" else s


def format_1dp(v: float) -> str:
    """One decimal place, never '-0.0' (some receivers reject it)."""
    s = f"{v:.1f}"
    return "0.0" if s == "-0.0" else s


def apply_ship_state(sentence_id: str, fields: Dict[str, str],
                     state: Optional[ShipState]) -> Dict[str, str]:
    """Return a copy of fields with simulator values filled in."""
    keys = SIM_FIELDS.get(sentence_id.upper())
    if not keys or state is None:
        return fields
    out = dict(fields)
    lat, lat_dir = format_lat(state.lat)
    lon, lon_dir = format_lon(state.lon)
    speed = f"{state.sog:.1f}"
    values = {
        "latitude": lat, "lat_dir": lat_dir,
        "longitude": lon, "lon_dir": lon_dir,
        "speed_knots": speed,
        "speed_kmh": f"{state.sog * KMH_PER_KN:.1f}",
        "track_angle": format_angle(state.cog),
        "track_true": format_angle(state.cog),
        "heading": format_angle(state.heading),
        "heading_true": format_angle(state.heading),
        "rate": format_1dp(state.rot),
        "depth_m": f"{state.depth_m:.1f}",
        "depth_ft": f"{state.depth_m * FT_PER_M:.1f}",
        "depth_fm": f"{state.depth_m * FATHOMS_PER_M:.1f}",
        "depth": f"{state.depth_m:.1f}",
    }
    for k in keys:
        if k in out:
            out[k] = values[k]
    return out
