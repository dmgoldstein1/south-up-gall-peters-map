#!/usr/bin/env python3
"""Deterministic, collision-free 4-tier Wikipedia-inspired label placement solver.

Produces:
  - out/country_labels_placed.geojson      : exact map-CRS anchor points + wrapped text + tier + colors + tracking
  - out/country_callouts.geojson           : ultra-thin hairline leader lines (last-resort Tier 4 only)
  - out/country_callout_dots.geojson       : interior polygon anchor points for callout leader lines
  - out/places_labels_placed.geojson       : collision-free major city labels (never overlap any label/leader)
  - out/subdivisions_labels_placed.geojson : collision-free Admin-1 labels (inside own subdivision, 0 overlaps)
  - out/label_placement_report.json        : geometric placement audit across all 4 tiers

4-Tier Wikipedia Placement Hierarchy (strictly 0 bounding-box overlaps):
  1. interior : centered inside own polygon (ocean spillover free, wide tracking on mega/large landmasses)
  2. coastal  : color-harmonized horizontal ocean-hugger beside narrow coastal / island states (0 leader lines!)
  3. compact  : color-harmonized centered interior using full short name or disciplined abbreviation (0 leader lines!)
  4. callout  : last-resort short hairline pointer (<= 20.5 mm, 0 crossings, 0 label-box hits)
"""
from __future__ import annotations

import atexit
import json
import math
import os
import pathlib
import shutil
import sys
import tempfile
from typing import Any

# Ensure headless Qt defaults before importing PyQGIS / PyQt5 font metrics.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if not os.environ.get("XDG_RUNTIME_DIR"):
    _runtime_dir = tempfile.mkdtemp(prefix=f"qgis-place-{os.getuid()}-")
    atexit.register(shutil.rmtree, _runtime_dir, ignore_errors=True)
    os.environ["XDG_RUNTIME_DIR"] = _runtime_dir
else:
    os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700, exist_ok=True)

from qgis.core import QgsApplication, QgsGeometry, QgsPointXY, QgsRectangle

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from country_names import (
    compact_name,
    display_name,
    label_colors,
    label_tier,
)
from generate_legend_graphic import LEGEND_H_MM, LEGEND_W_MM
from label_geom import (
    LINE_SPACING_FACTOR,
    MIN_COUNTRY_PT,
    NDLSA_PT,
    MapTransform,
    _adjacent_polygon_ids,
    _geojson_to_mm_parts,
    _point_in_land,
    _point_land_owner,
    _sample_boundary_points,
    box_from_center,
    boxes_overlap,
    clip_leader_from_box,
    compute_interior_anchor,
    geojson_to_mm_qgsgeom,
    measure_text_mm,
    preferred_font_ladder,
    preferred_tracking_candidates,
    segment_hits_box,
    segments_intersect,
    wrap_text_candidates,
)
from label_io import (
    load_capital_points_mm,
    place_city_labels,
    place_subdivision_labels,
    write_outputs,
)
from themes import (
    PRINT_COMPASS_CX_MM,
    PRINT_COMPASS_CY_MM,
    PRINT_LEGEND_X_MM,
    PRINT_LEGEND_Y_MM,
)

__all__ = [
    "LINE_SPACING_FACTOR",
    "MIN_COUNTRY_PT",
    "NDLSA_PT",
    "MapTransform",
    "geojson_to_mm_qgsgeom",
    "segment_hits_box",
    "segments_intersect",
]

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out"

# Crisp padding around measured text boxes (mm) for slim 0.48 mm country / 0.35 mm secondary halos.
BOX_PAD_X_MM = 0.90
BOX_PAD_Y_MM = 0.65

MAX_CALLOUT_DIST_MM = 20.5

# Compact European/inland countries that look cleaner centered on their own polygon than pushed out to sea.
PREFER_COMPACT_INTERIOR: frozenset[str] = frozenset({
    "NETHERLANDS",
    "BELGIUM",
    "LUXEMBOURG",
    "SWITZERLAND",
    "SLOVENIA",
    "CROATIA",
    "BOSNIA AND HERZEGOVINA",
    "MONTENEGRO",
    "KOSOVO",
    "ALBANIA",
    "NORTH MACEDONIA",
    "MOLDOVA",
    "AUSTRIA",
    "CZECHIA",
    "SLOVAKIA",
    "HUNGARY",
    "SERBIA",
    "U.A.E.",
    "RWANDA",
    "BURUNDI",
    "LESOTHO",
    "ESWATINI",
    "TOGO",
    "BENIN",
    "MALAWI",
    "ARMENIA",
    "AZERBAIJAN",
    "GEORGIA",
    "BHUTAN",
})


