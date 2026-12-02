"""
ui/dialogs/ais_contact_dialog.py
Add / edit one simulated AIS contact.
"""

from __future__ import annotations

from typing import Iterable, Optional

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QLineEdit, QSpinBox,
    QDoubleSpinBox, QComboBox, QMessageBox, QVBoxLayout, QLabel, QHBoxLayout,
)

from config.app_config import AisTargetConfig
from core.ais_sim import SHIP_TYPES, STATUS_ANCHORED, STATUS_MOORED, STATUS_UNDERWAY

STATUS_CHOICES = [
    (STATUS_UNDERWAY, "Under way (moving)"),
    (STATUS_ANCHORED, "At anchor"),
    (STATUS_MOORED, "Moored"),
]


class AisContactDialog(QDialog):

    def __init__(self, parent=None, target: Optional[AisTargetConfig] = None,
                 lat: float = 0.0, lon: float = 0.0, mmsi: int = 0,
                 used_mmsis: Iterable[int] = ()):
        super().__init__(parent)
        self._editing = target is not None
        self._used = set(used_mmsis) - ({target.mmsi} if target else set())
        self.setWindowTitle("Edit AIS Contact" if self._editing else "Add AIS Contact")
        t = target or AisTargetConfig(mmsi=mmsi, lat=lat, lon=lon,
                                      status=STATUS_UNDERWAY, sog=10.0)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self._name = QLineEdit(t.name)
        self._name.setMaxLength(20)
        self._name.setPlaceholderText("Up to 20 characters")
        form.addRow("Name:", self._name)

        self._mmsi = QLineEdit(str(t.mmsi) if t.mmsi else "")
        self._mmsi.setMaxLength(9)
        self._mmsi.setInputMask("999999999;_")
        form.addRow("MMSI:", self._mmsi)

        self._callsign = QLineEdit(t.callsign)
        self._callsign.setMaxLength(7)
        form.addRow("Call sign:", self._callsign)

        self._cls = QComboBox()
        self._cls.addItem("Class A (ships)", "A")
        self._cls.addItem("Class B (small craft)", "B")
        self._cls.setCurrentIndex(0 if t.ais_class != "B" else 1)
        form.addRow("AIS class:", self._cls)

        self._type = QComboBox()
        for code, label in SHIP_TYPES:
            self._type.addItem(f"{label} ({code})", code)
        idx = self._type.findData(t.ship_type)
        if idx < 0:
            self._type.addItem(f"Type {t.ship_type}", t.ship_type)
            idx = self._type.count() - 1
        self._type.setCurrentIndex(idx)
        form.addRow("Ship type:", self._type)

        size = QHBoxLayout()
        self._length = QDoubleSpinBox()
        self._length.setRange(1, 500)
        self._length.setDecimals(0)
        self._length.setSuffix(" m long")
        self._length.setValue(t.length_m)
        self._beam = QDoubleSpinBox()
        self._beam.setRange(1, 70)
        self._beam.setDecimals(0)
        self._beam.setSuffix(" m beam")
        self._beam.setValue(t.beam_m)
        size.addWidget(self._length)
        size.addWidget(self._beam)
        form.addRow("Size:", size)

        self._status = QComboBox()
        for key, label in STATUS_CHOICES:
            self._status.addItem(label, key)
        self._status.setCurrentIndex(max(0, self._status.findData(t.status)))
        self._status.currentIndexChanged.connect(self._update_motion_enabled)
        form.addRow("Status:", self._status)

        self._cog = QDoubleSpinBox()
        self._cog.setRange(0, 359.9)
        self._cog.setDecimals(1)
        self._cog.setWrapping(True)
        self._cog.setSuffix(" ° T")
        self._cog.setValue(t.cog % 360)
        self._cog_label = QLabel("Course:")
        form.addRow(self._cog_label, self._cog)

        self._sog = QDoubleSpinBox()
        self._sog.setRange(0, 60)
        self._sog.setDecimals(1)
        self._sog.setSingleStep(0.5)
        self._sog.setSuffix(" kn")
        self._sog.setValue(t.sog if t.status == STATUS_UNDERWAY else 10.0)
        self._sog_label = QLabel("Speed:")
        form.addRow(self._sog_label, self._sog)

        self._lat = QDoubleSpinBox()
        self._lat.setRange(-85, 85)
        self._lat.setDecimals(5)
        self._lat.setValue(t.lat)
        form.addRow("Start latitude °:", self._lat)
        self._lon = QDoubleSpinBox()
        self._lon.setRange(-180, 180)
        self._lon.setDecimals(5)
        self._lon.setValue(t.lon)
        form.addRow("Start longitude °:", self._lon)

        self._dest = QLineEdit(t.destination)
        self._dest.setMaxLength(20)
        self._dest.setPlaceholderText("Optional (Class A)")
        form.addRow("Destination:", self._dest)

        layout.addLayout(form)
        hint = QLabel("Moored and anchored contacts report 0 kn; the course "
                      "sets which way they point.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_motion_enabled()
        self._random = t.random

    def _update_motion_enabled(self) -> None:
        moving = self._status.currentData() == STATUS_UNDERWAY
        self._sog.setEnabled(moving)
        self._sog_label.setEnabled(moving)
        self._cog_label.setText("Course:" if moving else "Heading:")

    def _accept(self) -> None:
        text = self._mmsi.text().strip()
        if not text.isdigit() or len(text) != 9:
            QMessageBox.warning(self, "AIS Contact", "MMSI must be 9 digits.")
            return
        if int(text) in self._used:
            QMessageBox.warning(self, "AIS Contact",
                                f"MMSI {text} is already used by another contact.")
            return
        self.accept()

    def result_target(self) -> AisTargetConfig:
        status = self._status.currentData()
        return AisTargetConfig(
            mmsi=int(self._mmsi.text()),
            name=self._name.text().strip().upper(),
            callsign=self._callsign.text().strip().upper(),
            ais_class=self._cls.currentData(),
            ship_type=int(self._type.currentData()),
            length_m=self._length.value(),
            beam_m=self._beam.value(),
            status=status,
            lat=round(self._lat.value(), 6),
            lon=round(self._lon.value(), 6),
            cog=round(self._cog.value(), 1),
            sog=round(self._sog.value(), 1) if status == STATUS_UNDERWAY else 0.0,
            destination=self._dest.text().strip().upper(),
            random=False,      # edited or placed by the operator: never respawned
        )
