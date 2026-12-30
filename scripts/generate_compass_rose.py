#!/usr/bin/env python3
"""Deterministically generate light and dark south-up compass rose SVG assets.

Produces pure-vector 8-point cartographic compass rose geometry for a true
180-degree rotated south-up map (South prominent at top, North at bottom,
East at left, West at right).
"""
from __future__ import annotations

import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from themes import THEMES


def _pt(cx: float, cy: float, r: float, deg: float) -> tuple[float, float]:
    rad = math.radians(deg)
    return (round(cx + r * math.cos(rad), 2), round(cy + r * math.sin(rad), 2))


def _poly_path(pts: list[tuple[float, float]]) -> str:
    return "M " + " L ".join(f"{x},{y}" for x, y in pts) + " Z"


def build_svg(theme: dict[str, object]) -> str:
    cx, cy = 100.0, 100.0
    bg = str(theme["card_bg"])
    ring_outer = str(theme["compass_ring_outer"])
    ring_inner = str(theme["compass_ring_inner"])
    tick_col = str(theme["compass_tick"])
    inter_dark = str(theme["compass_inter_dark"])
    inter_light = str(theme["compass_inter_light"])
    s_dark = str(theme["compass_south_dark"])
    s_light = str(theme["compass_south_light"])
    s_stroke = str(theme["compass_south_stroke"])
    c_dark = str(theme["compass_card_dark"])
    c_light = str(theme["compass_card_light"])
    c_stroke = str(theme["compass_card_stroke"])

    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200" width="200" height="200">',
        f'  <!-- South-Up 8-point cartographic compass rose geometry ({theme["name"]} theme) -->',
        f'  <circle cx="100" cy="100" r="66" fill="{bg}" fill-opacity="0.86" stroke="none"/>',
        f'  <circle cx="100" cy="100" r="60" fill="none" stroke="{ring_outer}" stroke-width="1.6"/>',
        f'  <circle cx="100" cy="100" r="54" fill="none" stroke="{ring_inner}" stroke-width="0.9"/>',
    ]

    for k in range(16):
        deg = k * 22.5
        x0, y0 = _pt(cx, cy, 54.0, deg)
        x1, y1 = _pt(cx, cy, 60.0, deg)
        sw = "1.4" if k % 4 == 0 else ("1.0" if k % 2 == 0 else "0.7")
        lines.append(f'  <line x1="{x0}" y1="{y0}" x2="{x1}" y2="{y1}" stroke="{tick_col}" stroke-width="{sw}"/>')

    for deg in (-135, -45, 45, 135):
        tip = _pt(cx, cy, 48.0, deg)
        w_left = _pt(cx, cy, 12.5, deg - 45)
        w_right = _pt(cx, cy, 12.5, deg + 45)
        lines.append(
            f'  <path d="{_poly_path([(cx, cy), w_left, tip])}" fill="{inter_dark}" '
            f'stroke="{ring_outer}" stroke-width="0.9" stroke-linejoin="round"/>'
        )
        lines.append(
            f'  <path d="{_poly_path([(cx, cy), tip, w_right])}" fill="{inter_light}" '
            f'stroke="{ring_outer}" stroke-width="0.9" stroke-linejoin="round"/>'
        )

    cardinals = [
        (-90, 72.0, s_dark, s_light, s_stroke),   # South (UP)
        (0, 64.0, c_dark, c_light, c_stroke),     # West (RIGHT)
        (90, 64.0, c_dark, c_light, c_stroke),    # North (DOWN)
        (180, 64.0, c_dark, c_light, c_stroke),   # East (LEFT)
    ]
    for deg, tip_r, dark_fill, light_fill, stroke_col in cardinals:
        tip = _pt(cx, cy, tip_r, deg)
        w_left = _pt(cx, cy, 15.5, deg - 45)
        w_right = _pt(cx, cy, 15.5, deg + 45)
        lines.append(
            f'  <path d="{_poly_path([(cx, cy), w_left, tip])}" fill="{dark_fill}" '
            f'stroke="{stroke_col}" stroke-width="1.1" stroke-linejoin="round"/>'
        )
        lines.append(
            f'  <path d="{_poly_path([(cx, cy), tip, w_right])}" fill="{light_fill}" '
            f'stroke="{stroke_col}" stroke-width="1.1" stroke-linejoin="round"/>'
        )

    lines.append(f'  <circle cx="100" cy="100" r="5.2" fill="{c_dark}" stroke="{c_light}" stroke-width="1.2"/>')
    lines.append(f'  <circle cx="100" cy="100" r="2.0" fill="{c_light}"/>')
    lines.append('</svg>')
    return "\n".join(lines) + "\n"


def main() -> None:
    assets_dir = ROOT / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    for theme_name in ("light", "dark"):
        theme = THEMES[theme_name]
        out_path = assets_dir / str(theme["compass_svg"])
        out_path.write_text(build_svg(theme), encoding="utf-8")
        print("wrote", out_path)


if __name__ == "__main__":
    main()
