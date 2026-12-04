"""
Sentence definition sanity checks, and the Fields tab showing exactly the
value that is sent for fields with a fixed set of choices.
"""

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.app_config import AppConfig, NmeaSentenceConfig
from core.nmea_parser import parse_sentence
from core.nmea_sentences import STANDARD_SENTENCES, SENTENCE_LOOKUP


@pytest.mark.parametrize("s_def", STANDARD_SENTENCES, ids=lambda s: s.sentence_id)
def test_defaults_are_valid_choices(s_def):
    for f in s_def.fields:
        if f.choices:
            assert f.default in f.choices, f"{s_def.sentence_id}.{f.name}"


def test_osd_references_default_to_positioning_system():
    fields = {f.name: f for f in SENTENCE_LOOKUP["OSD"].fields}
    assert fields["course_ref"].default == "P"
    assert fields["speed_ref"].default == "P"


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def _fields_tab(app, cfg):
    from core.engine import NmeaEngine
    from ui.tabs.fields_tab import FieldsTab
    engine = NmeaEngine(AppConfig(sentences=[cfg]))
    tab = FieldsTab(engine._config, engine)
    tab._sentence_list.setCurrentRow(0)
    return tab, engine


def _combo_values(tab):
    from PySide6.QtWidgets import QComboBox
    out = {}
    for row in range(tab._fields_table.rowCount()):
        w = tab._fields_table.cellWidget(row, 3)
        if isinstance(w, QComboBox):
            out[tab._fields_table.item(row, 0).text()] = w.currentText()
    return out


@pytest.mark.parametrize("sid", ["OSD", "HDG", "RMC"])
def test_fields_tab_dropdowns_match_the_sent_sentence(app, sid):
    s_def = SENTENCE_LOOKUP[sid]
    cfg = NmeaSentenceConfig(sentence_id=sid, use_system_time=False,
                             fields={f.name: f.default for f in s_def.fields})
    tab, engine = _fields_tab(app, cfg)
    try:
        parsed = parse_sentence(engine.build_raw(cfg))
        assert parsed is not None
        sent = dict(zip([f.name for f in s_def.fields], parsed["fields"]))
        for name, shown in _combo_values(tab).items():
            assert shown == sent[name], f"{sid}.{name}: shows {shown!r}, sends {sent[name]!r}"
    finally:
        engine.stop()


def test_value_from_older_file_is_shown_not_replaced(app):
    s_def = SENTENCE_LOOKUP["OSD"]
    fields = {f.name: f.default for f in s_def.fields}
    fields["course_ref"] = "T"            # what v1.1.0 and earlier saved
    cfg = NmeaSentenceConfig(sentence_id="OSD", fields=fields)
    tab, engine = _fields_tab(app, cfg)
    try:
        assert _combo_values(tab)["course_ref"] == "T"
        assert cfg.fields["course_ref"] == "T"
    finally:
        engine.stop()


def test_vdm_vdo_removed_from_library_and_old_configs():
    """AIS comes from the Map tab's AIS panel; manual VDM/VDO entries sent an
    empty $GPVDM and are dropped from older config files."""
    from config.app_config import AppConfig
    from core.nmea_sentences import SENTENCE_LOOKUP
    assert "VDM" not in SENTENCE_LOOKUP and "VDO" not in SENTENCE_LOOKUP
    cfg = AppConfig._from_dict({"sentences": [
        {"sentence_id": "VDM", "talker_id": "GP"},
        {"sentence_id": "VDO"},
        {"sentence_id": "GGA"},
        {"sentence_id": "VDM", "is_custom": True, "custom_template": "AIVDM,1,1,,A,X,0"},
    ]})
    assert [(s.sentence_id, s.is_custom) for s in cfg.sentences] == [("GGA", False), ("VDM", True)]
