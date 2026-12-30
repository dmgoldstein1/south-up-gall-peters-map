#!/usr/bin/env python3
"""Rotate projected World Bank GeoJSON 180 degrees ([-x, -y]) and write web assets."""
from __future__ import annotations

import json
import math
import pathlib
import sys
from typing import Any

from osgeo import ogr

ogr.DontUseExceptions()

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "out"
DST = ROOT / "out" / "web" / "data"

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import country_names as cn

# Gall-Peters (+proj=cea +lat_ts=45) pole-to-equator span in meters (WGS84).
GALL_PETERS_MAX_Y_M = 8984818.1
ISOLATED_MIN_DIST_M = 140000.0
WORLD_COMPACT_LABELS: dict[str, str] = {
    "DEMOCRATIC REPUBLIC OF THE CONGO": "DR CONGO",
    "CENTRAL AFRICAN REPUBLIC": "CENTRAL\nAFRICAN REP.",
    "UNITED KINGDOM": "UNITED\nKINGDOM",
}


COUNTRY_INPUT_PROPS: tuple[str, ...] = (
    "NAME",
    "ADMIN",
    "WB_STATUS",
    "AREA_DEG2",
    "ISO_A3",
    "MAP_COLOR_ID",
    "MAP_COLOR_HEX",
    "MAP_COLOR_HEX_DARK",
)
COUNTRY_DROP_AFTER_ENRICH: tuple[str, ...] = ("ISO_A3",)
DISPUTED_INPUT_PROPS: tuple[str, ...] = (
    "NAME",
    "ADMIN",
    "AREA_DEG2",
    "IS_ANTARCTICA",
    "DISPUTE_STATUS",
)
PLACES_KEEP_PROPS: tuple[str, ...] = ("NAME", "SCALERANK", "RANK_MAX", "WB_CITY_CL")
ADM0_KEEP_PROPS: tuple[str, ...] = ("WB_STYLE", "IS_DISPUTED")
GRATICULES_KEEP_PROPS: tuple[str, ...] = ("direction", "degrees")
OVERVIEW_SIMPLIFY_TOL_M = 8000.0
OVERVIEW_PRESERVE_SMALL_VERTS = 30


def _neg(val: float, ndigits: int | None = None) -> int | float:
    negated = -float(val)
    if ndigits == 0:
        rounded = round(negated)
        return 0 if rounded == 0 else rounded
    if ndigits is not None:
        negated = round(negated, ndigits)
    return 0 if negated == 0 else negated


def rotate_coords(coords: Any, ndigits: int | None = None) -> Any:
    if not isinstance(coords, list):
        return coords
    if not coords:
        return []
    if isinstance(coords[0], (int, float)):
        if len(coords) < 2:
            raise ValueError(f"Coordinate must have at least 2 elements: {coords!r}")
        return [_neg(coords[0], ndigits), _neg(coords[1], ndigits), *coords[2:]]
    return [rotate_coords(item, ndigits=ndigits) for item in coords]


def rotate_geometry(geom: dict[str, Any] | None, ndigits: int | None = None) -> dict[str, Any] | None:
    if geom is None:
        return None
    out = {k: v for k, v in geom.items() if k != "bbox"}
    gtype = out.get("type")
    if gtype == "GeometryCollection":
        geoms = out.get("geometries") or []
        out["geometries"] = [rotate_geometry(g, ndigits=ndigits) for g in geoms]
    elif "coordinates" in out:
        out["coordinates"] = rotate_coords(out["coordinates"], ndigits=ndigits)
    return out


def rotate_fc(
    fc: dict[str, Any],
    keep_props: tuple[str, ...] | None = None,
    ndigits: int | None = None,
) -> dict[str, Any]:
    out = {
        k: v
        for k, v in fc.items()
        if k not in ("crs", "bbox", "xy_coordinate_resolution")
    }
    rotated_features = []
    for feat in fc.get("features", []):
        f_out = {k: v for k, v in feat.items() if k != "bbox"}
        if keep_props is not None:
            props = feat.get("properties") or {}
            f_out["properties"] = {k: props[k] for k in keep_props if k in props}
        f_out["geometry"] = rotate_geometry(feat.get("geometry"), ndigits=ndigits)
        rotated_features.append(f_out)
    out["features"] = rotated_features
    return out