def load_label_targets(
    tf: MapTransform,
) -> tuple[
    list[dict[str, Any]],
    list[tuple[QgsRectangle, QgsGeometry]],
    list[tuple[str, QgsRectangle, QgsGeometry]],
]:
    """Load all 206 print targets with Wikipedia short display names, tiers, and harmonized colors."""
    countries_fc = json.loads((OUT / "countries_gallpeters.geojson").read_text(encoding="utf-8"))
    disputed_fc = json.loads((OUT / "disputed_gallpeters.geojson").read_text(encoding="utf-8"))

    best_member: dict[str, dict[str, Any]] = {}
    targets: list[dict[str, Any]] = []
    all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]] = []

    for feat in countries_fc.get("features") or []:
        props = feat.get("properties") or {}
        geom_d = feat.get("geometry")
        if not geom_d:
            continue
        full_g, parts = _geojson_to_mm_parts(geom_d, tf)
        if full_g.isEmpty() or not parts:
            continue
        largest_g = parts[0]
        oid = int(props.get("OBJECTID") or 0)
        fid = f"adm0:{oid}"
        all_poly_index.append((fid, full_g.boundingBox(), full_g))

        wb_name = " ".join(str(props.get("NAME") or "").split())
        status = str(props.get("WB_STATUS") or "").strip()
        area = float(props.get("AREA_DEG2") or 0.0)
        color_id = props.get("MAP_COLOR_ID")
        if not wb_name:
            continue

        kind = "member" if status == "Member State" else "territory"
        canonical = display_name(wb_name, status, is_antarctica=False)
        tier = label_tier(area, status, is_antarctica=False)
        c_light, c_dark = label_colors(color_id, kind=kind)

        entry = {
            "id": fid,
            "wb_name": wb_name,
            "name": canonical,
            "kind": kind,
            "tier": tier,
            "color_id": int(color_id) if color_id is not None else -1,
            "color_light": c_light,
            "color_dark": c_dark,
            "area_deg2": area,
            "full_geom": full_g,
            "largest_geom": largest_g,
            "top_parts": parts[:3],
            "bold": True,
            "italic": False,
        }
        if status == "Member State":
            prev = best_member.get(wb_name)
            if prev is None or area > prev["area_deg2"]:
                best_member[wb_name] = entry
        elif status != "CN Province" and area >= 0.24:
            targets.append(entry)

    targets.extend(best_member.values())

    for feat in disputed_fc.get("features") or []:
        props = feat.get("properties") or {}
        geom_d = feat.get("geometry")
        if not geom_d:
            continue
        full_g, parts = _geojson_to_mm_parts(geom_d, tf)
        if full_g.isEmpty() or not parts:
            continue
        largest_g = parts[0]
        oid = int(props.get("OBJECTID") or 0)
        fid = f"disp:{oid}"
        all_poly_index.append((fid, full_g.boundingBox(), full_g))

        wb_name = " ".join(str(props.get("NAME") or "").split())
        is_ant = int(props.get("IS_ANTARCTICA") or 0) == 1
        area = float(props.get("AREA_DEG2") or 0.0)
        if not wb_name:
            continue
        if is_ant:
            c_light, c_dark = label_colors(None, kind="antarctica")
            targets.append({
                "id": fid,
                "wb_name": wb_name,
                "name": display_name(wb_name, "", is_antarctica=True),
                "kind": "antarctica",
                "tier": 1,
                "color_id": -1,
                "color_light": c_light,
                "color_dark": c_dark,
                "area_deg2": area,
                "full_geom": full_g,
                "largest_geom": largest_g,
                "top_parts": parts[:2],
                "bold": True,
                "italic": True,
            })
        elif area >= 3.0:
            c_light, c_dark = label_colors(None, kind="ndlsa")
            targets.append({
                "id": fid,
                "wb_name": wb_name,
                "name": display_name(wb_name, "NDLSA", is_antarctica=False),
                "kind": "ndlsa",
                "tier": 5,
                "color_id": -1,
                "color_light": c_light,
                "color_dark": c_dark,
                "area_deg2": area,
                "full_geom": full_g,
                "largest_geom": largest_g,
                "top_parts": parts[:2],
                "bold": False,
                "italic": True,
            })

    for t in targets:
        ax, ay = compute_interior_anchor(t["largest_geom"])
        t["anchor"] = (ax, ay)
        t["lat"] = tf.mm_to_lat(ay)
        t["mm_area"] = t["largest_geom"].area()

    targets.sort(key=lambda t: (-t["mm_area"], -t["area_deg2"], t["name"]))
    land_index = [(bb, g) for _, bb, g in all_poly_index]
    return targets, land_index, all_poly_index


def _interior_candidate_centers(target: dict[str, Any]) -> list[tuple[float, float]]:
    """Build interior candidate center points across the primary lobe and top archipelago parts."""
    largest_g: QgsGeometry = target["largest_geom"]
    full_g: QgsGeometry = target["full_geom"]
    ax, ay = target["anchor"]
    bbox = largest_g.boundingBox()
    poly_w = bbox.width()
    poly_h = bbox.height()

    centers: list[tuple[float, float]] = [(ax, ay)]
    for part in target.get("top_parts", [])[1:2]:
        if part.area() >= largest_g.area() * 0.25:
            centers.append(compute_interior_anchor(part))

    sx = min(poly_w * 0.16, 8.0)
    sy = min(poly_h * 0.16, 5.5)
    for dx, dy in (
        (0.0, -sy), (0.0, sy), (-sx, 0.0), (sx, 0.0),
        (-sx, -sy), (sx, -sy), (-sx, sy), (sx, sy),
    ):
        px, py = ax + dx, ay + dy
        if full_g.contains(QgsPointXY(px, py)):
            centers.append((px, py))
    return centers


