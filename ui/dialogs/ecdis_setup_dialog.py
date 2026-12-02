"""
ui/dialogs/ecdis_setup_dialog.py
"Same-PC ECDIS" quick setup: send NMEA (and optionally AIS on its own port)
to an ECDIS program running on this computer, over the network loopback
(127.0.0.1), with a live check that the ECDIS is listening.
"""

from __future__ import annotations

from typing import Optional, Tuple

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QSpinBox, QCheckBox, QLabel,
    QVBoxLayout, QHBoxLayout, QPushButton, QMessageBox,
)

from core.udp_manager import udp_port_in_use

DEFAULT_NMEA_PORT = 10110
DEFAULT_AIS_PORT = 10111
CHECK_INTERVAL_MS = 2000


class EcdisSetupDialog(QDialog):

    def __init__(self, parent=None, nmea_port: int = DEFAULT_NMEA_PORT,
                 ais_port: Optional[int] = None, own_ports=()):
        """
        own_ports: local ports this program itself has bound (excluded from the
        check, so we don't report ourselves as the ECDIS).
        """
        super().__init__(parent)
        self.setWindowTitle("Same-PC ECDIS")
        self._own_ports = set(own_ports)
        layout = QVBoxLayout(self)

        intro = QLabel(
            "Send data to an ECDIS program on <b>this computer</b> over the network "
            "loopback (127.0.0.1). Set the ECDIS to read NMEA from <b>UDP</b> on the "
            "port below, listening on 127.0.0.1 or all addresses.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        nmea_row = QHBoxLayout()
        self._nmea = QSpinBox()
        self._nmea.setRange(1, 65535)
        self._nmea.setValue(nmea_port)
        self._nmea.valueChanged.connect(self._check)
        nmea_row.addWidget(self._nmea)
        self._nmea_status = QLabel("")
        nmea_row.addWidget(self._nmea_status, 1)
        form.addRow("NMEA UDP port:", nmea_row)

        self._ais_cb = QCheckBox("Send AIS to a separate port")
        self._ais_cb.setChecked(ais_port is not None)
        self._ais_cb.toggled.connect(self._on_ais_toggled)
        form.addRow("", self._ais_cb)
        ais_row = QHBoxLayout()
        self._ais = QSpinBox()
        self._ais.setRange(1, 65535)
        self._ais.setValue(ais_port or DEFAULT_AIS_PORT)
        self._ais.valueChanged.connect(self._check)
        ais_row.addWidget(self._ais)
        self._ais_status = QLabel("")
        ais_row.addWidget(self._ais_status, 1)
        self._ais_label = QLabel("AIS UDP port:")
        form.addRow(self._ais_label, ais_row)
        layout.addLayout(form)

        check_row = QHBoxLayout()
        check_btn = QPushButton("Check again")
        check_btn.clicked.connect(self._check)
        check_row.addWidget(check_btn)
        check_row.addStretch()
        layout.addLayout(check_row)

        note = QLabel(
            "Creates send-only UDP endpoints to 127.0.0.1 (Receive off, so this "
            "program never shares the ECDIS's port), routes all NMEA sentences to "
            "the NMEA port and AIS to the AIS port, and applies the changes. "
            "Tick <i>Send AIS</i> on the Map tab's AIS panel to transmit contacts.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Set up")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._timer = QTimer(self)
        self._timer.setInterval(CHECK_INTERVAL_MS)
        self._timer.timeout.connect(self._check)
        self._timer.start()
        self._on_ais_toggled(self._ais_cb.isChecked())

    # --- checks -------------------------------------------------------------------

    def port_status(self, port: int) -> Tuple[bool, str]:
        """(listening, message) for a UDP port on this computer."""
        if port in self._own_ports:
            return False, "⚠ used by this program; choose the ECDIS's port"
        if udp_port_in_use(port):
            return True, "✓ ECDIS appears to be listening"
        return False, "⚠ nothing listening yet: start the ECDIS / set its UDP input"

    def _check(self) -> None:
        _, msg = self.port_status(self._nmea.value())
        self._nmea_status.setText(msg)
        if self._ais_cb.isChecked():
            if self._ais.value() == self._nmea.value():
                self._ais_status.setText("⚠ same as the NMEA port; untick to share it")
            else:
                self._ais_status.setText(self.port_status(self._ais.value())[1])

    def _on_ais_toggled(self, checked: bool) -> None:
        self._ais.setEnabled(checked)
        self._ais_label.setEnabled(checked)
        self._ais_status.setVisible(checked)
        self._check()

    def _accept(self) -> None:
        if self._ais_cb.isChecked() and self._ais.value() == self._nmea.value():
            QMessageBox.warning(self, "Same-PC ECDIS",
                                "The AIS port must differ from the NMEA port "
                                "(or untick 'Send AIS to a separate port').")
            return
        self._timer.stop()
        self.accept()

    def result_ports(self) -> Tuple[int, Optional[int]]:
        """(nmea_port, ais_port or None when AIS shares the NMEA port)."""
        return self._nmea.value(), (self._ais.value() if self._ais_cb.isChecked() else None)