def update_extent_from_coords(coords: Any, ext: list[float]) -> None:
    if not isinstance(coords, list) or not coords:
        return
    if isinstance(coords[0], (int, float)):
        if len(coords) >= 2:
            x = float(coords[0])
            y = float(coords[1])
            ext[0] = min(ext[0], x)
            ext[1] = min(ext[1], y)
            ext[2] = max(ext[2], x)
            ext[3] = max(ext[3], y)
    else:
        for item in coords:
            update_extent_from_coords(item, ext)


def update_extent_from_geometry(geom: dict[str, Any] | None, ext: list[float]) -> None:
    if not geom:
        return
    if geom.get("type") == "GeometryCollection":
        for child in geom.get("geometries") or []:
            update_extent_from_geometry(child, ext)
    elif "coordinates" in geom:
        update_extent_from_coords(geom["coordinates"], ext)


def largest_polygon(geom: ogr.Geometry) -> ogr.Geometry:
    gtype = ogr.GT_Flatten(geom.GetGeometryType())
    if gtype == ogr.wkbMultiPolygon and geom.GetGeometryCount() > 0:
        best = geom.GetGeometryRef(0)
        best_area = best.GetArea()
        for idx in range(1, geom.GetGeometryCount()):
            part = geom.GetGeometryRef(idx)
            area = part.GetArea()
            if area > best_area:
                best = part
                best_area = area
        return best
    return geom


def write_js_data_wrapper(key: str, json_payload: str, dst_path: pathlib.Path) -> None:
    """Emit a deterministic classic-script JS wrapper for direct file:// loading."""
    safe_payload = json_payload.replace("</", "<\\/")
    content = (
        "window.__SOUTH_UP_DATA__ = window.__SOUTH_UP_DATA__ || {};\n"
        f"window.__SOUTH_UP_DATA__[{json.dumps(key)}] = {safe_payload};\n"
    )
    dst_path.write_text(content, encoding="utf-8")


def build_subdivision_labels(
    src_path: pathlib.Path,
    dst_path: pathlib.Path,
    js_dst_path: pathlib.Path | None = None,
) -> int:
    """Create a compact south-up Point FeatureCollection for World Bank Admin-1 labels."""
    ds = ogr.Open(str(src_path))
    if ds is None:
        raise RuntimeError(f"OGR could not open {src_path}")
    lyr = ds.GetLayer(0)
    keep_fields = ("name", "admin", "scalerank")
    field_indices = {f: lyr.FindFieldIndex(f, 0) for f in keep_fields}

    features: list[dict[str, Any]] = []
    for feat in lyr:
        geom = feat.GetGeometryRef()
        if geom is None or geom.IsEmpty():
            continue
        name = feat.GetField(field_indices["name"]) if field_indices["name"] >= 0 else None
        if not name or not str(name).strip():
            continue
        target = largest_polygon(geom)
        pt = target.PointOnSurface()
        if pt is None or pt.IsEmpty():
            pt = target.Centroid()
        if pt is None or pt.IsEmpty():
            continue
        x = _neg(pt.GetX(), ndigits=0)
        y = _neg(pt.GetY(), ndigits=0)
        props = {
            k: feat.GetField(idx)
            for k, idx in field_indices.items()
            if idx >= 0 and feat.GetField(idx) is not None
        }
        features.append({
            "type": "Feature",
            "properties": props,
            "geometry": {"type": "Point", "coordinates": [x, y]},
        })

    fc = {"type": "FeatureCollection", "features": features}
    payload = json.dumps(fc, separators=(",", ":"), sort_keys=True)
    dst_path.write_text(payload, encoding="utf-8")
    if js_dst_path is not None:
        write_js_data_wrapper("subdivision_labels", payload, js_dst_path)
    return len(features)


def _y_to_lat(y_meters: float) -> float:
    ratio = max(-1.0, min(1.0, float(y_meters) / GALL_PETERS_MAX_Y_M))
    return math.degrees(math.asin(ratio))


def _load_ogr_geometries(src_path: pathlib.Path) -> list[tuple[ogr.Geometry | None, tuple[float, float, float, float] | None]]:
    ds = ogr.Open(str(src_path))
    if ds is None:
        raise RuntimeError(f"OGR could not open {src_path}")
    lyr = ds.GetLayer(0)
    geoms: list[tuple[ogr.Geometry | None, tuple[float, float, float, float] | None]] = []
    for feat in lyr:
        geom = feat.GetGeometryRef()
        if geom is None or geom.IsEmpty():
            geoms.append((None, None))
        else:
            cloned = geom.Clone()
            geoms.append((cloned, cloned.GetEnvelope()))
    return geoms


