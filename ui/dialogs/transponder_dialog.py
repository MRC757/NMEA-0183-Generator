"""
ui/dialogs/transponder_dialog.py
Settings for the emulated EAIS transponder: what the generator answers when
a connected ECDIS queries it ($--AIQ,ACA / SSD / VSD and $PUCG,STEDS,Q).
"""

from __future__ import annotations

import copy

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QSpinBox, QDoubleSpinBox, QComboBox, QCheckBox, QVBoxLayout, QWidget,
)

from config.app_config import TransponderConfig
from core.ais_sim import SHIP_TYPES

NAV_STATUSES = [
    (0, "Under way using engine"), (1, "At anchor"), (2, "Not under command"),
    (3, "Restricted manoeuvrability"), (4, "Constrained by draught"), (5, "Moored"),
    (6, "Aground"), (7, "Engaged in fishing"), (8, "Under way sailing"),
    (15, "Not defined"),
]
TRANSMIT_MODES = [(0, "0 - Normal"), (1, "1 - Receive only"), (2, "2 - Restricted (EAIS only)")]
NV_PERSIST = [(0, "0 - Last mode at power-up"), (1, "1 - Restricted at power-up")]
UNIT_TYPES = [(0, "0 - Vessel"), (1, "1 - Aircraft")]


def _combo(items, value) -> QComboBox:
    c = QComboBox()
    for code, label in items:
        c.addItem(label, code)
    idx = c.findData(value)
    if idx < 0:
        c.addItem(str(value), value)
        idx = c.count() - 1
    c.setCurrentIndex(idx)
    return c


def _spin(lo, hi, value, special="", suffix="") -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setValue(max(lo, min(hi, int(value))))
    if special:
        s.setSpecialValueText(special)
    if suffix:
        s.setSuffix(suffix)
    return s


