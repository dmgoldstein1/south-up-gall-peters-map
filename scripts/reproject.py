#!/usr/bin/env python3
"""Reproject all World Bank GeoJSON layers into Gall-Peters using a single PyQGIS session.

Initializes QgsApplication and QGIS Processing once, then for each layer:
1. Runs native:reprojectlayer into the target PROJ4 CRS.
2. Validates metric Gall-Peters bounds, antimeridian wraparound spans, and OGR geometry validity.
3. If antimeridian wraparound artifacts are detected, wraps the dateline via ogr2ogr and reprojects.
4. If OGR reports invalid geometries, runs native:fixgeometries in-process, prunes empty geometries,
   writes canonical JSON, and re-validates.
"""
from __future__ import annotations

import atexit
import gc
import json
import math
import os
import pathlib
import re
import shutil
import subprocess  # nosec B404 - invokes trusted local ogr2ogr without shell
import sys
import tempfile
from typing import Any

# Ensure headless Qt defaults before importing/initializing QgsApplication.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TMP_RUNTIME_DIR: str | None = None
if not os.environ.get("XDG_RUNTIME_DIR"):
    _TMP_RUNTIME_DIR = tempfile.mkdtemp(prefix=f"qgis-reproject-{os.getuid()}-")
    os.environ["XDG_RUNTIME_DIR"] = _TMP_RUNTIME_DIR
    atexit.register(shutil.rmtree, _TMP_RUNTIME_DIR, True)
else:
    os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700, exist_ok=True)

from osgeo import ogr, osr
from qgis.core import (
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsProcessingFeedback,
)

ogr.DontUseExceptions()
osr.DontUseExceptions()

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "out"

LAYERS: tuple[tuple[str, str], ...] = (
    ("countries", "wb_adm0_countries"),
    ("disputed", "wb_disputed_areas"),
    ("adm0_boundaries", "wb_adm0_boundaries"),
    ("subdivisions", "wb_adm1_subdivisions"),
    ("subdivisions_lines", "wb_adm1_boundaries"),
    ("places", "wb_places"),
    ("graticules", "wb_graticules_15"),
)

RC_OK = 0
RC_ERROR = 1
RC_INVALID = 2
RC_SPANNING = 3
SEAM_EPS_DEG = 1e-5
LON0_RE = re.compile(r"\+lon_0=([+-]?\d+(?:\.\d+)?)")


def parse_lon0(crs_proj4: str) -> float:
    m = LON0_RE.search(crs_proj4)
    return float(m.group(1)) if m else 0.0


def seam_lon_for_lon0(lon0: float) -> float:
    if abs(lon0) < 1e-9:
        return 180.0
    seam = ((lon0 + 180.0 + 180.0) % 360.0) - 180.0
    return 180.0 if abs(seam + 180.0) < 1e-9 else seam


def _make_rect_poly(x0: float, y0: float, x1: float, y1: float) -> ogr.Geometry:
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
        ring.AddPoint(x, y)
    poly = ogr.Geometry(ogr.wkbPolygon)
    poly.AddGeometry(ring)
    return poly


def _collect_typed_parts(geom: ogr.Geometry | None, want_poly: bool, out_parts: list[ogr.Geometry]) -> None:
    if geom is None or geom.IsEmpty():
        return
    flat = ogr.GT_Flatten(geom.GetGeometryType())
    if want_poly:
        if flat == ogr.wkbPolygon:
            out_parts.append(geom.Clone())
        elif flat in (ogr.wkbMultiPolygon, ogr.wkbGeometryCollection):
            for idx in range(geom.GetGeometryCount()):
                _collect_typed_parts(geom.GetGeometryRef(idx), True, out_parts)
    elif flat == ogr.wkbLineString:
        out_parts.append(geom.Clone())
    elif flat in (ogr.wkbMultiLineString, ogr.wkbGeometryCollection):
        for idx in range(geom.GetGeometryCount()):
            _collect_typed_parts(geom.GetGeometryRef(idx), False, out_parts)


def _snap_180_coords(coords: Any) -> bool:
    """Snap vertices within 0.001 deg of +-180 to exact +-180 for seamless union across 180 deg."""
    if not isinstance(coords, list) or not coords:
        return False
    if isinstance(coords[0], (int, float)):
        lon = float(coords[0])
        if abs(abs(lon) - 180.0) <= 0.001:
            coords[0] = 180.0 if lon > 0 else -180.0
            return True
        return False
    touched = False
    for item in coords:
        if _snap_180_coords(item):
            touched = True
    return touched


