"""
config/app_config.py
Handles persistent application configuration saved to a JSON file.
All user settings (ports, sentences, rates, theme) are stored here.
"""

import json
import os
from dataclasses import dataclass, field, fields, asdict
from pathlib import Path
from typing import List, Dict


APP_DIR = Path.home() / ".nmea_tool"
APP_DIR.mkdir(exist_ok=True)

CONFIG_FILE = str(APP_DIR / "nmea_tool_config.json")   # Default config location
STATE_FILE = str(APP_DIR / "app_state.json")           # Last/recent config paths
MAX_RECENT_FILES = 8


def _atomic_write_json(path: str, data) -> None:
    """Write JSON to a temp file then replace, so a crash can't corrupt it."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, target)


def _build(cls, data: dict):
    """Construct a dataclass from a dict, ignoring keys it doesn't define."""
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names})


@dataclass
class ComPortConfig:
    port: str = "COM1"
    baudrate: int = 4800
    bytesize: int = 8
    parity: str = "N"       # N, E, O, M, S
    stopbits: float = 1.0
    enabled: bool = False
    label: str = ""         # User-friendly label


@dataclass
class UdpEndpointConfig:
    host: str = "127.0.0.1"
    port: int = 10110        # NMEA default UDP port (remote)
    local_port: int = 0      # Local source port for outgoing packets (0 = OS-assigned)
    enabled: bool = False
    send: bool = True
    receive: bool = False    # Off by default: never share a port with an ECDIS on this PC
    label: str = ""
    listen_port: int = 0     # Port to receive on (0 = same as the remote port)


@dataclass
class NmeaSentenceConfig:
    """
    One active sentence. The scheduler thread reads these while the UI edits
    them, so UI code must *replace* ``fields`` and ``outputs`` with new
    objects (``cfg.fields = {**cfg.fields, name: value}``) instead of
    mutating them in place.
    """
    sentence_id: str = ""        # e.g. "GGA", "RMC", or custom
    talker_id: str = "GP"        # e.g. "GP", "GN", "II"
    enabled: bool = False
    rate_hz: float = 1.0         # Transmit rate in Hz
    fields: Dict[str, str] = field(default_factory=dict)  # Field name -> value
    outputs: List[str] = field(default_factory=list)       # Output IDs to route to
    is_custom: bool = False       # True = user-defined non-standard sentence
    custom_template: str = ""     # Raw template string for custom sentences
    use_system_time: bool = True  # Fill time/date fields from the computer clock
    use_ship_sim: bool = False    # Fill position/heading/speed/depth from the Map tab ship
    use_sat_sim: bool = True      # GSA/GSV: simulated satellites matching GGA's count/HDOP

    @property
    def scheduler_key(self) -> str:
        """Unique runtime key for this config instance in the scheduler."""
        return f"{self.talker_id}-{self.sentence_id}-{id(self)}"


@dataclass
class MonitorFilterConfig:
    show_sent: bool = True
    show_received: bool = True
    show_parsed: bool = False
    show_errors: bool = True
    max_lines: int = 500


@dataclass
class ShipSimConfig:
    """Simulated ship on the Map tab. Waypoints are {"lat": .., "lon": ..}."""
    waypoints: List[Dict[str, float]] = field(default_factory=list)
    speed_kn: float = 10.0
    depth_m: float = 20.0            # Global water depth reported by depth sentences
    end_action: str = "reverse"      # reverse | loop | stop
    turn_rate_dpm: float = 60.0      # Maximum rate of turn, degrees per minute
    # Map view (restored when the file is opened; not counted as a change)
    map_center_lat: float = 39.0
    map_center_lon: float = -96.0
    map_zoom: float = 0.0            # 0 = fit the whole map


@dataclass
class AisTargetConfig:
    """One simulated AIS contact. lat/lon/cog/sog are its start values."""
    mmsi: int = 0
    name: str = ""
    callsign: str = ""
    ais_class: str = "A"           # "A" or "B"
    ship_type: int = 70            # ITU ship type code (70 = cargo)
    length_m: float = 100.0
    beam_m: float = 18.0
    status: str = "underway"       # underway | anchored | moored
    lat: float = 0.0
    lon: float = 0.0
    cog: float = 0.0               # degrees true (also heading)
    sog: float = 0.0               # knots
    destination: str = ""
    random: bool = False           # created by "Add random contacts"
    encrypted: bool = False        # send as USCG EAIS (message 26, FID 38/39)
    key_name: str = ""             # key to use ("" = first enabled key)
    asset_type: int = 0            # EAIS asset type (IDD Appendix 1; 0 = not specified)
    op_status: int = 1             # EAIS operational status (1 = ops normal)


@dataclass
class AisKeyConfig:
    """Pre-shared AES-128 key for USCG EAIS (32 hex characters)."""
    name: str = "Test Key"
    key_hex: str = "0123456789ABCDEF0123456789ABCDEF"
    enabled: bool = True


@dataclass
class AisConfig:
    """Simulated AIS traffic on the Map tab."""
    enabled: bool = False                          # transmit AIS sentences
    outputs: List[str] = field(default_factory=list)
    random_count: int = 10
    random_range_nm: float = 20.0
    mmsi_base: int = 999000001                     # first MMSI for generated contacts
    random_encrypted_pct: int = 0                  # share of random contacts encrypted
    # USCG EAIS format for encrypted contacts: "v5.4" = message 26 FID 38/39
    # (2017), "v5" = message 25 FID 11/12 (2016)
    eais_format: str = "v5.4"
    targets: List[AisTargetConfig] = field(default_factory=list)
    keys: List[AisKeyConfig] = field(default_factory=lambda: [AisKeyConfig()])


