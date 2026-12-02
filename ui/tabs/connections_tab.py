"""
ui/tabs/connections_tab.py
Connections tab: add/remove/configure COM ports and UDP endpoints.

The two tables are the working copy. Adding, removing or editing rows does
not touch the config until "Apply Changes" (which also restarts the engine)
or a file save (which calls sync_to_config without restarting).
"""

from typing import List, TypeVar, cast

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
    QPushButton, QTableWidget, QTableWidgetItem,
    QHeaderView, QLabel, QComboBox, QSpinBox,
    QLineEdit, QCheckBox, QMessageBox, QAbstractItemView
)
from PySide6.QtCore import Qt, QTimer, Signal, QObject, QEvent, QItemSelectionModel
from PySide6.QtGui import QColor

from config.app_config import AppConfig, ComPortConfig, UdpEndpointConfig
from core.udp_manager import UdpManager, host_error, is_local_host, resolve_host

W = TypeVar("W", bound=QWidget)

PARITY_KEYS = ["N", "E", "O", "M", "S"]

# COM table columns
COM_ENABLED, COM_PORT, COM_BAUD, COM_PARITY, COM_STOP, COM_LABEL = range(6)
# UDP table columns
(UDP_ENABLED, UDP_HOST, UDP_PORT, UDP_LOCAL, UDP_SEND, UDP_RECV, UDP_LISTEN,
 UDP_LABEL) = range(8)

LOCAL_RECV_TIP = ("This endpoint is on this computer. To receive from it, set a\n"
                  "Listen Port different from the Remote Port; listening on the\n"
                  "Remote Port would share the ECDIS's port.")


