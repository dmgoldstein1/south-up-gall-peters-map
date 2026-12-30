"""Shared Wikipedia-inspired country display names, compact fallbacks, tiers, and harmonized colors.

Consumed by:
  - scripts/place_labels.py       (print placement solver)
  - scripts/prepare_web_data.py   (interactive OpenLayers web map)
  - scripts/expected_text.py      (CI expected-text verification)

Raw World Bank ``NAME`` strings remain untouched in GeoJSON for attribution and hover tooltips.
"""
from __future__ import annotations

import pathlib
import sys
import unicodedata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from themes import DARK_LABEL_PALETTE, LIGHT_LABEL_PALETTE, THEMES

# Mandatory World Bank -> concise common display names (ALL CAPS for sovereign Member States).
WB_TO_SHORT_NAME: dict[str, str] = {
    "Arab Republic of Egypt": "EGYPT",
    "Islamic Republic of Iran": "IRAN",
    "Russian Federation": "RUSSIA",
    "United States of America": "UNITED STATES",
    "R. B. de Venezuela": "VENEZUELA",
    "Syrian Arab Republic": "SYRIA",
    "Republic of Yemen": "YEMEN",
    "Slovak Republic": "SLOVAKIA",
    "Kyrgyz Republic": "KYRGYZSTAN",
    "Lao People's Democratic Republic": "LAOS",
    "D. P. R. of Korea": "NORTH KOREA",
    "Republic of Korea": "SOUTH KOREA",
    "Brunei Darussalam": "BRUNEI",
    "Viet Nam": "VIETNAM",
    "Czech Republic": "CZECHIA",
    "Congo": "REP. OF THE CONGO",
    "Democratic Republic of Congo": "DEMOCRATIC REPUBLIC OF THE CONGO",
    "United Arab Emirates": "U.A.E.",
    "Federated States of Micronesia": "MICRONESIA",
    "Saint Kitts and Nevis": "ST. KITTS AND NEVIS",
    "Saint Lucia": "ST. LUCIA",
    "Saint Vincent and the Grenadines": "ST. VINCENT AND THE GRENADINES",
    "São Tomé and Príncipe": "SÃO TOMÉ AND PRÍNCIPE",
    "The Bahamas": "THE BAHAMAS",
    "The Gambia": "THE GAMBIA",
    "Türkiye": "TÜRKİYE",
    "Myanmar": "MYANMAR",
}

# Disciplined Tier-3 compact abbreviations (print fallback ONLY before spawning a leader line).
COMPACT_ABBREVIATIONS: dict[str, str] = {
    "NETHERLANDS": "NETH.",
    "BELGIUM": "BEL.",
    "LUXEMBOURG": "LUX.",
    "LIECHTENSTEIN": "LIECH.",
    "SWITZERLAND": "SWITZ.",
    "SLOVENIA": "SLO.",
    "CROATIA": "CRO.",
    "BOSNIA AND HERZEGOVINA": "BOS. & HERZ.",
    "MONTENEGRO": "MONT.",
    "KOSOVO": "KOS.",
    "ALBANIA": "ALB.",
    "NORTH MACEDONIA": "N. MACE.",
    "CENTRAL AFRICAN REPUBLIC": "CENTRAL AFRICAN REP.",
    "DOMINICAN REPUBLIC": "DOMINICAN REP.",
    "DEMOCRATIC REPUBLIC OF THE CONGO": "DEM. REP. OF THE CONGO",
    "EQUATORIAL GUINEA": "EQ. GUINEA",
    "ANTIGUA AND BARBUDA": "ANTIGUA & BARBUDA",
    "TRINIDAD AND TOBAGO": "TRINIDAD & TOBAGO",
    "ST. KITTS AND NEVIS": "ST. KITTS & NEVIS",
    "ST. VINCENT AND THE GRENADINES": "ST. VINCENT & GREN.",
    "SÃO TOMÉ AND PRÍNCIPE": "SÃO TOMÉ & PRÍNCIPE",
}

# Extra accepted web/compact aliases for CI completeness checks.
EXTRA_EXPECTED_ALIASES: dict[str, tuple[str, ...]] = {
    "DEMOCRATIC REPUBLIC OF THE CONGO": ("DR CONGO",),
}


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).split())


