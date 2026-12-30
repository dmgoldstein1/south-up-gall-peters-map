"""Web deliverable acceptance checks for the South-Up Gall-Peters interactive map."""
from __future__ import annotations

import json
import math
import pathlib
import re
from typing import Any

WEB_JS_KEYS = (
    "extent",
    "graticules",
    "countries",
    "disputed",
    "subdivisions_lines",
    "adm0_boundaries",
    "subdivision_labels",
    "places",
)
_JS_WRAPPER_RE = re.compile(
    r'^\s*window\.__SOUTH_UP_DATA__\s*=\s*window\.__SOUTH_UP_DATA__\s*\|\|\s*\{\};\s*'
    r'window\.__SOUTH_UP_DATA__\["([a-z0-9_]+)"\]\s*=\s*(.+?);\s*$',
    re.DOTALL,
)


def has_coordinates(geom: dict[str, Any]) -> bool:
    if geom.get("type") == "GeometryCollection":
        geoms = geom.get("geometries")
        return isinstance(geoms, list) and len(geoms) > 0 and all(
            isinstance(child, dict) and has_coordinates(child) for child in geoms
        )
    coords = geom.get("coordinates")
    return isinstance(coords, list) and len(coords) > 0


def iter_points(geom: dict[str, Any]):
    if geom.get("type") == "GeometryCollection":
        for child in geom.get("geometries") or []:
            if isinstance(child, dict):
                yield from iter_points(child)
        return
    coords = geom.get("coordinates")
    if not isinstance(coords, list):
        return

    def walk(node: Any):
        if not isinstance(node, list) or not node:
            return
        if isinstance(node[0], (int, float)):
            if len(node) >= 2:
                yield float(node[0]), float(node[1])
        else:
            for item in node:
                yield from walk(item)

    yield from walk(coords)


def _check_web_datasets(
    root: pathlib.Path,
    web_data_dir: pathlib.Path,
    stats: dict[str, Any],
    errors: list[str],
) -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for name in (
        "countries",
        "disputed",
        "adm0_boundaries",
        "graticules",
        "places",
        "subdivisions_lines",
        "subdivision_labels",
    ):
        path = web_data_dir / f"{name}.geojson"
        if not path.exists() or path.stat().st_size == 0:
            errors.append(f"missing or empty {path.relative_to(root)}")
            continue
        try:
            fc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"invalid JSON in {path.relative_to(root)}: {exc}")
            continue
        if fc.get("type") != "FeatureCollection" or not isinstance(fc.get("features"), list) or not fc["features"]:
            errors.append(f"{path.relative_to(root)} is not a non-empty FeatureCollection")
            continue
        if "crs" in fc:
            errors.append(f"{path.relative_to(root)} still contains stale top-level 'crs'")

        missing_coords = 0
        non_null_geoms = 0
        for feat in fc["features"]:
            geom = feat.get("geometry")
            if geom is None:
                continue
            non_null_geoms += 1
            if not isinstance(geom, dict) or not has_coordinates(geom):
                missing_coords += 1
        if non_null_geoms == 0:
            errors.append(f"{path.relative_to(root)} has no non-null geometries")
        if missing_coords > 0:
            errors.append(f"{path.relative_to(root)} has {missing_coords} geometry(ies) without coordinates")

        stats["datasets"][name] = {
            "bytes": path.stat().st_size,
            "features": len(fc["features"]),
            "non_null_geometries": non_null_geoms,
        }
        loaded[name] = fc
    return loaded


def _reference_country_centroids(
    countries_fc: dict[str, Any], disputed_fc: dict[str, Any] | None
) -> dict[str, dict[str, float] | None]:
    """Compute displayed centroids for the reference countries used to check south-up orientation."""
    targets: dict[str, dict[str, float] | None] = {"antarctica": None, "australia": None, "brazil": None}
    centroid_sources = list(countries_fc["features"])
    if disputed_fc is not None:
        centroid_sources.extend(disputed_fc["features"])
    for feat in centroid_sources:
        props = feat.get("properties") or {}
        names = {
            str(props.get("NAME") or "").strip().lower(),
            str(props.get("ADMIN") or "").strip().lower(),
        }
        for target in targets:
            if target in names and feat.get("geometry"):
                pts = list(iter_points(feat["geometry"]))
                if pts:
                    cx = sum(p[0] for p in pts) / len(pts)
                    cy = sum(p[1] for p in pts) / len(pts)
                    targets[target] = {"x": round(cx, 1), "y": round(cy, 1)}
    return targets


