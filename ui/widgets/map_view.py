"""
ui/widgets/map_view.py
Zoomable North America map with waypoints and the simulated ship.

Scene coordinates are the Mercator plane from core.map_data with y flipped
(scene_y = -mercator_y) so north is up. Map features are drawn with cosmetic
pens (constant pixel width at any zoom). Waypoints and the ship symbol
ignore the view transform so they stay a constant on-screen size.

Interaction:
    wheel            zoom about the cursor
    drag             pan
    click            map_clicked(lat, lon)  -> add a waypoint
    drag a waypoint  waypoint_moved(index, lat, lon)
    right-click wp   waypoint_menu(index, global_pos)
"""

from __future__ import annotations

import math
from collections import deque
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal, QPointF, QRectF, QPoint
from PySide6.QtGui import (
    QBrush, QColor, QPainter, QPainterPath, QPen, QPolygonF, QWheelEvent,
    QMouseEvent, QFont,
)
from PySide6.QtWidgets import (
    QGraphicsView, QGraphicsScene, QGraphicsPathItem, QGraphicsEllipseItem,
    QGraphicsPolygonItem, QGraphicsSimpleTextItem, QGraphicsItem,
    QGraphicsSceneContextMenuEvent, QGraphicsSceneMouseEvent,
)
from PySide6.QtGui import QContextMenuEvent

from core.map_data import MapData, MAP_BBOX, mercator_y, unproject

# Detail switching (web-map style zoom levels)
DETAIL_ZOOM = 4.5             # use the 1:10m layer from this zoom in
MAX_PX_PER_DEG = 60_000       # ~2 m per pixel at the equator
CLICK_TOLERANCE_PX = 5
TRAIL_MAX_POINTS = 4000

THEMES: Dict[str, Dict[str, str]] = {
    "light": {
        "water": "#b9d3e8", "land": "#f3f0e6", "coast": "#5f7387",
        "river": "#5b93c9", "border": "#7a7a7a", "state": "#b5ad9c",
        "route": "#d0312d", "wp_fill": "#ffffff", "wp_text": "#202020",
        "ship": "#1b5e20", "trail": "#2e7d32", "target": "#d0312d",
        "outside": "#d9d9d9",
        "ais_a": "#7b1fa2", "ais_b": "#00838f", "ais_static": "#6d4c41",
        "ais_enc": "#1565c0",
    },
    "dark": {
        "water": "#14202c", "land": "#2b2f35", "coast": "#7d8d9c",
        "river": "#3d79b0", "border": "#9a9a9a", "state": "#555b63",
        "route": "#ff6b5e", "wp_fill": "#202428", "wp_text": "#e8e8e8",
        "ship": "#7cdc84", "trail": "#5fbf69", "target": "#ff6b5e",
        "outside": "#101010",
        "ais_a": "#e1a6ff", "ais_b": "#5fd7e0", "ais_static": "#d7b49e",
        "ais_enc": "#64b5f6",
    },
}

Z = {"land": 0, "lakes": 1, "rivers": 2, "states": 3, "borders": 4,
     "coastline": 5, "trail": 9, "route": 10, "target": 11, "ais_vector": 14,
     "ais": 15, "waypoint": 20, "ship": 30}

AIS_VECTOR_MINUTES = 6.0      # course/speed vector length shown on AIS contacts


def to_scene(lat: float, lon: float) -> QPointF:
    return QPointF(lon, -mercator_y(lat))


def from_scene(p: QPointF) -> Tuple[float, float]:
    return unproject(p.x(), -p.y())


def _cosmetic(color: str, width: float = 1.0, style=Qt.PenStyle.SolidLine) -> QPen:
    pen = QPen(QColor(color), width, style)
    pen.setCosmetic(True)
    return pen


# ---------------------------------------------------------------------------
# Waypoint item
# ---------------------------------------------------------------------------

