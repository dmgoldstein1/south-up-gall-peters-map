"""Geometry, coordinate transform, text-measurement, and collision primitives for print labeling."""
from __future__ import annotations

import math
import os
import sys
from typing import Any

from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle
from qgis.PyQt.QtGui import QFont, QFontMetricsF

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from themes import (
    PRINT_MAP_W_MM,
    PRINT_MAP_X_MM,
    PRINT_MAP_Y_MM,
)

LINE_SPACING_FACTOR = 1.04
MIN_COUNTRY_PT = 4.6
NDLSA_PT = 4.0

# Shared print marker geometry (mm) for National Capitals (squares) and Major Cities (circles).
CAPITAL_MARKER_SIZE_MM = 1.05
CAPITAL_MARKER_OUTLINE_MM = 0.16
CITY_MARKER_SIZE_MM = 0.85
CITY_MARKER_OUTLINE_MM = 0.15
CAPITAL_MARKER_HALF_VISUAL_MM = CAPITAL_MARKER_SIZE_MM / 2.0 + CAPITAL_MARKER_OUTLINE_MM
CITY_MARKER_HALF_VISUAL_MM = CITY_MARKER_SIZE_MM / 2.0 + CITY_MARKER_OUTLINE_MM
CAPITAL_MARKER_PAD_MM = 1.15
CITY_MARKER_PAD_MM = 1.00


class MapTransform:
    """Exact invertible mapping between Gall-Peters meters and south-up print page millimeters."""

    def __init__(self, gx_min: float, gx_max: float, gy_min: float, gy_max: float) -> None:
        self.gx_min = gx_min
        self.gx_max = gx_max
        self.gy_min = gy_min
        self.gy_max = gy_max
        self.mx_c = (gx_min + gx_max) / 2.0
        self.my_c = (gy_min + gy_max) / 2.0
        self.pole_y = max(abs(gy_min), abs(gy_max), 1.0)
        self.map_x = PRINT_MAP_X_MM
        self.map_y = PRINT_MAP_Y_MM
        self.map_w = PRINT_MAP_W_MM
        self.map_h = self.map_w * (gy_max - gy_min) / (gx_max - gx_min)
        self.scale_x = self.map_w / (gx_max - gx_min)
        self.scale_y = self.map_h / (gy_max - gy_min)

    def m_to_mm(self, mx: float, my: float) -> tuple[float, float]:
        px = self.map_x + self.map_w / 2.0 - (mx - self.mx_c) * self.scale_x
        py = self.map_y + self.map_h / 2.0 + (my - self.my_c) * self.scale_y
        return px, py

    def mm_to_m(self, px: float, py: float) -> tuple[float, float]:
        mx = self.mx_c - (px - (self.map_x + self.map_w / 2.0)) / self.scale_x
        my = self.my_c + (py - (self.map_y + self.map_h / 2.0)) / self.scale_y
        return mx, my

    def mm_to_lat(self, py: float) -> float:
        """Return exact geographic latitude (degrees) for a page Y millimeter on Gall-Peters."""
        _, my = self.mm_to_m(self.map_x + self.map_w / 2.0, py)
        ratio = max(-1.0, min(1.0, my / self.pole_y))
        return math.degrees(math.asin(ratio))


def _geojson_ring_to_mm(ring: list[list[float]], tf: MapTransform) -> list[QgsPointXY]:
    return [QgsPointXY(*tf.m_to_mm(pt[0], pt[1])) for pt in ring if len(pt) >= 2]


def geojson_to_mm_qgsgeom(geom_dict: dict[str, Any], tf: MapTransform) -> tuple[QgsGeometry, QgsGeometry]:
    """Convert a GeoJSON Polygon/MultiPolygon into (full_mm_geom, largest_part_mm_geom)."""
    full_g, parts = _geojson_to_mm_parts(geom_dict, tf)
    if not parts:
        return QgsGeometry(), QgsGeometry()
    return full_g, parts[0]


def _geojson_to_mm_parts(
    geom_dict: dict[str, Any], tf: MapTransform
) -> tuple[QgsGeometry, list[QgsGeometry]]:
    """Convert GeoJSON Polygon/MultiPolygon to (full_mm_geom, parts_sorted_desc_by_area)."""
    gtype = geom_dict.get("type")
    coords = geom_dict.get("coordinates") or []
    poly_rings_list: list[list[list[QgsPointXY]]] = []
    if gtype == "Polygon" and coords:
        poly_rings_list.append([_geojson_ring_to_mm(r, tf) for r in coords])
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly:
                poly_rings_list.append([_geojson_ring_to_mm(r, tf) for r in poly])

    parts: list[QgsGeometry] = []
    for rings in poly_rings_list:
        if rings and len(rings[0]) >= 4:
            g = QgsGeometry.fromPolygonXY(rings)
            if not g.isGeosValid():
                g = g.makeValid()
            if not g.isEmpty():
                parts.append(g)

    if not parts:
        return QgsGeometry(), []

    parts.sort(key=lambda g: -g.area())
    if len(parts) == 1:
        return parts[0], parts

    full = QgsGeometry.collectGeometry(parts)
    if not full.isGeosValid():
        full = full.makeValid()
    return full, parts


