"""
Tests for computer-clock time fields and configuration file save/open.
"""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from config.app_config import AppConfig, AppState, NmeaSentenceConfig
from core.nmea_parser import build_sentence, parse_sentence
from core.nmea_sentences import SENTENCE_LOOKUP
from core.nmea_time import apply_system_time, format_utc_time

NOW = datetime(2026, 3, 7, 14, 5, 9, 870000, tzinfo=timezone.utc)


def _defaults(sid):
    return {f.name: f.default for f in SENTENCE_LOOKUP[sid].fields}


# ---------------------------------------------------------------------------
# Clock fields
# ---------------------------------------------------------------------------

def test_format_utc_time():
    assert format_utc_time(NOW) == "140509.87"


@pytest.mark.parametrize("sid", ["GGA", "GLL", "RMC", "GNS", "GBS", "BWC", "ZDA"])
def test_utc_time_filled(sid):
    out = apply_system_time(sid, _defaults(sid), now=NOW)
    assert out["utc_time"] == "140509.87"


def test_rmc_date():
    out = apply_system_time("RMC", _defaults("RMC"), now=NOW)
    assert out["date"] == "070326"


# IEC 61162-1: local zone = value added to local time to obtain UTC,
# i.e. UTC minus local (positive in the Americas, negative east of Greenwich).

def test_zda_date_and_zone_eastern_us():
    out = apply_system_time("ZDA", _defaults("ZDA"), now=NOW,
                            local_offset=timedelta(hours=-5))
    assert (out["day"], out["month"], out["year"]) == ("07", "03", "2026")
    assert (out["local_tz_hr"], out["local_tz_min"]) == ("05", "00")


def test_zda_zone_pacific_us():
    out = apply_system_time("ZDA", _defaults("ZDA"), now=NOW,
                            local_offset=timedelta(hours=-8))
    assert (out["local_tz_hr"], out["local_tz_min"]) == ("08", "00")


def test_zda_half_hour_zone_east_longitude():
    out = apply_system_time("ZDA", _defaults("ZDA"), now=NOW,
                            local_offset=timedelta(hours=5, minutes=30))
    assert (out["local_tz_hr"], out["local_tz_min"]) == ("-05", "30")


@pytest.mark.parametrize("sid", ["GGA", "GLL", "RMC", "ZDA"])
@pytest.mark.parametrize("hours", [-8, -5, 0, 5.5])
def test_utc_time_independent_of_pc_time_zone(sid, hours):
    out = apply_system_time(sid, _defaults(sid), now=NOW,
                            local_offset=timedelta(hours=hours))
    assert out["utc_time"] == "140509.87"


def test_zda_zone_utc():
    out = apply_system_time("ZDA", _defaults("ZDA"), now=NOW,
                            local_offset=timedelta(0))
    assert (out["local_tz_hr"], out["local_tz_min"]) == ("00", "00")


def test_non_utc_now_is_converted():
    local = NOW.astimezone(timezone(timedelta(hours=-5)))
    out = apply_system_time("GGA", _defaults("GGA"), now=local)
    assert out["utc_time"] == "140509.87"


def test_sentence_without_time_untouched():
    fields = _defaults("HDT")
    assert apply_system_time("HDT", fields, now=NOW) == fields


def test_original_fields_not_mutated():
    fields = _defaults("GGA")
    apply_system_time("GGA", fields, now=NOW)
    assert fields["utc_time"] == "000000.00"


# ---------------------------------------------------------------------------
# Engine build (needs Qt only for QObject; no event loop required)
# ---------------------------------------------------------------------------

@pytest.fixture
def engine():
    pytest.importorskip("PySide6")
    from core.engine import NmeaEngine
    return NmeaEngine(AppConfig())


def test_engine_uses_clock(engine):
    cfg = NmeaSentenceConfig(sentence_id="GGA", fields=_defaults("GGA"))
    parsed = parse_sentence(engine.build_raw(cfg))
    assert parsed is not None
    assert parsed["checksum_valid"]
    assert parsed["fields"][0] != "000000.00"
    t = parsed["fields"][0]
    assert len(t) == 9 and t[6] == "."


def test_engine_clock_disabled_uses_typed_value(engine):
    fields = _defaults("GGA")
    fields["utc_time"] = "123456.00"
    cfg = NmeaSentenceConfig(sentence_id="GGA", fields=fields,
                             use_system_time=False)
    parsed = parse_sentence(engine.build_raw(cfg))
    assert parsed is not None
    assert parsed["fields"][0] == "123456.00"


def test_engine_orders_fields_by_definition(engine):
    fields = dict(reversed(list(_defaults("HDT").items())))
    cfg = NmeaSentenceConfig(sentence_id="HDT", talker_id="HE", fields=fields)
    assert engine.build_raw(cfg) == build_sentence("HE", "HDT", ["0.0", "T"])


# ---------------------------------------------------------------------------
# Config files
# ---------------------------------------------------------------------------

def test_config_round_trip(tmp_path):
    cfg = AppConfig(theme="dark")
    cfg.sentences.append(NmeaSentenceConfig(
        sentence_id="ZDA", fields=_defaults("ZDA"), use_system_time=False))
    path = tmp_path / "sub" / "my_setup.json"
    cfg.save(str(path))
    loaded = AppConfig.load_file(str(path))
    assert loaded.theme == "dark"
    assert loaded.sentences[0].use_system_time is False
    assert not (tmp_path / "sub" / "my_setup.json.tmp").exists()


def test_old_config_defaults_to_clock_and_ignores_unknown_keys(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(json.dumps({
        "sentences": [{"sentence_id": "GGA", "talker_id": "GP",
                       "some_future_key": 1}],
        "com_ports": [{"port": "COM3", "extra": True}],
    }))
    loaded = AppConfig.load_file(str(path))
    assert loaded.sentences[0].use_system_time is True
    assert loaded.com_ports[0].port == "COM3"


def test_load_file_rejects_invalid(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("[1, 2, 3]")
    with pytest.raises(ValueError):
        AppConfig.load_file(str(path))
    path.write_text("not json")
    with pytest.raises(ValueError):
        AppConfig.load_file(str(path))


def test_save_raises_on_bad_location(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(OSError):
        AppConfig().save(str(blocker / "cfg.json"))


def test_app_state_recent_files(tmp_path):
    state_path = str(tmp_path / "state.json")
    a, b = str(tmp_path / "a.json"), str(tmp_path / "b.json")
    state = AppState()
    state.set_current(a)
    state.set_current(b)
    state.set_current(a)
    assert state.recent_files == [a, b]
    assert state.last_config_path == a
    state.save(state_path)

    loaded = AppState.load(state_path)
    assert loaded.recent_files == [a, b]
    # a.json doesn't exist on disk, so startup falls back to the default file
    assert loaded.startup_config_path() != a
    open(a, "w").close()
    assert loaded.startup_config_path() == a

    loaded.remove_recent(b)
    assert loaded.recent_files == [a]


def test_app_state_missing_or_corrupt(tmp_path):
    assert AppState.load(str(tmp_path / "missing.json")).recent_files == []
    bad = tmp_path / "bad.json"
    bad.write_text("{oops")
    assert AppState.load(str(bad)).recent_files == []