class WaypointItem(QGraphicsEllipseItem):
    R = 7

    def __init__(self, view: "MapView", index: int):
        super().__init__(-self.R, -self.R, 2 * self.R, 2 * self.R)
        self._view = view
        self.index = index
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations
            | QGraphicsItem.GraphicsItemFlag.ItemSendsScenePositionChanges
        )
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setZValue(Z["waypoint"])
        self.label = QGraphicsSimpleTextItem(str(index + 1), self)
        f = QFont()
        f.setBold(True)
        f.setPointSize(8)
        self.label.setFont(f)
        self.label.setPos(self.R + 2, -self.R - 6)
        self.setToolTip("Drag to move · right-click for options")
        self._dragging = False

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemScenePositionHasChanged and self._dragging:
            self._view._on_waypoint_dragging(self.index, self.scenePos())
        return super().itemChange(change, value)

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if self._dragging:
            self._dragging = False
            lat, lon = from_scene(self.scenePos())
            self._view.waypoint_moved.emit(self.index, lat, lon)

    def contextMenuEvent(self, event: QGraphicsSceneContextMenuEvent) -> None:
        self._view.waypoint_menu.emit(self.index, event.screenPos())
        event.accept()


# ---------------------------------------------------------------------------
# AIS contact item
# ---------------------------------------------------------------------------

class AisItem(QGraphicsPolygonItem):
    """AIS contact symbol: triangle (under way), circle (anchored), square (moored)."""

    def __init__(self, view: "MapView", mmsi: int):
        super().__init__()
        self._view = view
        self.mmsi = mmsi
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations
        )
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setZValue(Z["ais"])
        self.label = QGraphicsSimpleTextItem("", self)
        f = QFont()
        f.setPointSize(7)
        self.label.setFont(f)
        self.label.setPos(9, -6)
        self.label.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._shape_key = None
        self._dragging = False

    def set_symbol(self, status: str, ais_class: str) -> None:
        key = (status, ais_class)
        if key == self._shape_key:
            return
        self._shape_key = key
        if status == "moored":
            pts = [(-5, -5), (5, -5), (5, 5), (-5, 5)]
        elif status == "anchored":
            pts = [(6 * math.cos(a), 6 * math.sin(a))
                   for a in (i * math.pi / 6 for i in range(12))]
        elif ais_class == "B":
            pts = [(0, -9), (5, 6), (-5, 6)]
        else:
            pts = [(0, -12), (7, 8), (-7, 8)]
        self.setPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if self._dragging:
            self._dragging = False
            lat, lon = from_scene(self.scenePos())
            self._view.ais_moved.emit(self.mmsi, lat, lon)

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:
        self._view.ais_activated.emit(self.mmsi)
        event.accept()

    def contextMenuEvent(self, event: QGraphicsSceneContextMenuEvent) -> None:
        self._view.ais_menu.emit(self.mmsi, event.screenPos())
        event.accept()


# ---------------------------------------------------------------------------
# Map view
# ---------------------------------------------------------------------------