def _check_reference_orientations(
    targets: dict[str, dict[str, float] | None], errors: list[str]
) -> None:
    """Validate that the reference country centroids prove south-up orientation."""
    for target, pt in targets.items():
        if pt is None:
            errors.append(f"countries.geojson missing reference country {target!r} for orientation check")
    if targets["antarctica"] and not (targets["antarctica"]["y"] > 0):
        errors.append(f"Antarctica centroid not south-up (expected y > 0, got {targets['antarctica']})")
    if targets["australia"] and not (targets["australia"]["x"] < 0 and targets["australia"]["y"] > 0):
        errors.append(f"Australia centroid not rotated 180 deg (expected x < 0, y > 0, got {targets['australia']})")
    if targets["brazil"] and not (targets["brazil"]["x"] > 0 and targets["brazil"]["y"] > 0):
        errors.append(f"Brazil centroid not rotated 180 deg (expected x > 0, y > 0, got {targets['brazil']})")


def _check_country_fill_palette(
    countries_fc: dict[str, Any], stats: dict[str, Any], errors: list[str]
) -> None:
    """Validate fill-color metadata and report unique palette colors."""
    color_hexes: set[str] = set()
    missing_colors = 0
    for feat in countries_fc["features"]:
        props = feat.get("properties") or {}
        cid = props.get("MAP_COLOR_ID")
        chex = props.get("MAP_COLOR_HEX")
        if cid is None or not isinstance(chex, str) or not re.match(r"^#[0-9a-fA-F]{6}$", chex):
            missing_colors += 1
        else:
            color_hexes.add(chex.lower())
    stats["country_colors"] = {"unique_palette_colors": len(color_hexes), "missing_colors": missing_colors}
    if missing_colors > 0:
        errors.append(f"countries.geojson has {missing_colors} feature(s) missing MAP_COLOR_ID/MAP_COLOR_HEX")
    if len(color_hexes) < 4:
        errors.append(f"countries.geojson uses only {len(color_hexes)} fill color(s); expected >= 4")


def _check_country_color_borders(
    web_data_dir: pathlib.Path, stats: dict[str, Any], errors: list[str]
) -> None:
    """Use OGR to detect same-color neighboring countries and record border conflicts."""
    try:
        from osgeo import ogr

        ogr.DontUseExceptions()
        ds = ogr.Open(str(web_data_dir / "countries.geojson"))
        if ds is None:
            return
        geoms = []
        for f in ds.GetLayer(0):
            g = f.GetGeometryRef()
            if g is not None:
                geoms.append((
                    f.GetField("NAME") or str(f.GetFID()),
                    f.GetField("MAP_COLOR_ID"),
                    g.Clone(),
                    g.GetEnvelope(),
                ))
        conflicts = []
        for i, (ni, ci, gi, ei) in enumerate(geoms):
            for nj, cj, gj, ej in geoms[i + 1:]:
                if ci != cj:
                    continue
                if ei[1] + 1000.0 < ej[0] or ej[1] + 1000.0 < ei[0] or ei[3] + 1000.0 < ej[2] or ej[3] + 1000.0 < ei[2]:
                    continue
                if gi.Intersects(gj) or gi.Distance(gj) <= 1000.0:
                    conflicts.append((ni, nj, ci))
        stats["country_colors"]["border_conflicts"] = len(conflicts)
        if conflicts:
            errors.append(f"countries.geojson has {len(conflicts)} neighbor color conflict(s): {conflicts[:5]}")
        color_by_name = {name: cid for name, cid, _, _ in geoms}
        iceland_cid = color_by_name.get("Iceland")
        if iceland_cid is not None:
            for nbr in (
                "Greenland (Den.)",
                "Faroe Islands (Den.)",
                "United Kingdom",
                "Ireland",
                "Norway",
                "Svalbard and Jan Mayen (Nor.)",
            ):
                if color_by_name.get(nbr) == iceland_cid:
                    errors.append(
                        f"countries.geojson assigns Iceland and maritime neighbor {nbr} the same MAP_COLOR_ID={iceland_cid}"
                    )
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        errors.append(f"Failed neighbor color check via OGR: {exc}")


