#!/usr/bin/env python3
"""Semantic and structural acceptance checks for the south-up Gall-Peters deliverables."""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import struct
import subprocess  # nosec B404 - invokes trusted local xmllint/pdfinfo without shell
import sys
import xml.etree.ElementTree as ET  # nosec B405 - parses only locally generated SVGs
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "out"

sys.path.insert(0, str(ROOT / "scripts"))
from expected_text import (
    audit_expected_texts,
    build_expected_print_texts,
    extract_pdf_text_stream,
    extract_svg_text_stream,
)
from generate_legend_graphic import (
    LEGEND_H_MM,
    LEGEND_ITALIC_EXPLANATION,
    LEGEND_ITALIC_SWATCH_TEXT,
    LEGEND_W_MM,
)
from label_audit import (
    MIN_NATIONAL_CAPITALS,
    audit_bering_strait_seam,
    audit_marker_and_element_collisions,
    audit_pdf_text_overlaps,
)
from label_rules import (
    MAX_CALLOUT_COUNT,
    audit_country_visual_association,
    audit_svg_text_overlaps,
)
from themes import (
    PRINT_LEGEND_X_MM,
    PRINT_LEGEND_Y_MM,
    PRINT_MAP_W_MM,
    PRINT_MAP_X_MM,
    PRINT_MAP_Y_MM,
    THEMES,
)
from verify_web import check_web

DEGREE_LABEL_RE = re.compile(r"^\d+°[NSEW]?$")
EXPECTED_LON_LABELS = [
    "180°", "165°E", "150°E", "135°E", "120°E", "105°E", "90°E", "75°E", "60°E", "45°E", "30°E", "15°E",
    "0°",
    "15°W", "30°W", "45°W", "60°W", "75°W", "90°W", "105°W", "120°W", "135°W", "150°W", "165°W",
]
EXPECTED_LAT_LABELS = [
    "90°S", "75°S", "60°S", "45°S", "30°S", "15°S",
    "0°",
    "15°N", "30°N", "45°N", "60°N", "75°N", "90°N",
]

# Target print canvas: 36 x 24 in = 914.4 x 609.6 mm = 2592 x 1728 pts
EXPECTED_WIDTH_MM = 914.4
EXPECTED_HEIGHT_MM = 609.6
MM_TOLERANCE = 2.0
EXPECTED_WIDTH_PTS = 2592.0
EXPECTED_HEIGHT_PTS = 1728.0
PTS_TOLERANCE = 6.0

UNIT_TO_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
    "pt": 25.4 / 72.0,
    "pc": 25.4 / 6.0,
    "px": 25.4 / 96.0,
    "": 25.4 / 96.0,
}

DIM_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Z%]*)\s*$")


def parse_svg_length_mm(raw: str | None) -> float | None:
    if not raw:
        return None
    m = DIM_RE.match(raw)
    if not m:
        return None
    value = float(m.group(1))
    unit = m.group(2).lower()
    factor = UNIT_TO_MM.get(unit)
    if factor is None:
        return None
    return value * factor


def _svg_text_mm(
    el: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
    vb_parts: list[float] | None,
    width_mm: float | None,
    height_mm: float | None,
) -> tuple[float, float] | None:
    if vb_parts is None or width_mm is None or height_mm is None or vb_parts[2] <= 0 or vb_parts[3] <= 0:
        return None
    try:
        x = float(el.get("x") or "0")
        y = float(el.get("y") or "0")
    except ValueError:
        return None
    cur: ET.Element | None = el
    while cur is not None:
        tf = cur.get("transform") or ""
        if tf:
            m_mat = re.search(
                r"matrix\(\s*([+-]?\d*\.?\d+)\s*[,\s]\s*([+-]?\d*\.?\d+)\s*[,\s]\s*"
                r"([+-]?\d*\.?\d+)\s*[,\s]\s*([+-]?\d*\.?\d+)\s*[,\s]\s*"
                r"([+-]?\d*\.?\d+)\s*[,\s]\s*([+-]?\d*\.?\d+)\s*\)",
                tf,
            )
            if m_mat:
                a, b, c, d, e, f = (float(v) for v in m_mat.groups())
                x, y = a * x + c * y + e, b * x + d * y + f
            else:
                m_tr = re.search(
                    r"translate\(\s*([+-]?\d*\.?\d+)(?:\s*[,\s]\s*([+-]?\d*\.?\d+))?\s*\)",
                    tf,
                )
                if m_tr:
                    x += float(m_tr.group(1))
                    y += float(m_tr.group(2) or 0.0)
        cur = parent_map.get(cur)
    return (x / vb_parts[2]) * width_mm, (y / vb_parts[3]) * height_mm


