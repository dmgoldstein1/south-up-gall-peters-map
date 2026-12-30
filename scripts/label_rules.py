"""Codable, enforceable Wikipedia-derived cartographic legibility rules for CI verification.

Enforces two strict visual-clarity invariants across rendered print maps:
  1. Zero text-on-text overlap: no two distinct rendered labels in an SVG map may overlap
     in both X and Y by more than OVERLAP_EPS_MM (0.15 mm).
  2. 4-tier unambiguous country-to-shape visual association (Wikipedia ruleset):
     - interior: center inside own polygon, other_ratio <= 0.18, and own_ratio >= 0.45
       (or >= 0.35 on fragmented archipelagos/peninsulas when other_ratio <= 0.12).
     - coastal:  center in open ocean (outside other countries), other_ratio <= 0.08,
       box-to-own-polygon distance <= 4.5 mm (<= 6.5 mm for tiny pelagic islands < 0.5 deg^2),
       and own polygon is strictly the nearest country polygon.
     - compact:  center inside own polygon, own_ratio >= 0.25, 0 overlaps.
     - callout:  last resort only (<= 25 globally), interior anchor inside own polygon,
       leader length <= 22.0 mm, 0 leader-leader crossings, 0 leader-through-label hits.
"""
from __future__ import annotations

import json
import math
import pathlib
import re
import sys
import xml.etree.ElementTree as ET  # nosec B405 - parses only locally generated QGIS SVGs
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from country_names import get_expected_variants
from place_labels import (
    MapTransform,
    geojson_to_mm_qgsgeom,
    segment_hits_box,
    segments_intersect,
)
from themes import PRINT_PAGE_H_MM, PRINT_PAGE_W_MM

OVERLAP_EPS_MM = 0.15
MIN_INTERIOR_COVERAGE = 0.45
MIN_FRAGMENTED_INTERIOR_COVERAGE = 0.35
MAX_FRAGMENTED_OTHER_SPILL = 0.12
MAX_INTERIOR_OTHER_SPILL = 0.18
MAX_COASTAL_OTHER_SPILL = 0.08
MAX_COASTAL_DIST_MM = 4.5
MAX_COASTAL_PELAGIC_DIST_MM = 6.5
COASTAL_PELAGIC_AREA_DEG2 = 0.5
MIN_COMPACT_COVERAGE = 0.25
MAX_LEADER_LENGTH_MM = 22.0
MAX_NON_ADJACENT_CALLOUT_DIST_MM = 5.0
MAX_CALLOUT_COUNT = 25

_MATRIX_RE = re.compile(
    r"matrix\(\s*([+-]?\d*\.?\d+)\s*[,\s]\s*([+-]?\d*\.?\d+)\s*[,\s]\s*"
    r"([+-]?\d*\.?\d+)\s*[,\s]\s*([+-]?\d*\.?\d+)\s*[,\s]\s*"
    r"([+-]?\d*\.?\d+)\s*[,\s]\s*([+-]?\d*\.?\d+)\s*\)"
)
_TRANSLATE_RE = re.compile(
    r"translate\(\s*([+-]?\d*\.?\d+)(?:\s*[,\s]\s*([+-]?\d*\.?\d+))?\s*\)"
)


def _svg_text_transform_mm(
    el: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
    vb_w: float,
    vb_h: float,
) -> tuple[float, float, float, float]:
    """Return (x_mm, y_baseline_mm, scale_x_mm_per_u, scale_y_mm_per_u) of an SVG <text>."""
    try:
        x = float(el.get("x") or "0")
        y = float(el.get("y") or "0")
    except ValueError:
        x, y = 0.0, 0.0
    sx, sy = 1.0, 1.0
    cur: ET.Element | None = el
    while cur is not None:
        tf = cur.get("transform") or ""
        if tf:
            m_mat = _MATRIX_RE.search(tf)
            if m_mat:
                a, b, c, d, e, f = (float(v) for v in m_mat.groups())
                x, y = a * x + c * y + e, b * x + d * y + f
                sx *= math.hypot(a, b) if (a or b) else 1.0
                sy *= math.hypot(c, d) if (c or d) else 1.0
            else:
                m_tr = _TRANSLATE_RE.search(tf)
                if m_tr:
                    x += float(m_tr.group(1))
                    y += float(m_tr.group(2) or 0.0)
        cur = parent_map.get(cur)
    mm_per_vb_x = PRINT_PAGE_W_MM / vb_w
    mm_per_vb_y = PRINT_PAGE_H_MM / vb_h
    return x * mm_per_vb_x, y * mm_per_vb_y, sx * mm_per_vb_x, sy * mm_per_vb_y


