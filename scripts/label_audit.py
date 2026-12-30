"""Rigorous CI collision audits across rendered print SVG, PDF, markers, labels, and leaders.

Verifies:
  1. Zero PDF word-on-word overlaps via ``pdftotext -bbox``.
  2. Zero city/capital marker-on-marker overlaps (e.g., dense metros like Delhi/Cairo/Tokyo).
  3. Zero label-on-marker overlaps in BOTH SVG (<text> blocks) and PDF (rendered word boxes).
  4. 1:1 correspondence between placed markers and placed city labels (no orphan unlabeled dots).
  5. Healthy National Capital coverage (>= MIN_NATIONAL_CAPITALS) with square markers.
  6. Zero callout leader intersections with markers, city labels, subdivision labels, or UI cards.
"""
from __future__ import annotations

import json
import math
import pathlib
import shutil
import subprocess  # nosec B404 - invokes trusted local pdftotext without shell
import sys
import xml.etree.ElementTree as ET  # nosec B405 - parses only local pdftotext/SVG XML
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from generate_legend_graphic import LEGEND_H_MM, LEGEND_W_MM
from label_geom import (
    CAPITAL_MARKER_HALF_VISUAL_MM,
    CITY_MARKER_HALF_VISUAL_MM,
    MapTransform,
    box_from_center,
    segment_hits_box,
)
from label_rules import extract_svg_label_boxes
from themes import (
    PRINT_COMPASS_CX_MM,
    PRINT_COMPASS_CY_MM,
    PRINT_LEGEND_X_MM,
    PRINT_LEGEND_Y_MM,
)

PDF_WORD_OVERLAP_EPS_MM = 0.05
MIN_MARKER_GAP_MM = 0.35
MARKER_TEXT_CLEARANCE_MM = 0.08
MIN_NATIONAL_CAPITALS = 80
PT_TO_MM = 25.4 / 72.0


