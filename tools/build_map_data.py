"""
tools/build_map_data.py
Developer tool: build resources/map/north_america.bin from Natural Earth.

The resulting file is committed to the repository and bundled into the
application, so end users never download map data.

Usage:
    1. Download these GeoJSON files from
       https://github.com/nvkelso/natural-earth-vector/tree/master/geojson
       into one folder:
         ne_50m_land  ne_50m_lakes  ne_50m_coastline
         ne_50m_rivers_lake_centerlines  ne_50m_admin_0_boundary_lines_land
         ne_50m_admin_1_states_provinces_lines
         ne_10m_land  ne_10m_lakes  ne_10m_lakes_north_america  ne_10m_coastline
         ne_10m_rivers_lake_centerlines  ne_10m_rivers_north_america
         ne_10m_admin_0_boundary_lines_land
         ne_10m_admin_1_states_provinces_lines
    2. python tools/build_map_data.py <folder-with-geojson>

Natural Earth data is in the public domain (naturalearthdata.com).
"""

from __future__ import annotations

import json
import os
import sys
from array import array
from typing import Any, Iterable, List, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.map_data import (  # noqa: E402
    MAP_BBOX, MAX_LAT, MapLayer, mercator_y, write_map, MAP_FILENAME,
)

Point = Tuple[float, float]

# Clip slightly outside the visible area so cut edges are never on screen
PAD = 2.0
CLIP = (MAP_BBOX[0] - PAD, MAP_BBOX[1] - PAD, MAP_BBOX[2] + PAD,
        min(MAP_BBOX[3] + PAD, MAX_LAT))

COUNTRIES = {"United States of America", "Canada", "Mexico"}

TOL_COARSE = 0.02    # degrees (~2 km) for the zoomed-out layer
TOL_DETAIL = 0.003   # degrees (~300 m) for the zoomed-in layer


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def _bbox_hits(pts: Sequence[Point]) -> bool:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    if max(xs) - min(xs) > 180:           # wraps the antimeridian: skip
        return False
    return not (max(xs) < CLIP[0] or min(xs) > CLIP[2]
                or max(ys) < CLIP[1] or min(ys) > CLIP[3])


def _inside(p: Point, edge: int) -> bool:
    x, y = p
    return (x >= CLIP[0], y >= CLIP[1], x <= CLIP[2], y <= CLIP[3])[edge]


def _intersect(a: Point, b: Point, edge: int) -> Point:
    (x1, y1), (x2, y2) = a, b
    if edge in (0, 2):
        xe = CLIP[edge]
        t = (xe - x1) / (x2 - x1)
        return xe, y1 + t * (y2 - y1)
    ye = CLIP[edge]
    t = (ye - y1) / (y2 - y1)
    return x1 + t * (x2 - x1), ye


def clip_ring(ring: List[Point]) -> List[Point]:
    """Sutherland-Hodgman polygon clip against CLIP (fill only, no outline)."""
    out = ring
    for edge in range(4):
        if not out:
            break
        inp, out = out, []
        prev = inp[-1]
        for cur in inp:
            if _inside(cur, edge):
                if not _inside(prev, edge):
                    out.append(_intersect(prev, cur, edge))
                out.append(cur)
            elif _inside(prev, edge):
                out.append(_intersect(prev, cur, edge))
            prev = cur
    return out


def clip_line(line: List[Point]) -> List[List[Point]]:
    """Keep runs of segments that touch CLIP (no artificial edges)."""
    def inside(p):
        return CLIP[0] <= p[0] <= CLIP[2] and CLIP[1] <= p[1] <= CLIP[3]
    runs, cur = [], []
    for a, b in zip(line, line[1:]):
        if inside(a) or inside(b):
            if not cur:
                cur.append(a)
            cur.append(b)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return runs


def simplify(pts: List[Point], tol: float) -> List[Point]:
    """Iterative Ramer-Douglas-Peucker."""
    n = len(pts)
    if n < 3:
        return pts
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    tol2 = tol * tol
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = pts[i], pts[j]
        dx, dy = x2 - x1, y2 - y1
        d2 = dx * dx + dy * dy
        best, idx = -1.0, -1
        for k in range(i + 1, j):
            px, py = pts[k]
            if d2 == 0:
                dist2 = (px - x1) ** 2 + (py - y1) ** 2
            else:
                t = ((px - x1) * dx + (py - y1) * dy) / d2
                t = max(0.0, min(1.0, t))
                ex, ey = x1 + t * dx - px, y1 + t * dy - py
                dist2 = ex * ex + ey * ey
            if dist2 > best:
                best, idx = dist2, k
        if best > tol2:
            keep[idx] = True
            stack.append((i, idx))
            stack.append((idx, j))
    return [p for p, k in zip(pts, keep) if k]


