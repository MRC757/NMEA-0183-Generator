"""
Tests for the simulated ship (core/ship_sim.py) and its NMEA field mapping.
"""

import math

import pytest

from config.app_config import AppConfig, NmeaSentenceConfig, ShipSimConfig
from core.nmea_parser import parse_sentence
from core.nmea_sentences import SENTENCE_LOOKUP
from core.ship_sim import (
    END_LOOP, END_REVERSE, END_STOP, ShipSimulator, ShipState, apply_ship_state,
    format_lat, format_lon, rhumb_bearing, rhumb_distance_nm, wrap180,
)

LAT = 36.9


def _route(*pts, **kw) -> ShipSimConfig:
    cfg = ShipSimConfig(**kw)
    cfg.waypoints = [{"lat": a, "lon": b} for a, b in pts]
    return cfg


def _east(nm: float) -> float:
    """Longitude degrees for nm nautical miles east at LAT."""
    return nm / (60.0 * math.cos(math.radians(LAT)))


def _state(sim: ShipSimulator) -> ShipState:
    st = sim.state
    assert st is not None
    return st


def _step(sim: ShipSimulator, dt: float) -> ShipState:
    st = sim.step(dt)
    assert st is not None
    return st


def _run(sim: ShipSimulator, seconds: float, dt: float = 0.5, record=None) -> ShipState:
    for _ in range(int(seconds / dt)):
        st = _step(sim, dt)
        if record is not None:
            record.append(st)
    return _state(sim)


# ---------------------------------------------------------------------------
# Navigation maths
# ---------------------------------------------------------------------------

def test_rhumb_distance_and_bearing():
    assert rhumb_distance_nm(0, 0, 1, 0) == pytest.approx(60.0, rel=1e-6)
    assert rhumb_distance_nm(0, 0, 0, 1) == pytest.approx(60.0, rel=1e-6)
    assert rhumb_distance_nm(LAT, -76, LAT, -76 + _east(5)) == pytest.approx(5.0, rel=1e-4)
    assert rhumb_bearing(LAT, -76, LAT + 0.1, -76) == pytest.approx(0.0, abs=1e-9)
    assert rhumb_bearing(LAT, -76, LAT, -75.9) == pytest.approx(90.0, abs=1e-9)
    assert rhumb_bearing(LAT, -76, LAT - 0.1, -76) == pytest.approx(180.0, abs=1e-9)
    assert rhumb_bearing(LAT, -76, LAT, -76.1) == pytest.approx(270.0, abs=1e-9)


def test_format_lat_lon():
    assert format_lat(36.944435) == ("3656.66610", "N")
    assert format_lon(-76.335050) == ("07620.10300", "W")
    assert format_lat(-0.5) == ("0030.00000", "S")
    # Rounding that reaches 60 minutes carries into the degrees
    assert format_lat(36.99999999) == ("3700.00000", "N")


# ---------------------------------------------------------------------------
# Simulator behaviour
# ---------------------------------------------------------------------------

def test_no_waypoints_has_no_state():
    sim = ShipSimulator(ShipSimConfig())
    assert sim.state is None
    assert sim.start() is False


def test_reset_parks_on_first_waypoint_facing_first_leg():
    sim = ShipSimulator(_route((LAT, -76.0), (LAT, -76.0 + _east(5))))
    s = _state(sim)
    assert (s.lat, s.lon) == (LAT, -76.0)
    assert s.heading == pytest.approx(90.0)
    assert s.sog == 0.0 and not s.running
    assert (s.prev_index, s.active_index) == (0, 1)


def test_straight_leg_speed_and_track():
    cfg = _route((LAT, -76.0), (LAT, -76.0 + _east(10)), speed_kn=12.0)
    sim = ShipSimulator(cfg)
    assert sim.start()
    s = _run(sim, 600)                       # 10 minutes
    assert s.sog == pytest.approx(12.0)
    # ~2 NM in 10 min at 12 kn, minus the 24 s spent accelerating
    travelled = rhumb_distance_nm(LAT, -76.0, s.lat, s.lon)
    assert travelled == pytest.approx(2.0 - 12 * 12 / 3600, abs=0.02)
    assert s.lat == pytest.approx(LAT, abs=1e-5)      # stays on the leg
    assert s.heading == pytest.approx(90.0, abs=0.1)


def test_rate_of_turn_is_limited_and_smooth():
    cfg = _route((LAT, -76.0), (LAT, -76.0 + _east(2)), (LAT + 2 / 60, -76.0 + _east(2)),
                 speed_kn=10.0, turn_rate_dpm=30.0, end_action=END_STOP)
    sim = ShipSimulator(cfg)
    sim.start()
    states = []
    _run(sim, 1800, dt=0.5, record=states)
    rots = [st.rot for st in states]
    assert max(abs(r) for r in rots) <= 30.0 + 1e-6
    # It actually turned to port (north) at close to the limit
    assert min(rots) < -25.0
    # Smooth: no step change bigger than the lag allows
    assert max(abs(b - a) for a, b in zip(rots, rots[1:])) < 5.0
    # Heading changes match the reported rate of turn
    for a, b in zip(states, states[1:]):
        dh = wrap180(b.heading - a.heading)
        assert abs(dh) <= 30.0 / 60.0 * 0.5 + 1e-6


