"""
core/engine.py
The central NMEA engine.
Owns the scheduler, COM manager, and UDP manager.
Bridges background threads to the Qt UI via signals.
"""

import time
from datetime import datetime, timezone

from PySide6.QtCore import QObject, Signal, QTimer
from typing import List

from config.app_config import AppConfig, NmeaSentenceConfig
from core.com_port_manager import ComPortManager, PortStatus
from core.udp_manager import UdpManager, UdpStatus
from core.scheduler import Scheduler, ScheduledSentence
from core.nmea_parser import build_sentence, build_custom_sentence, parse_sentence, parse_fields
from core.nmea_sentences import SENTENCE_LOOKUP
from core.nmea_time import apply_system_time
from core.ship_sim import ShipSimulator, apply_ship_state, POSITION_SENTENCES
from core.ais_sim import AisTraffic
from core import gnss_sim, transponder
from core.session_log import SessionLog
from core.water_mask import default_water_mask

SHIP_TICK_MS = 100   # simulation clock: own ship + AIS motion (10 Hz)
AIS_TICK_MS = 200    # how often due AIS messages are checked/sent


def _nmea_degrees(value: str, hemisphere: str):
    """NMEA ddmm.mmmm / dddmm.mmmm + N/S/E/W -> signed degrees, or None."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    deg = int(v // 100) + (v % 100) / 60.0
    return -deg if (hemisphere or "").upper() in ("S", "W") else deg


def _water_function():
    mask = default_water_mask()
    return mask.is_water if mask else None


class NmeaEngine(QObject):
    """
    Central controller. All I/O threads post data back here via Qt signals,
    which guarantees safe delivery to the UI on the main thread.
    """

    # Emitted when a sentence is sent (output_id, raw)
    sentence_sent = Signal(str, str)

    # Emitted when a sentence is received (source_id, raw)
    sentence_received = Signal(str, str)

    # Emitted when a sentence is parsed (source_id, sentence_id, parsed_dict)
    sentence_parsed = Signal(str, str, dict)

    # Emitted on any I/O error (source_id, message)
    error_occurred = Signal(str, str)

    # Emitted when a COM port status changes
    com_status_changed = Signal(str, object)

    # Emitted when a UDP endpoint status changes
    udp_status_changed = Signal(str, object)

    # Emitted when the simulated ship moves or changes (ShipState or None)
    ship_state_changed = Signal(object)

    # Emitted when AIS contacts move, or are added / edited / removed
    ais_changed = Signal()

    # Emitted when a connected ECDIS changed the emulated transponder's settings
    transponder_changed = Signal()

    # Record to file started, stopped or failed
    recording_changed = Signal()

    def __init__(self, config: AppConfig, parent=None):
        super().__init__(parent)
        self._config = config
        self._running = False

        self._com = ComPortManager(
            on_data_received=self._on_com_received,
            on_error=self._on_error,
            on_status_change=self._on_com_status,
        )

        self._udp = UdpManager(
            on_data_received=self._on_udp_received,
            on_error=self._on_error,
            on_status_change=self._on_udp_status,
        )

        self._scheduler = Scheduler(dispatch=self._dispatch)

        # Simulated ship (Map tab). Runs independently of the I/O engine so
        # Apply Changes / Start / Stop on connections don't affect it.
        self.ship_sim = ShipSimulator(config.ship_sim)
        self._ship_timer = QTimer(self)
        self._ship_timer.setInterval(SHIP_TICK_MS)
        self._ship_timer.timeout.connect(self._on_ship_tick)
        self._ship_last_tick = 0.0
        self._sim_running = False   # one clock for own ship and AIS contacts

        # Simulated AIS traffic (Map tab, AIS panel)
        self.ais = AisTraffic(config.ais, water_factory=_water_function)
        self._ais_center = None     # where random traffic was last generated
        self._ais_timer = QTimer(self)
        self._ais_timer.setInterval(AIS_TICK_MS)
        self._ais_timer.timeout.connect(self._on_ais_tick)
        self._ais_timer.start()

        # Record to file (Monitor tab): every sentence sent and received,
        # with UTC timestamps, whatever the Monitor's filters show
        self.recorder = SessionLog()
        self.error_occurred.connect(lambda src, msg: self.recorder.write("ERROR", src, msg))
        self.sentence_parsed.connect(self._record_parsed)
        self._record_timer = QTimer(self)
        self._record_timer.setInterval(1000)
        self._record_timer.timeout.connect(self._flush_recording)
        self._record_timer.start()

        # Emulated EAIS transponder: answer the ECDIS's queries. Received
        # sentences arrive on I/O threads; this connection queues them to
        # the main thread.
        self.sentence_received.connect(self._answer_as_transponder)
        self._reply_warned = set()
        # Own-ship !AIVDO reports (see _own_ship_vdo)
        self._vdo_next_pos = 0.0
        self._vdo_next_static = 0.0
        self._vdo_static_sig = None
        self._vdo_seq = 0

    # -----------------------------------------------------------------------
    # Lifecycle
    # -----------------------------------------------------------------------

    def start(self) -> None:
        """Open all configured connections and start the scheduler."""
        if self._running:
            return
        self._running = True
        self._open_connections()
        self._load_sentences()
        self._scheduler.start()

    def stop(self) -> None:
        """Stop scheduler and close all connections."""
        self._running = False
        self._scheduler.stop()
        self._com.close_all()
        self._udp.close_all()

    def reload_config(self, config: AppConfig) -> None:
        """Apply updated config without full restart."""
        self._config = config
        self.ship_sim.settings = config.ship_sim
        self.ais.settings = config.ais
        self.ais.sync()
        self._scheduler.clear()
        self._load_sentences()

    # -----------------------------------------------------------------------
    # Simulated ship
    # -----------------------------------------------------------------------

    @property
    def sim_running(self) -> bool:
        """True while the simulation clock runs (own ship and/or AIS contacts)."""
        return self._sim_running

    def ship_start(self) -> bool:
        """
        Start/resume the simulation: the own ship (if it has a route) and all
        AIS contacts. False if there is neither a route nor any AIS contact.
        """
        ship_ok = self.ship_sim.start()
        if not ship_ok and not self.ais.contacts:
            return False
        self._sim_running = True
        self._ship_last_tick = time.monotonic()
        self._ship_timer.start()
        self.ship_state_changed.emit(self.ship_sim.state)
        self.ais_changed.emit()
        return True

    def ship_pause(self) -> None:
        self._sim_running = False
        self._ship_timer.stop()
        self.ship_sim.pause()
        self.ship_state_changed.emit(self.ship_sim.state)
        self.ais_changed.emit()

    def ship_reset(self) -> None:
        """Own ship back to waypoint 1, AIS contacts back to their start positions."""
        self._sim_running = False
        self._ship_timer.stop()
        self.ship_sim.reset()
        self.ais.reset()
        self.ship_state_changed.emit(self.ship_sim.state)
        self.ais_changed.emit()

    def ship_route_changed(self) -> None:
        """Call after waypoints are added, moved or removed."""
        self.ship_sim.waypoints_changed()
        self.ship_state_changed.emit(self.ship_sim.state)

    def ship_settings_changed(self) -> None:
        """Call after speed / depth / end action / turn rate change."""
        self.ship_sim.settings_changed()
        self.ship_state_changed.emit(self.ship_sim.state)

    def _on_ship_tick(self) -> None:
        now = time.monotonic()
        dt = min(now - self._ship_last_tick, 5.0)
        self._ship_last_tick = now
        state = self.ship_sim.step(dt)
        self.ais.step(dt, self.ais_reference_position())
        self.ship_state_changed.emit(state)
        self.ais_changed.emit()

    # -----------------------------------------------------------------------
    # Simulated AIS traffic
    # -----------------------------------------------------------------------

    def ais_reference_position(self):
        """Centre of the random-traffic area: own ship, else where it was generated."""
        st = self.ship_sim.state
        if st is not None:
            return st.lat, st.lon
        return self._ais_center

    def ais_add_random(self, count: int, fallback_center) -> int:
        center = self.ais_reference_position() or fallback_center
        self._ais_center = center
        added = self.ais.add_random(count, center)
        self.ais_changed.emit()
        return added

    def ais_remove_random(self) -> int:
        removed = self.ais.remove_random()
        self.ais_changed.emit()
        return removed

    def ais_contacts_changed(self, mmsi: int | None = None, reposition: bool = True) -> None:
        """Call after adding, editing or deleting contacts in the config."""
        self.ais.sync()
        if mmsi is not None:
            self.ais.contact_changed(mmsi, reposition)
        self.ais_changed.emit()

    def send_ais_text(self, from_mmsi: int, text: str, dest_mmsi: int | None = None) -> str:
        """
        Send an FID 55 encrypted text message from an encrypted contact to the
        AIS outputs. Returns '' when sent, else why it wasn't.
        """
        return self._send_ais_built(lambda: self.ais.text_sentences(from_mmsi, text,
                                                                     dest_mmsi))

    def _send_ais_built(self, build) -> str:
        settings = self._config.ais
        if not self._running:
            return "Start transmitting first (Start on the toolbar)."
        if not (settings.enabled and settings.outputs):
            return "Turn on AIS transmit and choose an output first."
        lines, problem = build()
        if problem:
            return problem
        outputs = list(settings.outputs)
        for line in lines:
            self._dispatch(outputs, line)
        return ""

    def _on_ais_tick(self) -> None:
        settings = self._config.ais
        if not (self._running and settings.enabled and settings.outputs):
            return
        utc = datetime.now(timezone.utc)
        now = time.monotonic()
        lines = self.ais.due_sentences(now, utc.second, running=self._sim_running)
        lines += self._own_ship_vdo(now, utc.second)
        outputs = list(settings.outputs)
        for line in lines:
            self._dispatch(outputs, line)

    def _own_ship_vdo(self, now: float, second: int) -> List[str]:
        """The emulated transponder's own-ship reports (!AIVDO), when due."""
        tp = self._config.transponder
        if not tp.send_own_ship:
            return []
        out: List[str] = []
        sig = transponder.static_signature(tp)
        if sig != self._vdo_static_sig or now >= self._vdo_next_static:
            self._vdo_static_sig = sig
            self._vdo_next_static = now + transponder.VDO_STATIC_S
            self._vdo_seq = (self._vdo_seq + 1) % 10
            out += transponder.vdo_static(tp, self._vdo_seq)
        if now >= self._vdo_next_pos:
            fix = self.own_ship_fix()
            if fix is not None:
                self._vdo_next_pos = now + transponder.VDO_POSITION_S
                out += transponder.vdo_position(tp, *fix, second=second)
        return out

    def own_ship_fix(self):
        """(lat, lon, sog, cog, heading, rot) of own ship: the ship simulation,
        else the position typed into GGA / RMC / GLL; None if there is none."""
        st = self.ship_sim.state
        if st is not None:
            sog = st.sog if self._sim_running else 0.0
            return st.lat, st.lon, sog, st.cog, st.heading, st.rot
        sentences = sorted(self._config.sentences, key=lambda c: not c.enabled)
        for sid in ("GGA", "RMC", "GLL"):
            for c in sentences:
                if c.sentence_id != sid or c.is_custom:
                    continue
                lat = _nmea_degrees(c.fields.get("latitude", ""), c.fields.get("lat_dir", ""))
                lon = _nmea_degrees(c.fields.get("longitude", ""), c.fields.get("lon_dir", ""))
                if lat is not None and lon is not None:
                    return lat, lon, 0.0, None, None, None
        return None

    # -----------------------------------------------------------------------
    # Public helpers
    # -----------------------------------------------------------------------

    def bound_udp_ports(self):
        """Local UDP ports this program has bound."""
        return self._udp.bound_local_ports()

    def available_com_ports(self) -> List[str]:
        return self._com.available_ports()

    def detect_com_baudrate(
        self,
        port_name: str,
        on_detected,
        on_failed,
    ) -> None:
        """Start async baud-rate detection on port_name."""
        self._com.detect_baudrate(port_name, on_detected, on_failed)

    def send_now(self, sentence_cfg: NmeaSentenceConfig) -> None:
        """Immediately send a sentence once (outside the scheduler)."""
        raw = self.build_raw(sentence_cfg)
        self._dispatch(sentence_cfg.outputs, raw)

    def add_sentence(self, cfg: NmeaSentenceConfig) -> None:
        """Register (or re-register) a sentence config with the scheduler."""
        scheduled = ScheduledSentence(
            sentence_key=cfg.scheduler_key,
            rate_hz=cfg.rate_hz,
            build_fn=lambda c=cfg: self.build_raw(c),
            output_ids=list(cfg.outputs),
            enabled=cfg.enabled,
        )
        self._scheduler.add_sentence(scheduled)

    def remove_sentence(self, cfg: NmeaSentenceConfig) -> None:
        """Unregister a sentence config from the scheduler."""
        self._scheduler.remove_sentence(cfg.scheduler_key)

    def set_sentence_enabled(self, cfg: NmeaSentenceConfig, enabled: bool) -> None:
        self._scheduler.set_enabled(cfg.scheduler_key, enabled)

    def update_sentence_rate(self, cfg: NmeaSentenceConfig, rate_hz: float) -> None:
        self._scheduler.update_rate(cfg.scheduler_key, rate_hz)

    def update_sentence_outputs(self, cfg: NmeaSentenceConfig, output_ids: List[str]) -> None:
        self._scheduler.update_outputs(cfg.scheduler_key, output_ids)

    # -----------------------------------------------------------------------
    # Internal: setup
    # -----------------------------------------------------------------------

    def _open_connections(self) -> None:
        for cp in self._config.com_ports:
            if cp.enabled:
                self._com.open(
                    port_name=cp.port,
                    baudrate=cp.baudrate,
                    bytesize=cp.bytesize,
                    parity=cp.parity,
                    stopbits=cp.stopbits,
                )

        for udp in self._config.udp_endpoints:
            if not udp.enabled:
                continue
            if udp.send:
                self._udp.open_send(udp.host, udp.port, udp.local_port)
            if udp.receive:
                self._udp.open_receive(udp.host, udp.port, udp.listen_port)

    def _load_sentences(self) -> None:
        """Register all sentences with the scheduler (it skips disabled ones),
        so enabling a sentence later takes effect without a restart."""
        for s_cfg in self._config.sentences:
            self.add_sentence(s_cfg)

    # -----------------------------------------------------------------------
    # Internal: dispatch
    # -----------------------------------------------------------------------

    def _dispatch(self, output_ids: List[str], raw: str) -> None:
        """Send raw sentence(s) to all specified outputs, one sentence at a time
        (e.g. a multi-sentence GSV group goes out as separate datagrams)."""
        lines = [l + "\r\n" for l in raw.split("\r\n") if l]
        for oid in output_ids:
            for line in lines:
                if oid.startswith("UDP:"):
                    self._udp.send(oid, line)
                else:
                    self._com.send(oid, line)
                self.recorder.write("TX", oid, line)
                # Signal to UI (thread-safe via Qt)
                self.sentence_sent.emit(oid, line)

    def gnss_params(self):
        """(satellites used, HDOP) for simulated satellites: from the first GGA
        (enabled first), else GNS, else defaults (8, 1.0)."""
        sentences = list(self._config.sentences)
        for sid in ("GGA", "GNS"):
            candidates = [c for c in sentences if c.sentence_id == sid and not c.is_custom]
            candidates.sort(key=lambda c: not c.enabled)
            if candidates:
                return gnss_sim.parse_gga_params(candidates[0].fields)
        return 8, 1.0

    def build_raw(self, cfg: NmeaSentenceConfig) -> str:
        """
        Build a raw NMEA sentence string from a config object.

        Called on the scheduler thread while the UI thread may be editing the
        same config. Each attribute is read exactly once into a local, and the
        UI replaces ``cfg.fields`` with a new dict rather than mutating it
        (see NmeaSentenceConfig), so this always sees a consistent snapshot.
        """
        if cfg.is_custom:
            return build_custom_sentence(cfg.custom_template)
        sentence_id = cfg.sentence_id
        talker_id = cfg.talker_id
        fields = cfg.fields
        # Position sentences always follow the simulation while it runs, so
        # GGA / GLL / GNS / RMC can't report different positions
        if cfg.use_ship_sim or (self._sim_running and sentence_id in POSITION_SENTENCES):
            fields = apply_ship_state(sentence_id, fields, self.ship_sim.state)
        if cfg.use_system_time:
            fields = apply_system_time(sentence_id, fields)
        if cfg.use_sat_sim and sentence_id in gnss_sim.SAT_FIELDS:
            used, hdop = self.gnss_params()
            sats = gnss_sim.constellation(used)
            if sentence_id == "GSV":
                return "".join(build_sentence(talker_id, "GSV", f)
                               for f in gnss_sim.gsv_messages(sats))
            fields = {**fields, **gnss_sim.gsa_fields(sats, hdop, fields.get("mode1", "A"))}
        s_def = SENTENCE_LOOKUP.get(sentence_id)
        if s_def:
            # Emit fields in the order the sentence definition specifies
            field_values = [fields.get(f.name, f.default) for f in s_def.fields]
            if sentence_id == "GSV":
                # Omit empty trailing satellite blocks (standard GSV form)
                while len(field_values) > 3 and not any(field_values[-4:]):
                    del field_values[-4:]
        else:
            field_values = list(fields.values())
        return build_sentence(talker_id, sentence_id, field_values)


    # -----------------------------------------------------------------------
    # Internal: callbacks from background threads (called on worker threads)
    # Use Qt signals to marshal back to main thread safely.
    # -----------------------------------------------------------------------

    def _record_parsed(self, source_id: str, sentence_id: str, parsed: dict) -> None:
        fields = "  ".join(f"{k}={v}" for k, v in parsed.items() if v)
        self.recorder.write("PARSED", source_id, f"{sentence_id}:  {fields}")

    def _flush_recording(self) -> None:
        """Write buffered lines to disk once a second; report a failure once."""
        rec = self.recorder
        if not rec.active and not rec.error:
            return
        rec.flush()
        if rec.error:
            msg, rec.error = rec.error, ""
            self.recording_changed.emit()
            self.error_occurred.emit("Recorder", msg)

    def start_recording(self, folder: str) -> str:
        """Record to a new file in `folder`. Returns '' or why not."""
        err = self.recorder.start(folder)
        self.recording_changed.emit()
        return err

    def stop_recording(self) -> None:
        self.recorder.stop()
        self.recording_changed.emit()

    def _on_com_received(self, port_name: str, raw: str) -> None:
        self.recorder.write("RX", port_name, raw)
        self.sentence_received.emit(port_name, raw)
        self._try_parse(port_name, raw)

    def _on_udp_received(self, endpoint_id: str, raw: str) -> None:
        self.recorder.write("RX", endpoint_id, raw)
        self.sentence_received.emit(endpoint_id, raw)
        self._try_parse(endpoint_id, raw)

    def _answer_as_transponder(self, source_id: str, raw: str) -> None:
        """Reply to a query from a connected ECDIS (see core/transponder.py)
        through the connection it came from."""
        if not self._running:
            return
        keys = [k.key_hex for k in self._config.ais.keys if k.enabled]
        for line in raw.splitlines():
            replies, changed, note, info = transponder.handle(
                line, self._config.transponder, keys)
            if note:
                self.error_occurred.emit(source_id, note)
            if info:
                # What the ECDIS asked its transponder to send (Monitor: Parsed Fields)
                kind = "ABM" if "ABM" in line[:7].upper() else "BBM"
                self.sentence_parsed.emit(source_id, f"ECDIS {kind}",
                                          {k: str(v) for k, v in info.items()})
            if replies and source_id.startswith("UDP:") and not self._udp.can_send(source_id):
                if source_id not in self._reply_warned:
                    self._reply_warned.add(source_id)
                    self.error_occurred.emit(
                        source_id, "Transponder replies not sent: tick Send on this "
                                   "UDP endpoint so the ECDIS gets its answers.")
                continue
            for reply in replies:
                self._dispatch([source_id], reply)
            if changed:
                self.transponder_changed.emit()

    def _on_error(self, source_id: str, msg: str) -> None:
        self.error_occurred.emit(source_id, msg)

    def _on_com_status(self, port_name: str, status: PortStatus) -> None:
        self.com_status_changed.emit(port_name, status)

    def _on_udp_status(self, endpoint_id: str, status: UdpStatus) -> None:
        self.udp_status_changed.emit(endpoint_id, status)

    def _try_parse(self, source_id: str, raw: str) -> None:
        """Attempt to parse a received sentence and emit parsed fields."""
        parsed = parse_sentence(raw)
        if parsed:
            fields_dict = parse_fields(parsed["sentence_id"], parsed["fields"])
            if fields_dict:
                self.sentence_parsed.emit(source_id, parsed["sentence_id"], fields_dict)