class MapView(QGraphicsView):

    map_clicked = Signal(float, float)              # lat, lon
    waypoint_moved = Signal(int, float, float)      # index, lat, lon
    waypoint_menu = Signal(int, QPoint)             # index, global position
    view_changed = Signal()                         # zoom or pan
    cursor_moved = Signal(float, float)             # lat, lon under the mouse
    map_menu = Signal(float, float, QPoint)         # right-click on empty map
    ais_moved = Signal(int, float, float)           # mmsi, lat, lon (dragged)
    ais_menu = Signal(int, QPoint)                  # mmsi, global position
    ais_activated = Signal(int)                     # mmsi (double-clicked)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        x0, y0 = MAP_BBOX[0], -mercator_y(MAP_BBOX[3])
        x1, y1 = MAP_BBOX[2], -mercator_y(MAP_BBOX[1])
        self._scene.setSceneRect(QRectF(QPointF(x0, y0), QPointF(x1, y1)))
        self.setScene(self._scene)

        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing, True)
        self.setMouseTracking(True)
        # Pan by dragging; scrollbars only add clutter
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._theme = THEMES["light"]
        self._map: Optional[MapData] = None
        # (layer name, lod) -> list of (min_zoom, item)
        self._layer_items: Dict[Tuple[str, int], List[Tuple[float, QGraphicsPathItem]]] = {}
        self._built_lods: set = set()
        self._lod_state: Tuple[int, int] = (-1, -1)

        self._waypoints: List[Tuple[float, float]] = []
        self._wp_items: List[WaypointItem] = []
        self._route_item = QGraphicsPathItem()
        self._route_item.setZValue(Z["route"])
        self._scene.addItem(self._route_item)

        self._target_item = QGraphicsPathItem()
        self._target_item.setZValue(Z["target"])
        self._scene.addItem(self._target_item)

        self._trail_pts: deque = deque(maxlen=TRAIL_MAX_POINTS)
        self._trail_item = QGraphicsPathItem()
        self._trail_item.setZValue(Z["trail"])
        self._scene.addItem(self._trail_item)

        self._ship_item = QGraphicsPolygonItem(QPolygonF([
            QPointF(0, -15), QPointF(7, 9), QPointF(0, 5), QPointF(-7, 9)]))
        self._ship_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self._ship_item.setZValue(Z["ship"])
        self._ship_item.setVisible(False)
        self._scene.addItem(self._ship_item)

        self._ais_items: Dict[int, AisItem] = {}
        self._ais_vectors: Dict[int, QGraphicsPathItem] = {}
        self._ais_selected: Optional[int] = None

        self._press_pos: Optional[QPoint] = None
        self._press_on_item = False
        self._fitted = False
        self.apply_theme("light")

    # --- map data -------------------------------------------------------------

    def set_map(self, data: MapData) -> None:
        self._map = data
        self._build_lod(0)
        self._update_lod(force=True)

    def has_map(self) -> bool:
        return self._map is not None

    def _build_lod(self, lod: int) -> None:
        if self._map is None or lod in self._built_lods:
            return
        self._built_lods.add(lod)
        for layer in self._map.layers:
            if layer.lod != lod:
                continue
            items = []
            for min_zoom, parts in layer.features:
                path = QPainterPath()
                if layer.kind == "poly":
                    path.setFillRule(Qt.FillRule.OddEvenFill)
                for part in parts:
                    poly = QPolygonF([QPointF(part[i], -part[i + 1])
                                      for i in range(0, len(part), 2)])
                    if layer.kind == "poly":
                        path.addPolygon(poly)
                        path.closeSubpath()
                    else:
                        path.addPolygon(poly)
                item = QGraphicsPathItem(path)
                item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                item.setAcceptHoverEvents(False)
                item.setZValue(Z.get(layer.name, 0))
                item.setVisible(False)
                self._scene.addItem(item)
                items.append((min_zoom, item))
            self._layer_items[(layer.name, lod)] = items
            self._style_layer(layer.name, items)

    def _style_layer(self, name: str, items) -> None:
        t = self._theme
        styles = {
            "land": (_cosmetic(t["land"], 1), QBrush(QColor(t["land"]))),
            "lakes": (_cosmetic(t["coast"], 1), QBrush(QColor(t["water"]))),
            "coastline": (_cosmetic(t["coast"], 1), QBrush(Qt.BrushStyle.NoBrush)),
            "rivers": (_cosmetic(t["river"], 1), QBrush(Qt.BrushStyle.NoBrush)),
            "borders": (_cosmetic(t["border"], 1.2, Qt.PenStyle.DashLine), QBrush(Qt.BrushStyle.NoBrush)),
            "states": (_cosmetic(t["state"], 1, Qt.PenStyle.DotLine), QBrush(Qt.BrushStyle.NoBrush)),
        }
        pen, brush = styles.get(name, (_cosmetic(t["coast"]), QBrush(Qt.BrushStyle.NoBrush)))
        if name == "rivers":
            # Major rivers (low min_zoom in Natural Earth) are drawn wider
            widths = [(3.0, 2.4), (4.0, 1.8), (5.0, 1.3)]
            pens = {w: _cosmetic(t["river"], w) for _, w in widths}
            pens[1.0] = _cosmetic(t["river"], 1.0)
            for min_zoom, item in items:
                w = next((w for limit, w in widths if min_zoom <= limit), 1.0)
                item.setPen(pens[w])
                item.setBrush(brush)
            return
        for _, item in items:
            item.setPen(pen)
            item.setBrush(brush)

    # --- zoom / level of detail -------------------------------------------------

    def px_per_degree(self) -> float:
        return self.transform().m11()

    def zoom_level(self) -> float:
        """Web-map style zoom level (0 = whole world in 256 px)."""
        return math.log2(max(self.px_per_degree(), 1e-9) * 360.0 / 256.0)

    def _min_px_per_degree(self) -> float:
        r = self._scene.sceneRect()
        vp = self.viewport().rect()
        return min(vp.width() / r.width(), vp.height() / r.height())

    def _update_lod(self, force: bool = False) -> None:
        if self._map is None:
            return
        z = self.zoom_level()
        lod = 1 if z >= DETAIL_ZOOM else 0
        bucket = int(z * 2)
        if not force and (lod, bucket) == self._lod_state:
            return
        self._lod_state = (lod, bucket)
        if lod == 1:
            self._build_lod(1)
        for (name, item_lod), items in self._layer_items.items():
            on = item_lod == lod
            for min_zoom, item in items:
                if on and name == "rivers":
                    # Show more (smaller) rivers as you zoom in
                    vis = min_zoom <= z + (2.0 if lod == 0 else 1.5)
                else:
                    vis = on
                if item.isVisible() != vis:
                    item.setVisible(vis)

    def fit_all(self) -> None:
        self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._update_lod()
        self.view_changed.emit()

    def set_view(self, lat: float, lon: float, zoom: float) -> None:
        """Center on (lat, lon) at a web-map zoom level (<= 0 means fit all)."""
        if zoom <= 0:
            self.fit_all()
            return
        ppd = 256.0 * (2 ** zoom) / 360.0
        ppd = max(self._min_px_per_degree(), min(MAX_PX_PER_DEG, ppd))
        self.resetTransform()
        self.scale(ppd, ppd)
        self.centerOn(to_scene(lat, lon))
        self._update_lod()
        self.view_changed.emit()

    def view_center(self) -> Tuple[float, float]:
        return from_scene(self.mapToScene(self.viewport().rect().center()))

    def center_on(self, lat: float, lon: float) -> None:
        self.centerOn(to_scene(lat, lon))
        self.view_changed.emit()

    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120.0
        if not steps:
            return
        factor = 1.25 ** steps
        ppd = self.px_per_degree()
        new = max(self._min_px_per_degree(), min(MAX_PX_PER_DEG, ppd * factor))
        if new != ppd:
            self.scale(new / ppd, new / ppd)
            self._update_lod()
            self.view_changed.emit()
        event.accept()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if not self._fitted and self.viewport().width() > 50:
            self._fitted = True
        elif self.px_per_degree() < self._min_px_per_degree():
            self.fit_all()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self.view_changed.emit()

    # --- mouse ----------------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._press_pos = event.position().toPoint()
        item = self.itemAt(self._press_pos)
        self._press_on_item = isinstance(item, (WaypointItem, AisItem, QGraphicsSimpleTextItem))
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if (event.button() == Qt.MouseButton.LeftButton and self._press_pos is not None
                and not self._press_on_item):
            moved = (event.position().toPoint() - self._press_pos).manhattanLength()
            if moved <= CLICK_TOLERANCE_PX:
                lat, lon = from_scene(self.mapToScene(event.position().toPoint()))
                if MAP_BBOX[1] <= lat <= MAP_BBOX[3] and MAP_BBOX[0] <= lon <= MAP_BBOX[2]:
                    self.map_clicked.emit(lat, lon)
        self._press_pos = None

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        item = self.itemAt(event.pos())
        if isinstance(item, (WaypointItem, AisItem)) or (
                isinstance(item, QGraphicsSimpleTextItem)
                and isinstance(item.parentItem(), (WaypointItem, AisItem))):
            super().contextMenuEvent(event)       # the item shows its own menu
            return
        lat, lon = from_scene(self.mapToScene(event.pos()))
        if MAP_BBOX[1] <= lat <= MAP_BBOX[3] and MAP_BBOX[0] <= lon <= MAP_BBOX[2]:
            self.map_menu.emit(lat, lon, event.globalPos())
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        super().mouseMoveEvent(event)
        lat, lon = from_scene(self.mapToScene(event.position().toPoint()))
        self.cursor_moved.emit(lat, lon)

    # --- waypoints --------------------------------------------------------------

    def set_waypoints(self, waypoints: List[Tuple[float, float]]) -> None:
        self._waypoints = list(waypoints)
        for item in self._wp_items:
            self._scene.removeItem(item)
        self._wp_items = []
        for i, (lat, lon) in enumerate(self._waypoints):
            item = WaypointItem(self, i)
            item.setPos(to_scene(lat, lon))
            self._scene.addItem(item)
            self._wp_items.append(item)
        self._style_waypoints()
        self._rebuild_route()

    def _on_waypoint_dragging(self, index: int, pos: QPointF) -> None:
        if 0 <= index < len(self._waypoints):
            self._waypoints[index] = from_scene(pos)
            self._rebuild_route()

    def _rebuild_route(self) -> None:
        path = QPainterPath()
        for i, (lat, lon) in enumerate(self._waypoints):
            p = to_scene(lat, lon)
            if i == 0:
                path.moveTo(p)
            else:
                path.lineTo(p)
        self._route_item.setPath(path)

    def _style_waypoints(self) -> None:
        t = self._theme
        for item in self._wp_items:
            item.setPen(_cosmetic(t["route"], 2))
            item.setBrush(QBrush(QColor(t["wp_fill"])))
            item.label.setBrush(QBrush(QColor(t["wp_text"])))

    # --- ship -------------------------------------------------------------------

    def set_ship(self, state, target: Optional[Tuple[float, float]] = None) -> None:
        if state is None:
            self._ship_item.setVisible(False)
            self._target_item.setPath(QPainterPath())
            return
        p = to_scene(state.lat, state.lon)
        self._ship_item.setPos(p)
        self._ship_item.setRotation(state.heading)
        self._ship_item.setVisible(True)
        if state.running and state.sog > 0.01:
            if not self._trail_pts or (
                    abs(self._trail_pts[-1].x() - p.x()) + abs(self._trail_pts[-1].y() - p.y())
                    > 2.0 / max(self.px_per_degree(), 1e-9)):
                self._trail_pts.append(p)
                self._rebuild_trail()
        path = QPainterPath()
        if target is not None and not state.finished:
            path.moveTo(p)
            path.lineTo(to_scene(*target))
        self._target_item.setPath(path)

    def clear_trail(self) -> None:
        self._trail_pts.clear()
        self._trail_item.setPath(QPainterPath())

    def _rebuild_trail(self) -> None:
        path = QPainterPath()
        if self._trail_pts:
            path.addPolygon(QPolygonF(list(self._trail_pts)))
        self._trail_item.setPath(path)

    # --- AIS contacts ---------------------------------------------------------------

    def set_ais(self, contacts) -> None:
        """
        contacts: iterable of objects with mmsi, lat, lon, cog, sog, status,
        ais_class, name. Items are reused, so this is cheap to call every tick.
        """
        from core.ais_sim import rhumb_destination
        t = self._theme
        seen = set()
        for c in contacts:
            seen.add(c.mmsi)
            item = self._ais_items.get(c.mmsi)
            if item is None:
                item = AisItem(self, c.mmsi)
                self._scene.addItem(item)
                self._ais_items[c.mmsi] = item
                vec = QGraphicsPathItem()
                vec.setZValue(Z["ais_vector"])
                vec.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                self._scene.addItem(vec)
                self._ais_vectors[c.mmsi] = vec
            item.set_symbol(c.status, c.ais_class)
            if not item._dragging:
                item.setPos(to_scene(c.lat, c.lon))
            moving = c.status == "underway"
            item.setRotation(c.cog if moving else 0.0)
            encrypted = bool(getattr(c, "encrypted", False))
            if encrypted:
                color = t["ais_enc"]      # encrypted (USCG EAIS): blue
            else:
                color = t["ais_static"] if not moving else (t["ais_b"] if c.ais_class == "B" else t["ais_a"])
            width = 2.5 if c.mmsi == self._ais_selected else 1.5
            item.setPen(_cosmetic(color, width))
            item.setBrush(QBrush(QColor(t["water"])))
            item.label.setText((c.name or str(c.mmsi)) + (" [E]" if encrypted else ""))
            item.label.setBrush(QBrush(QColor(t["wp_text"])))
            item.label.setRotation(-item.rotation())       # keep the name upright
            item.setToolTip(f"{c.name or '(no name)'}\nMMSI {c.mmsi} · Class {c.ais_class}\n"
                            f"{c.status} · {c.sog:.1f} kn · {c.cog:.1f}°"
                            + ("\nEncrypted (USCG EAIS)" if encrypted else ""))
            vec = self._ais_vectors[c.mmsi]
            path = QPainterPath()
            if moving and c.sog > 0 and not item._dragging:
                end = rhumb_destination(c.lat, c.lon, c.cog, c.sog * AIS_VECTOR_MINUTES / 60.0)
                path.moveTo(to_scene(c.lat, c.lon))
                path.lineTo(to_scene(*end))
            vec.setPath(path)
            vec.setPen(_cosmetic(color, 1.2, Qt.PenStyle.DashLine))
        for mmsi in list(self._ais_items):
            if mmsi not in seen:
                self._scene.removeItem(self._ais_items.pop(mmsi))
                self._scene.removeItem(self._ais_vectors.pop(mmsi))

    def select_ais(self, mmsi: Optional[int]) -> None:
        self._ais_selected = mmsi

    # --- frame --------------------------------------------------------------------

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        """Shade everything outside the map's coverage and outline it, so the
        data's cut edges read as the map border."""
        scene_rect = self._scene.sceneRect()
        if scene_rect.contains(rect):
            return
        outside = QPainterPath()
        outside.addRect(rect.united(scene_rect))
        inner = QPainterPath()
        inner.addRect(scene_rect)
        painter.save()
        painter.fillPath(outside.subtracted(inner), QBrush(QColor(self._theme["outside"])))
        painter.setPen(_cosmetic(self._theme["coast"], 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(scene_rect)
        painter.restore()

    # --- theme --------------------------------------------------------------------

    def apply_theme(self, theme: str) -> None:
        self._theme = THEMES.get(theme, THEMES["light"])
        t = self._theme
        self.setBackgroundBrush(QBrush(QColor(t["water"])))
        self.viewport().update()
        for (name, _lod), items in self._layer_items.items():
            self._style_layer(name, items)
        self._route_item.setPen(_cosmetic(t["route"], 2))
        self._target_item.setPen(_cosmetic(t["target"], 1.5, Qt.PenStyle.DashLine))
        self._trail_item.setPen(_cosmetic(t["trail"], 1.5))
        self._ship_item.setPen(_cosmetic("#000000" if theme != "dark" else "#ffffff", 1))
        self._ship_item.setBrush(QBrush(QColor(t["ship"])))
        self._style_waypoints()