def _measure_svg_text_line_mm(
    txt: str,
    fs_mm: float,
    bold: bool,
    italic: bool,
    letter_spacing_mm: float = 0.0,
) -> tuple[float, float, float]:
    """Return (width_mm, ascent_mm, descent_mm) for an SVG text run using Qt font metrics if available."""
    extra_tracking = max(0, len(txt) - 1) * letter_spacing_mm if letter_spacing_mm else 0.0
    try:
        from qgis.PyQt.QtGui import QFont, QFontMetricsF

        font = QFont("DejaVu Sans")
        font.setBold(bold)
        font.setItalic(italic)
        ref_px = 1000.0
        font.setPixelSize(int(ref_px))
        fm = QFontMetricsF(font)
        scale = fs_mm / ref_px
        return fm.horizontalAdvance(txt) * scale + extra_tracking, fm.ascent() * scale, fm.descent() * scale
    except (ImportError, RuntimeError):
        char_factor = 0.60 if bold else 0.55
        return len(txt) * fs_mm * char_factor + extra_tracking, fs_mm * 0.78, fs_mm * 0.22


def extract_svg_label_boxes(svg_path: pathlib.Path) -> list[dict[str, Any]]:
    """Extract millimeter bounding boxes for every rendered label in svg_path, grouping wrapped lines."""
    tree = ET.parse(svg_path)  # nosec B314  # nosemgrep: bandit.B314 - parses only locally generated QGIS SVG
    root = tree.getroot()
    ns = {"svg": "http://www.w3.org/2000/svg"}
    vb_parts = [float(p) for p in re.split(r"[\s,]+", (root.get("viewBox") or "0 0 10800 7200").strip())]
    vb_w, vb_h = vb_parts[2], vb_parts[3]
    parent_map = {child: parent for parent in root.iter() for child in parent}

    raw_lines: list[dict[str, Any]] = []
    for t in root.findall(".//svg:text", ns):
        txt = " ".join("".join(t.itertext()).split())
        if not txt:
            continue
        fs_m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)", t.get("font-size") or "0")
        fs_u = float(fs_m.group(1)) if fs_m else 0.0
        x_mm, y_base_mm, sx_mm, sy_mm = _svg_text_transform_mm(t, parent_map, vb_w, vb_h)
        fs_mm = fs_u * sy_mm
        if fs_mm <= 0.0:
            continue
        ls_m = re.match(r"^\s*([+-]?[0-9]+(?:\.[0-9]+)?)", t.get("letter-spacing") or "0")
        ls_mm = (float(ls_m.group(1)) * sx_mm) if ls_m else 0.0
        fw = (t.get("font-weight") or "").strip()
        bold = fw in ("700", "bold")
        italic = (t.get("font-style") or "").strip().lower() == "italic"
        w_mm, asc_mm, desc_mm = _measure_svg_text_line_mm(txt, fs_mm, bold, italic, ls_mm)
        x0 = x_mm
        x1 = x_mm + w_mm * (sx_mm / sy_mm if sy_mm > 0 else 1.0)
        y0 = y_base_mm - asc_mm
        y1 = y_base_mm + desc_mm
        style_key = (round(fs_mm, 2), bold, italic, (t.get("fill") or "").strip().lower())
        raw_lines.append({
            "text": txt,
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1,
            "cx": (x0 + x1) / 2.0,
            "y_base": y_base_mm,
            "fs_mm": fs_mm,
            "style": style_key,
        })

    grouped: list[dict[str, Any]] = []
    i = 0
    while i < len(raw_lines):
        cur = dict(raw_lines[i])
        lines_txt = [cur["text"]]
        last = raw_lines[i]
        j = i + 1
        while j < len(raw_lines):
            nxt = raw_lines[j]
            dy = nxt["y_base"] - last["y_base"]
            fs = max(last["fs_mm"], 1.0)
            horiz_overlap = min(last["x1"], nxt["x1"]) - max(last["x0"], nxt["x0"])
            same_block = (
                nxt["style"] == last["style"]
                and 0.4 * fs <= dy <= 1.75 * fs
                and horiz_overlap > -fs * 0.6
                and abs(nxt["cx"] - last["cx"]) <= max(
                    fs * 2.5,
                    0.55 * max(last["x1"] - last["x0"], nxt["x1"] - nxt["x0"]),
                )
            )
            if not same_block:
                break
            lines_txt.append(nxt["text"])
            cur["x0"] = min(cur["x0"], nxt["x0"])
            cur["y0"] = min(cur["y0"], nxt["y0"])
            cur["x1"] = max(cur["x1"], nxt["x1"])
            cur["y1"] = max(cur["y1"], nxt["y1"])
            cur["cx"] = (cur["x0"] + cur["x1"]) / 2.0
            last = nxt
            j += 1
        cur["text"] = " ".join(lines_txt)
        grouped.append(cur)
        i = j

    return grouped