def wrap_text_candidates(name: str, lat: float = 0.0) -> list[str]:
    """Generate latitude-aware 1-, 2-, and 3-line balanced word-wrap candidates."""
    words = name.split()
    if len(words) <= 1:
        return [name]

    best_2 = None
    best_2_score = 1e9
    for i in range(1, len(words)):
        l1 = " ".join(words[:i])
        l2 = " ".join(words[i:])
        score = max(len(l1), len(l2)) + 0.15 * abs(len(l1) - len(l2))
        if score < best_2_score:
            best_2_score = score
            best_2 = f"{l1}\n{l2}"

    best_3 = None
    if len(words) >= 3 and len(name) >= 16:
        best_3_score = 1e9
        for i in range(1, len(words) - 1):
            for j in range(i + 1, len(words)):
                l1 = " ".join(words[:i])
                l2 = " ".join(words[i:j])
                l3 = " ".join(words[j:])
                score = max(len(l1), len(l2), len(l3)) + 0.1 * (
                    abs(len(l1) - len(l2)) + abs(len(l2) - len(l3))
                )
                if score < best_3_score:
                    best_3_score = score
                    best_3 = f"{l1}\n{l2}\n{l3}"

    ordered: list[str] = []
    if abs(lat) < 30.0:
        for cand in (best_3 if len(name) >= 22 else None, best_2, name, best_3):
            if cand and cand not in ordered:
                ordered.append(cand)
    else:
        for cand in (name, best_2, best_3):
            if cand and cand not in ordered:
                ordered.append(cand)
    return ordered


def measure_text_mm(
    text: str,
    pt_size: float,
    bold: bool = True,
    italic: bool = False,
    letter_spacing_pt: float = 0.0,
) -> tuple[float, float]:
    """Measure exact (width_mm, height_mm) of a single- or multi-line DejaVu Sans label."""
    font = QFont("DejaVu Sans")
    font.setBold(bold)
    font.setItalic(italic)
    ref_pt = 100.0
    font.setPointSizeF(ref_pt)
    if letter_spacing_pt > 0.0:
        font.setLetterSpacing(QFont.AbsoluteSpacing, letter_spacing_pt * (ref_pt / pt_size))
    fm = QFontMetricsF(font)
    lines = text.split("\n")
    px_to_mm = (pt_size / ref_pt) * (25.4 / 96.0)
    max_w_px = max(fm.horizontalAdvance(ln) for ln in lines)
    line_h_px = fm.height()
    w_mm = max_w_px * px_to_mm * 1.06
    h_mm = (line_h_px * (1.0 + (len(lines) - 1) * LINE_SPACING_FACTOR)) * px_to_mm * 1.05
    return w_mm, h_mm


def box_from_center(
    cx: float, cy: float, w: float, h: float, pad_x: float = 0.0, pad_y: float = 0.0
) -> tuple[float, float, float, float]:
    hw = w / 2.0 + pad_x
    hh = h / 2.0 + pad_y
    return (cx - hw, cy - hh, cx + hw, cy + hh)


def boxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _orient(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def segments_intersect(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
) -> bool:
    """Return True if closed line segments p1-p2 and q1-q2 intersect."""
    if max(p1[0], p2[0]) < min(q1[0], q2[0]) or max(q1[0], q2[0]) < min(p1[0], p2[0]):
        return False
    if max(p1[1], p2[1]) < min(q1[1], q2[1]) or max(q1[1], q2[1]) < min(p1[1], p2[1]):
        return False
    o1 = _orient(p1[0], p1[1], p2[0], p2[1], q1[0], q1[1])
    o2 = _orient(p1[0], p1[1], p2[0], p2[1], q2[0], q2[1])
    o3 = _orient(q1[0], q1[1], q2[0], q2[1], p1[0], p1[1])
    o4 = _orient(q1[0], q1[1], q2[0], q2[1], p2[0], p2[1])
    return (o1 * o2 <= 0.0) and (o3 * o4 <= 0.0)


def segment_hits_box(
    p1: tuple[float, float],
    p2: tuple[float, float],
    box: tuple[float, float, float, float],
) -> bool:
    """Return True if line segment p1-p2 intersects or enters rectangle box."""
    x0, y0, x1, y1 = box
    if max(p1[0], p2[0]) < x0 or min(p1[0], p2[0]) > x1:
        return False
    if max(p1[1], p2[1]) < y0 or min(p1[1], p2[1]) > y1:
        return False
    if (x0 <= p1[0] <= x1 and y0 <= p1[1] <= y1) or (x0 <= p2[0] <= x1 and y0 <= p2[1] <= y1):
        return True
    edges = [
        ((x0, y0), (x1, y0)),
        ((x1, y0), (x1, y1)),
        ((x1, y1), (x0, y1)),
        ((x0, y1), (x0, y0)),
    ]
    return any(segments_intersect(p1, p2, e1, e2) for e1, e2 in edges)


def clip_leader_from_box(
    cx: float, cy: float, w: float, h: float, ax: float, ay: float
) -> tuple[float, float]:
    """Compute exact start point on the label box perimeter facing anchor (ax, ay)."""
    dx = ax - cx
    dy = ay - cy
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return cx, cy
    hw = w / 2.0 + 0.65
    hh = h / 2.0 + 0.48
    tx = hw / abs(dx) if abs(dx) > 1e-6 else 1e9
    ty = hh / abs(dy) if abs(dy) > 1e-6 else 1e9
    t = min(tx, ty, 1.0)
    return cx + dx * t, cy + dy * t


def preferred_font_ladder(tier: int, kind: str) -> list[float]:
    """Return descending candidate font sizes (pt) matching Wikipedia's 5-tier scale."""
    if kind == "ndlsa":
        return [NDLSA_PT]
    if kind == "antarctica":
        return [14.0, 12.8]
    if kind == "territory":
        if tier == 1:
            return [10.4, 9.4, 8.4]
        if tier <= 3:
            return [6.8, 6.0, 5.2]
        return [5.2, 4.8, MIN_COUNTRY_PT]
    if tier == 1:
        return [13.8, 12.8, 11.8]
    if tier == 2:
        return [10.2, 9.2, 8.4, 7.6]
    if tier == 3:
        return [7.6, 6.8, 6.2, 5.6]
    if tier == 4:
        return [6.0, 5.4, 5.0, 4.8]
    return [4.9, 4.7, MIN_COUNTRY_PT]


def preferred_tracking_candidates(_tier: int, _kind: str, _canonical: str) -> list[float]:
    """Use zero Qt letter-spacing so PDF text halos (QPainterPath::addText) align 100% with glyphs."""
    return [0.0]


def compute_interior_anchor(largest_geom: QgsGeometry) -> tuple[float, float]:
    """Compute pole of inaccessibility (guaranteed interior visual center) in page mm."""
    poi_geom, _radius = largest_geom.poleOfInaccessibility(0.35)
    if poi_geom and not poi_geom.isEmpty():
        pt = poi_geom.asPoint()
        if largest_geom.contains(pt):
            return pt.x(), pt.y()
    pos_geom = largest_geom.pointOnSurface()
    if pos_geom and not pos_geom.isEmpty():
        pt = pos_geom.asPoint()
        return pt.x(), pt.y()
    c = largest_geom.centroid().asPoint()
    return c.x(), c.y()


def _point_land_owner(
    px: float, py: float, all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]]
) -> str | None:
    """Return the polygon ID containing (px, py), or None if in open ocean."""
    pt = QgsPointXY(px, py)
    for oid, bb, g in all_poly_index:
        if bb.xMinimum() <= px <= bb.xMaximum() and bb.yMinimum() <= py <= bb.yMaximum() and g.contains(pt):
            return oid
    return None


def _adjacent_polygon_ids(
    target: dict[str, Any], all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]]
) -> set[str]:
    """Return IDs of polygons that directly share a border (<= 0.4 mm) with target's own polygon."""
    full_g: QgsGeometry = target["full_geom"]
    bb = full_g.boundingBox()
    expanded = QgsRectangle(bb.xMinimum() - 0.8, bb.yMinimum() - 0.8, bb.xMaximum() + 0.8, bb.yMaximum() + 0.8)
    adj: set[str] = {target["id"]}
    for oid, obb, og in all_poly_index:
        if oid == target["id"] or not obb.intersects(expanded):
            continue
        if full_g.distance(og) <= 0.4:
            adj.add(oid)
    return adj


def _point_in_land(px: float, py: float, land_index: list[tuple[QgsRectangle, QgsGeometry]]) -> bool:
    pt = QgsPointXY(px, py)
    for bb, g in land_index:
        if bb.xMinimum() <= px <= bb.xMaximum() and bb.yMinimum() <= py <= bb.yMaximum() and g.contains(pt):
            return True
    return False


def _sample_boundary_points(geom: QgsGeometry, max_pts: int = 12) -> list[tuple[float, float]]:
    """Sample evenly spaced points along the exterior ring of a polygon for coastal search."""
    rings = geom.asPolygon()
    if not rings or len(rings[0]) < 3:
        return []
    exterior = QgsGeometry.fromPolylineXY(rings[0])
    length = exterior.length()
    if length <= 0.0:
        return []
    pts: list[tuple[float, float]] = []
    for k in range(max_pts):
        interp = exterior.interpolate((k + 0.5) * length / max_pts)
        if interp and not interp.isEmpty():
            p = interp.asPoint()
            pts.append((p.x(), p.y()))
    return pts