class ConnectionsTab(QWidget):

    connections_changed = Signal()  # emitted after Apply Changes restarts the engine
    routing_changed = Signal()      # sentence outputs changed (Same-PC ECDIS setup)

    # Baud-rate detection runs on a worker thread; it reports back through
    # these signals, which Qt delivers on the UI thread (queued connection).
    _baud_detected = Signal(str, int)
    _baud_failed = Signal(str)

    def __init__(self, config: AppConfig, engine, parent=None):
        super().__init__(parent)
        self._config = config
        self._engine = engine
        self._pending = False
        self._baud_detected.connect(self._on_baud_detected)
        self._baud_failed.connect(self._on_baud_failed)
        self._setup_ui()
        self._load_from_config()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # --- COM Ports ---
        com_group = QGroupBox("COM Ports (USB-to-Serial)")
        com_layout = QVBoxLayout(com_group)

        self._com_table = QTableWidget(0, 6)
        self._com_table.setHorizontalHeaderLabels(
            ["Enabled", "Port", "Baud Rate", "Parity", "Stop Bits", "Label"]
        )
        self._com_table.horizontalHeader().setSectionResizeMode(
            COM_LABEL, QHeaderView.ResizeMode.Stretch
        )
        self._com_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        com_layout.addWidget(self._com_table)

        com_btn_row = QHBoxLayout()
        self._com_add_btn = QPushButton("+ Add COM Port")
        self._com_add_btn.clicked.connect(self._add_com_port)
        self._com_remove_btn = QPushButton("− Remove Selected")
        self._com_remove_btn.clicked.connect(self._remove_com_port)
        self._com_refresh_btn = QPushButton("↻ Refresh Ports")
        self._com_refresh_btn.clicked.connect(self._refresh_com_ports)
        self._com_detect_btn = QPushButton("🔍 Detect Baud Rate")
        self._com_detect_btn.setToolTip(
            "Auto-detect the baud rate of the selected COM port by\n"
            "listening for valid NMEA sentences at each common rate."
        )
        self._com_detect_btn.clicked.connect(self._detect_baud_rate)
        com_btn_row.addWidget(self._com_add_btn)
        com_btn_row.addWidget(self._com_remove_btn)
        com_btn_row.addWidget(self._com_refresh_btn)
        com_btn_row.addWidget(self._com_detect_btn)
        com_btn_row.addStretch()
        com_layout.addLayout(com_btn_row)
        layout.addWidget(com_group)

        # --- UDP Endpoints ---
        udp_group = QGroupBox("UDP Endpoints (Perle / Network)")
        udp_layout = QVBoxLayout(udp_group)

        self._udp_table = QTableWidget(0, 8)
        self._udp_table.setHorizontalHeaderLabels(
            ["Enabled", "Host / IP", "Remote Port", "Local Port", "Send", "Receive",
             "Listen Port", "Label"]
        )
        self._udp_table.horizontalHeader().setSectionResizeMode(
            UDP_HOST, QHeaderView.ResizeMode.Stretch
        )
        self._udp_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        udp_layout.addWidget(self._udp_table)

        udp_btn_row = QHBoxLayout()
        self._udp_add_btn = QPushButton("+ Add UDP Endpoint")
        self._udp_add_btn.clicked.connect(self._add_udp_endpoint)
        self._udp_remove_btn = QPushButton("− Remove Selected")
        self._udp_remove_btn.clicked.connect(self._remove_udp_endpoint)
        self._ecdis_btn = QPushButton("🖥 Same-PC ECDIS…")
        self._ecdis_btn.setToolTip(
            "Send to an ECDIS program running on this computer over the\n"
            "network loopback (127.0.0.1), with a check that it is listening.")
        self._ecdis_btn.clicked.connect(self._open_ecdis_setup)
        udp_btn_row.addWidget(self._udp_add_btn)
        udp_btn_row.addWidget(self._udp_remove_btn)
        udp_btn_row.addWidget(self._ecdis_btn)
        udp_btn_row.addStretch()
        udp_layout.addLayout(udp_btn_row)
        self._udp_warning = QLabel("")
        self._udp_warning.setWordWrap(True)
        self._udp_warning.setStyleSheet("color: #c0392b;")
        self._udp_warning.hide()
        udp_layout.addWidget(self._udp_warning)
        layout.addWidget(udp_group)

        # Apply / status row
        apply_row = QHBoxLayout()
        self._apply_btn = QPushButton("Apply Changes")
        self._apply_btn.setFixedHeight(36)
        self._apply_btn.clicked.connect(self._apply_changes)
        self._status_label = QLabel("")
        apply_row.addStretch()
        apply_row.addWidget(self._status_label)
        apply_row.addWidget(self._apply_btn)
        layout.addLayout(apply_row)

    # -----------------------------------------------------------------------
    # Table helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def _cell(table: QTableWidget, row: int, col: int, cls: type[W]) -> W:
        """Typed access to a cell widget created by _add_com_row/_add_udp_row."""
        return cast(W, table.cellWidget(row, col))

    def _place(self, table: QTableWidget, row: int, col: int, widget: QWidget) -> None:
        """Put a widget in a cell; clicking into it selects that row, and
        editing it marks the tab as having unapplied changes."""
        widget.installEventFilter(self)
        widget.setProperty("_conn_table", "com" if table is self._com_table else "udp")
        if isinstance(widget, QCheckBox):
            widget.toggled.connect(self._mark_pending)
        elif isinstance(widget, QComboBox):
            widget.currentTextChanged.connect(self._mark_pending)
        elif isinstance(widget, QLineEdit):
            widget.textEdited.connect(self._mark_pending)
        elif isinstance(widget, QSpinBox):
            widget.valueChanged.connect(self._mark_pending)
        table.setCellWidget(row, col, widget)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusIn and isinstance(obj, QWidget):
            which = obj.property("_conn_table")
            table = self._com_table if which == "com" else \
                self._udp_table if which == "udp" else None
            if table is not None:
                row = self._row_of(table, obj)
                if row >= 0:
                    self._highlight_row(table, row)
        return super().eventFilter(obj, event)

    @staticmethod
    def _highlight_row(table: QTableWidget, row: int) -> None:
        """Select a row WITHOUT changing the current cell.

        table.selectRow() moves the current index to column 0, and Qt then
        gives keyboard focus to that cell's widget (the Enabled checkbox),
        stealing focus from the field the user just clicked.
        """
        model = table.selectionModel()
        if model is None:
            return
        model.select(
            table.model().index(row, 0),
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )

    @staticmethod
    def _row_of(table: QTableWidget, widget: QWidget) -> int:
        for r in range(table.rowCount()):
            for c in range(table.columnCount()):
                if table.cellWidget(r, c) is widget:
                    return r
        return -1

    @staticmethod
    def _selected_rows(table: QTableWidget) -> List[int]:
        model = table.selectionModel()
        rows = {i.row() for i in model.selectedRows()} if model else set()
        if not rows and table.currentRow() >= 0 and table.rowCount():
            rows = {table.currentRow()}
        return sorted(rows)

    def _mark_pending(self, *_args) -> None:
        if not self._pending:
            self._pending = True
            self._status_label.setText("Changes not applied — press Apply Changes")

    def has_pending_changes(self) -> bool:
        return self._pending

    # -----------------------------------------------------------------------
    # COM port table
    # -----------------------------------------------------------------------

    def _load_from_config(self) -> None:
        self._com_table.setRowCount(0)
        for cp in self._config.com_ports:
            self._add_com_row(cp)

        self._udp_table.setRowCount(0)
        for udp in self._config.udp_endpoints:
            self._add_udp_row(udp)
        self._refresh_local_state()
        self._pending = False

    def _add_com_port(self) -> None:
        self._add_com_row(ComPortConfig())
        self._highlight_row(self._com_table, self._com_table.rowCount() - 1)
        self._mark_pending()

    def _add_com_row(self, cp: ComPortConfig) -> None:
        t = self._com_table
        row = t.rowCount()
        t.insertRow(row)

        enabled_cb = QCheckBox()
        enabled_cb.setChecked(cp.enabled)
        enabled_cb.setStyleSheet("margin-left: 10px;")
        self._place(t, row, COM_ENABLED, enabled_cb)

        available_ports = self._engine.available_com_ports()
        port_combo = QComboBox()
        port_combo.setEditable(True)
        port_combo.addItems(available_ports or ["COM1", "COM2", "COM3", "COM4"])
        port_combo.setCurrentText(cp.port)
        self._place(t, row, COM_PORT, port_combo)

        baud_combo = QComboBox()
        baud_combo.addItems(["4800", "9600", "19200", "38400", "57600", "115200"])
        baud_combo.setCurrentText(str(cp.baudrate))
        self._place(t, row, COM_BAUD, baud_combo)

        parity_combo = QComboBox()
        parity_combo.addItems(["N - None", "E - Even", "O - Odd", "M - Mark", "S - Space"])
        parity_combo.setCurrentIndex(
            PARITY_KEYS.index(cp.parity) if cp.parity in PARITY_KEYS else 0
        )
        self._place(t, row, COM_PARITY, parity_combo)

        stop_combo = QComboBox()
        stop_combo.addItems(["1", "1.5", "2"])
        stop_combo.setCurrentText(f"{cp.stopbits:g}")
        self._place(t, row, COM_STOP, stop_combo)

        self._place(t, row, COM_LABEL, QLineEdit(cp.label))

    def _remove_com_port(self) -> None:
        rows = self._selected_rows(self._com_table)
        if not rows:
            QMessageBox.information(
                self, "Remove COM Port",
                "Select a row first (click its row number or any field in it)."
            )
            return
        for row in reversed(rows):
            self._com_table.removeRow(row)
        self._mark_pending()

    def _refresh_com_ports(self) -> None:
        ports = self._engine.available_com_ports()
        for row in range(self._com_table.rowCount()):
            combo = self._cell(self._com_table, row, COM_PORT, QComboBox)
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(ports or ["COM1"])
            combo.setCurrentText(current)
            combo.blockSignals(False)

    def _detect_baud_rate(self) -> None:
        """Auto-detect baud rate for the selected COM row."""
        rows = self._selected_rows(self._com_table)
        if not rows:
            QMessageBox.information(self, "Detect Baud Rate",
                                    "Select a COM port row first.")
            return
        port_name = self._cell(self._com_table, rows[0], COM_PORT, QComboBox).currentText()
        if not port_name:
            return

        self._com_detect_btn.setEnabled(False)
        self._status_label.setText(f"Detecting {port_name}…")
        # Callbacks run on the detection thread; emitting a signal is the
        # thread-safe way to hand the result to the UI thread.
        self._engine.detect_com_baudrate(
            port_name, self._baud_detected.emit, self._baud_failed.emit
        )

    def _on_baud_detected(self, port: str, baud: int) -> None:
        for r in range(self._com_table.rowCount()):
            if self._cell(self._com_table, r, COM_PORT, QComboBox).currentText() == port:
                self._cell(self._com_table, r, COM_BAUD, QComboBox).setCurrentText(str(baud))
        self._com_detect_btn.setEnabled(True)
        self._flash_status(f"✓ {port} detected at {baud} baud — press Apply Changes")

    def _on_baud_failed(self, port: str) -> None:
        self._com_detect_btn.setEnabled(True)
        self._flash_status(f"✗ Could not detect baud rate for {port}")

    # -----------------------------------------------------------------------
    # UDP endpoint table
    # -----------------------------------------------------------------------

    def _add_udp_endpoint(self) -> None:
        self._add_udp_row(UdpEndpointConfig())
        self._highlight_row(self._udp_table, self._udp_table.rowCount() - 1)
        self._refresh_local_state()
        self._mark_pending()

    def _add_udp_row(self, udp: UdpEndpointConfig) -> None:
        t = self._udp_table
        row = t.rowCount()
        t.insertRow(row)

        enabled_cb = QCheckBox()
        enabled_cb.setChecked(udp.enabled)
        enabled_cb.setStyleSheet("margin-left: 10px;")
        self._place(t, row, UDP_ENABLED, enabled_cb)

        host_edit = QLineEdit(udp.host)
        host_edit.textChanged.connect(self._refresh_local_state)
        self._place(t, row, UDP_HOST, host_edit)

        port_spin = QSpinBox()
        port_spin.setRange(1, 65535)
        port_spin.setValue(udp.port)
        port_spin.valueChanged.connect(self._refresh_local_state)
        self._place(t, row, UDP_PORT, port_spin)

        local_port_spin = QSpinBox()
        local_port_spin.setRange(0, 65535)
        local_port_spin.setValue(udp.local_port)
        local_port_spin.setSpecialValueText("auto")  # 0 displays as "auto"
        local_port_spin.setToolTip(
            "Local source port for outgoing UDP packets.\n"
            "Set to match the remote port so Perle devices always see\n"
            "the same source port across restarts.\n"
            "0 = let the OS pick an ephemeral port.\n"
            "For a program on this PC, leave it on auto."
        )
        local_port_spin.valueChanged.connect(self._refresh_local_state)
        self._place(t, row, UDP_LOCAL, local_port_spin)

        send_cb = QCheckBox()
        send_cb.setChecked(udp.send)
        send_cb.setStyleSheet("margin-left: 10px;")
        self._place(t, row, UDP_SEND, send_cb)

        recv_cb = QCheckBox()
        recv_cb.setChecked(udp.receive)
        recv_cb.setStyleSheet("margin-left: 10px;")
        self._place(t, row, UDP_RECV, recv_cb)

        listen_spin = QSpinBox()
        listen_spin.setRange(0, 65535)
        listen_spin.setValue(udp.listen_port)
        listen_spin.setSpecialValueText("same")    # 0 = listen on the Remote Port
        listen_spin.setToolTip(
            "Port to receive on when Receive is ticked.\n"
            "'same' = the Remote Port (as in earlier versions).\n"
            "For a program on this PC, use a different port that it sends to.")
        listen_spin.valueChanged.connect(self._refresh_local_state)
        self._place(t, row, UDP_LISTEN, listen_spin)

        self._place(t, row, UDP_LABEL, QLineEdit(udp.label))

    def _remove_udp_endpoint(self) -> None:
        rows = self._selected_rows(self._udp_table)
        if not rows:
            QMessageBox.information(
                self, "Remove UDP Endpoint",
                "Select a row first (click its row number or any field in it)."
            )
            return
        for row in reversed(rows):
            self._udp_table.removeRow(row)
        self._mark_pending()

    # -----------------------------------------------------------------------
    # Apply
    # -----------------------------------------------------------------------

    def sync_to_config(self) -> None:
        """Copy the table contents into the config (no engine restart)."""
        c = self._com_table
        com_ports = []
        for row in range(c.rowCount()):
            com_ports.append(ComPortConfig(
                enabled=self._cell(c, row, COM_ENABLED, QCheckBox).isChecked(),
                port=self._cell(c, row, COM_PORT, QComboBox).currentText().strip(),
                baudrate=int(self._cell(c, row, COM_BAUD, QComboBox).currentText()),
                parity=PARITY_KEYS[self._cell(c, row, COM_PARITY, QComboBox).currentIndex()],
                stopbits=float(self._cell(c, row, COM_STOP, QComboBox).currentText()),
                label=self._cell(c, row, COM_LABEL, QLineEdit).text(),
            ))
        self._config.com_ports = com_ports

        u = self._udp_table
        udp_endpoints = []
        for row in range(u.rowCount()):
            udp_endpoints.append(UdpEndpointConfig(
                enabled=self._cell(u, row, UDP_ENABLED, QCheckBox).isChecked(),
                host=self._cell(u, row, UDP_HOST, QLineEdit).text().strip(),
                port=self._cell(u, row, UDP_PORT, QSpinBox).value(),
                local_port=self._cell(u, row, UDP_LOCAL, QSpinBox).value(),
                send=self._cell(u, row, UDP_SEND, QCheckBox).isChecked(),
                receive=self._cell(u, row, UDP_RECV, QCheckBox).isChecked(),
                listen_port=self._cell(u, row, UDP_LISTEN, QSpinBox).value(),
                label=self._cell(u, row, UDP_LABEL, QLineEdit).text(),
            ))
        self._config.udp_endpoints = udp_endpoints

    # -----------------------------------------------------------------------
    # Same-PC rules and setup
    # -----------------------------------------------------------------------

    def _refresh_local_state(self, *_args) -> None:
        """Lock Receive on same-PC endpoints unless a separate Listen Port is
        set, and warn about local ports that would clash with the ECDIS."""
        u = self._udp_table
        warnings = []
        for row in range(u.rowCount()):
            host = self._cell(u, row, UDP_HOST, QLineEdit).text().strip()
            port = self._cell(u, row, UDP_PORT, QSpinBox).value()
            local_port = self._cell(u, row, UDP_LOCAL, QSpinBox).value()
            listen = self._cell(u, row, UDP_LISTEN, QSpinBox).value()
            recv = self._cell(u, row, UDP_RECV, QCheckBox)
            host_edit = self._cell(u, row, UDP_HOST, QLineEdit)
            err = host_error(host)
            host_edit.setStyleSheet("background: #fdecea;" if err else "")
            host_edit.setToolTip(err or "")
            local = is_local_host(host) if not err else False
            unsafe_listen = local and listen in (0, port)
            recv.blockSignals(True)
            if unsafe_listen and recv.isChecked():
                recv.setChecked(False)
            recv.blockSignals(False)
            recv.setEnabled(not unsafe_listen)
            recv.setToolTip(LOCAL_RECV_TIP if local else "Receive NMEA from this endpoint")
            if local and local_port == port:
                warnings.append(f"Row {row + 1}: Local Port {local_port} equals the Remote "
                                f"Port on this PC; it will be ignored (set it to auto).")
            if local and listen == port:
                warnings.append(f"Row {row + 1}: Listen Port {listen} equals the Remote Port "
                                f"on this PC; choose a different port to receive.")
        self._udp_warning.setText("⚠ " + "\n⚠ ".join(warnings) if warnings else "")
        self._udp_warning.setVisible(bool(warnings))

    def _open_ecdis_setup(self) -> None:
        from PySide6.QtWidgets import QDialog
        from ui.dialogs.ecdis_setup_dialog import EcdisSetupDialog, DEFAULT_NMEA_PORT
        self.sync_to_config()
        local = [u for u in self._config.udp_endpoints if is_local_host(u.host) and u.send]
        nmea_port = local[0].port if local else DEFAULT_NMEA_PORT
        ais_port = None
        if local and self._config.ais.outputs:
            for u in local:
                eid = UdpManager.make_endpoint_id(u.host, u.port)
                if eid in self._config.ais.outputs and u.port != nmea_port:
                    ais_port = u.port
        dlg = EcdisSetupDialog(self, nmea_port, ais_port, self._engine.bound_udp_ports())
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.apply_ecdis_setup(*dlg.result_ports())

    def _ensure_local_endpoint(self, port: int, label: str) -> str:
        for u in self._config.udp_endpoints:
            if is_local_host(u.host) and u.port == port:
                u.enabled, u.send, u.receive = True, True, False
                if u.local_port == port:
                    u.local_port = 0
                if not u.label:
                    u.label = label
                return UdpManager.make_endpoint_id(u.host, u.port)
        self._config.udp_endpoints.append(UdpEndpointConfig(
            host="127.0.0.1", port=port, local_port=0, enabled=True,
            send=True, receive=False, label=label))
        return UdpManager.make_endpoint_id("127.0.0.1", port)

    def apply_ecdis_setup(self, nmea_port: int, ais_port: int | None) -> None:
        """
        Create/enable send-only loopback endpoints for an ECDIS on this PC,
        route every NMEA sentence to the NMEA port and AIS to the AIS port
        (or the NMEA port), then apply (restarts the engine).
        """
        self.sync_to_config()
        nmea_id = self._ensure_local_endpoint(nmea_port, "ECDIS NMEA (this PC)")
        ais_id = (self._ensure_local_endpoint(ais_port, "ECDIS AIS (this PC)")
                  if ais_port else nmea_id)

        for cfg in self._config.sentences:
            outs = [o for o in cfg.outputs if o != ais_id or ais_id == nmea_id]
            if nmea_id not in outs:
                outs.append(nmea_id)
            cfg.outputs = outs
        # AIS goes to exactly one ECDIS port on this PC (other outputs are kept)
        local_ids = {UdpManager.make_endpoint_id(u.host, u.port)
                     for u in self._config.udp_endpoints if is_local_host(u.host)}
        ais = self._config.ais
        ais.outputs = [o for o in ais.outputs if o not in local_ids] + [ais_id]

        self._load_from_config()
        self._apply_changes()
        self.routing_changed.emit()
        self._flash_status(f"✓ Sending to the ECDIS on this PC: NMEA UDP {nmea_port}"
                           + (f", AIS UDP {ais_port}" if ais_port else ""))

    def host_problems(self) -> List[str]:
        """Invalid or unresolvable hosts on enabled UDP rows (empty = all good)."""
        u = self._udp_table
        problems = []
        for row in range(u.rowCount()):
            if not self._cell(u, row, UDP_ENABLED, QCheckBox).isChecked():
                continue
            host = self._cell(u, row, UDP_HOST, QLineEdit).text().strip()
            _addr, err = resolve_host(host)
            if err:
                problems.append(f"Row {row + 1}: {err}")
        return problems

    def _apply_changes(self) -> None:
        """Read table values back into config and restart the engine."""
        problems = self.host_problems()
        if problems:
            QMessageBox.warning(
                self, "Check UDP Hosts",
                "These endpoints have an invalid host, so nothing was applied:\n\n"
                + "\n".join(problems)
                + "\n\nFix the highlighted Host / IP fields, or untick Enabled, "
                  "then press Apply Changes again.")
            self._flash_status("✗ Not applied: invalid host")
            return
        self.sync_to_config()

        self._engine.stop()
        self._engine.reload_config(self._config)
        self._engine.start()

        self._pending = False
        self._flash_status("✓ Applied")
        self.connections_changed.emit()

    def _flash_status(self, text: str) -> None:
        self._status_label.setText(text)
        QTimer.singleShot(3000, self._restore_status)

    def _restore_status(self) -> None:
        self._status_label.setText(
            "Changes not applied — press Apply Changes" if self._pending else ""
        )

    # -----------------------------------------------------------------------
    # Engine status slots
    # -----------------------------------------------------------------------

    def on_com_status_changed(self, port_name: str, status) -> None:
        color = QColor("#2ecc71") if status.connected else QColor("#e74c3c")
        for row in range(self._com_table.rowCount()):
            combo = self._com_table.cellWidget(row, COM_PORT)
            if isinstance(combo, QComboBox) and combo.currentText() == port_name:
                self._paint_row(self._com_table, row, color)

    def on_udp_status_changed(self, endpoint_id: str, status) -> None:
        color = QColor("#2ecc71") if status.active else QColor("#e74c3c")
        for row in range(self._udp_table.rowCount()):
            host = self._udp_table.cellWidget(row, UDP_HOST)
            port = self._udp_table.cellWidget(row, UDP_PORT)
            if isinstance(host, QLineEdit) and isinstance(port, QSpinBox):
                eid = UdpManager.make_endpoint_id(host.text(), port.value())
                if eid == endpoint_id:
                    self._paint_row(self._udp_table, row, color)

    @staticmethod
    def _paint_row(table: QTableWidget, row: int, color: QColor) -> None:
        for col in range(table.columnCount()):
            item = table.item(row, col)
            if item is None:
                item = QTableWidgetItem()
                table.setItem(row, col, item)
            item.setBackground(color)
