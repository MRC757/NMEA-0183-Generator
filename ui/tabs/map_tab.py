"""
ui/tabs/map_tab.py
Map tab: North America map, waypoint route, and the simulated ship.

Click the map to add waypoints; the ship sails the route at the set speed
with realistic turns. Sentences marked "Driven by ship simulator" (see the
Fields tab, or the "Send ship data" button here) report its position,
heading, speed and the global water depth. Time comes from the PC clock.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, Signal, QPoint, QTimer
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QGroupBox, QPushButton, QLabel,
    QDoubleSpinBox, QComboBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QMenu, QMessageBox, QGridLayout, QSplitter, QFrame,
    QTabWidget, QCheckBox, QListWidget, QListWidgetItem, QSpinBox, QDialog,
)

from config.app_config import AppConfig
from core.ais_sim import STATUS_UNDERWAY
from core.ais_crypto import HAS_CRYPTO, key_error
from core.udp_manager import UdpManager
from core.map_data import load_map, default_map_path
from core.ship_sim import (
    END_LOOP, END_REVERSE, END_STOP, FT_PER_M, FATHOMS_PER_M, ShipState,
    rhumb_bearing, rhumb_distance_nm,
)
from ui.widgets.map_view import MapView
from ui.dialogs.ais_contact_dialog import AisContactDialog

AIS_REDRAW_MS = 250    # map redraw interval for moving AIS contacts

STATUS_LABELS = {"underway": "Under way", "anchored": "At anchor", "moored": "Moored"}
STATUS_SHORT = {"underway": "Way", "anchored": "Anch", "moored": "Moor"}

END_CHOICES = [
    (END_REVERSE, "Reverse and sail back"),
    (END_LOOP, "Loop to waypoint 1"),
    (END_STOP, "Stop at last waypoint"),
]

SHIP_SENTENCES_HINT = "GGA, RMC, VTG, HDT, ROT, DPT, ZDA"


def _fmt_lat(lat: float) -> str:
    d = int(abs(lat))
    return f"{d:02d}° {(abs(lat) - d) * 60:06.3f}′ {'N' if lat >= 0 else 'S'}"


def _fmt_lon(lon: float) -> str:
    d = int(abs(lon))
    return f"{d:03d}° {(abs(lon) - d) * 60:06.3f}′ {'E' if lon >= 0 else 'W'}"


class MapTab(QWidget):

    # Ask the main window to set up the ship sentences on the Sentences tab
    ship_preset_requested = Signal()

    def __init__(self, config: AppConfig, engine, parent=None):
        super().__init__(parent)
        self._config = config
        self._engine = engine
        self._map_loaded = False
        self._updating_table = False
        self._setup_ui()
        self._load_settings()
        self._refresh_waypoints()
        self._engine.ship_state_changed.connect(self.on_ship_state)
        self._engine.ais_changed.connect(self._on_ais_changed)
        self.on_ship_state(self._engine.ship_sim.state)
        self.refresh_ais_outputs()
        self._ais_table_dirty = True
        self._ais_rows: List[int] = []
        self._ais_table_timer = QTimer(self)
        self._ais_table_timer.setInterval(1000)
        self._ais_table_timer.timeout.connect(self._refresh_ais_table)
        self._ais_table_timer.start()
        # AIS symbols move at 10 Hz but are redrawn at most ~4 times a second
        self._ais_redraw_pending = False
        self._ais_redraw_timer = QTimer(self)
        self._ais_redraw_timer.setInterval(AIS_REDRAW_MS)
        self._ais_redraw_timer.timeout.connect(self._redraw_ais_if_pending)
        self._ais_redraw_timer.start()
        self._on_ais_changed()

    @property
    def _sim(self):
        return self._config.ship_sim

    def _exec_menu(self, menu: QMenu, pos: QPoint):
        """Show a context menu and return the chosen action (tests replace this)."""
        return menu.exec(pos)

    # -----------------------------------------------------------------------
    # UI
    # -----------------------------------------------------------------------

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)

        # --- Map ---
        map_box = QWidget()
        map_layout = QVBoxLayout(map_box)
        map_layout.setContentsMargins(0, 0, 0, 0)
        self._view = MapView()
        self._view.map_clicked.connect(self._on_map_clicked)
        self._view.waypoint_moved.connect(self._on_waypoint_moved)
        self._view.waypoint_menu.connect(self._on_waypoint_menu)
        self._view.view_changed.connect(self._on_view_changed)
        self._view.cursor_moved.connect(self._on_cursor_moved)
        map_layout.addWidget(self._view, 1)

        bar = QHBoxLayout()
        self._hint = QLabel("Click the map to add waypoints · drag to pan · "
                            "scroll to zoom · drag a waypoint to move it")
        self._hint.setStyleSheet("color: gray;")
        bar.addWidget(self._hint, 1)
        self._cursor_label = QLabel("")
        self._cursor_label.setStyleSheet("font-family: monospace;")
        bar.addWidget(self._cursor_label)
        fit_btn = QPushButton("Whole map")
        fit_btn.clicked.connect(self._view.fit_all)
        bar.addWidget(fit_btn)
        self._center_btn = QPushButton("Center on ship")
        self._center_btn.clicked.connect(self._center_on_ship)
        bar.addWidget(self._center_btn)
        map_layout.addLayout(bar)
        note = QLabel("Base map: Natural Earth (public domain). Not for navigation.")
        note.setStyleSheet("color: gray; font-size: 10px;")
        map_layout.addWidget(note)
        splitter.addWidget(map_box)

        # --- Side panel ---
        panel = QWidget()
        panel.setMinimumWidth(320)
        panel.setMaximumWidth(460)
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(4, 0, 0, 0)
        # Start / Pause / Reset run the own ship and AIS contacts together
        self._sim_row = QHBoxLayout()
        outer.addLayout(self._sim_row)
        self._side_tabs = QTabWidget()
        outer.addWidget(self._side_tabs, 1)
        ship_page = QWidget()
        side = QVBoxLayout(ship_page)
        side.setContentsMargins(4, 4, 4, 4)
        self._side_tabs.addTab(ship_page, "Ship")

        ship_group = QGroupBox("Ship")
        g = QGridLayout(ship_group)
        row = 0
        self._start_btn = QPushButton("▶ Start")
        self._start_btn.setCheckable(True)
        self._start_btn.clicked.connect(self._on_start_clicked)
        self._reset_btn = QPushButton("⟲ Reset")
        self._start_btn.setToolTip("Start / pause the own ship and all AIS contacts")
        self._reset_btn.setToolTip("Own ship back to waypoint 1, AIS contacts back to "
                                   "their start positions")
        self._reset_btn.clicked.connect(self._on_reset)
        self._sim_row.addWidget(self._start_btn)
        self._sim_row.addWidget(self._reset_btn)

        g.addWidget(QLabel("Speed:"), row, 0)
        self._speed = QDoubleSpinBox()
        self._speed.setRange(0.0, 60.0)
        self._speed.setSingleStep(0.5)
        self._speed.setDecimals(1)
        self._speed.setSuffix(" kn")
        self._speed.valueChanged.connect(self._on_speed_changed)
        g.addWidget(self._speed, row, 1)
        row += 1

        g.addWidget(QLabel("Water depth:"), row, 0)
        depth_row = QHBoxLayout()
        self._depth = QDoubleSpinBox()
        self._depth.setRange(0.0, 11000.0)
        self._depth.setSingleStep(0.5)
        self._depth.setDecimals(1)
        self._depth.setSuffix(" m")
        self._depth.setToolTip("Depth reported by DPT / DBT / DBS / DBK.\n"
                               "Changes take effect immediately.")
        self._depth.valueChanged.connect(self._on_depth_changed)
        depth_row.addWidget(self._depth, 1)
        for delta in (-1.0, +1.0):
            b = QPushButton(f"{delta:+.0f}")
            b.setFixedWidth(34)
            b.setToolTip(f"{delta:+.0f} m")
            b.clicked.connect(lambda _=False, d=delta: self._depth.setValue(self._depth.value() + d))
            depth_row.addWidget(b)
        g.addLayout(depth_row, row, 1)
        row += 1
        self._depth_alt = QLabel("")
        self._depth_alt.setStyleSheet("color: gray;")
        g.addWidget(self._depth_alt, row, 1)
        row += 1

        g.addWidget(QLabel("End of route:"), row, 0)
        self._end = QComboBox()
        for key, label in END_CHOICES:
            self._end.addItem(label, key)
        self._end.currentIndexChanged.connect(self._on_end_changed)
        g.addWidget(self._end, row, 1)
        row += 1

        g.addWidget(QLabel("Max rate of turn:"), row, 0)
        self._turn = QDoubleSpinBox()
        self._turn.setRange(5.0, 720.0)
        self._turn.setSingleStep(5.0)
        self._turn.setDecimals(0)
        self._turn.setSuffix(" °/min")
        self._turn.setToolTip("Large ships: 20-40 °/min · small craft: 120+ °/min")
        self._turn.valueChanged.connect(self._on_turn_changed)
        g.addWidget(self._turn, row, 1)
        side.addWidget(ship_group)

        # Live readout
        live = QGroupBox("Live")
        lg = QGridLayout(live)
        self._live: dict = {}
        for i, (key, label) in enumerate([
                ("status", "Status"), ("lat", "Latitude"), ("lon", "Longitude"),
                ("hdg", "Heading"), ("sog", "Speed (SOG)"), ("rot", "Rate of turn"),
                ("depth", "Depth"), ("next", "Next waypoint")]):
            lg.addWidget(QLabel(label + ":"), i, 0)
            val = QLabel("—")
            val.setStyleSheet("font-family: monospace;")
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lg.addWidget(val, i, 1)
            self._live[key] = val
        side.addWidget(live)

        # Waypoints
        wp_group = QGroupBox("Waypoints")
        wl = QVBoxLayout(wp_group)
        self._wp_table = QTableWidget(0, 3)
        self._wp_table.setHorizontalHeaderLabels(["#", "Latitude °", "Longitude °"])
        self._wp_table.verticalHeader().setVisible(False)
        hh = self._wp_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._wp_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._wp_table.setToolTip("Edit latitude/longitude in decimal degrees "
                                  "(negative = S / W)")
        self._wp_table.itemChanged.connect(self._on_wp_item_changed)
        self._wp_table.itemDoubleClicked.connect(self._on_wp_double_clicked)
        wl.addWidget(self._wp_table)
        wbtn = QHBoxLayout()
        del_btn = QPushButton("− Delete selected")
        del_btn.clicked.connect(self._delete_selected)
        clear_btn = QPushButton("Clear all")
        clear_btn.clicked.connect(self._clear_waypoints)
        wbtn.addWidget(del_btn)
        wbtn.addWidget(clear_btn)
        wl.addLayout(wbtn)
        side.addWidget(wp_group, 1)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        side.addWidget(line)
        preset_btn = QPushButton("📡 Send ship data…")
        preset_btn.setToolTip(
            f"Enable {SHIP_SENTENCES_HINT} at 1 Hz on the Sentences tab,\n"
            "driven by this ship (time from the PC clock).")
        preset_btn.clicked.connect(self.ship_preset_requested.emit)
        side.addWidget(preset_btn)

        self._side_tabs.addTab(self._build_ais_page(), "AIS")

        splitter.addWidget(panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([900, 320])

    # -----------------------------------------------------------------------
    # Map loading (deferred until the tab is first shown)
    # -----------------------------------------------------------------------

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._map_loaded:
            self._map_loaded = True
            QTimer.singleShot(0, self._load_map)

    def _load_map(self) -> None:
        try:
            self._view.set_map(load_map(default_map_path()))
        except Exception as e:      # missing/corrupt resource: keep the tab usable
            self._hint.setText(f"Map data could not be loaded: {e}")
        self._view.set_view(self._sim.map_center_lat, self._sim.map_center_lon,
                            self._sim.map_zoom)
        # Prepare the detailed layer in the background so the first zoom-in is smooth
        QTimer.singleShot(250, lambda: self._view._build_lod(1))

    # -----------------------------------------------------------------------
    # Settings
    # -----------------------------------------------------------------------

    def _load_settings(self) -> None:
        for w in (self._speed, self._depth, self._end, self._turn):
            w.blockSignals(True)
        self._speed.setValue(self._sim.speed_kn)
        self._depth.setValue(self._sim.depth_m)
        idx = self._end.findData(self._sim.end_action)
        self._end.setCurrentIndex(idx if idx >= 0 else 0)
        self._turn.setValue(self._sim.turn_rate_dpm)
        for w in (self._speed, self._depth, self._end, self._turn):
            w.blockSignals(False)
        self._update_depth_alt()

    def _on_speed_changed(self, value: float) -> None:
        self._sim.speed_kn = value
        self._engine.ship_settings_changed()

    def _on_depth_changed(self, value: float) -> None:
        self._sim.depth_m = value
        self._update_depth_alt()
        self._engine.ship_settings_changed()

    def _update_depth_alt(self) -> None:
        d = self._sim.depth_m
        self._depth_alt.setText(f"= {d * FT_PER_M:.1f} ft · {d * FATHOMS_PER_M:.1f} fathoms")

    def _on_end_changed(self, _index: int) -> None:
        self._sim.end_action = self._end.currentData() or END_REVERSE
        self._engine.ship_settings_changed()

    def _on_turn_changed(self, value: float) -> None:
        self._sim.turn_rate_dpm = value
        self._engine.ship_settings_changed()

    def _on_view_changed(self) -> None:
        if not self._view.has_map():
            return
        lat, lon = self._view.view_center()
        self._sim.map_center_lat = round(lat, 5)
        self._sim.map_center_lon = round(lon, 5)
        self._sim.map_zoom = round(self._view.zoom_level(), 2)

    def _on_cursor_moved(self, lat: float, lon: float) -> None:
        self._cursor_label.setText(f"{_fmt_lat(lat)}  {_fmt_lon(lon)}")

    # -----------------------------------------------------------------------
    # Ship control
    # -----------------------------------------------------------------------

    def _on_start_clicked(self, checked: bool) -> None:
        if checked:
            if not self._engine.ship_start():
                self._start_btn.setChecked(False)
                QMessageBox.information(
                    self, "Ship Simulator",
                    "Click the map to add at least two waypoints, or add an "
                    "AIS contact on the AIS tab, first.")
        else:
            self._engine.ship_pause()

    def _on_reset(self) -> None:
        self._engine.ship_reset()
        self._view.clear_trail()

    def _center_on_ship(self) -> None:
        st = self._engine.ship_sim.state
        if st:
            self._view.center_on(st.lat, st.lon)

    def on_ship_state(self, state: Optional[ShipState]) -> None:
        wps = self._waypoints()
        target = None
        if state and 0 <= state.active_index < len(wps):
            target = wps[state.active_index]
        self._view.set_ship(state, target)
        self._start_btn.blockSignals(True)
        running = self._engine.sim_running
        self._start_btn.setChecked(running)
        self._start_btn.setText("⏸ Pause" if running else "▶ Start")
        self._start_btn.blockSignals(False)
        self._center_btn.setEnabled(state is not None)

        if state is None:
            for v in self._live.values():
                v.setText("—")
            self._live["status"].setText("Add waypoints on the map")
            return
        if state.finished:
            status = "Stopped at end of route"
        elif state.running:
            status = "Under way" + (" (reversed)" if state.direction < 0 else "")
        else:
            status = "Paused" if not self._engine.ship_sim.fresh else "Ready"
        self._live["status"].setText(status)
        self._live["lat"].setText(_fmt_lat(state.lat))
        self._live["lon"].setText(_fmt_lon(state.lon))
        self._live["hdg"].setText(f"{state.heading:05.1f}° T")
        self._live["sog"].setText(f"{state.sog:.1f} kn")
        side = "stbd" if state.rot > 0.05 else "port" if state.rot < -0.05 else ""
        self._live["rot"].setText(f"{abs(state.rot):.1f} °/min {side}".strip())
        self._live["depth"].setText(f"{state.depth_m:.1f} m")
        if target and not state.finished:
            dist = rhumb_distance_nm(state.lat, state.lon, *target)
            brg = rhumb_bearing(state.lat, state.lon, *target)
            self._live["next"].setText(f"WP {state.active_index + 1}: {dist:.2f} NM @ {brg:05.1f}°")
        else:
            self._live["next"].setText("—")

    # -----------------------------------------------------------------------
    # Waypoints
    # -----------------------------------------------------------------------

    def _waypoints(self) -> List[Tuple[float, float]]:
        return [(w["lat"], w["lon"]) for w in self._sim.waypoints]

    def _route_changed(self) -> None:
        self._refresh_waypoints()
        self._engine.ship_route_changed()
        if self._engine.ship_sim.fresh:
            self._view.clear_trail()

    def _refresh_waypoints(self) -> None:
        wps = self._waypoints()
        self._view.set_waypoints(wps)
        self._updating_table = True
        self._wp_table.setRowCount(len(wps))
        for r, (lat, lon) in enumerate(wps):
            num = QTableWidgetItem(str(r + 1))
            num.setFlags(num.flags() & ~Qt.ItemFlag.ItemIsEditable)
            num.setToolTip("Double-click to center the map here")
            self._wp_table.setItem(r, 0, num)
            self._wp_table.setItem(r, 1, QTableWidgetItem(f"{lat:.5f}"))
            self._wp_table.setItem(r, 2, QTableWidgetItem(f"{lon:.5f}"))
        self._updating_table = False

    def _on_map_clicked(self, lat: float, lon: float) -> None:
        self._sim.waypoints.append({"lat": round(lat, 6), "lon": round(lon, 6)})
        self._route_changed()

    def _on_waypoint_moved(self, index: int, lat: float, lon: float) -> None:
        if 0 <= index < len(self._sim.waypoints):
            self._sim.waypoints[index] = {"lat": round(lat, 6), "lon": round(lon, 6)}
            self._route_changed()

    def _on_waypoint_menu(self, index: int, pos: QPoint) -> None:
        menu = QMenu(self)
        delete = menu.addAction(f"Delete waypoint {index + 1}")
        insert = None
        if index < len(self._sim.waypoints) - 1:
            insert = menu.addAction(f"Insert waypoint after {index + 1}")
        chosen = self._exec_menu(menu, pos)
        if chosen is delete:
            del self._sim.waypoints[index]
            self._route_changed()
        elif insert is not None and chosen is insert:
            a, b = self._sim.waypoints[index], self._sim.waypoints[index + 1]
            mid = {"lat": round((a["lat"] + b["lat"]) / 2, 6),
                   "lon": round((a["lon"] + b["lon"]) / 2, 6)}
            self._sim.waypoints.insert(index + 1, mid)
            self._route_changed()

    def _on_wp_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table or item.column() not in (1, 2):
            return
        r = item.row()
        if not (0 <= r < len(self._sim.waypoints)):
            return
        key, limit = ("lat", 85.0) if item.column() == 1 else ("lon", 180.0)
        try:
            value = float(item.text().strip())
            if not -limit <= value <= limit:
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "Waypoint",
                                f"Enter {('latitude', 'longitude')[item.column() - 1]} "
                                f"in decimal degrees between -{limit:g} and {limit:g}.")
            self._refresh_waypoints()
            return
        self._sim.waypoints[r] = {**self._sim.waypoints[r], key: round(value, 6)}
        self._route_changed()

    def _on_wp_double_clicked(self, item: QTableWidgetItem) -> None:
        if item.column() == 0:
            lat, lon = self._waypoints()[item.row()]
            self._view.center_on(lat, lon)

    def _delete_selected(self) -> None:
        model = self._wp_table.selectionModel()
        rows = sorted({i.row() for i in model.selectedRows()} if model else set(), reverse=True)
        if not rows:
            return
        for r in rows:
            if 0 <= r < len(self._sim.waypoints):
                del self._sim.waypoints[r]
        self._route_changed()

    def _clear_waypoints(self) -> None:
        if not self._sim.waypoints:
            return
        if QMessageBox.question(self, "Clear Waypoints",
                                f"Delete all {len(self._sim.waypoints)} waypoints?") \
                != QMessageBox.StandardButton.Yes:
            return
        self._engine.ship_reset()
        self._sim.waypoints.clear()
        self._route_changed()

    # -----------------------------------------------------------------------
    # Theme
    # -----------------------------------------------------------------------

    def apply_theme(self, theme: str) -> None:
        self._view.apply_theme(theme)
        self._on_ais_changed()

    # -----------------------------------------------------------------------
    # AIS page
    # -----------------------------------------------------------------------

    @property
    def _ais(self):
        return self._config.ais

    def _build_ais_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 4, 4, 4)

        tx = QGroupBox("Transmit")
        tl = QVBoxLayout(tx)
        self._ais_enable = QCheckBox("Send AIS (!AIVDM) to:")
        self._ais_enable.setChecked(self._ais.enabled)
        self._ais_enable.toggled.connect(self._on_ais_enable)
        tl.addWidget(self._ais_enable)
        self._ais_outputs = QListWidget()
        self._ais_outputs.setMaximumHeight(70)
        self._ais_outputs.itemChanged.connect(self._on_ais_output_changed)
        tl.addWidget(self._ais_outputs)
        self._ais_tx_status = QLabel("")
        self._ais_tx_status.setWordWrap(True)
        self._ais_tx_status.setStyleSheet("color: gray;")
        tl.addWidget(self._ais_tx_status)
        lay.addWidget(tx)

        contacts = QGroupBox("Contacts")
        cl = QVBoxLayout(contacts)
        self._ais_table = QTableWidget(0, 5)
        self._ais_table.setHorizontalHeaderLabels(["Name", "Status", "SOG", "NM", "Brg"])
        self._ais_table.verticalHeader().setVisible(False)
        self._ais_table.setWordWrap(False)
        self._ais_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._ais_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hh = self._ais_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 5):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self._ais_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._ais_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._ais_table.itemSelectionChanged.connect(self._on_ais_selection)
        self._ais_table.cellDoubleClicked.connect(lambda r, _c: self._center_on_ais_row(r))
        self._ais_table.setToolTip("Double-click to center the map on a contact.\n"
                                   "Range/bearing are from the own ship.")
        cl.addWidget(self._ais_table)
        row = QHBoxLayout()
        add_btn = QPushButton("+ Add…")
        add_btn.setToolTip("Add a contact at the map center (or right-click the map)")
        add_btn.clicked.connect(self._ais_add_at_view_center)
        edit_btn = QPushButton("Edit…")
        edit_btn.clicked.connect(self._ais_edit_selected)
        del_btn = QPushButton("Delete")
        del_btn.clicked.connect(self._ais_delete_selected)
        clear_btn = QPushButton("Clear all")
        clear_btn.clicked.connect(self._ais_clear_all)
        for b in (add_btn, edit_btn, del_btn, clear_btn):
            row.addWidget(b)
        cl.addLayout(row)
        keys_row = QHBoxLayout()
        keys_btn = QPushButton("🔑 Keys…")
        keys_btn.setToolTip("AES-128 keys for encrypted (USCG EAIS) contacts")
        keys_btn.clicked.connect(self._ais_edit_keys)
        keys_row.addWidget(keys_btn)
        text_btn = QPushButton("✉ Text…")
        text_btn.setToolTip("Send a USCG EAIS encrypted text message (FID 55) from an\n"
                            "encrypted contact, broadcast or to an MMSI")
        text_btn.clicked.connect(self._ais_send_text)
        keys_row.addWidget(text_btn)
        tp_btn = QPushButton("📡 Transponder…")
        tp_btn.setToolTip("What the generator answers when the ECDIS queries it as its\n"
                          "EAIS transponder (ACA, SSD, VSD, $PUCG,STEDS)")
        tp_btn.clicked.connect(self._ais_edit_transponder)
        keys_row.addWidget(tp_btn)
        self._ais_text_dlg = None
        self._ais_enc_status = QLabel("")
        self._ais_enc_status.setWordWrap(True)
        keys_row.addStretch()
        cl.addLayout(keys_row)
        cl.addWidget(self._ais_enc_status)
        lay.addWidget(contacts, 1)

        rnd = QGroupBox("Random traffic")
        rl = QHBoxLayout(rnd)
        rl.addWidget(QLabel("Add"))
        self._ais_count = QSpinBox()
        self._ais_count.setRange(1, 200)
        self._ais_count.setValue(max(1, min(200, int(self._ais.random_count))))
        rl.addWidget(self._ais_count)
        rl.addWidget(QLabel(f"within {self._ais.random_range_nm:g} NM"))
        add_rnd = QPushButton("Add random")
        add_rnd.setToolTip(
            "Random contacts on water within range of the own ship (or the map\n"
            "center if there is no route). A random contact that sails out of\n"
            "range is replaced by a new one inside it.")
        add_rnd.clicked.connect(self._ais_add_random)
        rl.addWidget(add_rnd)
        rem_rnd = QPushButton("Remove random")
        rem_rnd.clicked.connect(self._ais_remove_random)
        rl.addWidget(rem_rnd)
        lay.addWidget(rnd)
        enc_row = QHBoxLayout()
        enc_row.addWidget(QLabel("Encrypted:"))
        self._ais_enc_pct = QSpinBox()
        self._ais_enc_pct.setRange(0, 100)
        self._ais_enc_pct.setSuffix(" %")
        self._ais_enc_pct.setValue(max(0, min(100, int(self._ais.random_encrypted_pct))))
        self._ais_enc_pct.setToolTip("Share of new random contacts sent encrypted "
                                     "(USCG EAIS) with the first enabled key")
        self._ais_enc_pct.valueChanged.connect(
            lambda v: setattr(self._ais, "random_encrypted_pct", int(v)))
        enc_row.addWidget(self._ais_enc_pct)
        enc_row.addWidget(QLabel("of new random contacts"))
        enc_row.addStretch()
        lay.insertLayout(lay.indexOf(rnd) + 1, enc_row)

        hint = QLabel("Right-click the map to add a contact there · drag a contact "
                      "to move its start position · right-click a contact to edit it. "
                      "Start / Pause / Reset above move contacts with the own ship.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        lay.addWidget(hint)

        self._view.map_menu.connect(self._on_map_menu)
        self._view.ais_menu.connect(self._on_ais_menu)
        self._view.ais_moved.connect(self._on_ais_moved)
        self._view.ais_activated.connect(self._ais_edit)
        return page

    # --- outputs ------------------------------------------------------------------

    def refresh_ais_outputs(self) -> None:
        """Rebuild the output list (call after Connections are applied)."""
        self._ais_outputs.blockSignals(True)
        self._ais_outputs.clear()
        options = [(f"COM: {cp.label or cp.port}", cp.port) for cp in self._config.com_ports]
        options += [(f"UDP: {u.label or f'{u.host}:{u.port}'}",
                     UdpManager.make_endpoint_id(u.host, u.port))
                    for u in self._config.udp_endpoints]
        for label, oid in options:
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, oid)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if oid in self._ais.outputs
                               else Qt.CheckState.Unchecked)
            self._ais_outputs.addItem(item)
        if not options:
            self._ais_outputs.addItem("(add a COM port or UDP endpoint on the Connections tab)")
        self._ais_outputs.blockSignals(False)
        self._update_ais_tx_status()

    def _on_ais_output_changed(self, item: QListWidgetItem) -> None:
        oid = item.data(Qt.ItemDataRole.UserRole)
        if not oid:
            return
        outs = [o for o in self._ais.outputs if o != oid]
        if item.checkState() == Qt.CheckState.Checked:
            outs.append(oid)
        self._ais.outputs = outs
        self._update_ais_tx_status()

    def _on_ais_enable(self, checked: bool) -> None:
        self._ais.enabled = checked
        self._update_ais_tx_status()

    def _update_ais_tx_status(self) -> None:
        n = len(self._ais.outputs)
        if not self._ais.enabled:
            text = "AIS output is off."
        elif n == 0:
            text = "Tick at least one output."
        else:
            text = (f"Sending to {n} output{'s' if n != 1 else ''} while the engine "
                    "runs (realistic ITU-R M.1371 report rates).")
        self._ais_tx_status.setText(text)
        self._update_ais_enc_status()

    def _update_ais_enc_status(self) -> None:
        if not hasattr(self, "_ais_enc_status"):
            return
        enc = [t for t in self._ais.targets if t.encrypted]
        usable = [k for k in self._ais.keys if k.enabled and not key_error(k.key_hex)]
        problem = self._engine.ais.encryption_problem
        if enc and not HAS_CRYPTO:
            text, warn = "⚠ 'cryptography' library missing: encrypted contacts aren't sent", True
        elif enc and not usable:
            text, warn = "⚠ No enabled key: encrypted contacts aren't sent", True
        elif problem:
            text, warn = "⚠ " + problem, True
        elif enc:
            text, warn = (f"🔒 {len(enc)} encrypted contact{'s' if len(enc) != 1 else ''} · "
                          f"{len(usable)} key{'s' if len(usable) != 1 else ''} enabled"), False
        else:
            text, warn = f"{len(usable)} key{'s' if len(usable) != 1 else ''} enabled", False
        self._ais_enc_status.setText(text)
        self._ais_enc_status.setStyleSheet("color: #c0392b;" if warn else "color: gray;")

    # --- map updates --------------------------------------------------------------

    def _contact_views(self):
        return [SimpleNamespace(mmsi=c.mmsi, lat=c.lat, lon=c.lon, cog=c.cfg.cog,
                                sog=c.cfg.sog, status=c.cfg.status,
                                ais_class=c.cfg.ais_class, name=c.cfg.name,
                                encrypted=c.cfg.encrypted)
                for c in self._engine.ais.contacts]

    def _on_ais_changed(self) -> None:
        mmsis = [t.mmsi for t in self._ais.targets]
        if mmsis != self._ais_rows:
            # Contacts added / removed / replaced: show it immediately
            self._ais_redraw_pending = False
            self._view.set_ais(self._contact_views())
            self._ais_table_dirty = True
            self._refresh_ais_table()
            if self._ais_text_dlg is not None and self._ais_text_dlg.isVisible():
                self._ais_text_dlg.refresh()
        else:
            self._ais_redraw_pending = True     # just moved: next redraw tick

    def _redraw_ais_if_pending(self) -> None:
        if self._ais_redraw_pending:
            self._ais_redraw_pending = False
            self._view.set_ais(self._contact_views())

    def _refresh_ais_table(self) -> None:
        if not self.isVisible() and not self._ais_table_dirty:
            return
        contacts = self._engine.ais.contacts
        own = self._engine.ship_sim.state
        selected = self._selected_ais_mmsi()
        self._ais_rows = [c.mmsi for c in contacts]
        self._ais_table.blockSignals(True)
        self._ais_table.setRowCount(len(contacts))
        for r, c in enumerate(contacts):
            t = c.cfg
            rng = brg = ""
            if own is not None:
                rng = f"{rhumb_distance_nm(own.lat, own.lon, c.lat, c.lon):.1f}"
                brg = f"{rhumb_bearing(own.lat, own.lon, c.lat, c.lon):03.0f}°"
            values = [
                ("🔒 " if t.encrypted else "") + (t.name or str(t.mmsi)),
                f"{STATUS_SHORT.get(t.status, t.status)} {t.ais_class}",
                f"{t.sog:.1f}" if t.status == STATUS_UNDERWAY else "0.0",
                rng, brg,
            ]
            tip = (f"{t.name or '(no name)'}\nMMSI {t.mmsi} · Class {t.ais_class} · "
                   f"{STATUS_LABELS.get(t.status, t.status)}"
                   + ("\nRandom contact (replaced if it leaves the area)" if t.random else "")
                   + (f"\nEncrypted (USCG EAIS) with key: "
                      f"{(self._engine.ais.key_for(t).name if self._engine.ais.key_for(t) else 'none available')}"
                      if t.encrypted else ""))
            for col, v in enumerate(values):
                item = self._ais_table.item(r, col)
                if item is None:
                    item = QTableWidgetItem()
                    self._ais_table.setItem(r, col, item)
                item.setText(v)
                item.setToolTip(tip)
            if c.mmsi == selected:
                self._ais_table.selectRow(r)
        self._ais_table.blockSignals(False)
        self._ais_table_dirty = False
        self._update_ais_enc_status()

    def _selected_ais_mmsi(self) -> Optional[int]:
        model = self._ais_table.selectionModel()
        rows = [i.row() for i in model.selectedRows()] if model else []
        if rows and rows[0] < len(self._ais_rows):
            return self._ais_rows[rows[0]]
        return None

    def _on_ais_selection(self) -> None:
        self._view.select_ais(self._selected_ais_mmsi())
        self._view.set_ais(self._contact_views())

    def _center_on_ais_row(self, row: int) -> None:
        if 0 <= row < len(self._ais_rows):
            c = self._engine.ais.contact(self._ais_rows[row])
            if c:
                self._view.center_on(c.lat, c.lon)

    # --- add / edit / delete ------------------------------------------------------

    def _target(self, mmsi: int):
        return next((t for t in self._ais.targets if t.mmsi == mmsi), None)

    def _on_map_menu(self, lat: float, lon: float, pos: QPoint) -> None:
        menu = QMenu(self)
        add_ais = menu.addAction("Add AIS contact here…")
        add_wp = menu.addAction("Add waypoint here")
        chosen = self._exec_menu(menu, pos)
        if chosen is add_ais:
            self._ais_add(lat, lon)
        elif chosen is add_wp:
            self._on_map_clicked(lat, lon)

    def _ais_add_at_view_center(self) -> None:
        lat, lon = self._view.view_center() if self._view.has_map() else (
            self._sim.map_center_lat, self._sim.map_center_lon)
        self._ais_add(lat, lon)

    def _ais_add(self, lat: float, lon: float) -> None:
        dlg = AisContactDialog(self, lat=lat, lon=lon, mmsi=self._engine.ais.next_mmsi(),
                               used_mmsis=[t.mmsi for t in self._ais.targets],
                               keys=self._ais.keys)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        t = dlg.result_target()
        self._ais.targets.append(t)
        self._engine.ais_contacts_changed(t.mmsi)
        self._side_tabs.setCurrentIndex(1)

    def _ais_edit(self, mmsi: int) -> None:
        old = self._target(mmsi)
        if old is None:
            return
        dlg = AisContactDialog(self, target=old,
                               used_mmsis=[t.mmsi for t in self._ais.targets],
                               keys=self._ais.keys)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new = dlg.result_target()
        self._ais.targets[self._ais.targets.index(old)] = new
        self._engine.ais_contacts_changed(new.mmsi)

    def _ais_edit_selected(self) -> None:
        mmsi = self._selected_ais_mmsi()
        if mmsi is not None:
            self._ais_edit(mmsi)

    def _ais_delete(self, mmsi: int) -> None:
        t = self._target(mmsi)
        if t is not None:
            self._ais.targets.remove(t)
            self._engine.ais_contacts_changed()

    def _ais_delete_selected(self) -> None:
        mmsi = self._selected_ais_mmsi()
        if mmsi is not None:
            self._ais_delete(mmsi)

    def _ais_clear_all(self) -> None:
        if not self._ais.targets:
            return
        if QMessageBox.question(self, "Clear AIS Contacts",
                                f"Delete all {len(self._ais.targets)} AIS contacts?") \
                != QMessageBox.StandardButton.Yes:
            return
        self._ais.targets.clear()
        self._engine.ais_contacts_changed()

    def _on_ais_menu(self, mmsi: int, pos: QPoint) -> None:
        t = self._target(mmsi)
        if t is None:
            return
        menu = QMenu(self)
        title = menu.addAction(f"{t.name or '(no name)'} — {t.mmsi}")
        title.setEnabled(False)
        menu.addSeparator()
        edit = menu.addAction("Edit…")
        delete = menu.addAction("Delete")
        chosen = self._exec_menu(menu, pos)
        if chosen is edit:
            self._ais_edit(mmsi)
        elif chosen is delete:
            self._ais_delete(mmsi)

    def _on_ais_moved(self, mmsi: int, lat: float, lon: float) -> None:
        t = self._target(mmsi)
        if t is None:
            return
        t.lat, t.lon = round(lat, 6), round(lon, 6)
        self._engine.ais_contacts_changed(mmsi, reposition=True)


    def _ais_send_text(self) -> None:
        from ui.dialogs.eais_text_dialog import EaisTextDialog
        if self._ais_text_dlg is None:
            self._ais_text_dlg = EaisTextDialog(self, self._engine, self._config)
        self._ais_text_dlg._config = self._config
        self._ais_text_dlg.refresh()
        self._ais_text_dlg.show()
        self._ais_text_dlg.raise_()
        self._ais_text_dlg.activateWindow()

    def _ais_edit_transponder(self) -> None:
        from ui.dialogs.transponder_dialog import TransponderDialog
        dlg = TransponderDialog(self, self._config.transponder)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._config.transponder = dlg.result_config()

    def _ais_edit_keys(self) -> None:
        from ui.dialogs.ais_keys_dialog import AisKeysDialog
        dlg = AisKeysDialog(self, self._ais.keys)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._ais.keys = dlg.result_keys()
        # Encrypted contacts resend their static data with the new key
        for t in self._ais.targets:
            if t.encrypted:
                self._engine.ais.contact_changed(t.mmsi, reposition=False)
        self._engine.ais_contacts_changed()
        self._ais_table_dirty = True
        self._refresh_ais_table()

    def _ais_add_random(self) -> None:
        n = self._ais_count.value()
        self._ais.random_count = n
        fallback = self._view.view_center() if self._view.has_map() else (
            self._sim.map_center_lat, self._sim.map_center_lon)
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            added = self._engine.ais_add_random(n, fallback)
        finally:
            QApplication.restoreOverrideCursor()
        if added < n:
            QMessageBox.information(
                self, "Random AIS Traffic",
                f"Added {added} of {n} contacts: there isn't enough open water "
                f"within {self._ais.random_range_nm:g} NM to place the rest.")
        self._side_tabs.setCurrentIndex(1)

    def _ais_remove_random(self) -> None:
        self._engine.ais_remove_random()