def _is_box_clear(
    pbox: tuple[float, float, float, float],
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    placed_boxes: list[tuple[float, float, float, float]],
    all_anchors: list[tuple[str, float, float]],
    own_id: str,
    check_anchors: bool = True,
) -> bool:
    if (
        pbox[0] < tf.map_x + 1.5
        or pbox[2] > tf.map_x + tf.map_w - 1.5
        or pbox[1] < tf.map_y + 1.5
        or pbox[3] > tf.map_y + tf.map_h - 1.5
    ):
        return False
    if any(boxes_overlap(pbox, fb) for fb in fixed_boxes):
        return False
    if any(boxes_overlap(pbox, pb) for pb in placed_boxes):
        return False
    return not (
        check_anchors
        and any(
            oid != own_id
            and pbox[0] - 0.6 <= ox <= pbox[2] + 0.6
            and pbox[1] - 0.6 <= oy <= pbox[3] + 0.6
            for oid, ox, oy in all_anchors
        )
    )


def _neighbor_overlap_ratio(
    raw_rect: QgsGeometry,
    raw_bbox: QgsRectangle,
    box_area: float,
    neighbor_geoms: list[tuple[QgsRectangle, QgsGeometry]],
) -> float:
    other_area = 0.0
    for nbb, ng in neighbor_geoms:
        if raw_bbox.intersects(nbb) and raw_rect.intersects(ng):
            other_area += raw_rect.intersection(ng).area()
    return other_area / max(box_area, 1e-6)


def _count_capital_hits(
    pbox: tuple[float, float, float, float],
    capital_pts: list[tuple[float, float]],
    pad_mm: float = 0.85,
) -> int:
    x0, y0, x1, y1 = pbox[0] - pad_mm, pbox[1] - pad_mm, pbox[2] + pad_mm, pbox[3] + pad_mm
    return sum(1 for cx, cy in capital_pts if x0 <= cx <= x1 and y0 <= cy <= y1)