def extract_pdf_word_boxes_mm(pdf_path: pathlib.Path) -> list[dict[str, Any]]:
    """Extract exact rendered word bounding boxes (in page mm) from a PDF via ``pdftotext -bbox``."""
    pdftotext_bin = shutil.which("pdftotext")
    if not pdftotext_bin:
        raise RuntimeError("pdftotext (poppler-utils) is not installed")
    proc = subprocess.run(  # nosec B603 - fixed args to resolved local pdftotext, shell=False
        [pdftotext_bin, "-bbox", str(pdf_path), "-"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pdftotext -bbox failed on {pdf_path}: {proc.stderr.strip()}")
    root = ET.fromstring(proc.stdout)  # nosec B314  # nosemgrep: bandit.B314 - parses only local pdftotext output
    ns = {"x": "http://www.w3.org/1999/xhtml"}
    words: list[dict[str, Any]] = []
    for w in root.findall(".//x:word", ns):
        txt = (w.text or "").strip()
        if not txt:
            continue
        x0 = float(w.get("xMin") or "0") * PT_TO_MM
        y0 = float(w.get("yMin") or "0") * PT_TO_MM
        x1 = float(w.get("xMax") or "0") * PT_TO_MM
        y1 = float(w.get("yMax") or "0") * PT_TO_MM
        words.append({"text": txt, "x0": x0, "y0": y0, "x1": x1, "y1": y1})
    return words


def audit_pdf_text_overlaps(pdf_path: pathlib.Path) -> dict[str, Any]:
    """Assert zero overlapping rendered words in the exported PDF."""
    words = extract_pdf_word_boxes_mm(pdf_path)
    overlaps: list[dict[str, Any]] = []
    n = len(words)
    for i in range(n):
        a = words[i]
        for j in range(i + 1, n):
            b = words[j]
            ox = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
            if ox <= PDF_WORD_OVERLAP_EPS_MM:
                continue
            oy = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
            if oy <= PDF_WORD_OVERLAP_EPS_MM:
                continue
            overlaps.append({
                "a": a["text"],
                "b": b["text"],
                "overlap_x_mm": round(ox, 2),
                "overlap_y_mm": round(oy, 2),
                "pos_mm": [round((a["x0"] + b["x0"]) / 2.0, 1), round((a["y0"] + b["y0"]) / 2.0, 1)],
            })
    return {
        "word_count": n,
        "overlap_count": len(overlaps),
        "sample_overlaps": overlaps[:15],
    }


def _load_placed_markers(out_dir: pathlib.Path) -> list[dict[str, Any]]:
    markers_path = out_dir / "places_markers_placed.geojson"
    if not markers_path.is_file():
        raise FileNotFoundError(f"Missing {markers_path}")
    fc = json.loads(markers_path.read_text(encoding="utf-8"))
    markers: list[dict[str, Any]] = []
    for feat in fc.get("features") or []:
        p = feat.get("properties") or {}
        is_cap = int(p.get("IS_CAPITAL") or 0) == 1
        half_vis = CAPITAL_MARKER_HALF_VISUAL_MM if is_cap else CITY_MARKER_HALF_VISUAL_MM
        px = float(p["POS_X_MM"])
        py = float(p["POS_Y_MM"])
        markers.append({
            "name": str(p.get("NAME") or ""),
            "is_capital": is_cap,
            "wb_city_cl": str(p.get("WB_CITY_CL") or ""),
            "x": px,
            "y": py,
            "half_vis": half_vis,
            "box": box_from_center(px, py, 0.0, 0.0, half_vis + MARKER_TEXT_CLEARANCE_MM, half_vis + MARKER_TEXT_CLEARANCE_MM),
        })
    return markers


def _audit_marker_pairs(markers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    collisions: list[dict[str, Any]] = []
    n = len(markers)
    for i in range(n):
        a = markers[i]
        for j in range(i + 1, n):
            b = markers[j]
            min_dist = a["half_vis"] + b["half_vis"] + MIN_MARKER_GAP_MM
            dist = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
            if dist < min_dist:
                collisions.append({
                    "a": a["name"],
                    "b": b["name"],
                    "dist_mm": round(dist, 2),
                    "min_required_mm": round(min_dist, 2),
                    "pos_mm": [round((a["x"] + b["x"]) / 2.0, 1), round((a["y"] + b["y"]) / 2.0, 1)],
                })
    return collisions


def _audit_boxes_vs_markers(
    text_boxes: list[dict[str, Any]],
    markers: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for tb in text_boxes:
        tx0, ty0, tx1, ty1 = tb["x0"], tb["y0"], tb["x1"], tb["y1"]
        for m in markers:
            mx0, my0, mx1, my1 = m["box"]
            ox = min(tx1, mx1) - max(tx0, mx0)
            if ox <= 0.0:
                continue
            oy = min(ty1, my1) - max(ty0, my0)
            if oy <= 0.0:
                continue
            hits.append({
                "label": tb["text"],
                "marker": m["name"],
                "is_capital": m["is_capital"],
                "overlap_x_mm": round(ox, 2),
                "overlap_y_mm": round(oy, 2),
                "pos_mm": [round(m["x"], 1), round(m["y"], 1)],
            })
    return hits


def _audit_leaders_vs_secondary(
    out_dir: pathlib.Path,
    markers: list[dict[str, Any]],
) -> dict[str, Any]:
    grat_fc = json.loads((out_dir / "graticules_gallpeters.geojson").read_text(encoding="utf-8"))
    xs = [float(pt[0]) for f in grat_fc["features"] for pt in f["geometry"]["coordinates"]]
    ys = [float(pt[1]) for f in grat_fc["features"] for pt in f["geometry"]["coordinates"]]
    tf = MapTransform(min(xs), max(xs), min(ys), max(ys))

    callouts_fc = json.loads((out_dir / "country_callouts.geojson").read_text(encoding="utf-8"))
    leaders: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    for feat in callouts_fc.get("features") or []:
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        if len(coords) >= 2:
            p1 = tf.m_to_mm(coords[0][0], coords[0][1])
            p2 = tf.m_to_mm(coords[1][0], coords[1][1])
            leaders.append((str((feat.get("properties") or {}).get("NAME") or ""), p1, p2))

    leader_marker_hits: list[str] = []
    leader_city_hits: list[str] = []
    leader_subdiv_hits: list[str] = []
    leader_ui_hits: list[str] = []

    ui_boxes = [
        ("legend", (PRINT_LEGEND_X_MM, PRINT_LEGEND_Y_MM, PRINT_LEGEND_X_MM + LEGEND_W_MM, PRINT_LEGEND_Y_MM + LEGEND_H_MM)),
        ("compass", (PRINT_COMPASS_CX_MM - 29.0, PRINT_COMPASS_CY_MM - 29.0, PRINT_COMPASS_CX_MM + 29.0, PRINT_COMPASS_CY_MM + 29.0)),
    ]

    city_fc = json.loads((out_dir / "places_labels_placed.geojson").read_text(encoding="utf-8"))
    sub_fc = json.loads((out_dir / "subdivisions_labels_placed.geojson").read_text(encoding="utf-8"))

    for lname, p1, p2 in leaders:
        for m in markers:
            if segment_hits_box(p1, p2, m["box"]):
                leader_marker_hits.append(f"{lname} -> marker:{m['name']}")
        for feat in city_fc.get("features") or []:
            p = feat.get("properties") or {}
            cbox = box_from_center(float(p["POS_X_MM"]), float(p["POS_Y_MM"]), float(p["BOX_W_MM"]), float(p["BOX_H_MM"]))
            if segment_hits_box(p1, p2, cbox):
                leader_city_hits.append(f"{lname} -> city:{p.get('NAME')}")
        for feat in sub_fc.get("features") or []:
            p = feat.get("properties") or {}
            sbox = box_from_center(float(p["POS_X_MM"]), float(p["POS_Y_MM"]), float(p["BOX_W_MM"]), float(p["BOX_H_MM"]))
            if segment_hits_box(p1, p2, sbox):
                leader_subdiv_hits.append(f"{lname} -> subdiv:{p.get('NAME')}")
        for ui_name, ubox in ui_boxes:
            if segment_hits_box(p1, p2, ubox):
                leader_ui_hits.append(f"{lname} -> {ui_name}")

    return {
        "leader_marker_hits": len(leader_marker_hits),
        "sample_leader_marker_hits": leader_marker_hits[:10],
        "leader_city_hits": len(leader_city_hits),
        "sample_leader_city_hits": leader_city_hits[:10],
        "leader_subdiv_hits": len(leader_subdiv_hits),
        "sample_leader_subdiv_hits": leader_subdiv_hits[:10],
        "leader_ui_hits": len(leader_ui_hits),
        "sample_leader_ui_hits": leader_ui_hits[:10],
    }


def audit_marker_and_element_collisions(
    out_dir: pathlib.Path,
    svg_path: pathlib.Path,
    pdf_path: pathlib.Path,
) -> dict[str, Any]:
    """Run full marker-vs-marker, SVG text-vs-marker, PDF word-vs-marker, and leader audits."""
    markers = _load_placed_markers(out_dir)
    city_labels_fc = json.loads((out_dir / "places_labels_placed.geojson").read_text(encoding="utf-8"))
    city_labels = city_labels_fc.get("features") or []

    capital_count = sum(1 for m in markers if m["is_capital"])
    non_capital_count = len(markers) - capital_count
    marker_names = sorted(m["name"] for m in markers)
    label_names = sorted(str((f.get("properties") or {}).get("NAME") or "") for f in city_labels)
    orphan_mismatch = marker_names != label_names

    marker_collisions = _audit_marker_pairs(markers)
    svg_boxes = extract_svg_label_boxes(svg_path)
    svg_text_marker_hits = _audit_boxes_vs_markers(svg_boxes, markers)
    pdf_words = extract_pdf_word_boxes_mm(pdf_path)
    pdf_word_marker_hits = _audit_boxes_vs_markers(pdf_words, markers)
    leader_audit = _audit_leaders_vs_secondary(out_dir, markers)

    return {
        "marker_count": len(markers),
        "capital_count": capital_count,
        "city_count": non_capital_count,
        "min_capitals_required": MIN_NATIONAL_CAPITALS,
        "orphan_marker_or_label_mismatch": orphan_mismatch,
        "marker_marker_overlaps": len(marker_collisions),
        "sample_marker_marker_overlaps": marker_collisions[:15],
        "svg_text_marker_overlaps": len(svg_text_marker_hits),
        "sample_svg_text_marker_overlaps": svg_text_marker_hits[:15],
        "pdf_word_marker_overlaps": len(pdf_word_marker_hits),
        "sample_pdf_word_marker_overlaps": pdf_word_marker_hits[:15],
        **leader_audit,
    }


def audit_bering_strait_seam(out_dir: pathlib.Path) -> dict[str, Any]:
    """Verify the static map ends on the right at ~168.5 deg W between Alaska and the Bering Strait islands."""
    grat_fc = json.loads((out_dir / "graticules_gallpeters.geojson").read_text(encoding="utf-8"))
    mer_180_x: float | None = None
    xs: list[float] = []
    for feat in grat_fc.get("features") or []:
        props = feat.get("properties") or {}
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        for pt in coords:
            xs.append(float(pt[0]))
        if props.get("direction") == "meridian" and round(float(props.get("degrees") or 0)) == 180 and coords:
            mer_180_x = float(coords[0][0])
    gx_min, gx_max = min(xs), max(xs)

    countries_fc = json.loads((out_dir / "countries_gallpeters.geojson").read_text(encoding="utf-8"))
    alaska_min_x = 1e18
    russia_arctic_min_x = 1e18
    russia_arctic_max_x = -1e18
    # Gall-Peters y for 62 deg N is ~7.92e6 m; high-latitude Bering Strait check uses y >= 7.8e6 m.
    for feat in countries_fc.get("features") or []:
        name = str((feat.get("properties") or {}).get("NAME") or "")
        if name not in ("United States of America", "Russian Federation"):
            continue
        geom = feat.get("geometry") or {}
        polys = geom.get("coordinates") or []
        if geom.get("type") == "Polygon":
            polys = [polys]
        for poly in polys:
            if not poly:
                continue
            for pt in poly[0]:
                px, py = float(pt[0]), float(pt[1])
                if py < 7.8e6:
                    continue
                if name == "United States of America":
                    alaska_min_x = min(alaska_min_x, px)
                elif name == "Russian Federation":
                    russia_arctic_min_x = min(russia_arctic_min_x, px)
                    russia_arctic_max_x = max(russia_arctic_max_x, px)

    errors: list[str] = []
    if mer_180_x is None or not (1.30e7 <= mer_180_x <= 1.35e7):
        errors.append(f"180-deg meridian x={mer_180_x} does not match lon_0=+11.5 deg (~1.329e7 m)")
    if not (gx_min <= alaska_min_x <= gx_min + 60000.0):
        errors.append(
            f"Mainland Alaska westernmost tip x={alaska_min_x:.1f} not near right edge gx_min={gx_min:.1f}"
        )
    if russia_arctic_min_x < -1.0e7:
        errors.append(
            f"Russia still has Bering Strait land split onto the right side (min_x={russia_arctic_min_x:.1f})"
        )
    if russia_arctic_max_x < 1.40e7:
        errors.append(
            f"Russia Bering Strait islands/Chukotka did not shift to the left side (max_x={russia_arctic_max_x:.1f})"
        )
    return {
        "gx_min": round(gx_min, 1),
        "gx_max": round(gx_max, 1),
        "meridian_180_x": round(mer_180_x, 1) if mer_180_x is not None else None,
        "alaska_tip_x": round(alaska_min_x, 1),
        "alaska_gap_to_right_edge_m": round(alaska_min_x - gx_min, 1),
        "russia_arctic_min_x": round(russia_arctic_min_x, 1),
        "russia_arctic_max_x": round(russia_arctic_max_x, 1),
        "ok": len(errors) == 0,
        "errors": errors,
    }