def _is_isolated_ocean_feature(
    idx: int,
    name: str,
    feats: list[dict[str, Any]],
    geoms: list[tuple[ogr.Geometry | None, tuple[float, float, float, float] | None]],
) -> bool:
    geom, env = geoms[idx]
    if geom is None or env is None:
        return False
    min_dist = math.inf
    for j, other in enumerate(feats):
        if j == idx:
            continue
        oprops = other.get("properties") or {}
        if oprops.get("NAME") == name:
            continue
        ostatus = str(oprops.get("WB_STATUS") or "")
        oarea = float(oprops.get("AREA_DEG2") or 0.0)
        if ostatus != "Member State" and oarea < 0.5:
            continue
        ogeom, oenv = geoms[j]
        if ogeom is None or oenv is None:
            continue
        dx = max(0.0, env[0] - oenv[1], oenv[0] - env[1])
        dy = max(0.0, env[2] - oenv[3], oenv[2] - env[3])
        if math.hypot(dx, dy) >= min_dist:
            continue
        dist = geom.Distance(ogeom)
        if dist < min_dist:
            min_dist = dist
            if min_dist < ISOLATED_MIN_DIST_M:
                return False
    return min_dist >= ISOLATED_MIN_DIST_M


def _compute_label_anchor(geom: ogr.Geometry | None) -> list[int | float] | None:
    """Return a south-up [x, y] interior point guaranteed to intersect the largest polygon."""
    if geom is None or geom.IsEmpty():
        return None
    lpoly = largest_polygon(geom)
    pt = lpoly.PointOnSurface()
    if pt is None or pt.IsEmpty():
        pt = lpoly.Centroid()
    if pt is None or pt.IsEmpty():
        return None
    raw_x, raw_y = pt.GetX(), pt.GetY()
    for digits in (0, 1, 2):
        sx = _neg(raw_x, ndigits=digits)
        sy = _neg(raw_y, ndigits=digits)
        cand = ogr.Geometry(ogr.wkbPoint)
        cand.AddPoint(-float(sx), -float(sy))
        if lpoly.Intersects(cand):
            return [sx, sy]
    return [_neg(raw_x, ndigits=3), _neg(raw_y, ndigits=3)]


def enrich_country_features(fc_rotated: dict[str, Any], src_path: pathlib.Path) -> None:
    """Bake shared Wikipedia-inspired display names, tiers, stacks, and harmonized label colors."""
    feats = fc_rotated.get("features", [])
    geoms = _load_ogr_geometries(src_path)
    if len(geoms) != len(feats):
        raise RuntimeError(f"Feature count mismatch for {src_path}: {len(geoms)} vs {len(feats)}")

    # Identify the primary (largest) feature for each (NAME, WB_STATUS) so tiny overseas
    # fragments (e.g., Azores, Réunion, duplicate Monaco) do not spam duplicate labels.
    max_area_by_key: dict[tuple[str, str], float] = {}
    for feat in feats:
        props = feat.get("properties") or {}
        key = (str(props.get("NAME") or ""), str(props.get("WB_STATUS") or ""))
        area = float(props.get("AREA_DEG2") or 0.0)
        if area > max_area_by_key.get(key, -1.0):
            max_area_by_key[key] = area

    seen_primary: set[tuple[str, str]] = set()
    for idx, feat in enumerate(feats):
        props = feat.setdefault("properties", {})
        wb_name = str(props.get("NAME") or props.get("ADMIN") or "")
        wb_status = str(props.get("WB_STATUS") or "")
        area = float(props.get("AREA_DEG2") or 0.0)
        iso_a3 = str(props.get("ISO_A3") or "")
        is_member = wb_status == "Member State"
        is_territory = 0 if is_member else 1

        key = (wb_name, wb_status)
        is_primary = 0
        if key not in seen_primary and abs(area - max_area_by_key.get(key, -1.0)) <= 1e-9:
            seen_primary.add(key)
            is_primary = 1
        elif iso_a3 == "GUF" and area >= 2.0:
            # French Guiana is a distinct South American mainland polygon.
            is_primary = 1

        geom, _env = geoms[idx]
        lat = 0.0
        if geom is not None:
            lpoly = largest_polygon(geom)
            lenv = lpoly.GetEnvelope()
            lat = _y_to_lat(0.5 * (lenv[2] + lenv[3]))

        disp = cn.display_name(wb_name, wb_status, is_antarctica=False)
        tier = cn.label_tier(area, wb_status, is_antarctica=False)
        stacked = cn.stack_label(disp, lat)
        cid = props.get("MAP_COLOR_ID")
        light_hex, dark_hex = cn.label_colors(
            int(cid) if isinstance(cid, (int, float)) else None,
            kind="member" if is_member else "territory",
        )

        is_isolated = 0
        if (
            is_primary == 1
            and tier == 5
            and (is_member or area >= 0.2)
            and _is_isolated_ocean_feature(idx, wb_name, feats, geoms)
        ):
            is_isolated = 1

        props["DISPLAY_NAME"] = disp
        props["LABEL_TEXT"] = stacked
        if disp in WORLD_COMPACT_LABELS:
            props["LABEL_TEXT_WORLD"] = WORLD_COMPACT_LABELS[disp]
        props["LABEL_TIER"] = tier
        props["IS_TERRITORY"] = is_territory
        props["IS_PRIMARY_ADMIN"] = is_primary
        props["IS_ISOLATED"] = is_isolated
        props["LABEL_COLOR_LIGHT"] = light_hex
        props["LABEL_COLOR_DARK"] = dark_hex
        anchor = _compute_label_anchor(geom)
        if anchor is not None:
            props["LABEL_ANCHOR"] = anchor
        for drop_key in COUNTRY_DROP_AFTER_ENRICH:
            props.pop(drop_key, None)