def _check_web_countries_orientation_and_colors(
    web_data_dir: pathlib.Path,
    countries_fc: dict[str, Any],
    disputed_fc: dict[str, Any] | None,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    targets = _reference_country_centroids(countries_fc, disputed_fc)
    stats["south_up_centroids"] = targets
    _check_reference_orientations(targets, errors)
    _check_country_fill_palette(countries_fc, stats, errors)
    _check_country_color_borders(web_data_dir, stats, errors)


def _check_web_js_wrappers(
    root: pathlib.Path,
    web_data_dir: pathlib.Path,
    loaded: dict[str, dict[str, Any]],
    extent: list[Any] | None,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Verify all 8 classic JS data wrappers exist, parse cleanly, and match their JSON/GeoJSON twins."""
    js_stats: dict[str, Any] = {}
    for key in WEB_JS_KEYS:
        js_path = web_data_dir / f"{key}.js"
        if not js_path.exists() or js_path.stat().st_size == 0:
            errors.append(f"missing or empty {js_path.relative_to(root)}")
            continue
        raw = js_path.read_text(encoding="utf-8")
        m = _JS_WRAPPER_RE.match(raw)
        if not m or m.group(1) != key:
            errors.append(f"{js_path.relative_to(root)} does not match classic window.__SOUTH_UP_DATA__[{key!r}] wrapper")
            continue
        try:
            payload = json.loads(m.group(2))
        except (json.JSONDecodeError, ValueError) as exc:
            errors.append(f"invalid JSON payload inside {js_path.relative_to(root)}: {exc}")
            continue
        if key == "extent":
            js_stats[key] = {"bytes": js_path.stat().st_size, "len": len(payload) if isinstance(payload, list) else None}
            if extent is not None and payload != extent:
                errors.append(f"extent.js payload {payload!r} does not match extent.json {extent!r}")
        else:
            feats = payload.get("features") if isinstance(payload, dict) else None
            if not isinstance(feats, list):
                errors.append(f"{js_path.relative_to(root)} payload is not a GeoJSON FeatureCollection")
                continue
            js_stats[key] = {"bytes": js_path.stat().st_size, "features": len(feats)}
            ref_fc = loaded.get(key)
            if ref_fc is not None and len(feats) != len(ref_fc.get("features") or []):
                errors.append(
                    f"{js_path.relative_to(root)} feature count ({len(feats)}) != "
                    f"{key}.geojson ({len(ref_fc.get('features') or [])})"
                )
    stats["js_data_wrappers"] = js_stats


def _check_web_extent_and_frame(
    root: pathlib.Path,
    web_dir: pathlib.Path,
    web_data_dir: pathlib.Path,
    loaded: dict[str, dict[str, Any]],
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    extent: list[Any] | None = None
    extent_path = web_data_dir / "extent.json"
    if not extent_path.exists() or extent_path.stat().st_size == 0:
        errors.append("missing or empty out/web/data/extent.json")
    else:
        try:
            parsed_extent = json.loads(extent_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"invalid JSON in extent.json: {exc}")
            parsed_extent = None
        if isinstance(parsed_extent, list):
            extent = parsed_extent
            stats["extent"] = extent
            if (
                len(extent) != 4
                or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in extent)
                or extent[0] >= extent[2]
                or extent[1] >= extent[3]
                or abs(extent[0]) <= 1e7
                or abs(extent[2]) <= 1e7
            ):
                errors.append(f"invalid metric extent in extent.json: {extent!r}")
        else:
            errors.append(f"extent.json must be a 4-element array, got {type(parsed_extent).__name__}")

    _check_web_js_wrappers(root, web_data_dir, loaded, extent, stats, errors)

    frame_path = web_dir / "map-frame.html"
    if not frame_path.exists() or frame_path.stat().st_size == 0:
        errors.append("missing or empty out/web/map-frame.html")
        return
    frame = frame_path.read_text(encoding="utf-8")
    stats["frame_bytes"] = frame_path.stat().st_size
    required_tokens = (
        "ol.js", "ZoomSlider", "ScaleLine", "ol-scale-imperial",
        "dataProjection: projection", "compass-rose", "map-legend", "theme-toggle",
        "deg-axis-top", "deg-axis-bottom", "deg-axis-left", "deg-axis-right",
        "__SOUTH_UP_DATA__", "createVectorSource",
        "updateWhileInteracting: true", "updateWhileAnimating: true",
        "global: true", "wrapX: true",
        "enableRotation: false", "altShiftDragRotate: false", "pinchRotate: false",
        "theme-crossfade-overlay", "data-source-link", "title-zoom-hint", "Zoom in To See All Country Names", "theme-dial", "theme-word-day", "theme-word-night", "theme-word-top", "theme-word-bottom", "textPath", "theme-option-day", "theme-option-night", "icon-sun", "icon-moon", "draft-watermark",
        "https://services.arcgis.com/iQ1dY19aHwbSDYIF/ArcGIS/rest/services/WB_GAD_Medium_Resolution/FeatureServer",
        "swatch-capital", "swatch-italic", "graticules_5", "graticules_1",
        *(f'<script src="data/{key}.js"></script>' for key in WEB_JS_KEYS),
    )
    missing_tokens = [tok for tok in required_tokens if tok not in frame]
    stats["frame_tokens_checked"] = list(required_tokens)
    if missing_tokens:
        errors.append(f"map-frame.html is missing required token(s): {missing_tokens}")
    if "new ol.control.FullScreen" in frame or "ol-full-screen" in frame:
        errors.append("map-frame.html must not include the removed FullScreen control")
    if re.search(r'<script[^>]*\btype\s*=\s*["\']module["\']', frame, re.IGNORECASE):
        errors.append("map-frame.html uses <script type='module'>, which breaks file:// loading")


def check_web(root: pathlib.Path, out_dir: pathlib.Path, errors: list[str]) -> dict[str, Any]:
    web_dir = out_dir / "web"
    web_data_dir = web_dir / "data"
    stats: dict[str, Any] = {"datasets": {}}

    loaded = _check_web_datasets(root, web_data_dir, stats, errors)
    countries_fc = loaded.get("countries")
    disputed_fc = loaded.get("disputed")
    adm0_bdy_fc = loaded.get("adm0_boundaries")
    subdivision_labels_fc = loaded.get("subdivision_labels")

    if disputed_fc is not None:
        ndlsa_count = sum(
            1 for f in disputed_fc["features"] if (f.get("properties") or {}).get("IS_ANTARCTICA") == 0
        )
        ant_count = sum(
            1 for f in disputed_fc["features"] if (f.get("properties") or {}).get("IS_ANTARCTICA") == 1
        )
        stats["disputed_areas"] = {"ndlsa_count": ndlsa_count, "antarctica_count": ant_count}
        if ndlsa_count < 20:
            errors.append(f"disputed.geojson has only {ndlsa_count} NDLSA features (expected >= 20)")
        if ant_count < 1:
            errors.append("disputed.geojson missing Antarctica polygon")

    if adm0_bdy_fc is not None:
        style_counts: dict[str, int] = {}
        for f in adm0_bdy_fc["features"]:
            st = str((f.get("properties") or {}).get("WB_STYLE") or "unknown")
            style_counts[st] = style_counts.get(st, 0) + 1
        disputed_line_count = sum(v for k, v in style_counts.items() if k != "Solid")
        stats["adm0_boundary_styles"] = style_counts
        if style_counts.get("Solid", 0) < 100 or disputed_line_count < 30:
            errors.append(f"adm0_boundaries.geojson unexpected WB_STYLE distribution: {style_counts}")

    if subdivision_labels_fc is not None:
        by_admin: dict[str, int] = {}
        for feat in subdivision_labels_fc["features"]:
            adm = (feat.get("properties") or {}).get("admin")
            if adm:
                by_admin[adm] = by_admin.get(adm, 0) + 1
        rus_count = by_admin.get("Russian Federation", 0) or by_admin.get("Russia", 0)
        stats["subdivision_coverage"] = {
            "total_countries": len(by_admin),
            "United States of America": by_admin.get("United States of America", 0),
            "Canada": by_admin.get("Canada", 0),
            "Russian Federation": rus_count,
        }
        if by_admin.get("United States of America", 0) < 50:
            errors.append(f"subdivision_labels.geojson missing US states: {by_admin.get('United States of America', 0)}")
        if by_admin.get("Canada", 0) < 13:
            errors.append(f"subdivision_labels.geojson missing Canadian provinces/territories: {by_admin.get('Canada', 0)}")
        if rus_count < 80:
            errors.append(f"subdivision_labels.geojson missing Russian subdivisions: {rus_count}")

    if countries_fc is not None:
        _check_web_countries_orientation_and_colors(web_data_dir, countries_fc, disputed_fc, stats, errors)
    _check_web_extent_and_frame(root, web_dir, web_data_dir, loaded, stats, errors)
    return stats