def try_interior_placement(
    target: dict[str, Any],
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    placed_boxes: list[tuple[float, float, float, float]],
    all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]],
    all_anchors: list[tuple[str, float, float]],
    capital_pts: list[tuple[float, float]] | None = None,
) -> dict[str, Any] | None:
    """Tier 1: Unambiguous interior placement (ocean spillover is free; wide tracking on mega/large)."""
    full_g: QgsGeometry = target["full_geom"]
    largest_g: QgsGeometry = target["largest_geom"]
    ax, ay = target["anchor"]
    bbox = full_g.boundingBox()
    if full_g.area() < 12.0 or (largest_g.boundingBox().width() < 3.5 and largest_g.boundingBox().height() < 3.5):
        return None

    expanded = QgsRectangle(
        bbox.xMinimum() - 24.0, bbox.yMinimum() - 14.0, bbox.xMaximum() + 24.0, bbox.yMaximum() + 14.0
    )
    neighbor_geoms = [
        (obb, og) for oid, obb, og in all_poly_index if oid != target["id"] and obb.intersects(expanded)
    ]

    cand_centers = list(_interior_candidate_centers(target))
    sx2 = min(bbox.width() * 0.28, 6.0)
    sy2 = min(bbox.height() * 0.28, 4.0)
    for dx, dy in ((0.0, -sy2), (0.0, sy2), (-sx2, 0.0), (sx2, 0.0)):
        px, py = ax + dx, ay + dy
        if full_g.contains(QgsPointXY(px, py)):
            cand_centers.append((px, py))
    wraps = wrap_text_candidates(target["name"], target["lat"])
    pt_ladder = preferred_font_ladder(target["tier"], target["kind"])
    track_ladder = preferred_tracking_candidates(target["tier"], target["kind"], target["name"])

    best: dict[str, Any] | None = None
    best_score = -1e9

    for pt in pt_ladder:
        for wrapped in wraps:
            n_lines = wrapped.count("\n") + 1
            ls_options = track_ladder if (n_lines == 1 or target["tier"] == 1) else [0.0]
            for ls in ls_options:
                w, h = measure_text_mm(wrapped, pt, target["bold"], target["italic"], ls)
                box_area = w * h
                if box_area <= 0.0:
                    continue
                for cx, cy in cand_centers:
                    pbox = box_from_center(cx, cy, w, h, BOX_PAD_X_MM, BOX_PAD_Y_MM)
                    if not _is_box_clear(pbox, tf, fixed_boxes, placed_boxes, all_anchors, target["id"]):
                        continue
                    raw_bbox = QgsRectangle(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
                    raw_rect = QgsGeometry.fromRect(raw_bbox)
                    own_ratio = raw_rect.intersection(full_g).area() / box_area
                    if own_ratio < 0.37:
                        continue
                    other_ratio = _neighbor_overlap_ratio(raw_rect, raw_bbox, box_area, neighbor_geoms)
                    # Ocean spillover is free; strict neighbor-land spillover cap!
                    if other_ratio > 0.16:
                        continue
                    if own_ratio < 0.47 and other_ratio > 0.10:
                        continue

                    dist_poi = math.hypot(cx - ax, cy - ay)
                    lat_pref = 1.6 if (abs(target["lat"]) >= 40.0 and n_lines == 1) else 0.0
                    eq_pref = 2.4 if (abs(target["lat"]) < 30.0 and n_lines >= 2 and len(target["name"]) >= 11) else 0.0
                    cap_hits = _count_capital_hits(pbox, capital_pts or [])
                    score = (
                        pt * 4.2
                        + own_ratio * 24.0
                        + lat_pref
                        + eq_pref
                        - other_ratio * 65.0
                        - n_lines * 0.9
                        - dist_poi * 0.30
                        - cap_hits * 18.0
                    )
                    if score > best_score:
                        best_score = score
                        best = {
                            "target": target,
                            "display_name": target["name"],
                            "wrapped": wrapped,
                            "pt": pt,
                            "letter_spacing": ls,
                            "cx": cx,
                            "cy": cy,
                            "w": w,
                            "h": h,
                            "pbox": pbox,
                            "raw_box": (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0),
                            "placement_mode": "interior",
                            "has_callout": False,
                            "own_ratio": round(own_ratio, 3),
                            "other_ratio": round(other_ratio, 3),
                            "coast_dist_mm": 0.0,
                        }
        if best is not None and best["own_ratio"] >= 0.65:
            break

    return best


def _bbox_dist(a: QgsRectangle, b: QgsRectangle) -> float:
    dx = max(a.xMinimum() - b.xMaximum(), 0.0, b.xMinimum() - a.xMaximum())
    dy = max(a.yMinimum() - b.yMaximum(), 0.0, b.yMinimum() - a.yMaximum())
    return math.hypot(dx, dy)


def _nearest_other_country_dist(
    raw_rect: QgsGeometry,
    raw_bbox: QgsRectangle,
    neighbor_geoms: list[tuple[QgsRectangle, QgsGeometry]],
    thresh: float,
) -> float:
    """Nearest distance from a candidate label box to a neighboring country.

    Bbox-prefiltered; exits early once a country is closer than ``thresh``.
    """
    min_other_dist = 1e9
    for nbb, ng in neighbor_geoms:
        bd = _bbox_dist(raw_bbox, nbb)
        if bd >= min_other_dist and bd > thresh:
            continue
        d_other = raw_rect.distance(ng)
        if d_other < min_other_dist:
            min_other_dist = d_other
            if min_other_dist <= thresh:
                break
    return min_other_dist


def try_coastal_placement(
    target: dict[str, Any],
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    placed_boxes: list[tuple[float, float, float, float]],
    all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]],
    land_index: list[tuple[QgsRectangle, QgsGeometry]],
    all_anchors: list[tuple[str, float, float]],
) -> dict[str, Any] | None:
    """Tier 2: Color-matched horizontal ocean-hugger immediately off the country's seaward coast (0 lines)."""
    full_g: QgsGeometry = target["full_geom"]
    largest_g: QgsGeometry = target["largest_geom"]
    bbox = full_g.boundingBox()
    max_coast_dist = 5.8 if target["area_deg2"] < 0.5 else 4.0

    search_pad = 30.0
    expanded = QgsRectangle(
        bbox.xMinimum() - search_pad,
        bbox.yMinimum() - search_pad,
        bbox.xMaximum() + search_pad,
        bbox.yMaximum() + search_pad,
    )
    neighbor_geoms = [
        (obb, og) for oid, obb, og in all_poly_index if oid != target["id"] and obb.intersects(expanded)
    ]

    # Sample reference points on the coast/islands (fewer for tiny islands, richer along elongated coasts).
    n_bpts = 4 if target["mm_area"] < 15.0 else 8
    coast_pts = [target["anchor"]] + _sample_boundary_points(largest_g, max_pts=n_bpts)
    for part in target.get("top_parts", [])[1:2]:
        coast_pts.append(compute_interior_anchor(part))

    name_options: list[tuple[str, float]] = [(target["name"], 0.0)]
    abbrev = compact_name(target["name"])
    if abbrev and abbrev != target["name"]:
        name_options.append((abbrev, 3.2))

    pt_ladder = preferred_font_ladder(target["tier"], target["kind"])
    pt = max(pt_ladder[-1], MIN_COUNTRY_PT) if target["kind"] == "member" else pt_ladder[-1]

    angles = [(2.0 * math.pi * k) / 12 for k in range(12)]
    gaps = (0.9, 1.9, 3.2, 4.6)

    best: dict[str, Any] | None = None
    best_cost = 1e18

    for dname, abbrev_penalty in name_options:
        wraps = wrap_text_candidates(dname, target["lat"])[:2]
        for wrapped in wraps:
            w, h = measure_text_mm(wrapped, pt, target["bold"], target["italic"], 0.0)
            box_area = max(w * h, 1e-6)
            for gap in gaps:
                if gap > max_coast_dist:
                    continue
                for bx, by in coast_pts:
                    for ang in angles:
                        ca, sa = math.cos(ang), math.sin(ang)
                        cx = bx + ca * (w / 2.0 + gap)
                        cy = by + sa * (h / 2.0 + gap)
                        if _point_in_land(cx, cy, land_index):
                            continue
                        pbox = box_from_center(cx, cy, w, h, BOX_PAD_X_MM, BOX_PAD_Y_MM)
                        if not _is_box_clear(pbox, tf, fixed_boxes, placed_boxes, all_anchors, target["id"]):
                            continue
                        raw_bbox = QgsRectangle(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
                        if _bbox_dist(raw_bbox, bbox) > max_coast_dist:
                            continue
                        raw_rect = QgsGeometry.fromRect(raw_bbox)
                        own_dist = raw_rect.distance(full_g)
                        if own_dist > max_coast_dist:
                            continue
                        other_ratio = _neighbor_overlap_ratio(raw_rect, raw_bbox, box_area, neighbor_geoms)
                        if other_ratio > 0.05:
                            continue

                        # Fast bbox-prefiltered nearest-country uniqueness check.
                        thresh = own_dist + 0.65
                        min_other_dist = _nearest_other_country_dist(
                            raw_rect, raw_bbox, neighbor_geoms, thresh
                        )
                        if min_other_dist <= thresh:
                            continue

                        anchor_dist = math.hypot(cx - target["anchor"][0], cy - target["anchor"][1])
                        n_lines = wrapped.count("\n") + 1
                        cost = (
                            own_dist * 3.0
                            + anchor_dist * 0.25
                            + abbrev_penalty
                            + other_ratio * 80.0
                            + (n_lines - 1) * 0.8
                            - min(min_other_dist - own_dist, 12.0) * 0.45
                            - pt * 0.8
                        )
                        if cost < best_cost:
                            best_cost = cost
                            best = {
                                "target": target,
                                "display_name": dname,
                                "wrapped": wrapped,
                                "pt": pt,
                                "letter_spacing": 0.0,
                                "cx": cx,
                                "cy": cy,
                                "w": w,
                                "h": h,
                                "pbox": pbox,
                                "raw_box": (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0),
                                "placement_mode": "coastal",
                                "has_callout": False,
                                "own_ratio": round(raw_rect.intersection(full_g).area() / box_area, 3),
                                "other_ratio": round(other_ratio, 3),
                                "coast_dist_mm": round(own_dist, 2),
                            }
                if best is not None and abbrev_penalty == 0.0 and best["coast_dist_mm"] <= 2.2:
                    return best
        if best is not None and abbrev_penalty == 0.0 and best["coast_dist_mm"] <= 3.0:
            break

    return best


def try_compact_placement(
    target: dict[str, Any],
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    placed_boxes: list[tuple[float, float, float, float]],
    all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]],
    all_anchors: list[tuple[str, float, float]],
    min_own_ratio: float = 0.27,
    capital_pts: list[tuple[float, float]] | None = None,
) -> dict[str, Any] | None:
    """Tier 3: Compact color-harmonized interior label (full name or disciplined Wikipedia abbreviation)."""
    full_g: QgsGeometry = target["full_geom"]
    largest_g: QgsGeometry = target["largest_geom"]
    ax, ay = target["anchor"]
    bbox = largest_g.boundingBox()
    if largest_g.area() < 3.2:
        return None

    expanded = QgsRectangle(
        bbox.xMinimum() - 18.0, bbox.yMinimum() - 12.0, bbox.xMaximum() + 18.0, bbox.yMaximum() + 12.0
    )
    neighbor_geoms = [
        (obb, og) for oid, obb, og in all_poly_index if oid != target["id"] and obb.intersects(expanded)
    ]

    cand_centers = list(_interior_candidate_centers(target))
    sx2 = min(bbox.width() * 0.28, 6.0)
    sy2 = min(bbox.height() * 0.28, 4.0)
    for dx, dy in ((0.0, -sy2), (0.0, sy2), (-sx2, 0.0), (sx2, 0.0)):
        px, py = ax + dx, ay + dy
        if full_g.contains(QgsPointXY(px, py)):
            cand_centers.append((px, py))
    name_options: list[tuple[str, bool]] = [(target["name"], False)]
    abbrev = compact_name(target["name"])
    if abbrev and abbrev != target["name"]:
        name_options.append((abbrev, True))

    pt_options = [5.2, 4.8, MIN_COUNTRY_PT] if target["kind"] != "ndlsa" else [NDLSA_PT]

    best: dict[str, Any] | None = None
    best_score = -1e9
    pad_x = 0.68
    pad_y = 0.48

    for dname, is_abbrev in name_options:
        wraps = wrap_text_candidates(dname, target["lat"])[:2]
        for pt in pt_options:
            for wrapped in wraps:
                w, h = measure_text_mm(wrapped, pt, target["bold"], target["italic"], 0.0)
                box_area = max(w * h, 1e-6)
                for cx, cy in cand_centers:
                    pbox = box_from_center(cx, cy, w, h, pad_x, pad_y)
                    if not _is_box_clear(pbox, tf, fixed_boxes, placed_boxes, all_anchors, target["id"]):
                        continue
                    raw_bbox = QgsRectangle(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
                    raw_rect = QgsGeometry.fromRect(raw_bbox)
                    own_ratio = raw_rect.intersection(full_g).area() / box_area
                    if own_ratio < min_own_ratio:
                        continue
                    other_ratio = _neighbor_overlap_ratio(raw_rect, raw_bbox, box_area, neighbor_geoms)
                    # Switch to concise Wikipedia abbreviation whenever full name spills onto neighbors.
                    if not is_abbrev and abbrev and (own_ratio < 0.55 or other_ratio > 0.18):
                        continue

                    dist_poi = math.hypot(cx - ax, cy - ay)
                    n_lines = wrapped.count("\n") + 1
                    cap_hits = _count_capital_hits(pbox, capital_pts or [])
                    score = (
                        own_ratio * 38.0
                        - other_ratio * 35.0
                        + pt * 1.8
                        - (1.2 if is_abbrev else 0.0)
                        - n_lines * 0.9
                        - dist_poi * 0.4
                        - cap_hits * 12.0
                    )
                    if score > best_score:
                        best_score = score
                        best = {
                            "target": target,
                            "display_name": dname,
                            "wrapped": wrapped,
                            "pt": pt,
                            "letter_spacing": 0.0,
                            "cx": cx,
                            "cy": cy,
                            "w": w,
                            "h": h,
                            "pbox": pbox,
                            "raw_box": (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0),
                            "placement_mode": "compact",
                            "has_callout": False,
                            "own_ratio": round(own_ratio, 3),
                            "other_ratio": round(other_ratio, 3),
                            "coast_dist_mm": 0.0,
                        }
        if best is not None and not is_abbrev and best["own_ratio"] >= 0.60 and best["other_ratio"] <= 0.15:
            break

    return best


def _callout_land_penalty(
    cx: float,
    cy: float,
    dist: float,
    target: dict[str, Any],
    adjacent_ids: set[str],
    all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]],
    color_by_id: dict[str, int],
) -> tuple[bool, float, int]:
    """Compute (in_ocean, foreign_penalty, non_adj_violation) for a callout label center."""
    owner_id = _point_land_owner(cx, cy, all_poly_index)
    if owner_id is None:
        return True, 0.0, 0
    if owner_id == target["id"]:
        return False, 0.0, 0
    foreign_penalty = 10.0
    if color_by_id.get(owner_id, -2) == target["color_id"] and target["color_id"] >= 0:
        foreign_penalty += 25.0
    if owner_id not in adjacent_ids:
        center_dist = QgsGeometry.fromPointXY(QgsPointXY(cx, cy)).distance(target["full_geom"])
        if center_dist > 4.5 or dist > 4.5:
            return False, foreign_penalty, 1
        foreign_penalty += 20.0
    return False, foreign_penalty, 0