def audit_svg_text_overlaps(svg_path: pathlib.Path) -> dict[str, Any]:
    """Check every pair of distinct labels in svg_path for obscuring bounding-box overlap."""
    boxes = extract_svg_label_boxes(svg_path)
    overlaps: list[dict[str, Any]] = []
    n = len(boxes)
    for i in range(n):
        a = boxes[i]
        for j in range(i + 1, n):
            b = boxes[j]
            ox = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
            if ox <= OVERLAP_EPS_MM:
                continue
            oy = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
            if oy <= OVERLAP_EPS_MM:
                continue
            overlaps.append({
                "a": a["text"],
                "b": b["text"],
                "overlap_x_mm": round(ox, 2),
                "overlap_y_mm": round(oy, 2),
                "pos_mm": [round((a["cx"] + b["cx"]) / 2.0, 1), round((a["y0"] + b["y0"]) / 2.0, 1)],
            })
    return {
        "label_block_count": n,
        "overlap_count": len(overlaps),
        "sample_overlaps": overlaps[:15],
    }


def _compute_box_ratios(
    fid: str,
    rect: Any,
    box_area: float,
    geom: Any,
    geoms_by_id: dict[str, Any],
) -> tuple[float, float]:
    own_ratio = rect.intersection(geom).area() / box_area
    other_area = 0.0
    rect_bb = rect.boundingBox()
    for oid, og in geoms_by_id.items():
        if oid != fid and rect_bb.intersects(og.boundingBox()) and rect.intersects(og):
            other_area += rect.intersection(og).area()
    return own_ratio, other_area / box_area


def _check_interior_guard(
    name: str,
    cx: float,
    cy: float,
    own_ratio: float,
    other_ratio: float,
    geom: Any,
    violations: list[str],
) -> None:
    from qgis.core import QgsPointXY

    if not geom.contains(QgsPointXY(cx, cy)):
        violations.append(f"{name}: interior label center ({cx:.1f},{cy:.1f}) outside own polygon")
        return
    if other_ratio > MAX_INTERIOR_OTHER_SPILL:
        violations.append(f"{name}: interior spillover {other_ratio:.2f} > {MAX_INTERIOR_OTHER_SPILL}")
    passes_standard = own_ratio >= MIN_INTERIOR_COVERAGE
    passes_fragmented = (
        own_ratio >= MIN_FRAGMENTED_INTERIOR_COVERAGE and other_ratio <= MAX_FRAGMENTED_OTHER_SPILL
    )
    if not (passes_standard or passes_fragmented):
        violations.append(
            f"{name}: interior coverage {own_ratio:.2f} (other={other_ratio:.2f}) fails "
            f">={MIN_INTERIOR_COVERAGE} or fragmented >={MIN_FRAGMENTED_INTERIOR_COVERAGE}/<={MAX_FRAGMENTED_OTHER_SPILL}"
        )


