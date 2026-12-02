"""
core/water_mask.py
"Is this point on water?" using the bundled map's detailed land and lake
polygons (lakes count as water). Used to place random AIS contacts.

Edges are bucketed into horizontal bands of the Mercator plane, so a query
only ray-casts against the edges that cross its band. Pure Python.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from core.map_data import MapData, load_map, default_map_path, mercator_y

BAND = 0.25          # Mercator-plane band height (degree units)

Edge = Tuple[float, float, float, float]


class WaterMask:

    def __init__(self, data: MapData, lod: int = 1):
        self._land = self._index(data, "land", lod)
        self._lakes = self._index(data, "lakes", lod)

    @staticmethod
    def _index(data: MapData, name: str, lod: int) -> Dict[int, List[Edge]]:
        bands: Dict[int, List[Edge]] = defaultdict(list)
        layer = data.layer(name, lod)
        if layer is None:
            return bands
        for _, parts in layer.features:
            for ring in parts:
                n = len(ring) // 2
                for i in range(n):
                    x1, y1 = ring[2 * i], ring[2 * i + 1]
                    j = (i + 1) % n
                    x2, y2 = ring[2 * j], ring[2 * j + 1]
                    if y1 == y2:
                        continue
                    edge = (x1, y1, x2, y2)
                    for b in range(math.floor(min(y1, y2) / BAND),
                                   math.floor(max(y1, y2) / BAND) + 1):
                        bands[b].append(edge)
        return bands

    @staticmethod
    def _inside(bands: Dict[int, List[Edge]], x: float, y: float) -> bool:
        inside = False
        for x1, y1, x2, y2 in bands.get(math.floor(y / BAND), ()):
            if (y1 > y) != (y2 > y):
                xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                if xi > x:
                    inside = not inside
        return inside

    def is_water(self, lat: float, lon: float) -> bool:
        x, y = lon, mercator_y(lat)
        if not self._inside(self._land, x, y):
            return True
        return self._inside(self._lakes, x, y)


_default: Optional[WaterMask] = None


def default_water_mask() -> Optional[WaterMask]:
    """Shared mask built from the bundled map (None if the map can't load)."""
    global _default
    if _default is None:
        try:
            _default = WaterMask(load_map(default_map_path()))
        except Exception:
            return None
    return _default