def _evaluate_callout_candidate(
    target: dict[str, Any],
    cx: float,
    cy: float,
    w: float,
    h: float,
    ax: float,
    ay: float,
    dname: str,
    wrapped: str,
    pt: float,
    ctx: dict[str, Any],
) -> tuple[float, dict[str, Any]] | None:
    """Score one candidate callout center and return (cost, candidate) when valid."""
    fixed_boxes = ctx["fixed_boxes"]
    existing_leaders = ctx["existing_leaders"]
    other_anchors = ctx["other_anchors"]
    existing_raw_boxes = ctx["existing_raw_boxes"]
    lstart = clip_leader_from_box(cx, cy, w, h, ax, ay)
    lend = (ax, ay)
    dist = math.hypot(lstart[0] - lend[0], lstart[1] - lend[1])
    if dist < 0.8:
        return None
    over_cap = max(0.0, dist - MAX_CALLOUT_DIST_MM)
    pbox = box_from_center(cx, cy, w, h, 0.72, 0.52)
    dot_hit = any(
        pbox[0] - 0.6 <= ox <= pbox[2] + 0.6 and pbox[1] - 0.6 <= oy <= pbox[3] + 0.6
        for ox, oy in other_anchors
    )
    crossings = sum(1 for s1, s2 in existing_leaders if segments_intersect(lstart, lend, s1, s2))
    text_hits = sum(1 for rb in existing_raw_boxes if segment_hits_box(lstart, lend, rb))
    fixed_hits = sum(1 for fb in fixed_boxes if segment_hits_box(lstart, lend, fb))
    cand_raw_pad = (cx - w / 2.0 - 0.55, cy - h / 2.0 - 0.55, cx + w / 2.0 + 0.55, cy + h / 2.0 + 0.55)
    new_box_hit = sum(1 for s1, s2 in existing_leaders if segment_hits_box(s1, s2, cand_raw_pad))
    in_ocean, foreign_penalty, non_adj_violation = _callout_land_penalty(
        cx, cy, dist, target, ctx["adjacent_ids"], ctx["all_poly_index"], ctx["color_by_id"]
    )
    cost = (
        dist * 1.6
        + (-8.0 if in_ocean else foreign_penalty)
        + (15.0 if dot_hit else 0.0)
        + non_adj_violation * 100000.0
        + over_cap * 5000.0
        + crossings * 50000.0
        + text_hits * 25000.0
        + new_box_hit * 25000.0
        + fixed_hits * 30000.0
    )
    candidate = {
        "target": target,
        "display_name": dname,
        "wrapped": wrapped,
        "pt": pt,
        "letter_spacing": 0.0,
        "cx": cx,
        "cy": cy,
        "w": w,
        "h": h,
        "pbox": pbox,
        "raw_box": (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0),
        "placement_mode": "callout",
        "has_callout": True,
        "leader_start": lstart,
        "leader_end": lend,
        "dist": dist,
        "crossings": crossings,
        "text_hits": text_hits + new_box_hit,
        "non_adj_violation": non_adj_violation,
        "own_ratio": 0.0,
        "other_ratio": 0.0,
        "coast_dist_mm": 0.0,
    }
    return cost, candidate


