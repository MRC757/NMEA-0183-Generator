"""
core/map_data.py
Bundled North America base map: file format, projection, and loader.

The map ships inside the application as ``resources/map/north_america.bin``
(built from public-domain Natural Earth data by ``tools/build_map_data.py``),
so nothing is downloaded at runtime. Pure standard library — no numpy/Qt.

Projection
----------
Web Mercator expressed in degrees: x = longitude, y = mercator latitude
(``mercator_y``). Rhumb lines (constant bearing) are straight in this
projection, which is also how route legs are drawn and sailed.

File format (version 1)
-----------------------
    b"NAMAP1\\n" + zlib( uint32 header_len | header JSON | layer blocks )

Header JSON: {"version", "scale", "bbox", "layers": [
    {"name", "lod", "kind": "poly"|"line", "features", "parts", "points"}]}

Each layer block, in header order:
    features x  <HH>  (min_zoom * 10, part_count)
    parts    x  <I>   (point count of each part, all features in order)
    points   x  <ii>  (x * scale, y * scale) interleaved, projected coords
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import zlib
from array import array
from dataclasses import dataclass, field
from typing import Dict, List, Tuple

MAGIC = b"NAMAP1\n"
FORMAT_VERSION = 1
SCALE = 100_000                 # 1e-5 degree units (~1 m)
MAX_LAT = 85.0                  # Mercator is infinite at the poles

# Area covered by the bundled map (lon_min, lat_min, lon_max, lat_max)
MAP_BBOX = (-172.0, 5.0, -50.0, 84.0)

MAP_FILENAME = "north_america.bin"


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------

def mercator_y(lat: float) -> float:
    """Latitude (deg) -> Mercator y (deg units)."""
    lat = max(-MAX_LAT, min(MAX_LAT, lat))
    return math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))


_MAX_Y = 180.0   # well beyond mercator_y(MAX_LAT) ~ 170; keeps exp() in range


def inverse_mercator_y(y: float) -> float:
    """Mercator y (deg units) -> latitude (deg)."""
    y = max(-_MAX_Y, min(_MAX_Y, y))
    return math.degrees(2 * math.atan(math.exp(math.radians(y))) - math.pi / 2)


def project(lat: float, lon: float) -> Tuple[float, float]:
    """(lat, lon) -> projected (x, y). y grows northward."""
    return lon, mercator_y(lat)


def unproject(x: float, y: float) -> Tuple[float, float]:
    """Projected (x, y) -> (lat, lon)."""
    return inverse_mercator_y(y), x


# ---------------------------------------------------------------------------
# In-memory representation
# ---------------------------------------------------------------------------

@dataclass
class MapLayer:
    name: str
    lod: int                    # 0 = coarse (zoomed out), 1 = detailed
    kind: str                   # "poly" (filled, rings) or "line"
    # Each feature: (min_zoom, [part, ...]); part = flat array('d') x0,y0,x1,y1...
    features: List[Tuple[float, List[array]]] = field(default_factory=list)

    @property
    def point_count(self) -> int:
        return sum(len(p) // 2 for _, parts in self.features for p in parts)


@dataclass
class MapData:
    bbox: Tuple[float, float, float, float]
    layers: List[MapLayer]

    def layer(self, name: str, lod: int) -> MapLayer | None:
        for lyr in self.layers:
            if lyr.name == name and lyr.lod == lod:
                return lyr
        return None


# ---------------------------------------------------------------------------
# Write (used by tools/build_map_data.py)
# ---------------------------------------------------------------------------

def write_map(path: str, layers: List[MapLayer], bbox=MAP_BBOX) -> None:
    header_layers = []
    blocks: List[bytes] = []
    for lyr in layers:
        feat = bytearray()
        parts = array("I")
        pts = array("i")
        for min_zoom, fparts in lyr.features:
            feat += struct.pack("<HH", int(round(min_zoom * 10)), len(fparts))
            for p in fparts:
                parts.append(len(p) // 2)
                pts.extend(int(round(v * SCALE)) for v in p)
        if sys.byteorder != "little":
            parts.byteswap()
            pts.byteswap()
        blocks.append(bytes(feat) + parts.tobytes() + pts.tobytes())
        header_layers.append({
            "name": lyr.name, "lod": lyr.lod, "kind": lyr.kind,
            "features": len(lyr.features), "parts": len(parts),
            "points": len(pts) // 2,
        })
    header = json.dumps({
        "version": FORMAT_VERSION, "scale": SCALE, "bbox": list(bbox),
        "projection": "mercator-degrees", "layers": header_layers,
        "source": "Natural Earth (public domain), naturalearthdata.com",
    }).encode("utf-8")
    payload = struct.pack("<I", len(header)) + header + b"".join(blocks)
    with open(path, "wb") as f:
        f.write(MAGIC + zlib.compress(payload, 9))


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------

def load_map(path: str) -> MapData:
    with open(path, "rb") as f:
        raw = f.read()
    if not raw.startswith(MAGIC):
        raise ValueError("Not an NMEA Tool map file")
    payload = zlib.decompress(raw[len(MAGIC):])
    (hlen,) = struct.unpack_from("<I", payload, 0)
    header = json.loads(payload[4:4 + hlen].decode("utf-8"))
    if header.get("version") != FORMAT_VERSION:
        raise ValueError(f"Unsupported map version {header.get('version')}")
    scale = float(header["scale"])
    off = 4 + hlen
    layers: List[MapLayer] = []
    for h in header["layers"]:
        nfeat, nparts, npts = h["features"], h["parts"], h["points"]
        feats = [struct.unpack_from("<HH", payload, off + 4 * i) for i in range(nfeat)]
        off += 4 * nfeat
        part_counts = array("I")
        part_counts.frombytes(payload[off:off + 4 * nparts])
        off += 4 * nparts
        coords = array("i")
        coords.frombytes(payload[off:off + 8 * npts])
        off += 8 * npts
        if sys.byteorder != "little":
            part_counts.byteswap()
            coords.byteswap()

        inv = 1.0 / scale
        fcoords = array("d", (c * inv for c in coords))
        features = []
        pi = 0
        ci = 0
        for mz10, nrings in feats:
            parts = []
            for _ in range(nrings):
                n = part_counts[pi]
                pi += 1
                parts.append(fcoords[ci:ci + 2 * n])
                ci += 2 * n
            features.append((mz10 / 10.0, parts))
        layers.append(MapLayer(h["name"], h["lod"], h["kind"], features))
    return MapData(tuple(header["bbox"]), layers)


def resource_path(*parts: str) -> str:
    """Path to a bundled resource, in development and in the PyInstaller build."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "resources", *parts)


def default_map_path() -> str:
    return resource_path("map", MAP_FILENAME)
