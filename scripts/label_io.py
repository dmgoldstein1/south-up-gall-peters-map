"""Secondary label placement (cities, Admin-1 subdivisions) and GeoJSON output serialization."""
from __future__ import annotations

import json
import os
import pathlib
import sys
from typing import Any

from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from label_geom import (
    CAPITAL_MARKER_PAD_MM,
    CAPITAL_MARKER_SIZE_MM,
    CITY_MARKER_PAD_MM,
    CITY_MARKER_SIZE_MM,
    MapTransform,
    box_from_center,
    boxes_overlap,
    compute_interior_anchor,
    geojson_to_mm_qgsgeom,
    measure_text_mm,
    segment_hits_box,
    segments_intersect,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out"

CITY_PAD_X_MM = 0.75
CITY_PAD_Y_MM = 0.55
SUBDIV_PAD_X_MM = 0.70
SUBDIV_PAD_Y_MM = 0.50
CITY_PT = 3.4
SUBDIV_PT = 2.8


def _parse_int_field(props: dict[str, Any], key: str, default: int) -> int:
    raw = props.get(key)
    return int(raw) if raw is not None else default


def load_capital_points_mm(tf: MapTransform) -> list[tuple[float, float]]:
    """Return page-mm coordinates of all National Capitals for soft avoidance during country placement."""
    places_fc = json.loads((OUT / "places_gallpeters.geojson").read_text(encoding="utf-8"))
    pts: list[tuple[float, float]] = []
    for feat in places_fc.get("features") or []:
        props = feat.get("properties") or {}
        sr = _parse_int_field(props, "SCALERANK", 9)
        is_cap = sr == 0 or str(props.get("WB_CITY_CL") or "") == "National Capital"
        if not is_cap:
            continue
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        if len(coords) >= 2:
            pts.append(tf.m_to_mm(float(coords[0]), float(coords[1])))
    return pts


def _find_city_label_position(
    px: float,
    py: float,
    w: float,
    h: float,
    m_half: float,
    mbox: tuple[float, float, float, float],
    fixed_boxes: list[tuple[float, float, float, float]],
    occupied_boxes: list[tuple[float, float, float, float]],
    leaders: list[tuple[tuple[float, float], tuple[float, float]]],
    bounds: tuple[float, float, float, float],
) -> tuple[float, float, tuple[float, float, float, float]] | None:
    """Find the first collision-free city label center and padded box around a marker."""
    min_x, max_x, min_y, max_y = bounds
    dx = w / 2.0 + m_half + CITY_PAD_X_MM + 0.15
    dy = h / 2.0 + m_half + CITY_PAD_Y_MM + 0.15
    offsets = (
        (0.0, -dy), (0.0, dy), (dx, 0.0), (-dx, 0.0),
        (dx * 0.90, -dy * 0.90), (-dx * 0.90, -dy * 0.90),
        (dx * 0.90, dy * 0.90), (-dx * 0.90, dy * 0.90),
    )
    for ox, oy in offsets:
        cx, cy = px + ox, py + oy
        pbox = box_from_center(cx, cy, w, h, CITY_PAD_X_MM, CITY_PAD_Y_MM)
        if pbox[0] < min_x or pbox[2] > max_x or pbox[1] < min_y or pbox[3] > max_y:
            continue
        if boxes_overlap(pbox, mbox):
            continue
        if any(boxes_overlap(pbox, fb) for fb in fixed_boxes):
            continue
        if any(boxes_overlap(pbox, ob) for ob in occupied_boxes):
            continue
        if any(segment_hits_box(s1, s2, pbox) for s1, s2 in leaders):
            continue
        return cx, cy, pbox
    return None


def place_city_labels(
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    occupied_boxes: list[tuple[float, float, float, float]],
    leaders: list[tuple[tuple[float, float], tuple[float, float]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Place National Capitals (squares) and major cities (circles) with 0 marker/label/leader overlaps.

    Every emitted marker is paired 1:1 with a collision-free label, and both the marker box and
    label box are reserved in ``occupied_boxes`` so no later city or subdivision can cover them.
    """
    places_fc = json.loads((OUT / "places_gallpeters.geojson").read_text(encoding="utf-8"))
    cands: list[tuple[int, int, int, str, float, float, float, float, dict[str, Any]]] = []
    for feat in places_fc.get("features") or []:
        props = feat.get("properties") or {}
        sr = _parse_int_field(props, "SCALERANK", 9)
        if sr > 1:
            continue
        name = " ".join(str(props.get("NAME") or "").split())
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        if not name or len(coords) < 2:
            continue
        is_capital = sr == 0 or str(props.get("WB_CITY_CL") or "") == "National Capital"
        rank_max = _parse_int_field(props, "RANK_MAX", 0)
        orig_mx, orig_my = float(coords[0]), float(coords[1])
        px, py = tf.m_to_mm(orig_mx, orig_my)
        cands.append((0 if is_capital else 1, sr, -rank_max, name, px, py, orig_mx, orig_my, props))
    cands.sort(key=lambda item: (item[0], item[1], item[2], item[3]))

    min_x, max_x = tf.map_x + 1.5, tf.map_x + tf.map_w - 1.5
    min_y, max_y = tf.map_y + 1.5, tf.map_y + tf.map_h - 1.5
    bounds = (min_x, max_x, min_y, max_y)

    city_feats: list[dict[str, Any]] = []
    marker_feats: list[dict[str, Any]] = []
    for cap_prio, scalerank, neg_rm, name, px, py, orig_mx, orig_my, props in cands:
        is_capital = cap_prio == 0
        m_half = CAPITAL_MARKER_PAD_MM if is_capital else CITY_MARKER_PAD_MM
        m_size = CAPITAL_MARKER_SIZE_MM if is_capital else CITY_MARKER_SIZE_MM
        mbox = box_from_center(px, py, 0.0, 0.0, m_half, m_half)
        if mbox[0] < min_x or mbox[2] > max_x or mbox[1] < min_y or mbox[3] > max_y:
            continue
        if any(boxes_overlap(mbox, fb) for fb in fixed_boxes):
            continue
        if any(boxes_overlap(mbox, ob) for ob in occupied_boxes):
            continue
        if any(segment_hits_box(s1, s2, mbox) for s1, s2 in leaders):
            continue

        w, h = measure_text_mm(name, CITY_PT, bold=False, italic=False)
        placement = _find_city_label_position(
            px, py, w, h, m_half, mbox, fixed_boxes, occupied_boxes, leaders, bounds
        )
        if placement is None:
            continue
        cx, cy, pbox = placement
        occupied_boxes.append(mbox)
        occupied_boxes.append(pbox)
        mx, my = tf.mm_to_m(cx, cy)
        city_feats.append({
            "type": "Feature",
            "properties": {
                "NAME": name,
                "SCALERANK": scalerank,
                "IS_CAPITAL": 1 if is_capital else 0,
                "POS_X_M": round(mx, 2),
                "POS_Y_M": round(my, 2),
                "POS_X_MM": round(cx, 2),
                "POS_Y_MM": round(cy, 2),
                "BOX_W_MM": round(w, 2),
                "BOX_H_MM": round(h, 2),
                "MARKER_X_MM": round(px, 2),
                "MARKER_Y_MM": round(py, 2),
            },
            "geometry": {"type": "Point", "coordinates": [round(mx, 2), round(my, 2)]},
        })
        marker_feats.append({
            "type": "Feature",
            "properties": {
                "NAME": name,
                "SCALERANK": scalerank,
                "RANK_MAX": -neg_rm,
                "WB_CITY_CL": str(props.get("WB_CITY_CL") or ("National Capital" if is_capital else "Populated place")),
                "CITY_TIER": str(props.get("CITY_TIER") or ("Capital" if is_capital else "Cities - XL")),
                "IS_CAPITAL": 1 if is_capital else 0,
                "POS_X_MM": round(px, 2),
                "POS_Y_MM": round(py, 2),
                "MARKER_SIZE_MM": m_size,
            },
            "geometry": {"type": "Point", "coordinates": [round(orig_mx, 2), round(orig_my, 2)]},
        })

    _write_feature_collection("places_labels_placed.geojson", city_feats)
    _write_feature_collection("places_markers_placed.geojson", marker_feats)
    return city_feats, marker_feats


def place_subdivision_labels(
    tf: MapTransform,
    fixed_boxes: list[tuple[float, float, float, float]],
    occupied_boxes: list[tuple[float, float, float, float]],
    leaders: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[dict[str, Any]]:
    """Place major Admin-1 subdivision labels strictly inside their own polygon with zero overlaps."""
    sub_fc = json.loads((OUT / "subdivisions_gallpeters.geojson").read_text(encoding="utf-8"))
    cands = []
    for feat in sub_fc.get("features") or []:
        props = feat.get("properties") or {}
        srank = int(props.get("scalerank") or 9)
        name = " ".join(str(props.get("name") or "").split())
        if srank > 3 or not name:
            continue
        geom_d = feat.get("geometry")
        if not geom_d:
            continue
        cands.append((srank, -float(props.get("AREA_DEG2") or 0.0), name, geom_d))
    cands.sort()

    min_x, max_x = tf.map_x + 1.5, tf.map_x + tf.map_w - 1.5
    min_y, max_y = tf.map_y + 1.5, tf.map_y + tf.map_h - 1.5

    sub_feats: list[dict[str, Any]] = []
    for srank, _neg_area, name, geom_d in cands:
        full_g, largest_g = geojson_to_mm_qgsgeom(geom_d, tf)
        if largest_g.isEmpty() or largest_g.area() < 16.0:
            continue
        w, h = measure_text_mm(name, SUBDIV_PT, bold=False, italic=True)
        ax, ay = compute_interior_anchor(largest_g)
        bb = largest_g.boundingBox()
        sx = min(bb.width() * 0.2, 4.5)
        sy = min(bb.height() * 0.2, 3.0)
        pts = ((ax, ay), (ax, ay - sy), (ax, ay + sy), (ax - sx, ay), (ax + sx, ay))
        for cx, cy in pts:
            if not largest_g.contains(QgsPointXY(cx, cy)):
                continue
            pbox = box_from_center(cx, cy, w, h, SUBDIV_PAD_X_MM, SUBDIV_PAD_Y_MM)
            if pbox[0] < min_x or pbox[2] > max_x or pbox[1] < min_y or pbox[3] > max_y:
                continue
            if any(boxes_overlap(pbox, fb) for fb in fixed_boxes):
                continue
            if any(boxes_overlap(pbox, ob) for ob in occupied_boxes):
                continue
            if any(segment_hits_box(s1, s2, pbox) for s1, s2 in leaders):
                continue
            raw_rect = QgsGeometry.fromRect(QgsRectangle(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0))
            if raw_rect.intersection(full_g).area() / max(w * h, 1e-6) < 0.60:
                continue
            occupied_boxes.append(pbox)
            mx, my = tf.mm_to_m(cx, cy)
            sub_feats.append({
                "type": "Feature",
                "properties": {
                    "NAME": name,
                    "SCALERANK": srank,
                    "POS_X_M": round(mx, 2),
                    "POS_Y_M": round(my, 2),
                    "POS_X_MM": round(cx, 2),
                    "POS_Y_MM": round(cy, 2),
                    "BOX_W_MM": round(w, 2),
                    "BOX_H_MM": round(h, 2),
                },
                "geometry": {"type": "Point", "coordinates": [round(mx, 2), round(my, 2)]},
            })
            break

    (OUT / "subdivisions_labels_placed.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": sub_feats}, separators=(",", ":")),
        encoding="utf-8",
    )
    return sub_feats


def _write_feature_collection(filename: str, features: list[dict[str, Any]]) -> None:
    """Write a compact GeoJSON FeatureCollection deliverable under out/."""
    (OUT / filename).write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")),
        encoding="utf-8",
    )


def _label_feature(
    p: dict[str, Any],
    t: dict[str, Any],
    mx: float,
    my: float,
    amx: float,
    amy: float,
) -> dict[str, Any]:
    """Build one placed country-label GeoJSON feature."""
    return {
        "type": "Feature",
        "properties": {
            "ID": t["id"],
            "NAME": t["wb_name"],
            "DISPLAY_NAME": p["display_name"],
            "NAME_WRAPPED": p["wrapped"],
            "KIND": t["kind"],
            "TIER": t["tier"],
            "PLACEMENT_MODE": p["placement_mode"],
            "COLOR_ID": t["color_id"],
            "TEXT_COLOR_LIGHT": t["color_light"],
            "TEXT_COLOR_DARK": t["color_dark"],
            "FONT_PT": round(float(p["pt"]), 2),
            "LETTER_SPACING": round(float(p["letter_spacing"]), 2),
            "IS_BOLD": 1 if t["bold"] else 0,
            "IS_ITALIC": 1 if t["italic"] else 0,
            "HAS_CALLOUT": 1 if p["has_callout"] else 0,
            "POS_X_M": round(mx, 2),
            "POS_Y_M": round(my, 2),
            "POS_X_MM": round(p["cx"], 2),
            "POS_Y_MM": round(p["cy"], 2),
            "BOX_W_MM": round(p["w"], 2),
            "BOX_H_MM": round(p["h"], 2),
            "ANCHOR_X_M": round(amx, 2),
            "ANCHOR_Y_M": round(amy, 2),
            "OWN_RATIO": p["own_ratio"],
            "OTHER_RATIO": p["other_ratio"],
            "COAST_DIST_MM": p["coast_dist_mm"],
        },
        "geometry": {"type": "Point", "coordinates": [round(mx, 2), round(my, 2)]},
    }


def _callout_features(
    p: dict[str, Any], t: dict[str, Any], tf: MapTransform
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the callout leader line and endpoint-dot GeoJSON features."""
    sx, sy = p["leader_start"]
    ex, ey = p["leader_end"]
    smx, smy = tf.mm_to_m(sx, sy)
    emx, emy = tf.mm_to_m(ex, ey)
    callout = {
        "type": "Feature",
        "properties": {
            "ID": t["id"],
            "NAME": p["display_name"],
            "KIND": t["kind"],
            "LENGTH_MM": round(p["dist"], 2),
        },
        "geometry": {
            "type": "LineString",
            "coordinates": [[round(smx, 2), round(smy, 2)], [round(emx, 2), round(emy, 2)]],
        },
    }
    dot = {
        "type": "Feature",
        "properties": {"ID": t["id"], "NAME": p["display_name"], "KIND": t["kind"]},
        "geometry": {"type": "Point", "coordinates": [round(emx, 2), round(emy, 2)]},
    }
    return callout, dot


def _audit_label_geometry(placed: list[dict[str, Any]]) -> dict[str, int]:
    """Count label-box overlaps, leader crossings, and leader/text-box hits."""
    box_overlaps = 0
    for i, pi in enumerate(placed):
        for pj in placed[i + 1:]:
            if boxes_overlap(pi["raw_box"], pj["raw_box"]):
                box_overlaps += 1
    callout_items = [p for p in placed if p["has_callout"]]
    leader_crossings = 0
    for i, ci in enumerate(callout_items):
        for cj in callout_items[i + 1:]:
            if segments_intersect(ci["leader_start"], ci["leader_end"], cj["leader_start"], cj["leader_end"]):
                leader_crossings += 1
    leader_text_hits = 0
    for ci in callout_items:
        for p in placed:
            if p["target"]["id"] == ci["target"]["id"]:
                continue
            if segment_hits_box(ci["leader_start"], ci["leader_end"], p["raw_box"]):
                leader_text_hits += 1
    return {
        "box_overlaps": box_overlaps,
        "leader_crossings": leader_crossings,
        "leader_text_hits": leader_text_hits,
    }


def write_outputs(
    placed: list[dict[str, Any]],
    city_count: int,
    capital_count: int,
    subdiv_count: int,
    tf: MapTransform,
) -> dict[str, Any]:
    """Serialize placed label layers and compute the geometric placement audit report."""
    label_feats: list[dict[str, Any]] = []
    callout_feats: list[dict[str, Any]] = []
    dot_feats: list[dict[str, Any]] = []

    for p in placed:
        t = p["target"]
        mx, my = tf.mm_to_m(p["cx"], p["cy"])
        amx, amy = tf.mm_to_m(t["anchor"][0], t["anchor"][1])
        label_feats.append(_label_feature(p, t, mx, my, amx, amy))
        if p["has_callout"]:
            callout, dot = _callout_features(p, t, tf)
            callout_feats.append(callout)
            dot_feats.append(dot)

    _write_feature_collection("country_labels_placed.geojson", label_feats)
    _write_feature_collection("country_callouts.geojson", callout_feats)
    _write_feature_collection("country_callout_dots.geojson", dot_feats)

    callout_items = [p for p in placed if p["has_callout"]]
    modes = {m: sum(1 for p in placed if p["placement_mode"] == m) for m in ("interior", "coastal", "compact", "callout")}
    report = {
        "total_placed": len(placed),
        "interior_count": modes["interior"],
        "coastal_count": modes["coastal"],
        "compact_count": modes["compact"],
        "callout_count": modes["callout"],
        "callout_names": sorted(p["display_name"] for p in callout_items),
        "city_labels_placed": city_count,
        "capital_labels_placed": capital_count,
        "subdivision_labels_placed": subdiv_count,
        "max_callout_mm": round(max((p["dist"] for p in callout_items), default=0.0), 2),
        **_audit_label_geometry(placed),
    }
    (OUT / "label_placement_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
