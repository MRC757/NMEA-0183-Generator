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
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, Signal, QPoint, QTimer
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QGroupBox, QPushButton, QLabel,
    QDoubleSpinBox, QComboBox, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QMenu, QMessageBox, QGridLayout, QSplitter, QFrame,
)

from config.app_config import AppConfig
from core.map_data import load_map, default_map_path
from core.ship_sim import (
    END_LOOP, END_REVERSE, END_STOP, FT_PER_M, FATHOMS_PER_M, ShipState,
    rhumb_bearing, rhumb_distance_nm,
)
from ui.widgets.map_view import MapView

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
        self.on_ship_state(self._engine.ship_sim.state)

    @property
    def _sim(self):
        return self._config.ship_sim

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
        panel.setMinimumWidth(300)
        panel.setMaximumWidth(420)
        side = QVBoxLayout(panel)
        side.setContentsMargins(4, 0, 0, 0)

        ship_group = QGroupBox("Ship")
        g = QGridLayout(ship_group)
        row = 0
        self._start_btn = QPushButton("▶ Start")
        self._start_btn.setCheckable(True)
        self._start_btn.clicked.connect(self._on_start_clicked)
        self._reset_btn = QPushButton("⟲ Reset")
        self._reset_btn.setToolTip("Return the ship to waypoint 1")
        self._reset_btn.clicked.connect(self._on_reset)
        g.addWidget(self._start_btn, row, 0)
        g.addWidget(self._reset_btn, row, 1)
        row += 1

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
                    "Click the map to add at least two waypoints first.")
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
        running = bool(state and state.running)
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
        chosen = menu.exec(pos)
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