def enrich_disputed_features(fc_rotated: dict[str, Any], src_path: pathlib.Path) -> None:
    """Bake display names, tiers, stacks, and harmonized colors for Antarctica & NDLSA."""
    feats = fc_rotated.get("features", [])
    geoms = _load_ogr_geometries(src_path)
    if len(geoms) != len(feats):
        raise RuntimeError(f"Feature count mismatch for {src_path}: {len(geoms)} vs {len(feats)}")

    for idx, feat in enumerate(feats):
        props = feat.setdefault("properties", {})
        wb_name = str(props.get("NAME") or "")
        is_ant = int(props.get("IS_ANTARCTICA") or 0) == 1
        area = float(props.get("AREA_DEG2") or 0.0)

        geom, _env = geoms[idx]
        lat = 0.0
        if geom is not None:
            lpoly = largest_polygon(geom)
            lenv = lpoly.GetEnvelope()
            lat = _y_to_lat(0.5 * (lenv[2] + lenv[3]))

        disp = cn.display_name(wb_name, "", is_antarctica=is_ant)
        tier = cn.label_tier(area, "", is_antarctica=is_ant)
        stacked = cn.stack_label(disp, lat)
        light_hex, dark_hex = cn.label_colors(None, kind="antarctica" if is_ant else "ndlsa")

        props["DISPLAY_NAME"] = disp
        props["LABEL_TEXT"] = stacked
        props["LABEL_TIER"] = tier
        props["LABEL_COLOR_LIGHT"] = light_hex
        props["LABEL_COLOR_DARK"] = dark_hex
        anchor = _compute_label_anchor(geom)
        if anchor is not None:
            props["LABEL_ANCHOR"] = anchor


def _count_coords(coords: Any) -> int:
    if not isinstance(coords, list) or not coords:
        return 0
    if isinstance(coords[0], (int, float)):
        return 1
    return sum(_count_coords(item) for item in coords)


