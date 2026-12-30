#!/usr/bin/env python3
"""Deterministically generate light and dark print map legend swatch SVG assets.

Uses 1 SVG unit = 1.0 mm (viewBox="0 0 124 76") with explicit vector geometry
(no <pattern> or raster elements) so QGIS SVG/PDF export stays 100% pure vector
and aligns exactly with QgsLayoutItemLabel text entries.
"""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from themes import THEMES

LEGEND_W_MM = 124.0
LEGEND_H_MM = 76.0
LEGEND_ITALIC_ROW_Y_MM = 61.5
LEGEND_ITALIC_SWATCH_TEXT = "Italic"
LEGEND_ITALIC_EXPLANATION = "Subnational division, disputed area, or Antarctica"
LEGEND_FOOTER_DIVIDER_Y_MM = 66.8
LEGEND_FOOTER_TEXT_Y_MM = 67.8

# Exact row y-centers (mm from top of legend box) shared by SVG swatches and QGIS labels.
LEGEND_ROWS: tuple[tuple[float, str], ...] = (
    (15.5, "International boundary"),
    (22.0, "Disputed / Line of Control"),
    (28.5, "Undetermined / maritime border"),
    (35.5, "Non-determined legal status area"),
    (42.0, "Subnational division (Admin-1)"),
    (48.5, "National capital"),
    (55.0, "Major city"),
    (LEGEND_ITALIC_ROW_Y_MM, LEGEND_ITALIC_EXPLANATION),
)


def _clip_45deg_hatch_lines(
    x0: float, y0: float, w: float, h: float, step: float = 1.8
) -> list[tuple[float, float, float, float]]:
    """Compute exact 45-deg diagonal line segments clipped to rectangle [x0,x0+w] x [y0,y0+h]."""
    x1, y1 = x0 + w, y0 + h
    segments: list[tuple[float, float, float, float]] = []
    c = x0 + y0 + step * 0.5
    c_end = x1 + y1
    while c < c_end:
        pts: list[tuple[float, float]] = []
        y_at_x0 = c - x0
        if y0 <= y_at_x0 <= y1:
            pts.append((x0, y_at_x0))
        y_at_x1 = c - x1
        if y0 <= y_at_x1 <= y1:
            pts.append((x1, y_at_x1))
        x_at_y0 = c - y0
        if x0 < x_at_y0 < x1:
            pts.append((x_at_y0, y0))
        x_at_y1 = c - y1
        if x0 < x_at_y1 < x1:
            pts.append((x_at_y1, y1))
        if len(pts) >= 2:
            pts.sort()
            segments.append((round(pts[0][0], 2), round(pts[0][1], 2), round(pts[-1][0], 2), round(pts[-1][1], 2)))
        c += step
    return segments


def build_svg(theme: dict[str, object]) -> str:
    card_bg = str(theme["card_bg"])
    card_border = str(theme["card_border"])
    divider = str(theme["card_divider"])
    adm0_solid = str(theme["adm0_solid"])
    disputed_line = str(theme["disputed_line"])
    undetermined_line = str(theme["undetermined_line"])
    ndlsa_fill = str(theme["ndlsa_fill"])
    ndlsa_accent = str(theme["ndlsa_accent"])
    adm1_line = str(theme["adm1_line"])
    city_dot = str(theme["city_dot"])
    city_ring = str(theme["city_dot_ring"])

    lines = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {LEGEND_W_MM:g} {LEGEND_H_MM:g}" '
            f'width="{LEGEND_W_MM:g}mm" height="{LEGEND_H_MM:g}mm">'
        ),
        f'  <!-- Pure-vector graphical swatches for the South-Up Gall-Peters World Bank map legend ({theme["name"]}) -->',
        (
            f'  <rect x="0.5" y="0.5" width="{LEGEND_W_MM - 1:g}" height="{LEGEND_H_MM - 1:g}" rx="2.4" ry="2.4" '
            f'fill="{card_bg}" fill-opacity="0.93" stroke="{card_border}" stroke-width="0.35"/>'
        ),
        f'  <line x1="5" y1="10.8" x2="119" y2="10.8" stroke="{divider}" stroke-width="0.25"/>',
        # Row 1: International boundary (solid)
        f'  <line x1="5" y1="15.5" x2="21" y2="15.5" stroke="{adm0_solid}" stroke-width="0.75"/>',
        # Row 2: Disputed / Line of Control (dashed RED — exclusive red meaning)
        f'  <line x1="5" y1="22.0" x2="21" y2="22.0" stroke="{disputed_line}" stroke-width="0.75" stroke-dasharray="2.4,1.3"/>',
        # Row 3: Undetermined / maritime border (dotted cobalt / sky blue)
        f'  <line x1="5" y1="28.5" x2="21" y2="28.5" stroke="{undetermined_line}" stroke-width="0.85" stroke-dasharray="0.65,1.45" stroke-linecap="round"/>',
        # Row 4: Non-determined legal status area (45-deg amber hatched swatch + dashed outline)
        f'  <rect x="5" y="33.0" width="16" height="5.0" fill="{ndlsa_fill}" stroke="none"/>',
    ]
    for lx0, ly0, lx1, ly1 in _clip_45deg_hatch_lines(5.0, 33.0, 16.0, 5.0, step=1.9):
        lines.append(
            f'  <line x1="{lx0}" y1="{ly0}" x2="{lx1}" y2="{ly1}" stroke="{ndlsa_accent}" stroke-width="0.32"/>'
        )
    lines.extend([
        f'  <rect x="5" y="33.0" width="16" height="5.0" fill="none" stroke="{ndlsa_accent}" stroke-width="0.38" stroke-dasharray="1.6,0.9"/>',
        # Row 5: Subnational division (Admin-1 thin dashed)
        f'  <line x1="5" y1="42.0" x2="21" y2="42.0" stroke="{adm1_line}" stroke-width="0.45" stroke-dasharray="1.8,1.1"/>',
        # Row 6: National capital marker (square)
        (
            f'  <rect x="11.75" y="47.25" width="2.5" height="2.5" data-swatch="national-capital" '
            f'fill="{city_dot}" stroke="{city_ring}" stroke-width="0.35"/>'
        ),
        # Row 7: Major city marker (circle)
        (
            f'  <circle cx="13" cy="55.0" r="1.25" data-swatch="major-city" '
            f'fill="{city_dot}" stroke="{city_ring}" stroke-width="0.35"/>'
        ),
        # Row 8: Italicized typography swatch is rendered as a native QgsLayoutItemLabel in render_map.py
        # Footer divider
        f'  <line x1="5" y1="{LEGEND_FOOTER_DIVIDER_Y_MM:g}" x2="119" y2="{LEGEND_FOOTER_DIVIDER_Y_MM:g}" stroke="{divider}" stroke-width="0.25"/>',
        '</svg>',
    ])
    return "\n".join(lines) + "\n"


def main() -> None:
    assets_dir = ROOT / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    for theme_name in ("light", "dark"):
        theme = THEMES[theme_name]
        out_path = assets_dir / str(theme["legend_svg"])
        out_path.write_text(build_svg(theme), encoding="utf-8")
        print("wrote", out_path)


if __name__ == "__main__":
    main()
