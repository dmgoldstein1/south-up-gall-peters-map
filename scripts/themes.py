#!/usr/bin/env python3
"""Shared cartographic color palettes and styling tokens for light and dark modes.

Semantic color rule:
- Red (#b22222 light / #ff5c5c dark) is reserved EXCLUSIVELY for Disputed / Line of Control borders.
- Undetermined / maritime dotted borders use cobalt/sky blue (#1d6fa5 light / #38bdf8 dark).
- Non-determined legal status areas (NDLSA) use warm amber/gold hatching (#b45309 light / #f59e0b dark).
- Compass rose South pointer uses deep indigo/periwinkle (#2c3e75 light / #818cf8 dark).
"""
from __future__ import annotations

import pathlib
import re

# Single source of truth for the Gall-Peters central meridian lives in scripts/crs.env.
_CRS_ENV_PATH = pathlib.Path(__file__).resolve().parent / "crs.env"
_LON0_RE = re.compile(r"\+lon_0=([+-]?\d+(?:\.\d+)?)")


def _load_lon0_from_crs_env() -> float:
    text = _CRS_ENV_PATH.read_text(encoding="utf-8")
    match = _LON0_RE.search(text)
    if not match:
        raise RuntimeError(f"Could not parse +lon_0 from {_CRS_ENV_PATH}")
    return float(match.group(1))


def _seam_lon_for_lon0(lon0: float) -> float:
    if abs(lon0) < 1e-9:
        return 180.0
    seam = ((lon0 + 180.0 + 180.0) % 360.0) - 180.0
    return 180.0 if abs(seam + 180.0) < 1e-9 else seam


# Shared print poster layout geometry (36 x 24 in = 914.4 x 609.6 mm)
# Framed neatline leaves clean margins on all four sides for 15-deg border degree labels + ticks.
# Central meridian +11.5 deg (from scripts/crs.env) places the static map seam at 168.5 deg W —
# halfway between mainland Alaska (Cape Prince of Wales, 168.124 deg W) and the Diomede Islands.
MAP_LON_0_DEG = _load_lon0_from_crs_env()
MAP_SEAM_LON_DEG = _seam_lon_for_lon0(MAP_LON_0_DEG)
PRINT_PAGE_W_MM = 914.4
PRINT_PAGE_H_MM = 609.6
PRINT_MAP_X_MM = 18.0
PRINT_MAP_Y_MM = 33.5
PRINT_MAP_W_MM = PRINT_PAGE_W_MM - 2.0 * PRINT_MAP_X_MM  # 878.4 mm
PRINT_LEGEND_X_MM = 694.0
PRINT_LEGEND_Y_MM = 82.0
PRINT_COMPASS_CX_MM = 856.0
PRINT_COMPASS_CY_MM = 113.0

LIGHT_PALETTE: tuple[str, ...] = (
    "#f2c29b",  # 0: Warm Apricot
    "#b7d9a7",  # 1: Sage Green
    "#ebb0b5",  # 2: Soft Rose
    "#f3e094",  # 3: Pale Gold
    "#cbbce3",  # 4: Soft Lavender
    "#a8d5c2",  # 5: Soft Eucalyptus
    "#dfc7a7",  # 6: Warm Sand
)

# Saturated dark-atlas jewel/earth palette (~45-55% saturation, strong legibility under light labels)
DARK_PALETTE: tuple[str, ...] = (
    "#8c4630",  # 0: Rich Terracotta
    "#2b6e4e",  # 1: Rich Forest Emerald
    "#82345c",  # 2: Rich Berry Plum
    "#7f6a20",  # 3: Rich Ochre Gold
    "#4d468c",  # 4: Rich Royal Violet
    "#1e6c6e",  # 5: Rich Deep Teal
    "#7a542e",  # 6: Rich Copper Sienna
)

# Color-harmonized country label text palettes (WCAG >= 5.5:1 light, >= 7.0:1 dark).
# Index 2 uses deep plum / soft orchid-rose so crimson red (#b22222 / #ff5c5c) stays exclusive to Disputed/LoC borders.
LIGHT_LABEL_PALETTE: tuple[str, ...] = (
    "#7a3b10",  # 0: Deep Russet (Apricot)
    "#245318",  # 1: Deep Forest (Sage)
    "#6b224e",  # 2: Deep Plum (Soft Rose — NOT crimson red)
    "#664e06",  # 3: Deep Ochre-Olive (Pale Gold)
    "#3c2f70",  # 4: Deep Slate-Indigo (Lavender)
    "#165246",  # 5: Deep Pine-Teal (Eucalyptus)
    "#5c3f1c",  # 6: Deep Umber (Warm Sand)
)

DARK_LABEL_PALETTE: tuple[str, ...] = (
    "#ffdcc2",  # 0: Warm Peach-Cream (Terracotta)
    "#ccf5c4",  # 1: Mint Cream (Emerald)
    "#f5cde6",  # 2: Soft Orchid-Rose (Berry Plum — NOT crimson red)
    "#faec9e",  # 3: Pale Gold (Ochre Gold)
    "#ddd6ff",  # 4: Soft Periwinkle (Royal Violet)
    "#b8f2e6",  # 5: Pale Seafoam (Deep Teal)
    "#f2e0c4",  # 6: Warm Sand-Cream (Copper Sienna)
)