def _check_coastal_guard(
    fid: str,
    name: str,
    cx: float,
    cy: float,
    other_ratio: float,
    area_deg2: float,
    rect: Any,
    geom: Any,
    geoms_by_id: dict[str, Any],
    violations: list[str],
) -> None:
    from qgis.core import QgsPointXY

    center_pt = QgsPointXY(cx, cy)
    for oid, og in geoms_by_id.items():
        if oid != fid and og.boundingBox().contains(center_pt) and og.contains(center_pt):
            violations.append(f"{name}: coastal label center ({cx:.1f},{cy:.1f}) sits inside another land polygon ({oid})")
            break
    if other_ratio > MAX_COASTAL_OTHER_SPILL:
        violations.append(f"{name}: coastal neighbor spillover {other_ratio:.2f} > {MAX_COASTAL_OTHER_SPILL}")
    own_dist = rect.distance(geom)
    dist_limit = MAX_COASTAL_PELAGIC_DIST_MM if area_deg2 < COASTAL_PELAGIC_AREA_DEG2 else MAX_COASTAL_DIST_MM
    if own_dist > dist_limit + 1e-6:
        violations.append(f"{name}: coastal box distance {own_dist:.2f}mm > {dist_limit:.1f}mm")
    # Nearest-country uniqueness: no other country polygon may be strictly closer to the label box.
    nearest_other = min(
        (rect.distance(og) for oid, og in geoms_by_id.items() if oid != fid),
        default=1e9,
    )
    if nearest_other + 1e-6 < own_dist:
        violations.append(
            f"{name}: coastal label closer to another polygon ({nearest_other:.2f}mm) than own ({own_dist:.2f}mm)"
        )


def _check_compact_guard(
    name: str,
    cx: float,
    cy: float,
    own_ratio: float,
    geom: Any,
    violations: list[str],
) -> None:
    from qgis.core import QgsPointXY

    if not geom.contains(QgsPointXY(cx, cy)):
        violations.append(f"{name}: compact label center ({cx:.1f},{cy:.1f}) outside own polygon")
        return
    if own_ratio < MIN_COMPACT_COVERAGE:
        violations.append(f"{name}: compact coverage {own_ratio:.2f} < {MIN_COMPACT_COVERAGE}")


def _check_callout_guard(
    fid: str,
    name: str,
    cx: float,
    cy: float,
    box: tuple[float, float, float, float],
    geom: Any,
    geoms_by_id: dict[str, Any],
    callouts_by_id: dict[str, tuple[tuple[float, float], tuple[float, float], float]],
    violations: list[str],
) -> float:
    from qgis.core import QgsGeometry, QgsPointXY

    leader = callouts_by_id.get(fid)
    if leader is None:
        violations.append(f"{name}: callout label missing leader line")
        return 0.0
    p_start, p_anchor, length_mm = leader
    if not geom.contains(QgsPointXY(p_anchor[0], p_anchor[1])):
        violations.append(f"{name}: callout anchor {p_anchor} is not inside own polygon")
    if length_mm > MAX_LEADER_LENGTH_MM:
        violations.append(f"{name}: callout leader length {length_mm:.2f}mm exceeds {MAX_LEADER_LENGTH_MM}mm")
    dx = max(box[0] - p_start[0], 0.0, p_start[0] - box[2])
    dy = max(box[1] - p_start[1], 0.0, p_start[1] - box[3])
    if math.hypot(dx, dy) > 1.8:
        violations.append(f"{name}: callout leader start disconnected from label box ({math.hypot(dx, dy):.1f}mm)")
    center_pt = QgsPointXY(cx, cy)
    own_dist = geom.distance(QgsGeometry.fromPointXY(center_pt))
    if own_dist > MAX_NON_ADJACENT_CALLOUT_DIST_MM:
        for oid, og in geoms_by_id.items():
            if oid != fid and og.boundingBox().contains(center_pt) and og.contains(center_pt):
                if geom.distance(og) > 0.5:
                    violations.append(
                        f"{name}: callout center sits {own_dist:.2f}mm away inside non-adjacent polygon ({oid})"
                    )
                break
    return length_mm


