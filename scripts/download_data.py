#!/usr/bin/env python3
"""Download pinned World Bank Official Boundaries (WB_GAD) and generate 15-deg graticules.

Sources (CC BY 4.0, World Bank Development Data Group / Cartography Unit):
- WB_GAD_Medium_Resolution FeatureServer:
    [0] WB_GAD_ADM0_Bdys  -> data/wb_adm0_boundaries.geojson   (international & disputed lines with Style)
    [1] WB_GAD_ADM1_Bdys  -> data/wb_adm1_boundaries.geojson   (internal Admin-1 borders)
    [4] WB_GAD_ADM1       -> data/wb_adm1_subdivisions.geojson (Admin-1 political subdivisions)
    [5] WB_GAD_ADM0       -> data/wb_adm0_countries.geojson    (Admin-0 countries/territories)
    [6] WB_GAD_Disputes   -> data/wb_disputed_areas.geojson    (Antarctica + Non-Determined Legal Status Areas)
- WB_GAD_Capitals_CIties_Labels FeatureServer:
    [4] Capitals + [5] Cities - XL + [6] Cities - LG -> data/wb_places.geojson
- Deterministic mathematical 15-degree WGS84 graticules -> data/wb_graticules_15.geojson
"""
from __future__ import annotations

import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

ARCGIS_ORG = "https://services.arcgis.com/iQ1dY19aHwbSDYIF/ArcGIS/rest/services"
WB_GAD_BASE = f"{ARCGIS_ORG}/WB_GAD_Medium_Resolution/FeatureServer"
WB_CITIES_BASE = f"{ARCGIS_ORG}/WB_GAD_Capitals_CIties_Labels/FeatureServer"

GEOM_PRECISION = 4
PAGE_SIZE = 1000

# Clean known source typos / formatting quirks in WB_GAD_Disputes without altering claims.
DISPUTE_NAME_FIXES = {
    "Arunchal Pradesh": "Arunachal Pradesh",
}


def _validate_https_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Refusing non-HTTPS URL: {url!r}")


def fetch_json_with_retry(url: str, retries: int = 5, timeout: int = 90) -> dict[str, Any]:
    _validate_https_url(url)
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "south-up-gall-peters-pipeline/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310  # nosemgrep: bandit.B310-1 - scheme validated as https
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and "error" in data:
                raise RuntimeError(f"ArcGIS API error for {url}: {data['error']}")
            return data
        except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError, RuntimeError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(2.0 * attempt)
    raise RuntimeError(f"Failed to fetch {url} after {retries} attempts: {last_err}")


def fetch_feature_layer(
    base_url: str,
    layer_id: int,
    order_field: str,
    out_fields: str = "*",
) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []
    offset = 0
    while True:
        params = urllib.parse.urlencode({
            "where": "1=1",
            "outFields": out_fields,
            "outSR": "4326",
            "geometryPrecision": str(GEOM_PRECISION),
            "orderByFields": f"{order_field} ASC",
            "resultOffset": str(offset),
            "resultRecordCount": str(PAGE_SIZE),
            "f": "geojson",
        })
        url = f"{base_url}/{layer_id}/query?{params}"
        fc = fetch_json_with_retry(url)
        batch = fc.get("features") or []
        features.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
        offset += len(batch)
    return features