def _check_svg_halos(
    tree: ET.ElementTree,
    texts: list[ET.Element],
    ns: dict[str, str],
    filename: str,
    halo_hex: str,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Ensure SVG text halos use native paint-order='stroke fill' (no baked <path> buffers)."""
    target_halo = halo_hex.lower()
    baked_halos = sum(
        1
        for g in tree.findall(".//svg:g", ns)
        if (g.get("stroke") or "").lower() == target_halo
        and (g.get("fill") or "").lower() == target_halo
        and len(list(g)) >= 1
        and all(c.tag.endswith("}path") for c in g)
    )
    texts_with_native_halo = sum(
        1
        for t in texts
        if t.get("paint-order") == "stroke fill" and (t.get("stroke") or "").lower() == target_halo
    )
    stats["text_halos"] = {
        "halo_color": halo_hex,
        "native_paint_order_count": texts_with_native_halo,
        "baked_path_halos": baked_halos,
    }
    if baked_halos > 0:
        errors.append(f"{filename} still contains {baked_halos} misaligned baked <path> text halo(s)")
    if texts_with_native_halo != len(texts):
        errors.append(
            f"{filename} native text halo mismatch: {texts_with_native_halo}/{len(texts)} <text> elements have paint-order='stroke fill'"
        )


def _check_svg_border_degrees(
    border_degree_entries: list[tuple[str, float, float]],
    filename: str,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Verify all four map borders carry every displayed 15-degree graticule label in south-up order."""
    top_deg = sorted([(x, txt) for txt, x, y in border_degree_entries if y < PRINT_MAP_Y_MM - 1.5], key=lambda p: p[0])
    bot_deg = sorted([(x, txt) for txt, x, y in border_degree_entries if y > 591.0], key=lambda p: p[0])
    left_deg = sorted(
        [(y, txt) for txt, x, y in border_degree_entries if x < PRINT_MAP_X_MM - 1.5 and PRINT_MAP_Y_MM - 1.5 <= y <= 591.0],
        key=lambda p: p[0],
    )
    right_deg = sorted(
        [
            (y, txt)
            for txt, x, y in border_degree_entries
            if x > PRINT_MAP_X_MM + PRINT_MAP_W_MM + 0.5 and PRINT_MAP_Y_MM - 1.5 <= y <= 591.0
        ],
        key=lambda p: p[0],
    )
    stats["border_degrees"] = {
        "total": len(border_degree_entries),
        "top_count": len(top_deg),
        "bottom_count": len(bot_deg),
        "left_count": len(left_deg),
        "right_count": len(right_deg),
        "top_ends": [top_deg[0][1], top_deg[len(top_deg) // 2][1], top_deg[-1][1]] if top_deg else [],
        "left_ends": [left_deg[0][1], left_deg[len(left_deg) // 2][1], left_deg[-1][1]] if left_deg else [],
    }
    if [txt for _, txt in top_deg] != EXPECTED_LON_LABELS:
        errors.append(f"{filename} top border degree labels mismatch: {[txt for _, txt in top_deg]}")
    if [txt for _, txt in bot_deg] != EXPECTED_LON_LABELS:
        errors.append(f"{filename} bottom border degree labels mismatch: {[txt for _, txt in bot_deg]}")
    if [txt for _, txt in left_deg] != EXPECTED_LAT_LABELS:
        errors.append(f"{filename} left border degree labels mismatch: {[txt for _, txt in left_deg]}")
    if [txt for _, txt in right_deg] != EXPECTED_LAT_LABELS:
        errors.append(f"{filename} right border degree labels mismatch: {[txt for _, txt in right_deg]}")


def _check_legend_swatch_asset(
    legend_asset_name: str,
    ns: dict[str, str],
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Validate the pure-vector legend swatch SVG asset contains square capital & circle city swatches."""
    legend_asset = ROOT / "assets" / legend_asset_name
    if not legend_asset.is_file():
        errors.append(f"missing assets/{legend_asset_name} graphical legend swatch asset")
        return
    ltree = ET.parse(legend_asset)  # nosec B314  # nosemgrep: bandit.B314 - parses only locally generated legend SVG
    swatch_shapes = (
        len(ltree.findall(".//svg:line", ns))
        + len(ltree.findall(".//svg:rect", ns))
        + len(ltree.findall(".//svg:circle", ns))
        + len(ltree.findall(".//svg:path", ns))
    )
    stats["legend_swatch_elements"] = swatch_shapes
    if swatch_shapes < 10:
        errors.append(f"assets/{legend_asset_name} has too few graphical elements: {swatch_shapes}")
    cap_squares = [
        el for el in ltree.findall(".//svg:rect", ns) if el.get("data-swatch") == "national-capital"
    ]
    city_circles = [
        el for el in ltree.findall(".//svg:circle", ns) if el.get("data-swatch") == "major-city"
    ]
    stats["legend_capital_square_swatch"] = len(cap_squares)
    stats["legend_city_circle_swatch"] = len(city_circles)
    if len(cap_squares) != 1:
        errors.append(f"assets/{legend_asset_name} missing national-capital square <rect> swatch")
    if len(city_circles) != 1:
        errors.append(f"assets/{legend_asset_name} missing major-city circle <circle> swatch")


def _check_svg_font_hierarchy(
    country_font_sizes: list[float],
    ndlsa_font_sizes: list[float],
    city_font_sizes: list[float],
    subdivision_font_sizes: list[float],
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Ensure country labels are strictly larger than city, subdivision, and NDLSA labels."""
    stats["font_sizes"] = {
        "country_min": min(country_font_sizes) if country_font_sizes else None,
        "country_max": max(country_font_sizes) if country_font_sizes else None,
        "country_count": len(country_font_sizes),
        "ndlsa_min": min(ndlsa_font_sizes) if ndlsa_font_sizes else None,
        "ndlsa_max": max(ndlsa_font_sizes) if ndlsa_font_sizes else None,
        "ndlsa_count": len(ndlsa_font_sizes),
        "city_min": min(city_font_sizes) if city_font_sizes else None,
        "city_max": max(city_font_sizes) if city_font_sizes else None,
        "city_count": len(city_font_sizes),
        "subdivision_min": min(subdivision_font_sizes) if subdivision_font_sizes else None,
        "subdivision_max": max(subdivision_font_sizes) if subdivision_font_sizes else None,
        "subdivision_count": len(subdivision_font_sizes),
    }
    if not country_font_sizes or not city_font_sizes:
        errors.append(
            f"SVG missing country or city text labels: countries={len(country_font_sizes)}, cities={len(city_font_sizes)}"
        )
    elif min(country_font_sizes) <= max(city_font_sizes):
        errors.append(
            f"SVG country font size min ({min(country_font_sizes)}) is not larger than "
            f"city font size max ({max(city_font_sizes)})"
        )
    if not subdivision_font_sizes:
        errors.append("SVG contains no political subdivision labels")
    elif country_font_sizes and min(country_font_sizes) <= max(subdivision_font_sizes):
        errors.append(
            f"SVG country font size min ({min(country_font_sizes)}) is not larger than "
            f"subdivision font size max ({max(subdivision_font_sizes)})"
        )
    if ndlsa_font_sizes and country_font_sizes and min(country_font_sizes) <= max(ndlsa_font_sizes):
        errors.append(
            f"SVG country font size min ({min(country_font_sizes)}) is not larger than "
            f"NDLSA font size max ({max(ndlsa_font_sizes)})"
        )


def _check_svg_labels_and_legend(
    root: ET.Element,
    texts: list[ET.Element],
    ns: dict[str, str],
    filename: str,
    legend_asset_name: str,
    theme_mode: str,
    vb_parts: list[float] | None,
    width_mm: float | None,
    height_mm: float | None,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Audit font hierarchy, harmonized label colors, compass cardinals, legend, and perimeter degrees."""
    theme = THEMES[theme_mode]
    red_hex = str(theme["disputed_line"]).lower()
    ndlsa_hex = str(theme["ndlsa_text"]).lower()
    label_palette = {str(c).lower() for c in theme["label_palette"]}  # type: ignore[union-attr]

    legend_expected = {
        "MAP LEGEND",
        "International boundary",
        "Disputed / Line of Control",
        "Undetermined / maritime border",
        "Non-determined legal status area",
        "Subnational division (Admin-1)",
        "National capital",
        "Major city",
        LEGEND_ITALIC_SWATCH_TEXT,
        LEGEND_ITALIC_EXPLANATION,
    }
    legend_found: set[str] = set()
    city_font_sizes: list[float] = []
    subdivision_font_sizes: list[float] = []
    ndlsa_font_sizes: list[float] = []
    country_font_sizes: list[float] = []
    harmonized_country_colors: set[str] = set()
    red_text_violations: list[str] = []
    compass_cardinals: set[str] = set()
    border_degree_entries: list[tuple[str, float, float]] = []
    title_x_mm: float | None = None
    parent_map = {child: parent for parent in root.iter() for child in parent}

    for t in texts:
        fs_raw = t.get("font-size")
        fw_raw = (t.get("font-weight") or "").strip()
        fstyle_raw = (t.get("font-style") or "").strip().lower()
        fill_raw = (t.get("fill") or "").strip().lower()
        txt = "".join(t.itertext()).strip()
        if fill_raw == red_hex:
            red_text_violations.append(txt)
        if txt.startswith("SOUTH IS UP"):
            pos = _svg_text_mm(t, parent_map, vb_parts, width_mm, height_mm)
            if pos is not None:
                title_x_mm = pos[0]
            continue
        if not fs_raw or txt.startswith(("SOURCE:", "Data: World Bank")):
            continue
        if txt in legend_expected:
            legend_found.add(txt)
            continue
        if txt in ("N", "S", "E", "W") and fw_raw in ("700", "bold"):
            compass_cardinals.add(txt)
            continue
        if DEGREE_LABEL_RE.match(txt) and fw_raw not in ("700", "bold"):
            pos = _svg_text_mm(t, parent_map, vb_parts, width_mm, height_mm)
            if pos is not None:
                border_degree_entries.append((txt, pos[0], pos[1]))
            continue
        m_fs = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)", fs_raw)
        if not m_fs:
            continue
        fs_val = float(m_fs.group(1))
        if fw_raw in ("700", "bold"):
            country_font_sizes.append(fs_val)
            if fill_raw in label_palette:
                harmonized_country_colors.add(fill_raw)
        elif fstyle_raw == "italic":
            if fill_raw == ndlsa_hex:
                ndlsa_font_sizes.append(fs_val)
            else:
                subdivision_font_sizes.append(fs_val)
        else:
            city_font_sizes.append(fs_val)

    _check_svg_border_degrees(border_degree_entries, filename, stats, errors)

    stats["harmonized_country_label_colors"] = sorted(harmonized_country_colors)
    if len(harmonized_country_colors) < 4:
        errors.append(
            f"{filename} uses only {len(harmonized_country_colors)} harmonized country label color(s); expected >= 4"
        )
    if red_text_violations:
        errors.append(
            f"{filename} reuses exclusive disputed red ({red_hex}) on {len(red_text_violations)} <text> element(s): "
            f"{red_text_violations[:5]}"
        )

    stats["title_x_mm"] = round(title_x_mm, 2) if title_x_mm is not None else None
    if title_x_mm is None or not (260.0 <= title_x_mm <= 460.0):
        errors.append(f"{filename} title is not horizontally centered (left origin x={title_x_mm} mm)")

    stats["compass_cardinals"] = sorted(compass_cardinals)
    if compass_cardinals != {"N", "S", "E", "W"}:
        errors.append(f"SVG compass rose missing cardinal label(s): found {sorted(compass_cardinals)}")

    stats["legend_labels"] = sorted(legend_found)
    missing_legend = sorted(legend_expected - legend_found)
    if missing_legend:
        errors.append(f"SVG graphical legend missing label(s): {missing_legend}")

    _check_legend_swatch_asset(legend_asset_name, ns, stats, errors)
    _check_svg_font_hierarchy(
        country_font_sizes, ndlsa_font_sizes, city_font_sizes, subdivision_font_sizes, stats, errors
    )


def _check_svg_legend_clearance(stats: dict[str, Any], errors: list[str]) -> None:
    """Verify the print legend box does not obstruct any country, island, disputed area, or major city."""
    try:
        from osgeo import ogr

        ogr.DontUseExceptions()
        gds = ogr.Open(str(OUT / "graticules_gallpeters.geojson"))
        if gds is None:
            return
        xmin, xmax, ymin, ymax = gds.GetLayer(0).GetExtent()
        map_w = PRINT_MAP_W_MM
        map_h = map_w * (ymax - ymin) / (xmax - xmin)
        scale = (xmax - xmin) / map_w
        cx_m, cy_m = (xmin + xmax) / 2.0, (ymin + ymax) / 2.0
        cx_page = PRINT_MAP_X_MM + map_w / 2.0
        cy_page = PRINT_MAP_Y_MM + map_h / 2.0
        pad = 2.0
        lx0 = PRINT_LEGEND_X_MM - pad
        ly0 = PRINT_LEGEND_Y_MM - pad
        lx1 = PRINT_LEGEND_X_MM + LEGEND_W_MM + pad
        ly1 = PRINT_LEGEND_Y_MM + LEGEND_H_MM + pad
        xs = [cx_m - (x - cx_page) * scale for x in (lx0, lx1)]
        ys = [cy_m + (y - cy_page) * scale for y in (ly0, ly1)]
        mx0, mx1, my0, my1 = min(xs), max(xs), min(ys), max(ys)
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for px, py in [(mx0, my0), (mx1, my0), (mx1, my1), (mx0, my1), (mx0, my0)]:
            ring.AddPoint(px, py)
        lpoly = ogr.Geometry(ogr.wkbPolygon)
        lpoly.AddGeometry(ring)

        obstructed: list[str] = []
        for lname in ("countries", "disputed", "places"):
            ds = ogr.Open(str(OUT / f"{lname}_gallpeters.geojson"))
            if ds is None:
                continue
            for feat in ds.GetLayer(0):
                if lname == "places":
                    raw_sr = feat.GetField("SCALERANK")
                    if raw_sr is None or int(raw_sr) > 1:
                        continue
                g = feat.GetGeometryRef()
                if g is not None and g.Intersects(lpoly):
                    obstructed.append(f"{lname}:{feat.GetField('NAME')}")
        stats["legend_obstructed_features"] = obstructed
        if obstructed:
            errors.append(f"Print legend obstructs map feature(s): {obstructed[:5]}")
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        errors.append(f"Failed print legend clearance check: {exc}")


def _check_svg_country_fills(
    tree: ET.ElementTree,
    ns: dict[str, str],
    filename: str,
    theme_mode: str,
    stats: dict[str, Any],
    errors: list[str],
) -> None:
    """Record path counts per country palette hex so postbuild detects stale print colors."""
    palette = [str(c).lower() for c in THEMES[theme_mode]["palette"]]  # type: ignore[union-attr]
    counts = {hex_col: 0 for hex_col in palette}
    for g in tree.findall(".//svg:g", ns):
        fill = (g.get("fill") or "").strip().lower()
        if fill in counts:
            counts[fill] += len(g.findall("svg:path", ns))
    stats["country_fill_path_counts"] = dict(sorted(counts.items()))
    missing = [hex_col for hex_col, cnt in counts.items() if cnt == 0]
    if missing:
        errors.append(f"{filename} missing rendered country polygons for palette color(s): {missing}")


def _check_svg_dimensions(
    width_attr: str | None,
    height_attr: str | None,
    viewbox_attr: str | None,
    width_mm: float | None,
    height_mm: float | None,
    vb_parts: list[float] | None,
    errors: list[str],
) -> None:
    if width_mm is None or height_mm is None:
        errors.append(f"SVG width/height could not be parsed: width={width_attr!r}, height={height_attr!r}")
    else:
        if width_mm <= height_mm:
            errors.append(f"SVG is not landscape: {width_mm:.2f}mm x {height_mm:.2f}mm")
        if abs(width_mm - EXPECTED_WIDTH_MM) > MM_TOLERANCE or abs(height_mm - EXPECTED_HEIGHT_MM) > MM_TOLERANCE:
            errors.append(
                f"SVG size {width_mm:.2f}x{height_mm:.2f}mm outside expected "
                f"{EXPECTED_WIDTH_MM}x{EXPECTED_HEIGHT_MM}mm (+/-{MM_TOLERANCE}mm)"
            )

    if vb_parts is not None:
        vb_w, vb_h = vb_parts[2], vb_parts[3]
        if vb_w <= 0 or vb_h <= 0 or vb_w <= vb_h:
            errors.append(f"SVG viewBox is not valid landscape: {viewbox_attr!r}")
    elif viewbox_attr:
        errors.append(f"SVG viewBox could not be parsed: {viewbox_attr!r}")


def check_svg(
    errors: list[str],
    filename: str = "south-up-gall-peters.svg",
    halo_hex: str = "#ffffff",
    legend_asset_name: str = "legend-swatches.svg",
    theme_mode: str = "light",
) -> dict[str, Any]:
    svg_path = OUT / filename
    stats: dict[str, Any] = {"path": str(svg_path.relative_to(ROOT))}
    if not svg_path.exists() or svg_path.stat().st_size == 0:
        errors.append(f"missing or empty out/{filename}")
        return stats

    stats["bytes"] = svg_path.stat().st_size

    xmllint_bin = shutil.which("xmllint")
    if xmllint_bin:
        proc = subprocess.run(  # nosec B603 - fixed args to local xmllint, shell=False
            [xmllint_bin, "--noout", str(svg_path)],
            check=False,
            capture_output=True,
            text=True,
        )
        stats["xmllint_ok"] = proc.returncode == 0
        if proc.returncode != 0:
            errors.append(f"xmllint failed on SVG: {proc.stderr.strip() or proc.stdout.strip()}")
    else:
        errors.append("xmllint is not installed")
        stats["xmllint_ok"] = False

    try:
        tree = ET.parse(svg_path)  # nosec B314  # nosemgrep: bandit.B314 - parses only locally generated QGIS SVG
    except ET.ParseError as exc:
        errors.append(f"SVG XML parse failed: {exc}")
        return stats

    root = tree.getroot()
    ns = {"svg": "http://www.w3.org/2000/svg"}
    images = tree.findall(".//svg:image", ns)
    paths = tree.findall(".//svg:path", ns)
    texts = tree.findall(".//svg:text", ns)

    width_attr = root.get("width")
    height_attr = root.get("height")
    viewbox_attr = root.get("viewBox")
    width_mm = parse_svg_length_mm(width_attr)
    height_mm = parse_svg_length_mm(height_attr)

    vb_parts: list[float] | None = None
    if viewbox_attr:
        raw_parts = re.split(r"[\s,]+", viewbox_attr.strip())
        if len(raw_parts) == 4:
            try:
                vb_parts = [float(p) for p in raw_parts]
            except ValueError:
                vb_parts = None

    stats.update({
        "images": len(images),
        "paths": len(paths),
        "texts": len(texts),
        "width": width_attr,
        "height": height_attr,
        "width_mm": round(width_mm, 2) if width_mm is not None else None,
        "height_mm": round(height_mm, 2) if height_mm is not None else None,
        "width_in": round(width_mm / 25.4, 2) if width_mm is not None else None,
        "height_in": round(height_mm / 25.4, 2) if height_mm is not None else None,
        "viewBox": viewbox_attr,
    })

    if images:
        errors.append(f"SVG contains {len(images)} raster <image> element(s)")
    if len(paths) < 100:
        errors.append(f"SVG has only {len(paths)} <path> elements (expected >= 100)")
    if len(texts) <= 0:
        errors.append("SVG contains no <text> elements")

    _check_svg_halos(tree, texts, ns, filename, halo_hex, stats, errors)
    _check_svg_country_fills(tree, ns, filename, theme_mode, stats, errors)
    _check_svg_labels_and_legend(
        root, texts, ns, filename, legend_asset_name, theme_mode, vb_parts, width_mm, height_mm, stats, errors
    )
    _check_svg_legend_clearance(stats, errors)
    _check_svg_dimensions(width_attr, height_attr, viewbox_attr, width_mm, height_mm, vb_parts, errors)

    return stats


def check_pdf(errors: list[str], filename: str = "south-up-gall-peters.pdf") -> dict[str, Any]:
    pdf_path = OUT / filename
    stats: dict[str, Any] = {"path": str(pdf_path.relative_to(ROOT))}
    if not pdf_path.exists() or pdf_path.stat().st_size == 0:
        errors.append(f"missing or empty out/{filename}")
        return stats

    stats["bytes"] = pdf_path.stat().st_size

    pdfinfo_bin = shutil.which("pdfinfo")
    if not pdfinfo_bin:
        errors.append("pdfinfo is not installed")
        return stats

    proc = subprocess.run(  # nosec B603 - fixed args to local pdfinfo, shell=False
        [pdfinfo_bin, str(pdf_path)],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        errors.append(f"pdfinfo failed: {proc.stderr.strip() or proc.stdout.strip()}")
        return stats

    pages: int | None = None
    w_pts: float | None = None
    h_pts: float | None = None
    for line in proc.stdout.splitlines():
        if line.startswith("Pages:"):
            try:
                pages = int(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("Page size:"):
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*x\s*([0-9]+(?:\.[0-9]+)?)\s*pts", line)
            if m:
                w_pts = float(m.group(1))
                h_pts = float(m.group(2))

    stats.update({
        "pages": pages,
        "width_pts": w_pts,
        "height_pts": h_pts,
        "width_in": round(w_pts / 72.0, 2) if w_pts is not None else None,
        "height_in": round(h_pts / 72.0, 2) if h_pts is not None else None,
    })

    if pages != 1:
        errors.append(f"PDF Pages expected 1, got {pages!r}")
    if w_pts is None or h_pts is None:
        errors.append("Could not parse PDF Page size from pdfinfo")
    else:
        if w_pts <= h_pts:
            errors.append(f"PDF is not landscape: {w_pts} x {h_pts} pts")
        if abs(w_pts - EXPECTED_WIDTH_PTS) > PTS_TOLERANCE or abs(h_pts - EXPECTED_HEIGHT_PTS) > PTS_TOLERANCE:
            errors.append(
                f"PDF page size {w_pts}x{h_pts} pts outside expected "
                f"{EXPECTED_WIDTH_PTS}x{EXPECTED_HEIGHT_PTS} pts (+/-{PTS_TOLERANCE} pts)"
            )

    return stats


def check_png(errors: list[str], filename: str = "preview.png") -> dict[str, Any]:
    png_path = OUT / filename
    stats: dict[str, Any] = {"path": str(png_path.relative_to(ROOT))}
    if not png_path.exists() or png_path.stat().st_size == 0:
        errors.append(f"missing or empty out/{filename}")
        return stats

    data = png_path.read_bytes()
    stats["bytes"] = len(data)
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 24:
        errors.append("out/preview.png does not have a valid PNG header")
        return stats

    width, height = struct.unpack(">II", data[16:24])
    stats["width_px"] = width
    stats["height_px"] = height
    if width <= 0 or height <= 0 or width <= height:
        errors.append(f"out/preview.png dimensions are not valid landscape: {width}x{height}")
    return stats


def check_expected_text_coverage(errors: list[str]) -> dict[str, Any]:
    """Verify every expected country, territory, title, legend, compass, and degree label exists in SVG & PDF."""
    expected = build_expected_print_texts(OUT)
    targets = (
        ("svg_light", OUT / "south-up-gall-peters.svg", extract_svg_text_stream),
        ("svg_dark", OUT / "south-up-gall-peters-dark.svg", extract_svg_text_stream),
        ("pdf_light", OUT / "south-up-gall-peters.pdf", extract_pdf_text_stream),
        ("pdf_dark", OUT / "south-up-gall-peters-dark.pdf", extract_pdf_text_stream),
    )
    results: dict[str, Any] = {
        "expected_counts": {k: len(v) for k, v in expected.items()},
        "expected_total": sum(len(v) for v in expected.values()),
        "maps": {},
    }
    for key, path, extractor in targets:
        if not path.is_file() or path.stat().st_size == 0:
            errors.append(f"expected-text check skipped; missing {path.relative_to(ROOT)}")
            continue
        try:
            stream = extractor(path)
            audit = audit_expected_texts(stream, expected)
            results["maps"][key] = audit
            if audit["missing_total"] > 0:
                errors.append(
                    f"{path.name} missing {audit['missing_total']} expected text item(s): "
                    f"{audit['missing_by_category']}"
                )
        except (OSError, RuntimeError, ValueError, ET.ParseError) as exc:
            errors.append(f"expected-text audit failed for {path.name}: {exc}")
    return results


def _collect_element_collision_errors(
    key: str,
    svg_file: str,
    pdf_file: str,
    ec: dict[str, Any],
    errors: list[str],
) -> None:
    """Append human-readable errors for any marker, label-on-marker, or leader-on-element collisions."""
    if ec["orphan_marker_or_label_mismatch"]:
        errors.append(f"{key} print map has orphan unlabeled markers or mismatched city labels")
    if ec["capital_count"] < MIN_NATIONAL_CAPITALS:
        errors.append(
            f"{key} print map placed only {ec['capital_count']} national capitals (expected >= {MIN_NATIONAL_CAPITALS})"
        )
    checks = (
        ("marker_marker_overlaps", "sample_marker_marker_overlaps", f"{key} print map has", "overlapping city/capital marker pair(s)"),
        ("svg_text_marker_overlaps", "sample_svg_text_marker_overlaps", f"{svg_file} has", "label(s) covering a city/capital marker"),
        ("pdf_word_marker_overlaps", "sample_pdf_word_marker_overlaps", f"{pdf_file} has", "PDF word(s) covering a city/capital marker"),
        ("leader_marker_hits", "sample_leader_marker_hits", f"{key} print map has", "leader(s) hitting city/capital markers"),
        ("leader_city_hits", "sample_leader_city_hits", f"{key} print map has", "leader(s) hitting city labels"),
        ("leader_subdiv_hits", "sample_leader_subdiv_hits", f"{key} print map has", "leader(s) hitting subdivision labels"),
        ("leader_ui_hits", "sample_leader_ui_hits", f"{key} print map has", "leader(s) hitting UI cards"),
    )
    for count_key, sample_key, prefix, desc in checks:
        if ec[count_key] > 0:
            errors.append(f"{prefix} {ec[count_key]} {desc}: {ec[sample_key][:5]}")


def check_legibility_rules(errors: list[str]) -> dict[str, Any]:
    """Enforce zero text-on-text overlap in light/dark SVGs and unambiguous country-to-shape association."""
    import gc
    import os
    import tempfile

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    tmp_runtime: str | None = None
    if not os.environ.get("XDG_RUNTIME_DIR"):
        tmp_runtime = tempfile.mkdtemp(prefix=f"qgis-verify-{os.getuid()}-")
        os.environ["XDG_RUNTIME_DIR"] = tmp_runtime
    else:
        os.makedirs(os.environ["XDG_RUNTIME_DIR"], mode=0o700, exist_ok=True)

    from qgis.core import QgsApplication

    QgsApplication.setPrefixPath("/usr", True)
    app = QgsApplication([], False)
    app.initQgis()
    results: dict[str, Any] = {
        "svg_overlaps": {},
        "pdf_overlaps": {},
        "element_collisions": {},
        "visual_association": {},
    }
    try:
        for key, svg_file, pdf_file in (
            ("light", "south-up-gall-peters.svg", "south-up-gall-peters.pdf"),
            ("dark", "south-up-gall-peters-dark.svg", "south-up-gall-peters-dark.pdf"),
        ):
            svg_path = OUT / svg_file
            pdf_path = OUT / pdf_file
            if svg_path.is_file():
                ov = audit_svg_text_overlaps(svg_path)
                results["svg_overlaps"][f"svg_{key}"] = ov
                if ov["overlap_count"] > 0:
                    errors.append(
                        f"{svg_file} has {ov['overlap_count']} text-on-text overlap(s): {ov['sample_overlaps'][:5]}"
                    )
            if pdf_path.is_file():
                pov = audit_pdf_text_overlaps(pdf_path)
                results["pdf_overlaps"][f"pdf_{key}"] = pov
                if pov["overlap_count"] > 0:
                    errors.append(
                        f"{pdf_file} has {pov['overlap_count']} PDF word-on-word overlap(s): {pov['sample_overlaps'][:5]}"
                    )
            if svg_path.is_file() and pdf_path.is_file():
                ec = audit_marker_and_element_collisions(OUT, svg_path, pdf_path)
                results["element_collisions"][key] = ec
                _collect_element_collision_errors(key, svg_file, pdf_file, ec, errors)

        assoc = audit_country_visual_association(OUT)
        results["visual_association"] = assoc
        seam = audit_bering_strait_seam(OUT)
        results["bering_strait_seam"] = seam
        if not seam["ok"]:
            errors.extend(seam["errors"])
        if assoc["violation_count"] > 0:
            errors.append(
                f"Country visual association failed ({assoc['violation_count']}): {assoc['violations'][:5]}"
            )
        if assoc["callout_count"] > MAX_CALLOUT_COUNT:
            errors.append(
                f"Callout leader count ({assoc['callout_count']}) exceeds Wikipedia anti-spider-web cap ({MAX_CALLOUT_COUNT})"
            )
        if assoc["leader_crossings"] > 0:
            errors.append(
                f"Callout leader lines cross ({assoc['leader_crossings']}): {assoc['sample_crossings'][:5]}"
            )
        if assoc["leader_text_hits"] > 0:
            errors.append(
                f"Callout leader lines slash through label text ({assoc['leader_text_hits']}): "
                f"{assoc['sample_leader_text_hits'][:5]}"
            )
    finally:
        gc.collect()
        app.exitQgis()
        if tmp_runtime:
            shutil.rmtree(tmp_runtime, ignore_errors=True)
    return results


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []

    svg_stats = check_svg(errors, "south-up-gall-peters.svg", "#ffffff", "legend-swatches.svg", "light")
    pdf_stats = check_pdf(errors, "south-up-gall-peters.pdf")
    png_stats = check_png(errors, "preview.png")
    svg_dark_stats = check_svg(errors, "south-up-gall-peters-dark.svg", "#0b1220", "legend-swatches-dark.svg", "dark")
    pdf_dark_stats = check_pdf(errors, "south-up-gall-peters-dark.pdf")
    png_dark_stats = check_png(errors, "preview-dark.png")
    web_stats = check_web(ROOT, OUT, errors)
    expected_text_stats = check_expected_text_coverage(errors)
    legibility_stats = check_legibility_rules(errors)

    # Verify semantic color exclusivity: red (disputed_line) is used ONLY for Disputed / Line of Control borders.
    theme_color_audit: dict[str, Any] = {}
    for mode, t in THEMES.items():
        semantic = {
            "adm0_solid": str(t["adm0_solid"]).lower(),
            "disputed_line": str(t["disputed_line"]).lower(),
            "undetermined_line": str(t["undetermined_line"]).lower(),
            "ndlsa_accent": str(t["ndlsa_accent"]).lower(),
            "adm1_line": str(t["adm1_line"]).lower(),
            "compass_south_dark": str(t["compass_south_dark"]).lower(),
        }
        theme_color_audit[mode] = semantic
        red_val = semantic["disputed_line"]
        colliding = [k for k, v in semantic.items() if k != "disputed_line" and v == red_val]
        if colliding:
            errors.append(
                f"Theme '{mode}' reuses red disputed_line color {red_val} for other meaning(s): {colliding}"
            )
        if len(set(semantic.values())) != len(semantic):
            errors.append(f"Theme '{mode}' has duplicate semantic colors across distinct legend categories: {semantic}")
        label_colors = [str(c).lower() for c in t["label_palette"]]  # type: ignore[union-attr]
        extra_non_red = {
            "antarctica_text": str(t["antarctica_text"]).lower(),
            "ndlsa_text": str(t["ndlsa_text"]).lower(),
            "callout_line": str(t["callout_line"]).lower(),
        }
        if red_val in label_colors or red_val in extra_non_red.values():
            errors.append(
                f"Theme '{mode}' reuses exclusive disputed red {red_val} in label_palette/text/callout colors"
            )

    report = {
        "ok": len(errors) == 0,
        "errors": errors,
        "theme_colors": theme_color_audit,
        "expected_text_coverage": expected_text_stats,
        "legibility_rules": legibility_stats,
        "svg": svg_stats,
        "pdf": pdf_stats,
        "png": png_stats,
        "svg_dark": svg_dark_stats,
        "pdf_dark": pdf_dark_stats,
        "png_dark": png_dark_stats,
        "web": web_stats,
    }
    report_path = OUT / "verification.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    sys.exit(0 if not errors else 1)


if __name__ == "__main__":
    main()