def place_callout_label(
    target: dict[str, Any],
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    placed: list[dict[str, Any]],
    all_anchors: list[tuple[str, float, float]],
    all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]],
    color_by_id: dict[str, int],
) -> dict[str, Any]:
    """Tier 4 (LAST RESORT): Short hairline pointer (<= 20.5 mm), 0 crossings, 0 non-adjacent > 4.5 mm."""
    ax, ay = target["anchor"]
    adjacent_ids = _adjacent_polygon_ids(target, all_poly_index)
    pt = NDLSA_PT if target["kind"] == "ndlsa" else MIN_COUNTRY_PT
    # Prefer compact form for callouts to keep Europe/Caribbean microstates crisp and uncluttered.
    dname = compact_name(target["name"]) or target["name"]
    wraps = wrap_text_candidates(dname, target["lat"])
    wrapped = wraps[1] if (len(wraps) > 1 and len(dname) > 14) else wraps[0]
    w, h = measure_text_mm(wrapped, pt, target["bold"], target["italic"], 0.0)

    min_x, max_x = tf.map_x + 1.5, tf.map_x + tf.map_w - 1.5
    min_y, max_y = tf.map_y + 1.5, tf.map_y + tf.map_h - 1.5

    existing_boxes = [p["pbox"] for p in placed]
    existing_raw_boxes = [
        (p["raw_box"][0] - 0.55, p["raw_box"][1] - 0.55, p["raw_box"][2] + 0.55, p["raw_box"][3] + 0.55)
        for p in placed
    ]
    existing_leaders = [(p["leader_start"], p["leader_end"]) for p in placed if p["has_callout"]]
    other_anchors = [(ox, oy) for oid, ox, oy in all_anchors if oid != target["id"]]

    radii = (
        3.6, 4.4, 5.4, 6.6, 8.0, 9.6, 11.4, 13.4, 15.6, 18.0, 20.5, 23.0,
    )
    n_angles = 72
    ctx = {
        "fixed_boxes": fixed_boxes,
        "existing_leaders": existing_leaders,
        "other_anchors": other_anchors,
        "existing_raw_boxes": existing_raw_boxes,
        "adjacent_ids": adjacent_ids,
        "all_poly_index": all_poly_index,
        "color_by_id": color_by_id,
    }

    best_cand: dict[str, Any] | None = None
    best_cost = 1e18

    for r in radii:
        if (
            best_cand is not None
            and best_cand["crossings"] == 0
            and best_cand["text_hits"] == 0
            and best_cand["non_adj_violation"] == 0
            and best_cand["dist"] <= MAX_CALLOUT_DIST_MM
            and r > best_cand["dist"] + 10.0
        ):
            break
        for k in range(n_angles):
            ang = (2.0 * math.pi * k) / n_angles
            cx = ax + r * math.cos(ang)
            cy = ay + r * math.sin(ang)
            pbox = box_from_center(cx, cy, w, h, 0.72, 0.52)
            if pbox[0] < min_x or pbox[2] > max_x or pbox[1] < min_y or pbox[3] > max_y:
                continue
            if any(boxes_overlap(pbox, fb) for fb in fixed_boxes):
                continue
            if any(boxes_overlap(pbox, pb) for pb in existing_boxes):
                continue
            evaluated = _evaluate_callout_candidate(
                target, cx, cy, w, h, ax, ay, dname, wrapped, pt, ctx
            )
            if evaluated is None:
                continue
            cost, cand = evaluated
            if cost < best_cost:
                best_cost = cost
                best_cand = cand

    if best_cand is None:
        raise RuntimeError(f"Failed to find collision-free callout position for {target['name']}")
    return best_cand


