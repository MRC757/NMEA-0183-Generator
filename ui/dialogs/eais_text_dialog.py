"""
ui/dialogs/eais_text_dialog.py
Send a USCG EAIS encrypted text message from an encrypted contact.

The message goes out once to the AIS outputs as EAIS IDD v1.0 FID 55:
message 8 when broadcast, message 6 when addressed to an MMSI.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog, QFormLayout, QVBoxLayout, QHBoxLayout, QComboBox, QRadioButton,
    QSpinBox, QPlainTextEdit, QLabel, QPushButton, QButtonGroup, QWidget,
)

from core import eais


class EaisTextDialog(QDialog):

    def __init__(self, parent, engine, config):
        super().__init__(parent)
        self._engine = engine
        self._config = config
        self.setWindowTitle("EAIS Encrypted Text Message")
        self.resize(460, 340)
        lay = QVBoxLayout(self)

        form = QFormLayout()
        self._from = QComboBox()
        self._from.setToolTip("Encrypted contact the message is sent from (its key is used)")
        form.addRow("From:", self._from)

        to_row = QWidget()
        tl = QHBoxLayout(to_row)
        tl.setContentsMargins(0, 0, 0, 0)
        self._broadcast = QRadioButton("Broadcast")
        self._addressed = QRadioButton("MMSI:")
        self._broadcast.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self._broadcast)
        grp.addButton(self._addressed)
        self._dest = QSpinBox()
        self._dest.setRange(0, 999_999_999)
        self._dest.setValue(366_999_999)
        self._dest.setEnabled(False)
        self._addressed.toggled.connect(self._dest.setEnabled)
        tl.addWidget(self._broadcast)
        tl.addWidget(self._addressed)
        tl.addWidget(self._dest, 1)
        form.addRow("To:", to_row)

        lay.addLayout(form)

        self._text = QPlainTextEdit()
        self._text.setPlaceholderText("Message text (upper-case AIS characters)")
        self._text.textChanged.connect(self._update_count)
        lay.addWidget(self._text, 1)
        self._count = QLabel("")
        self._count.setStyleSheet("color: gray;")
        lay.addWidget(self._count)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        lay.addWidget(self._status)

        btns = QHBoxLayout()
        btns.addStretch()
        send = QPushButton("Send")
        send.setDefault(True)
        send.clicked.connect(self._send)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        btns.addWidget(send)
        btns.addWidget(close)
        lay.addLayout(btns)

        self.refresh()

    # ------------------------------------------------------------------

    def refresh(self) -> None:
        """Re-list the encrypted contacts (call when contacts change)."""
        current = self._from.currentData()
        self._from.blockSignals(True)
        self._from.clear()
        for t in self._config.ais.targets:
            if t.encrypted:
                self._from.addItem(f"{t.name or 'Unnamed'} ({t.mmsi})", t.mmsi)
        idx = self._from.findData(current)
        self._from.setCurrentIndex(idx if idx >= 0 else 0)
        self._from.blockSignals(False)
        self._update_count()

    def _update_count(self) -> None:
        n = len(eais.ais.sixbit_clean(self._text.toPlainText()))
        limit = eais.TEXT_MAX
        extra = f" - {n - limit} over, will be cut" if n > limit else ""
        self._count.setText(f"{n} / {limit} characters{extra}")

    def _send(self) -> None:
        mmsi = self._from.currentData()
        if mmsi is None:
            self._show("No encrypted contacts: add one (Encrypted (USCG EAIS)) first.", False)
            return
        dest = self._dest.value() if self._addressed.isChecked() else None
        text = self._text.toPlainText().replace("\n", " ")
        problem = self._engine.send_ais_text(int(mmsi), text, dest)
        if problem:
            self._show(problem, False)
        else:
            to = f"MMSI {dest}" if dest is not None else "broadcast"
            msg = "message 6" if dest is not None else "message 8"
            self._show(f"Sent FID 55 ({msg}) from {mmsi} to {to}.", True)

    def _show(self, msg: str, ok: bool) -> None:
        self._status.setStyleSheet("color: green;" if ok else "color: #c0392b;")
        self._status.setText(msg)