def display_name(
    wb_name: str,
    wb_status: str = "Member State",
    is_antarctica: bool = False,
) -> str:
    """Return canonical Wikipedia-inspired display label for a country, territory, or disputed area."""
    clean = _norm(wb_name)
    if not clean:
        return ""
    if is_antarctica:
        return "Antarctica"
    status = str(wb_status or "").strip()
    if status == "Member State":
        mapped = WB_TO_SHORT_NAME.get(clean)
        if mapped is not None:
            return mapped
        return clean.upper()
    # Non-Member State territories and NDLSA keep Title Case (+ parenthetical sovereign if present).
    return clean


def compact_name(canonical: str) -> str | None:
    """Return the approved Tier-3 compact abbreviation for a canonical name, or None."""
    return COMPACT_ABBREVIATIONS.get(_norm(canonical))


def get_expected_variants(
    wb_name: str,
    wb_status: str = "Member State",
    is_antarctica: bool = False,
) -> list[str]:
    """Return all accepted display variants (canonical first, then approved compact abbreviations)."""
    canonical = display_name(wb_name, wb_status, is_antarctica=is_antarctica)
    if not canonical:
        return []
    variants = [canonical]
    abbrev = COMPACT_ABBREVIATIONS.get(canonical)
    if abbrev and abbrev not in variants:
        variants.append(abbrev)
    for alias in EXTRA_EXPECTED_ALIASES.get(canonical, ()):
        if alias not in variants:
            variants.append(alias)
    return variants


def label_tier(
    area_deg2: float,
    wb_status: str = "Member State",
    is_antarctica: bool = False,
) -> int:
    """Classify feature into prominence tier 1 (Mega) .. 5 (Micro/Island)."""
    if is_antarctica or area_deg2 >= 600.0:
        return 1
    if area_deg2 >= 80.0:
        return 2
    if area_deg2 >= 18.0:
        return 3
    if area_deg2 >= 2.0:
        return 4
    return 5


def label_colors(color_id: int | None, kind: str = "member") -> tuple[str, str]:
    """Return (light_hex, dark_hex) WCAG-compliant harmonized label text colors."""
    if kind == "antarctica":
        return str(THEMES["light"]["antarctica_text"]), str(THEMES["dark"]["antarctica_text"])
    if kind == "ndlsa":
        return str(THEMES["light"]["ndlsa_text"]), str(THEMES["dark"]["ndlsa_text"])
    if color_id is None:
        return str(THEMES["light"]["country_text"]), str(THEMES["dark"]["country_text"])
    idx = int(color_id) % len(LIGHT_LABEL_PALETTE)
    return LIGHT_LABEL_PALETTE[idx], DARK_LABEL_PALETTE[idx]


def _balanced_wrap(words: list[str], n_lines: int) -> str:
    if n_lines <= 1 or len(words) <= 1:
        return " ".join(words)
    if n_lines == 2 or len(words) == 2:
        best = None
        best_score = 1e9
        for i in range(1, len(words)):
            l1 = " ".join(words[:i])
            l2 = " ".join(words[i:])
            score = max(len(l1), len(l2)) + 0.15 * abs(len(l1) - len(l2))
            if score < best_score:
                best_score = score
                best = f"{l1}\n{l2}"
        return best or " ".join(words)
    best = None
    best_score = 1e9
    for i in range(1, len(words) - 1):
        for j in range(i + 1, len(words)):
            l1 = " ".join(words[:i])
            l2 = " ".join(words[i:j])
            l3 = " ".join(words[j:])
            score = max(len(l1), len(l2), len(l3)) + 0.1 * (
                abs(len(l1) - len(l2)) + abs(len(l2) - len(l3))
            )
            if score < best_score:
                best_score = score
                best = f"{l1}\n{l2}\n{l3}"
    return best or " ".join(words)


def stack_label(text: str, lat: float) -> str:
    """Return latitude-aware Gall-Peters wrapped text (stacked near equator, 1-line at high latitudes)."""
    clean = _norm(text)
    words = clean.split()
    if len(words) <= 1:
        return clean
    abs_lat = abs(float(lat))
    # Equatorial band (N-S stretched in Gall-Peters): prefer compact 2- or 3-line stacking.
    if abs_lat < 30.0:
        if len(words) >= 4 and len(clean) >= 22:
            return _balanced_wrap(words, 3)
        if len(clean) >= 10:
            return _balanced_wrap(words, 2)
        return clean
    # High/mid-latitude band (E-W stretched in Gall-Peters): prefer crisp 1-line horizontal labels.
    if abs_lat >= 40.0:
        if len(clean) >= 20:
            return _balanced_wrap(words, 2)
        return clean
    # Transition band (30..40 deg): wrap only moderately long multi-word names.
    if len(clean) >= 15:
        return _balanced_wrap(words, 2)
    return clean