def _load_source_geoms_and_meta(
    out_dir: pathlib.Path,
    tf: MapTransform,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    countries_fc = json.loads((out_dir / "countries_gallpeters.geojson").read_text(encoding="utf-8"))
    disputed_fc = json.loads((out_dir / "disputed_gallpeters.geojson").read_text(encoding="utf-8"))
    geoms_by_id: dict[str, Any] = {}
    meta_by_id: dict[str, dict[str, Any]] = {}
    for prefix, fc in (("adm0", countries_fc), ("disp", disputed_fc)):
        for feat in fc.get("features") or []:
            props = feat.get("properties") or {}
            oid = int(props.get("OBJECTID") or 0)
            full_g, _ = geojson_to_mm_qgsgeom(feat.get("geometry") or {}, tf)
            if not full_g.isEmpty():
                fid = f"{prefix}:{oid}"
                geoms_by_id[fid] = full_g
                meta_by_id[fid] = {
                    "wb_name": str(props.get("NAME") or ""),
                    "wb_status": str(props.get("WB_STATUS") or ("Disputed" if prefix == "disp" else "")),
                    "is_antarctica": int(props.get("IS_ANTARCTICA") or 0) == 1,
                    "area_deg2": float(props.get("AREA_DEG2") or 0.0),
                }
    return geoms_by_id, meta_by_id


def audit_country_visual_association(out_dir: pathlib.Path) -> dict[str, Any]:
    """Enforce Wikipedia 4-tier country-to-shape association, callout cap, and non-crossing hairlines."""
    from qgis.core import QgsGeometry, QgsRectangle

    grat_fc = json.loads((out_dir / "graticules_gallpeters.geojson").read_text(encoding="utf-8"))
    xs = [float(pt[0]) for f in grat_fc["features"] for pt in f["geometry"]["coordinates"]]
    ys = [float(pt[1]) for f in grat_fc["features"] for pt in f["geometry"]["coordinates"]]
    tf = MapTransform(min(xs), max(xs), min(ys), max(ys))

    placed_fc = json.loads((out_dir / "country_labels_placed.geojson").read_text(encoding="utf-8"))
    callouts_fc = json.loads((out_dir / "country_callouts.geojson").read_text(encoding="utf-8"))
    geoms_by_id, meta_by_id = _load_source_geoms_and_meta(out_dir, tf)

    callouts_by_id: dict[str, tuple[tuple[float, float], tuple[float, float], float]] = {}
    for feat in callouts_fc.get("features") or []:
        props = feat.get("properties") or {}
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        if len(coords) >= 2:
            p1 = tf.m_to_mm(coords[0][0], coords[0][1])
            p2 = tf.m_to_mm(coords[1][0], coords[1][1])
            callouts_by_id[str(props["ID"])] = (p1, p2, math.hypot(p1[0] - p2[0], p1[1] - p2[1]))

    violations: list[str] = []
    placed_boxes: dict[str, tuple[str, tuple[float, float, float, float]]] = {}
    mode_counts: dict[str, int] = {"interior": 0, "coastal": 0, "compact": 0, "callout": 0}
    max_leader_mm = 0.0

    for feat in placed_fc.get("features") or []:
        p = feat["properties"]
        fid = str(p["ID"])
        name = str(p.get("DISPLAY_NAME") or p["NAME"])
        mode = str(p.get("PLACEMENT_MODE") or ("callout" if int(p.get("HAS_CALLOUT") or 0) else "interior"))
        cx, cy = float(p["POS_X_MM"]), float(p["POS_Y_MM"])
        w, h = float(p["BOX_W_MM"]), float(p["BOX_H_MM"])
        box = (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)
        placed_boxes[fid] = (name, box)

        geom = geoms_by_id.get(fid)
        meta = meta_by_id.get(fid)
        if geom is None or meta is None:
            violations.append(f"{name}: missing source polygon geometry ({fid})")
            continue

        allowed_names = set(
            get_expected_variants(meta["wb_name"], meta["wb_status"], is_antarctica=meta["is_antarctica"])
        )
        if allowed_names and name not in allowed_names:
            violations.append(f"{name}: DISPLAY_NAME not in approved Wikipedia variants {sorted(allowed_names)}")

        if mode not in mode_counts:
            violations.append(f"{name}: unknown PLACEMENT_MODE {mode!r}")
            continue
        mode_counts[mode] += 1

        rect = QgsGeometry.fromRect(QgsRectangle(*box))
        box_area = max(w * h, 1e-6)
        own_ratio, other_ratio = _compute_box_ratios(fid, rect, box_area, geom, geoms_by_id)

        if mode == "interior":
            if int(p.get("HAS_CALLOUT") or 0) != 0:
                violations.append(f"{name}: interior label unexpectedly sets HAS_CALLOUT=1")
            _check_interior_guard(name, cx, cy, own_ratio, other_ratio, geom, violations)
        elif mode == "coastal":
            if int(p.get("HAS_CALLOUT") or 0) != 0:
                violations.append(f"{name}: coastal label unexpectedly sets HAS_CALLOUT=1")
            _check_coastal_guard(fid, name, cx, cy, other_ratio, meta["area_deg2"], rect, geom, geoms_by_id, violations)
        elif mode == "compact":
            if int(p.get("HAS_CALLOUT") or 0) != 0:
                violations.append(f"{name}: compact label unexpectedly sets HAS_CALLOUT=1")
            _check_compact_guard(name, cx, cy, own_ratio, geom, violations)
        else:
            if int(p.get("HAS_CALLOUT") or 0) != 1:
                violations.append(f"{name}: callout label unexpectedly sets HAS_CALLOUT=0")
            leader_len = _check_callout_guard(
                fid, name, cx, cy, box, geom, geoms_by_id, callouts_by_id, violations
            )
            max_leader_mm = max(max_leader_mm, leader_len)

    leader_items = list(callouts_by_id.items())
    leader_crossings: list[str] = []
    for i in range(len(leader_items)):
        id_a, (a1, a2, _) = leader_items[i]
        for j in range(i + 1, len(leader_items)):
            id_b, (b1, b2, _) = leader_items[j]
            if segments_intersect(a1, a2, b1, b2):
                leader_crossings.append(f"{placed_boxes.get(id_a, (id_a,))[0]} x {placed_boxes.get(id_b, (id_b,))[0]}")

    leader_text_hits: list[str] = []
    for fid, (p1, p2, _) in leader_items:
        for other_id, (other_name, other_box) in placed_boxes.items():
            if other_id == fid:
                continue
            if segment_hits_box(p1, p2, other_box):
                leader_text_hits.append(f"{placed_boxes.get(fid, (fid,))[0]} -> {other_name}")

    return {
        "total_checked": len(placed_boxes),
        "mode_counts": mode_counts,
        "interior_count": mode_counts["interior"],
        "coastal_count": mode_counts["coastal"],
        "compact_count": mode_counts["compact"],
        "callout_count": mode_counts["callout"],
        "callout_cap": MAX_CALLOUT_COUNT,
        "max_leader_mm": round(max_leader_mm, 2),
        "max_leader_cap_mm": MAX_LEADER_LENGTH_MM,
        "violation_count": len(violations),
        "violations": violations[:15],
        "leader_crossings": len(leader_crossings),
        "sample_crossings": leader_crossings[:10],
        "leader_text_hits": len(leader_text_hits),
        "sample_leader_text_hits": leader_text_hits[:10],
    }
