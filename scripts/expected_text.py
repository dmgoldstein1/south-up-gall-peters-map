"""Expected-text extraction and completeness verification for SVG vector maps and PDF maps.

Guarantees that no expected country name (via shared Wikipedia-inspired canonical or compact
display variants from scripts/country_names.py), territory, disputed area, title, legend item,
compass cardinal, or border degree label is silently dropped from light or dark SVG/PDF print maps.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess  # nosec B404 - invokes trusted local pdftotext without shell
import sys
import unicodedata
import xml.etree.ElementTree as ET  # nosec B405 - parses only locally generated SVGs
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from country_names import get_expected_variants
from generate_legend_graphic import LEGEND_ITALIC_EXPLANATION, LEGEND_ITALIC_SWATCH_TEXT

EXPECTED_TITLE = "SOUTH IS UP - GALL-PETERS EQUAL-AREA WORLD"
EXPECTED_COMPASS = ["E", "N", "S", "W"]
EXPECTED_LEGEND = [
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
    "Data: World Bank Official Boundaries (WB_GAD, CC BY 4.0)",
]
EXPECTED_BORDER_DEGREES = sorted({
    "180°", "165°E", "150°E", "135°E", "120°E", "105°E", "90°E", "75°E", "60°E", "45°E", "30°E", "15°E",
    "0°", "15°W", "30°W", "45°W", "60°W", "75°W", "90°W", "105°W", "120°W", "135°W", "150°W", "165°W",
    "90°S", "75°S", "60°S", "45°S", "30°S", "15°S",
    "15°N", "30°N", "45°N", "60°N", "75°N", "90°N",
})


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def build_expected_print_texts(out_dir: pathlib.Path) -> dict[str, list[list[str]]]:
    """Build the authoritative expected-text inventory using shared country_names.py variants.

    Each category maps to a sorted list of acceptable variant lists ``[canonical, *compact_aliases]``.
    """
    countries_path = out_dir / "countries_gallpeters.geojson"
    disputed_path = out_dir / "disputed_gallpeters.geojson"

    member_states: dict[str, list[str]] = {}
    major_territories: dict[str, list[str]] = {"Antarctica": ["Antarctica"]}
    major_disputed: dict[str, list[str]] = {}

    if countries_path.is_file():
        fc = json.loads(countries_path.read_text(encoding="utf-8"))
        for feat in fc.get("features") or []:
            props = feat.get("properties") or {}
            name = _norm(str(props.get("NAME") or ""))
            status = str(props.get("WB_STATUS") or "").strip()
            area = float(props.get("AREA_DEG2") or 0.0)
            if not name:
                continue
            if status == "Member State":
                variants = get_expected_variants(name, status, is_antarctica=False)
                if variants:
                    member_states[variants[0]] = variants
            elif status != "CN Province" and area >= 0.24:
                variants = get_expected_variants(name, status, is_antarctica=False)
                if variants:
                    major_territories[variants[0]] = variants

    if disputed_path.is_file():
        dfc = json.loads(disputed_path.read_text(encoding="utf-8"))
        for feat in dfc.get("features") or []:
            props = feat.get("properties") or {}
            name = _norm(str(props.get("NAME") or ""))
            is_ant = int(props.get("IS_ANTARCTICA") or 0)
            area = float(props.get("AREA_DEG2") or 0.0)
            if not name:
                continue
            if is_ant == 1:
                variants = get_expected_variants(name, "Disputed", is_antarctica=True)
                if variants:
                    major_territories[variants[0]] = variants
            elif area >= 3.0:
                variants = get_expected_variants(name, "Disputed", is_antarctica=False)
                if variants:
                    major_disputed[variants[0]] = variants

    return {
        "title": [[EXPECTED_TITLE]],
        "member_states": [member_states[k] for k in sorted(member_states)],
        "major_territories": [major_territories[k] for k in sorted(major_territories)],
        "major_disputed": [major_disputed[k] for k in sorted(major_disputed)],
        "compass": [[c] for c in EXPECTED_COMPASS],
        "legend": [[item] for item in EXPECTED_LEGEND],
        "border_degrees": [[deg] for deg in EXPECTED_BORDER_DEGREES],
    }


def extract_svg_text_stream(svg_path: pathlib.Path) -> list[str]:
    """Extract normalized SVG <text> lines in exact QGIS document/drawing order."""
    tree = ET.parse(svg_path)  # nosec B314  # nosemgrep: bandit.B314 - parses only locally generated QGIS SVG
    ns = {"svg": "http://www.w3.org/2000/svg"}
    lines: list[str] = []
    for t in tree.findall(".//svg:text", ns):
        txt = _norm("".join(t.itertext()))
        if txt:
            lines.append(txt)
    return lines


def extract_pdf_text_stream(pdf_path: pathlib.Path) -> list[str]:
    """Extract normalized PDF text lines in exact content-stream order via pdftotext -raw."""
    pdftotext_bin = shutil.which("pdftotext")
    if not pdftotext_bin:
        raise RuntimeError("pdftotext (poppler-utils) is not installed")

    proc = subprocess.run(  # nosec B603 - fixed args to local pdftotext, shell=False
        [pdftotext_bin, "-raw", str(pdf_path), "-"],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pdftotext failed on {pdf_path}: {proc.stderr.strip()}")

    lines: list[str] = []
    for raw_line in proc.stdout.splitlines():
        txt = _norm(raw_line)
        if txt:
            lines.append(txt)
    return lines


def _match_and_consume_tokens(tokens: list[str], consumed: list[bool], target_tokens: list[str]) -> bool:
    """Match target_tokens as a contiguous unconsumed sequence in tokens and consume them."""
    m = len(target_tokens)
    if m == 0:
        return True
    limit = len(tokens) - m + 1
    first_tok = target_tokens[0]
    for i in range(limit):
        if consumed[i] or tokens[i] != first_tok:
            continue
        matched = True
        for offset in range(1, m):
            if consumed[i + offset] or tokens[i + offset] != target_tokens[offset]:
                matched = False
                break
        if matched:
            for offset in range(m):
                consumed[i + offset] = True
            return True
    return False


def _normalize_variant_entry(entry: str | list[str]) -> tuple[str, list[list[str]]]:
    raw_variants = [entry] if isinstance(entry, str) else list(entry)
    cleaned = [_norm(v) for v in raw_variants if _norm(v)]
    canonical = cleaned[0] if cleaned else ""
    tokenized = sorted(
        (v.split() for v in cleaned),
        key=lambda toks: (-len(toks), -sum(len(t) for t in toks)),
    )
    return canonical, tokenized


def audit_expected_texts(
    stream_lines: list[str],
    expected_by_category: dict[str, list[Any]],
) -> dict[str, Any]:
    """Verify every expected text item appears via one of its approved exact token-sequence variants.

    Matches longest expected strings first (by max variant token count, then character length) and
    consumes matched tokens so shorter names (e.g. 'SUDAN', 'GUINEA', 'NIGER', 'OMAN') cannot
    falsely match inside longer names (e.g. 'SOUTH SUDAN', 'PAPUA NEW GUINEA', 'NIGERIA', 'ROMANIA').
    """
    tokens: list[str] = []
    for line in stream_lines:
        tokens.extend(_norm(line).split())

    ordered_items: list[tuple[str, str, list[list[str]]]] = []
    for cat, entries in expected_by_category.items():
        for entry in entries:
            canonical, variant_tokens = _normalize_variant_entry(entry)
            if canonical and variant_tokens:
                ordered_items.append((cat, canonical, variant_tokens))

    ordered_items.sort(
        key=lambda item: (
            -max(len(toks) for toks in item[2]),
            -max(sum(len(t) for t in toks) for toks in item[2]),
            item[0],
            item[1],
        )
    )

    consumed = [False] * len(tokens)
    missing_by_category: dict[str, list[str]] = {}
    total_found = 0

    for cat, canonical, variant_tokens in ordered_items:
        found = any(
            _match_and_consume_tokens(tokens, consumed, toks)
            for toks in variant_tokens
        )
        if found:
            total_found += 1
        else:
            missing_by_category.setdefault(cat, []).append(canonical)

    for missing_items in missing_by_category.values():
        missing_items.sort()

    total_expected = len(ordered_items)
    return {
        "total_expected": total_expected,
        "total_found": total_found,
        "missing_total": total_expected - total_found,
        "missing_by_category": missing_by_category,
    }