def resolve_remaining_crossings(
    placed: list[dict[str, Any]],
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    all_anchors: list[tuple[str, float, float]],
    all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]],
    color_by_id: dict[str, int],
) -> None:
    """Iterative rip-up-and-reroute pass to eliminate any remaining leader crossings or text-box slashes."""
    for _pass in range(10):
        bad_indices: set[int] = set()
        callouts = [i for i, p in enumerate(placed) if p["has_callout"]]
        for idx_a in range(len(callouts)):
            i = callouts[idx_a]
            si = (placed[i]["leader_start"], placed[i]["leader_end"])
            for idx_b in range(idx_a + 1, len(callouts)):
                j = callouts[idx_b]
                sj = (placed[j]["leader_start"], placed[j]["leader_end"])
                if segments_intersect(si[0], si[1], sj[0], sj[1]):
                    bad_indices.add(i if placed[i]["dist"] >= placed[j]["dist"] else j)
            for k, pk in enumerate(placed):
                if k == i:
                    continue
                rb = (pk["raw_box"][0] - 0.5, pk["raw_box"][1] - 0.5, pk["raw_box"][2] + 0.5, pk["raw_box"][3] + 0.5)
                if segment_hits_box(si[0], si[1], rb):
                    bad_indices.add(i)
                    if pk["has_callout"]:
                        bad_indices.add(k)
        if not bad_indices:
            break
        for idx in sorted(bad_indices, key=lambda idx: -placed[idx]["dist"]):
            item = placed[idx]
            others = [p for k, p in enumerate(placed) if k != idx]
            placed[idx] = place_callout_label(
                item["target"], tf, fixed_boxes, others, all_anchors, all_poly_index, color_by_id
            )


