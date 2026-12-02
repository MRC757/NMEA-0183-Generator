"""
ui/dialogs/ais_keys_dialog.py
Manage pre-shared AES-128 keys for USCG Encrypted AIS (EAIS) contacts.

Keys are 32 hex characters (or 16 ASCII characters). EAIS traffic carries no
key identifier: the receiving ECDIS must hold the same key, entered there by
hand. Use test or training keys only, never operational keys.
"""

from __future__ import annotations

from typing import Iterable, List

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTableWidget, QHeaderView, QLineEdit,
    QCheckBox, QPushButton, QLabel, QDialogButtonBox, QMessageBox,
    QAbstractItemView,
)

from config.app_config import AisKeyConfig
from core.ais_crypto import (
    HAS_CRYPTO, ascii_to_hex, clean_hex, hex_to_ascii, key_error, random_key_hex,
)

COL_ON, COL_NAME, COL_HEX, COL_ASCII = range(4)


class AisKeysDialog(QDialog):

    def __init__(self, parent=None, keys: Iterable[AisKeyConfig] = ()):
        super().__init__(parent)
        self.setWindowTitle("EAIS Keys (AES-128)")
        self.resize(760, 340)
        layout = QVBoxLayout(self)

        intro = QLabel(
            "AES-128 keys for USCG Encrypted AIS (EAIS v5.4) contacts. Enter a key "
            "as 32 hex characters or 16 ASCII characters. The ECDIS must hold the "
            "same key (enter it there by hand); messages carry no key ID, so the "
            "receiver tries each key it has. Use test or training keys only.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        if not HAS_CRYPTO:
            warn = QLabel("⚠ The 'cryptography' library is not installed: encrypted "
                          "contacts can't be sent.")
            warn.setStyleSheet("color: #c0392b;")
            layout.addWidget(warn)

        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels(["On", "Name", "Key (hex)", "Key (ASCII)"])
        self._table.verticalHeader().setVisible(False)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(COL_ON, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(COL_HEX, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(COL_ASCII, QHeaderView.ResizeMode.Interactive)
        self._table.setColumnWidth(COL_NAME, 140)
        self._table.setColumnWidth(COL_ASCII, 160)
        layout.addWidget(self._table, 1)

        self._show = QCheckBox("Show keys")
        for k in keys:
            self._add_row(k.name, k.key_hex, k.enabled)

        row = QHBoxLayout()
        for text, slot in (("+ Add", self._add_empty), ("🎲 Generate key", self._generate),
                           ("− Delete", self._delete_selected)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch()
        self._show.toggled.connect(self._toggle_show)
        row.addWidget(self._show)
        layout.addLayout(row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # --- rows -------------------------------------------------------------------

    def _add_row(self, name: str, key_hex: str, enabled: bool = True) -> None:
        t = self._table
        r = t.rowCount()
        t.insertRow(r)
        on = QCheckBox()
        on.setChecked(enabled)
        on.setStyleSheet("margin-left: 8px;")
        t.setCellWidget(r, COL_ON, on)
        t.setCellWidget(r, COL_NAME, QLineEdit(name))
        hex_edit = QLineEdit(clean_hex(key_hex))
        hex_edit.setPlaceholderText("32 hex characters")
        ascii_edit = QLineEdit(hex_to_ascii(key_hex))
        ascii_edit.setPlaceholderText("16 characters")
        mode = (QLineEdit.EchoMode.Normal if self._show.isChecked()
                else QLineEdit.EchoMode.Password)
        for e in (hex_edit, ascii_edit):
            e.setEchoMode(mode)
        t.setCellWidget(r, COL_HEX, hex_edit)
        t.setCellWidget(r, COL_ASCII, ascii_edit)
        hex_edit.textEdited.connect(lambda text, h=hex_edit: self._on_hex(h, text))
        ascii_edit.textEdited.connect(lambda text, a=ascii_edit: self._on_ascii(a, text))
        self._refresh_row(hex_edit)

    def _row_of(self, widget) -> int:
        for r in range(self._table.rowCount()):
            for c in range(self._table.columnCount()):
                if self._table.cellWidget(r, c) is widget:
                    return r
        return -1

    def _on_hex(self, hex_edit: QLineEdit, text: str) -> None:
        ascii_edit = self._table.cellWidget(self._row_of(hex_edit), COL_ASCII)
        if isinstance(ascii_edit, QLineEdit):
            ascii_edit.setText(hex_to_ascii(text))
        self._refresh_row(hex_edit)

    def _on_ascii(self, ascii_edit: QLineEdit, text: str) -> None:
        hex_edit = self._table.cellWidget(self._row_of(ascii_edit), COL_HEX)
        if isinstance(hex_edit, QLineEdit):
            hex_edit.setText(ascii_to_hex(text))
            self._refresh_row(hex_edit)

    @staticmethod
    def _refresh_row(hex_edit: QLineEdit) -> None:
        err = key_error(hex_edit.text())
        hex_edit.setStyleSheet("" if not err else "background: #fdecea;")
        hex_edit.setToolTip(err or "Valid AES-128 key")

    def _add_empty(self) -> None:
        self._add_row(f"Key {self._table.rowCount() + 1}", "", True)

    def _generate(self) -> None:
        self._add_row("Random AES-128", random_key_hex(), True)
        self._show.setChecked(True)

    def _delete_selected(self) -> None:
        model = self._table.selectionModel()
        rows = sorted({i.row() for i in model.selectedRows()} if model else set(), reverse=True)
        if not rows and self._table.currentRow() >= 0:
            rows = [self._table.currentRow()]
        for r in rows:
            self._table.removeRow(r)

    def _toggle_show(self, show: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password
        for r in range(self._table.rowCount()):
            for c in (COL_HEX, COL_ASCII):
                w = self._table.cellWidget(r, c)
                if isinstance(w, QLineEdit):
                    w.setEchoMode(mode)

    # --- results ------------------------------------------------------------------

    def _keys_unchecked(self) -> List[AisKeyConfig]:
        out = []
        t = self._table
        for r in range(t.rowCount()):
            on, name, hex_edit = (t.cellWidget(r, COL_ON), t.cellWidget(r, COL_NAME),
                                  t.cellWidget(r, COL_HEX))
            out.append(AisKeyConfig(
                name=(name.text().strip() if isinstance(name, QLineEdit) else "") or f"Key {r + 1}",
                key_hex=clean_hex(hex_edit.text()) if isinstance(hex_edit, QLineEdit) else "",
                enabled=on.isChecked() if isinstance(on, QCheckBox) else True,
            ))
        return out

    def _valid_keys_or_warn(self) -> List[AisKeyConfig] | None:
        keys = self._keys_unchecked()
        for i, k in enumerate(keys, start=1):
            err = key_error(k.key_hex)
            if err:
                QMessageBox.warning(self, "EAIS Keys", f"Row {i} ({k.name}): {err}")
                return None
        names = [k.name for k in keys]
        dupes = {n for n in names if names.count(n) > 1}
        if dupes:
            QMessageBox.warning(self, "EAIS Keys",
                                f"Key names must be unique: {', '.join(sorted(dupes))}")
            return None
        return keys

    def _accept(self) -> None:
        keys = self._valid_keys_or_warn()
        if keys is None:
            return
        self._result = keys
        self.accept()

    def result_keys(self) -> List[AisKeyConfig]:
        return getattr(self, "_result", self._keys_unchecked())