@dataclass
class AppConfig:
    theme: str = "light"          # "light" or "dark"
    com_ports: List[ComPortConfig] = field(default_factory=list)
    udp_endpoints: List[UdpEndpointConfig] = field(default_factory=list)
    sentences: List[NmeaSentenceConfig] = field(default_factory=list)
    monitor: MonitorFilterConfig = field(default_factory=MonitorFilterConfig)
    ship_sim: ShipSimConfig = field(default_factory=ShipSimConfig)
    ais: AisConfig = field(default_factory=AisConfig)
    window_width: int = 1200
    window_height: int = 800
    window_x: int = 100
    window_y: int = 100

    @staticmethod
    def load(path: str = CONFIG_FILE) -> "AppConfig":
        """Load config from JSON file, or return defaults if missing/invalid."""
        if not os.path.exists(path):
            return AppConfig()
        try:
            return AppConfig.load_file(path)
        except Exception as e:
            print(f"[Config] Failed to load config: {e}. Using defaults.")
            return AppConfig()

    @staticmethod
    def load_file(path: str) -> "AppConfig":
        """Load config from JSON file. Raises on missing or invalid file."""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("Not an NMEA Tool configuration file.")
        return AppConfig._from_dict(data)

    def save(self, path: str = CONFIG_FILE) -> None:
        """Save current config to JSON file. Raises OSError on failure."""
        _atomic_write_json(path, self._to_dict())

    def _to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def _from_dict(data: dict) -> "AppConfig":
        config = AppConfig()
        config.theme = data.get("theme", "light")
        config.window_width = data.get("window_width", 1200)
        config.window_height = data.get("window_height", 800)
        config.window_x = data.get("window_x", 100)
        config.window_y = data.get("window_y", 100)

        config.com_ports = [
            _build(ComPortConfig, p) for p in data.get("com_ports", [])
        ]
        config.udp_endpoints = [
            _build(UdpEndpointConfig, u) for u in data.get("udp_endpoints", [])
        ]
        config.sentences = [
            _build(NmeaSentenceConfig, s) for s in data.get("sentences", [])
        ]
        mon = data.get("monitor", {})
        config.monitor = _build(MonitorFilterConfig, mon) if mon else MonitorFilterConfig()
        sim = data.get("ship_sim", {})
        config.ship_sim = _build(ShipSimConfig, sim) if isinstance(sim, dict) else ShipSimConfig()
        config.ship_sim.waypoints = [
            {"lat": float(w["lat"]), "lon": float(w["lon"])}
            for w in config.ship_sim.waypoints
            if isinstance(w, dict) and "lat" in w and "lon" in w
        ]
        ais = data.get("ais", {})
        if isinstance(ais, dict):
            targets = ais.get("targets", [])
            config.ais = _build(AisConfig, {k: v for k, v in ais.items()
                                            if k not in ("targets", "keys")})
            config.ais.targets = [_build(AisTargetConfig, t) for t in targets
                                  if isinstance(t, dict)]
            if isinstance(ais.get("keys"), list):
                config.ais.keys = [_build(AisKeyConfig, k) for k in ais["keys"]
                                   if isinstance(k, dict)]

        return config


@dataclass
class AppState:
    """
    Application-level state kept separately from any one configuration file:
    which config file was last used and the recent-files list.
    """
    last_config_path: str = ""
    recent_files: List[str] = field(default_factory=list)
    close_to_tray: bool = True    # Window close button hides to tray vs. quits
    # Last window geometry (0 = not stored yet); kept here so quitting never
    # needs to write the configuration file just to remember the window
    window_x: int = 0
    window_y: int = 0
    window_width: int = 0
    window_height: int = 0

    @staticmethod
    def load(path: str = STATE_FILE) -> "AppState":
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return AppState(
                last_config_path=str(data.get("last_config_path", "")),
                recent_files=[str(p) for p in data.get("recent_files", [])],
                close_to_tray=bool(data.get("close_to_tray", True)),
                window_x=int(data.get("window_x", 0) or 0),
                window_y=int(data.get("window_y", 0) or 0),
                window_width=int(data.get("window_width", 0) or 0),
                window_height=int(data.get("window_height", 0) or 0),
            )
        except (OSError, ValueError, AttributeError):
            return AppState()

    def save(self, path: str = STATE_FILE) -> None:
        try:
            _atomic_write_json(path, asdict(self))
        except OSError as e:
            print(f"[Config] Failed to save app state: {e}")

    def startup_config_path(self) -> str:
        """Config file to open at launch: last used if it still exists."""
        if self.last_config_path and os.path.exists(self.last_config_path):
            return self.last_config_path
        return CONFIG_FILE

    def set_current(self, path: str) -> None:
        """Record path as the current config and move it to the top of recents."""
        path = os.path.abspath(path)
        self.last_config_path = path
        norm = os.path.normcase(path)
        self.recent_files = [
            p for p in self.recent_files if os.path.normcase(p) != norm
        ]
        self.recent_files.insert(0, path)
        del self.recent_files[MAX_RECENT_FILES:]

    def remove_recent(self, path: str) -> None:
        norm = os.path.normcase(os.path.abspath(path))
        self.recent_files = [
            p for p in self.recent_files if os.path.normcase(p) != norm
        ]