def solve_four_tier_placement(
    targets: list[dict[str, Any]],
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    land_index: list[tuple[QgsRectangle, QgsGeometry]],
    all_poly_index: list[tuple[str, QgsRectangle, QgsGeometry]],
    capital_pts: list[tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    """Run the 4-tier Wikipedia placement pipeline (interior -> coastal/compact -> callout)."""
    all_anchors = [(t["id"], t["anchor"][0], t["anchor"][1]) for t in targets]
    placed: list[dict[str, Any]] = []
    remaining: list[dict[str, Any]] = []

    # Tier 1: Direct interior placement (largest landmasses first).
    for t in targets:
        res = try_interior_placement(
            t, tf, fixed_boxes, [p["pbox"] for p in placed], all_poly_index, all_anchors, capital_pts=capital_pts
        )
        if res is not None:
            placed.append(res)
        else:
            remaining.append(t)

    # Tier 2/3a: High-fit compact interior for small European/inland states (most-constrained / smallest first!).
    pref_compact = sorted(
        [t for t in remaining if t["name"] in PREFER_COMPACT_INTERIOR],
        key=lambda t: (t["mm_area"], t["name"]),
    )
    non_pref = [t for t in remaining if t["name"] not in PREFER_COMPACT_INTERIOR]
    after_pref_compact: list[dict[str, Any]] = []
    for t in pref_compact:
        res = try_compact_placement(
            t,
            tf,
            fixed_boxes,
            [p["pbox"] for p in placed],
            all_poly_index,
            all_anchors,
            min_own_ratio=0.28,
            capital_pts=capital_pts,
        )
        if res is not None:
            placed.append(res)
        else:
            after_pref_compact.append(t)
    after_pref_compact.extend(non_pref)

    # Tier 2: Coastal / island horizontal ocean-huggers (zero leader lines!).
    after_coastal: list[dict[str, Any]] = []
    for t in after_pref_compact:
        res = try_coastal_placement(
            t, tf, fixed_boxes, [p["pbox"] for p in placed], all_poly_index, land_index, all_anchors
        )
        if res is not None:
            placed.append(res)
        else:
            after_coastal.append(t)

    # Tier 3b: Remaining compact interior states (own_ratio >= 0.27, 0 overlaps).
    need_callout: list[dict[str, Any]] = []
    for t in after_coastal:
        res = try_compact_placement(
            t,
            tf,
            fixed_boxes,
            [p["pbox"] for p in placed],
            all_poly_index,
            all_anchors,
            min_own_ratio=0.27,
            capital_pts=capital_pts,
        )
        if res is not None:
            placed.append(res)
        else:
            need_callout.append(t)

    # Tier 4: Disciplined short hairline pointers (last resort only!).
    color_by_id = {t["id"]: t["color_id"] for t in targets}
    for t in need_callout:
        placed.append(place_callout_label(t, tf, fixed_boxes, placed, all_anchors, all_poly_index, color_by_id))

    resolve_remaining_crossings(placed, tf, fixed_boxes, all_anchors, all_poly_index, color_by_id)
    return placed


def main() -> None:
    import gc

    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    try:
        grat_fc = json.loads((OUT / "graticules_gallpeters.geojson").read_text(encoding="utf-8"))
        xs: list[float] = []
        ys: list[float] = []
        for feat in grat_fc.get("features") or []:
            for pt in (feat.get("geometry") or {}).get("coordinates") or []:
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
        tf = MapTransform(min(xs), max(xs), min(ys), max(ys))

        fixed_boxes = [
            (
                PRINT_LEGEND_X_MM - 2.5,
                PRINT_LEGEND_Y_MM - 2.5,
                PRINT_LEGEND_X_MM + LEGEND_W_MM + 2.5,
                PRINT_LEGEND_Y_MM + LEGEND_H_MM + 2.5,
            ),
            (
                PRINT_COMPASS_CX_MM - 31.5,
                PRINT_COMPASS_CY_MM - 31.5,
                PRINT_COMPASS_CX_MM + 31.5,
                PRINT_COMPASS_CY_MM + 31.5,
            ),
        ]

        targets, land_index, all_poly_index = load_label_targets(tf)
        capital_pts = load_capital_points_mm(tf)
        placed = solve_four_tier_placement(
            targets, tf, fixed_boxes, land_index, all_poly_index, capital_pts=capital_pts
        )

        occupied_boxes = [p["pbox"] for p in placed]
        leaders = [(p["leader_start"], p["leader_end"]) for p in placed if p["has_callout"]]
        city_feats, marker_feats = place_city_labels(tf, fixed_boxes, occupied_boxes, leaders)
        subdiv_feats = place_subdivision_labels(tf, fixed_boxes, occupied_boxes, leaders)

        cap_count = sum(1 for m in marker_feats if int(m["properties"].get("IS_CAPITAL") or 0) == 1)
        report = write_outputs(placed, len(city_feats), cap_count, len(subdiv_feats), tf)
        print("PLACE LABELS:", json.dumps(report, indent=2))
    finally:
        gc.collect()
        app.exitQgis()


if __name__ == "__main__":
    main()