def test_turn_corner_and_converge_onto_next_leg():
    corner = (LAT, -76.0 + _east(3))
    end = (LAT + 3 / 60, corner[1])
    cfg = _route((LAT, -76.0), corner, end, speed_kn=10.0, turn_rate_dpm=60.0,
                 end_action=END_STOP)
    sim = ShipSimulator(cfg)
    sim.start()
    states = []
    _run(sim, 3600, record=states)
    # Passed reasonably close to the corner (wheel-over cuts it slightly)
    closest = min(rhumb_distance_nm(st.lat, st.lon, *corner) for st in states)
    turning_radius = (10 / 3600) / math.radians(1.0)          # 60 deg/min = 1 deg/s
    assert closest < 1.5 * turning_radius
    # Settled on the northbound leg, then stopped at the last waypoint
    s = _state(sim)
    assert s.finished and s.sog == 0.0
    assert rhumb_distance_nm(s.lat, s.lon, *end) < 0.3
    mid_leg = [st for st in states if st.prev_index == 1 and
               rhumb_distance_nm(st.lat, st.lon, *end) < 1.5 and st.sog > 9]
    assert mid_leg, "never settled on the second leg"
    for st in mid_leg:
        assert abs(wrap180(st.heading - 0.0)) < 3.0
        assert abs(st.lon - corner[1]) < _east(0.05)     # cross-track < 0.05 NM


def test_end_of_route_reverse_is_default():
    cfg = _route((LAT, -76.0), (LAT, -76.0 + _east(4)), speed_kn=15.0)
    assert cfg.end_action == END_REVERSE
    sim = ShipSimulator(cfg)
    sim.start()
    states = []
    _run(sim, 3600, record=states)
    first_rev = next((i for i, st in enumerate(states) if st.direction == -1), None)
    assert first_rev is not None, "never reversed"
    assert (states[first_rev].prev_index, states[first_rev].active_index) == (1, 0)
    # A U-turn at 60 deg/min takes ~3 min and leaves the ship one turning
    # circle off the leg; it then cuts back and settles onto the leg
    turn_states = states[first_rev:first_rev + int(300 / 0.5)]
    assert max(abs(st.rot) for st in turn_states) == pytest.approx(60.0, abs=0.5)
    later = states[first_rev + int(600 / 0.5)]
    assert later.direction == -1
    assert abs(wrap180(later.heading - 270.0)) < 3.0
    assert abs(later.lat - LAT) < 0.05 / 60         # back within 0.05 NM of the leg
    assert not later.finished and later.running


def test_end_of_route_loop_returns_to_first_waypoint():
    cfg = _route((LAT, -76.0), (LAT, -76.0 + _east(1)), (LAT + 1 / 60, -76.0 + _east(1)),
                 speed_kn=15.0, end_action=END_LOOP)
    sim = ShipSimulator(cfg)
    sim.start()
    states = []
    _run(sim, 1200, record=states)
    assert any(st.prev_index == 2 and st.active_index == 0 for st in states)
    assert all(st.direction == 1 for st in states)


def test_end_of_route_stop_holds_position():
    end = (LAT, -76.0 + _east(0.5))
    sim = ShipSimulator(_route((LAT, -76.0), end, speed_kn=10.0, end_action=END_STOP))
    sim.start()
    _run(sim, 600)
    s1 = _state(sim)
    assert s1.finished and s1.sog == 0.0
    s2 = _run(sim, 60)
    assert (s2.lat, s2.lon) == (s1.lat, s1.lon)
    # Start again from a finished route restarts from waypoint 1
    assert sim.start()
    assert (_state(sim).lat, _state(sim).lon) == (LAT, -76.0)


def test_pause_freezes_and_resume_accelerates():
    sim = ShipSimulator(_route((LAT, -76.0), (LAT, -76.0 + _east(5)), speed_kn=10.0))
    sim.start()
    _run(sim, 60)
    sim.pause()
    s1 = _state(sim)
    assert s1.sog == 0.0 and not s1.running
    s2 = _run(sim, 30)
    assert (s2.lat, s2.lon) == (s1.lat, s1.lon)
    sim.start()
    s3 = _step(sim, 1.0)
    assert 0.0 < s3.sog < 10.0


def test_global_depth_changes_apply_immediately():
    cfg = _route((LAT, -76.0), (LAT, -76.0 + _east(5)), depth_m=12.5)
    sim = ShipSimulator(cfg)
    assert _state(sim).depth_m == 12.5
    cfg.depth_m = 40.0
    sim.settings_changed()
    assert _state(sim).depth_m == 40.0              # even while not running
    sim.start()
    cfg.depth_m = 7.0
    assert _step(sim, 0.5).depth_m == 7.0