def to_projected(pts: Iterable[Point]) -> array:
    out = array("d")
    for lon, lat in pts:
        out.append(lon)
        out.append(mercator_y(lat))
    return out


# ---------------------------------------------------------------------------
# Layer building
# ---------------------------------------------------------------------------

def _features(folder: str, name: str):
    with open(os.path.join(folder, name + ".geojson"), encoding="utf-8") as f:
        return json.load(f)["features"]


def _prop(props: dict, *keys, default: Any = None) -> Any:
    for k in keys:
        if k in props and props[k] is not None:
            return props[k]
    return default


def polygons(folder, names, tol, keep=lambda p: True) -> List:
    feats = []
    for name in names:
        for f in _features(folder, name):
            props = f.get("properties") or {}
            geom = f.get("geometry")
            if not geom or not keep(props):
                continue
            polys = (geom["coordinates"] if geom["type"] == "MultiPolygon"
                     else [geom["coordinates"]] if geom["type"] == "Polygon" else [])
            for poly in polys:
                parts = []
                for ring in poly:
                    ring = [(float(x), float(y)) for x, y, *_ in ring]
                    if len(ring) < 4 or not _bbox_hits(ring):
                        continue
                    ring = simplify(clip_ring(ring), tol)
                    if len(ring) >= 4:
                        parts.append(to_projected(ring))
                if parts:
                    feats.append((float(_prop(props, "min_zoom", "MIN_ZOOM", default=0)), parts))
    return feats


def lines(folder, names, tol, keep=lambda p: True) -> List:
    feats = []
    for name in names:
        for f in _features(folder, name):
            props = f.get("properties") or {}
            geom = f.get("geometry")
            if not geom or not keep(props):
                continue
            ls = (geom["coordinates"] if geom["type"] == "MultiLineString"
                  else [geom["coordinates"]] if geom["type"] == "LineString" else [])
            parts = []
            for line in ls:
                line = [(float(x), float(y)) for x, y, *_ in line]
                if len(line) < 2 or not _bbox_hits(line):
                    continue
                for run in clip_line(line):
                    run = simplify(run, tol)
                    if len(run) >= 2:
                        parts.append(to_projected(run))
            if parts:
                feats.append((float(_prop(props, "min_zoom", "MIN_ZOOM", default=0)), parts))
    return feats


def is_river(props) -> bool:
    return str(_prop(props, "featurecla", "FEATURECLA", default="")).startswith(("River", "Canal"))


def in_countries(props) -> bool:
    return _prop(props, "ADM0_NAME", "adm0_name") in COUNTRIES


def build(folder: str) -> List[MapLayer]:
    spec = [
        # (name, lod, kind, builder, files, tol, filter)
        ("land", 0, "poly", polygons, ["ne_50m_land"], TOL_COARSE, None),
        ("lakes", 0, "poly", polygons, ["ne_50m_lakes"], TOL_COARSE, None),
        ("coastline", 0, "line", lines, ["ne_50m_coastline"], TOL_COARSE, None),
        ("rivers", 0, "line", lines, ["ne_50m_rivers_lake_centerlines"], TOL_COARSE, is_river),
        ("borders", 0, "line", lines, ["ne_50m_admin_0_boundary_lines_land"], TOL_COARSE, None),
        ("states", 0, "line", lines, ["ne_50m_admin_1_states_provinces_lines"], TOL_COARSE, in_countries),
        ("land", 1, "poly", polygons, ["ne_10m_land"], TOL_DETAIL, None),
        ("lakes", 1, "poly", polygons, ["ne_10m_lakes", "ne_10m_lakes_north_america"], TOL_DETAIL, None),
        ("coastline", 1, "line", lines, ["ne_10m_coastline"], TOL_DETAIL, None),
        ("rivers", 1, "line", lines, ["ne_10m_rivers_lake_centerlines", "ne_10m_rivers_north_america"], TOL_DETAIL, is_river),
        ("borders", 1, "line", lines, ["ne_10m_admin_0_boundary_lines_land"], TOL_DETAIL, None),
        ("states", 1, "line", lines, ["ne_10m_admin_1_states_provinces_lines"], TOL_DETAIL, in_countries),
    ]
    layers = []
    for name, lod, kind, builder, files, tol, flt in spec:
        feats = builder(folder, files, tol, flt or (lambda p: True))
        lyr = MapLayer(name, lod, kind, feats)
        print(f"  lod{lod} {name:10} {len(feats):6} features {lyr.point_count:8} points")
        layers.append(lyr)
    return layers


def main() -> None:
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    folder = sys.argv[1]
    out_dir = os.path.join(ROOT, "resources", "map")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, MAP_FILENAME)
    print(f"Building {out} from {folder}")
    write_map(out, build(folder))
    print(f"Wrote {os.path.getsize(out) / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