class TransponderDialog(QDialog):

    def __init__(self, parent, cfg: TransponderConfig):
        super().__init__(parent)
        self.setWindowTitle("EAIS Transponder")
        self._cfg = copy.deepcopy(cfg)
        c = self._cfg
        lay = QVBoxLayout(self)

        intro = QLabel(
            "The generator answers a connected ECDIS's queries like a configured EAIS "
            "transponder: <tt>$--AIQ,ACA</tt> / <tt>SSD</tt> / <tt>VSD</tt> and "
            "<tt>$PUCG,STEDS,Q</tt>. Replies go back through the connection the query "
            "came from (its <b>Send</b> must be ticked). Settings the ECDIS sends "
            "(<tt>SSD</tt>, <tt>VSD</tt>, <tt>$PUCG,STEDS,S</tt>) are stored here.")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        self._enabled = QCheckBox("Reply to ECDIS queries")
        self._enabled.setChecked(c.enabled)
        lay.addWidget(self._enabled)

        self._own = QCheckBox("Send own-ship reports (!AIVDO) to the AIS outputs")
        self._own.setChecked(c.send_own_ship)
        self._own.setToolTip(
            "Message 1 (position, from the ship simulation or the GGA / RMC / GLL "
            "position) every second, and message 5 (the static and voyage data "
            "below) every 6 minutes and after changes. The ECDIS fills its AIS "
            "Own Ship page from these.")
        lay.addWidget(self._own)

        ssd = QGroupBox("Own-ship static data (SSD)")
        f = QFormLayout(ssd)
        self._mmsi = _spin(0, 999999999, c.mmsi)
        f.addRow("MMSI:", self._mmsi)
        self._imo = _spin(0, 9999999, c.imo, special="Not available")
        f.addRow("IMO number:", self._imo)
        self._name = QLineEdit(c.name)
        self._name.setMaxLength(20)
        f.addRow("Name:", self._name)
        self._call = QLineEdit(c.callsign)
        self._call.setMaxLength(7)
        f.addRow("Call sign:", self._call)
        ant = QWidget()
        al = QHBoxLayout(ant)
        al.setContentsMargins(0, 0, 0, 0)
        self._a = _spin(0, 511, c.to_bow, suffix=" m bow")
        self._b = _spin(0, 511, c.to_stern, suffix=" m stern")
        self._c = _spin(0, 63, c.to_port, suffix=" m port")
        self._d = _spin(0, 63, c.to_starboard, suffix=" m stbd")
        for w in (self._a, self._b, self._c, self._d):
            al.addWidget(w)
        f.addRow("Antenna to:", ant)
        lay.addWidget(ssd)

        vsd = QGroupBox("Voyage static data (VSD)")
        f = QFormLayout(vsd)
        self._type = _combo([(code, f"{label} ({code})") for code, label in SHIP_TYPES],
                            c.ship_type)
        f.addRow("Ship type:", self._type)
        self._draught = QDoubleSpinBox()
        self._draught.setRange(0, 25.5)
        self._draught.setDecimals(1)
        self._draught.setSuffix(" m")
        self._draught.setSpecialValueText("Not available")
        self._draught.setValue(c.draught_m)
        f.addRow("Draught:", self._draught)
        self._persons = _spin(0, 8191, c.persons, special="Not available")
        f.addRow("Persons on board:", self._persons)
        self._dest = QLineEdit(c.destination)
        self._dest.setMaxLength(20)
        f.addRow("Destination:", self._dest)
        eta = QWidget()
        el = QHBoxLayout(eta)
        el.setContentsMargins(0, 0, 0, 0)
        self._eta_month = _spin(0, 12, c.eta_month, special="month --")
        self._eta_day = _spin(0, 31, c.eta_day, special="day --")
        self._eta_hour = _spin(0, 24, c.eta_hour, suffix=" h")
        self._eta_min = _spin(0, 60, c.eta_minute, suffix=" min")
        for w in (self._eta_month, self._eta_day, self._eta_hour, self._eta_min):
            el.addWidget(w)
        eta.setToolTip("UTC. Month 0, day 0, hour 24 and minute 60 mean not available.")
        f.addRow("ETA (UTC):", eta)
        self._nav = _combo([(code, f"{code} - {label}") for code, label in NAV_STATUSES],
                           c.nav_status)
        f.addRow("Nav status:", self._nav)
        lay.addWidget(vsd)

        st = QGroupBox("EAIS settings ($PUCG,STEDS)")
        f = QFormLayout(st)
        self._mode = _combo(TRANSMIT_MODES, c.steds_transmit_mode)
        f.addRow("Transmit mode:", self._mode)
        f.addRow("Message selection:", QLabel("1 - Messages 6/8 (the format the generator sends)"))
        self._nv = _combo(NV_PERSIST, c.steds_nv_persist)
        f.addRow("Power-up mode:", self._nv)
        self._unit = _combo(UNIT_TYPES, c.steds_unit_type)
        f.addRow("Unit type:", self._unit)
        self._asset = _spin(0, 1023, c.steds_asset_type)
        f.addRow("Asset type:", self._asset)
        lay.addWidget(st)

        ch = QGroupBox("AIS channels (ACA)")
        f = QFormLayout(ch)
        self._cha = _spin(0, 9999, c.channel_a)
        self._chb = _spin(0, 9999, c.channel_b)
        f.addRow("Channel A:", self._cha)
        f.addRow("Channel B:", self._chb)
        lay.addWidget(ch)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def result_config(self) -> TransponderConfig:
        c = self._cfg
        c.enabled = self._enabled.isChecked()
        c.send_own_ship = self._own.isChecked()
        c.mmsi, c.imo = self._mmsi.value(), self._imo.value()
        c.name = self._name.text().strip().upper()
        c.callsign = self._call.text().strip().upper()
        c.to_bow, c.to_stern = self._a.value(), self._b.value()
        c.to_port, c.to_starboard = self._c.value(), self._d.value()
        c.ship_type = int(self._type.currentData())
        c.draught_m = round(self._draught.value(), 1)
        c.persons = self._persons.value()
        c.destination = self._dest.text().strip().upper()
        c.eta_month, c.eta_day = self._eta_month.value(), self._eta_day.value()
        c.eta_hour, c.eta_minute = self._eta_hour.value(), self._eta_min.value()
        c.nav_status = int(self._nav.currentData())
        c.steds_transmit_mode = int(self._mode.currentData())
        c.steds_nv_persist = int(self._nv.currentData())
        c.steds_unit_type = int(self._unit.currentData())
        c.steds_asset_type = self._asset.value()
        c.channel_a, c.channel_b = self._cha.value(), self._chb.value()
        return c