THEMES: dict[str, dict[str, object]] = {
    "light": {
        "name": "light",
        "palette": LIGHT_PALETTE,
        "label_palette": LIGHT_LABEL_PALETTE,
        "page_bg": "#ffffff",
        "ocean_bg": "#ffffff",  # Print light mode uses white ocean; web map intentionally uses #bcd4e6 in templates/map-frame.html
        "coastline": "#6b5e4c",
        "antarctica_fill": "#e1e7f0",
        "antarctica_outline": "#6b7280",
        "antarctica_text": "#475569",
        "adm0_solid": "#3d3428",
        "disputed_line": "#b22222",        # Exclusive RED: Disputed / Line of Control borders ONLY
        "undetermined_line": "#1d6fa5",    # Cobalt blue: Undetermined / maritime dotted borders
        "ndlsa_fill": "#f5eedc",           # Warm pale cream base for NDLSA
        "ndlsa_accent": "#b45309",         # Burnt amber/ochre: NDLSA hatch & outline
        "ndlsa_text": "#92400e",           # Deep amber: NDLSA labels
        "adm1_line": "#6e6150",
        "graticule": "#7f8c99",
        "callout_line": "#6e665c",
        "callout_dot": "#6e665c",
        "border_frame": "#4a3f31",
        "degree_label": "#3b3228",
        "city_dot": "#2b2620",
        "city_dot_ring": "#ffffff",
        "country_text": "#1f1a14",
        "city_text": "#3c3832",
        "subdivision_text": "#594d3f",
        "title_text": "#2b2620",
        "legend_title": "#2b2620",
        "legend_text": "#2b2620",
        "legend_muted": "#524a40",
        "halo": "#ffffff",
        "watermark_text": "#463e34",
        "watermark_svg": "draft-watermark.svg",
        "card_bg": "#ffffff",
        "card_border": "#5c4f3d",
        "card_divider": "#d2c8ba",
        "compass_ring_outer": "#3d352b",
        "compass_ring_inner": "#6b5b45",
        "compass_tick": "#5c4f3d",
        "compass_inter_dark": "#7c6d58",
        "compass_inter_light": "#f5efe4",
        "compass_south_dark": "#2c3e75",   # Deep indigo: South pointer (distinct from red borders)
        "compass_south_light": "#dbe4f5",
        "compass_south_stroke": "#1b284d",
        "compass_card_dark": "#2b2620",
        "compass_card_light": "#faf6ef",
        "compass_card_stroke": "#2b2620",
        "compass_label_south": "#2c3e75",
        "compass_label_other": "#2b2620",
        "compass_svg": "compass-rose-south-up.svg",
        "legend_svg": "legend-swatches.svg",
        "svg_out": "south-up-gall-peters.svg",
        "pdf_out": "south-up-gall-peters.pdf",
        "png_out": "preview.png",
    },
    "dark": {
        "name": "dark",
        "palette": DARK_PALETTE,
        "label_palette": DARK_LABEL_PALETTE,
        "page_bg": "#0e1726",
        "ocean_bg": "#0e1726",
        "coastline": "#9aa8bc",
        "antarctica_fill": "#2d3c54",
        "antarctica_outline": "#748aa8",
        "antarctica_text": "#cbd5e1",
        "adm0_solid": "#cbd5e1",
        "disputed_line": "#ff5c5c",        # Exclusive RED: Disputed / Line of Control borders ONLY
        "undetermined_line": "#38bdf8",    # Sky cyan: Undetermined / maritime dotted borders
        "ndlsa_fill": "#302617",           # Warm dark umber base for NDLSA
        "ndlsa_accent": "#f59e0b",         # Bright amber gold: NDLSA hatch & outline
        "ndlsa_text": "#fbbf24",           # Golden amber: NDLSA labels
        "adm1_line": "#94a3b8",
        "graticule": "#2a3c55",
        "callout_line": "#94a3b8",
        "callout_dot": "#94a3b8",
        "border_frame": "#64748b",
        "degree_label": "#cbd5e1",
        "city_dot": "#f8fafc",
        "city_dot_ring": "#0e1726",
        "country_text": "#f8fafc",
        "city_text": "#e2e8f0",
        "subdivision_text": "#cbd5e1",
        "title_text": "#f8fafc",
        "legend_title": "#f8fafc",
        "legend_text": "#e2e8f0",
        "legend_muted": "#94a3b8",
        "halo": "#0b1220",
        "watermark_text": "#e2e8f0",
        "watermark_svg": "draft-watermark-dark.svg",
        "card_bg": "#131f33",
        "card_border": "#475569",
        "card_divider": "#334155",
        "compass_ring_outer": "#cbd5e1",
        "compass_ring_inner": "#64748b",
        "compass_tick": "#94a3b8",
        "compass_inter_dark": "#64748b",
        "compass_inter_light": "#1e293b",
        "compass_south_dark": "#818cf8",   # Luminous indigo-periwinkle: South pointer
        "compass_south_light": "#2a3066",
        "compass_south_stroke": "#a5b4fc",
        "compass_card_dark": "#e2e8f0",
        "compass_card_light": "#1e293b",
        "compass_card_stroke": "#cbd5e1",
        "compass_label_south": "#a5b4fc",
        "compass_label_other": "#e2e8f0",
        "compass_svg": "compass-rose-south-up-dark.svg",
        "legend_svg": "legend-swatches-dark.svg",
        "svg_out": "south-up-gall-peters-dark.svg",
        "pdf_out": "south-up-gall-peters-dark.pdf",
        "png_out": "preview-dark.png",
    },
}