def _sq_seg_dist(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    dx = bx - ax
    dy = by - ay
    if dx == 0.0 and dy == 0.0:
        return (px - ax) * (px - ax) + (py - ay) * (py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    if t < 0.0:
        cx, cy = ax, ay
    elif t > 1.0:
        cx, cy = bx, by
    else:
        cx, cy = ax + t * dx, ay + t * dy
    return (px - cx) * (px - cx) + (py - cy) * (py - cy)


def _dp_open_line(pts: list[list[Any]], tol_sq: float) -> list[list[Any]]:
    n = len(pts)
    if n <= 2:
        return pts
    keep = bytearray(n)
    keep[0] = 1
    keep[n - 1] = 1
    stack: list[tuple[int, int]] = [(0, n - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi <= lo + 1:
            continue
        ax, ay = float(pts[lo][0]), float(pts[lo][1])
        bx, by = float(pts[hi][0]), float(pts[hi][1])
        best_idx = -1
        best_d2 = tol_sq
        for i in range(lo + 1, hi):
            d2 = _sq_seg_dist(float(pts[i][0]), float(pts[i][1]), ax, ay, bx, by)
            if d2 > best_d2:
                best_d2 = d2
                best_idx = i
        if best_idx > 0:
            keep[best_idx] = 1
            stack.append((lo, best_idx))
            stack.append((best_idx, hi))
    return [pts[i] for i in range(n) if keep[i]]


def _simplify_closed_ring(
    ring: list[list[Any]], tol_sq: float, is_hole: bool
) -> list[list[Any]] | None:
    if len(ring) <= 4:
        return ring
    x0, y0 = float(ring[0][0]), float(ring[0][1])
    far_idx = 1
    far_d2 = -1.0
    for i in range(1, len(ring) - 1):
        dx = float(ring[i][0]) - x0
        dy = float(ring[i][1]) - y0
        d2 = dx * dx + dy * dy
        if d2 > far_d2:
            far_d2 = d2
            far_idx = i
    if is_hole and far_d2 < tol_sq:
        return None
    left = _dp_open_line(ring[: far_idx + 1], tol_sq)
    right = _dp_open_line(ring[far_idx:], tol_sq)
    merged = left[:-1] + right
    if len(merged) < 4:
        return None if is_hole else ring
    if merged[0] != merged[-1]:
        merged[-1] = merged[0]
    return merged


def _simplify_line_coords(line: list[list[Any]], tol_sq: float) -> list[list[Any]]:
    if len(line) <= 2:
        return line
    if line[0] == line[-1] and len(line) > 3:
        ring = _simplify_closed_ring(line, tol_sq, is_hole=False)
        return ring if ring is not None else line
    return _dp_open_line(line, tol_sq)


def _simplify_polygon_coords(
    rings: list[list[list[Any]]], tol_sq: float
) -> list[list[list[Any]]]:
    if not rings:
        return rings
    outer = _simplify_closed_ring(rings[0], tol_sq, is_hole=False)
    out = [outer if outer is not None else rings[0]]
    for hole in rings[1:]:
        simp_hole = _simplify_closed_ring(hole, tol_sq, is_hole=True)
        if simp_hole is not None:
            out.append(simp_hole)
    return out


def _point_in_ring(px: float, py: float, ring: list[list[Any]]) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    x1, y1 = float(ring[0][0]), float(ring[0][1])
    for i in range(1, n):
        x2, y2 = float(ring[i][0]), float(ring[i][1])
        if (y1 > py) != (y2 > py):
            x_hit = x1 + (py - y1) * (x2 - x1) / (y2 - y1)
            if px < x_hit:
                inside = not inside
        x1, y1 = x2, y2
    return inside


def _point_in_polygon(px: float, py: float, rings: list[list[list[Any]]]) -> bool:
    if not rings or not _point_in_ring(px, py, rings[0]):
        return False
    return not any(_point_in_ring(px, py, hole) for hole in rings[1:])


def _point_in_geom_dict(px: float, py: float, geom: dict[str, Any]) -> bool:
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "Polygon":
        return _point_in_polygon(px, py, coords)
    if gtype == "MultiPolygon":
        return any(_point_in_polygon(px, py, poly) for poly in coords)
    return True


def _simplify_geom_dict(
    geom: dict[str, Any] | None,
    tol_m: float,
    preserve_small: bool,
    anchor: list[int | float] | None,
) -> dict[str, Any] | None:
    if geom is None:
        return None
    if preserve_small and _count_coords(geom.get("coordinates")) <= OVERVIEW_PRESERVE_SMALL_VERTS:
        return geom
    tol_sq = tol_m * tol_m
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if gtype == "LineString" and isinstance(coords, list):
        simp_coords = _simplify_line_coords(coords, tol_sq)
    elif gtype == "MultiLineString" and isinstance(coords, list):
        simp_coords = [_simplify_line_coords(line, tol_sq) for line in coords]
    elif gtype == "Polygon" and isinstance(coords, list):
        simp_coords = _simplify_polygon_coords(coords, tol_sq)
    elif gtype == "MultiPolygon" and isinstance(coords, list):
        simp_coords = [_simplify_polygon_coords(poly, tol_sq) for poly in coords]
    else:
        return geom
    sd = {"type": gtype, "coordinates": simp_coords}
    if anchor is not None and len(anchor) >= 2 and not _point_in_geom_dict(
        float(anchor[0]), float(anchor[1]), sd
    ):
        return geom
    return sd


def _simplify_fc_for_overview(
    fc: dict[str, Any],
    tol_m: float,
    preserve_small_polys: bool,
) -> dict[str, Any]:
    out_feats: list[dict[str, Any]] = []
    for feat in fc.get("features", []):
        props = feat.get("properties") or {}
        anchor = props.get("LABEL_ANCHOR") if preserve_small_polys else None
        geom = _simplify_geom_dict(
            feat.get("geometry"),
            tol_m=tol_m,
            preserve_small=preserve_small_polys,
            anchor=anchor if isinstance(anchor, list) else None,
        )
        out_feats.append({"type": "Feature", "properties": props, "geometry": geom})
    return {"type": "FeatureCollection", "features": out_feats}


def main() -> None:
    DST.mkdir(parents=True, exist_ok=True)
    ext = [math.inf, math.inf, -math.inf, -math.inf]

    layer_specs = [
        ("countries", COUNTRY_INPUT_PROPS, 0, True),
        ("disputed", DISPUTED_INPUT_PROPS, 0, True),
        ("adm0_boundaries", ADM0_KEEP_PROPS, 0, False),
        ("graticules", GRATICULES_KEEP_PROPS, 0, True),
        ("places", PLACES_KEEP_PROPS, 0, False),
        ("subdivisions_lines", (), 0, False),
    ]

    counts: dict[str, int] = {}
    rotated_layers: dict[str, dict[str, Any]] = {}
    for name, keep_props, ndigits, include_in_extent in layer_specs:
        src_path = SRC / f"{name}_gallpeters.geojson"
        fc = json.loads(src_path.read_text(encoding="utf-8"))
        fc_rotated = rotate_fc(fc, keep_props=keep_props, ndigits=ndigits)
        if name == "countries":
            enrich_country_features(fc_rotated, src_path)
        elif name == "disputed":
            enrich_disputed_features(fc_rotated, src_path)
        if include_in_extent:
            for feat in fc_rotated.get("features", []):
                update_extent_from_geometry(feat.get("geometry"), ext)

        dst_path = DST / f"{name}.geojson"
        payload = json.dumps(fc_rotated, separators=(",", ":"), sort_keys=True)
        dst_path.write_text(payload, encoding="utf-8")
        write_js_data_wrapper(name, payload, DST / f"{name}.js")
        counts[name] = len(fc_rotated.get("features", []))
        rotated_layers[name] = fc_rotated

    label_count = build_subdivision_labels(
        SRC / "subdivisions_gallpeters.geojson",
        DST / "subdivision_labels.geojson",
        DST / "subdivision_labels.js",
    )
    counts["subdivision_labels"] = label_count

    if any(not math.isfinite(v) for v in ext):
        raise RuntimeError(f"Failed to compute finite extent: {ext!r}")
    rounded_ext = [round(v, 1) for v in ext]
    if rounded_ext[0] >= rounded_ext[2] or rounded_ext[1] >= rounded_ext[3]:
        raise RuntimeError(f"Invalid rotated extent: {rounded_ext!r}")

    extent_payload = json.dumps(rounded_ext, separators=(",", ":"))
    (DST / "extent.json").write_text(extent_payload, encoding="utf-8")
    write_js_data_wrapper("extent", extent_payload, DST / "extent.js")

    subdiv_labels_fc = json.loads((DST / "subdivision_labels.geojson").read_text(encoding="utf-8"))
    overview_bundle = {
        "extent": rounded_ext,
        "graticules": rotated_layers["graticules"],
        "countries": _simplify_fc_for_overview(
            rotated_layers["countries"], OVERVIEW_SIMPLIFY_TOL_M, preserve_small_polys=True
        ),
        "disputed": _simplify_fc_for_overview(
            rotated_layers["disputed"], OVERVIEW_SIMPLIFY_TOL_M, preserve_small_polys=True
        ),
        "adm0_boundaries": _simplify_fc_for_overview(
            rotated_layers["adm0_boundaries"], OVERVIEW_SIMPLIFY_TOL_M, preserve_small_polys=False
        ),
        "subdivisions_lines": _simplify_fc_for_overview(
            rotated_layers["subdivisions_lines"], OVERVIEW_SIMPLIFY_TOL_M, preserve_small_polys=False
        ),
        "subdivision_labels": subdiv_labels_fc,
        "places": rotated_layers["places"],
    }
    overview_payload = json.dumps(overview_bundle, separators=(",", ":"), sort_keys=True)
    (DST / "overview.json").write_text(overview_payload, encoding="utf-8")
    print(
        "extent:",
        rounded_ext,
        "counts:",
        counts,
        f"overview.json: {len(overview_payload)} bytes",
    )


if __name__ == "__main__":
    main()