def _split_geom_at_seam(
    geom: ogr.Geometry,
    seam_lon: float,
    west_box: ogr.Geometry,
    east_box: ogr.Geometry,
) -> ogr.Geometry:
    """Split only sub-parts whose longitude envelope strictly straddles ``seam_lon``."""
    flat = ogr.GT_Flatten(geom.GetGeometryType())
    is_poly = flat in (ogr.wkbPolygon, ogr.wkbMultiPolygon)
    is_line = flat in (ogr.wkbLineString, ogr.wkbMultiLineString)
    if not (is_poly or is_line):
        return geom

    sub_parts: list[ogr.Geometry] = []
    _collect_typed_parts(geom, is_poly, sub_parts)
    result_parts: list[ogr.Geometry] = []
    changed = False
    for part in sub_parts:
        env = part.GetEnvelope()
        if env[0] < seam_lon < env[1]:
            changed = True
            valid_part = part if part.IsValid() else part.MakeValid()
            _collect_typed_parts(valid_part.Intersection(west_box), is_poly, result_parts)
            _collect_typed_parts(valid_part.Intersection(east_box), is_poly, result_parts)
        else:
            result_parts.append(part)

    if not changed:
        return geom
    multi = ogr.Geometry(ogr.wkbMultiPolygon if is_poly else ogr.wkbMultiLineString)
    for part in result_parts:
        multi.AddGeometry(part)
    return multi