def write_geojson(path: pathlib.Path, features: list[dict[str, Any]]) -> None:
    fc = {"type": "FeatureCollection", "features": features}
    tmp = path.with_suffix(".geojson.tmp")
    tmp.write_text(json.dumps(fc, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def clean_str(val: Any) -> str:
    if val is None:
        return ""
    return " ".join(str(val).replace("\r", " ").replace("\n", " ").split())


def compute_country_labelrank(area_deg2: float, wb_status: str, iso_a3: str) -> int:
    # Prioritize major sovereign landmasses so world-scale print and web labels stay clear.
    is_member = wb_status.lower() == "member state"
    if area_deg2 >= 80.0 and is_member:
        return 2
    if area_deg2 >= 20.0 and is_member:
        return 3
    if area_deg2 >= 4.0 and is_member:
        return 4
    if area_deg2 >= 0.5 or is_member:
        return 5
    return 6


def compute_subdivision_scalerank(area_deg2: float, iso_a3: str) -> int:
    # Major national first-level subdivisions (US states, Canadian provinces/territories,
    # Russian oblasts/republics/krais, Brazilian/Australian/Chinese/Indian/Mexican states, etc.).
    major_federations = {"USA", "CAN", "RUS", "BRA", "AUS", "CHN", "IND", "MEX", "ARG"}
    if area_deg2 >= 18.0:
        return 2
    if area_deg2 >= 5.0 or (iso_a3 in major_federations and area_deg2 >= 1.2):
        return 3
    if area_deg2 >= 1.5 or (iso_a3 in major_federations and area_deg2 >= 0.25):
        return 4
    if area_deg2 >= 0.4:
        return 5
    return 6


def download_adm0_countries(dest: pathlib.Path) -> None:
    print(f"Downloading World Bank WB_GAD_ADM0 -> {dest.relative_to(ROOT)}")
    feats = fetch_feature_layer(
        WB_GAD_BASE,
        5,
        "OBJECTID",
        "OBJECTID,ISO_A3,ISO_A2,WB_A3,WB_REGION,WB_STATUS,SOVEREIGN,NAM_0,Shape__Area",
    )
    out_feats: list[dict[str, Any]] = []
    for f in feats:
        geom = f.get("geometry")
        if not geom:
            continue
        p = f.get("properties") or {}
        name = clean_str(p.get("NAM_0"))
        iso_a3 = clean_str(p.get("ISO_A3"))
        wb_status = clean_str(p.get("WB_STATUS"))
        area = float(p.get("Shape__Area") or 0.0)
        # Keep overseas France territories distinguishable by ISO_A3 while preserving NAM_0.
        props = {
            "OBJECTID": int(p.get("OBJECTID") or 0),
            "NAME": name,
            "ADMIN": name,
            "NAM_0": name,
            "ISO_A3": iso_a3,
            "ISO_A2": clean_str(p.get("ISO_A2")),
            "WB_A3": clean_str(p.get("WB_A3")),
            "WB_REGION": clean_str(p.get("WB_REGION")),
            "WB_STATUS": wb_status,
            "SOVEREIGN": clean_str(p.get("SOVEREIGN")),
            "AREA_DEG2": round(area, 4),
            "LABELRANK": compute_country_labelrank(area, wb_status, iso_a3),
        }
        out_feats.append({"type": "Feature", "properties": props, "geometry": geom})
    write_geojson(dest, out_feats)


def download_disputed_areas(dest: pathlib.Path) -> None:
    print(f"Downloading World Bank WB_GAD_Disputes (Antarctica + NDLSA) -> {dest.relative_to(ROOT)}")
    feats = fetch_feature_layer(
        WB_GAD_BASE,
        6,
        "OBJECTID",
        "OBJECTID,ISO_A3,WB_STATUS,NAM_0,NAM_0_Alt,ADM_LEVEL,Shape__Area",
    )
    out_feats: list[dict[str, Any]] = []
    for f in feats:
        geom = f.get("geometry")
        if not geom:
            continue
        p = f.get("properties") or {}
        raw_name = clean_str(p.get("NAM_0")) or clean_str(p.get("NAM_0_Alt")) or "Disputed Area"
        name = DISPUTE_NAME_FIXES.get(raw_name, raw_name)
        is_ant = 1 if name.lower() == "antarctica" else 0
        area = float(p.get("Shape__Area") or 0.0)
        props = {
            "OBJECTID": int(p.get("OBJECTID") or 0),
            "NAME": name,
            "ADMIN": name,
            "ISO_A3": clean_str(p.get("ISO_A3")) or ("ATA" if is_ant else ""),
            "IS_ANTARCTICA": is_ant,
            "DISPUTE_STATUS": (
                "Antarctic Treaty Area" if is_ant else "Disputed / Non-Determined Legal Status Area"
            ),
            "AREA_DEG2": round(area, 4),
            "LABELRANK": 2 if is_ant else (3 if area >= 2.0 else 5),
        }
        out_feats.append({"type": "Feature", "properties": props, "geometry": geom})
    write_geojson(dest, out_feats)


def download_adm0_boundaries(dest: pathlib.Path) -> None:
    print(f"Downloading World Bank WB_GAD_ADM0_Bdys -> {dest.relative_to(ROOT)}")
    feats = fetch_feature_layer(WB_GAD_BASE, 0, "OBJECTID", "OBJECTID,Style")
    out_feats: list[dict[str, Any]] = []
    for f in feats:
        geom = f.get("geometry")
        if not geom:
            continue
        p = f.get("properties") or {}
        raw_style = clean_str(p.get("Style"))
        wb_style = raw_style if raw_style in ("Dashed", "Tightly Dashed", "Dotted") else "Solid"
        props = {
            "OBJECTID": int(p.get("OBJECTID") or 0),
            "WB_STYLE": wb_style,
            "IS_DISPUTED": 0 if wb_style == "Solid" else 1,
        }
        out_feats.append({"type": "Feature", "properties": props, "geometry": geom})
    write_geojson(dest, out_feats)


def download_adm1_subdivisions(dest: pathlib.Path) -> None:
    print(f"Downloading World Bank WB_GAD_ADM1 -> {dest.relative_to(ROOT)}")
    feats = fetch_feature_layer(
        WB_GAD_BASE,
        4,
        "OBJECTID",
        "OBJECTID,ISO_A3,NAM_0,NAM_1,WB_STATUS,Shape__Area",
    )
    out_feats: list[dict[str, Any]] = []
    for f in feats:
        geom = f.get("geometry")
        if not geom:
            continue
        p = f.get("properties") or {}
        admin = clean_str(p.get("NAM_0"))
        raw_name = clean_str(p.get("NAM_1"))
        if raw_name.lower() in ("administrative unit not available", "name unknown", "unknown"):
            raw_name = ""
        iso_a3 = clean_str(p.get("ISO_A3"))
        area = float(p.get("Shape__Area") or 0.0)
        props = {
            "OBJECTID": int(p.get("OBJECTID") or 0),
            "name": raw_name,
            "admin": admin,
            "ISO_A3": iso_a3,
            "AREA_DEG2": round(area, 4),
            "scalerank": compute_subdivision_scalerank(area, iso_a3),
        }
        out_feats.append({"type": "Feature", "properties": props, "geometry": geom})
    write_geojson(dest, out_feats)


def download_adm1_boundaries(dest: pathlib.Path) -> None:
    print(f"Downloading World Bank WB_GAD_ADM1_Bdys -> {dest.relative_to(ROOT)}")
    feats = fetch_feature_layer(WB_GAD_BASE, 1, "OBJECTID", "OBJECTID")
    out_feats: list[dict[str, Any]] = []
    for f in feats:
        geom = f.get("geometry")
        if not geom:
            continue
        p = f.get("properties") or {}
        out_feats.append({
            "type": "Feature",
            "properties": {"OBJECTID": int(p.get("OBJECTID") or 0)},
            "geometry": geom,
        })
    write_geojson(dest, out_feats)


def download_places(dest: pathlib.Path) -> None:
    print(f"Downloading World Bank WB_GAD_Capitals_CIties_Labels -> {dest.relative_to(ROOT)}")
    # Fetch Capitals (layer 4), Cities - XL (layer 5), and Cities - LG (layer 6)
    tiers = [
        (4, 0, "Capital"),
        (5, 1, "Cities - XL"),
        (6, 3, "Cities - LG"),
    ]
    seen: set[tuple[str, float, float]] = set()
    out_feats: list[dict[str, Any]] = []
    for lid, scalerank, tier_name in tiers:
        feats = fetch_feature_layer(WB_CITIES_BASE, lid, "FID", "FID,name,rank_max,WB_city_cl")
        for f in feats:
            geom = f.get("geometry")
            if not geom or geom.get("type") != "Point":
                continue
            coords = geom.get("coordinates") or []
            if len(coords) < 2:
                continue
            p = f.get("properties") or {}
            name = clean_str(p.get("name"))
            if not name:
                continue
            key = (name.lower(), round(float(coords[0]), 2), round(float(coords[1]), 2))
            if key in seen:
                continue
            seen.add(key)
            props = {
                "FID": int(p.get("FID") or 0),
                "NAME": name,
                "SCALERANK": scalerank,
                "RANK_MAX": int(p.get("rank_max") or 0),
                "WB_CITY_CL": clean_str(p.get("WB_city_cl")) or tier_name,
                "CITY_TIER": tier_name,
            }
            out_feats.append({"type": "Feature", "properties": props, "geometry": geom})
    write_geojson(dest, out_feats)


def generate_graticules(dest: pathlib.Path) -> None:
    """Generate exact mathematical 15-degree WGS84 graticule lines (densified every 1 deg)."""
    print(f"Generating 15-degree WGS84 graticules -> {dest.relative_to(ROOT)}")
    features: list[dict[str, Any]] = []
    # Meridians: -180 to +180 step 15, latitude -89.999 to +89.999 (Gall-Peters poles finite)
    lats = [-89.999] + list(range(-89, 90, 1)) + [89.999]
    for lon in range(-180, 181, 15):
        coords = [[float(lon), float(lat)] for lat in lats]
        features.append({
            "type": "Feature",
            "properties": {"direction": "meridian", "degrees": lon},
            "geometry": {"type": "LineString", "coordinates": coords},
        })
    # Parallels: -75 to +75 step 15, plus +/-89.999 frame parallels
    lons = list(range(-180, 181, 1))
    for lat in [-89.999, -75, -60, -45, -30, -15, 0, 15, 30, 45, 60, 75, 89.999]:
        coords = [[float(lon), float(lat)] for lon in lons]
        features.append({
            "type": "Feature",
            "properties": {"direction": "parallel", "degrees": round(float(lat), 3)},
            "geometry": {"type": "LineString", "coordinates": coords},
        })
    write_geojson(dest, features)


TARGETS = [
    ("wb_adm0_countries.geojson", download_adm0_countries),
    ("wb_disputed_areas.geojson", download_disputed_areas),
    ("wb_adm0_boundaries.geojson", download_adm0_boundaries),
    ("wb_adm1_subdivisions.geojson", download_adm1_subdivisions),
    ("wb_adm1_boundaries.geojson", download_adm1_boundaries),
    ("wb_places.geojson", download_places),
    ("wb_graticules_15.geojson", generate_graticules),
]


VENDOR_TARGETS = [
    ("vendor/ol.css", "https://cdn.jsdelivr.net/npm/ol@10.6.1/ol.css"),
    ("vendor/ol.js", "https://cdn.jsdelivr.net/npm/ol@10.6.1/dist/ol.js"),
]


def download_binary_with_retry(url: str, dest: pathlib.Path, retries: int = 5, timeout: int = 90) -> None:
    _validate_https_url(url)
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "south-up-gall-peters-pipeline/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310  # nosemgrep: bandit.B310-1 - scheme validated as https
                payload = resp.read()
            if not payload:
                raise RuntimeError(f"Empty response from {url}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(payload)
            tmp.replace(dest)
            return
        except (OSError, urllib.error.URLError, ValueError, RuntimeError) as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(2.0 * attempt)
    raise RuntimeError(f"Failed to download {url} after {retries} attempts: {last_err}")


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    force = os.environ.get("FORCE_DOWNLOAD", "0") == "1"
    for filename, fn in TARGETS:
        dest = DATA_DIR / filename
        if force or not dest.is_file() or dest.stat().st_size == 0:
            fn(dest)
        else:
            raw_head = dest.read_bytes()[:40].decode("utf-8", errors="ignore")
            with dest.open("rb") as fh:
                fh.seek(max(0, dest.stat().st_size - 64))
                raw_tail = fh.read().decode("utf-8", errors="ignore")
            if '"FeatureCollection"' not in raw_head and '"FeatureCollection"' not in raw_tail:
                raise RuntimeError(f"Existing {dest} is not a GeoJSON FeatureCollection")
            print(f"Using cached {dest.relative_to(ROOT)}")

    for rel_path, url in VENDOR_TARGETS:
        dest = DATA_DIR / rel_path
        if force or not dest.is_file() or dest.stat().st_size == 0:
            print(f"Downloading OpenLayers 10.6.1 -> {dest.relative_to(ROOT)}")
            download_binary_with_retry(url, dest)
        else:
            print(f"Using cached {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