def test_speed_change_ramps():
    cfg = _route((LAT, -76.0), (LAT, -76.0 + _east(20)), speed_kn=10.0)
    sim = ShipSimulator(cfg)
    sim.start()
    _run(sim, 60)
    cfg.speed_kn = 20.0
    assert _step(sim, 1.0).sog == pytest.approx(10.5)
    _run(sim, 30)
    assert _state(sim).sog == pytest.approx(20.0)


def test_editing_route_before_start_moves_ship_to_new_first_waypoint():
    cfg = _route((LAT, -76.0), (LAT, -75.9))
    sim = ShipSimulator(cfg)
    cfg.waypoints.insert(0, {"lat": 37.5, "lon": -76.5})
    sim.waypoints_changed()
    assert (_state(sim).lat, _state(sim).lon) == (37.5, -76.5)


def test_editing_route_under_way_keeps_indices_valid():
    cfg = _route((LAT, -76.0), (LAT, -76.0 + _east(1)), (LAT, -76.0 + _east(2)),
                 speed_kn=15.0)
    sim = ShipSimulator(cfg)
    sim.start()
    _run(sim, 300)
    del cfg.waypoints[2]
    del cfg.waypoints[1]
    cfg.waypoints.append({"lat": LAT + 0.05, "lon": -76.0})
    sim.waypoints_changed()
    s = _state(sim)
    assert 0 <= s.active_index < 2 and 0 <= s.prev_index < 2
    assert s.active_index != s.prev_index
    _run(sim, 60)                                  # still steps without error


# ---------------------------------------------------------------------------
# NMEA field mapping
# ---------------------------------------------------------------------------

def _defaults(sid):
    return {f.name: f.default for f in SENTENCE_LOOKUP[sid].fields}


@pytest.fixture
def underway():
    sim = ShipSimulator(_route((36.944435, -76.33505), (36.944435, -76.2),
                               speed_kn=8.0, depth_m=12.0))
    sim.start()
    _run(sim, 60)
    return _state(sim)


def test_apply_ship_state_fields(underway):
    s = underway
    gga = apply_ship_state("GGA", _defaults("GGA"), s)
    assert (gga["lat_dir"], gga["lon_dir"]) == ("N", "W")
    assert gga["latitude"].startswith("3656.6")
    assert gga["fix_quality"] == "1"                     # untouched
    rmc = apply_ship_state("RMC", _defaults("RMC"), s)
    assert rmc["speed_knots"] == "8.0" and rmc["track_angle"] == f"{s.heading:.1f}"
    vtg = apply_ship_state("VTG", _defaults("VTG"), s)
    assert vtg["speed_kmh"] == f"{8 * 1.852:.1f}"
    assert apply_ship_state("HDT", _defaults("HDT"), s)["heading"] == f"{s.heading:.1f}"
    dbt = apply_ship_state("DBT", _defaults("DBT"), s)
    assert (dbt["depth_m"], dbt["depth_ft"], dbt["depth_fm"]) == ("12.0", "39.4", "6.6")
    assert apply_ship_state("DPT", _defaults("DPT"), s)["depth"] == "12.0"
    assert float(apply_ship_state("ROT", _defaults("ROT"), s)["rate"]) == pytest.approx(s.rot, abs=0.05)
    # Never "-0.0" when steady on course
    from dataclasses import replace
    assert apply_ship_state("ROT", _defaults("ROT"), replace(s, rot=-0.01))["rate"] == "0.0"
    # Sentences without simulator fields are unchanged
    mwv = _defaults("MWV")
    assert apply_ship_state("MWV", mwv, s) == mwv


def test_apply_ship_state_without_ship_returns_fields():
    f = _defaults("GGA")
    assert apply_ship_state("GGA", f, None) == f


def test_engine_builds_sentences_from_ship():
    pytest.importorskip("PySide6")
    from core.engine import NmeaEngine
    config = AppConfig()
    config.ship_sim = _route((36.944435, -76.33505), (36.944435, -76.2), depth_m=15.0)
    engine = NmeaEngine(config)
    cfg = NmeaSentenceConfig(sentence_id="DPT", fields=_defaults("DPT"), use_ship_sim=True)
    parsed = parse_sentence(engine.build_raw(cfg))
    assert parsed is not None and parsed["fields"][0] == "15.0"
    gga = NmeaSentenceConfig(sentence_id="GGA", fields=_defaults("GGA"), use_ship_sim=True)
    parsed = parse_sentence(engine.build_raw(gga))
    assert parsed is not None
    assert parsed["fields"][1:5] == ["3656.66610", "N", "07620.10300", "W"]
    # Not driven -> typed values
    plain = NmeaSentenceConfig(sentence_id="DPT", fields=_defaults("DPT"))
    parsed = parse_sentence(engine.build_raw(plain))
    assert parsed is not None and parsed["fields"][0] == "0.0"
    engine.stop()