def prepare_seam_split_input(
    input_file: pathlib.Path,
    seam_lon: float,
) -> tuple[pathlib.Path | None, set[int]]:
    """Pre-split WGS84 features crossing ``seam_lon`` and record features touching +-180 deg."""
    if abs(abs(seam_lon) - 180.0) < 1e-6:
        return None, set()

    fc = json.loads(input_file.read_text(encoding="utf-8"))
    west_box = _make_rect_poly(-180.0, -90.0, seam_lon - SEAM_EPS_DEG, 90.0)
    east_box = _make_rect_poly(seam_lon + SEAM_EPS_DEG, -90.0, 180.0, 90.0)

    touched_180: set[int] = set()
    any_modified = False
    for idx, feat in enumerate(fc.get("features") or []):
        geom_d = feat.get("geometry")
        if not isinstance(geom_d, dict) or "coordinates" not in geom_d:
            continue
        if _snap_180_coords(geom_d["coordinates"]):
            touched_180.add(idx)
            any_modified = True
        ogr_g = ogr.CreateGeometryFromJson(json.dumps(geom_d))
        if ogr_g is None:
            continue
        env = ogr_g.GetEnvelope()
        if env[0] < seam_lon < env[1]:
            split_g = _split_geom_at_seam(ogr_g, seam_lon, west_box, east_box)
            if split_g is not ogr_g:
                feat["geometry"] = json.loads(split_g.ExportToJson())
                any_modified = True

    if not any_modified:
        return None, touched_180

    tmp_path = make_temp_geojson(f"{input_file.stem}_seamsplit.")
    tmp_path.write_text(json.dumps(fc, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    return tmp_path, touched_180


def weld_projected_180_seam(output_file: pathlib.Path, touched_180: set[int]) -> None:
    """Dissolve interior +-180 deg polygon boundaries (Russia, Fiji, Antarctica, Chukotskiy Okrug)."""
    if not touched_180:
        return
    fc = json.loads(output_file.read_text(encoding="utf-8"))
    welded_count = 0
    for idx in sorted(touched_180):
        if idx >= len(fc.get("features") or []):
            continue
        feat = fc["features"][idx]
        geom_d = feat.get("geometry")
        if not isinstance(geom_d, dict):
            continue
        ogr_g = ogr.CreateGeometryFromJson(json.dumps(geom_d))
        if ogr_g is None or ogr_g.IsEmpty():
            continue
        flat = ogr.GT_Flatten(ogr_g.GetGeometryType())
        if flat not in (ogr.wkbPolygon, ogr.wkbMultiPolygon):
            continue
        valid_g = ogr_g if ogr_g.IsValid() else ogr_g.MakeValid()
        poly_parts: list[ogr.Geometry] = []
        _collect_typed_parts(valid_g, True, poly_parts)
        if not poly_parts:
            continue
        mp = ogr.Geometry(ogr.wkbMultiPolygon)
        for part in poly_parts:
            mp.AddGeometry(part)
        unioned = mp.UnionCascaded() if mp.GetGeometryCount() > 1 else poly_parts[0]
        if unioned is None or unioned.IsEmpty():
            unioned = mp.Buffer(0.5).Buffer(-0.5)
        if unioned is not None and not unioned.IsEmpty():
            if not unioned.IsValid():
                unioned = unioned.MakeValid()
            feat["geometry"] = json.loads(unioned.ExportToJson())
            welded_count += 1
    if welded_count > 0:
        tmp_dst = output_file.with_suffix(".geojson.tmp")
        tmp_dst.write_text(json.dumps(fc, separators=(",", ":"), sort_keys=True), encoding="utf-8")
        tmp_dst.replace(output_file)
        print(f"Welded {welded_count} feature(s) seamlessly across 180 deg in {output_file.name}", flush=True)


def generate_projected_graticules(output_file: pathlib.Path, crs_proj4: str, lon0: float) -> None:
    """Generate exact 15-degree Gall-Peters graticule lines for the configured central meridian."""
    src_srs = osr.SpatialReference()
    src_srs.ImportFromEPSG(4326)
    src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    dst_srs = osr.SpatialReference()
    dst_srs.ImportFromProj4(crs_proj4)
    ct = osr.CoordinateTransformation(src_srs, dst_srs)

    # Exact 360-deg Gall-Peters half-width (WGS84) and +-89.999 deg half-height.
    a = 6378137.0
    f = 1.0 / 298.257223563
    e2 = 2.0 * f - f * f
    k0 = math.cos(math.pi / 4.0) / math.sqrt(1.0 - e2 * (math.sin(math.pi / 4.0) ** 2))
    half_w = round(a * k0 * math.pi, 3)
    half_h = round(abs(ct.TransformPoint(lon0, 89.999)[1]), 3)

    features: list[dict[str, Any]] = []
    lon_vals = list(range(-180, 181, 15)) if abs(lon0) < 1e-9 else list(range(-165, 181, 15))
    for lon in lon_vals:
        px = round(float(ct.TransformPoint(float(lon), 0.0)[0]), 3)
        features.append({
            "type": "Feature",
            "properties": {"direction": "meridian", "degrees": lon},
            "geometry": {"type": "LineString", "coordinates": [[px, -half_h], [px, half_h]]},
        })

    n_steps = 36
    x_steps = [round(-half_w + (2.0 * half_w * i) / n_steps, 3) for i in range(n_steps + 1)]
    for lat in (-89.999, -75, -60, -45, -30, -15, 0, 15, 30, 45, 60, 75, 89.999):
        py = round(float(ct.TransformPoint(lon0, float(lat))[1]), 3)
        features.append({
            "type": "Feature",
            "properties": {"direction": "parallel", "degrees": round(float(lat), 3)},
            "geometry": {"type": "LineString", "coordinates": [[x, py] for x in x_steps]},
        })

    fc = {"type": "FeatureCollection", "features": features}
    tmp_dst = output_file.with_suffix(".geojson.tmp")
    tmp_dst.write_text(json.dumps(fc, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    tmp_dst.replace(output_file)


def has_pts(coords: Any) -> bool:
    if not isinstance(coords, list) or not coords:
        return False
    if isinstance(coords[0], (int, float)):
        return len(coords) >= 2
    return any(has_pts(item) for item in coords)


def validate_layer(path: pathlib.Path, name: str) -> int:
    with path.open("r", encoding="utf-8") as fh:
        fc = json.load(fh)

    if fc.get("type") != "FeatureCollection" or not fc.get("features"):
        print(f"ERROR: {path} is not a non-empty FeatureCollection", file=sys.stderr)
        return RC_ERROR

    xmin = ymin = 1e18
    xmax = ymax = -1e18
    spanning: list[tuple[str, float]] = []

    def walk(coords: Any, fname: str) -> None:
        nonlocal xmin, ymin, xmax, ymax
        if not coords:
            return
        if isinstance(coords[0], (int, float)):
            x, y = coords[0], coords[1]
            xmin = min(xmin, x)
            ymin = min(ymin, y)
            xmax = max(xmax, x)
            ymax = max(ymax, y)
        elif isinstance(coords[0], list) and coords[0] and isinstance(coords[0][0], (int, float)):
            for i, pt in enumerate(coords):
                if len(pt) < 2:
                    continue
                x, y = pt[0], pt[1]
                xmin = min(xmin, x)
                ymin = min(ymin, y)
                xmax = max(xmax, x)
                ymax = max(ymax, y)
                if i > 0 and len(coords[i - 1]) >= 2 and abs(pt[0] - coords[i - 1][0]) > 2.0e7:
                    spanning.append((fname, abs(pt[0] - coords[i - 1][0])))
        else:
            for sub in coords:
                walk(sub, fname)

    for idx, feat in enumerate(fc["features"]):
        geom = feat.get("geometry")
        if geom and "coordinates" in geom:
            fname = (feat.get("properties") or {}).get("NAME") or str(idx)
            walk(geom["coordinates"], fname)

    if not (-1.425e7 <= xmin < xmax <= 1.425e7 and -9.1e6 <= ymin < ymax <= 9.1e6):
        print(
            f"ERROR: {name} bounds out of Gall-Peters metric range: "
            f"({xmin:.1f}, {ymin:.1f}, {xmax:.1f}, {ymax:.1f})",
            file=sys.stderr,
        )
        return RC_ERROR
    if abs(xmin) < 1e7 or abs(xmax) < 1e7:
        print(
            f"ERROR: {name} bounds do not appear metric: "
            f"({xmin:.1f}, {ymin:.1f}, {xmax:.1f}, {ymax:.1f})",
            file=sys.stderr,
        )
        return RC_ERROR

    ds = ogr.Open(str(path))
    if ds is None:
        print(f"ERROR: OGR could not open {path}", file=sys.stderr)
        return RC_ERROR
    try:
        lyr = ds.GetLayer(0)
        invalid: list[str] = []
        for feat in lyr:
            g = feat.GetGeometryRef()
            if g is not None and not g.IsValid():
                label = feat.GetField("NAME") if feat.GetFieldIndex("NAME") >= 0 else str(feat.GetFID())
                invalid.append(str(label))
    finally:
        ds = None

    print(
        f"VALIDATE {name}: features={len(fc['features'])} "
        f"bounds=({xmin:.1f}, {ymin:.1f}, {xmax:.1f}, {ymax:.1f}) "
        f"invalid={len(invalid)} {invalid} spanning={len(spanning)}",
        flush=True,
    )
    if spanning:
        return RC_SPANNING
    if invalid:
        return RC_INVALID
    return RC_OK


def prune_empty_geometries(src: pathlib.Path, dst: pathlib.Path) -> None:
    with src.open("r", encoding="utf-8") as fh:
        fc = json.load(fh)
    fc["features"] = [
        f
        for f in fc.get("features", [])
        if isinstance(f.get("geometry"), dict) and has_pts(f["geometry"].get("coordinates"))
    ]
    tmp_dst = dst.with_suffix(".geojson.tmp")
    with tmp_dst.open("w", encoding="utf-8") as fh:
        json.dump(fc, fh, separators=(",", ":"), sort_keys=True)
    tmp_dst.replace(dst)


def make_temp_geojson(prefix: str) -> pathlib.Path:
    fd, raw_path = tempfile.mkstemp(prefix=prefix, suffix=".geojson", dir=str(OUT_DIR))
    os.close(fd)
    path = pathlib.Path(raw_path)
    path.unlink(missing_ok=True)
    return path


def reproject_one(
    processing_mod: Any,
    src_path: pathlib.Path,
    dst_path: pathlib.Path,
    target_crs: QgsCoordinateReferenceSystem,
    feedback: QgsProcessingFeedback,
) -> None:
    dst_path.unlink(missing_ok=True)
    processing_mod.run(
        "native:reprojectlayer",
        {
            "INPUT": str(src_path),
            "TARGET_CRS": target_crs,
            "OUTPUT": str(dst_path),
        },
        feedback=feedback,
    )


def fix_geometries(
    processing_mod: Any,
    output_file: pathlib.Path,
    layer_name: str,
    feedback: QgsProcessingFeedback,
) -> None:
    fixed_tmp = make_temp_geojson(f"{layer_name}_fixed.")
    try:
        processing_mod.run(
            "native:fixgeometries",
            {
                "INPUT": str(output_file),
                "OUTPUT": str(fixed_tmp),
            },
            feedback=feedback,
        )
        prune_empty_geometries(fixed_tmp, output_file)
    finally:
        fixed_tmp.unlink(missing_ok=True)


def run_all(crs_proj4: str) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    try:
        plugins_dir = "/usr/share/qgis/python/plugins"
        if plugins_dir not in sys.path:
            sys.path.insert(0, plugins_dir)
        import processing  # type: ignore[import-not-found]
        from processing.core.Processing import Processing  # type: ignore[import-not-found]

        Processing.initialize()

        target_crs = QgsCoordinateReferenceSystem()
        if not target_crs.createFromProj(crs_proj4) or not target_crs.isValid():
            raise RuntimeError(f"Invalid target PROJ4 CRS: {crs_proj4!r}")

        feedback = QgsProcessingFeedback()
        lon0 = parse_lon0(crs_proj4)
        seam_lon = seam_lon_for_lon0(lon0)
        print(f"Target CRS central meridian lon_0={lon0:g} deg -> map seam at {seam_lon:g} deg", flush=True)

        for out_name, src_name in LAYERS:
            input_file = DATA_DIR / f"{src_name}.geojson"
            output_file = OUT_DIR / f"{out_name}_gallpeters.geojson"
            if not input_file.is_file():
                raise FileNotFoundError(f"Missing input layer: {input_file}")

            if out_name == "graticules" and abs(lon0) >= 1e-9:
                print(
                    f"GENERATE {out_name}: exact 15-deg Gall-Peters graticules (lon_0={lon0:g}) -> "
                    f"{output_file.relative_to(ROOT)}",
                    flush=True,
                )
                generate_projected_graticules(output_file, crs_proj4, lon0)
                rc = validate_layer(output_file, out_name)
                if rc != RC_OK:
                    print(f"ERROR: Validation failed for {out_name} (exit {rc})", file=sys.stderr)
                    sys.exit(rc)
                continue

            print(f"REPROJECT {out_name}: {input_file.relative_to(ROOT)} -> {output_file.relative_to(ROOT)}", flush=True)
            split_tmp: pathlib.Path | None = None
            touched_180: set[int] = set()
            if out_name != "places":
                split_tmp, touched_180 = prepare_seam_split_input(input_file, seam_lon)
            try:
                reproject_one(processing, split_tmp or input_file, output_file, target_crs, feedback)
            finally:
                if split_tmp is not None:
                    split_tmp.unlink(missing_ok=True)
            if touched_180:
                weld_projected_180_seam(output_file, touched_180)
            rc = validate_layer(output_file, out_name)

            if rc == RC_SPANNING:
                print(
                    f"Antimeridian wraparound artifact detected in {out_name}; "
                    f"wrapping dateline with ogr2ogr and reprojecting...",
                    flush=True,
                )
                wrapped_tmp = make_temp_geojson(f"{out_name}_wrapped.")
                try:
                    ogr2ogr_bin = shutil.which("ogr2ogr")
                    if not ogr2ogr_bin:
                        raise RuntimeError("ogr2ogr binary not found on PATH")
                    subprocess.run(  # nosec B603 - fixed args to resolved local ogr2ogr, shell=False
                        [ogr2ogr_bin, "-f", "GeoJSON", "-wrapdateline", str(wrapped_tmp), str(input_file)],
                        check=True,
                    )
                    reproject_one(processing, wrapped_tmp, output_file, target_crs, feedback)
                finally:
                    wrapped_tmp.unlink(missing_ok=True)
                rc = validate_layer(output_file, out_name)

            if rc == RC_INVALID:
                print(
                    f"Invalid geometry detected in {out_name}; running native:fixgeometries...",
                    flush=True,
                )
                fix_geometries(processing, output_file, out_name, feedback)
                rc = validate_layer(output_file, out_name)

            if rc != RC_OK:
                print(f"ERROR: Validation failed for {out_name} (exit {rc})", file=sys.stderr)
                sys.exit(rc)
    finally:
        gc.collect()
        app.exitQgis()


def main() -> None:
    crs_proj4 = os.environ.get("CRS", "").strip()
    if not crs_proj4:
        sys.stderr.write("ERROR: CRS environment variable is not set; source scripts/crs.env\n")
        sys.exit(1)
    run_all(crs_proj4)


if __name__ == "__main__":
    main()
